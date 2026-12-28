"""Stage 5: вложения документов, безопасное хранение и права доступа."""

import hashlib
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import attachment_repository, attachments
from backend.api import create_app
from backend.auth_repository import create_user

ADMIN_PASSWORD = "Admin-pass-123"
EDITOR_PASSWORD = "Editor-pass-123"
VIEWER_PASSWORD = "Viewer-pass-123"


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def sample_document(**overrides):
    data = {
        "title": "Договор №42-А",
        "category": "Договор",
        "date": "2026-01-15",
        "description": "Тестовый документ",
        "status": "Новый",
    }
    data.update(overrides)
    return data


def make_app(tmp_path, name="attachments_test.db", *, max_bytes=None):
    db_path = tmp_path / name
    storage = tmp_path / "storage"
    create_user(db_path, "admin", ADMIN_PASSWORD, "admin")
    app = create_app(
        db_path, storage_path=storage, max_attachment_bytes=max_bytes
    )
    return app, db_path, storage


def login(client, username: str, password: str) -> str:
    response = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert response.status_code == 200, response.text
    return response.json()["token"]


def create_document(client, headers, **overrides) -> int:
    response = client.post(
        "/api/v1/documents", json=sample_document(**overrides), headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def upload(client, document_id: int, headers, *, filename: str,
           content: bytes = b"fake document content",
           content_type: str = "application/octet-stream"):
    return client.post(
        f"/api/v1/documents/{document_id}/attachments",
        params={"filename": filename},
        content=content,
        headers={**headers, "Content-Type": content_type},
    )


def stored_files(storage: Path) -> list[Path]:
    if not storage.exists():
        return []
    return sorted(path for path in storage.iterdir() if path.is_file())


# ---------------------------------------------------------------------------
# Основной сценарий
# ---------------------------------------------------------------------------

def test_upload_list_download_delete_flow(tmp_path):
    app, db_path, storage = make_app(tmp_path)
    content = b"%PDF-1.4 fictional contract content\x00\xff"
    with TestClient(app) as client:
        token = login(client, "admin", ADMIN_PASSWORD)
        headers = bearer(token)
        document_id = create_document(client, headers)

        uploaded = upload(
            client, document_id, headers, filename="Договор №42.pdf",
            content=content,
        )
        assert uploaded.status_code == 201, uploaded.text
        payload = uploaded.json()
        assert payload["document_id"] == document_id
        assert payload["filename"] == "Договор №42.pdf"
        assert payload["content_type"] == "application/pdf"
        assert payload["size_bytes"] == len(content)
        assert payload["sha256"] == hashlib.sha256(content).hexdigest()
        assert payload["uploaded_by"] == "admin"
        assert payload["uploaded_at"].endswith("Z")
        assert "stored_name" not in payload
        assert "storage" not in uploaded.text.lower()
        attachment_id = payload["id"]

        # Файл лежит в storage под случайным именем, а не под исходным.
        files = stored_files(storage)
        assert len(files) == 1
        stored = files[0]
        assert stored.name != "Договор №42.pdf"
        assert stored.suffix == ".pdf"
        assert len(stored.stem) == 32  # случайное uuid4-hex имя
        assert stored.read_bytes() == content
        assert not (storage / "Договор №42.pdf").exists()

        # Метаданные хранятся в SQLite отдельно от файла.
        with sqlite3.connect(db_path) as connection:
            row = connection.execute(
                "SELECT original_name, stored_name, size_bytes, sha256 "
                "FROM attachments WHERE id = ?", (attachment_id,)
            ).fetchone()
        assert row == (
            "Договор №42.pdf", stored.name, len(content),
            hashlib.sha256(content).hexdigest(),
        )

        listed = client.get(
            f"/api/v1/documents/{document_id}/attachments", headers=headers
        )
        assert listed.status_code == 200
        items = listed.json()
        assert len(items) == 1
        assert items[0] == payload

        downloaded = client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{attachment_id}/download",
            headers=headers,
        )
        assert downloaded.status_code == 200
        assert downloaded.content == content
        assert downloaded.headers["content-type"].startswith("application/pdf")
        disposition = downloaded.headers["content-disposition"]
        assert disposition.startswith("attachment;")
        assert "filename*=utf-8''" in disposition
        assert downloaded.headers["x-content-type-options"] == "nosniff"
        assert "sandbox" in downloaded.headers["content-security-policy"]
        assert downloaded.headers["cache-control"] == "private, no-store"

        deleted = client.delete(
            f"/api/v1/documents/{document_id}/attachments/{attachment_id}",
            headers=headers,
        )
        assert deleted.status_code == 204
        assert stored_files(storage) == []
        assert client.get(
            f"/api/v1/documents/{document_id}/attachments", headers=headers
        ).json() == []
        assert client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{attachment_id}/download",
            headers=headers,
        ).status_code == 404
        assert client.delete(
            f"/api/v1/documents/{document_id}/attachments/{attachment_id}",
            headers=headers,
        ).status_code == 404

        # Документ не пострадал от операций с вложением.
        assert client.get(
            f"/api/v1/documents/{document_id}", headers=headers
        ).status_code == 200


