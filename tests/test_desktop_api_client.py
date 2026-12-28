"""Тесты Desktop-клиента: GUI/консоль ↔ REST API через общий backend."""

import httpx
import pytest
from fastapi.testclient import TestClient

from api_client import ApiConnectionError, ApiError, DocumentApiClient
from backend.api import create_app
from backend.auth_repository import create_user
from data_source import ApiDataSource, LocalDataSource

ADMIN_PASSWORD = "Admin-pass-123"


@pytest.fixture
def api_source(tmp_path):
    """Источник данных Desktop поверх реального FastAPI-приложения."""
    db_path = tmp_path / "desktop_client.db"
    create_user(db_path, "admin", ADMIN_PASSWORD, "admin")
    app = create_app(db_path)
    with TestClient(app) as test_client:
        source = ApiDataSource("http://testserver", client=test_client)
        source.login("admin", ADMIN_PASSWORD)
        yield source


def sample(*, title="Договор №42-А", category="Договор",
           date="2026-01-15", description="Описание", status="Новый"):
    return title, category, date, description, status


def test_api_data_source_full_flow(api_source):
    source = api_source

    source.initialize()
    document_id = source.add_document(*sample())
    rows = source.get_all_documents()
    assert len(rows) == 1
    assert rows[0][0] == document_id
    assert rows[0][1] == "Договор №42-А"

    found = source.search_documents("Договор")
    assert len(found) == 1

    assert source.update_document(
        document_id, *sample(title="Изменённый", status="Проверен")
    )
    updated = source.get_all_documents()[0]
    assert updated[1] == "Изменённый"
    assert updated[5] == "Проверен"

    assert source.delete_document(document_id)
    assert source.get_all_documents() == []


def test_api_rows_keep_familiar_id_order(api_source):
    for index in range(3):
        api_source.add_document(*sample(title=f"Документ {index}"))
    rows = api_source.get_all_documents()
    assert [row[0] for row in rows] == [1, 2, 3]


def test_missing_document_returns_false(api_source):
    assert api_source.update_document(999, *sample()) is False
    assert api_source.delete_document(999) is False


def test_api_uses_server_side_filters_and_pagination(api_source):
    source = api_source
    for index in range(5):
        source.add_document(*sample(title=f"Договор {index}"))
    source.add_document(*sample(title="Счёт №7", category="Счёт"))

    assert len(source.get_all_documents()) == 6
    assert len(source.search_documents("Договор")) == 5

    api = DocumentApiClient("http://testserver", client=source.client._client)
    assert api.list_documents(limit=2, offset=0)["total"] == 6
    assert len(api.list_documents(limit=2, offset=4)["items"]) == 2


def test_api_validation_error_is_reported(api_source):
    with pytest.raises(ApiError) as error:
        api_source.add_document(*sample(date="2026-02-30"))
    assert error.value.status_code == 422


def test_unreachable_server_raises_connection_error():
    def fail(_request):
        raise httpx.ConnectError("сервер недоступен")

    client = DocumentApiClient(
        "http://127.0.0.1:9999",
        transport=httpx.MockTransport(fail),
    )
    with pytest.raises(ApiConnectionError):
        client.health()


def test_login_token_lives_in_memory_and_logout_revokes_it(api_source):
    source = api_source
    assert source.client._client.headers.get("authorization", "").startswith("Bearer ")
    assert source.current_user()["username"] == "admin"
    assert "password_hash" not in source.current_user()

    source.logout()
    assert "authorization" not in source.client._client.headers
    with pytest.raises(ApiError) as error:
        source.current_user()
    assert error.value.status_code == 401


def test_viewer_role_is_enforced_by_api_for_desktop_source(api_source):
    api_source.create_user("reader1", "Reader-pass-1", "viewer")
    api_source.logout()
    user = api_source.login("reader1", "Reader-pass-1")
    assert user["role"] == "viewer"
    assert api_source.get_all_documents() == []
    with pytest.raises(ApiError) as error:
        api_source.add_document(*sample())
    assert error.value.status_code == 403


def test_create_user_via_desktop_client_returns_safe_fields(api_source):
    created = api_source.create_user("editor1", "Editor-pass-1", "editor")
    assert created == {"id": 2, "username": "editor1", "role": "editor"}
    assert "password" not in str(created)
    users = api_source.list_users()
    assert [user["username"] for user in users] == ["admin", "editor1"]


# ---------------------------------------------------------------------------
# Stage 5: вложения через Desktop API-клиент и источник данных
# ---------------------------------------------------------------------------

def test_attachment_flow_via_desktop_api_source(api_source, tmp_path):
    source = api_source
    source.initialize()
    document_id = source.add_document(*sample())
    content = b"%PDF-1.4 desktop attachment"
    file_path = tmp_path / "Договор №42.pdf"
    file_path.write_bytes(content)

    created = source.upload_attachment(document_id, str(file_path))
    assert created["document_id"] == document_id
    assert created["filename"] == "Договор №42.pdf"
    assert created["content_type"] == "application/pdf"
    assert created["size_bytes"] == len(content)
    assert created["uploaded_by"] == "admin"
    assert "stored_name" not in created

    listed = source.list_attachments(document_id)
    assert listed == [created]
    assert source.download_attachment(document_id, created["id"]) == content

    storage = tmp_path / "storage"
    stored = [path for path in storage.iterdir() if path.is_file()]
    assert len(stored) == 1
    assert stored[0].read_bytes() == content
    assert stored[0].name != file_path.name

    source.delete_attachment(document_id, created["id"])
    assert source.list_attachments(document_id) == []
    assert [path for path in storage.iterdir() if path.is_file()] == []
    with pytest.raises(ApiError) as error:
        source.download_attachment(document_id, created["id"])
    assert error.value.status_code == 404

    # Документ остался на месте.
    assert len(source.get_all_documents()) == 1


