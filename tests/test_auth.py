"""Stage 4: аутентификация, сессии, роли и управление пользователями."""

import builtins
import hashlib
import sqlite3
from datetime import date
from unittest import mock

import pytest
from fastapi.testclient import TestClient

import create_admin
from backend import config as backend_config
from backend.api import create_app
from backend.auth_repository import (
    authenticate,
    count_users,
    create_user,
    get_user_by_username,
)
from backend.login_throttle import LoginRateLimiter
from backend.security import (
    PBKDF2_MAX_ITERATIONS,
    PBKDF2_MIN_ITERATIONS,
    hash_password,
    hash_token,
    generate_token,
    is_expired,
    verify_password,
)

ADMIN_PASSWORD = "Admin-pass-123"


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


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def make_app(tmp_path, name="auth_test.db", *, with_admin=True):
    db_path = tmp_path / name
    if with_admin:
        create_user(db_path, "admin", ADMIN_PASSWORD, "admin")
    return create_app(db_path), db_path


def login(client, username, password):
    return client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )


def token_for(client, username, password):
    response = login(client, username, password)
    assert response.status_code == 200, response.text
    return response.json()["token"]


def create_user_via_admin(client, admin_headers, username, role, password="User-pass-123"):
    response = client.post(
        "/api/v1/users",
        json={"username": username, "password": password, "role": role},
        headers=admin_headers,
    )
    assert response.status_code == 201, response.text
    return response.json()


# ---------------------------------------------------------------------------
# Хеширование паролей и токенов
# ---------------------------------------------------------------------------

def test_password_hashing_uses_unique_salt_and_verifies():
    first = hash_password("Strong-pass-1")
    second = hash_password("Strong-pass-1")
    assert first != second
    assert first.startswith("pbkdf2_sha256$")
    assert verify_password("Strong-pass-1", first)
    assert verify_password("Strong-pass-1", second)
    assert not verify_password("wrong", first)
    assert not verify_password("Strong-pass-1", "not-a-valid-hash")
    assert not verify_password("Strong-pass-1", "")


def test_token_generation_and_expiration_helpers():
    token = generate_token()
    assert len(token) >= 40
    assert token != generate_token()
    assert hash_token(token) != token
    assert len(hash_token(token)) == 64
    assert is_expired("2000-01-01T00:00:00+00:00")
    assert not is_expired("2999-01-01T00:00:00+00:00")
    assert is_expired("not-a-date")


# ---------------------------------------------------------------------------
# Доступ без авторизации
# ---------------------------------------------------------------------------

def test_documents_and_users_require_authentication(tmp_path):
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/v1/documents").status_code == 401
        assert client.get("/api/v1/documents/1").status_code == 401
        assert client.post("/api/v1/documents", json=sample_document()).status_code == 401
        assert client.put("/api/v1/documents/1", json=sample_document()).status_code == 401
        assert client.delete("/api/v1/documents/1").status_code == 401
        assert client.get("/api/v1/users").status_code == 401
        assert client.post(
            "/api/v1/users",
            json={"username": "x", "password": "Password1", "role": "viewer"},
        ).status_code == 401
        assert client.get("/api/v1/auth/me").status_code == 401
        assert client.patch("/api/v1/users/1/role", json={"role": "viewer"}).status_code == 401
        assert client.delete("/api/v1/users/1").status_code == 401
        assert client.delete("/api/v1/users/1/sessions").status_code == 401

        # health остаётся публичным и не раскрывает документы
        health = client.get("/health")
        assert health.status_code == 200
        assert "items" not in health.json()


def test_invalid_bearer_token_is_rejected(tmp_path):
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        response = client.get("/api/v1/documents", headers=bearer("garbage"))
    assert response.status_code == 401


# ---------------------------------------------------------------------------
# Вход, cookie, хранение токена
# ---------------------------------------------------------------------------

