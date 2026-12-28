"""Зависимости FastAPI для аутентификации и проверки прав."""

from typing import Callable

from fastapi import Depends, HTTPException, Request

from .auth_repository import get_session_user
from .security import COOKIE_NAME


def extract_token(request: Request) -> str:
    """Токен из HttpOnly-cookie (Web) или заголовка Bearer (Desktop)."""
    header = request.headers.get("Authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip()
    return request.cookies.get(COOKIE_NAME, "")


def current_user(request: Request) -> dict:
    """Требует действующую сессию."""
    db_path = request.app.state.db_path
    user = get_session_user(db_path, extract_token(request))
    if user is None:
        raise HTTPException(status_code=401, detail="Требуется авторизация")
    # Organization assignment and profile fields are loaded on every request,
    # so a role/transfer change applies to existing sessions immediately.
    from .organization_repository import get_user_profile

    profile = get_user_profile(db_path, user["id"])
    if profile:
        user.update({
            "full_name": profile.get("full_name", ""),
            "display_name": profile.get("display_name", user["username"]),
            "position": profile.get("position", ""),
            "branch_id": profile.get("branch_id"),
            "department_id": profile.get("department_id"),
            "branch_name": profile.get("branch_name"),
            "department_name": profile.get("department_name"),
            "is_branch_head": profile.get("is_branch_head", False),
            "is_department_head": profile.get("is_department_head", False),
        })
    return user


def require_roles(*roles: str) -> Callable:
    """Фабрика зависимостей: доступ только указанным ролям."""

    def dependency(user: dict = Depends(current_user)) -> dict:
        if user["role"] not in roles:
            raise HTTPException(status_code=403, detail="Недостаточно прав")
        return user

    return dependency


require_reader = require_roles("admin", "editor", "viewer")
require_writer = require_roles("admin", "editor")
require_admin = require_roles("admin")
