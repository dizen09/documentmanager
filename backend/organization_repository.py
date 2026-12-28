"""Organization structure: branches, departments, employees and access scope."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from .db import connect
from .repository import utc_now


class OrganizationError(ValueError):
    """Invalid organization data (HTTP 400)."""


class OrganizationLinkedError(OrganizationError):
    """Object cannot be deleted because related data exists (HTTP 409)."""


# ---------------------------------------------------------------------------
# Access scope helpers
# ---------------------------------------------------------------------------

def user_scope(db_path: Path, user: dict | None) -> dict:
    """Compute the data scope for a user.

    ``all``       - administrator or legacy account without a branch;
    ``branch``    - branch head or branch-level employee;
    ``department``- department employee (own department and branch-level docs).
    """
    if not user or user.get("role") == "admin":
        return {"mode": "all"}
    user_id = user.get("id")
    branch_id = user.get("branch_id")
    department_id = user.get("department_id")
    with connect(db_path) as connection:
        if branch_id:
            branch = connection.execute(
                "SELECT id, head_user_id FROM branches WHERE id = ?", (branch_id,)
            ).fetchone()
            if branch is not None and branch["head_user_id"] == user_id:
                return {"mode": "branch", "branch_id": branch_id}
        if department_id:
            department = connection.execute(
                "SELECT id, branch_id, head_user_id FROM departments WHERE id = ?",
                (department_id,),
            ).fetchone()
            if department is not None:
                scope_branch = branch_id or department["branch_id"]
                if department["head_user_id"] == user_id:
                    return {
                        "mode": "branch",
                        "branch_id": scope_branch,
                        "department_id": department_id,
                    }
                return {
                    "mode": "department",
                    "branch_id": scope_branch,
                    "department_id": department_id,
                }
    if branch_id:
        return {"mode": "branch", "branch_id": branch_id}
    return {"mode": "all"}


def scope_sql(scope: dict, alias: str = "documents") -> tuple[str, list[Any]]:
    """Return an SQL condition and params restricting rows to the scope."""
    mode = scope.get("mode", "all")
    if mode == "all":
        return "", []
    prefix = f"{alias}." if alias else ""
    if mode == "branch":
        return f"{prefix}branch_id = ?", [scope["branch_id"]]
    if mode == "department":
        return (
            f"{prefix}branch_id = ? AND ({prefix}department_id = ? "
            f"OR {prefix}department_id IS NULL)",
            [scope["branch_id"], scope["department_id"]],
        )
    return "", []


def can_access_row(scope: dict, row: Any, alias: str = "") -> bool:
    """Check whether a row with branch_id/department_id is in the scope."""
    mode = scope.get("mode", "all")
    if mode == "all":
        return True
    data = row
    branch_id = data["branch_id"] if "branch_id" in data.keys() else None
    department_id = (
        data["department_id"] if "department_id" in data.keys() else None
    )
    if branch_id != scope.get("branch_id"):
        return False
    if mode == "department":
        return department_id in (scope.get("department_id"), None)
    return True


def scope_branch_for_write(scope: dict, branch_id: int | None,
                           department_id: int | None) -> tuple[int | None, int | None]:
    """Restrict a write to the user's scope; raises PermissionError."""
    mode = scope.get("mode", "all")
    if mode == "all":
        return branch_id, department_id
    if branch_id is not None and branch_id != scope["branch_id"]:
        raise PermissionError("Нельзя работать с данными другого филиала")
    branch_id = scope["branch_id"]
    if mode == "department":
        own_department = scope.get("department_id")
        if department_id is not None and department_id != own_department:
            raise PermissionError("Нельзя работать с данными другого подразделения")
        if department_id is None:
            department_id = own_department
    elif department_id is not None and branch_id is not None:
        pass
    return branch_id, department_id


def can_manage_org(db_path: Path, user: dict, branch_id: int | None,
                   department_id: int | None = None) -> bool:
    """Admin manages everything; heads manage their own unit."""
    if user.get("role") == "admin":
        return True
    user_id = user.get("id")
    with connect(db_path) as connection:
        if branch_id is None:
            return False
        branch = connection.execute(
            "SELECT head_user_id FROM branches WHERE id = ?", (branch_id,)
        ).fetchone()
        if branch is None:
            return False
        if branch["head_user_id"] == user_id:
            return True
        if department_id is not None:
            department = connection.execute(
                "SELECT head_user_id FROM departments WHERE id = ? AND branch_id = ?",
                (department_id, branch_id),
            ).fetchone()
            if department is not None and department["head_user_id"] == user_id:
                return True
    return False


