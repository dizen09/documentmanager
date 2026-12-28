"""FastAPI application factory and versioned document endpoints."""

import logging
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import (
    Depends,
    FastAPI,
    HTTPException,
    Query,
    Request,
    Response,
    status,
)
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import __version__
from .auth import (
    current_user,
    extract_token,
    require_admin,
    require_reader,
    require_writer,
)
from .auth_repository import (
    authenticate,
    change_password,
    create_session,
    create_user,
    delete_session,
    delete_user,
    initialize_auth_tables,
    list_users,
    revoke_user_sessions,
    set_user_role,
)
from . import config
from .config import (
    API_PREFIX,
    API_TITLE,
    API_VERSION,
    ATTACHMENT_MAX_BYTES,
    DB_PATH,
    resolve_storage_path,
)
from .db import initialize_database
from .enterprise_schema import initialize_enterprise_schema
from .enterprise_api import register_enterprise_routes
from . import audit_repository
from . import attachment_repository
from . import attachments
from . import http_security
from . import ocr
from . import organization_repository as org
from . import repository
from .organization_repository import can_access_row, scope_branch_for_write, scope_sql
from .login_throttle import LoginRateLimiter, make_key as make_login_key
from .schemas import (
    AttachmentOcrRead,
    AttachmentRead,
    ChangePasswordRequest,
    DocumentCreate,
    DocumentHistoryRead,
    DocumentList,
    DocumentRead,
    DocumentStats,
    DocumentUpdate,
    HealthRead,
    LoginRequest,
    RoleUpdate,
    UserCreate,
    UserProfileRead,
    UserRead,
    UserUpdate,
)
from .security import COOKIE_NAME, SESSION_TTL_SECONDS