def test_attachment_metadata_persists_across_app_restart(tmp_path):
    db_path = tmp_path / "restart.db"
    storage = tmp_path / "storage"
    create_user(db_path, "admin", ADMIN_PASSWORD, "admin")
    content = b"persistent text attachment"

    first_app = create_app(db_path, storage_path=storage)
    with TestClient(first_app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)
        uploaded = upload(
            client, document_id, headers, filename="notes.txt", content=content
        )
        assert uploaded.status_code == 201
        attachment_id = uploaded.json()["id"]

    second_app = create_app(db_path, storage_path=storage)
    with TestClient(second_app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        listed = client.get(
            f"/api/v1/documents/{document_id}/attachments", headers=headers
        )
        assert listed.status_code == 200
        assert [item["filename"] for item in listed.json()] == ["notes.txt"]
        downloaded = client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{attachment_id}/download",
            headers=headers,
        )
        assert downloaded.status_code == 200
        assert downloaded.content == content


def test_existing_documents_are_not_touched_by_attachment_table(tmp_path):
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
                (f"Старый документ {index}", "Отчёт", "2026-03-28",
                 "Не трогать", "Проверен"),
            )
    create_user(db_path, "admin", ADMIN_PASSWORD, "admin")
    storage = tmp_path / "storage"
    app = create_app(db_path, storage_path=storage)
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        uploaded = upload(
            client, 1, headers, filename="copy.pdf", content=b"new file"
        )
        assert uploaded.status_code == 201
        documents = client.get("/api/v1/documents", headers=headers).json()

    assert documents["total"] == 3
    assert {item["title"] for item in documents["items"]} == {
        "Старый документ 0", "Старый документ 1", "Старый документ 2"
    }
    with sqlite3.connect(db_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM attachments WHERE document_id = 1"
        ).fetchone()[0] == 1


# ---------------------------------------------------------------------------
# Аутентификация и роли
# ---------------------------------------------------------------------------

def test_attachments_require_authentication(tmp_path):
    app, _, storage = make_app(tmp_path)
    with TestClient(app) as client:
        admin_headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, admin_headers)
        uploaded = upload(
            client, document_id, admin_headers, filename="secret.pdf"
        )
        attachment_id = uploaded.json()["id"]
        client.cookies.clear()

        assert client.get(
            f"/api/v1/documents/{document_id}/attachments"
        ).status_code == 401
        assert upload(
            client, document_id, {}, filename="anon.pdf", content=b"anon"
        ).status_code == 401
        assert client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{attachment_id}/download"
        ).status_code == 401
        assert client.delete(
            f"/api/v1/documents/{document_id}/attachments/{attachment_id}"
        ).status_code == 401

        # Ни одна анонимная попытка не изменила данные и файлы.
        assert len(stored_files(storage)) == 1
        assert len(client.get(
            f"/api/v1/documents/{document_id}/attachments",
            headers=admin_headers,
        ).json()) == 1
        assert upload(
            client, document_id, {}, filename="anon.pdf", content=b"anon"
        ).status_code == 401
        assert len(stored_files(storage)) == 1


def _prepare_roles(client, db_path):
    admin_headers = bearer(login(client, "admin", ADMIN_PASSWORD))
    create_user(db_path, "editor1", EDITOR_PASSWORD, "editor")
    create_user(db_path, "viewer1", VIEWER_PASSWORD, "viewer")
    editor_headers = bearer(login(client, "editor1", EDITOR_PASSWORD))
    viewer_headers = bearer(login(client, "viewer1", VIEWER_PASSWORD))
    document_id = create_document(client, admin_headers)
    uploaded = upload(
        client, document_id, admin_headers, filename="shared.pdf",
        content=b"shared attachment",
    )
    assert uploaded.status_code == 201
    return (
        admin_headers, editor_headers, viewer_headers,
        document_id, uploaded.json()["id"],
    )


