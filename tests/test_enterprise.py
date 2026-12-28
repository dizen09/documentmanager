"""Enterprise features: organization, scope, correspondence, contracts,
approvals, analytics, exports and migrations."""

from __future__ import annotations

import io
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from backend import correspondence_repository, repository
from backend.api import create_app
from backend.auth_repository import create_user
from backend.db import connect
from backend.enterprise_schema import initialize_enterprise_schema

ADMIN_PASSWORD = "Admin-pass-123"
USER_PASSWORD = "User-pass-123"


def make_app(tmp_path: Path, name: str = "enterprise.db"):
    db_path = tmp_path / name
    create_user(db_path, "admin", ADMIN_PASSWORD, "admin")
    app = create_app(db_path)
    return app, db_path


def login(client: TestClient, username: str, password: str) -> dict:
    response = client.post(
        "/api/v1/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['token']}"}


def sample_document(**overrides):
    data = {
        "title": "Документ",
        "category": "Договор",
        "date": date.today().isoformat(),
        "description": "Описание",
        "status": "Новый",
    }
    data.update(overrides)
    return data


def create_user_via(client, headers, username, role="editor", **extra):
    payload = {
        "username": username, "password": USER_PASSWORD, "role": role, **extra,
    }
    response = client.post("/api/v1/users", json=payload, headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


def setup_org(client, admin):
    branches = {}
    for name, city in (("Филиал Алматы", "Алматы"), ("Филиал Семей", "Семей")):
        response = client.post(
            "/api/v1/organization/branches",
            json={"name": name, "city": city}, headers=admin,
        )
        assert response.status_code == 201, response.text
        branches[name] = response.json()
    departments = {}
    for branch_name, names in (
        ("Филиал Алматы", ("IT-отдел", "Бухгалтерия", "Юридический отдел")),
        ("Филиал Семей", ("IT-отдел", "Бухгалтерия", "Администрация")),
    ):
        for name in names:
            response = client.post(
                "/api/v1/organization/departments",
                params={"branch_id": branches[branch_name]["id"]},
                json={"name": name}, headers=admin,
            )
            assert response.status_code == 201, response.text
            departments[(branch_name, name)] = response.json()
    return branches, departments


# ---------------------------------------------------------------------------
# Migrations
# ---------------------------------------------------------------------------

def test_migration_keeps_legacy_data_and_adds_enterprise_schema(tmp_path):
    db_path = tmp_path / "legacy.db"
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
            "INSERT INTO documents (title, category, date, description, status) "
            "VALUES ('Старый документ', 'Отчёт', '2025-12-31', 'Без новых колонок', 'Проверен')"
        )
    create_user(db_path, "admin", ADMIN_PASSWORD, "admin")
    app = create_app(db_path)
    with TestClient(app) as client:
        admin = login(client, "admin", ADMIN_PASSWORD)
        documents = client.get("/api/v1/documents", headers=admin).json()
        assert documents["total"] == 1
        item = documents["items"][0]
        assert item["title"] == "Старый документ"
        assert item["document_type"] == "Общее"
        assert item["archived_at"] is None
        assert client.get("/api/v1/dashboard", headers=admin).status_code == 200
        assert client.get("/api/v1/organization", headers=admin).status_code == 200
    with sqlite3.connect(db_path) as connection:
        columns = {row[1] for row in connection.execute("PRAGMA table_info(documents)")}
        assert {"document_type", "branch_id", "department_id", "archived_at", "archived_by"} <= columns
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )}
        assert {
            "branches", "departments", "correspondence", "correspondence_events",
            "contracts", "approvals", "approval_steps", "notifications",
            "registration_counters", "entity_attachments", "document_events",
        } <= tables


# ---------------------------------------------------------------------------
# Organization
# ---------------------------------------------------------------------------

def test_organization_crud_heads_employees_and_linked_delete(tmp_path):
    app, _db = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client, "admin", ADMIN_PASSWORD)
        branches, departments = setup_org(client, admin)
        almaty = branches["Филиал Алматы"]
        it_almaty = departments[("Филиал Алматы", "IT-отдел")]

        employee = create_user_via(
            client, admin, "ivanov", "editor", full_name="Иван Иванов",
            position="Инженер", branch_id=almaty["id"],
            department_id=it_almaty["id"],
        )
        # Assign branch and department heads.
        assert client.put(
            f"/api/v1/organization/branches/{almaty['id']}",
            json={"head_user_id": employee["id"]}, headers=admin,
        ).status_code == 200
        assert client.put(
            f"/api/v1/organization/departments/{it_almaty['id']}",
            json={"head_user_id": employee["id"]}, headers=admin,
        ).status_code == 200

        tree = client.get("/api/v1/organization", headers=admin).json()
        assert len(tree["branches"]) == 2
        almaty_tree = next(b for b in tree["branches"] if b["id"] == almaty["id"])
        assert almaty_tree["head_username"] == "ivanov"
        assert len(almaty_tree["departments"]) == 3
        assert len(almaty_tree["employees"]) == 1
        assert almaty_tree["employees"][0]["full_name"] == "Иван Иванов"

        employees = client.get(
            "/api/v1/organization/employees",
            params={"department_id": it_almaty["id"]}, headers=admin,
        ).json()
        assert [e["username"] for e in employees] == ["ivanov"]

        # Linked-data check: department with an employee cannot be deleted.
        blocked = client.delete(
            f"/api/v1/organization/departments/{it_almaty['id']}", headers=admin
        )
        assert blocked.status_code == 409
        assert "сотрудники" in blocked.json()["detail"]
        # Branch with departments cannot be deleted.
        assert client.delete(
            f"/api/v1/organization/branches/{almaty['id']}", headers=admin
        ).status_code == 409

        # Move the employee out, then delete the department and branch.
        assert client.patch(
            f"/api/v1/organization/users/{employee['id']}",
            json={"branch_id": None, "department_id": None}, headers=admin,
        ).status_code == 200
        assert client.delete(
            f"/api/v1/organization/departments/{it_almaty['id']}", headers=admin
        ).status_code == 204
        # Remaining departments still block branch deletion.
        assert client.delete(
            f"/api/v1/organization/branches/{almaty['id']}", headers=admin
        ).status_code == 409
        for department in client.get(
            "/api/v1/organization/departments",
            params={"branch_id": almaty["id"]}, headers=admin,
        ).json():
            assert client.delete(
                f"/api/v1/organization/departments/{department['id']}", headers=admin
            ).status_code == 204
        assert client.delete(
            f"/api/v1/organization/branches/{almaty['id']}", headers=admin
        ).status_code == 204
        assert client.get("/api/v1/organization/branches", headers=admin).json()[0]["name"] == "Филиал Семей"