def create_app(
    db_path: Path | None = None,
    storage_path: Path | None = None,
    max_attachment_bytes: int | None = None,
) -> FastAPI:
    selected_db = (db_path or DB_PATH).resolve()
    selected_storage = (
        Path(storage_path).expanduser().resolve()
        if storage_path is not None
        else resolve_storage_path(selected_db)
    )
    selected_max = (
        ATTACHMENT_MAX_BYTES
        if max_attachment_bytes is None
        else int(max_attachment_bytes)
    )
    if selected_max <= 0:
        raise ValueError("max_attachment_bytes должен быть положительным")
    # Read once per app: invalid values fail fast with a clear message.
    security_settings = http_security.load_security_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        initialize_database(selected_db)
        initialize_auth_tables(selected_db)
        initialize_enterprise_schema(selected_db)
        attachment_repository.initialize_attachment_tables(selected_db)
        selected_storage.mkdir(parents=True, exist_ok=True)
        app.state.db_path = selected_db
        app.state.storage_path = selected_storage
        app.state.max_attachment_bytes = selected_max
        yield

    app = FastAPI(
        title=API_TITLE,
        version=API_VERSION,
        description=(
            "Единый API для настольного и веб-клиента DocumentManager. "
            "Документы, пользователи и вложения доступны только после "
            "авторизации."
        ),
        lifespan=lifespan,
    )
    app.state.login_limiter = LoginRateLimiter()
    app.state.public_origin = security_settings.public_origin
    app.state.trusted_proxies = security_settings.trusted_proxies

    @app.middleware("http")
    async def same_origin_cookie_protection(request: Request, call_next):
        """CSRF defense for cookie-authenticated state changes.

        SameSite=Lax is the primary protection. Additionally, unsafe methods
        authenticated by cookie (no Bearer header) must prove their source:
        ``Origin`` is compared as a full scheme://host:port origin, or, when
        ``Origin`` is absent, ``Referer`` is compared by its origin. If
        neither is present and valid (or forwarded headers from a trusted
        proxy are ambiguous), the request is rejected with 403.

        Desktop requests with ``Authorization: Bearer`` are unaffected.
        ``POST /auth/login`` is exempt because it authenticates the request
        rather than acting on an existing session; Desktop clients may still
        carry an old cookie when logging in again.
        """
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            authorization = request.headers.get("authorization", "")
            uses_bearer = authorization.lower().startswith("bearer ")
            has_cookie = bool(request.cookies.get(COOKIE_NAME))
            is_login = request.url.path == f"{API_PREFIX}/auth/login"
            if has_cookie and not uses_bearer and not is_login:
                expected = http_security.expected_origin(
                    request, app.state.public_origin, app.state.trusted_proxies
                )
                origin = request.headers.get("origin")
                referer = request.headers.get("referer")
                if origin is not None:
                    allowed = http_security.origin_matches(origin, expected)
                else:
                    allowed = http_security.referer_matches(referer, expected)
                if not allowed:
                    detail = (
                        "Не удалось подтвердить источник запроса"
                        if origin is None and referer is None
                        else "Запрос с другого источника отклонён"
                    )
                    return JSONResponse(
                        status_code=403, content={"detail": detail},
                    )
        return await call_next(request)

    # ------------------------------------------------------------------
    # Система
    # ------------------------------------------------------------------

    @app.get("/health", response_model=HealthRead, tags=["system"])
    def health() -> HealthRead:
        return HealthRead(status="ok", service=API_TITLE, version=__version__)

    # ------------------------------------------------------------------
    # Аутентификация
    # ------------------------------------------------------------------

    @app.post(f"{API_PREFIX}/auth/login", tags=["auth"])
    def login(payload: LoginRequest, response: Response,
              request: Request) -> dict:
        limiter: LoginRateLimiter = request.app.state.login_limiter
        client_host = http_security.client_ip(
            request, request.app.state.trusted_proxies
        )
        throttle_key = make_login_key(payload.username, client_host)
        # Reserve the attempt atomically before checking the password so that
        # parallel requests cannot all slip past the limit.
        retry_after = limiter.acquire(throttle_key)
        if retry_after > 0:
            raise HTTPException(
                status_code=429,
                detail="Слишком много попыток входа. Попробуйте позже",
                headers={"Retry-After": str(retry_after)},
            )
        user = authenticate(
            request.app.state.db_path, payload.username, payload.password
        )
        if user is None:
            raise HTTPException(
                status_code=401, detail="Неверный логин или пароль"
            )
        # Successful login clears the reserved attempt and all earlier failures.
        limiter.reset(throttle_key)
        token = create_session(request.app.state.db_path, user["id"])
        response.set_cookie(
            COOKIE_NAME,
            token,
            httponly=True,
            secure=config.COOKIE_SECURE,
            samesite="lax",
            max_age=SESSION_TTL_SECONDS,
            path="/",
        )
        # Токен в теле нужен Desktop-клиенту; Web-клиент его не сохраняет.
        profile = org.get_user_profile(request.app.state.db_path, user["id"])
        return {"token": token, "user": user, "profile": profile or user}

    @app.post(f"{API_PREFIX}/auth/logout", tags=["auth"])
    def logout(response: Response, request: Request) -> dict:
        delete_session(request.app.state.db_path, extract_token(request))
        response.delete_cookie(
            COOKIE_NAME, path="/", secure=config.COOKIE_SECURE, httponly=True,
            samesite="lax",
        )
        return {"status": "ok"}

    @app.get(f"{API_PREFIX}/auth/me", response_model=UserProfileRead, tags=["auth"])
    def me(request: Request, user: dict = Depends(current_user)) -> dict:
        profile = org.get_user_profile(request.app.state.db_path, user["id"])
        return profile or {
            "id": user["id"], "username": user["username"], "role": user["role"],
            "full_name": "", "display_name": user["username"], "position": "",
        }

    @app.post(f"{API_PREFIX}/auth/change-password", tags=["auth"])
    def post_change_password(
        payload: ChangePasswordRequest, request: Request,
        user: dict = Depends(current_user),
    ) -> dict:
        try:
            change_password(
                request.app.state.db_path, user["id"],
                payload.current_password, payload.new_password,
                keep_token=extract_token(request),
            )
        except ValueError as exc:
            status_code = 400 if "Текущий пароль" in str(exc) else 422
            raise HTTPException(status_code=status_code, detail=str(exc)) from exc
        return {"status": "ok"}

    # ------------------------------------------------------------------
    # Пользователи (только администратор)
    # ------------------------------------------------------------------

    @app.get(
        f"{API_PREFIX}/users", response_model=list[UserProfileRead],
        tags=["users"],
    )
    def get_users(
        request: Request, _admin: dict = Depends(require_admin)
    ) -> list[dict]:
        return org.list_user_profiles(request.app.state.db_path)

    @app.post(
        f"{API_PREFIX}/users", response_model=UserRead,
        status_code=status.HTTP_201_CREATED, tags=["users"],
    )
    def post_user(payload: UserCreate, request: Request,
                  _admin: dict = Depends(require_admin)) -> dict:
        try:
            return create_user(
                request.app.state.db_path,
                payload.username, payload.password, payload.role,
                full_name=payload.full_name,
                position=payload.position,
                branch_id=payload.branch_id,
                department_id=payload.department_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.patch(
        f"{API_PREFIX}/users/{{user_id}}",
        response_model=UserProfileRead, tags=["users"],
    )
    def patch_user(
        user_id: int, payload: UserUpdate, request: Request,
        admin: dict = Depends(require_admin),
    ) -> dict:
        data = payload.model_dump(exclude_unset=True)
        role = data.pop("role", None)
        if role is not None and user_id == admin["id"] and role != admin["role"]:
            raise HTTPException(
                status_code=400, detail="Нельзя изменить собственную роль"
            )
        try:
            updated = org.set_user_role_and_profile(
                request.app.state.db_path, user_id, role, data
            )
        except org.OrganizationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Пользователь не найден")
        return updated

    @app.patch(
        f"{API_PREFIX}/users/{{user_id}}/role",
        response_model=UserRead, tags=["users"],
    )
    def patch_user_role(
        user_id: int, payload: RoleUpdate, request: Request,
        admin: dict = Depends(require_admin),
    ) -> dict:
        if user_id == admin["id"]:
            raise HTTPException(
                status_code=400, detail="Нельзя изменить собственную роль"
            )
        try:
            updated = set_user_role(
                request.app.state.db_path, user_id, payload.role
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="Пользователь не найден")
        return updated

    @app.delete(
        f"{API_PREFIX}/users/{{user_id}}",
        status_code=status.HTTP_204_NO_CONTENT, tags=["users"],
    )
    def remove_user(
        user_id: int, request: Request,
        admin: dict = Depends(require_admin),
    ) -> Response:
        if user_id == admin["id"]:
            raise HTTPException(
                status_code=400, detail="Нельзя удалить собственный аккаунт"
            )
        if not delete_user(request.app.state.db_path, user_id):
            raise HTTPException(status_code=404, detail="Пользователь не найден")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    @app.delete(
        f"{API_PREFIX}/users/{{user_id}}/sessions", tags=["users"],
    )
    def revoke_sessions(
        user_id: int, request: Request,
        _admin: dict = Depends(require_admin),
    ) -> dict:
        revoked = revoke_user_sessions(request.app.state.db_path, user_id)
        return {"revoked": revoked}

    # ------------------------------------------------------------------
    # Документы
    # ------------------------------------------------------------------

    def _visible_document(request: Request, user: dict, document_id: int,
                          *, allow_archived: bool = True) -> tuple[dict, dict]:
        if document_id <= 0:
            raise HTTPException(
                status_code=422, detail="ID должен быть положительным числом"
            )
        document = repository.get_document(request.app.state.db_path, document_id)
        scope = org.user_scope(request.app.state.db_path, user)
        if document is None or not can_access_row(scope, document):
            raise HTTPException(status_code=404, detail="Документ не найден")
        return document, scope

    def _validate_org(db_path: Path, branch_id: int | None,
                      department_id: int | None) -> tuple[int | None, int | None]:
        if branch_id is not None:
            if org.get_branch(db_path, branch_id) is None:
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

    @app.get(
        f"{API_PREFIX}/documents", response_model=DocumentList,
        tags=["documents"],
    )
    def get_documents(
        request: Request,
        user: dict = Depends(require_reader),
        search: str | None = Query(default=None, max_length=200),
        category: str | None = Query(default=None, max_length=100),
        document_status: str | None = Query(
            default=None, alias="status", max_length=50
        ),
        author: str | None = Query(default=None, max_length=100),
        editor: str | None = Query(default=None, max_length=100),
        branch_id: int | None = Query(default=None, ge=1),
        department_id: int | None = Query(default=None, ge=1),
        date_from: str | None = Query(default=None, max_length=10),
        date_to: str | None = Query(default=None, max_length=10),
        updated_from: str | None = Query(default=None, max_length=10),
        updated_to: str | None = Query(default=None, max_length=10),
        document_type: str | None = Query(default=None, max_length=50),
        archived: bool = Query(default=False),
        sort_by: str = Query(default="id", max_length=30),
        sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> DocumentList:
        for value in (date_from, date_to, updated_from, updated_to):
            if value:
                try:
                    repository.datetime.strptime(value, "%Y-%m-%d")
                except ValueError as exc:
                    raise HTTPException(
                        status_code=422, detail="Дата должна быть в формате ГГГГ-ММ-ДД"
                    ) from exc
        scope = org.user_scope(request.app.state.db_path, user)
        items, total = repository.list_documents(
            request.app.state.db_path,
            search=search,
            category=category,
            status=document_status,
            author=author,
            editor=editor,
            branch_id=branch_id,
            department_id=department_id,
            date_from=date_from,
            date_to=date_to,
            updated_from=updated_from,
            updated_to=updated_to,
            document_type=document_type,
            archived=archived,
            scope=scope,
            sort_by=sort_by,
            sort_dir=sort_dir,
            limit=limit,
            offset=offset,
        )
        return DocumentList(items=items, total=total, limit=limit, offset=offset)

    @app.get(
        f"{API_PREFIX}/documents/stats", response_model=DocumentStats,
        tags=["documents"],
    )
    def get_document_stats(
        request: Request,
        user: dict = Depends(require_reader),
    ) -> dict:
        scope = org.user_scope(request.app.state.db_path, user)
        return repository.document_statistics(request.app.state.db_path, scope)

    @app.get(f"{API_PREFIX}/documents/filters", tags=["documents"])
    def get_document_filters(
        request: Request,
        user: dict = Depends(require_reader),
    ) -> dict:
        scope = org.user_scope(request.app.state.db_path, user)
        options = repository.filter_options(request.app.state.db_path, scope)
        tree = org.get_organization_tree(request.app.state.db_path, scope)
        options["branches"] = [
            {"id": branch["id"], "name": branch["name"]}
            for branch in tree["branches"]
        ]
        options["departments"] = [
            {
                "id": department["id"],
                "name": department["name"],
                "branch_id": department["branch_id"],
                "branch_name": department["branch_name"],
            }
            for branch in tree["branches"]
            for department in branch.get("departments", [])
        ]
        return options

    @app.get(
        f"{API_PREFIX}/documents/{{document_id}}",
        response_model=DocumentRead, tags=["documents"],
    )
    def get_document(
        document_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> DocumentRead:
        document, _scope = _visible_document(request, user, document_id)
        return DocumentRead(**document)

    @app.post(
        f"{API_PREFIX}/documents",
        response_model=DocumentRead,
        status_code=status.HTTP_201_CREATED,
        tags=["documents"],
    )
    def create_document(
        payload: DocumentCreate, request: Request,
        user: dict = Depends(require_writer),
    ) -> DocumentRead:
        db_path = request.app.state.db_path
        scope = org.user_scope(db_path, user)
        data = payload.model_dump()
        try:
            data["branch_id"], data["department_id"] = scope_branch_for_write(
                scope, data.get("branch_id"), data.get("department_id")
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        data["branch_id"], data["department_id"] = _validate_org(
            db_path, data.get("branch_id"), data.get("department_id")
        )
        document = repository.create_document(
            db_path, data, actor=user.get("username")
        )
        audit_repository.log_event(
            db_path, document["id"], "created", user.get("username"),
            f"Создан документ «{document['title']}»",
        )
        return DocumentRead(**document)

    @app.put(
        f"{API_PREFIX}/documents/{{document_id}}",
        response_model=DocumentRead, tags=["documents"],
    )
    def update_document(
        document_id: int, payload: DocumentUpdate, request: Request,
        user: dict = Depends(require_writer),
    ) -> DocumentRead:
        db_path = request.app.state.db_path
        existing, scope = _visible_document(request, user, document_id)
        changes = payload.model_dump(exclude_unset=True)
        data = {
            "title": existing["title"],
            "category": existing["category"],
            "date": existing["date"],
            "description": existing["description"],
            "status": existing["status"],
            "document_type": existing.get("document_type") or "Общее",
            "branch_id": existing.get("branch_id"),
            "department_id": existing.get("department_id"),
        }
        data.update(changes)
        try:
            data["branch_id"], data["department_id"] = scope_branch_for_write(
                scope, data.get("branch_id"), data.get("department_id")
            )
        except PermissionError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        data["branch_id"], data["department_id"] = _validate_org(
            db_path, data.get("branch_id"), data.get("department_id")
        )
        document = repository.update_document(
            db_path, document_id, data, actor=user.get("username")
        )
        if document is None:
            raise HTTPException(status_code=404, detail="Документ не найден")
        changed = ", ".join(sorted(changes.keys())) or "без изменений полей"
        audit_repository.log_event(
            db_path, document_id, "updated", user.get("username"),
            f"Изменены поля: {changed}",
        )
        return DocumentRead(**document)

    @app.post(
        f"{API_PREFIX}/documents/{{document_id}}/archive",
        response_model=DocumentRead, tags=["documents"],
    )
    def archive_document(
        document_id: int, request: Request,
        user: dict = Depends(require_writer),
    ) -> DocumentRead:
        _existing, _scope = _visible_document(request, user, document_id)
        document = repository.set_archived(
            request.app.state.db_path, document_id,
            archived=True, actor=user.get("username"),
        )
        if document is None:
            raise HTTPException(status_code=404, detail="Документ не найден")
        audit_repository.log_event(
            request.app.state.db_path, document_id, "archived",
            user.get("username"), "Документ перемещён в архив",
        )
        return DocumentRead(**document)

    @app.post(
        f"{API_PREFIX}/documents/{{document_id}}/restore",
        response_model=DocumentRead, tags=["documents"],
    )
    def restore_document(
        document_id: int, request: Request,
        user: dict = Depends(require_writer),
    ) -> DocumentRead:
        _existing, _scope = _visible_document(request, user, document_id)
        document = repository.set_archived(
            request.app.state.db_path, document_id,
            archived=False, actor=user.get("username"),
        )
        if document is None:
            raise HTTPException(status_code=404, detail="Документ не найден")
        audit_repository.log_event(
            request.app.state.db_path, document_id, "restored",
            user.get("username"), "Документ восстановлен из архива",
        )
        return DocumentRead(**document)

    @app.get(
        f"{API_PREFIX}/documents/{{document_id}}/history",
        response_model=list[DocumentHistoryRead], tags=["documents"],
    )
    def get_document_history(
        document_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> list[dict]:
        _document, _scope = _visible_document(request, user, document_id)
        return audit_repository.list_document_history(
            request.app.state.db_path, document_id
        )

    @app.delete(
        f"{API_PREFIX}/documents/{{document_id}}",
        status_code=status.HTTP_204_NO_CONTENT,
        tags=["documents"],
    )
    def delete_document(
        document_id: int, request: Request,
        user: dict = Depends(require_writer),
    ) -> Response:
        if document_id <= 0:
            raise HTTPException(
                status_code=422, detail="ID должен быть положительным числом"
            )
        db_path = request.app.state.db_path
        existing = repository.get_document(db_path, document_id)
        scope = org.user_scope(db_path, user)
        if existing is None or not can_access_row(scope, existing):
            raise HTTPException(status_code=404, detail="Документ не найден")
        if scope.get("mode") == "department" and not can_access_row(scope, existing):
            raise HTTPException(status_code=403, detail="Нет доступа к документу")
        try:
            deleted = attachments.delete_document_with_files(
                request.app.state.db_path,
                request.app.state.storage_path,
                document_id,
            )
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail=(
                    "Не удалось удалить файлы вложений документа. Документ и "
                    "метаданные сохранены; уже удалённые файлы при повторе "
                    "будут пропущены"
                ),
            ) from exc
        except sqlite3.Error as exc:
            raise HTTPException(
                status_code=500,
                detail=(
                    "Не удалось удалить документ и его метаданные из базы "
                    "данных. Файлы вложений могли быть уже удалены; повторите "
                    "удаление — операция безопасна для повтора"
                ),
            ) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="Документ не найден")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # ------------------------------------------------------------------
    # Вложения документов
    # ------------------------------------------------------------------

    @app.get(
        f"{API_PREFIX}/documents/{{document_id}}/attachments",
        response_model=list[AttachmentRead], tags=["attachments"],
    )
    def get_attachments(
        document_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> list[dict]:
        _visible_document(request, user, document_id)
        db_path = request.app.state.db_path
        return attachment_repository.list_attachments(db_path, document_id)

    @app.post(
        f"{API_PREFIX}/documents/{{document_id}}/attachments",
        response_model=AttachmentRead,
        status_code=status.HTTP_201_CREATED, tags=["attachments"],
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/octet-stream": {
                        "schema": {"type": "string", "format": "binary"}
                    }
                },
            }
        },
    )
    async def upload_attachment(
        document_id: int, request: Request,
        filename: str = Query(
            min_length=1, max_length=500,
            description="Исходное имя файла с разрешённым расширением",
        ),
        user: dict = Depends(require_writer),
    ) -> dict:
        if document_id <= 0:
            raise HTTPException(
                status_code=422, detail="ID должен быть положительным числом"
            )
        db_path = request.app.state.db_path
        _visible_document(request, user, document_id)
        try:
            safe_name = attachments.sanitize_filename(filename)
        except attachments.AttachmentValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        max_bytes = request.app.state.max_attachment_bytes
        content_length = request.headers.get("content-length", "")
        if content_length.isdigit() and int(content_length) > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=attachments.too_large_message(max_bytes),
            )

        extension = Path(safe_name).suffix.lower()
        storage_dir = request.app.state.storage_path
        try:
            stored_name, size_bytes, sha256 = await attachments.save_stream(
                request.stream(), storage_dir, extension, max_bytes
            )
        except attachments.AttachmentTooLargeError as exc:
            raise HTTPException(
                status_code=413,
                detail=str(exc),
            ) from exc
        except attachments.AttachmentValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail="Не удалось сохранить файл вложения",
            ) from exc

        try:
            record = attachment_repository.create_attachment(
                db_path,
                document_id=document_id,
                original_name=safe_name,
                stored_name=stored_name,
                content_type=attachments.content_type_for(safe_name),
                size_bytes=size_bytes,
                sha256=sha256,
                uploaded_by=user.get("username"),
                uploaded_at=attachments.utc_now(),
            )
        except sqlite3.IntegrityError as exc:
            # Документ мог быть удалён между проверкой и сохранением метаданных.
            attachments.remove_stored_file(storage_dir, stored_name)
            raise HTTPException(
                status_code=404, detail="Документ не найден"
            ) from exc
        except BaseException:
            attachments.remove_stored_file(storage_dir, stored_name)
            raise

        repository.touch_document(db_path, document_id, user.get("username"))
        audit_repository.log_event(
            db_path, document_id, "attachment_added", user.get("username"),
            f"Загружено вложение «{safe_name}»",
        )

        # OCR не блокирует загрузку: при сбое файл остаётся, статус — error.
        if ocr.is_supported(safe_name):
            stored_path = attachments.resolve_stored_path(storage_dir, stored_name)
            text, ocr_status = await run_in_threadpool(
                ocr.recognize_attachment, stored_path, safe_name
            )
            updated = attachment_repository.set_ocr_result(
                db_path, document_id, record["id"],
                text=text, ocr_status=ocr_status,
            )
            if updated is None:
                raise HTTPException(status_code=404, detail="Вложение не найдено")
            return updated
        return record

    @app.get(
        f"{API_PREFIX}/documents/{{document_id}}/attachments/"
        f"{{attachment_id}}/download",
        tags=["attachments"],
    )
    def download_attachment(
        document_id: int, attachment_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> FileResponse:
        if document_id <= 0 or attachment_id <= 0:
            raise HTTPException(
                status_code=422, detail="ID должен быть положительным числом"
            )
        _visible_document(request, user, document_id)
        record = attachment_repository.get_attachment(
            request.app.state.db_path, document_id, attachment_id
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
            intact = attachments.file_matches_sha256(
                file_path, record["sha256"]
            )
        except OSError as exc:
            raise HTTPException(
                status_code=500,
                detail="Не удалось проверить целостность файла вложения",
            ) from exc
        if not intact:
            raise HTTPException(
                status_code=500,
                detail="Файл вложения повреждён: контрольная сумма не совпадает",
            )
        # Always download as an attachment with a server-derived content type.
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

    @app.get(
        f"{API_PREFIX}/documents/{{document_id}}/attachments/"
        f"{{attachment_id}}/ocr",
        response_model=AttachmentOcrRead, tags=["attachments"],
    )
    def get_attachment_ocr(
        document_id: int, attachment_id: int, request: Request,
        user: dict = Depends(require_reader),
    ) -> AttachmentOcrRead:
        if document_id <= 0 or attachment_id <= 0:
            raise HTTPException(
                status_code=422, detail="ID должен быть положительным числом"
            )
        _visible_document(request, user, document_id)
        record = attachment_repository.get_attachment(
            request.app.state.db_path, document_id, attachment_id
        )
        if record is None:
            raise HTTPException(status_code=404, detail="Вложение не найдено")
        return AttachmentOcrRead(
            attachment_id=record["id"],
            status=record["ocr_status"],
            chars=record["ocr_chars"],
            text=record["ocr_text"],
        )

    @app.post(
        f"{API_PREFIX}/documents/{{document_id}}/attachments/"
        f"{{attachment_id}}/ocr",
        response_model=AttachmentOcrRead, tags=["attachments"],
    )
    async def recognize_attachment_ocr(
        document_id: int, attachment_id: int, request: Request,
        user: dict = Depends(require_writer),
    ) -> AttachmentOcrRead:
        if document_id <= 0 or attachment_id <= 0:
            raise HTTPException(
                status_code=422, detail="ID должен быть положительным числом"
            )
        _visible_document(request, user, document_id)
        db_path = request.app.state.db_path
        storage_dir = request.app.state.storage_path
        record = attachment_repository.get_attachment(
            db_path, document_id, attachment_id
        )
        if record is None:
            raise HTTPException(status_code=404, detail="Вложение не найдено")
        try:
            file_path = attachments.resolve_stored_path(
                storage_dir, record["stored_name"]
            )
        except attachments.AttachmentValidationError as exc:
            raise HTTPException(
                status_code=404, detail="Файл вложения отсутствует в хранилище"
            ) from exc
        if not file_path.is_file():
            raise HTTPException(
                status_code=404, detail="Файл вложения отсутствует в хранилище"
            )
        text, ocr_status = await run_in_threadpool(
            ocr.recognize_attachment, file_path, record["filename"]
        )
        updated = attachment_repository.set_ocr_result(
            db_path, document_id, attachment_id,
            text=text, ocr_status=ocr_status,
        )
        if updated is None:
            raise HTTPException(status_code=404, detail="Вложение не найдено")
        return AttachmentOcrRead(
            attachment_id=updated["id"],
            status=updated["ocr_status"],
            chars=updated["ocr_chars"],
            text=updated["ocr_text"],
        )

    @app.delete(
        f"{API_PREFIX}/documents/{{document_id}}/attachments/{{attachment_id}}",
        status_code=status.HTTP_204_NO_CONTENT, tags=["attachments"],
    )
    def delete_attachment(
        document_id: int, attachment_id: int, request: Request,
        user: dict = Depends(require_writer),
    ) -> Response:
        if document_id <= 0 or attachment_id <= 0:
            raise HTTPException(
                status_code=422, detail="ID должен быть положительным числом"
            )
        _visible_document(request, user, document_id)
        try:
            record = attachments.delete_attachment_with_file(
                request.app.state.db_path,
                request.app.state.storage_path,
                document_id,
                attachment_id,
            )
        except OSError as exc:
            logging.getLogger(__name__).exception("Attachment file delete failed")
            raise HTTPException(
                status_code=500,
                detail=(
                    "Не удалось удалить файл вложения. Метаданные не "
                    "изменены; повторите попытку"
                ),
            ) from exc
        except sqlite3.Error as exc:
            logging.getLogger(__name__).exception("Attachment metadata delete failed")
            raise HTTPException(
                status_code=500,
                detail=(
                    "Не удалось удалить запись вложения из базы данных. Файл "
                    "мог быть уже удалён; повторите удаление — уже "
                    "отсутствующий файл будет пропущен"
                ),
            ) from exc
        if record is None:
            raise HTTPException(status_code=404, detail="Вложение не найдено")
        repository.touch_document(
            request.app.state.db_path, document_id, user.get("username")
        )
        audit_repository.log_event(
            request.app.state.db_path, document_id, "attachment_removed",
            user.get("username"), f"Удалено вложение «{record['filename']}»",
        )
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    # Корреспонденция, договоры, согласование, аналитика, уведомления.
    register_enterprise_routes(app, _visible_document)

    # Раздаём Web-клиент тем же сервером: браузер и API используют один origin.
    web_directory = Path(__file__).resolve().parent.parent / "web"
    if web_directory.is_dir():
        app.mount("/", StaticFiles(directory=web_directory, html=True), name="web")

    return app


app = create_app()