def test_login_sets_httponly_cookie_and_stores_only_token_hash(tmp_path):
    app, db_path = make_app(tmp_path)
    with TestClient(app) as client:
        response = login(client, "admin", ADMIN_PASSWORD)
        assert response.status_code == 200
        payload = response.json()
        token = payload["token"]
        assert payload["user"] == {"id": 1, "username": "admin", "role": "admin"}

        set_cookie = response.headers.get("set-cookie", "")
        assert "dm_session=" in set_cookie
        assert "HttpOnly" in set_cookie
        assert "samesite=lax" in set_cookie.lower()
        assert token in set_cookie

        # В базе хранится только хеш токена и хеш пароля.
        with sqlite3.connect(db_path) as connection:
            stored_hash = connection.execute(
                "SELECT token_hash FROM sessions"
            ).fetchone()[0]
            password_hash = connection.execute(
                "SELECT password_hash FROM users WHERE username = 'admin'"
            ).fetchone()[0]
            raw_values = [
                str(value)
                for row in connection.execute("SELECT * FROM sessions")
                for value in row
            ]
        assert stored_hash == hash_token(token)
        assert stored_hash != token
        assert all(token not in value for value in raw_values)
        assert password_hash != ADMIN_PASSWORD
        assert ADMIN_PASSWORD not in password_hash
        assert password_hash.startswith("pbkdf2_sha256$")

        # Cookie работает для последующих запросов.
        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["username"] == "admin"
        assert client.get("/api/v1/documents").status_code == 200


def test_wrong_password_unknown_user_and_sql_injection_attempt(tmp_path):
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        for username, password in [
            ("admin", "wrong-password"),
            ("unknown", ADMIN_PASSWORD),
            ("' OR '1'='1", "' OR '1'='1"),
        ]:
            response = login(client, username, password)
            assert response.status_code == 401
            assert response.json()["detail"] == "Неверный логин или пароль"
            assert "token" not in response.json()
        assert client.get("/api/v1/documents").status_code == 401


def test_bearer_token_works_and_logout_revokes_only_its_session(tmp_path):
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        first = token_for(client, "admin", ADMIN_PASSWORD)
        second = token_for(client, "admin", ADMIN_PASSWORD)
        client.cookies.clear()

        assert client.get("/api/v1/auth/me", headers=bearer(first)).status_code == 200
        assert client.get("/api/v1/documents", headers=bearer(first)).status_code == 200

        logout = client.post("/api/v1/auth/logout", headers=bearer(first))
        assert logout.status_code == 200
        assert client.get("/api/v1/auth/me", headers=bearer(first)).status_code == 401
        assert client.get("/api/v1/documents", headers=bearer(first)).status_code == 401

        # Вторая сессия того же пользователя продолжает работать.
        assert client.get("/api/v1/auth/me", headers=bearer(second)).status_code == 200


def test_cookie_logout_clears_session(tmp_path):
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        assert login(client, "admin", ADMIN_PASSWORD).status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 200
        # Без Origin/Referer cookie-запрос отклоняется, сессия остаётся.
        assert client.post("/api/v1/auth/logout").status_code == 403
        assert client.get("/api/v1/auth/me").status_code == 200
        assert client.post(
            "/api/v1/auth/logout", headers={"Origin": "http://testserver"}
        ).status_code == 200
        assert client.get("/api/v1/auth/me").status_code == 401
        assert client.get("/api/v1/documents").status_code == 401


def test_expired_session_is_rejected_and_removed(tmp_path):
    app, db_path = make_app(tmp_path)
    with TestClient(app) as client:
        token = token_for(client, "admin", ADMIN_PASSWORD)
        client.cookies.clear()
        with sqlite3.connect(db_path) as connection:
            connection.execute(
                "UPDATE sessions SET expires_at = '2000-01-01T00:00:00+00:00'"
            )
            connection.commit()

        assert client.get("/api/v1/documents", headers=bearer(token)).status_code == 401
        with sqlite3.connect(db_path) as connection:
            assert connection.execute("SELECT COUNT(*) FROM sessions").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# Роли