def test_attachment_validation_errors_are_reported_by_desktop_source(api_source, tmp_path):
    source = api_source
    document_id = source.add_document(*sample())

    bad_file = tmp_path / "virus.exe"
    bad_file.write_bytes(b"not allowed")
    with pytest.raises(ApiError) as error:
        source.upload_attachment(document_id, str(bad_file))
    assert error.value.status_code == 400

    empty_file = tmp_path / "empty.txt"
    empty_file.write_bytes(b"")
    with pytest.raises(ApiError) as error:
        source.upload_attachment(document_id, str(empty_file))
    assert error.value.status_code == 400

    assert source.list_attachments(document_id) == []


def test_viewer_attachment_permissions_are_enforced_by_api_for_desktop(api_source, tmp_path):
    source = api_source
    document_id = source.add_document(*sample())
    file_path = tmp_path / "shared.txt"
    file_path.write_text("shared", encoding="utf-8")
    created = source.upload_attachment(document_id, str(file_path))

    source.create_user("reader1", "Reader-pass-1", "viewer")
    source.logout()
    user = source.login("reader1", "Reader-pass-1")
    assert user["role"] == "viewer"

    assert source.list_attachments(document_id)[0]["filename"] == "shared.txt"
    assert source.download_attachment(document_id, created["id"]) == b"shared"

    with pytest.raises(ApiError) as error:
        source.upload_attachment(document_id, str(file_path))
    assert error.value.status_code == 403
    with pytest.raises(ApiError) as error:
        source.delete_attachment(document_id, created["id"])
    assert error.value.status_code == 403

    # Вложение не удалено попыткой viewer.
    assert len(source.list_attachments(document_id)) == 1


def test_deleting_document_via_desktop_source_removes_attachment_file(api_source, tmp_path):
    source = api_source
    document_id = source.add_document(*sample())
    file_path = tmp_path / "to-delete.pdf"
    file_path.write_bytes(b"file to remove")
    created = source.upload_attachment(document_id, str(file_path))
    assert source.delete_document(document_id) is True
    storage = tmp_path / "storage"
    assert [path for path in storage.iterdir() if path.is_file()] == []
    with pytest.raises(ApiError) as error:
        source.download_attachment(document_id, created["id"])
    assert error.value.status_code == 404


def test_attachment_download_requires_valid_session(api_source, tmp_path):
    source = api_source
    document_id = source.add_document(*sample())
    file_path = tmp_path / "auth.txt"
    file_path.write_text("auth", encoding="utf-8")
    created = source.upload_attachment(document_id, str(file_path))
    source.logout()
    with pytest.raises(ApiError) as error:
        source.download_attachment(document_id, created["id"])
    assert error.value.status_code == 401


def test_local_source_declares_no_attachment_support():
    source = LocalDataSource()
    assert source.supports_attachments is False
    with pytest.raises(NotImplementedError):
        source.list_attachments(1)
    with pytest.raises(NotImplementedError):
        source.upload_attachment(1, "file.txt")
    with pytest.raises(NotImplementedError):
        source.download_attachment(1, 1)
    with pytest.raises(NotImplementedError):
        source.delete_attachment(1, 1)


# ---------------------------------------------------------------------------
# Stage 5.1: очистка Bearer-токена при ошибке выхода, stats-эндпоинт
# ---------------------------------------------------------------------------

def test_logout_clears_bearer_token_even_on_api_error():
    seen_headers = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(request.headers.get("authorization"))
        return httpx.Response(500, json={"detail": "boom"})

    client = DocumentApiClient(
        "http://127.0.0.1:9999", transport=httpx.MockTransport(handler)
    )
    client.set_token("secret-token")
    with pytest.raises(ApiError) as error:
        client.logout()
    assert error.value.status_code == 500
    assert "authorization" not in client._client.headers
    assert seen_headers == ["Bearer secret-token"]
    client.close()


def test_logout_clears_bearer_token_on_connection_error():
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.headers.get("authorization"))
        raise httpx.ConnectError("server down")

    client = DocumentApiClient(
        "http://127.0.0.1:9999", transport=httpx.MockTransport(handler)
    )
    client.set_token("secret-token")
    with pytest.raises(ApiConnectionError):
        client.logout()
    assert "authorization" not in client._client.headers
    assert calls == ["Bearer secret-token"]
    # Повторный logout уже не отправляет старый токен.
    with pytest.raises(ApiConnectionError):
        client.logout()
    assert calls == ["Bearer secret-token", None]
    client.close()


def test_document_stats_is_available_via_desktop_client(api_source):
    source = api_source
    source.add_document(*sample(title="Договор", category="Договор", status="Новый"))
    source.add_document(*sample(title="Счёт", category="Счёт", status="Проверен"))
    source.add_document(*sample(title="Отчёт", category="Отчёт", status="Проверен"))
    stats = source.client.document_stats()
    assert stats["total"] == 3
    assert stats["status_counts"] == [
        {"value": "Новый", "count": 1},
        {"value": "Проверен", "count": 2},
    ]
    assert stats["categories"] == ["Договор", "Отчёт", "Счёт"]
    assert stats["statuses"] == ["Новый", "Проверен"]
