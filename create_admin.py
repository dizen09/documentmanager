"""Создание первого администратора (запускается вручную из терминала).

Публичной регистрации нет. Скрипт отказывается работать, если в базе уже
есть хотя бы один пользователь, — новых пользователей создаёт администратор
через Web-интерфейс.
"""

import getpass
from pathlib import Path

from backend import config
from backend.auth_repository import (
    count_users,
    create_user,
    initialize_auth_tables,
)

MIN_PASSWORD_LENGTH = 8


def main(db_path: Path | None = None) -> int:
    """Создаёт первого администратора. Возвращает код завершения."""
    target = Path(db_path) if db_path is not None else config.DB_PATH
    initialize_auth_tables(target)
    if count_users(target) > 0:
        print("Пользователи уже существуют. Новых пользователей создаёт "
              "администратор через интерфейс.")
        return 1

    print("Создание первого администратора DocumentManager.")
    username = input("Логин: ").strip()
    password = getpass.getpass("Пароль: ")
    confirmation = getpass.getpass("Повторите пароль: ")

    if not username:
        print("Логин не может быть пустым.")
        return 1
    if password != confirmation:
        print("Пароли не совпадают.")
        return 1
    if len(password) < MIN_PASSWORD_LENGTH:
        print(f"Пароль должен содержать не менее {MIN_PASSWORD_LENGTH} символов.")
        return 1

    try:
        user = create_user(target, username, password, "admin")
    except ValueError as exc:
        print(f"Ошибка: {exc}")
        return 1
    print(f"Администратор '{user['username']}' создан (ID {user['id']}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