# ---------------------------------------------------------------------------

def test_viewer_can_read_but_cannot_modify_documents_or_users(tmp_path):
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        admin_headers = bearer(token_for(client, "admin", ADMIN_PASSWORD))
        created = client.post(
            "/api/v1/documents", json=sample_document(), headers=admin_headers
        )
        assert created.status_code == 201
        document_id = created.json()["id"]
        create_user_via_admin(client, admin_headers, "viewer1", "viewer")

        viewer_headers = bearer(token_for(client, "viewer1", "User-pass-123"))
        assert client.get("/api/v1/auth/me", headers=viewer_headers).json()["role"] == "viewer"
        assert client.get("/api/v1/documents", headers=viewer_headers).status_code == 200
        assert client.get(
            f"/api/v1/documents/{document_id}", headers=viewer_headers
        ).status_code == 200

        assert client.post(
            "/api/v1/documents", json=sample_document(), headers=viewer_headers
        ).status_code == 403
        assert client.put(
            f"/api/v1/documents/{document_id}",
            json=sample_document(title="Нельзя"),
            headers=viewer_headers,
        ).status_code == 403
        assert client.delete(
            f"/api/v1/documents/{document_id}", headers=viewer_headers
        ).status_code == 403
        assert client.get("/api/v1/users", headers=viewer_headers).status_code == 403
        assert client.post(
            "/api/v1/users",
            json={"username": "hack", "password": "Password1", "role": "admin"},
            headers=viewer_headers,
        ).status_code == 403

        # Документ не изменился попытками viewer.
        still = client.get(
            f"/api/v1/documents/{document_id}", headers=viewer_headers
        ).json()
        assert still["title"] == "Договор №42-А"


def test_editor_can_manage_documents_but_not_users(tmp_path):
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        admin_headers = bearer(token_for(client, "admin", ADMIN_PASSWORD))
        create_user_via_admin(client, admin_headers, "editor1", "editor")
        editor_headers = bearer(token_for(client, "editor1", "User-pass-123"))

        created = client.post(
            "/api/v1/documents", json=sample_document(), headers=editor_headers
        )
        assert created.status_code == 201
        document_id = created.json()["id"]
        updated = client.put(
            f"/api/v1/documents/{document_id}",
            json=sample_document(title="Изменён редактором", status="Проверен"),
            headers=editor_headers,
        )
        assert updated.status_code == 200
        assert updated.json()["title"] == "Изменён редактором"
        assert client.get("/api/v1/documents", headers=editor_headers).status_code == 200
        assert client.delete(
            f"/api/v1/documents/{document_id}", headers=editor_headers
        ).status_code == 204

        assert client.get("/api/v1/users", headers=editor_headers).status_code == 403
        assert client.post(
            "/api/v1/users",
            json={"username": "new", "password": "Password1", "role": "viewer"},
            headers=editor_headers,
        ).status_code == 403
        assert client.patch(
            "/api/v1/users/1/role", json={"role": "viewer"}, headers=editor_headers
        ).status_code == 403
        assert client.delete("/api/v1/users/1", headers=editor_headers).status_code == 403
        assert client.delete(
            "/api/v1/users/1/sessions", headers=editor_headers
        ).status_code == 403


def test_admin_can_manage_users_and_users_response_hides_hashes(tmp_path):
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        admin_headers = bearer(token_for(client, "admin", ADMIN_PASSWORD))

        created = create_user_via_admin(client, admin_headers, "editor1", "editor")
        assert created["role"] == "editor"
        assert "password_hash" not in created

        users = client.get("/api/v1/users", headers=admin_headers)
        assert users.status_code == 200
        assert [user["username"] for user in users.json()] == ["admin", "editor1"]
        assert all("password_hash" not in user for user in users.json())
        assert "pbkdf2" not in users.text

        changed = client.patch(
            f"/api/v1/users/{created['id']}/role",
            json={"role": "viewer"},
            headers=admin_headers,
        )
        assert changed.status_code == 200
        assert changed.json()["role"] == "viewer"

        deleted = client.delete(
            f"/api/v1/users/{created['id']}", headers=admin_headers
        )
        assert deleted.status_code == 204
        assert [user["username"] for user in client.get(
            "/api/v1/users", headers=admin_headers
        ).json()] == ["admin"]