def test_viewer_can_list_and_download_but_cannot_upload_or_delete(tmp_path):
    app, db_path, storage = make_app(tmp_path)
    with TestClient(app) as client:
        (
            _admin_headers, _editor_headers, viewer_headers,
            document_id, attachment_id,
        ) = _prepare_roles(client, db_path)

        listed = client.get(
            f"/api/v1/documents/{document_id}/attachments",
            headers=viewer_headers,
        )
        assert listed.status_code == 200
        assert [item["filename"] for item in listed.json()] == ["shared.pdf"]

        downloaded = client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{attachment_id}/download",
            headers=viewer_headers,
        )
        assert downloaded.status_code == 200
        assert downloaded.content == b"shared attachment"

        forbidden_upload = upload(
            client, document_id, viewer_headers, filename="viewer.pdf",
            content=b"viewer cannot upload",
        )
        assert forbidden_upload.status_code == 403
        forbidden_delete = client.delete(
            f"/api/v1/documents/{document_id}/attachments/{attachment_id}",
            headers=viewer_headers,
        )
        assert forbidden_delete.status_code == 403

        # Данные и файл не изменились.
        assert len(stored_files(storage)) == 1
        with sqlite3.connect(db_path) as connection:
            rows = connection.execute(
                "SELECT original_name FROM attachments"
            ).fetchall()
        assert rows == [("shared.pdf",)]
        assert client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{attachment_id}/download",
            headers=viewer_headers,
        ).content == b"shared attachment"


def test_editor_and_admin_can_upload_and_delete_attachments(tmp_path):
    app, db_path, storage = make_app(tmp_path)
    with TestClient(app) as client:
        (
            admin_headers, editor_headers, _viewer_headers,
            document_id, _existing_id,
        ) = _prepare_roles(client, db_path)

        # Editor загружает вложение в документ, созданный администратором.
        by_editor = upload(
            client, document_id, editor_headers, filename="editor.docx",
            content=b"editor upload",
        )
        assert by_editor.status_code == 201
        assert by_editor.json()["uploaded_by"] == "editor1"
        editor_attachment_id = by_editor.json()["id"]

        # Администратор может удалить вложение редактора.
        assert client.delete(
            f"/api/v1/documents/{document_id}/attachments/{editor_attachment_id}",
            headers=admin_headers,
        ).status_code == 204

        # Редактор может загрузить и удалить собственное вложение.
        by_editor_again = upload(
            client, document_id, editor_headers, filename="editor2.xlsx",
            content=b"editor upload 2",
        )
        assert by_editor_again.status_code == 201
        second_id = by_editor_again.json()["id"]
        assert client.delete(
            f"/api/v1/documents/{document_id}/attachments/{second_id}",
            headers=editor_headers,
        ).status_code == 204

        # Редактор не получает доступ к управлению пользователями.
        assert client.get("/api/v1/users", headers=editor_headers).status_code == 403
        with sqlite3.connect(db_path) as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM attachments"
            ).fetchone()[0] == 1
        assert len(stored_files(storage)) == 1


def test_role_change_applies_to_attachments_immediately(tmp_path):
    app, db_path, storage = make_app(tmp_path)
    with TestClient(app) as client:
        admin_headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        editor = create_user(
            db_path, "editor1", EDITOR_PASSWORD, "editor"
        )
        editor_headers = bearer(login(client, "editor1", EDITOR_PASSWORD))
        document_id = create_document(client, admin_headers)
        uploaded = upload(
            client, document_id, editor_headers, filename="one.txt"
        )
        assert uploaded.status_code == 201
        attachment_id = uploaded.json()["id"]

        changed = client.patch(
            f"/api/v1/users/{editor['id']}/role",
            json={"role": "viewer"},
            headers=admin_headers,
        )
        assert changed.status_code == 200

        assert upload(
            client, document_id, editor_headers, filename="two.txt"
        ).status_code == 403
        assert client.delete(
            f"/api/v1/documents/{document_id}/attachments/{attachment_id}",
            headers=editor_headers,
        ).status_code == 403
        assert client.get(
            f"/api/v1/documents/{document_id}/attachments",
            headers=editor_headers,
        ).status_code == 200
        assert len(stored_files(storage)) == 1


# ---------------------------------------------------------------------------
# Ограничения размера, типов и содержимого
# ---------------------------------------------------------------------------

