"""Incoming and outgoing correspondence with concurrency-safe registration numbers."""

from __future__ import annotations

import sqlite3
import time
from datetime import date
from pathlib import Path
from typing import Any

from .db import connect
from .organization_repository import can_access_row, scope_sql
from .repository import utc_now

KIND_PREFIX = {"incoming": "ВХ", "outgoing": "ИСХ"}
FINAL_STATUSES = {"Исполнено", "Ответ отправлен", "Доставлено"}
SORT_FIELDS = {
    "created_at": "c.created_at",
    "updated_at": "c.updated_at",
    "reg_number": "c.reg_number",
    "subject": "c.subject",
    "status": "c.status",
    "assignee": "c.assignee",
    "date": "COALESCE(c.received_date, c.sent_date, substr(c.created_at, 1, 10))",
}


class CorrespondenceError(ValueError):
    """Invalid correspondence data (HTTP 400)."""


def _open_immediate(db_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(
        str(db_path), timeout=20, isolation_level=None
    )
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 20000")
    return connection


def next_registration_number(connection: Any, kind: str, year: int) -> str:
    """Increment the counter inside the caller's IMMEDIATE transaction."""
    row = connection.execute(
        "SELECT last_number FROM registration_counters WHERE kind = ? AND year = ?",
        (kind, year),
    ).fetchone()
    next_number = (row["last_number"] if row else 0) + 1
    if row is None:
        connection.execute(
            "INSERT INTO registration_counters (kind, year, last_number) VALUES (?, ?, ?)",
            (kind, year, next_number),
        )
    else:
        connection.execute(
            "UPDATE registration_counters SET last_number = ? WHERE kind = ? AND year = ?",
            (next_number, kind, year),
        )
    prefix = KIND_PREFIX[kind]
    return f"{prefix}-{year}-{next_number:04d}"


def _as_row(row: Any, today: str | None = None) -> dict:
    data = dict(row)
    keys = row.keys()
    data["branch_name"] = row["branch_name"] if "branch_name" in keys else None
    data["department_name"] = (
        row["department_name"] if "department_name" in keys else None
    )
    event_date = data.get("received_date") or data.get("sent_date")
    current = today or date.today().isoformat()
    data["is_overdue"] = bool(
        event_date is None
        and data.get("due_date")
        and data["due_date"] < current
        and data.get("status") not in FINAL_STATUSES
    ) or bool(
        data.get("due_date")
        and data["due_date"] < current
        and data.get("status") not in FINAL_STATUSES
    )
    return data


_SELECT = (
    "SELECT c.*, b.name AS branch_name, d.name AS department_name "
    "FROM correspondence c LEFT JOIN branches b ON b.id = c.branch_id "
    "LEFT JOIN departments d ON d.id = c.department_id"
)


def create_correspondence(db_path: Path, data: dict, actor: str | None) -> dict:
    kind = data.get("kind")
    if kind not in KIND_PREFIX:
        raise CorrespondenceError("Тип корреспонденции должен быть incoming или outgoing")
    subject = (data.get("subject") or "").strip()
    if not subject:
        raise CorrespondenceError("Тема письма обязательна")
    status = (data.get("status") or "").strip() or (
        "Зарегистрировано" if kind == "incoming" else "Черновик"
    )
    received_date = data.get("received_date") or None
    sent_date = data.get("sent_date") or None
    if kind == "incoming" and not received_date:
        received_date = date.today().isoformat()
    if kind == "outgoing" and not sent_date and status != "Черновик":
        sent_date = date.today().isoformat()
    year_source = received_date or sent_date or date.today().isoformat()
    try:
        year = int(year_source[:4])
    except ValueError:
        year = date.today().year
    now = utc_now()
    last_error: Exception | None = None
    for attempt in range(6):
        connection = _open_immediate(db_path)
        try:
            connection.execute("BEGIN IMMEDIATE")
            reg_number = next_registration_number(connection, kind, year)
            cursor = connection.execute(
                """INSERT INTO correspondence
                   (kind, reg_number, sender, recipient, subject, summary,
                    received_date, sent_date, assignee, due_date, status,
                    created_by, created_at, updated_by, updated_at,
                    branch_id, department_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    kind,
                    reg_number,
                    (data.get("sender") or "").strip()[:250],
                    (data.get("recipient") or "").strip()[:250],
                    subject[:500],
                    (data.get("summary") or "").strip()[:5000],
                    received_date,
                    sent_date,
                    (data.get("assignee") or "").strip()[:150],
                    data.get("due_date") or None,
                    status[:50],
                    actor,
                    now,
                    actor,
                    now,
                    data.get("branch_id"),
                    data.get("department_id"),
                ),
            )
            correspondence_id = cursor.lastrowid
            connection.execute(
                "INSERT INTO correspondence_events "
                "(correspondence_id, action, status, actor, comment, created_at) "
                "VALUES (?, 'created', ?, ?, '', ?)",
                (correspondence_id, status[:50], actor, now),
            )
            connection.execute("COMMIT")
            break
        except sqlite3.OperationalError as exc:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            if "locked" in str(exc).lower() or "busy" in str(exc).lower():
                last_error = exc
                time.sleep(0.05 * (attempt + 1))
                continue
            raise
        except BaseException:
            try:
                connection.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
        finally:
            connection.close()
    else:  # pragma: no cover - exhausted retries
        raise CorrespondenceError(
            "Не удалось зарегистрировать письмо из-за занятости базы данных"
        ) from last_error
    result = get_correspondence(db_path, correspondence_id)
    assert result is not None
    return result


def get_correspondence(db_path: Path, correspondence_id: int) -> dict | None:
    with connect(db_path) as connection:
        row = connection.execute(
            f"{_SELECT} WHERE c.id = ?", (correspondence_id,)
        ).fetchone()
        if row is None:
            return None
        events = connection.execute(
            "SELECT * FROM correspondence_events WHERE correspondence_id = ? "
            "ORDER BY id DESC",
            (correspondence_id,),
        ).fetchall()
    result = _as_row(row)
    result["events"] = [dict(event) for event in events]
    return result


def list_correspondence(
    db_path: Path,
    *,
    kind: str | None = None,
    status: str | None = None,
    assignee: str | None = None,
    branch_id: int | None = None,
    department_id: int | None = None,
    search: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    scope: dict | None = None,
    sort_by: str = "created_at",
    sort_dir: str = "desc",
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[dict], int]:
    clauses: list[str] = []
    params: list[Any] = []
    if kind:
        clauses.append("c.kind = ?")
        params.append(kind)
    if status:
        clauses.append("c.status = ?")
        params.append(status)
    if assignee:
        clauses.append("c.assignee = ?")
        params.append(assignee)
    if branch_id is not None:
        clauses.append("c.branch_id = ?")
        params.append(branch_id)
    if department_id is not None:
        clauses.append("c.department_id = ?")
        params.append(department_id)
    if search:
        escaped = (
            search.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        )
        pattern = f"%{escaped}%"
        clauses.append(
            "(c.reg_number LIKE ? ESCAPE '\\' OR c.sender LIKE ? ESCAPE '\\' "
            "OR c.recipient LIKE ? ESCAPE '\\' OR c.subject LIKE ? ESCAPE '\\' "
            "OR c.summary LIKE ? ESCAPE '\\' OR c.assignee LIKE ? ESCAPE '\\')"
        )
        params.extend([pattern] * 6)
    if date_from:
        clauses.append(
            "COALESCE(c.received_date, c.sent_date, date(c.created_at, 'localtime'), substr(c.created_at, 1, 10)) >= ?"
        )
        params.append(date_from)
    if date_to:
        clauses.append(
            "COALESCE(c.received_date, c.sent_date, date(c.created_at, 'localtime'), substr(c.created_at, 1, 10)) <= ?"
        )
        params.append(date_to)
    if scope:
        condition, scope_params = scope_sql(scope, "c")
        if condition:
            clauses.append(condition)
            params.extend(scope_params)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    order_column = SORT_FIELDS.get(sort_by, "c.created_at")
    direction = "ASC" if str(sort_dir).lower() == "asc" else "DESC"
    with connect(db_path) as connection:
        total = connection.execute(
            f"SELECT COUNT(*) FROM correspondence c{where}", params
        ).fetchone()[0]
        rows = connection.execute(
            f"{_SELECT}{where} ORDER BY {order_column} {direction}, c.id {direction} "
            "LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    return [_as_row(row) for row in rows], total


def update_correspondence(
    db_path: Path, correspondence_id: int, data: dict, actor: str | None
) -> dict | None:
    existing = get_correspondence(db_path, correspondence_id)
    if existing is None:
        return None
    allowed = (
        "sender", "recipient", "subject", "summary", "received_date",
        "sent_date", "assignee", "due_date", "branch_id", "department_id",
    )
    updates = {key: data[key] for key in allowed if key in data}
    if "subject" in updates and not (updates["subject"] or "").strip():
        raise CorrespondenceError("Тема письма обязательна")
    if "subject" in updates:
        updates["subject"] = updates["subject"].strip()[:500]
    for key in ("sender", "recipient", "assignee"):
        if key in updates:
            updates[key] = (updates[key] or "").strip()[:250]
    if "summary" in updates:
        updates["summary"] = (updates["summary"] or "").strip()[:5000]
    now = utc_now()
    columns = ", ".join(f"{key} = ?" for key in updates)
    params = list(updates.values())
    if columns:
        columns += ", "
    with connect(db_path) as connection:
        connection.execute(
            f"UPDATE correspondence SET {columns}updated_by = ?, updated_at = ? "
            "WHERE id = ?",
            [*params, actor, now, correspondence_id],
        )
        connection.execute(
            "INSERT INTO correspondence_events "
            "(correspondence_id, action, status, actor, comment, created_at) "
            "VALUES (?, 'updated', ?, ?, '', ?)",
            (correspondence_id, existing["status"], actor, now),
        )
    return get_correspondence(db_path, correspondence_id)


def change_status(
    db_path: Path, correspondence_id: int, new_status: str,
    actor: str | None, comment: str = "",
) -> dict | None:
    new_status = (new_status or "").strip()
    if not new_status or len(new_status) > 50:
        raise CorrespondenceError("Недопустимый статус письма")
    existing = get_correspondence(db_path, correspondence_id)
    if existing is None:
        return None
    now = utc_now()
    with connect(db_path) as connection:
        connection.execute(
            "UPDATE correspondence SET status = ?, updated_by = ?, updated_at = ? "
            "WHERE id = ?",
            (new_status, actor, now, correspondence_id),
        )
        connection.execute(
            "INSERT INTO correspondence_events "
            "(correspondence_id, action, status, actor, comment, created_at) "
            "VALUES (?, 'status_changed', ?, ?, ?, ?)",
            (correspondence_id, new_status, actor, (comment or "").strip()[:1000], now),
        )
    return get_correspondence(db_path, correspondence_id)


def delete_correspondence(db_path: Path, correspondence_id: int) -> bool:
    with connect(db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM correspondence WHERE id = ?", (correspondence_id,)
        )
        return cursor.rowcount > 0


def correspondence_statuses(db_path: Path, kind: str | None = None,
                            scope: dict | None = None) -> list[str]:
    clauses = ["status IS NOT NULL", "status != ''"]
    params: list[Any] = []
    if kind:
        clauses.append("kind = ?")
        params.append(kind)
    if scope:
        condition, scope_params = scope_sql(scope, "")
        if condition:
            clauses.append(condition)
            params.extend(scope_params)
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT DISTINCT status FROM correspondence WHERE "
            + " AND ".join(clauses) + " ORDER BY status",
            params,
        ).fetchall()
    return [row["status"] for row in rows]
