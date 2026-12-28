"""SQLite metadata for document attachments (no HTTP or filesystem logic)."""

from pathlib import Path
from typing import Any

from .db import connect


def initialize_attachment_tables(db_path: Path) -> None:
    """Create the attachments table next to documents without touching them."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                document_id INTEGER NOT NULL,
                original_name TEXT NOT NULL,
                stored_name TEXT NOT NULL UNIQUE,
                content_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
                sha256 TEXT NOT NULL,
                uploaded_by TEXT,
                uploaded_at TEXT NOT NULL,
                ocr_text TEXT NOT NULL DEFAULT '',
                ocr_status TEXT NOT NULL DEFAULT 'pending',
                FOREIGN KEY (document_id) REFERENCES documents(id) ON DELETE CASCADE
            )
            """
        )
        # Migrate databases created before OCR columns existed.
        existing = {
            row[1] for row in connection.execute("PRAGMA table_info(attachments)")
        }
        if "ocr_text" not in existing:
            connection.execute(
                "ALTER TABLE attachments ADD COLUMN ocr_text TEXT NOT NULL DEFAULT ''"
            )
        if "ocr_status" not in existing:
            connection.execute(
                "ALTER TABLE attachments ADD COLUMN "
                "ocr_status TEXT NOT NULL DEFAULT 'pending'"
            )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_attachments_document "
            "ON attachments(document_id)"
        )


def _as_attachment(row: Any) -> dict:
    """Internal representation: includes stored_name, which is never exposed."""
    keys = row.keys()
    ocr_text = (row["ocr_text"] if "ocr_text" in keys else "") or ""
    ocr_status = (
        row["ocr_status"] if "ocr_status" in keys else "pending"
    ) or "pending"
    return {
        "id": row["id"],
        "document_id": row["document_id"],
        "filename": row["original_name"],
        "stored_name": row["stored_name"],
        "content_type": row["content_type"],
        "size_bytes": row["size_bytes"],
        "sha256": row["sha256"],
        "uploaded_by": row["uploaded_by"],
        "uploaded_at": row["uploaded_at"],
        "ocr_text": ocr_text,
        "ocr_status": ocr_status,
        "ocr_chars": len(ocr_text),
    }


def list_attachments(db_path: Path, document_id: int) -> list[dict]:
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM attachments WHERE document_id = ? "
            "ORDER BY uploaded_at ASC, id ASC",
            (document_id,),
        ).fetchall()
    return [_as_attachment(row) for row in rows]


def list_all_stored_names(db_path: Path) -> list[str]:
    """All stored file names referenced by metadata (for orphan detection)."""
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT stored_name FROM attachments"
        ).fetchall()
    return [row["stored_name"] for row in rows]


def list_all_attachments(db_path: Path) -> list[dict]:
    """All attachment records (internal helper for integrity checks)."""
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM attachments ORDER BY id"
        ).fetchall()
    return [_as_attachment(row) for row in rows]


def get_attachment(
    db_path: Path, document_id: int, attachment_id: int
) -> dict | None:
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM attachments WHERE id = ? AND document_id = ?",
            (attachment_id, document_id),
        ).fetchone()
    return _as_attachment(row) if row else None


def create_attachment(
    db_path: Path,
    *,
    document_id: int,
    original_name: str,
    stored_name: str,
    content_type: str,
    size_bytes: int,
    sha256: str,
    uploaded_by: str | None,
    uploaded_at: str,
) -> dict:
    with connect(db_path) as connection:
        cursor = connection.execute(
            """
            INSERT INTO attachments (
                document_id, original_name, stored_name, content_type,
                size_bytes, sha256, uploaded_by, uploaded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                document_id,
                original_name,
                stored_name,
                content_type,
                size_bytes,
                sha256,
                uploaded_by,
                uploaded_at,
            ),
        )
        attachment_id = cursor.lastrowid
        row = connection.execute(
            "SELECT * FROM attachments WHERE id = ?", (attachment_id,)
        ).fetchone()
    assert row is not None
    return _as_attachment(row)


def set_ocr_result(
    db_path: Path,
    document_id: int,
    attachment_id: int,
    *,
    text: str,
    ocr_status: str,
) -> dict | None:
    """Store OCR text/status for an existing attachment."""
    with connect(db_path) as connection:
        connection.execute(
            "UPDATE attachments SET ocr_text = ?, ocr_status = ? "
            "WHERE id = ? AND document_id = ?",
            (text, ocr_status, attachment_id, document_id),
        )
    return get_attachment(db_path, document_id, attachment_id)


def delete_attachment(
    db_path: Path, document_id: int, attachment_id: int
) -> dict | None:
    """Delete metadata and return it so the caller can remove the file."""
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM attachments WHERE id = ? AND document_id = ?",
            (attachment_id, document_id),
        ).fetchone()
        if row is None:
            return None
        connection.execute(
            "DELETE FROM attachments WHERE id = ? AND document_id = ?",
            (attachment_id, document_id),
        )
    return _as_attachment(row)