def can_manage_users(db_path: Path, user: dict) -> bool:
    return user.get("role") == "admin"


# ---------------------------------------------------------------------------
# Branches and departments
# ---------------------------------------------------------------------------

def _branch_dict(row: Any) -> dict:
    keys = row.keys()
    return {
        "id": row["id"],
        "name": row["name"],
        "code": row["code"] if "code" in keys else "",
        "city": row["city"] if "city" in keys else "",
        "address": row["address"] if "address" in keys else "",
        "head_user_id": row["head_user_id"],
        "head_username": row["head_username"] if "head_username" in keys else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _department_dict(row: Any) -> dict:
    keys = row.keys()
    return {
        "id": row["id"],
        "branch_id": row["branch_id"],
        "name": row["name"],
        "head_user_id": row["head_user_id"],
        "head_username": row["head_username"] if "head_username" in keys else None,
        "branch_name": row["branch_name"] if "branch_name" in keys else None,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _validate_head(connection: Any, head_user_id: int | None) -> int | None:
    if head_user_id is None:
        return None
    row = connection.execute(
        "SELECT id FROM users WHERE id = ?", (head_user_id,)
    ).fetchone()
    if row is None:
        raise OrganizationError("Руководитель не найден")
    return head_user_id


def list_branches(db_path: Path) -> list[dict]:
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT b.*, u.username AS head_username FROM branches b "
            "LEFT JOIN users u ON u.id = b.head_user_id ORDER BY b.name"
        ).fetchall()
        result = []
        for row in rows:
            branch = _branch_dict(row)
            branch["department_count"] = connection.execute(
                "SELECT COUNT(*) FROM departments WHERE branch_id = ?",
                (row["id"],),
            ).fetchone()[0]
            branch["employee_count"] = connection.execute(
                "SELECT COUNT(*) FROM users WHERE branch_id = ?", (row["id"],)
            ).fetchone()[0]
            result.append(branch)
        return result


def get_branch(db_path: Path, branch_id: int) -> dict | None:
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT b.*, u.username AS head_username FROM branches b "
            "LEFT JOIN users u ON u.id = b.head_user_id WHERE b.id = ?",
            (branch_id,),
        ).fetchone()
    return _branch_dict(row) if row else None


