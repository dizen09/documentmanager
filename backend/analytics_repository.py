"""Reporting and analytics aggregated from real database rows."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import audit_repository
from . import notifications_repository
from .db import connect
from .organization_repository import scope_sql
from .approval_repository import pending_approval_count


def _document_filters(
    scope: dict | None,
    date_from: str | None,
    date_to: str | None,
    branch_id: int | None,
    department_id: int | None,
    *,
    date_expression: str = "d.date",
    include_archived: bool = True,
) -> tuple[list[str], list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if scope:
        condition, scope_params = scope_sql(scope, "d")
        if condition:
            clauses.append(condition)
            params.extend(scope_params)
    if branch_id is not None:
        clauses.append("d.branch_id = ?")
        params.append(branch_id)
    if department_id is not None:
        clauses.append("d.department_id = ?")
        params.append(department_id)
    if date_from:
        clauses.append(f"{date_expression} >= ?")
        params.append(date_from)
    if date_to:
        clauses.append(f"{date_expression} <= ?")
        params.append(date_to)
    return clauses, params


def _join(where_clauses: list[str]) -> str:
    return f" WHERE {' AND '.join(where_clauses)}" if where_clauses else ""


def _grouped_documents(connection: Any, clause: str, expression: str,
                       params: list[Any] | None = None) -> list[dict]:
    rows = connection.execute(
        f"SELECT {expression} AS label, COUNT(*) AS count FROM documents d "
        f"{clause} GROUP BY {expression} ORDER BY count DESC, label",
        params or [],
    ).fetchall()
    return [
        {"label": row["label"] if row["label"] not in (None, "") else "Не указано",
         "count": row["count"]}
        for row in rows
    ]


def overview(
    db_path: Path,
    *,
    scope: dict | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    branch_id: int | None = None,
    department_id: int | None = None,
) -> dict:
    doc_clauses, doc_params = _document_filters(
        scope, date_from, date_to, branch_id, department_id
    )
    doc_where = _join(doc_clauses)

    with connect(db_path) as connection:
        # --- Documents ---
        total_docs = connection.execute(
            f"SELECT COUNT(*) FROM documents d{doc_where}", doc_params
        ).fetchone()[0]
        archived_docs = connection.execute(
            f"SELECT COUNT(*) FROM documents d{doc_where}"
            + (" AND" if doc_clauses else " WHERE")
            + " d.archived_at IS NOT NULL",
            doc_params,
        ).fetchone()[0]
        active_docs = total_docs - archived_docs
        by_category = _grouped_documents(
            connection, doc_where, "d.category", doc_params
        )
        by_status = _grouped_documents(
            connection, doc_where, "d.status", doc_params
        )
        by_type = _grouped_documents(
            connection, doc_where, "COALESCE(d.document_type, 'Общее')", doc_params
        )
        branch_where = doc_where + (" AND" if doc_clauses else " WHERE")
        branch_rows = connection.execute(
            "SELECT COALESCE(b.name, 'Без филиала') AS label, COUNT(*) AS count "
            "FROM documents d LEFT JOIN branches b ON b.id = d.branch_id"
            f"{branch_where} 1 = 1 GROUP BY COALESCE(b.name, 'Без филиала') "
            "ORDER BY count DESC, label",
            doc_params,
        ).fetchall()
        by_branch = [
            {"label": row["label"], "count": row["count"]}
            for row in branch_rows
        ]
        department_where = doc_where + (" AND" if doc_clauses else " WHERE")
        department_rows = connection.execute(
            "SELECT COALESCE(bp.name || ' / ' || dp.name, 'Без подразделения') AS label, "
            "COUNT(*) AS count FROM documents d "
            "LEFT JOIN departments dp ON dp.id = d.department_id "
            "LEFT JOIN branches bp ON bp.id = dp.branch_id"
            f"{department_where} 1 = 1 "
            "GROUP BY COALESCE(bp.name || ' / ' || dp.name, 'Без подразделения') "
            "ORDER BY count DESC, label",
            doc_params,
        ).fetchall()

        # --- Documents by month ---
        month_rows = connection.execute(
            "SELECT substr(d.date, 1, 7) AS month, COUNT(*) AS count "
            f"FROM documents d{doc_where} GROUP BY substr(d.date, 1, 7)",
            doc_params,
        ).fetchall()
        months: dict[str, dict] = {}
        for row in month_rows:
            if row["month"]:
                months.setdefault(row["month"], {"month": row["month"]})[
                    "documents"
                ] = row["count"]

        # --- Correspondence ---
        corr_clauses: list[str] = []
        corr_params: list[Any] = []
        if scope:
            condition, scope_params = scope_sql(scope, "c")
            if condition:
                corr_clauses.append(condition)
                corr_params.extend(scope_params)
        if branch_id is not None:
            corr_clauses.append("c.branch_id = ?")
            corr_params.append(branch_id)
        if department_id is not None:
            corr_clauses.append("c.department_id = ?")
            corr_params.append(department_id)
        corr_date = (
            "COALESCE(c.received_date, c.sent_date, "
            "date(c.created_at, 'localtime'), substr(c.created_at, 1, 10))"
        )
        if date_from:
            corr_clauses.append(f"{corr_date} >= ?")
            corr_params.append(date_from)
        if date_to:
            corr_clauses.append(f"{corr_date} <= ?")
            corr_params.append(date_to)
        corr_where = _join(corr_clauses)
        corr_rows = connection.execute(
            "SELECT c.kind, COUNT(*) AS count FROM correspondence c"
            f"{corr_where} GROUP BY c.kind",
            corr_params,
        ).fetchall()
        correspondence_counts = {"incoming": 0, "outgoing": 0}
        for row in corr_rows:
            correspondence_counts[row["kind"]] = row["count"]
        corr_month_rows = connection.execute(
            f"SELECT substr({corr_date}, 1, 7) AS month, c.kind, COUNT(*) AS count "
            f"FROM correspondence c{corr_where} "
            f"GROUP BY substr({corr_date}, 1, 7), c.kind",
            corr_params,
        ).fetchall()
        for row in corr_month_rows:
            if not row["month"]:
                continue
            bucket = months.setdefault(row["month"], {"month": row["month"]})
            bucket[row["kind"]] = row["count"]
        corr_by_status = connection.execute(
            "SELECT c.status AS label, COUNT(*) AS count FROM correspondence c"
            f"{corr_where} GROUP BY c.status ORDER BY count DESC",
            corr_params,
        ).fetchall()
        overdue_corr = connection.execute(
            "SELECT COUNT(*) FROM correspondence c"
            + corr_where
            + (" AND" if corr_clauses else " WHERE")
            + " c.due_date IS NOT NULL AND c.due_date < ? "
            "AND c.status NOT IN ('Исполнено', 'Ответ отправлен', 'Доставлено')",
            [*corr_params, date.today().isoformat()],
        ).fetchone()[0]

        # --- Contracts ---
        contract_clauses: list[str] = []
        contract_params: list[Any] = []
        if scope:
            condition, scope_params = scope_sql(scope, "c")
            if condition:
                contract_clauses.append(condition)
                contract_params.extend(scope_params)
        if branch_id is not None:
            contract_clauses.append("c.branch_id = ?")
            contract_params.append(branch_id)
        if department_id is not None:
            contract_clauses.append("c.department_id = ?")
            contract_params.append(department_id)
        contract_date = (
            "COALESCE(c.signed_date, date(c.created_at, 'localtime'), "
            "substr(c.created_at, 1, 10))"
        )
        if date_from:
            contract_clauses.append(f"{contract_date} >= ?")
            contract_params.append(date_from)
        if date_to:
            contract_clauses.append(f"{contract_date} <= ?")
            contract_params.append(date_to)
        contract_where = _join(contract_clauses)
        contract_total = connection.execute(
            f"SELECT COUNT(*) FROM contracts c{contract_where}", contract_params
        ).fetchone()[0]
        today = date.today()
        soon = (today + timedelta(days=30)).isoformat()
        contract_expiring = connection.execute(
            "SELECT COUNT(*) FROM contracts c"
            + contract_where
            + (" AND" if contract_clauses else " WHERE")
            + " c.end_date IS NOT NULL AND c.end_date >= ? AND c.end_date <= ? "
            "AND c.status NOT IN ('Расторгнут', 'Завершён')",
            [*contract_params, today.isoformat(), soon],
        ).fetchone()[0]
        contract_expired = connection.execute(
            "SELECT COUNT(*) FROM contracts c"
            + contract_where
            + (" AND" if contract_clauses else " WHERE")
            + " c.end_date IS NOT NULL AND c.end_date < ? "
            "AND c.status NOT IN ('Расторгнут', 'Завершён')",
            [*contract_params, today.isoformat()],
        ).fetchone()[0]
        contract_month_rows = connection.execute(
            f"SELECT substr({contract_date}, 1, 7) AS month, COUNT(*) AS count "
            f"FROM contracts c{contract_where} GROUP BY substr({contract_date}, 1, 7)",
            contract_params,
        ).fetchall()
        for row in contract_month_rows:
            if row["month"]:
                months.setdefault(row["month"], {"month": row["month"]})[
                    "contracts"
                ] = row["count"]

        # --- Approvals ---
        approval_clauses: list[str] = []
        approval_params: list[Any] = []
        if scope:
            condition, scope_params = scope_sql(scope, "d")
            if condition:
                approval_clauses.append(condition)
                approval_params.extend(scope_params)
        if branch_id is not None:
            approval_clauses.append("d.branch_id = ?")
            approval_params.append(branch_id)
        if department_id is not None:
            approval_clauses.append("d.department_id = ?")
            approval_params.append(department_id)
        if date_from:
            approval_clauses.append(
                "COALESCE(date(a.created_at, 'localtime'), substr(a.created_at, 1, 10)) >= ?"
            )
            approval_params.append(date_from)
        if date_to:
            approval_clauses.append(
                "COALESCE(date(a.created_at, 'localtime'), substr(a.created_at, 1, 10)) <= ?"
            )
            approval_params.append(date_to)
        approval_where = _join(approval_clauses)
        approval_rows = connection.execute(
            "SELECT a.status, COUNT(*) AS count FROM approvals a "
            "JOIN documents d ON d.id = a.document_id"
            f"{approval_where} GROUP BY a.status",
            approval_params,
        ).fetchall()
        approval_stats = {
            "in_progress": 0, "approved": 0, "rejected": 0,
            "returned": 0, "cancelled": 0,
        }
        for row in approval_rows:
            if row["status"] in approval_stats:
                approval_stats[row["status"]] = row["count"]
        approval_stats["total"] = sum(approval_stats.values())
        avg_row = connection.execute(
            "SELECT AVG((julianday(a.completed_at) - julianday(a.created_at)) * 24.0) "
            "FROM approvals a JOIN documents d ON d.id = a.document_id"
            + approval_where
            + (" AND" if approval_clauses else " WHERE")
            + " a.completed_at IS NOT NULL",
            approval_params,
        ).fetchone()
        hours = avg_row[0] if avg_row and avg_row[0] is not None else None
        approval_stats["avg_completion_hours"] = (
            round(hours, 1) if hours is not None else None
        )
        approval_stats["approved_steps"] = connection.execute(
            "SELECT COUNT(*) FROM approval_steps s JOIN approvals a "
            "ON a.id = s.approval_id JOIN documents d ON d.id = a.document_id"
            + approval_where
            + (" AND" if approval_clauses else " WHERE")
            + " s.status = 'approved'",
            approval_params,
        ).fetchone()[0]

        # --- User activity ---
        activity_clauses: list[str] = []
        activity_params: list[Any] = []
        if scope:
            condition, scope_params = scope_sql(scope, "d")
            if condition:
                activity_clauses.append(condition)
                activity_params.extend(scope_params)
        if branch_id is not None:
            activity_clauses.append("d.branch_id = ?")
            activity_params.append(branch_id)
        if department_id is not None:
            activity_clauses.append("d.department_id = ?")
            activity_params.append(department_id)
        if date_from:
            activity_clauses.append(
                "COALESCE(date(e.created_at, 'localtime'), substr(e.created_at, 1, 10)) >= ?"
            )
            activity_params.append(date_from)
        if date_to:
            activity_clauses.append(
                "COALESCE(date(e.created_at, 'localtime'), substr(e.created_at, 1, 10)) <= ?"
            )
            activity_params.append(date_to)
        activity_where = _join(activity_clauses)
        activity_rows = connection.execute(
            "SELECT COALESCE(e.actor, 'Система') AS username, COUNT(*) AS actions "
            "FROM document_events e JOIN documents d ON d.id = e.document_id"
            f"{activity_where} GROUP BY COALESCE(e.actor, 'Система') "
            "ORDER BY actions DESC, username LIMIT 25",
            activity_params,
        ).fetchall()
        user_activity = [
            {"username": row["username"], "actions": row["actions"]}
            for row in activity_rows
        ]
        author_rows = connection.execute(
            "SELECT COALESCE(NULLIF(d.created_by, ''), 'Не указан') AS username, "
            "COUNT(*) AS documents FROM documents d"
            f"{doc_where} GROUP BY COALESCE(NULLIF(d.created_by, ''), 'Не указан') "
            "ORDER BY documents DESC, username LIMIT 25",
            doc_params,
        ).fetchall()

    monthly = [
        {
            "month": month,
            "documents": months[month].get("documents", 0),
            "incoming": months[month].get("incoming", 0),
            "outgoing": months[month].get("outgoing", 0),
            "contracts": months[month].get("contracts", 0),
        }
        for month in sorted(months)
    ]
    return {
        "documents": {
            "total": total_docs,
            "active": active_docs,
            "archived": archived_docs,
            "by_category": by_category,
            "by_status": by_status,
            "by_type": by_type,
            "by_branch": by_branch,
            "by_department": [
                {"label": row["label"], "count": row["count"]}
                for row in department_rows
            ],
            "by_author": [
                {"username": row["username"], "documents": row["documents"]}
                for row in author_rows
            ],
        },
        "correspondence": {
            "incoming": correspondence_counts["incoming"],
            "outgoing": correspondence_counts["outgoing"],
            "total": correspondence_counts["incoming"] + correspondence_counts["outgoing"],
            "by_status": [
                {"label": row["label"], "count": row["count"]}
                for row in corr_by_status
            ],
            "overdue": overdue_corr,
        },
        "contracts": {
            "total": contract_total,
            "expiring_soon": contract_expiring,
            "expired": contract_expired,
        },
        "approvals": approval_stats,
        "user_activity": user_activity,
        "monthly": monthly,
    }


def dashboard(db_path: Path, user: dict, scope: dict | None) -> dict:
    """Aggregated data for the workspace dashboard (scoped)."""
    data = overview(db_path, scope=scope)
    doc_scope_sql, doc_scope_params = scope_sql(scope or {"mode": "all"}, "d")
    with connect(db_path) as connection:
        total = connection.execute(
            "SELECT COUNT(*) FROM documents d"
            + (f" WHERE {doc_scope_sql}" if doc_scope_sql else ""),
            doc_scope_params,
        ).fetchone()[0]
        archived = connection.execute(
            "SELECT COUNT(*) FROM documents d WHERE d.archived_at IS NOT NULL"
            + (f" AND {doc_scope_sql}" if doc_scope_sql else ""),
            doc_scope_params,
        ).fetchone()[0]
        on_approval = connection.execute(
            "SELECT COUNT(*) FROM documents d WHERE d.status = 'На согласовании'"
            + (f" AND {doc_scope_sql}" if doc_scope_sql else ""),
            doc_scope_params,
        ).fetchone()[0]
        recent_rows = connection.execute(
            "SELECT d.*, b.name AS branch_name, dp.name AS department_name "
            "FROM documents d LEFT JOIN branches b ON b.id = d.branch_id "
            "LEFT JOIN departments dp ON dp.id = d.department_id"
            + (f" WHERE {doc_scope_sql}" if doc_scope_sql else "")
            + " ORDER BY d.id DESC LIMIT 6",
            doc_scope_params,
        ).fetchall()
        # Activity for the last 14 days: events + documents created.
        days = [
            (date.today() - timedelta(days=offset)).isoformat()
            for offset in range(13, -1, -1)
        ]
        activity_map = {day: 0 for day in days}
        event_rows = connection.execute(
            "SELECT COALESCE(date(e.created_at, 'localtime'), substr(e.created_at, 1, 10)) AS day, "
            "COUNT(*) AS count "
            "FROM document_events e JOIN documents d ON d.id = e.document_id "
            "WHERE COALESCE(date(e.created_at, 'localtime'), substr(e.created_at, 1, 10)) >= ?"
            + (f" AND {doc_scope_sql}" if doc_scope_sql else "")
            + " GROUP BY COALESCE(date(e.created_at, 'localtime'), substr(e.created_at, 1, 10))",
            [days[0], *doc_scope_params],
        ).fetchall()
        for row in event_rows:
            if row["day"] in activity_map:
                activity_map[row["day"]] += row["count"]
        doc_day_rows = connection.execute(
            "SELECT COALESCE(date(d.created_at, 'localtime'), substr(d.created_at, 1, 10)) AS day, "
            "COUNT(*) AS count "
            "FROM documents d WHERE COALESCE(date(d.created_at, 'localtime'), substr(d.created_at, 1, 10)) >= ?"
            + (f" AND {doc_scope_sql}" if doc_scope_sql else "")
            + " GROUP BY COALESCE(date(d.created_at, 'localtime'), substr(d.created_at, 1, 10))",
            [days[0], *doc_scope_params],
        ).fetchall()
        for row in doc_day_rows:
            if row["day"] in activity_map:
                activity_map[row["day"]] += row["count"]
        # Important dynamic events: expiring contracts and overdue letters.
        contract_scope, contract_params = (
            scope_sql(scope or {"mode": "all"}, "c")
        )
        soon = (date.today() + timedelta(days=30)).isoformat()
        expiring = connection.execute(
            "SELECT c.id, c.number, c.title, c.counterparty, c.end_date "
            "FROM contracts c WHERE c.end_date IS NOT NULL AND c.end_date >= ? "
            "AND c.end_date <= ? AND c.status NOT IN ('Расторгнут', 'Завершён')"
            + (f" AND {contract_scope}" if contract_scope else "")
            + " ORDER BY c.end_date LIMIT 5",
            [date.today().isoformat(), soon, *contract_params],
        ).fetchall()
        corr_scope, corr_params = scope_sql(scope or {"mode": "all"}, "c")
        overdue = connection.execute(
            "SELECT c.id, c.reg_number, c.subject, c.due_date, c.assignee "
            "FROM correspondence c WHERE c.due_date IS NOT NULL AND c.due_date < ? "
            "AND c.status NOT IN ('Исполнено', 'Ответ отправлен', 'Доставлено')"
            + (f" AND {corr_scope}" if corr_scope else "")
            + " ORDER BY c.due_date LIMIT 5",
            [date.today().isoformat(), *corr_params],
        ).fetchall()
    important = []
    for row in expiring:
        important.append({
            "kind": "contract",
            "title": f"Истекает договор {row['number']}",
            "message": f"{row['title']} · {row['counterparty']} · до {row['end_date']}",
            "link": f"contracts:{row['id']}",
        })
    for row in overdue:
        important.append({
            "kind": "correspondence",
            "title": f"Просрочено письмо {row['reg_number']}",
            "message": f"{row['subject']} · срок {row['due_date']}"
                       + (f" · {row['assignee']}" if row["assignee"] else ""),
            "link": f"correspondence:{row['id']}",
        })
    recent_documents = [
        {
            "id": row["id"],
            "title": row["title"],
            "category": row["category"],
            "status": row["status"],
            "date": row["date"],
            "document_type": row["document_type"] or "Общее",
            "branch_name": row["branch_name"],
            "created_by": row["created_by"],
            "created_at": row["created_at"],
        }
        for row in recent_rows
    ]
    recent_actions = audit_repository.list_recent_actions(
        db_path,
        scope_sql=doc_scope_sql,
        scope_params=doc_scope_params,
        limit=8,
    )
    notifications = notifications_repository.list_notifications(
        db_path, user["id"], limit=10
    )
    return {
        "counts": {
            "total": total,
            "active": total - archived,
            "on_approval": on_approval,
            "archived": archived,
            "my_pending_approvals": pending_approval_count(db_path, user["id"]),
        },
        "status_counts": [
            {"value": item["label"], "count": item["count"]}
            for item in data["documents"]["by_status"]
        ],
        "category_counts": data["documents"]["by_category"],
        "by_status": data["documents"]["by_status"],
        "by_category": data["documents"]["by_category"],
        "monthly": data["monthly"][-12:],
        "activity": [{"date": day, "count": activity_map[day]} for day in days],
        "recent_documents": recent_documents,
        "recent_actions": recent_actions,
        "notifications": notifications,
        "important_events": important,
        "correspondence": data["correspondence"],
        "contracts": data["contracts"],
        "approvals": data["approvals"],
    }


def utc_now() -> str:
    return (
        datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z")
    )
