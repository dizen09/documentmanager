"""SQLite connection and schema initialization for the API."""

import sqlite3
from pathlib import Path
from typing import Iterator
from contextlib import contextmanager


def initialize_database(db_path: Path) -> None:
    """Create the existing documents table if this is a fresh installation.

    The schema is intentionally compatible with the current desktop application.
    This function does not insert demo rows or overwrite existing data.
    """
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                date TEXT NOT NULL,
                description TEXT,
                status TEXT NOT NULL,
                created_by TEXT,
                created_at TEXT,
                updated_by TEXT,
                updated_at TEXT
            )
            """
        )
        # Migrate databases created before the audit columns existed.
        existing = {
            row[1] for row in connection.execute("PRAGMA table_info(documents)")
        }
        for column in ("created_by", "created_at", "updated_by", "updated_at"):
            if column not in existing:
                connection.execute(
                    f"ALTER TABLE documents ADD COLUMN {column} TEXT"
                )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_category ON documents(category)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_status ON documents(status)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_documents_date ON documents(date)"
        )


@contextmanager
def connect(db_path: Path) -> Iterator[sqlite3.Connection]:
    """Open a short-lived connection and guarantee commit/rollback/close."""
    connection = sqlite3.connect(str(db_path), timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