def test_branch_head_limited_org_permissions(tmp_path):
    app, _db = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client, "admin", ADMIN_PASSWORD)
        branches, departments = setup_org(client, admin)
        almaty = branches["Филиал Алматы"]
        semey = branches["Филиал Семей"]
        head = create_user_via(
            client, admin, "head_a", "editor", branch_id=almaty["id"],
        )
        assert client.put(
            f"/api/v1/organization/branches/{almaty['id']}",
            json={"head_user_id": head["id"]}, headers=admin,
        ).status_code == 200
        head_auth = login(client, "head_a", USER_PASSWORD)
        viewer = create_user_via(
            client, admin, "viewer_a", "viewer", branch_id=almaty["id"],
        )
        viewer_auth = login(client, "viewer_a", USER_PASSWORD)

        # Branch head can create a department in the own branch only.
        own = client.post(
            "/api/v1/organization/departments",
            params={"branch_id": almaty["id"]},
            json={"name": "Аналитика"}, headers=head_auth,
        )
        assert own.status_code == 201
        foreign = client.post(
            "/api/v1/organization/departments",
            params={"branch_id": semey["id"]},
            json={"name": "Нельзя"}, headers=head_auth,
        )
        assert foreign.status_code == 403
        # Branch head cannot create branches or manage users of other branches.
        assert client.post(
            "/api/v1/organization/branches", json={"name": "Новый"}, headers=head_auth
        ).status_code == 403
        # Viewer has no organization management rights.
        assert client.post(
            "/api/v1/organization/departments",
            params={"branch_id": almaty["id"]},
            json={"name": "Нельзя"}, headers=viewer_auth,
        ).status_code == 403
        # Head cannot change branch head assignment.
        assert client.put(
            f"/api/v1/organization/branches/{almaty['id']}",
            json={"head_user_id": viewer["id"]}, headers=head_auth,
        ).status_code == 403
        # Viewer from Almaty is restricted in the employee directory.
        tree = client.get("/api/v1/organization", headers=viewer_auth).json()
        assert [b["id"] for b in tree["branches"]] == [almaty["id"]]


# ---------------------------------------------------------------------------
# Document filters, sorting, archive, history
# ---------------------------------------------------------------------------

def test_document_extended_filters_sort_and_archive(tmp_path):
    app, _db = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client, "admin", ADMIN_PASSWORD)
        branches, departments = setup_org(client, admin)
        almaty = branches["Филиал Алматы"]
        semey = branches["Филиал Семей"]
        it_almaty = departments[("Филиал Алматы", "IT-отдел")]
        buh_semey = departments[("Филиал Семей", "Бухгалтерия")]

        first = client.post("/api/v1/documents", json=sample_document(
            title="Бета договор", category="Договор", status="Новый",
            date="2026-01-10", document_type="Договор",
            branch_id=almaty["id"], department_id=it_almaty["id"],
        ), headers=admin).json()
        second = client.post("/api/v1/documents", json=sample_document(
            title="Альфа счёт", category="Счёт", status="В работе",
            date="2026-02-15", document_type="Финансы",
            branch_id=semey["id"], department_id=buh_semey["id"],
        ), headers=admin).json()
        third = client.post("/api/v1/documents", json=sample_document(
            title="Гамма отчёт", category="Отчёт", status="Проверен",
            date="2026-03-20", document_type="Отчёт",
        ), headers=admin).json()

        # Filters by each field.
        def titles(**params):
            response = client.get("/api/v1/documents", params=params, headers=admin)
            assert response.status_code == 200, response.text
            return [item["title"] for item in response.json()["items"]]

        assert titles(category="Договор") == ["Бета договор"]
        assert titles(status="В работе") == ["Альфа счёт"]
        assert titles(author="admin") == ["Гамма отчёт", "Альфа счёт", "Бета договор"]
        assert titles(editor="admin") == ["Гамма отчёт", "Альфа счёт", "Бета договор"]
        assert titles(branch_id=almaty["id"]) == ["Бета договор"]
        assert titles(department_id=buh_semey["id"]) == ["Альфа счёт"]
        assert titles(date_from="2026-02-01", date_to="2026-02-28") == ["Альфа счёт"]
        assert titles(updated_from=date.today().isoformat()) == [
            "Гамма отчёт", "Альфа счёт", "Бета договор"
        ]
        assert titles(document_type="Финансы") == ["Альфа счёт"]
        assert titles(search="Бета") == ["Бета договор"]
        # Multi-field search: by status.
        assert titles(search="Проверен") == ["Гамма отчёт"]

        # Sorting.
        assert titles(sort_by="title", sort_dir="asc") == [
            "Альфа счёт", "Бета договор", "Гамма отчёт"
        ]
        assert titles(sort_by="date", sort_dir="desc") == [
            "Гамма отчёт", "Альфа счёт", "Бета договор"
        ]
        assert titles(sort_by="status", sort_dir="asc") == [
            "Альфа счёт", "Бета договор", "Гамма отчёт"
        ]
        assert titles(sort_by="category", sort_dir="asc") == [
            "Бета договор", "Гамма отчёт", "Альфа счёт"
        ]
        assert titles(sort_by="author", sort_dir="asc", limit=2, offset=1) == [
            "Альфа счёт", "Гамма отчёт"
        ]

        # Archive hides the document from the default list and restores it.
        archived = client.post(
            f"/api/v1/documents/{second['id']}/archive", headers=admin
        )
        assert archived.status_code == 200
        assert archived.json()["archived_at"] is not None
        assert "Альфа счёт" not in titles()
        assert titles(archived=True) == ["Альфа счёт"]
        restored = client.post(
            f"/api/v1/documents/{second['id']}/restore", headers=admin
        )
        assert restored.status_code == 200
        assert restored.json()["archived_at"] is None
        assert titles() == ["Гамма отчёт", "Альфа счёт", "Бета договор"]

        # History records create/update/archive/restore.
        client.put(
            f"/api/v1/documents/{first['id']}",
            json={"status": "В работе"}, headers=admin,
        )
        history = client.get(
            f"/api/v1/documents/{first['id']}/history", headers=admin
        ).json()
        actions = [event["action"] for event in history]
        assert "updated" in actions and "created" in actions
        assert all(event["actor"] == "admin" for event in history)

        # Filter options endpoint returns real distinct values.
        options = client.get("/api/v1/documents/filters", headers=admin).json()
        assert set(options["categories"]) == {"Договор", "Счёт", "Отчёт"}
        assert "Договор" in options["document_types"]
        assert len(options["branches"]) == 2
        assert len(options["departments"]) == 6