def test_admin_can_create_documents_and_assign_all_roles(tmp_path):
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        admin_headers = bearer(token_for(client, "admin", ADMIN_PASSWORD))
        created_doc = client.post(
            "/api/v1/documents", json=sample_document(), headers=admin_headers
        )
        assert created_doc.status_code == 201
        for role in ("admin", "editor", "viewer"):
            created = create_user_via_admin(
                client, admin_headers, f"user_{role}", role
            )
            assert created["role"] == role


def test_role_change_applies_to_existing_session_immediately(tmp_path):
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        admin_headers = bearer(token_for(client, "admin", ADMIN_PASSWORD))
        editor = create_user_via_admin(client, admin_headers, "editor1", "editor")
        editor_headers = bearer(token_for(client, "editor1", "User-pass-123"))
        assert client.post(
            "/api/v1/documents", json=sample_document(), headers=editor_headers
        ).status_code == 201

        assert client.patch(
            f"/api/v1/users/{editor['id']}/role",
            json={"role": "viewer"},
            headers=admin_headers,
        ).status_code == 200
        assert client.post(
            "/api/v1/documents", json=sample_document(), headers=editor_headers
        ).status_code == 403
        assert client.get("/api/v1/documents", headers=editor_headers).status_code == 200


def test_revoking_user_sessions_invalidates_their_tokens(tmp_path):
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        admin_headers = bearer(token_for(client, "admin", ADMIN_PASSWORD))
        editor = create_user_via_admin(client, admin_headers, "editor1", "editor")
        editor_token = token_for(client, "editor1", "User-pass-123")
        editor_headers = bearer(editor_token)
        assert client.get("/api/v1/documents", headers=editor_headers).status_code == 200

        revoked = client.delete(
            f"/api/v1/users/{editor['id']}/sessions", headers=admin_headers
        )
        assert revoked.status_code == 200
        assert revoked.json()["revoked"] == 1
        assert client.get("/api/v1/documents", headers=editor_headers).status_code == 401
        assert client.get("/api/v1/documents", headers=admin_headers).status_code == 200


def test_deleting_user_revokes_sessions(tmp_path):
    app, db_path = make_app(tmp_path)
    with TestClient(app) as client:
        admin_headers = bearer(token_for(client, "admin", ADMIN_PASSWORD))
        editor = create_user_via_admin(client, admin_headers, "editor1", "editor")
        editor_token = token_for(client, "editor1", "User-pass-123")
        editor_headers = bearer(editor_token)

        assert client.delete(
            f"/api/v1/users/{editor['id']}", headers=admin_headers
        ).status_code == 204
        assert client.get("/api/v1/documents", headers=editor_headers).status_code == 401
        with sqlite3.connect(db_path) as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM sessions WHERE user_id = ?", (editor["id"],)
            ).fetchone()[0] == 0


