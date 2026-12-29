"""Strict header-only admin authentication dependencies (no query api_key allowed)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby.db.models.user import User, UserToken
from cloudemby.services.auth import AuthService


@dataclass(slots=True, frozen=True)
class AdminAuthContext:
    """Authenticated administrator request context."""

    user: User
    token_record: UserToken
    raw_token: str


def extract_admin_token(request: Request) -> str | None:
    """Extract admin token strictly from `Authorization: Bearer <t>` or `X-Admin-Token`.

    URL query parameters (such as `api_key`) are intentionally ignored.
    """
    auth_header = (request.headers.get("authorization") or "").strip()
    if auth_header:
        parts = auth_header.split(None, 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            token = parts[1].strip()
            if token:
                return token

    x_admin_token = (request.headers.get("x-admin-token") or "").strip()
    if x_admin_token:
        return x_admin_token
    return None


async def get_admin_db(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield an AsyncSession from app.state.session_factory."""
    factory = request.app.state.session_factory
    async with factory() as session:
        yield session


def get_admin_auth_service(request: Request) -> AuthService:
    return request.app.state.auth_service


async def require_admin(
    request: Request,
    auth_service: AuthService = Depends(get_admin_auth_service),
) -> AdminAuthContext:
    """Require a valid admin-scoped token from Header only using a short-lived DB session."""
    token = extract_admin_token(request)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="缺少管理员鉴权凭证（请通过 Authorization: Bearer 或 X-Admin-Token 提供）",
        )
    factory = request.app.state.session_factory
    async with factory() as session:
        verified = await auth_service.verify_token(
            session,
            token,
            required_scope="admin",
        )
    if verified is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="管理员会话无效、已过期或权限不足",
        )
    user, token_record = verified
    return AdminAuthContext(
        user=user,
        token_record=token_record,
        raw_token=token,
    )