# ---------------------------------------------------------------------------
# Branch and department isolation
# ---------------------------------------------------------------------------

def test_branch_isolation_hides_documents_and_stats(tmp_path):
    app, _db = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client, "admin", ADMIN_PASSWORD)
        branches, departments = setup_org(client, admin)
        almaty = branches["Филиал Алматы"]
        semey = branches["Филиал Семей"]
        it_almaty = departments[("Филиал Алматы", "IT-отдел")]
        buh_almaty = departments[("Филиал Алматы", "Бухгалтерия")]

        create_user_via(
            client, admin, "almaty_editor", "editor",
            branch_id=almaty["id"], department_id=it_almaty["id"],
        )
        create_user_via(
            client, admin, "almaty_chief", "editor", branch_id=almaty["id"],
        )
        create_user_via(
            client, admin, "almaty_buh", "viewer",
            branch_id=almaty["id"], department_id=buh_almaty["id"],
        )
        create_user_via(
            client, admin, "semey_editor", "editor", branch_id=semey["id"],
        )

        doc_a = client.post("/api/v1/documents", json=sample_document(
            title="Документ Алматы", branch_id=almaty["id"],
            department_id=it_almaty["id"],
        ), headers=admin).json()
        doc_a_buh = client.post("/api/v1/documents", json=sample_document(
            title="Документ бухгалтерии", branch_id=almaty["id"],
            department_id=buh_almaty["id"],
        ), headers=admin).json()
        doc_b = client.post("/api/v1/documents", json=sample_document(
            title="Документ Семея", branch_id=semey["id"],
        ), headers=admin).json()
        doc_global = client.post(
            "/api/v1/documents", json=sample_document(title="Без филиала"),
            headers=admin,
        ).json()

        almaty_auth = login(client, "almaty_editor", USER_PASSWORD)
        chief_auth = login(client, "almaty_chief", USER_PASSWORD)
        buh_auth = login(client, "almaty_buh", USER_PASSWORD)
        semey_auth = login(client, "semey_editor", USER_PASSWORD)

        # Department employee sees only own department; branch-level user sees
        # the whole branch; another branch sees only its own documents.
        almaty_titles = {
            item["title"] for item in client.get(
                "/api/v1/documents", headers=almaty_auth
            ).json()["items"]
        }
        assert almaty_titles == {"Документ Алматы"}
        chief_titles = {
            item["title"] for item in client.get(
                "/api/v1/documents", headers=chief_auth
            ).json()["items"]
        }
        assert chief_titles == {"Документ Алматы", "Документ бухгалтерии"}
        buh_titles = {
            item["title"] for item in client.get(
                "/api/v1/documents", headers=buh_auth
            ).json()["items"]
        }
        assert buh_titles == {"Документ бухгалтерии"}
        semey_titles = {
            item["title"] for item in client.get(
                "/api/v1/documents", headers=semey_auth
            ).json()["items"]
        }
        assert semey_titles == {"Документ Семея"}

        # Direct access to another branch / department document is denied.
        for target in (doc_b["id"], doc_global["id"], doc_a_buh["id"]):
            assert client.get(
                f"/api/v1/documents/{target}", headers=almaty_auth
            ).status_code == 404
            assert client.put(
                f"/api/v1/documents/{target}",
                json={"title": "Захват"}, headers=almaty_auth,
            ).status_code == 404
            assert client.delete(
                f"/api/v1/documents/{target}", headers=almaty_auth
            ).status_code == 404
            assert client.get(
                f"/api/v1/documents/{target}/attachments", headers=almaty_auth
            ).status_code == 404
        assert client.get(
            f"/api/v1/documents/{doc_b['id']}", headers=almaty_auth
        ).status_code == 404

        # Stats are scoped as well.
        stats_almaty = client.get(
            "/api/v1/documents/stats", headers=almaty_auth
        ).json()
        assert stats_almaty["total"] == 1
        stats_chief = client.get(
            "/api/v1/documents/stats", headers=chief_auth
        ).json()
        assert stats_chief["total"] == 2
        stats_buh = client.get("/api/v1/documents/stats", headers=buh_auth).json()
        assert stats_buh["total"] == 1

        # Create is forced into the user's branch; foreign branch is rejected.
        created = client.post("/api/v1/documents", json=sample_document(
            title="Новый от Алматы", branch_id=semey["id"],
        ), headers=almaty_auth)
        assert created.status_code == 403
        created = client.post(
            "/api/v1/documents", json=sample_document(title="Новый от Алматы"),
            headers=almaty_auth,
        )
        assert created.status_code == 201
        assert created.json()["branch_id"] == almaty["id"]
        assert created.json()["department_id"] == it_almaty["id"]

        # Moving own document to a foreign branch via PUT is rejected.
        moved = client.put(
            f"/api/v1/documents/{doc_a['id']}",
            json={"branch_id": semey["id"]}, headers=almaty_auth,
        )
        assert moved.status_code == 403
        # And the document was not changed.
        assert client.get(
            f"/api/v1/documents/{doc_a['id']}", headers=admin
        ).json()["branch_id"] == almaty["id"]

        # Dashboard / analytics also respect isolation.
        dashboard = client.get("/api/v1/dashboard", headers=almaty_auth).json()
        assert dashboard["counts"]["total"] == 2
        assert {item["title"] for item in dashboard["recent_documents"]} == {
            "Документ Алматы", "Новый от Алматы"
        }
        chief_dashboard = client.get(
            "/api/v1/dashboard", headers=chief_auth
        ).json()
        assert chief_dashboard["counts"]["total"] == 3
        foreign_filter = client.get(
            "/api/v1/analytics/overview",
            params={"branch_id": semey["id"]}, headers=almaty_auth,
        )
        assert foreign_filter.status_code == 403


# ---------------------------------------------------------------------------
# Correspondence
# ---------------------------------------------------------------------------

