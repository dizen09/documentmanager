"""Document approval workflow: sequential and parallel routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import audit_repository
from . import notifications_repository
from .db import connect
from .organization_repository import scope_sql
from .repository import utc_now

MODES = ("sequential", "parallel")
DECISIONS = ("approve", "reject", "return")


class ApprovalError(ValueError):
    """Invalid approval request (HTTP 400)."""


class ApprovalStateError(ApprovalError):
    """Approval is already completed (HTTP 409)."""


_SELECT = (
    "SELECT a.*, d.title AS document_title, d.status AS document_status "
    "FROM approvals a JOIN documents d ON d.id = a.document_id"
)


def _steps(connection: Any, approval_id: int) -> list[dict]:
    rows = connection.execute(
        "SELECT * FROM approval_steps WHERE approval_id = ? "
        "ORDER BY step_order, id",
        (approval_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def get_approval(db_path: Path, approval_id: int) -> dict | None:
    with connect(db_path) as connection:
        row = connection.execute(
            f"{_SELECT} WHERE a.id = ?", (approval_id,)
        ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["steps"] = _steps(connection, approval_id)
    active = next((s for s in data["steps"] if s["status"] == "active"), None)
    data["active_approver"] = active["approver_username"] if active else None
    data["active_step"] = active["step_order"] if active else None
    return data


def _notify_active(db_path: Path, approval_id: int, title: str,
                   message: str) -> None:
    approval = get_approval(db_path, approval_id)
    if approval is None:
        return
    for step in approval["steps"]:
        if step["status"] == "active":
            notifications_repository.notify_username(
                db_path, step["approver_username"], kind="approval",
                title=title, message=message,
                link=f"approvals:{approval_id}",
            )


def create_approval(
    db_path: Path,
    document_id: int,
    approver_ids: list[int],
    mode: str,
    initiator: dict,
    comment: str = "",
) -> dict:
    if mode not in MODES:
        raise ApprovalError("Режим согласования: sequential или parallel")
    if not approver_ids:
        raise ApprovalError("Назначьте хотя бы одного согласующего")
    unique_ids: list[int] = []
    for approver_id in approver_ids:
        if approver_id not in unique_ids:
            unique_ids.append(approver_id)
    if len(unique_ids) > 20:
        raise ApprovalError("Слишком много согласующих (максимум 20)")
    if initiator.get("id") in unique_ids:
        raise ApprovalError(
            "Инициатор не может быть согласующим собственного документа"
        )
    now = utc_now()
    with connect(db_path) as connection:
        document = connection.execute(
            "SELECT * FROM documents WHERE id = ?", (document_id,)
        ).fetchone()
        if document is None:
            raise LookupError("Документ не найден")
        existing = connection.execute(
            "SELECT id FROM approvals WHERE document_id = ? AND status = 'in_progress'",
            (document_id,),
        ).fetchone()
        if existing is not None:
            raise ApprovalError(
                "Документ уже находится на согласовании (маршрут "
                f"#{existing['id']})"
            )
        approver_rows = []
        for approver_id in unique_ids:
            row = connection.execute(
                "SELECT id, username, role FROM users WHERE id = ?", (approver_id,)
            ).fetchone()
            if row is None:
                raise ApprovalError(f"Согласующий #{approver_id} не найден")
            approver_rows.append(row)
        cursor = connection.execute(
            """INSERT INTO approvals
               (document_id, mode, status, current_step, initiator, comment,
                created_at, branch_id, department_id)
               VALUES (?, ?, 'in_progress', 1, ?, ?, ?, ?, ?)""",
            (
                document_id, mode, initiator.get("username"),
                (comment or "").strip()[:1000], now,
                document["branch_id"], document["department_id"],
            ),
        )
        approval_id = cursor.lastrowid
        for order, row in enumerate(approver_rows, start=1):
            if mode == "sequential":
                step_status = "active" if order == 1 else "waiting"
            else:
                step_status = "active"
            connection.execute(
                "INSERT INTO approval_steps (approval_id, step_order, approver_id, "
                "approver_username, status, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (approval_id, order, row["id"], row["username"], step_status, now),
            )
        connection.execute(
            "UPDATE documents SET status = 'На согласовании' WHERE id = ?",
            (document_id,),
        )
        audit_repository.log_event(
            db_path, document_id, "approval_started", initiator.get("username"),
            f"Маршрут #{approval_id}, режим: {mode}", connection=connection,
        )
        connection.commit()
    _notify_active(
        db_path, approval_id, "Документ на согласовании",
        f"«{document['title']}» ожидает вашего решения",
    )
    result = get_approval(db_path, approval_id)
    assert result is not None
    return result


def decide(
    db_path: Path,
    approval_id: int,
    user: dict,
    decision: str,
    comment: str = "",
) -> dict:
    if decision not in DECISIONS:
        raise ApprovalError("Решение должно быть approve, reject или return")
    comment = (comment or "").strip()
    if decision in ("reject", "return") and not comment:
        raise ApprovalError(
            "Для отклонения или возврата на доработку обязателен комментарий"
        )
    if len(comment) > 2000:
        raise ApprovalError("Комментарий слишком длинный")
    with connect(db_path) as connection:
        approval = connection.execute(
            "SELECT * FROM approvals WHERE id = ?", (approval_id,)
        ).fetchone()
        if approval is None:
            raise LookupError("Маршрут согласования не найден")
        if approval["status"] != "in_progress":
            raise ApprovalStateError("Согласование уже завершено")
        steps = connection.execute(
            "SELECT * FROM approval_steps WHERE approval_id = ? "
            "ORDER BY step_order, id",
            (approval_id,),
        ).fetchall()
        active_step = next(
            (step for step in steps
             if step["approver_id"] == user.get("id") and step["status"] == "active"),
            None,
        )
        if active_step is None:
            raise PermissionError(
                "У вас нет полномочий согласовывать этот этап"
            )
        document = connection.execute(
            "SELECT * FROM documents WHERE id = ?", (approval["document_id"],)
        ).fetchone()
        if document is None:
            raise LookupError("Документ не найден")
        now = utc_now()
        username = user.get("username")
        if decision == "approve":
            connection.execute(
                "UPDATE approval_steps SET status = 'approved', comment = ?, "
                "decided_at = ? WHERE id = ?",
                (comment, now, active_step["id"]),
            )
            remaining_active = connection.execute(
                "SELECT COUNT(*) FROM approval_steps WHERE approval_id = ? "
                "AND status IN ('active', 'waiting') AND id != ?",
                (approval_id, active_step["id"]),
            ).fetchone()[0]
            if approval["mode"] == "sequential":
                next_step = connection.execute(
                    "SELECT * FROM approval_steps WHERE approval_id = ? "
                    "AND status = 'waiting' ORDER BY step_order LIMIT 1",
                    (approval_id,),
                ).fetchone()
            else:
                next_step = None
            if next_step is not None:
                connection.execute(
                    "UPDATE approval_steps SET status = 'active' WHERE id = ?",
                    (next_step["id"],),
                )
                connection.execute(
                    "UPDATE approvals SET current_step = ? WHERE id = ?",
                    (next_step["step_order"], approval_id),
                )
                final = False
            elif remaining_active == 0:
                connection.execute(
                    "UPDATE approvals SET status = 'approved', completed_at = ? "
                    "WHERE id = ?",
                    (now, approval_id),
                )
                connection.execute(
                    "UPDATE documents SET status = 'Согласован' WHERE id = ?",
                    (approval["document_id"],),
                )
                final = True
            else:
                final = False
            action = "approval_approved"
            details = f"Маршрут #{approval_id}: одобрено"
            if comment:
                details += f" — {comment}"
        elif decision == "reject":
            connection.execute(
                "UPDATE approval_steps SET status = 'rejected', comment = ?, "
                "decided_at = ? WHERE id = ?",
                (comment, now, active_step["id"]),
            )
            connection.execute(
                "UPDATE approval_steps SET status = 'skipped' "
                "WHERE approval_id = ? AND status IN ('active', 'waiting')",
                (approval_id,),
            )
            connection.execute(
                "UPDATE approvals SET status = 'rejected', completed_at = ? "
                "WHERE id = ?",
                (now, approval_id),
            )
            connection.execute(
                "UPDATE documents SET status = 'Отклонён' WHERE id = ?",
                (approval["document_id"],),
            )
            final = True
            action = "approval_rejected"
            details = f"Маршрут #{approval_id}: отклонено — {comment}"
        else:
            connection.execute(
                "UPDATE approval_steps SET status = 'returned', comment = ?, "
                "decided_at = ? WHERE id = ?",
                (comment, now, active_step["id"]),
            )
            connection.execute(
                "UPDATE approval_steps SET status = 'skipped' "
                "WHERE approval_id = ? AND status IN ('active', 'waiting')",
                (approval_id,),
            )
            connection.execute(
                "UPDATE approvals SET status = 'returned', completed_at = ? "
                "WHERE id = ?",
                (now, approval_id),
            )
            connection.execute(
                "UPDATE documents SET status = 'На доработке' WHERE id = ?",
                (approval["document_id"],),
            )
            final = True
            action = "approval_returned"
            details = f"Маршрут #{approval_id}: возврат на доработку — {comment}"
        audit_repository.log_event(
            db_path, approval["document_id"], action, username, details,
            connection=connection,
        )
        connection.commit()
        next_active = connection.execute(
            "SELECT approver_username FROM approval_steps WHERE approval_id = ? "
            "AND status = 'active' ORDER BY step_order LIMIT 1",
            (approval_id,),
        ).fetchone()
    if next_active is not None and decision == "approve":
        notifications_repository.notify_username(
            db_path, next_active["approver_username"], kind="approval",
            title="Документ на согласовании",
            message=f"«{document['title']}» ожидает вашего решения",
            link=f"approvals:{approval_id}",
        )
    if final:
        notifications_repository.notify_username(
            db_path, approval["initiator"], kind="approval",
            title={
                "approve": "Документ согласован",
                "reject": "Документ отклонён",
                "return": "Документ возвращён на доработку",
            }[decision],
            message=f"«{document['title']}» — {username}",
            link=f"approvals:{approval_id}",
        )
    result = get_approval(db_path, approval_id)
    assert result is not None
    return result


def cancel_approval(db_path: Path, approval_id: int, user: dict) -> dict:
    with connect(db_path) as connection:
        approval = connection.execute(
            "SELECT * FROM approvals WHERE id = ?", (approval_id,)
        ).fetchone()
        if approval is None:
            raise LookupError("Маршрут согласования не найден")
        if approval["status"] != "in_progress":
            raise ApprovalStateError("Согласование уже завершено")
        if user.get("role") != "admin" and approval["initiator"] != user.get("username"):
            raise PermissionError("Отменить маршрут может только инициатор или администратор")
        now = utc_now()
        connection.execute(
            "UPDATE approval_steps SET status = 'skipped' "
            "WHERE approval_id = ? AND status IN ('active', 'waiting')",
            (approval_id,),
        )
        connection.execute(
            "UPDATE approvals SET status = 'cancelled', completed_at = ? "
            "WHERE id = ?",
            (now, approval_id),
        )
        connection.execute(
            "UPDATE documents SET status = 'На доработке' "
            "WHERE id = ? AND status = 'На согласовании'",
            (approval["document_id"],),
        )
        audit_repository.log_event(
            db_path, approval["document_id"], "approval_cancelled",
            user.get("username"), f"Маршрут #{approval_id} отменён",
            connection=connection,
        )
        connection.commit()
    result = get_approval(db_path, approval_id)
    assert result is not None
    return result


def _enrich(items: list[dict], steps: list[dict], user: dict | None) -> None:
    by_approval: dict[int, list[dict]] = {}
    for step in steps:
        by_approval.setdefault(step["approval_id"], []).append(step)
    for item in items:
        item_steps = by_approval.get(item["id"], [])
        item["steps"] = item_steps
        item["total_steps"] = len(item_steps)
        item["decided_steps"] = sum(
            1 for step in item_steps
            if step["status"] in ("approved", "rejected", "returned")
        )
        active = next((s for s in item_steps if s["status"] == "active"), None)
        item["active_approver"] = active["approver_username"] if active else None
        item["active_step"] = active["step_order"] if active else None
        if user:
            item["my_pending"] = any(
                step["approver_id"] == user.get("id")
                and step["status"] == "active"
                for step in item_steps
            )
            item["is_initiator"] = item["initiator"] == user.get("username")
        else:
            item["my_pending"] = False
            item["is_initiator"] = False


def list_approvals(
    db_path: Path,
    *,
    user: dict,
    scope: dict | None = None,
    status: str | None = None,
    document_id: int | None = None,
    mine: bool = False,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[dict], int]:
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("a.status = ?")
        params.append(status)
    if document_id is not None:
        clauses.append("a.document_id = ?")
        params.append(document_id)
    if mine:
        clauses.append(
            "(a.initiator = ? OR EXISTS (SELECT 1 FROM approval_steps s "
            "WHERE s.approval_id = a.id AND s.approver_id = ?))"
        )
        params.extend([user.get("username"), user.get("id")])
    if scope:
        condition, scope_params = scope_sql(scope, "a")
        if condition:
            clauses.append(condition)
            params.extend(scope_params)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    with connect(db_path) as connection:
        total = connection.execute(
            f"SELECT COUNT(*) FROM approvals a{where}", params
        ).fetchone()[0]
        rows = connection.execute(
            f"{_SELECT}{where} ORDER BY a.id DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        approval_ids = [row["id"] for row in rows]
        steps: list[dict] = []
        if approval_ids:
            placeholders = ",".join("?" for _ in approval_ids)
            step_rows = connection.execute(
                f"SELECT * FROM approval_steps WHERE approval_id IN ({placeholders}) "
                "ORDER BY step_order, id",
                approval_ids,
            ).fetchall()
            steps = [dict(step) for step in step_rows]
    items = [dict(row) for row in rows]
    _enrich(items, steps, user)
    return items, total


def pending_approval_count(db_path: Path, user_id: int) -> int:
    with connect(db_path) as connection:
        return connection.execute(
            "SELECT COUNT(*) FROM approval_steps s JOIN approvals a "
            "ON a.id = s.approval_id WHERE s.approver_id = ? AND s.status = 'active' "
            "AND a.status = 'in_progress'",
            (user_id,),
        ).fetchone()[0]


def latest_approval_for_document(db_path: Path, document_id: int) -> dict | None:
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT id FROM approvals WHERE document_id = ? ORDER BY id DESC LIMIT 1",
            (document_id,),
        ).fetchone()
    if row is None:
        return None
    return get_approval(db_path, row["id"])


def approval_statistics(db_path: Path, scope_sql_text: str = "",
                        scope_params: list[Any] | None = None) -> dict:
    params = list(scope_params or [])
    scope_clause = f" AND {scope_sql_text}" if scope_sql_text else ""
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT a.status, COUNT(*) AS count FROM approvals a "
            f"JOIN documents d ON d.id = a.document_id WHERE 1 = 1{scope_clause} "
            "GROUP BY a.status",
            params,
        ).fetchall()
        avg_row = connection.execute(
            "SELECT AVG((julianday(a.completed_at) - julianday(a.created_at)) * 24.0) "
            "FROM approvals a JOIN documents d ON d.id = a.document_id "
            f"WHERE a.completed_at IS NOT NULL{scope_clause}",
            params,
        ).fetchone()
        steps = connection.execute(
            "SELECT COUNT(*) FROM approval_steps s JOIN approvals a "
            "ON a.id = s.approval_id JOIN documents d ON d.id = a.document_id "
            f"WHERE s.status = 'approved'{scope_clause}",
            params,
        ).fetchone()[0]
    result = {
        "in_progress": 0,
        "approved": 0,
        "rejected": 0,
        "returned": 0,
        "cancelled": 0,
    }
    for row in rows:
        if row["status"] in result:
            result[row["status"]] = row["count"]
    result["total"] = sum(result.values())
    result["approved_steps"] = steps
    hours = avg_row[0] if avg_row and avg_row[0] is not None else None
    result["avg_completion_hours"] = round(hours, 1) if hours is not None else None
    return result