def test_size_limit_is_enforced_for_declared_and_streamed_body(tmp_path):
    app, db_path, storage = make_app(tmp_path, max_bytes=16)
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)

        # Content-Length больше лимита: отказ до сохранения.
        too_big = upload(
            client, document_id, headers, filename="big.txt", content=b"a" * 17
        )
        assert too_big.status_code == 413
        assert "лимит" in too_big.json()["detail"]
        assert stored_files(storage) == []

        # Ровно лимит — разрешено.
        exact = upload(
            client, document_id, headers, filename="exact.txt", content=b"a" * 16
        )
        assert exact.status_code == 201
        assert exact.json()["size_bytes"] == 16
        attachment_id = exact.json()["id"]

        # Content-Length отсутствует (chunked): лимит проверяется при чтении.
        chunks = iter([b"1234567890", b"abcdefghij", b"X"])
        streamed = client.post(
            f"/api/v1/documents/{document_id}/attachments",
            params={"filename": "chunked.txt"},
            content=chunks,
            headers={
                **headers,
                "Content-Type": "application/octet-stream",
                "Transfer-Encoding": "chunked",
            },
        )
        assert streamed.status_code == 413

        # Временные файлы и метаданные неудачных загрузок не остались.
        files = stored_files(storage)
        assert len(files) == 1
        assert files[0].suffix == ".txt"
        assert not any(path.name.startswith(".upload-") for path in files)
        with sqlite3.connect(db_path) as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM attachments"
            ).fetchone()[0] == 1
        assert client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{attachment_id}/download",
            headers=headers,
        ).content == b"a" * 16


@pytest.mark.parametrize(
    "filename",
    [
        "virus.exe",
        "script.js",
        "page.html",
        "vector.svg",
        "archive.zip",
        "noextension",
        "report.pdf.exe",
        "shell.bat",
        "",
    ],
)
def test_disallowed_extensions_are_rejected(tmp_path, filename):
    app, db_path, storage = make_app(tmp_path)
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)
        response = upload(
            client, document_id, headers, filename=filename, content=b"payload"
        )
        assert response.status_code in {400, 422}
        assert stored_files(storage) == []
        with sqlite3.connect(db_path) as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM attachments"
            ).fetchone()[0] == 0
        assert client.get(
            f"/api/v1/documents/{document_id}/attachments", headers=headers
        ).json() == []


def test_empty_file_is_rejected_and_leaves_no_trace(tmp_path):
    app, db_path, storage = make_app(tmp_path)
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)
        response = upload(
            client, document_id, headers, filename="empty.pdf", content=b""
        )
        assert response.status_code == 400
        assert stored_files(storage) == []
        with sqlite3.connect(db_path) as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM attachments"
            ).fetchone()[0] == 0


def test_allowed_extension_case_and_content_type_are_normalized(tmp_path):
    app, _, storage = make_app(tmp_path)
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)

        # Клиентский Content-Type подменён на text/html — сервер его игнорирует.
        uploaded = upload(
            client, document_id, headers, filename="Scan.PDF",
            content=b"<html><script>alert(1)</script></html>",
            content_type="text/html",
        )
        assert uploaded.status_code == 201
        payload = uploaded.json()
        assert payload["filename"] == "Scan.pdf"
        assert payload["content_type"] == "application/pdf"
        stored = stored_files(storage)
        assert len(stored) == 1 and stored[0].suffix == ".pdf"

        downloaded = client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{payload['id']}/download",
            headers=headers,
        )
        assert downloaded.status_code == 200
        assert downloaded.headers["content-type"].startswith("application/pdf")
        assert "text/html" not in downloaded.headers["content-type"]
        assert downloaded.headers["content-disposition"].startswith("attachment;")
        assert downloaded.headers["x-content-type-options"] == "nosniff"


def test_all_listed_extensions_are_accepted(tmp_path):
    app, _, storage = make_app(tmp_path)
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)
        for extension in attachments.allowed_extensions():
            response = upload(
                client, document_id, headers, filename=f"file{extension}",
                content=b"content",
            )
            assert response.status_code == 201, (extension, response.text)
        assert len(stored_files(storage)) == len(attachments.ALLOWED_EXTENSIONS)


# ---------------------------------------------------------------------------
# Имена файлов, path traversal и защита хранилища
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "filename, expected",
    [
        ("../../outside.pdf", "outside.pdf"),
        ("..\\..\\windows\\passwd.pdf", "passwd.pdf"),
        ("C:\\fakepath\\Договор №1.PDF", "Договор №1.pdf"),
        ("/etc/absolute/report.pdf", "report.pdf"),
        ("report\u0000.pdf", "report.pdf"),
    ],
)
def test_path_components_are_stripped_from_original_name(tmp_path, filename, expected):
    app, db_path, storage = make_app(tmp_path)
    outside_before = {path.name for path in tmp_path.iterdir()}
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)
        response = upload(
            client, document_id, headers, filename=filename, content=b"safe"
        )
        assert response.status_code == 201, response.text
        payload = response.json()
        assert payload["filename"] == expected
        assert payload["document_id"] == document_id

        # Файл создан только внутри storage под случайным именем.
        files = stored_files(storage)
        assert len(files) == 1
        assert files[0].parent == storage.resolve()
        assert files[0].name not in {expected, "outside.pdf", "passwd.pdf"}
        assert ".." not in files[0].name
        outside_after = {path.name for path in tmp_path.iterdir()}
        assert outside_after - outside_before == {"storage"}

        downloaded = client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{payload['id']}/download",
            headers=headers,
        )
        assert downloaded.status_code == 200
        assert downloaded.content == b"safe"
        assert downloaded.headers["content-disposition"].startswith("attachment;")


