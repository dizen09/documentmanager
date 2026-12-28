"""Audit trail for documents: who did what and when."""

from pathlib import Path
from typing import Any

from .db import connect
from .repository import utc_now


def log_event(
    db_path: Path,
    document_id: int,
    action: str,
    actor: str | None,
    details: str = "",
    *,
    connection: Any = None,
) -> None:
    """Append a document event. Accepts an open connection for transactions."""
    now = utc_now()
    params = (document_id, action, actor, details or "", now)
    sql = (
        "INSERT INTO document_events (document_id, action, actor, details, created_at) "
        "VALUES (?, ?, ?, ?, ?)"
    )
    if connection is not None:
        try:
            connection.execute(sql, params)
        except Exception:
            # Events are auxiliary: never break the main operation.
            pass
        return
    try:
        with connect(db_path) as conn:
            conn.execute(sql, params)
    except Exception:
        pass


def list_document_history(db_path: Path, document_id: int) -> list[dict]:
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM document_events WHERE document_id = ? "
            "ORDER BY id DESC",
            (document_id,),
        ).fetchall()
    return [
        {
            "id": row["id"],
            "document_id": row["document_id"],
            "action": row["action"],
            "actor": row["actor"],
            "details": row["details"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]


def list_recent_actions(
    db_path: Path,
    *,
    scope_sql: str = "",
    scope_params: list[Any] | None = None,
    limit: int = 15,
) -> list[dict]:
    """Recent document events. ``scope_sql`` filters the joined document."""
    params = list(scope_params or [])
    scope_clause = ""
    if scope_sql:
        scope_clause = f" AND {scope_sql}"
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT e.id, e.document_id, e.action, e.actor, e.details, e.created_at, "
            "d.title AS document_title "
            "FROM document_events e JOIN documents d ON d.id = e.document_id "
            f"WHERE 1 = 1{scope_clause} "
            "ORDER BY e.id DESC LIMIT ?",
            [*params, limit],
        ).fetchall()
    return [
        {
            "id": row["id"],
            "document_id": row["document_id"],
            "document_title": row["document_title"],
            "action": row["action"],
            "actor": row["actor"],
            "details": row["details"],
            "created_at": row["created_at"],
        }
        for row in rows
    ]