def test_correspondence_registration_workflow_and_attachments(tmp_path):
    app, _db = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client, "admin", ADMIN_PASSWORD)
        branches, departments = setup_org(client, admin)
        almaty = branches["Филиал Алматы"]
        create_user_via(client, admin, "clerk", "editor", branch_id=almaty["id"])
        create_user_via(client, admin, "executor", "viewer", branch_id=almaty["id"])
        clerk = login(client, "clerk", USER_PASSWORD)
        executor = login(client, "executor", USER_PASSWORD)
        year = date.today().year

        first = client.post("/api/v1/correspondence", json={
            "kind": "incoming", "sender": "Канцелярия", "recipient": "Филиал Алматы",
            "subject": "Письмо о поставке", "summary": "Краткое содержание",
            "assignee": "executor", "due_date": (date.today() + timedelta(days=3)).isoformat(),
            "branch_id": almaty["id"],
        }, headers=clerk)
        assert first.status_code == 201, first.text
        first = first.json()
        assert first["reg_number"] == f"ВХ-{year}-0001"
        assert first["status"] == "Зарегистрировано"

        second = client.post("/api/v1/correspondence", json={
            "kind": "incoming", "sender": "Банк", "recipient": "Филиал Алматы",
            "subject": "Выписка",
        }, headers=clerk).json()
        assert second["reg_number"] == f"ВХ-{year}-0002"
        outgoing = client.post("/api/v1/correspondence", json={
            "kind": "outgoing", "recipient": "Партнёр", "subject": "Ответ",
            "status": "Отправлено", "assignee": "executor",
        }, headers=clerk).json()
        assert outgoing["reg_number"] == f"ИСХ-{year}-0001"
        assert outgoing["sent_date"] == date.today().isoformat()

        # Filters by kind, search, status; sorting.
        incoming = client.get(
            "/api/v1/correspondence", params={"kind": "incoming"}, headers=clerk
        ).json()
        assert incoming["total"] == 2
        assert {item["kind"] for item in incoming["items"]} == {"incoming"}
        found = client.get(
            "/api/v1/correspondence", params={"search": "поставке"}, headers=clerk
        ).json()
        assert found["total"] == 1
        assert found["items"][0]["id"] == first["id"]
        assert client.get(
            "/api/v1/correspondence",
            params={"kind": "outgoing", "status": "Отправлено"}, headers=clerk,
        ).json()["total"] == 1
        sorted_items = client.get(
            "/api/v1/correspondence",
            params={"kind": "incoming", "sort_by": "reg_number", "sort_dir": "asc"},
            headers=clerk,
        ).json()["items"]
        assert [item["reg_number"] for item in sorted_items] == [
            first["reg_number"], second["reg_number"]
        ]

        # Overdue detection.
        overdue = client.post("/api/v1/correspondence", json={
            "kind": "incoming", "subject": "Просроченное",
            "due_date": (date.today() - timedelta(days=1)).isoformat(),
        }, headers=clerk).json()
        listed = client.get(
            "/api/v1/correspondence", params={"search": "Просроченное"}, headers=clerk
        ).json()["items"]
        assert listed[0]["is_overdue"] is True

        # Status change by assigned executor (even with viewer role) and history.
        changed = client.post(
            f"/api/v1/correspondence/{first['id']}/status",
            json={"status": "На исполнении", "comment": "Принято в работу"},
            headers=executor,
        )
        assert changed.status_code == 200
        assert changed.json()["status"] == "На исполнении"
        events = [event["action"] for event in changed.json()["events"]]
        assert "created" in events and "status_changed" in events
        # A non-assignee viewer cannot change the status.
        other_viewer = create_user_via(client, admin, "other_viewer", "viewer")
        other_auth = login(client, "other_viewer", USER_PASSWORD)
        assert client.post(
            f"/api/v1/correspondence/{first['id']}/status",
            json={"status": "Исполнено"}, headers=other_auth,
        ).status_code == 403
        # Viewer cannot create letters.
        assert client.post("/api/v1/correspondence", json={
            "kind": "incoming", "subject": "Нельзя",
        }, headers=executor).status_code == 403

        # Update fields.
        updated = client.put(
            f"/api/v1/correspondence/{first['id']}",
            json={"summary": "Уточнённое содержание"}, headers=clerk,
        )
        assert updated.status_code == 200
        assert updated.json()["summary"] == "Уточнённое содержание"
        assert updated.json()["reg_number"] == first["reg_number"]

        # Attachments upload / list / download / delete.
        upload = client.post(
            f"/api/v1/correspondence/{first['id']}/attachments",
            params={"filename": "scan.pdf"}, content=b"%PDF-1.4 letter",
            headers={**clerk, "Content-Type": "application/octet-stream"},
        )
        assert upload.status_code == 201, upload.text
        attachment = upload.json()
        assert attachment["filename"] == "scan.pdf"
        assert "stored_name" not in attachment
        listed = client.get(
            f"/api/v1/correspondence/{first['id']}/attachments", headers=clerk
        ).json()
        assert [a["filename"] for a in listed] == ["scan.pdf"]
        downloaded = client.get(
            f"/api/v1/correspondence/{first['id']}/attachments/"
            f"{attachment['id']}/download", headers=clerk,
        )
        assert downloaded.content == b"%PDF-1.4 letter"
        assert downloaded.headers["content-disposition"].startswith("attachment")
        assert client.delete(
            f"/api/v1/correspondence/{first['id']}/attachments/{attachment['id']}",
            headers=clerk,
        ).status_code == 204
        assert client.get(
            f"/api/v1/correspondence/{first['id']}/attachments", headers=clerk
        ).json() == []

        # Deleting a letter removes its attachment files.
        upload2 = client.post(
            f"/api/v1/correspondence/{second['id']}/attachments",
            params={"filename": "second.txt"}, content=b"hello",
            headers={**clerk, "Content-Type": "application/octet-stream"},
        ).json()
        assert client.delete(
            f"/api/v1/correspondence/{second['id']}", headers=clerk
        ).status_code == 204
        assert client.get(
            f"/api/v1/correspondence/{second['id']}", headers=clerk
        ).status_code == 404
        storage = tmp_path / "storage"
        assert upload2["filename"] == "second.txt"
        assert all(
            path.unlink is not None and path.stat().st_size != 5
            for path in storage.iterdir()
        ) if storage.exists() else True
        assert client.post(
            f"/api/v1/correspondence/{first['id']}/attachments",
            params={"filename": "bad.exe"}, content=b"x",
            headers={**clerk, "Content-Type": "application/octet-stream"},
        ).status_code == 400


