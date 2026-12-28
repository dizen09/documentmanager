"""Enterprise API routes: organization, correspondence, contracts,
approvals, notifications, analytics and report exports."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse

from . import analytics_repository
from . import approval_repository
from . import attachment_repository
from . import attachments
from . import audit_repository
from . import config
from . import contracts_repository
from . import correspondence_repository
from . import notifications_repository
from . import organization_repository as org
from . import related_attachments
from . import repository
from . import reports
from .auth import current_user, require_admin, require_reader, require_writer
from .auth_repository import create_user
from .schemas import (
    ApprovalCreate,
    ApprovalDecision,
    BranchCreate,
    BranchUpdate,
    ContractCreate,
    ContractUpdate,
    CorrespondenceCreate,
    CorrespondenceStatusUpdate,
    CorrespondenceUpdate,
    DepartmentCreate,
    DepartmentUpdate,
    NotificationList,
    UserUpdate,
)


def _check_date(value: str | None, label: str = "Дата") -> None:
    if not value:
        return
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise HTTPException(
            status_code=422, detail=f"{label}: используйте формат ГГГГ-ММ-ДД"
        ) from exc
    if parsed.isoformat() != value:
        raise HTTPException(status_code=422, detail=f"{label}: формат ГГГГ-ММ-ДД")


def _validate_org(db_path: Path, branch_id: int | None,
                  department_id: int | None) -> tuple[int | None, int | None]:
    if branch_id is not None and org.get_branch(db_path, branch_id) is None:
        raise HTTPException(status_code=400, detail="Филиал не найден")
    if department_id is not None:
        department = org.get_department(db_path, department_id)
        if department is None:
            raise HTTPException(status_code=400, detail="Подразделение не найдено")
        if branch_id is None:
            branch_id = department["branch_id"]
        elif department["branch_id"] != branch_id:
            raise HTTPException(
                status_code=400,
                detail="Подразделение не принадлежит выбранному филиалу",
            )
    return branch_id, department_id


def _write_org(db_path: Path, scope: dict, branch_id: int | None,
               department_id: int | None) -> tuple[int | None, int | None]:
    try:
        branch_id, department_id = org.scope_branch_for_write(
            scope, branch_id, department_id
        )
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    return _validate_org(db_path, branch_id, department_id)


def register_enterprise_routes(app: FastAPI, visible_document) -> None:
    prefix = config.API_PREFIX

    def scope_for(request: Request, user: dict) -> dict:
        return org.user_scope(request.app.state.db_path, user)

    def visible_correspondence(request: Request, user: dict, item_id: int) -> dict:
        if item_id <= 0:
            raise HTTPException(status_code=422, detail="ID должен быть положительным числом")
        db_path = request.app.state.db_path
        item = correspondence_repository.get_correspondence(db_path, item_id)
        scope = org.user_scope(db_path, user)
        if item is None or not org.can_access_row(scope, item):
            raise HTTPException(status_code=404, detail="Письмо не найдено")
        return item

    def visible_contract(request: Request, user: dict, item_id: int) -> dict:
        if item_id <= 0:
            raise HTTPException(status_code=422, detail="ID должен быть положительным числом")
        db_path = request.app.state.db_path
        item = contracts_repository.get_contract(db_path, item_id)
        scope = org.user_scope(db_path, user)
        if item is None or not org.can_access_row(scope, item):
            raise HTTPException(status_code=404, detail="Договор не найден")
        return item

    def visible_approval(request: Request, user: dict, approval_id: int) -> dict:
        db_path = request.app.state.db_path
        approval = approval_repository.get_approval(db_path, approval_id)
        if approval is None:
            raise HTTPException(status_code=404, detail="Маршрут согласования не найден")
        scope = org.user_scope(db_path, user)
        if scope.get("mode") != "all":
            row = repository.get_document(db_path, approval["document_id"])
            if row is None or not org.can_access_row(scope, row):
                raise HTTPException(status_code=404, detail="Маршрут согласования не найден")
        return approval

    # ------------------------------------------------------------------
    # Organization structure
    # ------------------------------------------------------------------

    @app.get(f"{prefix}/organization", tags=["organization"])
    def get_organization(
        request: Request, user: dict = Depends(require_reader)
    ) -> dict:
        db_path = request.app.state.db_path
        scope = scope_for(request, user)
        tree = org.get_organization_tree(db_path, scope)
        employees = org.list_employees(db_path)
        if scope.get("mode") in ("branch", "department"):
            employees = [
                employee for employee in employees
                if employee["branch_id"] == scope.get("branch_id")
                and (
                    scope.get("mode") != "department"
                    or employee["department_id"] in (scope.get("department_id"), None)
                )
            ]
        tree["employees"] = employees
        tree["can_manage_branches"] = user.get("role") == "admin"
        tree["manageable_branch_ids"] = []
        if user.get("role") == "admin":
            tree["manageable_branch_ids"] = [
                branch["id"] for branch in tree["branches_all"]
            ]
        else:
            for branch in tree["branches_all"]:
                if org.can_manage_org(db_path, user, branch["id"]):
                    tree["manageable_branch_ids"].append(branch["id"])
        tree["manageable_department_ids"] = [
            department["id"]
            for branch in tree["branches"]
            for department in branch.get("departments", [])
            if org.can_manage_org(db_path, user, branch["id"], department["id"])
        ]
        return tree

    @app.get(f"{prefix}/organization/branches", tags=["organization"])
    def get_branches(
        request: Request, _user: dict = Depends(require_reader)
    ) -> list[dict]:
        return org.list_branches(request.app.state.db_path)

    @app.post(
        f"{prefix}/organization/branches",
        status_code=status.HTTP_201_CREATED, tags=["organization"],
    )
    def post_branch(
        payload: BranchCreate, request: Request,
        _admin: dict = Depends(require_admin),
    ) -> dict:
        try:
            return org.create_branch(request.app.state.db_path, payload.model_dump())
        except org.OrganizationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put(f"{prefix}/organization/branches/{{branch_id}}", tags=["organization"])
    def put_branch(
        branch_id: int, payload: BranchUpdate, request: Request,
        user: dict = Depends(require_reader),
    ) -> dict:
        db_path = request.app.state.db_path
        existing = org.get_branch(db_path, branch_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Филиал не найден")
        if user.get("role") != "admin":
            if not org.can_manage_org(db_path, user, branch_id):
                raise HTTPException(status_code=403, detail="Недостаточно прав")
            if (
                "head_user_id" in payload.model_fields_set
                and payload.head_user_id != existing["head_user_id"]
            ):
                raise HTTPException(
                    status_code=403,
                    detail="Назначать руководителя филиала может только администратор",
                )
        try:
            updated = org.update_branch(
                db_path, branch_id, payload.model_dump(exclude_unset=True)
            )
        except org.OrganizationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Филиал не найден")
        return updated

    @app.delete(
        f"{prefix}/organization/branches/{{branch_id}}",
        status_code=status.HTTP_204_NO_CONTENT, tags=["organization"],
    )
    def remove_branch(
        branch_id: int, request: Request,
        _admin: dict = Depends(require_admin),
    ) -> Response:
        try:
            deleted = org.delete_branch(request.app.state.db_path, branch_id)
        except org.OrganizationLinkedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="Филиал не найден")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get(f"{prefix}/organization/departments", tags=["organization"])
    def get_departments(
        request: Request, user: dict = Depends(require_reader),
        branch_id: int | None = Query(default=None, ge=1),
    ) -> list[dict]:
        return org.list_departments(request.app.state.db_path, branch_id)

    @app.post(
        f"{prefix}/organization/departments",
        status_code=status.HTTP_201_CREATED, tags=["organization"],
    )
    def post_department(
        payload: DepartmentCreate, request: Request,
        branch_id: int = Query(..., ge=1),
        user: dict = Depends(require_reader),
    ) -> dict:
        db_path = request.app.state.db_path
        branch = org.get_branch(db_path, branch_id)
        if branch is None:
            raise HTTPException(status_code=404, detail="Филиал не найден")
        if not org.can_manage_org(db_path, user, branch_id):
            raise HTTPException(status_code=403, detail="Недостаточно прав")
        try:
            return org.create_department(db_path, branch_id, payload.model_dump())
        except org.OrganizationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.put(
        f"{prefix}/organization/departments/{{department_id}}",
        tags=["organization"],
    )
    def put_department(
        department_id: int, payload: DepartmentUpdate, request: Request,
        user: dict = Depends(require_reader),
    ) -> dict:
        db_path = request.app.state.db_path
        existing = org.get_department(db_path, department_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Подразделение не найдено")
        if not org.can_manage_org(db_path, user, existing["branch_id"], department_id):
            raise HTTPException(status_code=403, detail="Недостаточно прав")
        try:
            updated = org.update_department(
                db_path, department_id, payload.model_dump(exclude_unset=True)
            )
        except org.OrganizationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Подразделение не найдено")
        return updated

    @app.delete(
        f"{prefix}/organization/departments/{{department_id}}",
        status_code=status.HTTP_204_NO_CONTENT, tags=["organization"],
    )
    def remove_department(
        department_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> Response:
        db_path = request.app.state.db_path
        existing = org.get_department(db_path, department_id)
        if existing is None:
            raise HTTPException(status_code=404, detail="Подразделение не найдено")
        if not org.can_manage_org(db_path, user, existing["branch_id"]):
            raise HTTPException(status_code=403, detail="Недостаточно прав")
        try:
            org.delete_department(db_path, department_id)
        except org.OrganizationLinkedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get(f"{prefix}/organization/employees", tags=["organization"])
    def get_employees(
        request: Request, user: dict = Depends(require_reader),
        branch_id: int | None = Query(default=None, ge=1),
        department_id: int | None = Query(default=None, ge=1),
    ) -> list[dict]:
        db_path = request.app.state.db_path
        scope = scope_for(request, user)
        if scope.get("mode") in ("branch", "department"):
            if branch_id is not None and branch_id != scope.get("branch_id"):
                raise HTTPException(status_code=403, detail="Доступ к другому филиалу закрыт")
            branch_id = scope.get("branch_id")
            if scope.get("mode") == "department":
                department_id = scope.get("department_id")
        return org.list_employees(db_path, branch_id, department_id)

    @app.patch(f"{prefix}/organization/users/{{user_id}}", tags=["organization"])
    def patch_org_user(
        user_id: int, payload: UserUpdate, request: Request,
        actor: dict = Depends(require_reader),
    ) -> dict:
        db_path = request.app.state.db_path
        target = org.get_user_profile(db_path, user_id)
        if target is None:
            raise HTTPException(status_code=404, detail="Пользователь не найден")
        data = payload.model_dump(exclude_unset=True)
        role = data.pop("role", None)
        if role is not None and actor.get("role") != "admin":
            raise HTTPException(status_code=403, detail="Изменять роль может только администратор")
        if actor.get("role") != "admin":
            if not target.get("branch_id") or not org.can_manage_org(
                db_path, actor, target["branch_id"], target.get("department_id")
            ):
                raise HTTPException(status_code=403, detail="Недостаточно прав")
            if payload.model_fields_set & {"branch_id"}:
                new_branch = data.get("branch_id")
                if new_branch != target.get("branch_id"):
                    raise HTTPException(
                        status_code=403,
                        detail="Переводить сотрудника в другой филиал может только администратор",
                    )
        if role is not None and user_id == actor.get("id") and role != actor.get("role"):
            raise HTTPException(status_code=400, detail="Нельзя изменить собственную роль")
        try:
            if role is not None:
                updated = org.set_user_role_and_profile(db_path, user_id, role, data)
            else:
                updated = org.update_user_profile(db_path, user_id, data)
        except org.OrganizationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Пользователь не найден")
        return updated

    # ------------------------------------------------------------------
    # Correspondence
    # ------------------------------------------------------------------

    @app.get(f"{prefix}/correspondence", tags=["correspondence"])
    def get_correspondence_list(
        request: Request, user: dict = Depends(require_reader),
        kind: str | None = Query(default=None, pattern="^(incoming|outgoing)$"),
        item_status: str | None = Query(default=None, alias="status", max_length=50),
        assignee: str | None = Query(default=None, max_length=150),
        branch_id: int | None = Query(default=None, ge=1),
        department_id: int | None = Query(default=None, ge=1),
        search: str | None = Query(default=None, max_length=200),
        date_from: str | None = Query(default=None, max_length=10),
        date_to: str | None = Query(default=None, max_length=10),
        sort_by: str = Query(default="created_at", max_length=30),
        sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
        limit: int = Query(default=20, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict:
        _check_date(date_from, "Дата с")
        _check_date(date_to, "Дата по")
        items, total = correspondence_repository.list_correspondence(
            request.app.state.db_path,
            kind=kind, status=item_status, assignee=assignee,
            branch_id=branch_id, department_id=department_id,
            search=search, date_from=date_from, date_to=date_to,
            scope=scope_for(request, user), sort_by=sort_by, sort_dir=sort_dir,
            limit=limit, offset=offset,
        )
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    @app.get(f"{prefix}/correspondence/filters", tags=["correspondence"])
    def get_correspondence_filters(
        request: Request, user: dict = Depends(require_reader),
        kind: str | None = Query(default=None, pattern="^(incoming|outgoing)$"),
    ) -> dict:
        db_path = request.app.state.db_path
        scope = scope_for(request, user)
        statuses = correspondence_repository.correspondence_statuses(
            db_path, kind, scope
        )
        employees = org.list_employees(db_path)
        if scope.get("mode") in ("branch", "department"):
            employees = [
                e for e in employees if e.get("branch_id") == scope.get("branch_id")
            ]
        return {
            "statuses": statuses,
            "assignees": [
                {"username": e["username"], "display_name": e["display_name"]}
                for e in employees
            ],
        }

    @app.post(
        f"{prefix}/correspondence",
        status_code=status.HTTP_201_CREATED, tags=["correspondence"],
    )
    def post_correspondence(
        payload: CorrespondenceCreate, request: Request,
        user: dict = Depends(require_writer),
    ) -> dict:
        db_path = request.app.state.db_path
        scope = scope_for(request, user)
        data = payload.model_dump()
        data["branch_id"], data["department_id"] = _write_org(
            db_path, scope, data.get("branch_id"), data.get("department_id")
        )
        try:
            created = correspondence_repository.create_correspondence(
                db_path, data, user.get("username")
            )
        except correspondence_repository.CorrespondenceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if created.get("assignee"):
            notifications_repository.notify_username(
                db_path, created["assignee"], kind="correspondence",
                title=f"Назначено письмо {created['reg_number']}",
                message=created["subject"], link=f"correspondence:{created['id']}",
            )
        return created

    @app.get(f"{prefix}/correspondence/{{item_id}}", tags=["correspondence"])
    def get_correspondence_item(
        item_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> dict:
        item = visible_correspondence(request, user, item_id)
        item["attachments"] = related_attachments.list_attachments(
            request.app.state.db_path, "correspondence", item_id
        )
        return item

    @app.put(f"{prefix}/correspondence/{{item_id}}", tags=["correspondence"])
    def put_correspondence(
        item_id: int, payload: CorrespondenceUpdate, request: Request,
        user: dict = Depends(require_writer),
    ) -> dict:
        db_path = request.app.state.db_path
        visible_correspondence(request, user, item_id)
        data = payload.model_dump(exclude_unset=True)
        if "branch_id" in data or "department_id" in data:
            data["branch_id"], data["department_id"] = _write_org(
                db_path, scope_for(request, user),
                data.get("branch_id"), data.get("department_id"),
            )
        try:
            updated = correspondence_repository.update_correspondence(
                db_path, item_id, data, user.get("username")
            )
        except correspondence_repository.CorrespondenceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Письмо не найдено")
        if updated.get("assignee"):
            notifications_repository.notify_username(
                db_path, updated["assignee"], kind="correspondence",
                title=f"Письмо {updated['reg_number']} обновлено",
                message=updated["subject"], link=f"correspondence:{updated['id']}",
            )
        return updated

    @app.post(
        f"{prefix}/correspondence/{{item_id}}/status", tags=["correspondence"]
    )
    def post_correspondence_status(
        item_id: int, payload: CorrespondenceStatusUpdate, request: Request,
        user: dict = Depends(require_reader),
    ) -> dict:
        db_path = request.app.state.db_path
        existing = visible_correspondence(request, user, item_id)
        is_assignee = bool(
            existing.get("assignee")
            and existing["assignee"] == user.get("username")
        )
        if user.get("role") == "viewer" and not is_assignee:
            raise HTTPException(status_code=403, detail="Недостаточно прав")
        try:
            updated = correspondence_repository.change_status(
                db_path, item_id, payload.status, user.get("username"),
                payload.comment,
            )
        except correspondence_repository.CorrespondenceError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Письмо не найдено")
        if updated.get("created_by") and updated["created_by"] != user.get("username"):
            notifications_repository.notify_username(
                db_path, updated["created_by"], kind="correspondence",
                title=f"Письмо {updated['reg_number']}: {updated['status']}",
                message=payload.comment or updated["subject"],
                link=f"correspondence:{updated['id']}",
            )
        if is_assignee is False and updated.get("assignee"):
            notifications_repository.notify_username(
                db_path, updated["assignee"], kind="correspondence",
                title=f"Письмо {updated['reg_number']}: {updated['status']}",
                message=payload.comment or updated["subject"],
                link=f"correspondence:{updated['id']}",
            )
        return updated

    @app.delete(
        f"{prefix}/correspondence/{{item_id}}",
        status_code=status.HTTP_204_NO_CONTENT, tags=["correspondence"],
    )
    def remove_correspondence(
        item_id: int, request: Request,
        user: dict = Depends(require_writer),
    ) -> Response:
        visible_correspondence(request, user, item_id)
        db_path = request.app.state.db_path
        related_attachments.delete_all_for_entity(
            db_path, request.app.state.storage_path, "correspondence", item_id
        )
        correspondence_repository.delete_correspondence(db_path, item_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # Correspondence attachments

    @app.get(f"{prefix}/correspondence/{{item_id}}/attachments",
             tags=["correspondence"])
    def get_correspondence_attachments(
        item_id: int, request: Request, user: dict = Depends(require_reader)
    ) -> list[dict]:
        visible_correspondence(request, user, item_id)
        return [
            _public_attachment(item)
            for item in related_attachments.list_attachments(
                request.app.state.db_path, "correspondence", item_id
            )
        ]

    @app.post(
        f"{prefix}/correspondence/{{item_id}}/attachments",
        status_code=status.HTTP_201_CREATED, tags=["correspondence"],
    )
    async def upload_correspondence_attachment(
        item_id: int, request: Request,
        filename: str = Query(min_length=1, max_length=500),
        user: dict = Depends(require_writer),
    ) -> dict:
        visible_correspondence(request, user, item_id)
        return await _upload_entity_attachment(
            request, "correspondence", item_id, filename, user
        )

    @app.get(
        f"{prefix}/correspondence/{{item_id}}/attachments/"
        f"{{attachment_id}}/download", tags=["correspondence"],
    )
    def download_correspondence_attachment(
        item_id: int, attachment_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> FileResponse:
        visible_correspondence(request, user, item_id)
        return _download_entity_attachment(
            request, "correspondence", item_id, attachment_id
        )

    @app.delete(
        f"{prefix}/correspondence/{{item_id}}/attachments/{{attachment_id}}",
        status_code=status.HTTP_204_NO_CONTENT, tags=["correspondence"],
    )
    def delete_correspondence_attachment(
        item_id: int, attachment_id: int, request: Request,
        user: dict = Depends(require_writer),
    ) -> Response:
        visible_correspondence(request, user, item_id)
        _delete_entity_attachment(request, "correspondence", item_id, attachment_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # ------------------------------------------------------------------
    # Contracts
    # ------------------------------------------------------------------

    @app.get(f"{prefix}/contracts", tags=["contracts"])
    def get_contracts(
        request: Request, user: dict = Depends(require_reader),
        item_status: str | None = Query(default=None, alias="status", max_length=50),
        search: str | None = Query(default=None, max_length=200),
        counterparty: str | None = Query(default=None, max_length=250),
        responsible: str | None = Query(default=None, max_length=150),
        branch_id: int | None = Query(default=None, ge=1),
        department_id: int | None = Query(default=None, ge=1),
        date_from: str | None = Query(default=None, max_length=10),
        date_to: str | None = Query(default=None, max_length=10),
        expiring_days: int | None = Query(default=None, ge=0, le=730),
        expired_only: bool = Query(default=False, alias="expired"),
        sort_by: str = Query(default="created_at", max_length=30),
        sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
        limit: int = Query(default=20, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict:
        _check_date(date_from, "Дата с")
        _check_date(date_to, "Дата по")
        items, total = contracts_repository.list_contracts(
            request.app.state.db_path,
            status=item_status, search=search, counterparty=counterparty,
            responsible=responsible, branch_id=branch_id,
            department_id=department_id, date_from=date_from,
            date_to=date_to, expiring_days=expiring_days,
            expired_only=expired_only,
            scope=scope_for(request, user), sort_by=sort_by,
            sort_dir=sort_dir, limit=limit, offset=offset,
        )
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    @app.get(f"{prefix}/contracts/filters", tags=["contracts"])
    def get_contract_filters(
        request: Request, user: dict = Depends(require_reader)
    ) -> dict:
        db_path = request.app.state.db_path
        scope = scope_for(request, user)
        filters = contracts_repository.contract_filters(db_path, scope)
        employees = org.list_employees(db_path)
        if scope.get("mode") in ("branch", "department"):
            employees = [
                e for e in employees if e.get("branch_id") == scope.get("branch_id")
            ]
        filters["responsibles_choices"] = [
            {"username": e["username"], "display_name": e["display_name"]}
            for e in employees
        ]
        return filters

    @app.post(
        f"{prefix}/contracts", status_code=status.HTTP_201_CREATED,
        tags=["contracts"],
    )
    def post_contract(
        payload: ContractCreate, request: Request,
        user: dict = Depends(require_writer),
    ) -> dict:
        db_path = request.app.state.db_path
        scope = scope_for(request, user)
        data = payload.model_dump()
        data["branch_id"], data["department_id"] = _write_org(
            db_path, scope, data.get("branch_id"), data.get("department_id")
        )
        try:
            created = contracts_repository.create_contract(
                db_path, data, user.get("username")
            )
        except contracts_repository.ContractError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if created.get("responsible"):
            notifications_repository.notify_username(
                db_path, created["responsible"], kind="contract",
                title=f"Назначен ответственный за договор {created['number']}",
                message=created["title"], link=f"contracts:{created['id']}",
            )
        return created

    @app.get(f"{prefix}/contracts/{{item_id}}", tags=["contracts"])
    def get_contract_item(
        item_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> dict:
        item = visible_contract(request, user, item_id)
        item["attachments"] = [
            _public_attachment(record)
            for record in related_attachments.list_attachments(
                request.app.state.db_path, "contract", item_id
            )
        ]
        return item

    @app.put(f"{prefix}/contracts/{{item_id}}", tags=["contracts"])
    def put_contract(
        item_id: int, payload: ContractUpdate, request: Request,
        user: dict = Depends(require_writer),
    ) -> dict:
        db_path = request.app.state.db_path
        visible_contract(request, user, item_id)
        data = payload.model_dump(exclude_unset=True)
        if "branch_id" in data or "department_id" in data:
            data["branch_id"], data["department_id"] = _write_org(
                db_path, scope_for(request, user),
                data.get("branch_id"), data.get("department_id"),
            )
        try:
            updated = contracts_repository.update_contract(
                db_path, item_id, data, user.get("username")
            )
        except contracts_repository.ContractError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Договор не найден")
        return updated

    @app.delete(
        f"{prefix}/contracts/{{item_id}}",
        status_code=status.HTTP_204_NO_CONTENT, tags=["contracts"],
    )
    def remove_contract(
        item_id: int, request: Request,
        user: dict = Depends(require_writer),
    ) -> Response:
        visible_contract(request, user, item_id)
        db_path = request.app.state.db_path
        related_attachments.delete_all_for_entity(
            db_path, request.app.state.storage_path, "contract", item_id
        )
        contracts_repository.delete_contract(db_path, item_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.get(f"{prefix}/contracts/{{item_id}}/attachments", tags=["contracts"])
    def get_contract_attachments(
        item_id: int, request: Request, user: dict = Depends(require_reader)
    ) -> list[dict]:
        visible_contract(request, user, item_id)
        return [
            _public_attachment(item)
            for item in related_attachments.list_attachments(
                request.app.state.db_path, "contract", item_id
            )
        ]

    @app.post(
        f"{prefix}/contracts/{{item_id}}/attachments",
        status_code=status.HTTP_201_CREATED, tags=["contracts"],
    )
    async def upload_contract_attachment(
        item_id: int, request: Request,
        filename: str = Query(min_length=1, max_length=500),
        user: dict = Depends(require_writer),
    ) -> dict:
        visible_contract(request, user, item_id)
        return await _upload_entity_attachment(
            request, "contract", item_id, filename, user
        )

    @app.get(
        f"{prefix}/contracts/{{item_id}}/attachments/"
        f"{{attachment_id}}/download", tags=["contracts"],
    )
    def download_contract_attachment(
        item_id: int, attachment_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> FileResponse:
        visible_contract(request, user, item_id)
        return _download_entity_attachment(
            request, "contract", item_id, attachment_id
        )

    @app.delete(
        f"{prefix}/contracts/{{item_id}}/attachments/{{attachment_id}}",
        status_code=status.HTTP_204_NO_CONTENT, tags=["contracts"],
    )
    def delete_contract_attachment(
        item_id: int, attachment_id: int, request: Request,
        user: dict = Depends(require_writer),
    ) -> Response:
        visible_contract(request, user, item_id)
        _delete_entity_attachment(request, "contract", item_id, attachment_id)
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # ------------------------------------------------------------------
    # Approvals
    # ------------------------------------------------------------------

    @app.get(f"{prefix}/documents/{{document_id}}/approvals", tags=["approvals"])
    def get_document_approvals(
        document_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> dict:
        visible_document(request, user, document_id)
        items, total = approval_repository.list_approvals(
            request.app.state.db_path, user=user,
            scope=scope_for(request, user), document_id=document_id,
            limit=50, offset=0,
        )
        return {"items": items, "total": total}

    @app.post(
        f"{prefix}/documents/{{document_id}}/approvals",
        status_code=status.HTTP_201_CREATED, tags=["approvals"],
    )
    def post_document_approval(
        document_id: int, payload: ApprovalCreate, request: Request,
        user: dict = Depends(require_writer),
    ) -> dict:
        visible_document(request, user, document_id)
        try:
            return approval_repository.create_approval(
                request.app.state.db_path, document_id, payload.approver_ids,
                payload.mode, user, payload.comment,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except approval_repository.ApprovalError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get(f"{prefix}/approvals", tags=["approvals"])
    def get_approvals(
        request: Request, user: dict = Depends(require_reader),
        view: str = Query(default="all", pattern="^(all|mine|pending)$"),
        item_status: str | None = Query(default=None, alias="status", max_length=30),
        document_id: int | None = Query(default=None, ge=1),
        limit: int = Query(default=20, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> dict:
        mine = view in ("mine", "pending")
        item_status = "in_progress" if view == "pending" else item_status
        items, total = approval_repository.list_approvals(
            request.app.state.db_path, user=user,
            scope=scope_for(request, user), status=item_status,
            document_id=document_id, mine=mine, limit=limit, offset=offset,
        )
        if view == "pending":
            items = [item for item in items if item.get("my_pending")]
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    @app.get(f"{prefix}/approvals/{{approval_id}}", tags=["approvals"])
    def get_approval_item(
        approval_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> dict:
        approval = visible_approval(request, user, approval_id)
        approval["my_pending"] = any(
            step["approver_id"] == user.get("id") and step["status"] == "active"
            for step in approval["steps"]
        )
        approval["is_initiator"] = approval["initiator"] == user.get("username")
        return approval

    @app.post(f"{prefix}/approvals/{{approval_id}}/decision", tags=["approvals"])
    def post_approval_decision(
        approval_id: int, payload: ApprovalDecision, request: Request,
        user: dict = Depends(current_user),
    ) -> dict:
        visible_approval(request, user, approval_id)
        try:
            return approval_repository.decide(
                request.app.state.db_path, approval_id, user,
                payload.decision, payload.comment,
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except approval_repository.ApprovalStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except approval_repository.ApprovalError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post(f"{prefix}/approvals/{{approval_id}}/cancel", tags=["approvals"])
    def post_approval_cancel(
        approval_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> dict:
        visible_approval(request, user, approval_id)
        try:
            return approval_repository.cancel_approval(
                request.app.state.db_path, approval_id, user
            )
        except LookupError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        except approval_repository.ApprovalStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    # ------------------------------------------------------------------
    # Dashboard, analytics, notifications
    # ------------------------------------------------------------------

    @app.get(f"{prefix}/dashboard", tags=["analytics"])
    def get_dashboard(
        request: Request, user: dict = Depends(require_reader)
    ) -> dict:
        db_path = request.app.state.db_path
        return analytics_repository.dashboard(
            db_path, user, scope_for(request, user)
        )

    @app.get(f"{prefix}/analytics/overview", tags=["analytics"])
    def get_analytics_overview(
        request: Request, user: dict = Depends(require_reader),
        date_from: str | None = Query(default=None, max_length=10),
        date_to: str | None = Query(default=None, max_length=10),
        branch_id: int | None = Query(default=None, ge=1),
        department_id: int | None = Query(default=None, ge=1),
    ) -> dict:
        _check_date(date_from, "Дата с")
        _check_date(date_to, "Дата по")
        if date_from and date_to and date_from > date_to:
            raise HTTPException(status_code=422, detail="Дата начала позже даты окончания")
        db_path = request.app.state.db_path
        scope = scope_for(request, user)
        branch_id, department_id = _analytics_org(
            db_path, scope, branch_id, department_id
        )
        return analytics_repository.overview(
            db_path, scope=scope, date_from=date_from, date_to=date_to,
            branch_id=branch_id, department_id=department_id,
        )

    @app.get(f"{prefix}/analytics/export", tags=["analytics"])
    def export_analytics(
        request: Request, user: dict = Depends(require_reader),
        format: str = Query(default="xlsx", pattern="^(xlsx|pdf)$"),
        date_from: str | None = Query(default=None, max_length=10),
        date_to: str | None = Query(default=None, max_length=10),
        branch_id: int | None = Query(default=None, ge=1),
        department_id: int | None = Query(default=None, ge=1),
    ) -> Response:
        _check_date(date_from, "Дата с")
        _check_date(date_to, "Дата по")
        if date_from and date_to and date_from > date_to:
            raise HTTPException(status_code=422, detail="Дата начала позже даты окончания")
        db_path = request.app.state.db_path
        scope = scope_for(request, user)
        branch_id, department_id = _analytics_org(
            db_path, scope, branch_id, department_id
        )
        data = analytics_repository.overview(
            db_path, scope=scope, date_from=date_from, date_to=date_to,
            branch_id=branch_id, department_id=department_id,
        )
        stamp = date.today().strftime("%Y%m%d")
        if format == "pdf":
            body = reports.build_pdf(data, date_from=date_from, date_to=date_to)
            return Response(
                content=body, media_type="application/pdf",
                headers={
                    "Content-Disposition": f'attachment; filename="report-{stamp}.pdf"',
                    "Cache-Control": "private, no-store",
                },
            )
        body = reports.build_excel(data, date_from=date_from, date_to=date_to)
        return Response(
            content=body,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="report-{stamp}.xlsx"',
                "Cache-Control": "private, no-store",
            },
        )

    @app.get(
        f"{prefix}/notifications", response_model=NotificationList,
        tags=["notifications"],
    )
    def get_notifications(
        request: Request, user: dict = Depends(require_reader),
        limit: int = Query(default=20, ge=1, le=100),
    ) -> dict:
        db_path = request.app.state.db_path
        return {
            "items": notifications_repository.list_notifications(
                db_path, user["id"], limit
            ),
            "unread": notifications_repository.unread_count(db_path, user["id"]),
        }

    @app.post(f"{prefix}/notifications/{{notification_id}}/read",
              tags=["notifications"])
    def post_notification_read(
        notification_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> dict:
        changed = notifications_repository.mark_read(
            request.app.state.db_path, notification_id, user["id"]
        )
        if not changed:
            exists = any(
                item["id"] == notification_id
                for item in notifications_repository.list_notifications(
                    request.app.state.db_path, user["id"], 200
                )
            )
            if not exists:
                raise HTTPException(status_code=404, detail="Уведомление не найдено")
        return {
            "status": "ok",
            "unread": notifications_repository.unread_count(
                request.app.state.db_path, user["id"]
            ),
        }

    @app.post(f"{prefix}/notifications/read-all", tags=["notifications"])
    def post_notifications_read_all(
        request: Request, user: dict = Depends(require_reader)
    ) -> dict:
        updated = notifications_repository.mark_all_read(
            request.app.state.db_path, user["id"]
        )
        return {"status": "ok", "updated": updated, "unread": 0}


# ---------------------------------------------------------------------------
# Helpers shared by the nested route handlers
# ---------------------------------------------------------------------------

def _public_attachment(record: dict) -> dict:
    return {
        "id": record["id"],
        "entity_type": record["entity_type"],
        "entity_id": record["entity_id"],
        "filename": record["filename"],
        "content_type": record["content_type"],
        "size_bytes": record["size_bytes"],
        "sha256": record["sha256"],
        "uploaded_by": record["uploaded_by"],
        "uploaded_at": record["uploaded_at"],
    }


async def _upload_entity_attachment(
    request: Request, entity_type: str, entity_id: int,
    filename: str, user: dict,
) -> dict:
    db_path = request.app.state.db_path
    storage_dir = request.app.state.storage_path
    try:
        safe_name = attachments.sanitize_filename(filename)
    except attachments.AttachmentValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    max_bytes = request.app.state.max_attachment_bytes
    content_length = request.headers.get("content-length", "")
    if content_length.isdigit() and int(content_length) > max_bytes:
        raise HTTPException(
            status_code=413, detail=attachments.too_large_message(max_bytes)
        )
    extension = Path(safe_name).suffix.lower()
    try:
        stored_name, size_bytes, sha256 = await attachments.save_stream(
            request.stream(), storage_dir, extension, max_bytes
        )
    except attachments.AttachmentTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except attachments.AttachmentValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except OSError as exc:
        raise HTTPException(
            status_code=500, detail="Не удалось сохранить файл вложения"
        ) from exc
    try:
        record = related_attachments.create_attachment(
            db_path, entity_type, entity_id,
            original_name=safe_name, stored_name=stored_name,
            content_type=attachments.content_type_for(safe_name),
            size_bytes=size_bytes, sha256=sha256,
            uploaded_by=user.get("username"),
            uploaded_at=attachments.utc_now(),
        )
    except BaseException:
        attachments.remove_stored_file(storage_dir, stored_name)
        raise
    if entity_type == "correspondence":
        with sqlite3.connect(str(db_path), timeout=10) as connection:
            connection.execute(
                "INSERT INTO correspondence_events "
                "(correspondence_id, action, status, actor, comment, created_at) "
                "VALUES (?, 'attachment_added', '', ?, ?, ?)",
                (entity_id, user.get("username"), safe_name,
                 attachments.utc_now()),
            )
    return _public_attachment(record)


def _download_entity_attachment(
    request: Request, entity_type: str, entity_id: int, attachment_id: int
) -> FileResponse:
    if attachment_id <= 0:
        raise HTTPException(status_code=422, detail="ID должен быть положительным числом")
    record = related_attachments.get_attachment(
        request.app.state.db_path, entity_type, entity_id, attachment_id
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    try:
        file_path = attachments.resolve_stored_path(
            request.app.state.storage_path, record["stored_name"]
        )
    except attachments.AttachmentValidationError as exc:
        raise HTTPException(
            status_code=404, detail="Файл вложения отсутствует в хранилище"
        ) from exc
    if not file_path.is_file():
        raise HTTPException(
            status_code=404, detail="Файл вложения отсутствует в хранилище"
        )
    try:
        intact = attachments.file_matches_sha256(file_path, record["sha256"])
    except OSError as exc:
        raise HTTPException(
            status_code=500, detail="Не удалось проверить целостность файла"
        ) from exc
    if not intact:
        raise HTTPException(
            status_code=500, detail="Файл вложения повреждён: контрольная сумма не совпадает"
        )
    return FileResponse(
        file_path,
        media_type=record["content_type"],
        filename=record["filename"],
        headers={
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
            "Cache-Control": "private, no-store",
        },
    )


def _delete_entity_attachment(
    request: Request, entity_type: str, entity_id: int, attachment_id: int
) -> None:
    if attachment_id <= 0:
        raise HTTPException(status_code=422, detail="ID должен быть положительным числом")
    record = related_attachments.get_attachment(
        request.app.state.db_path, entity_type, entity_id, attachment_id
    )
    if record is None:
        raise HTTPException(status_code=404, detail="Вложение не найдено")
    attachments.remove_stored_file(
        request.app.state.storage_path, record["stored_name"]
    )
    related_attachments.delete_attachment(
        request.app.state.db_path, entity_type, entity_id, attachment_id
    )


def _analytics_org(
    db_path: Path, scope: dict, branch_id: int | None,
    department_id: int | None,
) -> tuple[int | None, int | None]:
    if scope.get("mode") in ("branch", "department"):
        if branch_id is not None and branch_id != scope.get("branch_id"):
            raise HTTPException(status_code=403, detail="Доступ к другому филиалу закрыт")
        branch_id = scope.get("branch_id")
        if scope.get("mode") == "department":
            if department_id is not None and department_id != scope.get("department_id"):
                raise HTTPException(status_code=403, detail="Доступ к другому подразделению закрыт")
            department_id = scope.get("department_id")
    branch_id, department_id = _validate_org(db_path, branch_id, department_id)
    return branch_id, department_id