def test_header_injection_characters_are_removed_from_filename(tmp_path):
    app, _, _ = make_app(tmp_path)
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)
        response = upload(
            client, document_id, headers,
            filename="report\r\nX-Injected: yes.pdf", content=b"safe",
        )
        assert response.status_code == 201
        payload = response.json()
        assert "\r" not in payload["filename"]
        assert "\n" not in payload["filename"]
        assert ":" not in payload["filename"]
        downloaded = client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{payload['id']}/download",
            headers=headers,
        )
        assert downloaded.status_code == 200
        assert "x-injected" not in {key.lower() for key in downloaded.headers}
        assert "\r" not in downloaded.headers["content-disposition"]
        assert "\n" not in downloaded.headers["content-disposition"]


def test_tampered_stored_name_cannot_escape_storage(tmp_path):
    app, db_path, storage = make_app(tmp_path)
    outside = tmp_path / "outside.pdf"
    outside.write_bytes(b"must not leak or be deleted")
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)
        uploaded = upload(
            client, document_id, headers, filename="normal.pdf", content=b"normal"
        )
        attachment_id = uploaded.json()["id"]

        # Имитируем повреждение/подмену stored_name в БД.
        with sqlite3.connect(db_path) as connection:
            connection.execute(
                "UPDATE attachments SET stored_name = ? WHERE id = ?",
                ("../outside.pdf", attachment_id),
            )
            connection.commit()

        download = client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{attachment_id}/download",
            headers=headers,
        )
        assert download.status_code == 404
        assert b"must not leak" not in download.content

        # Удаление метаданных не должно удалить файл вне storage.
        deleted = client.delete(
            f"/api/v1/documents/{document_id}/attachments/{attachment_id}",
            headers=headers,
        )
        assert deleted.status_code == 204
        assert outside.read_bytes() == b"must not leak or be deleted"
        assert client.get(
            f"/api/v1/documents/{document_id}/attachments", headers=headers
        ).json() == []


def test_stored_path_helper_rejects_traversal_and_accepts_plain_names(tmp_path):
    storage = tmp_path / "storage"
    storage.mkdir()
    assert attachments.resolve_stored_path(storage, "abc.pdf") == (
        storage.resolve() / "abc.pdf"
    )
    for bad in ("../secret.pdf", "..\\secret.pdf", "sub/file.pdf", "", "..", "."):
        with pytest.raises(attachments.AttachmentValidationError):
            attachments.resolve_stored_path(storage, bad)


# ---------------------------------------------------------------------------
# Удаление документа, чужие ID и отсутствующие файлы
# ---------------------------------------------------------------------------

def test_deleting_document_removes_its_attachments_and_files_only(tmp_path):
    app, db_path, storage = make_app(tmp_path)
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        first_doc = create_document(client, headers, title="Первый")
        second_doc = create_document(client, headers, title="Второй")

        first_ids = []
        for filename in ("one.pdf", "two.txt"):
            response = upload(
                client, first_doc, headers, filename=filename, content=b"data"
            )
            assert response.status_code == 201
            first_ids.append(response.json()["id"])
        other = upload(
            client, second_doc, headers, filename="other.pdf", content=b"other"
        )
        assert other.status_code == 201
        assert len(stored_files(storage)) == 3

        deleted = client.delete(f"/api/v1/documents/{first_doc}", headers=headers)
        assert deleted.status_code == 204
        assert len(stored_files(storage)) == 1
        assert stored_files(storage)[0].read_bytes() == b"other"

        with sqlite3.connect(db_path) as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM attachments WHERE document_id = ?",
                (first_doc,),
            ).fetchone()[0] == 0
            assert connection.execute(
                "SELECT COUNT(*) FROM attachments WHERE document_id = ?",
                (second_doc,),
            ).fetchone()[0] == 1
        assert client.get(
            f"/api/v1/documents/{first_doc}/attachments/{first_ids[0]}/download",
            headers=headers,
        ).status_code == 404
        assert client.get(
            f"/api/v1/documents/{second_doc}/attachments/"
            f"{other.json()['id']}/download",
            headers=headers,
        ).content == b"other"


