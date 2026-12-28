"""HTTP-клиент REST API DocumentManager.

Desktop-приложение обращается к серверу через этот модуль и не работает
с SQLite напрямую (кроме явно выбранного локального режима).
"""

from typing import Any, Optional

import httpx

API_PREFIX = "/api/v1"
DEFAULT_BASE_URL = "http://127.0.0.1:8000"


class ApiError(Exception):
    """Ошибка ответа API."""

    def __init__(self, message: str, status_code: Optional[int] = None,
                 detail: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.detail = detail


class ApiConnectionError(ApiError):
    """Сервер недоступен или запрос не удалось выполнить."""


class DocumentApiClient:
    """Клиент для документов шаблона /api/v1."""

    def __init__(self, base_url: str = DEFAULT_BASE_URL,
                 timeout: float = 5.0,
                 transport: Optional[httpx.BaseTransport] = None,
                 client: Optional[Any] = None) -> None:
        self.base_url = base_url.rstrip("/")
        if client is not None:
            # Позволяет тестировать клиент на TestClient без реального сервера.
            self._client = client
        elif transport is not None:
            self._client = httpx.Client(
                transport=transport, base_url=self.base_url, timeout=timeout
            )
        else:
            self._client = httpx.Client(base_url=self.base_url, timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def set_token(self, token: str) -> None:
        """Устанавливает Bearer-токен для Desktop-клиента."""
        self._client.headers["Authorization"] = f"Bearer {token}"

    def clear_token(self) -> None:
        self._client.headers.pop("Authorization", None)

    # ------------------------------------------------------------------
    # Аутентификация и пользователи
    # ------------------------------------------------------------------

    def login(self, username: str, password: str) -> dict:
        """Вход; токен сохраняется только в памяти клиента."""
        response = self._request(
            "POST", f"{API_PREFIX}/auth/login",
            json={"username": username, "password": password},
        )
        payload = response.json()
        self.set_token(payload["token"])
        return payload["user"]

    def logout(self) -> None:
        """Отзывает сессию; токен очищается даже при ошибке запроса."""
        try:
            self._request("POST", f"{API_PREFIX}/auth/logout")
        finally:
            self.clear_token()

    def me(self) -> dict:
        return self._request("GET", f"{API_PREFIX}/auth/me").json()

    def list_users(self) -> list[dict]:
        return self._request("GET", f"{API_PREFIX}/users").json()

    def create_user(self, username: str, password: str, role: str) -> dict:
        return self._request(
            "POST", f"{API_PREFIX}/users",
            json={"username": username, "password": password, "role": role},
        ).json()

    def set_user_role(self, user_id: int, role: str) -> dict:
        return self._request(
            "PATCH", f"{API_PREFIX}/users/{user_id}/role",
            json={"role": role},
        ).json()

    def delete_user(self, user_id: int) -> None:
        self._request("DELETE", f"{API_PREFIX}/users/{user_id}")

    def revoke_user_sessions(self, user_id: int) -> dict:
        return self._request(
            "DELETE", f"{API_PREFIX}/users/{user_id}/sessions"
        ).json()

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = self._client.request(method, path, **kwargs)
        except httpx.RequestError as exc:
            raise ApiConnectionError(
                f"Не удалось связаться с сервером {self.base_url}: {exc}"
            ) from exc

        if response.status_code >= 400:
            try:
                payload = response.json()
                detail = payload.get("detail", payload)
            except ValueError:
                detail = response.text
            if isinstance(detail, list):
                detail = "; ".join(
                    str(item.get("msg", item)) if isinstance(item, dict)
                    else str(item)
                    for item in detail
                )
            raise ApiError(
                f"Ошибка API ({response.status_code}): {detail}",
                status_code=response.status_code,
                detail=detail,
            )
        return response

    def health(self) -> dict:
        """Проверка доступности сервера."""
        return self._request("GET", "/health").json()

    def list_documents(self, *, search: Optional[str] = None,
                       category: Optional[str] = None,
                       status: Optional[str] = None,
                       limit: int = 200,
                       offset: int = 0) -> dict:
        """Возвращает страницу документов и общее количество."""
        params: dict[str, Any] = {"limit": limit, "offset": offset}
        if search:
            params["search"] = search
        if category:
            params["category"] = category
        if status:
            params["status"] = status
        return self._request("GET", f"{API_PREFIX}/documents",
                             params=params).json()

    def iter_all_documents(self, *, search: Optional[str] = None,
                           page_size: int = 200) -> list[dict]:
        """Загружает все подходящие документы с учётом пагинации."""
        items: list[dict] = []
        offset = 0
        while True:
            page = self.list_documents(
                search=search, limit=page_size, offset=offset
            )
            batch = page["items"]
            items.extend(batch)
            if len(batch) < page_size or offset + len(batch) >= page["total"]:
                break
            offset += len(batch)
        return items

    def document_stats(self) -> dict:
        """Агрегированная статистика по документам (без выкачивания всех)."""
        return self._request("GET", f"{API_PREFIX}/documents/stats").json()

    def get_document(self, document_id: int) -> dict:
        return self._request("GET", f"{API_PREFIX}/documents/{document_id}").json()

    def create_document(self, data: dict) -> dict:
        return self._request("POST", f"{API_PREFIX}/documents", json=data).json()

    def update_document(self, document_id: int, data: dict) -> dict:
        return self._request(
            "PUT", f"{API_PREFIX}/documents/{document_id}", json=data
        ).json()

    def delete_document(self, document_id: int) -> None:
        self._request("DELETE", f"{API_PREFIX}/documents/{document_id}")

    # ------------------------------------------------------------------
    # Вложения документов
    # ------------------------------------------------------------------

    def list_attachments(self, document_id: int) -> list[dict]:
        return self._request(
            "GET", f"{API_PREFIX}/documents/{document_id}/attachments"
        ).json()

    def upload_attachment(self, document_id: int, filename: str,
                          content: bytes) -> dict:
        """Загружает файл как raw-body; имя передаётся в query-параметре."""
        return self._request(
            "POST",
            f"{API_PREFIX}/documents/{document_id}/attachments",
            params={"filename": filename},
            content=content,
            headers={"Content-Type": "application/octet-stream"},
        ).json()

    def download_attachment(self, document_id: int,
                            attachment_id: int) -> bytes:
        return self._request(
            "GET",
            f"{API_PREFIX}/documents/{document_id}/attachments/"
            f"{attachment_id}/download",
        ).content

    def delete_attachment(self, document_id: int, attachment_id: int) -> None:
        self._request(
            "DELETE",
            f"{API_PREFIX}/documents/{document_id}/attachments/"
            f"{attachment_id}",
        )
