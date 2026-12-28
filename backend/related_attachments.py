"""Attachments for correspondence and contracts (shared metadata table)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from . import attachments
from .db import connect

ENTITY_TABLES = {
    "correspondence": "correspondence",
    "contract": "contracts",
}


def _as_attachment(row) -> dict:
    return {
        "id": row["id"],
        "entity_type": row["entity_type"],
        "entity_id": row["entity_id"],
        "filename": row["original_name"],
        "stored_name": row["stored_name"],
        "content_type": row["content_type"],
        "size_bytes": row["size_bytes"],
        "sha256": row["sha256"],
        "uploaded_by": row["uploaded_by"],
        "uploaded_at": row["uploaded_at"],
    }


def list_attachments(db_path: Path, entity_type: str, entity_id: int) -> list[dict]:
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM entity_attachments WHERE entity_type = ? AND entity_id = ? "
            "ORDER BY uploaded_at ASC, id ASC",
            (entity_type, entity_id),
        ).fetchall()
    return [_as_attachment(row) for row in rows]


def get_attachment(db_path: Path, entity_type: str, entity_id: int,
                   attachment_id: int) -> dict | None:
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM entity_attachments WHERE id = ? "
            "AND entity_type = ? AND entity_id = ?",
            (attachment_id, entity_type, entity_id),
        ).fetchone()
    return _as_attachment(row) if row else None


def create_attachment(
    db_path: Path, entity_type: str, entity_id: int, *,
    original_name: str, stored_name: str, content_type: str,
    size_bytes: int, sha256: str, uploaded_by: str | None, uploaded_at: str,
) -> dict:
    with connect(db_path) as connection:
        cursor = connection.execute(
            """INSERT INTO entity_attachments
               (entity_type, entity_id, original_name, stored_name, content_type,
                size_bytes, sha256, uploaded_by, uploaded_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                entity_type, entity_id, original_name, stored_name, content_type,
                size_bytes, sha256, uploaded_by, uploaded_at,
            ),
        )
        attachment_id = cursor.lastrowid
        row = connection.execute(
            "SELECT * FROM entity_attachments WHERE id = ?", (attachment_id,)
        ).fetchone()
    assert row is not None
    return _as_attachment(row)


def delete_attachment(db_path: Path, entity_type: str, entity_id: int,
                      attachment_id: int) -> dict | None:
    record = get_attachment(db_path, entity_type, entity_id, attachment_id)
    if record is None:
        return None
    with connect(db_path) as connection:
        connection.execute(
            "DELETE FROM entity_attachments WHERE id = ?", (attachment_id,)
        )
    return record


def delete_all_for_entity(db_path: Path, storage_dir: Path,
                          entity_type: str, entity_id: int) -> None:
    records = list_attachments(db_path, entity_type, entity_id)
    for record in records:
        attachments.remove_stored_file(storage_dir, record["stored_name"])
    with connect(db_path) as connection:
        connection.execute(
            "DELETE FROM entity_attachments WHERE entity_type = ? AND entity_id = ?",
            (entity_type, entity_id),
        )


def entity_exists(db_path: Path, entity_type: str, entity_id: int) -> bool:
    table = ENTITY_TABLES.get(entity_type)
    if table is None:
        return False
    with connect(db_path) as connection:
        row = connection.execute(
            f"SELECT 1 FROM {table} WHERE id = ?", (entity_id,)
        ).fetchone()
    return row is not None