def test_missing_documents_attachments_and_wrong_parent_return_404(tmp_path):
    app, _, storage = make_app(tmp_path)
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        first_doc = create_document(client, headers, title="Первый")
        second_doc = create_document(client, headers, title="Второй")
        uploaded = upload(
            client, first_doc, headers, filename="private.pdf", content=b"private"
        )
        attachment_id = uploaded.json()["id"]

        assert upload(
            client, 999, headers, filename="none.pdf", content=b"x"
        ).status_code == 404
        assert client.get(
            "/api/v1/documents/999/attachments", headers=headers
        ).status_code == 404
        assert client.get(
            f"/api/v1/documents/{first_doc}/attachments/999/download",
            headers=headers,
        ).status_code == 404
        assert client.delete(
            f"/api/v1/documents/{first_doc}/attachments/999", headers=headers
        ).status_code == 404

        # Вложение нельзя скачать или удалить через ID другого документа.
        assert client.get(
            f"/api/v1/documents/{second_doc}/attachments/"
            f"{attachment_id}/download",
            headers=headers,
        ).status_code == 404
        assert client.delete(
            f"/api/v1/documents/{second_doc}/attachments/{attachment_id}",
            headers=headers,
        ).status_code == 404
        assert len(stored_files(storage)) == 1
        assert client.get(
            f"/api/v1/documents/{first_doc}/attachments/"
            f"{attachment_id}/download",
            headers=headers,
        ).content == b"private"

        # Некорректные ID отклоняются валидацией.
        assert client.get(
            "/api/v1/documents/0/attachments", headers=headers
        ).status_code == 422
        assert client.delete(
            f"/api/v1/documents/{first_doc}/attachments/0", headers=headers
        ).status_code == 422


def test_missing_stored_file_returns_404_and_metadata_can_be_deleted(tmp_path):
    app, db_path, storage = make_app(tmp_path)
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)
        uploaded = upload(
            client, document_id, headers, filename="lost.pdf", content=b"lost"
        )
        attachment_id = uploaded.json()["id"]

        # Файл исчез из хранилища, метаданные остались.
        for path in stored_files(storage):
            path.unlink()
        assert client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{attachment_id}/download",
            headers=headers,
        ).status_code == 404

        deleted = client.delete(
            f"/api/v1/documents/{document_id}/attachments/{attachment_id}",
            headers=headers,
        )
        assert deleted.status_code == 204
        with sqlite3.connect(db_path) as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM attachments"
            ).fetchone()[0] == 0


def test_cleanup_helpers_never_delete_outside_storage(tmp_path):
    storage = tmp_path / "storage"
    storage.mkdir()
    outside = tmp_path / "keep.txt"
    outside.write_text("keep", encoding="utf-8")

    assert attachments.remove_stored_file(storage, "../keep.txt") is False
    assert outside.read_text(encoding="utf-8") == "keep"
    assert attachments.remove_stored_file(storage, "missing.txt") is False


def test_local_mode_delete_cleans_attachment_files_and_metadata(tmp_path, monkeypatch):
    """Удаление через --local не оставляет файлы и метаданные вложений."""
    from backend import attachment_repository
    from backend import repository
    from backend.db import initialize_database
    from data_source import LocalDataSource
    import database

    db_path = tmp_path / "local.db"
    storage = tmp_path / "storage"
    monkeypatch.setattr(database, "DB_NAME", str(db_path))
    monkeypatch.delenv("DOCUMENT_MANAGER_STORAGE_PATH", raising=False)
    initialize_database(db_path)
    attachment_repository.initialize_attachment_tables(db_path)
    first_doc = repository.create_document(
        db_path,
        {"title": "Первый", "category": "Договор", "date": "2026-01-15",
         "description": "", "status": "Новый"},
    )
    second_doc = repository.create_document(
        db_path,
        {"title": "Второй", "category": "Отчёт", "date": "2026-01-16",
         "description": "", "status": "Новый"},
    )
    storage.mkdir(parents=True)
    (storage / "first-file.pdf").write_bytes(b"first")
    (storage / "second-file.pdf").write_bytes(b"second")
    for doc_id, stored_name in (
        (first_doc["id"], "first-file.pdf"),
        (second_doc["id"], "second-file.pdf"),
    ):
        attachment_repository.create_attachment(
            db_path, document_id=doc_id, original_name=stored_name,
            stored_name=stored_name, content_type="application/pdf",
            size_bytes=5, sha256="abc", uploaded_by="admin",
            uploaded_at="2026-01-01T00:00:00Z",
        )

    source = LocalDataSource()
    assert source.delete_document(first_doc["id"]) is True
    assert source.delete_document(first_doc["id"]) is False

    assert not (storage / "first-file.pdf").exists()
    assert (storage / "second-file.pdf").read_bytes() == b"second"
    with sqlite3.connect(db_path) as connection:
        assert connection.execute(
            "SELECT COUNT(*) FROM attachments WHERE document_id = ?",
            (first_doc["id"],),
        ).fetchone()[0] == 0
        assert connection.execute(
            "SELECT COUNT(*) FROM attachments WHERE document_id = ?",
            (second_doc["id"],),
        ).fetchone()[0] == 1


