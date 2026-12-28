"""Integration tests for the first DocumentManager REST API version."""

from contextlib import contextmanager
from datetime import date

from fastapi.testclient import TestClient

from backend.api import create_app
from backend.auth_repository import create_user

ADMIN_PASSWORD = "Admin-pass-123"


@contextmanager
def make_client(tmp_path, db_name="api_test.db", *, with_admin=True):
    """TestClient с созданным администратором (сессия в cookie)."""
    db_path = tmp_path / db_name
    if with_admin:
        create_user(db_path, "admin", ADMIN_PASSWORD, "admin")
    app = create_app(db_path)
    with TestClient(app) as client:
        if with_admin:
            response = client.post(
                "/api/v1/auth/login",
                json={"username": "admin", "password": ADMIN_PASSWORD},
            )
            assert response.status_code == 200
            # Cookie-аутентификация: изменяющие запросы должны подтверждать
            # источник (как это делает браузер заголовком Origin).
            client.headers["Origin"] = "http://testserver"
        yield client


def sample_document(**overrides):
    data = {
        "title": "Договор №42-А",
        "category": "Договор",
        "date": date.today().isoformat(),
        "description": "Тестовый документ",
        "status": "Новый",
    }
    data.update(overrides)
    return data


def test_health_endpoint(tmp_path):
    with make_client(tmp_path, with_admin=False) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_create_read_update_delete_flow(tmp_path):
    with make_client(tmp_path) as client:
        created = client.post("/api/v1/documents", json=sample_document())
        assert created.status_code == 201
        document_id = created.json()["id"]
        assert created.json()["title"] == "Договор №42-А"

        fetched = client.get(f"/api/v1/documents/{document_id}")
        assert fetched.status_code == 200

        updated_data = sample_document(title="Обновлённый договор", status="Проверен")
        updated = client.put(f"/api/v1/documents/{document_id}", json=updated_data)
        assert updated.status_code == 200
        assert updated.json()["title"] == "Обновлённый договор"

        deleted = client.delete(f"/api/v1/documents/{document_id}")
        assert deleted.status_code == 204
        assert client.get(f"/api/v1/documents/{document_id}").status_code == 404


def test_list_search_filters_and_pagination(tmp_path):
    with make_client(tmp_path) as client:
        client.post("/api/v1/documents", json=sample_document())
        client.post("/api/v1/documents", json=sample_document(
            title="Счёт №7", category="Счёт", status="В работе"
        ))
        response = client.get(
            "/api/v1/documents",
            params={"search": "Договор", "category": "Договор", "limit": 1, "offset": 0},
        )
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert len(response.json()["items"]) == 1


def test_invalid_date_is_rejected(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post(
            "/api/v1/documents", json=sample_document(date="2026-02-30")
        )
    assert response.status_code == 422


def test_empty_required_field_is_rejected(tmp_path):
    with make_client(tmp_path) as client:
        response = client.post(
            "/api/v1/documents", json=sample_document(title="   ")
        )
    assert response.status_code == 422


def test_missing_document_returns_404(tmp_path):
    with make_client(tmp_path) as client:
        response = client.get("/api/v1/documents/999")
    assert response.status_code == 404


def test_sql_like_wildcards_are_treated_as_text(tmp_path):
    with make_client(tmp_path) as client:
        client.post("/api/v1/documents", json=sample_document(title="100% готово"))
        response = client.get("/api/v1/documents", params={"search": "%"})
    assert response.status_code == 200
    assert response.json()["total"] == 1


def test_api_reuses_existing_database_without_resetting_data(tmp_path):
    import sqlite3

    db_path = tmp_path / "existing_documents.db"
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """CREATE TABLE documents (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL,
                date TEXT NOT NULL,
                description TEXT,
                status TEXT NOT NULL
            )"""
        )
        connection.execute(
            """INSERT INTO documents
               (title, category, date, description, status)
               VALUES (?, ?, ?, ?, ?)""",
            ("Существующая запись", "Отчёт", "2026-03-28", "Не трогать", "Проверен"),
        )

    with make_client(tmp_path, "existing_documents.db") as client:
        response = client.get("/api/v1/documents")

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["title"] == "Существующая запись"


# ---------------------------------------------------------------------------
# Stage 5.1: агрегированная статистика документов
# ---------------------------------------------------------------------------

def test_document_stats_endpoint_aggregates_in_sql(tmp_path):
    with make_client(tmp_path) as client:
        empty = client.get("/api/v1/documents/stats")
        assert empty.status_code == 200
        assert empty.json() == {
            "total": 0, "status_counts": [], "categories": [], "statuses": [],
        }
        for payload in (
            sample_document(title="A", category="Договор", status="Новый"),
            sample_document(title="B", category="Счёт", status="Проверен"),
            sample_document(title="C", category="Договор", status="Проверен"),
            sample_document(title="D", category="Отчёт", status="В работе"),
        ):
            assert client.post("/api/v1/documents", json=payload).status_code == 201
        stats = client.get("/api/v1/documents/stats")
        assert stats.status_code == 200
        assert stats.json() == {
            "total": 4,
            "status_counts": [
                {"value": "В работе", "count": 1},
                {"value": "Новый", "count": 1},
                {"value": "Проверен", "count": 2},
            ],
            "categories": ["Договор", "Отчёт", "Счёт"],
            "statuses": ["В работе", "Новый", "Проверен"],
        }


def test_document_stats_requires_auth_and_is_available_to_viewer(tmp_path):
    with make_client(tmp_path, with_admin=False) as client:
        assert client.get("/api/v1/documents/stats").status_code == 401
    with make_client(tmp_path, "stats_roles.db") as client:
        create_user(tmp_path / "stats_roles.db", "reader", "Reader-pass-1", "viewer")
        client.post("/api/v1/documents", json=sample_document())
        assert client.post("/api/v1/auth/logout").status_code == 200
        assert client.post(
            "/api/v1/auth/login",
            json={"username": "reader", "password": "Reader-pass-1"},
        ).status_code == 200
        response = client.get("/api/v1/documents/stats")
    assert response.status_code == 200
    assert response.json()["total"] == 1
