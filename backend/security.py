"""Примитивы безопасности на стандартной библиотеке Python.

Пароли: PBKDF2-HMAC-SHA256 с уникальной солью.
Токены: secrets.token_urlsafe; в БД хранится только SHA-256 хеш.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

PBKDF2_ITERATIONS = 200_000
PBKDF2_MIN_ITERATIONS = 100_000
PBKDF2_MAX_ITERATIONS = 2_000_000
SALT_BYTES = 16
HASH_BYTES = 32
SESSION_TTL_SECONDS = 8 * 60 * 60
COOKIE_NAME = "dm_session"


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Возвращает строку вида pbkdf2_sha256$iterations$salt$hash."""
    if salt is None:
        salt = secrets.token_bytes(SALT_BYTES)
    digest = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """Проверяет пароль против сохранённого хеша.

    Итерации из сохранённой строки ограничены: слишком слабые хеши не
    принимаются, а завышенное значение не приводит к DoS через PBKDF2.
    """
    try:
        algorithm, iterations_text, salt_hex, hash_hex = stored.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        if not iterations_text.isascii() or not iterations_text.isdigit():
            return False
        iterations = int(iterations_text)
        if not PBKDF2_MIN_ITERATIONS <= iterations <= PBKDF2_MAX_ITERATIONS:
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
        if len(salt) != SALT_BYTES or len(expected) != HASH_BYTES:
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), salt, iterations
        )
        return hmac.compare_digest(digest, expected)
    except (ValueError, TypeError):
        return False


def generate_token() -> str:
    """Генерирует случайный сессионный токен."""
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    """Хеш токена для хранения в SQLite."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def expiry_iso(ttl_seconds: int = SESSION_TTL_SECONDS) -> str:
    """Время истечения сессии в ISO-формате UTC."""
    return (datetime.now(timezone.utc) + timedelta(seconds=ttl_seconds)).isoformat()


def is_expired(expires_at: str) -> bool:
    """Проверяет, истекла ли сессия."""
    try:
        expires = datetime.fromisoformat(expires_at)
    except (ValueError, TypeError):
        return True
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) >= expires
