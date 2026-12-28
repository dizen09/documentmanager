"""In-app notifications stored in SQLite."""

from pathlib import Path
from typing import Any

from .db import connect
from .repository import utc_now


def _as_notification(row: Any) -> dict:
    return {
        "id": row["id"],
        "kind": row["kind"],
        "title": row["title"],
        "message": row["message"],
        "link": row["link"],
        "created_at": row["created_at"],
        "read_at": row["read_at"],
        "is_read": row["read_at"] is not None,
    }


def create_notification(
    db_path: Path,
    user_id: int,
    *,
    kind: str,
    title: str,
    message: str = "",
    link: str = "",
) -> dict | None:
    if not user_id:
        return None
    with connect(db_path) as connection:
        cursor = connection.execute(
            "INSERT INTO notifications (user_id, kind, title, message, link, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, kind, title, message, link, utc_now()),
        )
        notification_id = cursor.lastrowid
        row = connection.execute(
            "SELECT * FROM notifications WHERE id = ?", (notification_id,)
        ).fetchone()
    return _as_notification(row) if row else None


def notify_username(
    db_path: Path,
    username: str | None,
    *,
    kind: str,
    title: str,
    message: str = "",
    link: str = "",
) -> dict | None:
    if not username:
        return None
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT id FROM users WHERE username = ?", (username.strip(),)
        ).fetchone()
    if row is None:
        return None
    return create_notification(
        db_path, row["id"], kind=kind, title=title, message=message, link=link
    )


def list_notifications(db_path: Path, user_id: int, limit: int = 30) -> list[dict]:
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM notifications WHERE user_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [_as_notification(row) for row in rows]


def unread_count(db_path: Path, user_id: int) -> int:
    with connect(db_path) as connection:
        return connection.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at IS NULL",
            (user_id,),
        ).fetchone()[0]


def mark_read(db_path: Path, notification_id: int, user_id: int) -> bool:
    with connect(db_path) as connection:
        cursor = connection.execute(
            "UPDATE notifications SET read_at = ? "
            "WHERE id = ? AND user_id = ? AND read_at IS NULL",
            (utc_now(), notification_id, user_id),
        )
        return cursor.rowcount > 0


def mark_all_read(db_path: Path, user_id: int) -> int:
    with connect(db_path) as connection:
        cursor = connection.execute(
            "UPDATE notifications SET read_at = ? "
            "WHERE user_id = ? AND read_at IS NULL",
            (utc_now(), user_id),
        )
        return cursor.rowcount