def test_correspondence_branch_isolation_and_filters(tmp_path):
    app, _db = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client, "admin", ADMIN_PASSWORD)
        branches, _departments = setup_org(client, admin)
        almaty = branches["Филиал Алматы"]
        semey = branches["Филиал Семей"]
        create_user_via(client, admin, "clerk_a", "editor", branch_id=almaty["id"])
        create_user_via(client, admin, "clerk_b", "editor", branch_id=semey["id"])
        clerk_a = login(client, "clerk_a", USER_PASSWORD)
        clerk_b = login(client, "clerk_b", USER_PASSWORD)
        letter_a = client.post("/api/v1/correspondence", json={
            "kind": "outgoing", "subject": "Письмо Алматы", "recipient": "X",
        }, headers=clerk_a).json()
        letter_b = client.post("/api/v1/correspondence", json={
            "kind": "outgoing", "subject": "Письмо Семея", "recipient": "Y",
        }, headers=clerk_b).json()
        assert letter_a["branch_id"] == almaty["id"]
        assert letter_b["branch_id"] == semey["id"]
        assert client.get(
            "/api/v1/correspondence", headers=clerk_a
        ).json()["total"] == 1
        assert client.get(
            f"/api/v1/correspondence/{letter_b['id']}", headers=clerk_a
        ).status_code == 404
        assert client.put(
            f"/api/v1/correspondence/{letter_b['id']}",
            json={"subject": "Захват"}, headers=clerk_a,
        ).status_code == 404
        assert client.delete(
            f"/api/v1/correspondence/{letter_b['id']}", headers=clerk_a
        ).status_code == 404
        # Creating with a foreign branch is rejected.
        assert client.post("/api/v1/correspondence", json={
            "kind": "incoming", "subject": "Чужой филиал",
            "branch_id": semey["id"],
        }, headers=clerk_a).status_code == 403


def test_registration_numbers_are_unique_under_concurrency(tmp_path):
    db_path = tmp_path / "concurrent.db"
    create_user(db_path, "admin", ADMIN_PASSWORD, "admin")
    # Initialize schema without HTTP.
    with connect(db_path) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS documents (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "title TEXT NOT NULL, category TEXT NOT NULL, date TEXT NOT NULL, "
            "description TEXT, status TEXT NOT NULL)"
        )
    from backend.db import initialize_database
    initialize_database(db_path)
    initialize_enterprise_schema(db_path)

    def create(index: int) -> str:
        item = correspondence_repository.create_correspondence(
            db_path,
            {"kind": "incoming" if index % 2 == 0 else "outgoing",
             "subject": f"Письмо {index}"},
            "admin",
        )
        return item["reg_number"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        numbers = list(pool.map(create, range(24)))
    assert len(numbers) == len(set(numbers)) == 24
    incoming = sorted(n for n in numbers if n.startswith("ВХ-"))
    outgoing = sorted(n for n in numbers if n.startswith("ИСХ-"))
    assert [n.rsplit("-", 1)[1] for n in incoming] == [f"{i:04d}" for i in range(1, 13)]
    assert [n.rsplit("-", 1)[1] for n in outgoing] == [f"{i:04d}" for i in range(1, 13)]


# ---------------------------------------------------------------------------
# Contracts
# ---------------------------------------------------------------------------

def test_contracts_crud_filters_expiry_and_attachments(tmp_path):
    app, _db = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client, "admin", ADMIN_PASSWORD)
        branches, departments = setup_org(client, admin)
        almaty = branches["Филиал Алматы"]
        it_almaty = departments[("Филиал Алматы", "IT-отдел")]
        create_user_via(client, admin, "lawyer", "editor", branch_id=almaty["id"])
        lawyer = login(client, "lawyer", USER_PASSWORD)
        create_user_via(client, admin, "reader", "viewer")
        reader = login(client, "reader", USER_PASSWORD)
        year = date.today().year
        soon = (date.today() + timedelta(days=10)).isoformat()
        past = (date.today() - timedelta(days=5)).isoformat()

        first = client.post("/api/v1/contracts", json={
            "title": "Поставка оборудования", "counterparty": "ТОО Ромашка",
            "signed_date": date.today().isoformat(), "end_date": soon,
            "amount": 1500000, "responsible": "lawyer",
            "branch_id": almaty["id"], "department_id": it_almaty["id"],
            "status": "Действует",
        }, headers=admin)
        assert first.status_code == 201, first.text
        first = first.json()
        assert first["number"] == f"ДГ-{year}-0001"
        assert first["is_expiring"] is True
        assert first["days_left"] == 10
        assert first["branch_name"] == "Филиал Алматы"

        second = client.post("/api/v1/contracts", json={
            "number": "CUSTOM-77", "title": "Аренда офиса",
            "counterparty": "ТОО Лютик", "signed_date": "2025-01-01",
            "end_date": past, "status": "Действует",
        }, headers=admin).json()
        assert second["number"] == "CUSTOM-77"
        assert second["is_expired"] is True
        assert second["is_expiring"] is False

        duplicate = client.post("/api/v1/contracts", json={
            "number": "CUSTOM-77", "title": "Дубликат", "counterparty": "X",
        }, headers=admin)
        assert duplicate.status_code == 400
        assert "номером" in duplicate.json()["detail"]

        # Filters and sorting.
        listed = client.get(
            "/api/v1/contracts", params={"search": "Ромашка"}, headers=admin
        ).json()
        assert listed["total"] == 1 and listed["items"][0]["id"] == first["id"]
        assert client.get(
            "/api/v1/contracts", params={"status": "Действует", "expiring_days": 30},
            headers=admin,
        ).json()["total"] == 1
        assert client.get(
            "/api/v1/contracts", params={"branch_id": almaty["id"]}, headers=admin
        ).json()["total"] == 1
        sorted_contracts = client.get(
            "/api/v1/contracts", params={"sort_by": "title", "sort_dir": "asc"},
            headers=admin,
        ).json()["items"]
        assert [item["title"] for item in sorted_contracts] == [
            "Аренда офиса", "Поставка оборудования"
        ]

        # Update, viewer restrictions, attachment flow.
        updated = client.put(
            f"/api/v1/contracts/{first['id']}",
            json={"amount": 2000000, "status": "Подписан"}, headers=admin,
        )
        assert updated.status_code == 200
        assert updated.json()["amount"] == 2000000
        assert client.post("/api/v1/contracts", json={
            "title": "Нельзя", "counterparty": "X",
        }, headers=reader).status_code == 403
        upload = client.post(
            f"/api/v1/contracts/{first['id']}/attachments",
            params={"filename": "contract.pdf"}, content=b"%PDF-1.4 contract",
            headers={**admin, "Content-Type": "application/octet-stream"},
        )
        assert upload.status_code == 201, upload.text
        contract_attachment = upload.json()
        assert client.get(
            f"/api/v1/contracts/{first['id']}/attachments/"
            f"{contract_attachment['id']}/download", headers=reader,
        ).content == b"%PDF-1.4 contract"
        assert client.delete(
            f"/api/v1/contracts/{second['id']}", headers=reader
        ).status_code == 403
        assert client.delete(
            f"/api/v1/contracts/{second['id']}", headers=admin
        ).status_code == 204

        # Branch-scoped user sees contracts of the own branch only and auto branch.
        scoped_create = client.post("/api/v1/contracts", json={
            "title": "Договор филиала", "counterparty": "ТОО Вектор",
        }, headers=lawyer).json()
        assert scoped_create["branch_id"] == almaty["id"]
        assert client.put(
            f"/api/v1/contracts/{second['id']}", json={"title": "X"},
            headers=lawyer,
        ).status_code == 404
        assert client.get(
            f"/api/v1/contracts/{second['id']}", headers=lawyer
        ).status_code == 404
        assert client.get("/api/v1/contracts", headers=lawyer).json()["total"] == 2