def test_attachment_repository_crud_roundtrip(tmp_path):
    """Проверка слоя метаданных без HTTP-зависимостей."""
    from backend.db import initialize_database

    db_path = tmp_path / "repo.db"
    initialize_database(db_path)
    attachment_repository.initialize_attachment_tables(db_path)
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "INSERT INTO documents (title, category, date, description, status) "
            "VALUES ('Док', 'Тест', '2026-01-15', '', 'Новый')"
        )
        document_id = connection.execute(
            "SELECT id FROM documents"
        ).fetchone()[0]
    assert attachment_repository.list_attachments(db_path, document_id) == []
    created = attachment_repository.create_attachment(
        db_path, document_id=document_id, original_name="file.pdf",
        stored_name="random.pdf", content_type="application/pdf",
        size_bytes=5, sha256="abc", uploaded_by="admin",
        uploaded_at="2026-01-01T00:00:00Z",
    )
    assert created["filename"] == "file.pdf"
    assert created["stored_name"] == "random.pdf"
    assert attachment_repository.get_attachment(
        db_path, document_id, created["id"]
    ) == created
    assert attachment_repository.get_attachment(
        db_path, document_id + 1, created["id"]
    ) is None
    deleted = attachment_repository.delete_attachment(
        db_path, document_id, created["id"]
    )
    assert deleted == created
    assert attachment_repository.delete_attachment(
        db_path, document_id, created["id"]
    ) is None
    assert attachment_repository.list_attachments(db_path, document_id) == []


# ---------------------------------------------------------------------------
# Stage 5.1: SHA-256 при скачивании, частичные ошибки удаления, сироты
# ---------------------------------------------------------------------------

def test_download_verifies_sha256_and_refuses_tampered_file(tmp_path):
    app, _, storage = make_app(tmp_path)
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)
        content = b"original attachment bytes"
        uploaded = upload(
            client, document_id, headers, filename="doc.pdf", content=content
        )
        assert uploaded.status_code == 201
        attachment_id = uploaded.json()["id"]
        download = client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{attachment_id}/download",
            headers=headers,
        )
        assert download.status_code == 200
        assert download.content == content

        # Подменяем файл в хранилище (тот же размер, другое содержимое).
        stored = stored_files(storage)[0]
        tampered = b"TAMPERED attachment bytes"
        assert len(tampered) == len(content)
        stored.write_bytes(tampered)
        refused = client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{attachment_id}/download",
            headers=headers,
        )
        assert refused.status_code == 500
        assert tampered not in refused.content
        assert "контрольная сумма" in refused.content.decode("utf-8")
        # Метаданные и файл не удаляются проверкой целостности.
        listed = client.get(
            f"/api/v1/documents/{document_id}/attachments", headers=headers
        )
        assert len(listed.json()) == 1
        assert stored.exists()

        # Восстановление исходного содержимого снова разрешает скачивание.
        stored.write_bytes(content)
        restored = client.get(
            f"/api/v1/documents/{document_id}/attachments/"
            f"{attachment_id}/download",
            headers=headers,
        )
        assert restored.status_code == 200
        assert restored.content == content


def test_attachment_delete_failure_keeps_metadata_and_file_for_retry(
    tmp_path, monkeypatch
):
    app, db_path, storage = make_app(tmp_path)
    original_remove = attachments.remove_stored_file

    def fail_remove(*args, **kwargs):
        raise PermissionError("locked")

    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)
        uploaded = upload(
            client, document_id, headers, filename="a.pdf", content=b"data"
        )
        attachment_id = uploaded.json()["id"]
        monkeypatch.setattr(attachments, "remove_stored_file", fail_remove)

        failed = client.delete(
            f"/api/v1/documents/{document_id}/attachments/{attachment_id}",
            headers=headers,
        )
        assert failed.status_code == 500
        listed = client.get(
            f"/api/v1/documents/{document_id}/attachments", headers=headers
        )
        assert [item["id"] for item in listed.json()] == [attachment_id]
        assert len(stored_files(storage)) == 1
        with sqlite3.connect(db_path) as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM attachments WHERE id = ?", (attachment_id,)
            ).fetchone()[0] == 1

        # После устранения ошибки повторное удаление проходит полностью.
        monkeypatch.setattr(attachments, "remove_stored_file", original_remove)
        retried = client.delete(
            f"/api/v1/documents/{document_id}/attachments/{attachment_id}",
            headers=headers,
        )
        assert retried.status_code == 204
        assert client.get(
            f"/api/v1/documents/{document_id}/attachments", headers=headers
        ).json() == []
        assert stored_files(storage) == []