def test_user_validation_and_self_protection(tmp_path):
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        admin_headers = bearer(token_for(client, "admin", ADMIN_PASSWORD))
        create_user_via_admin(client, admin_headers, "editor1", "editor")

        duplicate = client.post(
            "/api/v1/users",
            json={"username": "editor1", "password": "Password1", "role": "viewer"},
            headers=admin_headers,
        )
        assert duplicate.status_code == 400

        blank_username = client.post(
            "/api/v1/users",
            json={"username": "   ", "password": "Password1", "role": "viewer"},
            headers=admin_headers,
        )
        assert blank_username.status_code == 400

        short_password = client.post(
            "/api/v1/users",
            json={"username": "short", "password": "123", "role": "viewer"},
            headers=admin_headers,
        )
        assert short_password.status_code == 422

        bad_role = client.post(
            "/api/v1/users",
            json={"username": "bad", "password": "Password1", "role": "superuser"},
            headers=admin_headers,
        )
        assert bad_role.status_code == 422

        self_role = client.patch(
            "/api/v1/users/1/role", json={"role": "viewer"}, headers=admin_headers
        )
        assert self_role.status_code == 400
        self_delete = client.delete("/api/v1/users/1", headers=admin_headers)
        assert self_delete.status_code == 400
        assert client.get("/api/v1/users", headers=admin_headers).json()[0]["role"] == "admin"

        assert client.patch(
            "/api/v1/users/999/role", json={"role": "viewer"}, headers=admin_headers
        ).status_code == 404
        assert client.delete("/api/v1/users/999", headers=admin_headers).status_code == 404


# ---------------------------------------------------------------------------
# Сохранность существующей базы и создание первого администратора
# ---------------------------------------------------------------------------

def test_auth_tables_do_not_touch_existing_documents(tmp_path):
    db_path = tmp_path / "existing.db"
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
        for index in range(3):
            connection.execute(
                "INSERT INTO documents (title, category, date, description, status) "
                "VALUES (?, ?, ?, ?, ?)",
                (f"Старый документ {index}", "Отчёт", "2026-03-28", "Не трогать", "Проверен"),
            )

    create_user(db_path, "admin", ADMIN_PASSWORD, "admin")
    app = create_app(db_path)
    with TestClient(app) as client:
        token = token_for(client, "admin", ADMIN_PASSWORD)
        response = client.get("/api/v1/documents", headers=bearer(token))

    assert response.status_code == 200
    assert response.json()["total"] == 3
    assert {item["title"] for item in response.json()["items"]} == {
        "Старый документ 0", "Старый документ 1", "Старый документ 2"
    }


def test_create_admin_script_creates_first_admin_and_refuses_second_run(tmp_path):
    db_path = tmp_path / "first_admin.db"
    with mock.patch.object(builtins, "input", return_value="root"), \
         mock.patch.object(
             create_admin.getpass, "getpass",
             side_effect=["Root-pass-1", "Root-pass-1"],
         ):
        assert create_admin.main(db_path) == 0
    assert count_users(db_path) == 1
    admin = get_user_by_username(db_path, "root")
    assert admin["role"] == "admin"
    assert authenticate(db_path, "root", "Root-pass-1") is not None
    assert authenticate(db_path, "root", "wrong") is None

    with mock.patch.object(builtins, "input") as input_mock, \
         mock.patch.object(create_admin.getpass, "getpass") as getpass_mock:
        assert create_admin.main(db_path) == 1
        input_mock.assert_not_called()
        getpass_mock.assert_not_called()
    assert count_users(db_path) == 1


@pytest.mark.parametrize(
    "password, confirmation",
    [("Root-pass-1", "Different-pass"), ("short", "short"), ("", "")],
)
def test_create_admin_script_validates_password(tmp_path, password, confirmation):
    db_path = tmp_path / "invalid_admin.db"
    with mock.patch.object(builtins, "input", return_value="root"), \
         mock.patch.object(
             create_admin.getpass, "getpass",
             side_effect=[password, confirmation],
         ):
        assert create_admin.main(db_path) == 1
    assert count_users(db_path) == 0


def test_create_admin_script_rejects_empty_username(tmp_path):
    db_path = tmp_path / "empty_user.db"
    with mock.patch.object(builtins, "input", return_value="   "), \
         mock.patch.object(
             create_admin.getpass, "getpass",
             side_effect=["Root-pass-1", "Root-pass-1"],
         ):
        assert create_admin.main(db_path) == 1
    assert count_users(db_path) == 0