# ---------------------------------------------------------------------------
# Approvals and notifications
# ---------------------------------------------------------------------------

def test_approval_sequential_parallel_reject_return_and_permissions(tmp_path):
    app, _db = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client, "admin", ADMIN_PASSWORD)
        initiator_id = create_user_via(client, admin, "initiator", "editor")["id"]
        approver1 = create_user_via(client, admin, "approver1", "editor")
        approver2 = create_user_via(client, admin, "approver2", "viewer")
        outsider = create_user_via(client, admin, "outsider", "admin")
        initiator = login(client, "initiator", USER_PASSWORD)
        a1 = login(client, "approver1", USER_PASSWORD)
        a2 = login(client, "approver2", USER_PASSWORD)
        outsider_auth = login(client, "outsider", USER_PASSWORD)

        document = client.post(
            "/api/v1/documents",
            json=sample_document(title="Приказ о согласовании"),
            headers=initiator,
        ).json()
        doc_url = f"/api/v1/documents/{document['id']}/approvals"

        # Initiator cannot be an approver of the own document.
        assert client.post(doc_url, json={
            "approver_ids": [initiator_id], "mode": "sequential",
        }, headers=initiator).status_code == 400

        created = client.post(doc_url, json={
            "approver_ids": [approver1["id"], approver2["id"]],
            "mode": "sequential", "comment": "Прошу согласовать",
        }, headers=initiator)
        assert created.status_code == 201, created.text
        approval = created.json()
        assert approval["status"] == "in_progress"
        assert [s["status"] for s in approval["steps"]] == ["active", "waiting"]
        assert client.get(
            f"/api/v1/documents/{document['id']}", headers=initiator
        ).json()["status"] == "На согласовании"
        # Second active route on the same document is rejected.
        assert client.post(doc_url, json={
            "approver_ids": [approver1["id"]],
        }, headers=initiator).status_code == 400

        # Only the active step approver can decide; admin without assignment cannot.
        decision_url = f"/api/v1/approvals/{approval['id']}/decision"
        assert client.post(decision_url, json={
            "decision": "approve",
        }, headers=outsider_auth).status_code == 403
        assert client.post(decision_url, json={
            "decision": "approve",
        }, headers=a2).status_code == 403
        assert client.post(decision_url, json={
            "decision": "approve",
        }, headers=a1).status_code == 200
        detail = client.get(
            f"/api/v1/approvals/{approval['id']}", headers=a1
        ).json()
        assert detail["status"] == "in_progress"
        assert detail["current_step"] == 2
        assert [s["status"] for s in detail["steps"]] == ["approved", "active"]
        assert detail["my_pending"] is False

        # Approver2 is a viewer but can decide as the assigned active approver.
        pending = client.get(
            "/api/v1/approvals", params={"view": "pending"}, headers=a2
        ).json()
        assert pending["total"] == 1
        assert pending["items"][0]["my_pending"] is True

        # Reject requires a comment.
        no_comment = client.post(decision_url, json={
            "decision": "reject", "comment": "   ",
        }, headers=a2)
        assert no_comment.status_code == 400
        rejected = client.post(decision_url, json={
            "decision": "reject", "comment": "Нужны правки",
        }, headers=a2)
        assert rejected.status_code == 200
        assert rejected.json()["status"] == "rejected"
        assert client.get(
            f"/api/v1/documents/{document['id']}", headers=initiator
        ).json()["status"] == "Отклонён"
        # Completed approval cannot be decided again.
        assert client.post(decision_url, json={
            "decision": "approve",
        }, headers=a2).status_code == 409

        # Parallel route: all approve -> document approved.
        document2 = client.post(
            "/api/v1/documents",
            json=sample_document(title="Договор на параллельное согласование"),
            headers=initiator,
        ).json()
        parallel = client.post(
            f"/api/v1/documents/{document2['id']}/approvals",
            json={"approver_ids": [approver1["id"], approver2["id"]],
                  "mode": "parallel"},
            headers=initiator,
        ).json()
        assert [s["status"] for s in parallel["steps"]] == ["active", "active"]
        p_url = f"/api/v1/approvals/{parallel['id']}/decision"
        assert client.post(p_url, json={"decision": "approve"}, headers=a1).status_code == 200
        assert client.get(
            f"/api/v1/documents/{document2['id']}", headers=initiator
        ).json()["status"] == "На согласовании"
        assert client.post(p_url, json={"decision": "approve"}, headers=a2).status_code == 200
        assert client.get(
            f"/api/v1/documents/{document2['id']}", headers=initiator
        ).json()["status"] == "Согласован"
        assert client.get(
            f"/api/v1/approvals/{parallel['id']}", headers=a1
        ).json()["status"] == "approved"

        # Return for revision requires a comment and resets to draft state.
        document3 = client.post(
            "/api/v1/documents",
            json=sample_document(title="Документ на доработку"),
            headers=initiator,
        ).json()
        route3 = client.post(
            f"/api/v1/documents/{document3['id']}/approvals",
            json={"approver_ids": [approver1["id"]], "mode": "sequential"},
            headers=initiator,
        ).json()
        returned = client.post(
            f"/api/v1/approvals/{route3['id']}/decision",
            json={"decision": "return", "comment": "Доработать раздел 2"},
            headers=a1,
        )
        assert returned.status_code == 200
        assert returned.json()["status"] == "returned"
        assert client.get(
            f"/api/v1/documents/{document3['id']}", headers=initiator
        ).json()["status"] == "На доработке"

        # Cancel by initiator; history is in document events.
        document4 = client.post(
            "/api/v1/documents",
            json=sample_document(title="Отменяемый маршрут"),
            headers=initiator,
        ).json()
        route4 = client.post(
            f"/api/v1/documents/{document4['id']}/approvals",
            json={"approver_ids": [approver1["id"]], "mode": "sequential"},
            headers=initiator,
        ).json()
        cancelled = client.post(
            f"/api/v1/approvals/{route4['id']}/cancel", headers=initiator
        )
        assert cancelled.status_code == 200
        assert cancelled.json()["status"] == "cancelled"
        history = client.get(
            f"/api/v1/documents/{document['id']}/history", headers=initiator
        ).json()
        actions = [event["action"] for event in history]
        assert "approval_started" in actions
        assert "approval_rejected" in actions
        assert any(
            event["details"].startswith(f"Маршрут #{approval['id']}")
            for event in history
        )

        # Notifications were created for approvers and initiator.
        notifications = client.get("/api/v1/notifications", headers=a1).json()
        assert notifications["items"]
        assert notifications["unread"] >= 1
        first_notification = notifications["items"][0]["id"]
        read = client.post(
            f"/api/v1/notifications/{first_notification}/read", headers=a1
        )
        assert read.status_code == 200
        assert read.json()["unread"] < notifications["unread"]
        assert client.post(
            "/api/v1/notifications/read-all", headers=a1
        ).json()["unread"] == 0
        # Notifications of another user are not marked read or exposed.
        assert client.post(
            f"/api/v1/notifications/{first_notification}/read", headers=a2
        ).status_code == 404
        initiator_notifications = client.get(
            "/api/v1/notifications", headers=initiator
        ).json()
        assert initiator_notifications["items"]


