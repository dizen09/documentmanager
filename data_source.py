"""Единый источник данных для Desktop-клиента.

Интерфейс (GUI и консоль) работает с этим слоем и не знает, находятся
данные в локальной SQLite или на сервере. Контракт методов повторяет
функции database.py, поэтому существующая логика интерфейсов сохраняется.
"""

import sqlite3
from pathlib import Path
from typing import Any, Optional, Sequence

import database
from api_client import ApiError, DocumentApiClient

DOCUMENT_FIELDS = ("title", "category", "date", "description", "status")


def row_from_api(item: dict) -> tuple:
    """Преобразует JSON документа в кортеж, ожидаемый интерфейсом."""
    return (
        item["id"], item["title"], item["category"],
        item["date"], item["description"], item["status"],
    )


class LocalDataSource:
    """Прямая работа с SQLite (режим совместимости)."""

    name = "Локальная SQLite"
    supports_attachments = False

    def initialize(self) -> None:
        database.initialize_database()

    def login(self, username: str, password: str) -> dict:
        # Локальный режим исторически не требует входа.
        return {"id": 0, "username": username or "local", "role": "admin"}

    def logout(self) -> None:
        return None

    def current_user(self) -> dict:
        return {"id": 0, "username": "local", "role": "admin"}

    def list_users(self) -> list[dict]:
        return []

    def create_user(self, username: str, password: str, role: str) -> dict:
        raise NotImplementedError("Пользователи доступны только через API")

    def get_all_documents(self) -> Sequence[Sequence[Any]]:
        return database.get_all_documents()

    def search_documents(self, keyword: str) -> Sequence[Sequence[Any]]:
        return database.search_documents(keyword)

    def add_document(self, *data: str) -> int:
        return database.add_document(*data)

    def update_document(self, document_id: int, *data: str) -> bool:
        return database.update_document(document_id, *data)

    def delete_document(self, document_id: int) -> bool:
        """Удаляет документ и, если есть таблица вложений, их файлы.

        Вложения создаются только через API, но документ с ними можно
        удалить и в режиме --local. Метаданные удаляются каскадно
        (PRAGMA foreign_keys включён в database.get_connection), а файлы
        в storage/ нужно убрать здесь, чтобы не оставалось «сирот».
        """
        stored_names = self._local_attachment_names(document_id)
        if not database.delete_document(document_id):
            return False
        if stored_names:
            # Импорт локальный: backend.attachments не требует FastAPI.
            from backend.attachments import remove_stored_file
            from backend.config import resolve_storage_path

            storage_dir = resolve_storage_path(Path(database.DB_NAME))
            for stored_name in stored_names:
                remove_stored_file(storage_dir, stored_name)
        return True

    @staticmethod
    def _local_attachment_names(document_id: int) -> list[str]:
        """Имена файлов вложений из SQLite; пусто, если таблицы ещё нет."""
        connection = sqlite3.connect(database.DB_NAME)
        try:
            exists = connection.execute(
                "SELECT 1 FROM sqlite_master "
                "WHERE type = 'table' AND name = 'attachments'"
            ).fetchone()
            if exists is None:
                return []
            rows = connection.execute(
                "SELECT stored_name FROM attachments WHERE document_id = ?",
                (document_id,),
            ).fetchall()
            return [row[0] for row in rows]
        finally:
            connection.close()

    def list_attachments(self, document_id: int) -> list[dict]:
        raise NotImplementedError("Вложения доступны только через REST API")

    def upload_attachment(self, document_id: int, file_path: str) -> dict:
        raise NotImplementedError("Вложения доступны только через REST API")

    def download_attachment(self, document_id: int,
                            attachment_id: int) -> bytes:
        raise NotImplementedError("Вложения доступны только через REST API")

    def delete_attachment(self, document_id: int,
                          attachment_id: int) -> None:
        raise NotImplementedError("Вложения доступны только через REST API")


class ApiDataSource:
    """Работа через REST API — общий backend для Desktop и Web."""

    name = "REST API"
    supports_attachments = True

    def __init__(self, base_url: str,
                 transport: Optional[Any] = None,
                 client: Optional[Any] = None) -> None:
        self.client = DocumentApiClient(
            base_url, transport=transport, client=client
        )

    def initialize(self) -> None:
        self.client.health()

    def login(self, username: str, password: str) -> dict:
        """Вход: токен живёт только в памяти API-клиента."""
        return self.client.login(username, password)

    def logout(self) -> None:
        self.client.logout()

    def current_user(self) -> dict:
        return self.client.me()

    def list_users(self) -> list[dict]:
        return self.client.list_users()

    def create_user(self, username: str, password: str, role: str) -> dict:
        return self.client.create_user(username, password, role)

    def set_user_role(self, user_id: int, role: str) -> dict:
        return self.client.set_user_role(user_id, role)

    def delete_user(self, user_id: int) -> None:
        self.client.delete_user(user_id)

    def revoke_user_sessions(self, user_id: int) -> dict:
        return self.client.revoke_user_sessions(user_id)

    def get_all_documents(self) -> Sequence[Sequence[Any]]:
        rows = [row_from_api(item)
                for item in self.client.iter_all_documents()]
        # API отдаёт записи в порядке id DESC; в интерфейсе сохраняем
        # привычный порядок по возрастанию ID.
        return sorted(rows, key=lambda row: row[0])

    def search_documents(self, keyword: str) -> Sequence[Sequence[Any]]:
        rows = [row_from_api(item)
                for item in self.client.iter_all_documents(search=keyword)]
        return sorted(rows, key=lambda row: row[0])

    def add_document(self, *data: str) -> int:
        payload = dict(zip(DOCUMENT_FIELDS, data))
        item = self.client.create_document(payload)
        return item["id"]

    def update_document(self, document_id: int, *data: str) -> bool:
        payload = dict(zip(DOCUMENT_FIELDS, data))
        try:
            self.client.update_document(document_id, payload)
            return True
        except ApiError as exc:
            if exc.status_code == 404:
                return False
            raise

    def delete_document(self, document_id: int) -> bool:
        try:
            self.client.delete_document(document_id)
            return True
        except ApiError as exc:
            if exc.status_code == 404:
                return False
            raise

    # ------------------------------------------------------------------
    # Вложения документов
    # ------------------------------------------------------------------

    def list_attachments(self, document_id: int) -> list[dict]:
        return self.client.list_attachments(document_id)

    def upload_attachment(self, document_id: int, file_path: str) -> dict:
        """Читает выбранный файл и отправляет его через API."""
        path = Path(file_path)
        return self.client.upload_attachment(
            document_id, path.name, path.read_bytes()
        )

    def download_attachment(self, document_id: int,
                            attachment_id: int) -> bytes:
        return self.client.download_attachment(document_id, attachment_id)

    def delete_attachment(self, document_id: int,
                          attachment_id: int) -> None:
        self.client.delete_attachment(document_id, attachment_id)