def create_branch(db_path: Path, data: dict) -> dict:
    name = (data.get("name") or "").strip()
    if not name:
        raise OrganizationError("Название филиала обязательно")
    if len(name) > 150:
        raise OrganizationError("Название филиала слишком длинное")
    now = utc_now()
    with connect(db_path) as connection:
        head_user_id = _validate_head(connection, data.get("head_user_id"))
        try:
            cursor = connection.execute(
                "INSERT INTO branches (name, code, city, address, head_user_id, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    name,
                    (data.get("code") or "").strip()[:50],
                    (data.get("city") or "").strip()[:100],
                    (data.get("address") or "").strip()[:300],
                    head_user_id,
                    now,
                    now,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise OrganizationError("Филиал с таким названием уже существует") from exc
        branch_id = cursor.lastrowid
    result = get_branch(db_path, branch_id)
    assert result is not None
    return result


def update_branch(db_path: Path, branch_id: int, data: dict) -> dict | None:
    existing = get_branch(db_path, branch_id)
    if existing is None:
        return None
    name = (data.get("name", existing["name"]) or "").strip()
    if not name:
        raise OrganizationError("Название филиала обязательно")
    now = utc_now()
    with connect(db_path) as connection:
        head_user_id = _validate_head(
            connection,
            data.get("head_user_id", existing["head_user_id"]),
        )
        try:
            connection.execute(
                "UPDATE branches SET name = ?, code = ?, city = ?, address = ?, "
                "head_user_id = ?, updated_at = ? WHERE id = ?",
                (
                    name,
                    (data.get("code", existing["code"]) or "").strip()[:50],
                    (data.get("city", existing["city"]) or "").strip()[:100],
                    (data.get("address", existing["address"]) or "").strip()[:300],
                    head_user_id,
                    now,
                    branch_id,
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise OrganizationError("Филиал с таким названием уже существует") from exc
    return get_branch(db_path, branch_id)


def branch_dependencies(db_path: Path, branch_id: int) -> dict:
    with connect(db_path) as connection:
        return {
            "departments": connection.execute(
                "SELECT COUNT(*) FROM departments WHERE branch_id = ?", (branch_id,)
            ).fetchone()[0],
            "employees": connection.execute(
                "SELECT COUNT(*) FROM users WHERE branch_id = ?", (branch_id,)
            ).fetchone()[0],
            "documents": connection.execute(
                "SELECT COUNT(*) FROM documents WHERE branch_id = ?", (branch_id,)
            ).fetchone()[0],
            "correspondence": connection.execute(
                "SELECT COUNT(*) FROM correspondence WHERE branch_id = ?", (branch_id,)
            ).fetchone()[0],
            "contracts": connection.execute(
                "SELECT COUNT(*) FROM contracts WHERE branch_id = ?", (branch_id,)
            ).fetchone()[0],
        }


def delete_branch(db_path: Path, branch_id: int) -> bool:
    if get_branch(db_path, branch_id) is None:
        return False
    deps = branch_dependencies(db_path, branch_id)
    if deps["departments"]:
        raise OrganizationLinkedError(
            f"Нельзя удалить филиал: в нём есть подразделения ({deps['departments']}). "
            "Сначала удалите или перенесите подразделения."
        )
    linked = []
    if deps["employees"]:
        linked.append(f"сотрудники ({deps['employees']})")
    if deps["documents"]:
        linked.append(f"документы ({deps['documents']})")
    if deps["correspondence"]:
        linked.append(f"корреспонденция ({deps['correspondence']})")
    if deps["contracts"]:
        linked.append(f"договоры ({deps['contracts']})")
    if linked:
        raise OrganizationLinkedError(
            "Нельзя удалить филиал: связанные данные — " + ", ".join(linked)
        )
    with connect(db_path) as connection:
        connection.execute("DELETE FROM branches WHERE id = ?", (branch_id,))
    return True


def list_departments(db_path: Path, branch_id: int | None = None) -> list[dict]:
    clauses = []
    params: list[Any] = []
    if branch_id is not None:
        clauses.append("d.branch_id = ?")
        params.append(branch_id)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    with connect(db_path) as connection:
        rows = connection.execute(
            "SELECT d.*, u.username AS head_username, b.name AS branch_name "
            "FROM departments d JOIN branches b ON b.id = d.branch_id "
            "LEFT JOIN users u ON u.id = d.head_user_id"
            f"{where} ORDER BY b.name, d.name",
            params,
        ).fetchall()
        result = []
        for row in rows:
            department = _department_dict(row)
            department["employee_count"] = connection.execute(
                "SELECT COUNT(*) FROM users WHERE department_id = ?", (row["id"],)
            ).fetchone()[0]
            department["document_count"] = connection.execute(
                "SELECT COUNT(*) FROM documents WHERE department_id = ?", (row["id"],)
            ).fetchone()[0]
            result.append(department)
        return result


def get_department(db_path: Path, department_id: int) -> dict | None:
    with connect(db_path) as connection:
        row = connection.execute(
            "SELECT d.*, u.username AS head_username, b.name AS branch_name "
            "FROM departments d JOIN branches b ON b.id = d.branch_id "
            "LEFT JOIN users u ON u.id = d.head_user_id WHERE d.id = ?",
            (department_id,),
        ).fetchone()
    return _department_dict(row) if row else None


def create_department(db_path: Path, branch_id: int, data: dict) -> dict:
    name = (data.get("name") or "").strip()
    if not name:
        raise OrganizationError("Название подразделения обязательно")
    if len(name) > 150:
        raise OrganizationError("Название подразделения слишком длинное")
    now = utc_now()
    with connect(db_path) as connection:
        branch = connection.execute(
            "SELECT id FROM branches WHERE id = ?", (branch_id,)
        ).fetchone()
        if branch is None:
            raise OrganizationError("Филиал не найден")
        head_user_id = _validate_head(connection, data.get("head_user_id"))
        try:
            cursor = connection.execute(
                "INSERT INTO departments (branch_id, name, head_user_id, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (branch_id, name, head_user_id, now, now),
            )
        except sqlite3.IntegrityError as exc:
            raise OrganizationError(
                "Подразделение с таким названием уже есть в этом филиале"
            ) from exc
        department_id = cursor.lastrowid
    result = get_department(db_path, department_id)
    assert result is not None
    return result


def update_department(db_path: Path, department_id: int, data: dict) -> dict | None:
    existing = get_department(db_path, department_id)
    if existing is None:
        return None
    name = (data.get("name", existing["name"]) or "").strip()
    if not name:
        raise OrganizationError("Название подразделения обязательно")
    now = utc_now()
    with connect(db_path) as connection:
        head_user_id = _validate_head(
            connection,
            data.get("head_user_id", existing["head_user_id"]),
        )
        try:
            connection.execute(
                "UPDATE departments SET name = ?, head_user_id = ?, updated_at = ? "
                "WHERE id = ?",
                (name, head_user_id, now, department_id),
            )
        except sqlite3.IntegrityError as exc:
            raise OrganizationError(
                "Подразделение с таким названием уже есть в этом филиале"
            ) from exc
    return get_department(db_path, department_id)


def department_dependencies(db_path: Path, department_id: int) -> dict:
    with connect(db_path) as connection:
        return {
            "employees": connection.execute(
                "SELECT COUNT(*) FROM users WHERE department_id = ?", (department_id,)
            ).fetchone()[0],
            "documents": connection.execute(
                "SELECT COUNT(*) FROM documents WHERE department_id = ?",
                (department_id,),
            ).fetchone()[0],
            "correspondence": connection.execute(
                "SELECT COUNT(*) FROM correspondence WHERE department_id = ?",
                (department_id,),
            ).fetchone()[0],
            "contracts": connection.execute(
                "SELECT COUNT(*) FROM contracts WHERE department_id = ?",
                (department_id,),
            ).fetchone()[0],
        }


def delete_department(db_path: Path, department_id: int) -> bool:
    if get_department(db_path, department_id) is None:
        return False
    deps = department_dependencies(db_path, department_id)
    linked = []
    if deps["employees"]:
        linked.append(f"сотрудники ({deps['employees']})")
    if deps["documents"]:
        linked.append(f"документы ({deps['documents']})")
    if deps["correspondence"]:
        linked.append(f"корреспонденция ({deps['correspondence']})")
    if deps["contracts"]:
        linked.append(f"договоры ({deps['contracts']})")
    if linked:
        raise OrganizationLinkedError(
            "Нельзя удалить подразделение: связанные данные — " + ", ".join(linked)
        )
    with connect(db_path) as connection:
        connection.execute(
            "DELETE FROM departments WHERE id = ?", (department_id,)
        )
    return True


# ---------------------------------------------------------------------------
# Users and employees
# ---------------------------------------------------------------------------

def _user_profile(row: Any) -> dict:
    keys = row.keys()
    full_name = row["full_name"] if "full_name" in keys else None
    return {
        "id": row["id"],
        "username": row["username"],
        "role": row["role"],
        "full_name": full_name or "",
        "display_name": full_name or row["username"],
        "position": (row["position"] if "position" in keys else None) or "",
        "branch_id": row["branch_id"] if "branch_id" in keys else None,
        "department_id": row["department_id"] if "department_id" in keys else None,
        "branch_name": row["branch_name"] if "branch_name" in keys else None,
        "department_name": (
            row["department_name"] if "department_name" in keys else None
        ),
        "is_branch_head": bool(
            row["branch_head_id"] if "branch_head_id" in keys else False
        ) and "branch_head_id" in keys and False,
    }


_USER_SELECT = (
    "SELECT u.id, u.username, u.role, u.full_name, u.position, u.branch_id, "
    "u.department_id, b.name AS branch_name, d.name AS department_name, "
    "b.head_user_id AS branch_head_id, d.head_user_id AS department_head_id "
    "FROM users u LEFT JOIN branches b ON b.id = u.branch_id "
    "LEFT JOIN departments d ON d.id = u.department_id"
)


def _profile_from_row(row: Any) -> dict:
    profile = _user_profile(row)
    keys = row.keys()
    profile["is_branch_head"] = (
        "branch_head_id" in keys and row["branch_head_id"] == row["id"]
    )
    profile["is_department_head"] = (
        "department_head_id" in keys and row["department_head_id"] == row["id"]
    )
    return profile


def get_user_profile(db_path: Path, user_id: int) -> dict | None:
    with connect(db_path) as connection:
        row = connection.execute(
            f"{_USER_SELECT} WHERE u.id = ?", (user_id,)
        ).fetchone()
    return _profile_from_row(row) if row else None


def get_user_profile_by_username(db_path: Path, username: str) -> dict | None:
    with connect(db_path) as connection:
        row = connection.execute(
            f"{_USER_SELECT} WHERE u.username = ?", (username.strip(),)
        ).fetchone()
    return _profile_from_row(row) if row else None


def list_user_profiles(db_path: Path, scope: dict | None = None) -> list[dict]:
    clauses = []
    params: list[Any] = []
    if scope and scope.get("mode") == "branch":
        clauses.append("u.branch_id = ?")
        params.append(scope["branch_id"])
    elif scope and scope.get("mode") == "department":
        clauses.append("u.branch_id = ? AND (u.department_id = ? OR u.department_id IS NULL)")
        params.extend([scope["branch_id"], scope["department_id"]])
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    with connect(db_path) as connection:
        rows = connection.execute(
            f"{_USER_SELECT}{where} ORDER BY u.id", params
        ).fetchall()
    return [_profile_from_row(row) for row in rows]


def update_user_profile(db_path: Path, user_id: int, data: dict) -> dict | None:
    """Update full name, position and organization assignment."""
    existing = get_user_profile(db_path, user_id)
    if existing is None:
        return None
    full_name = data.get("full_name", existing["full_name"])
    position = data.get("position", existing["position"])
    branch_id = data.get("branch_id", existing["branch_id"])
    department_id = data.get("department_id", existing["department_id"])
    if branch_id in ("", 0):
        branch_id = None
    if department_id in ("", 0):
        department_id = None
    with connect(db_path) as connection:
        if branch_id is not None:
            branch = connection.execute(
                "SELECT id FROM branches WHERE id = ?", (branch_id,)
            ).fetchone()
            if branch is None:
                raise OrganizationError("Филиал не найден")
        if department_id is not None:
            department = connection.execute(
                "SELECT id, branch_id FROM departments WHERE id = ?",
                (department_id,),
            ).fetchone()
            if department is None:
                raise OrganizationError("Подразделение не найдено")
            if branch_id is None:
                branch_id = department["branch_id"]
            elif department["branch_id"] != branch_id:
                raise OrganizationError(
                    "Подразделение не принадлежит выбранному филиалу"
                )
        connection.execute(
            "UPDATE users SET full_name = ?, position = ?, branch_id = ?, "
            "department_id = ? WHERE id = ?",
            (
                (full_name or "").strip()[:200],
                (position or "").strip()[:150],
                branch_id,
                department_id,
                user_id,
            ),
        )
    return get_user_profile(db_path, user_id)


def set_user_role_and_profile(db_path: Path, user_id: int, role: str | None,
                              data: dict | None = None) -> dict | None:
    if role is not None and role not in ("admin", "editor", "viewer"):
        raise OrganizationError(f"Недопустимая роль: {role}")
    if role is not None:
        with connect(db_path) as connection:
            cursor = connection.execute(
                "UPDATE users SET role = ? WHERE id = ?", (role, user_id)
            )
            if cursor.rowcount == 0:
                return None
    return update_user_profile(db_path, user_id, data or {})


def list_employees(db_path: Path, branch_id: int | None = None,
                   department_id: int | None = None) -> list[dict]:
    clauses = []
    params: list[Any] = []
    if branch_id is not None:
        clauses.append("u.branch_id = ?")
        params.append(branch_id)
    if department_id is not None:
        clauses.append("u.department_id = ?")
        params.append(department_id)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    with connect(db_path) as connection:
        rows = connection.execute(
            f"{_USER_SELECT}{where} ORDER BY u.username", params
        ).fetchall()
    return [_profile_from_row(row) for row in rows]


def get_organization_tree(db_path: Path, scope: dict | None = None) -> dict:
    branches = list_branches(db_path)
    departments = list_departments(db_path)
    allowed_branch = None
    if scope and scope.get("mode") in ("branch", "department"):
        allowed_branch = scope["branch_id"]
    result_branches = []
    for branch in branches:
        if allowed_branch is not None and branch["id"] != allowed_branch:
            continue
        branch_departments = [
            department for department in departments
            if department["branch_id"] == branch["id"]
        ]
        if scope and scope.get("mode") == "department":
            branch_departments = [
                d for d in branch_departments
                if d["id"] == scope.get("department_id")
            ]
        branch["departments"] = branch_departments
        branch["employees"] = list_employees(db_path, branch_id=branch["id"])
        result_branches.append(branch)
    return {
        "branches": result_branches,
        "branches_all": branches,
        "departments_all": departments,
    }