# ---------------------------------------------------------------------------
# Stage 5.1: Secure-cookie, CSRF/Origin, перебор входа, границы PBKDF2
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("flag", [False, True])
def test_cookie_secure_flag_is_controlled_by_config(tmp_path, monkeypatch, flag):
    monkeypatch.setattr(backend_config, "COOKIE_SECURE", flag)
    app, _ = make_app(tmp_path)
    with TestClient(app) as client:
        response = login(client, "admin", ADMIN_PASSWORD)
        assert response.status_code == 200
        set_cookie = response.headers.get("set-cookie", "")
        logout_response = client.post(
            "/api/v1/auth/logout", headers={"Origin": "http://testserver"}
        )
        assert logout_response.status_code == 200
        delete_cookie = logout_response.headers.get("set-cookie", "")
    for header in (set_cookie, delete_cookie):
        lowered = header.lower()
        assert "httponly" in lowered
        assert "samesite=lax" in lowered
        assert ("; secure" in lowered) is flag


def test_cookie_csrf_requires_exact_same_origin(tmp_path):
    app, _ = make_app(tmp_path)
    document = sample_document()
    with TestClient(app, base_url="http://testserver") as client:
        assert login(client, "admin", ADMIN_PASSWORD).status_code == 200
        cookie_payload = sample_document(title="Cookie doc")

        # Точный Origin (схема, хост, порт) разрешён.
        ok = client.post(
            "/api/v1/documents", json=cookie_payload,
            headers={"Origin": "http://testserver"},
        )
        assert ok.status_code == 201, ok.text
        document_id = ok.json()["id"]

        # Другой Origin/схема/порт/подделка отклоняются до выполнения.
        for bad_origin in (
            "http://evil.example",
            "https://testserver",
            "http://testserver:8000",
            "http://testserver.evil.example",
            "null",
        ):
            response = client.post(
                "/api/v1/documents", json=document,
                headers={"Origin": bad_origin},
            )
            assert response.status_code == 403, bad_origin
            assert "access-control-allow-origin" not in response.headers
        # Удаление/изменение тоже защищены.
        assert client.delete(
            f"/api/v1/documents/{document_id}",
            headers={"Origin": "http://evil.example"},
        ).status_code == 403
        assert client.put(
            f"/api/v1/documents/{document_id}", json=document,
            headers={"Origin": "http://evil.example"},
        ).status_code == 403

        # Безопасные методы не блокируются (в том числе с чужим Origin).
        assert client.get(
            "/api/v1/documents", headers={"Origin": "http://evil.example"}
        ).status_code == 200

        # Без Origin проверяется Referer; при отсутствии обоих — отказ 403.
        missing_source = client.post("/api/v1/documents", json=document)
        assert missing_source.status_code == 403
        assert "источник" in missing_source.json()["detail"]
        assert client.post(
            "/api/v1/documents", json=document,
            headers={"Referer": "http://testserver/app"},
        ).status_code == 201
        for bad_referer in (
            "http://evil.example/app",
            "https://testserver/app",
            "http://testserver:8000/app",
            "null",
            "not-a-url",
            "http://user:pass@testserver/app",
        ):
            response = client.post(
                "/api/v1/documents", json=document,
                headers={"Referer": bad_referer},
            )
            assert response.status_code == 403, bad_referer
        # Origin имеет приоритет над Referer.
        assert client.post(
            "/api/v1/documents", json=document,
            headers={
                "Origin": "http://evil.example",
                "Referer": "http://testserver/app",
            },
        ).status_code == 403
        # CORS-заголовки не выдаются даже для разрешённого Origin.
        allowed = client.get(
            "/api/v1/documents", headers={"Origin": "http://testserver"}
        )
        assert "access-control-allow-origin" not in allowed.headers
        preflight = client.options(
            "/api/v1/documents",
            headers={
                "Origin": "http://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert "access-control-allow-origin" not in preflight.headers
        assert preflight.status_code != 200

    # Desktop Bearer-запросы не зависят от Origin.
    app2, _ = make_app(tmp_path, name="csrf_bearer.db")
    with TestClient(app2) as client:
        bearer_token = token_for(client, "admin", ADMIN_PASSWORD)
        bearer_headers = {**bearer(bearer_token), "Origin": "http://evil.example"}
        created = client.post(
            "/api/v1/documents", json=sample_document(), headers=bearer_headers
        )
        assert created.status_code == 201
        assert client.delete(
            f"/api/v1/documents/{created.json()['id']}", headers=bearer_headers
        ).status_code == 204


def test_login_is_throttled_after_five_failures(tmp_path):
    app, _ = make_app(tmp_path)
    now = [1000.0]
    app.state.login_limiter = LoginRateLimiter(clock=lambda: now[0])
    with TestClient(app) as client:
        for _ in range(5):
            response = login(client, "admin", "wrong-password")
            assert response.status_code == 401
        blocked = login(client, "admin", ADMIN_PASSWORD)
        assert blocked.status_code == 429
        retry_after = int(blocked.headers["retry-after"])
        assert 0 < retry_after <= 15 * 60
        assert "token" not in blocked.json()

        # Другой логин не блокируется.
        assert login(client, "other-user", "wrong").status_code == 401

        # После окна попытка снова разрешена.
        now[0] += 15 * 60 + 1
        assert login(client, "admin", ADMIN_PASSWORD).status_code == 200


def test_successful_login_resets_failure_counter(tmp_path):
    app, _ = make_app(tmp_path)
    now = [2000.0]
    app.state.login_limiter = LoginRateLimiter(clock=lambda: now[0])
    with TestClient(app) as client:
        for _ in range(4):
            assert login(client, "admin", "wrong-password").status_code == 401
        assert login(client, "admin", ADMIN_PASSWORD).status_code == 200
        for _ in range(5):
            assert login(client, "admin", "wrong-password").status_code == 401
        assert login(client, "admin", ADMIN_PASSWORD).status_code == 429


@pytest.mark.parametrize(
    "iterations",
    [0, -1, 1, 99_999, 2_000_001, 10**12, "abc", "", " 200000"],
)
def test_verify_password_rejects_out_of_range_or_non_numeric_iterations(iterations):
    salt = bytes.fromhex("00" * 16)
    digest = hashlib.pbkdf2_hmac("sha256", b"pw", salt, 100_000).hex()
    stored = f"pbkdf2_sha256${iterations}${salt.hex()}${digest}"
    assert verify_password("pw", stored) is False


def test_verify_password_accepts_valid_iteration_bounds():
    salt = bytes.fromhex("11" * 16)
    for iterations in (PBKDF2_MIN_ITERATIONS, 150_000, PBKDF2_MAX_ITERATIONS):
        digest = hashlib.pbkdf2_hmac("sha256", b"pw", salt, iterations)
        stored = f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"
        assert verify_password("pw", stored) is True
        assert verify_password("bad", stored) is False


def test_verify_password_rejects_malformed_salt_and_hash():
    salt = "22" * 16
    good_hash = hashlib.pbkdf2_hmac(
        "sha256", b"pw", bytes.fromhex(salt), 100_000
    ).hex()
    bad_stored = [
        f"pbkdf2_sha256$100000${salt[:-2]}${good_hash}",
        f"pbkdf2_sha256$100000${'zz' * 16}${good_hash}",
        f"pbkdf2_sha256$100000${salt}${good_hash[:-2]}",
        f"pbkdf2_sha256$100000${salt}${'zz' * 32}",
        f"pbkdf2_sha1$100000${salt}${good_hash}",
        f"pbkdf2_sha256$100000${salt}",
    ]
    for stored in bad_stored:
        assert verify_password("pw", stored) is False
    good = f"pbkdf2_sha256$100000${salt}${good_hash}"
    assert verify_password("pw", good) is True