def test_document_delete_partial_file_failure_can_be_retried(
    tmp_path, monkeypatch
):
    app, db_path, storage = make_app(tmp_path)
    original_remove = attachments.remove_stored_file

    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)
        for name in ("one.pdf", "two.pdf"):
            assert upload(
                client, document_id, headers, filename=name, content=b"x"
            ).status_code == 201
        assert len(stored_files(storage)) == 2

        calls = {"count": 0}

        def fail_second(storage_dir, stored_name):
            calls["count"] += 1
            if calls["count"] == 2:
                raise PermissionError("second file locked")
            return original_remove(storage_dir, stored_name)

        monkeypatch.setattr(attachments, "remove_stored_file", fail_second)
        failed = client.delete(
            f"/api/v1/documents/{document_id}", headers=headers
        )
        assert failed.status_code == 500
        # Документ и все метаданные на месте; первый файл уже удалён,
        # второй остался, файлов-сирот без метаданных нет.
        assert client.get(
            f"/api/v1/documents/{document_id}", headers=headers
        ).status_code == 200
        with sqlite3.connect(db_path) as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM attachments WHERE document_id = ?",
                (document_id,),
            ).fetchone()[0] == 2
        remaining = stored_files(storage)
        assert len(remaining) == 1
        assert attachments.find_orphan_files(db_path, storage) == []
        missing = attachments.find_missing_files(db_path, storage)
        assert len(missing) == 1
        # Оставшийся файл принадлежит второй записи, отсутствует — первая.
        names = {
            record["stored_name"]
            for record in attachment_repository.list_attachments(
                db_path, document_id
            )
        }
        assert remaining[0].name in names
        assert missing[0]["stored_name"] in names
        assert missing[0]["stored_name"] != remaining[0].name

        # Повтор после устранения ошибки: отсутствующий файл пропускается,
        # оставшийся удаляется, документ и метаданные исчезают.
        monkeypatch.setattr(attachments, "remove_stored_file", original_remove)
        retried = client.delete(
            f"/api/v1/documents/{document_id}", headers=headers
        )
        assert retried.status_code == 204
        assert client.get(
            f"/api/v1/documents/{document_id}", headers=headers
        ).status_code == 404
        assert stored_files(storage) == []
        with sqlite3.connect(db_path) as connection:
            assert connection.execute(
                "SELECT COUNT(*) FROM attachments WHERE document_id = ?",
                (document_id,),
            ).fetchone()[0] == 0


def test_orphan_and_missing_file_detection(tmp_path):
    app, db_path, storage = make_app(tmp_path)
    with TestClient(app) as client:
        headers = bearer(login(client, "admin", ADMIN_PASSWORD))
        document_id = create_document(client, headers)
        first = upload(
            client, document_id, headers, filename="first.pdf", content=b"first"
        ).json()
        second = upload(
            client, document_id, headers, filename="second.txt", content=b"second"
        ).json()
        assert attachments.find_orphan_files(db_path, storage) == []
        assert attachments.find_missing_files(db_path, storage) == []
        stored_names = {
            item["id"]: item["stored_name"]
            for item in attachment_repository.list_attachments(
                db_path, document_id
            )
        }

        stray = storage / "stray.pdf"
        stray.write_bytes(b"stray")
        temp_leftover = storage / ".upload-deadbeef.tmp"
        temp_leftover.write_bytes(b"partial")
        orphans = attachments.find_orphan_files(db_path, storage)
        assert [path.name for path in orphans] == sorted(
            [stray.name, temp_leftover.name]
        )

        # Исчезнувший файл обнаруживается, метаданные не удаляются.
        stored_first = attachments.resolve_stored_path(
            storage, stored_names[first["id"]]
        )
        stored_first.unlink()
        missing = attachments.find_missing_files(db_path, storage)
        assert [item["id"] for item in missing] == [first["id"]]
        assert missing[0]["id"] != second["id"]
        listed = client.get(
            f"/api/v1/documents/{document_id}/attachments", headers=headers
        )
        assert len(listed.json()) == 2
        assert attachments.find_orphan_files(db_path, storage) == orphans
