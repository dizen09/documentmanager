"""Database access functions. No HTTP or UI logic belongs in this module."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import connect

SORT_COLUMNS = {
    "id": "documents.id",
    "date": "documents.date",
    "created_at": "documents.created_at",
    "updated_at": "documents.updated_at",
    "title": "documents.title",
    "author": "documents.created_by",
    "status": "documents.status",
    "category": "documents.category",
    "document_type": "documents.document_type",
}

_SELECT = (
    "SELECT documents.*, b.name AS branch_name, dp.name AS department_name "
    "FROM documents LEFT JOIN branches b ON b.id = documents.branch_id "
    "LEFT JOIN departments dp ON dp.id = documents.department_id"
)


def _table_names(connection: Any) -> set[str]:
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }


def _document_columns(connection: Any) -> set[str]:
    return {
        row[1]
        for row in connection.execute("PRAGMA table_info(documents)")
    }


def _select_sql(connection: Any) -> str:
    tables = _table_names(connection)
    if "branches" in tables and "departments" in tables:
        return _SELECT
    return "SELECT documents.* FROM documents"


def utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace(
        "+00:00", "Z"
    )


def _escape_like(value: str) -> str:
    return (
        value.strip()
        .replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


def _as_document(row: Any) -> dict:
    keys = row.keys()
    data = {
        "id": row["id"],
        "title": row["title"],
        "category": row["category"],
        "date": row["date"],
        "description": row["description"] or "",
        "status": row["status"],
        "document_type": (
            (row["document_type"] if "document_type" in keys else None) or "Общее"
        ),
        "branch_id": row["branch_id"] if "branch_id" in keys else None,
        "department_id": row["department_id"] if "department_id" in keys else None,
        "branch_name": row["branch_name"] if "branch_name" in keys else None,
        "department_name": (
            row["department_name"] if "department_name" in keys else None
        ),
        "archived_at": row["archived_at"] if "archived_at" in keys else None,
        "archived_by": row["archived_by"] if "archived_by" in keys else None,
    }
    # Audit columns exist after initialize_database(); tolerate old callers.
    for column in ("created_by", "created_at", "updated_by", "updated_at"):
        data[column] = row[column] if column in keys else None
    return data


def _has_attachments_table(connection: Any) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' "
        "AND name = 'attachments'"
    ).fetchone()
    return row is not None


def list_documents(
    db_path: Path,
    *,
    search: str | None = None,
    category: str | None = None,
    status: str | None = None,
    author: str | None = None,
    editor: str | None = None,
    branch_id: int | None = None,
    department_id: int | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    updated_from: str | None = None,
    updated_to: str | None = None,
    document_type: str | None = None,
    archived: bool | None = False,
    scope: dict | None = None,
    sort_by: str = "id",
    sort_dir: str = "desc",
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[dict], int]:
    clauses: list[str] = []
    params: list[Any] = []

    with connect(db_path) as connection:
        if search:
            pattern = f"%{_escape_like(search)}%"
            search_clause = (
                "(documents.title LIKE ? ESCAPE '\\' "
                "OR documents.category LIKE ? ESCAPE '\\' "
                "OR documents.description LIKE ? ESCAPE '\\' "
                "OR documents.status LIKE ? ESCAPE '\\' "
                "OR documents.created_by LIKE ? ESCAPE '\\' "
                "OR documents.updated_by LIKE ? ESCAPE '\\' "
                "OR documents.document_type LIKE ? ESCAPE '\\'"
            )
            params.extend((pattern,) * 7)
            # OCR content of attachments is part of the searchable document.
            if _has_attachments_table(connection):
                search_clause += (
                    " OR EXISTS (SELECT 1 FROM attachments a "
                    "WHERE a.document_id = documents.id "
                    "AND a.ocr_text LIKE ? ESCAPE '\\')"
                )
                params.append(pattern)
            clauses.append(search_clause + ")")
        if category:
            clauses.append("documents.category = ?")
            params.append(category)
        if status:
            clauses.append("documents.status = ?")
            params.append(status)
        if author:
            clauses.append("documents.created_by = ?")
            params.append(author)
        if editor:
            clauses.append("documents.updated_by = ?")
            params.append(editor)
        if branch_id is not None:
            clauses.append("documents.branch_id = ?")
            params.append(branch_id)
        if department_id is not None:
            clauses.append("documents.department_id = ?")
            params.append(department_id)
        if date_from:
            clauses.append("documents.date >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("documents.date <= ?")
            params.append(date_to)
        if updated_from:
            clauses.append(
                "COALESCE(date(documents.updated_at, 'localtime'), "
                "substr(documents.updated_at, 1, 10)) >= ?"
            )
            params.append(updated_from)
        if updated_to:
            clauses.append(
                "COALESCE(date(documents.updated_at, 'localtime'), "
                "substr(documents.updated_at, 1, 10)) <= ?"
            )
            params.append(updated_to)
        if document_type:
            clauses.append("COALESCE(documents.document_type, 'Общее') = ?")
            params.append(document_type)
        columns = _document_columns(connection)
        if "archived_at" in columns:
            if archived is True:
                clauses.append("documents.archived_at IS NOT NULL")
            elif archived is False:
                clauses.append("documents.archived_at IS NULL")
        if scope:
            from .organization_repository import scope_sql

            condition, scope_params = scope_sql(scope, "documents")
            if condition:
                clauses.append(condition)
                params.extend(scope_params)

        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        total = connection.execute(
            f"SELECT COUNT(*) FROM documents{where}", params
        ).fetchone()[0]
        column = SORT_COLUMNS.get(sort_by, "documents.id")
        direction = "ASC" if str(sort_dir).lower() == "asc" else "DESC"
        rows = connection.execute(
            f"{_select_sql(connection)}{where} "
            f"ORDER BY {column} {direction}, documents.id {direction} "
            "LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    return [_as_document(row) for row in rows], total


def filter_options(db_path: Path, scope: dict | None = None) -> dict:
    """Distinct values for filter dropdowns, restricted to the user scope."""
    clauses: list[str] = []
    params: list[Any] = []
    if scope and scope.get("mode") in ("branch", "department"):
        from .organization_repository import scope_sql

        condition, scope_params = scope_sql(scope, "documents")
        if condition:
            clauses.append(condition)
            params.extend(scope_params)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    with connect(db_path) as connection:
        def distinct(column: str) -> list[str]:
            rows = connection.execute(
                f"SELECT DISTINCT {column} FROM documents{where}"
                + (" AND" if clauses else " WHERE")
                + f" {column} IS NOT NULL AND {column} != '' ORDER BY {column}",
                params,
            ).fetchall()
            return [row[0] for row in rows]
        return {
            "categories": distinct("category"),
            "statuses": distinct("status"),
            "document_types": distinct("COALESCE(document_type, 'Общее')"),
            "authors": distinct("created_by"),
            "editors": distinct("updated_by"),
        }


def document_statistics(db_path: Path, scope: dict | None = None) -> dict:
    """Aggregated document counts for dashboard cards and filter options."""
    where = ""
    params: list[Any] = []
    if scope and scope.get("mode") in ("branch", "department"):
        from .organization_repository import scope_sql

        condition, scope_params = scope_sql(scope, "documents")
        if condition:
            where = f" WHERE {condition}"
            params = list(scope_params)
    and_extra = " AND" if where else " WHERE"
    with connect(db_path) as connection:
        total = connection.execute(
            f"SELECT COUNT(*) FROM documents{where}", params
        ).fetchone()[0]
        status_counts = connection.execute(
            "SELECT status AS value, COUNT(*) AS count FROM documents "
            f"{where}{and_extra} 1 = 1 GROUP BY status ORDER BY status",
            params,
        ).fetchall()
        categories = connection.execute(
            "SELECT DISTINCT category FROM documents "
            f"{where}{and_extra} category IS NOT NULL AND category != '' "
            "ORDER BY category",
            params,
        ).fetchall()
        statuses = connection.execute(
            "SELECT DISTINCT status FROM documents "
            f"{where}{and_extra} status IS NOT NULL AND status != '' "
            "ORDER BY status",
            params,
        ).fetchall()
    return {
        "total": total,
        "status_counts": [
            {"value": row["value"], "count": row["count"]}
            for row in status_counts
        ],
        "categories": [row["category"] for row in categories],
        "statuses": [row["status"] for row in statuses],
    }


def get_document(db_path: Path, document_id: int) -> dict | None:
    with connect(db_path) as connection:
        row = connection.execute(
            f"{_select_sql(connection)} WHERE documents.id = ?", (document_id,)
        ).fetchone()
    return _as_document(row) if row else None


def create_document(
    db_path: Path, data: dict, *, actor: str | None = None
) -> dict:
    now = utc_now()
    with connect(db_path) as connection:
        columns = _document_columns(connection)
        names = ["title", "category", "date", "description", "status"]
        values: list[Any] = [
            data["title"], data["category"], data["date"],
            data["description"], data["status"],
        ]
        optional = {
            "document_type": data.get("document_type") or "Общее",
            "branch_id": data.get("branch_id"),
            "department_id": data.get("department_id"),
            "created_by": actor,
            "created_at": now,
            "updated_by": actor,
            "updated_at": now,
        }
        for name, value in optional.items():
            if name in columns:
                names.append(name)
                values.append(value)
        placeholders = ", ".join("?" for _ in names)
        cursor = connection.execute(
            f"INSERT INTO documents ({', '.join(names)}) VALUES ({placeholders})",
            values,
        )
        document_id = cursor.lastrowid
    result = get_document(db_path, document_id)
    assert result is not None
    return result


def update_document(
    db_path: Path, document_id: int, data: dict, *, actor: str | None = None
) -> dict | None:
    now = utc_now()
    with connect(db_path) as connection:
        columns = _document_columns(connection)
        assignments = [
            "title = ?", "category = ?", "date = ?",
            "description = ?", "status = ?",
        ]
        values: list[Any] = [
            data["title"], data["category"], data["date"],
            data["description"], data["status"],
        ]
        optional = {
            "document_type": data.get("document_type") or "Общее",
            "branch_id": data.get("branch_id"),
            "department_id": data.get("department_id"),
            "updated_by": actor,
            "updated_at": now,
        }
        for name, value in optional.items():
            if name in columns:
                assignments.append(f"{name} = ?")
                values.append(value)
        values.append(document_id)
        cursor = connection.execute(
            f"UPDATE documents SET {', '.join(assignments)} WHERE id = ?",
            values,
        )
        if cursor.rowcount == 0:
            return None
    return get_document(db_path, document_id)


def set_archived(
    db_path: Path, document_id: int, *, archived: bool, actor: str | None
) -> dict | None:
    now = utc_now()
    with connect(db_path) as connection:
        cursor = connection.execute(
            "UPDATE documents SET archived_at = ?, archived_by = ?, "
            "updated_by = ?, updated_at = ? WHERE id = ?",
            (now if archived else None, actor if archived else None,
             actor, now, document_id),
        )
        if cursor.rowcount == 0:
            return None
    return get_document(db_path, document_id)


def touch_document(db_path: Path, document_id: int, actor: str | None) -> None:
    """Record who last changed a document (e.g. its attachments)."""
    with connect(db_path) as connection:
        connection.execute(
            "UPDATE documents SET updated_by = ?, updated_at = ? WHERE id = ?",
            (actor, utc_now(), document_id),
        )


def delete_document(db_path: Path, document_id: int) -> bool:
    with connect(db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM documents WHERE id = ?", (document_id,)
        )
        return cursor.rowcount > 0