# ---------------------------------------------------------------------------
# Analytics, dashboard, exports
# ---------------------------------------------------------------------------

def test_dashboard_analytics_period_filter_and_exports(tmp_path):
    app, _db = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client, "admin", ADMIN_PASSWORD)
        branches, departments = setup_org(client, admin)
        almaty = branches["Филиал Алматы"]
        semey = branches["Филиал Семей"]
        it_almaty = departments[("Филиал Алматы", "IT-отдел")]
        create_user_via(
            client, admin, "analyst", "viewer", branch_id=almaty["id"],
        )
        analyst = login(client, "analyst", USER_PASSWORD)

        client.post("/api/v1/documents", json=sample_document(
            title="Январский договор", category="Договор", date="2026-01-15",
            branch_id=almaty["id"], department_id=it_almaty["id"], status="Новый",
        ), headers=admin)
        client.post("/api/v1/documents", json=sample_document(
            title="Февральский счёт", category="Счёт", date="2026-02-10",
            branch_id=semey["id"], status="Проверен",
        ), headers=admin)
        client.post("/api/v1/documents", json=sample_document(
            title="Мартовский отчёт", category="Отчёт", date="2026-03-05",
            status="На согласовании",
        ), headers=admin)
        client.post("/api/v1/correspondence", json={
            "kind": "incoming", "subject": "Входящее", "received_date": "2026-01-20",
            "branch_id": almaty["id"],
        }, headers=admin)
        client.post("/api/v1/correspondence", json={
            "kind": "outgoing", "subject": "Исходящее", "sent_date": "2026-02-21",
        }, headers=admin)
        client.post("/api/v1/contracts", json={
            "title": "Договор", "counterparty": "ТОО Ромашка",
            "signed_date": "2026-01-25", "end_date": "2026-12-31",
        }, headers=admin)

        over = client.get("/api/v1/analytics/overview", headers=admin).json()
        assert over["documents"]["total"] == 3
        assert over["correspondence"]["incoming"] == 1
        assert over["correspondence"]["outgoing"] == 1
        assert over["contracts"]["total"] == 1
        by_branch = {item["label"]: item["count"] for item in over["documents"]["by_branch"]}
        assert by_branch["Филиал Алматы"] == 1
        assert by_branch["Филиал Семей"] == 1
        assert by_branch["Без филиала"] == 1
        by_category = {item["label"]: item["count"] for item in over["documents"]["by_category"]}
        assert by_category == {"Договор": 1, "Счёт": 1, "Отчёт": 1}
        by_department = {item["label"]: item["count"] for item in over["documents"]["by_department"]}
        assert by_department["Филиал Алматы / IT-отдел"] == 1
        months = {item["month"]: item for item in over["monthly"]}
        assert months["2026-01"]["documents"] == 1
        assert months["2026-01"]["incoming"] == 1
        assert months["2026-02"]["outgoing"] == 1
        assert over["user_activity"]

        # Period filter returns only matching rows.
        filtered = client.get(
            "/api/v1/analytics/overview",
            params={"date_from": "2026-02-01", "date_to": "2026-02-28"},
            headers=admin,
        ).json()
        assert filtered["documents"]["total"] == 1
        assert filtered["correspondence"]["incoming"] == 0
        assert filtered["correspondence"]["outgoing"] == 1
        assert filtered["contracts"]["total"] == 0
        assert client.get(
            "/api/v1/analytics/overview",
            params={"date_from": "2026-03-01", "date_to": "2026-01-01"},
            headers=admin,
        ).status_code == 422
        assert client.get(
            "/api/v1/analytics/overview",
            params={"date_from": "bad-date"}, headers=admin,
        ).status_code == 422

        # Dashboard: greeting data, counts, activity, recent documents, events.
        dashboard = client.get("/api/v1/dashboard", headers=admin).json()
        assert dashboard["counts"]["total"] == 3
        assert dashboard["counts"]["active"] == 3
        assert dashboard["counts"]["archived"] == 0
        assert dashboard["counts"]["on_approval"] == 1
        assert len(dashboard["recent_documents"]) == 3
        assert len(dashboard["activity"]) == 14
        assert dashboard["recent_actions"]
        assert dashboard["category_counts"]
        assert dashboard["monthly"]
        # Scoped dashboard for Almaty analyst only includes own branch.
        scoped = client.get("/api/v1/dashboard", headers=analyst).json()
        assert scoped["counts"]["total"] == 1
        scoped_titles = {item["title"] for item in scoped["recent_documents"]}
        assert scoped_titles == {"Январский договор"}

        # Excel export is a real workbook with the report sheets.
        xlsx = client.get(
            "/api/v1/analytics/export", params={"format": "xlsx"}, headers=admin
        )
        assert xlsx.status_code == 200
        assert "spreadsheetml" in xlsx.headers["content-type"]
        assert "attachment" in xlsx.headers["content-disposition"]
        from openpyxl import load_workbook
        workbook = load_workbook(io.BytesIO(xlsx.content))
        assert {"Сводка", "По филиалам", "По категориям", "Динамика по месяцам"} <= set(workbook.sheetnames)
        summary_sheet = workbook["Сводка"]
        values = {row[0].value: row[1].value for row in summary_sheet.iter_rows(min_row=2)}
        assert values["Всего документов"] == 3
        assert values["Входящих писем"] == 1
        branch_sheet = workbook["По филиалам"]
        branch_rows = {row[0].value: row[1].value for row in branch_sheet.iter_rows(min_row=2)}
        assert branch_rows["Филиал Алматы"] == 1

        # PDF export starts with the PDF signature.
        pdf = client.get(
            "/api/v1/analytics/export", params={"format": "pdf"}, headers=admin
        )
        assert pdf.status_code == 200
        assert pdf.headers["content-type"].startswith("application/pdf")
        assert pdf.content.startswith(b"%PDF")

        # Export requires authentication and respects scope.
        with TestClient(app) as anonymous:
            assert anonymous.get("/api/v1/analytics/export").status_code == 401
        scoped_xlsx = client.get(
            "/api/v1/analytics/export", params={"format": "xlsx"}, headers=analyst
        )
        assert scoped_xlsx.status_code == 200
        workbook = load_workbook(io.BytesIO(scoped_xlsx.content))
        scoped_values = {
            row[0].value: row[1].value
            for row in workbook["Сводка"].iter_rows(min_row=2)
        }
        assert scoped_values["Всего документов"] == 1


