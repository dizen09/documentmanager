"""Работа с пользователями и сессиями. Никакой HTTP- и UI-логики."""

import sqlite3
from pathlib import Path
from typing import Any, Optional

from .db import connect
from .security import (
    generate_token,
    hash_password,
    hash_token,
    expiry_iso,
    is_expired,
    verify_password,
)

ROLES = ("admin", "editor", "viewer")


def initialize_auth_tables(db_path: Path) -> None:
    """Создаёт таблицы пользователей и сессий, не трогая документы."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL CHECK (role IN ('admin', 'editor', 'viewer')),
                full_name TEXT,
                position TEXT,
                branch_id INTEGER,
                department_id INTEGER
            )
            """
        )
        existing_user_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(users)")
        }
        for column in ("full_name", "position", "branch_id", "department_id"):
            if column not in existing_user_columns:
                connection.execute(f"ALTER TABLE users ADD COLUMN {column} TEXT")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                expires_at TEXT NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            )
            """
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(token_hash)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)"
        )


def _as_user(row: Any) -> dict:
    return {"id": row["id"], "username": row["username"], "role": row["role"]}


def count_users(db_path: Path) -> int:
    with connect(db_path) as connection:
        return connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def create_user(db_path: Path, username: str, password: str,
                role: str, *, full_name: str = "", position: str = "",
                branch_id: int | None = None,
                department_id: int | None = None) -> dict:
    """Создаёт пользователя; выбрасывает ValueError при неверных данных."""
    username = username.strip()
    if not username or not password:
        raise ValueError("Логин и пароль не могут быть пустыми")
    if role not in ROLES:
        raise ValueError(f"Недопустимая роль: {role}")
    initialize_auth_tables(db_path)
    with connect(db_path) as connection:
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(users)")
        }
        extra_names: list[str] = []
        extra_values: list[Any] = []
        if department_id is not None:
            department = connection.execute(
                "SELECT branch_id FROM departments WHERE id = ?", (department_id,)
            ).fetchone()
            if department is None:
                raise ValueError("Подразделение не найдено")
            if branch_id is None:
                branch_id = department["branch_id"]
            elif department["branch_id"] != branch_id:
                raise ValueError("Подразделение не принадлежит выбранному филиалу")
        if branch_id is not None:
            branch = connection.execute(
                "SELECT id FROM branches WHERE id = ?", (branch_id,)
            ).fetchone()
            if branch is None:
                raise ValueError("Филиал не найден")
        for name, value in (
            ("full_name", (full_name or "").strip()[:200]),
            ("position", (position or "").strip()[:150]),
            ("branch_id", branch_id),
            ("department_id", department_id),
        ):
            if name in columns:
                extra_names.append(name)
                extra_values.append(value)
        names_sql = ", ".join(["username", "password_hash", "role", *extra_names])
        marks = ", ".join("?" for _ in range(3 + len(extra_names)))
        try:
            cursor = connection.execute(
                f"INSERT INTO users ({names_sql}) VALUES ({marks})",
                (username, hash_password(password), role, *extra_values),
            )
        except sqlite3.IntegrityError as exc:
            raise ValueError("Пользователь с таким логином уже существует") from exc
        user_id = cursor.lastrowid
    return {"id": user_id, "username": username, "role": role}


def get_user_by_username(db_path: Path, username: str) -> Optional[dict]:
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE username = ?", (username.strip(),)
        ).fetchone()
    return _as_user(row) if row else None


def get_user(db_path: Path, user_id: int) -> Optional[dict]:
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE id = ?", (user_id,)
        ).fetchone()
    return _as_user(row) if row else None


def authenticate(db_path: Path, username: str, password: str) -> Optional[dict]:
    """Возвращает пользователя при верном пароле."""
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE username = ?", (username.strip(),)
        ).fetchone()
    if row is None or not verify_password(password, row["password_hash"]):
        return None
    return _as_user(row)


def create_session(db_path: Path, user_id: int) -> str:
    """Создаёт сессию и возвращает сырой токен (в БД только хеш)."""
    token = generate_token()
    with connect(db_path) as connection:
        connection.execute(
            "INSERT INTO sessions (user_id, token_hash, expires_at) "
            "VALUES (?, ?, ?)",
            (user_id, hash_token(token), expiry_iso()),
        )
    return token


def get_session_user(db_path: Path, token: str) -> Optional[dict]:
    """Возвращает пользователя по токену, если сессия не истекла."""
    if not token:
        return None
    token_digest = hash_token(token)
    with connect(db_path) as connection:
        row = connection.execute(
            """
            SELECT u.id, u.username, u.role, s.expires_at
            FROM sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ?
            """,
            (token_digest,),
        ).fetchone()
        if row is None:
            return None
        if is_expired(row["expires_at"]):
            # Просроченная сессия больше не действует и удаляется из БД.
            connection.execute(
                "DELETE FROM sessions WHERE token_hash = ?", (token_digest,)
            )
            return None
    return _as_user(row)


def delete_session(db_path: Path, token: str) -> bool:
    """Отзывает одну сессию (выход пользователя)."""
    with connect(db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM sessions WHERE token_hash = ?", (hash_token(token),)
        )
        return cursor.rowcount > 0


def revoke_user_sessions(db_path: Path, user_id: int) -> int:
    """Отзывает все сессии пользователя."""
    with connect(db_path) as connection:
        cursor = connection.execute(
            "DELETE FROM sessions WHERE user_id = ?", (user_id,)
        )
        return cursor.rowcount


def list_users(db_path: Path) -> list[dict]:
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT * FROM users ORDER BY id"
        ).fetchall()
    return [_as_user(row) for row in rows]


def set_user_role(db_path: Path, user_id: int, role: str) -> Optional[dict]:
    if role not in ROLES:
        raise ValueError(f"Недопустимая роль: {role}")
    with connect(db_path) as connection:
        cursor = connection.execute(
            "UPDATE users SET role = ? WHERE id = ?", (role, user_id)
        )
        if cursor.rowcount == 0:
            return None
    return get_user(db_path, user_id)


def delete_user(db_path: Path, user_id: int) -> bool:
    with connect(db_path) as connection:
        connection.execute(
            "DELETE FROM sessions WHERE user_id = ?", (user_id,)
        )
        cursor = connection.execute(
            "DELETE FROM users WHERE id = ?", (user_id,)
        )
        return cursor.rowcount > 0


def change_password(
    db_path: Path, user_id: int, current_password: str,
    new_password: str, keep_token: str | None = None,
) -> None:
    """Change password after verifying the current one; other sessions end."""
    if not new_password or len(new_password) < 8:
        raise ValueError("Новый пароль должен быть не короче 8 символов")
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT password_hash FROM users WHERE id = ?", (user_id,)
        ).fetchone()
        if row is None:
            raise ValueError("Пользователь не найден")
        if not verify_password(current_password, row["password_hash"]):
            raise ValueError("Текущий пароль указан неверно")
        connection.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(new_password), user_id),
        )
        if keep_token:
            connection.execute(
                "DELETE FROM sessions WHERE user_id = ? AND token_hash != ?",
                (user_id, hash_token(keep_token)),
            )
        else:
            connection.execute(
                "DELETE FROM sessions WHERE user_id = ?", (user_id,)
            )