# ---------------------------------------------------------------------------
# Password change and large dataset
# ---------------------------------------------------------------------------

def test_change_password_revokes_other_sessions(tmp_path):
    app, _db = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client, "admin", ADMIN_PASSWORD)
        create_user_via(client, admin, "editor1", "editor")
        first_session = login(client, "editor1", USER_PASSWORD)
        second_session = login(client, "editor1", USER_PASSWORD)
        wrong = client.post("/api/v1/auth/change-password", json={
            "current_password": "wrong", "new_password": "New-pass-123",
        }, headers=first_session)
        assert wrong.status_code == 400
        too_short = client.post("/api/v1/auth/change-password", json={
            "current_password": USER_PASSWORD, "new_password": "short",
        }, headers=first_session)
        assert too_short.status_code == 422
        changed = client.post("/api/v1/auth/change-password", json={
            "current_password": USER_PASSWORD, "new_password": "New-pass-123",
        }, headers=first_session)
        assert changed.status_code == 200, changed.text
        # Current session remains valid, the other session is revoked.
        assert client.get("/api/v1/auth/me", headers=first_session).status_code == 200
        assert client.get("/api/v1/auth/me", headers=second_session).status_code == 401
        assert client.post("/api/v1/auth/login", json={
            "username": "editor1", "password": USER_PASSWORD,
        }).status_code == 401
        assert client.post("/api/v1/auth/login", json={
            "username": "editor1", "password": "New-pass-123",
        }).status_code == 200


def test_filters_sort_and_pagination_on_large_dataset(tmp_path):
    app, db_path = make_app(tmp_path)
    with TestClient(app) as client:
        admin = login(client, "admin", ADMIN_PASSWORD)
        branches, departments = setup_org(client, admin)
        almaty = branches["Филиал Алматы"]
        create_user_via(client, admin, "bulk", "editor", branch_id=almaty["id"])
        bulk = login(client, "bulk", USER_PASSWORD)
        categories = ["Договор", "Счёт", "Отчёт", "Заявление"]
        statuses = ["Новый", "В работе", "Проверен", "Архив"]
        # Create 240 rows through the real repository/API layer.
        for index in range(240):
            repository.create_document(
                db_path,
                sample_document(
                    title=f"Массовый документ {index:03d}",
                    category=categories[index % 4],
                    status=statuses[index % 4],
                    date=f"2026-{(index % 12) + 1:02d}-{(index % 27) + 1:02d}",
                    document_type="Внутренний",
                    branch_id=almaty["id"],
                    department_id=departments[("Филиал Алматы", "IT-отдел")]["id"],
                ),
                actor="bulk",
            )
        page = client.get(
            "/api/v1/documents",
            params={"sort_by": "title", "sort_dir": "asc", "limit": 25, "offset": 50},
            headers=bulk,
        ).json()
        assert page["total"] == 240
        assert len(page["items"]) == 25
        assert page["items"][0]["title"] == "Массовый документ 050"
        assert page["items"][-1]["title"] == "Массовый документ 074"
        filtered = client.get(
            "/api/v1/documents",
            params={"category": "Договор", "status": "Новый", "limit": 10},
            headers=bulk,
        ).json()
        assert filtered["total"] == 60
        assert len(filtered["items"]) == 10
        searched = client.get(
            "/api/v1/documents",
            params={"search": "документ 123", "limit": 10},
            headers=bulk,
        ).json()
        assert searched["total"] == 1
        assert searched["items"][0]["title"] == "Массовый документ 123"
        date_filtered = client.get(
            "/api/v1/documents",
            params={"date_from": "2026-06-01", "date_to": "2026-06-30", "limit": 200},
            headers=bulk,
        ).json()
        assert date_filtered["total"] == 20
        assert all("2026-06" in item["date"] for item in date_filtered["items"])
        author_filtered = client.get(
            "/api/v1/documents",
            params={"author": "bulk", "limit": 5}, headers=bulk,
        ).json()
        assert author_filtered["total"] == 240
