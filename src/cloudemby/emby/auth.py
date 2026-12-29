"""Emby 4-in-1 authentication header/query parser and FastAPI dependencies."""

from __future__ import annotations

import re
from collections.abc import AsyncIterator
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby.db.models.user import User, UserToken
from cloudemby.emby.routing import EmbyQueryParams, get_emby_query
from cloudemby.services.auth import AuthService

# Matches Key="quoted value" or Key=unquoted_value inside MediaBrowser auth headers
_AUTH_PARAM_RE = re.compile(
    r"""([A-Za-z0-9_]+)\s*=\s*(?:"((?:[^"\\]|\\.)*)"|([^,\s]+))""",
)
_AUTH_SCHEME_RE = re.compile(r"^\s*(?:MediaBrowser|Emby)\s+", re.IGNORECASE)


@dataclass(slots=True, frozen=True)
class ClientInfo:
    """Extracted Emby client identity metadata from request headers/query."""

    token: str | None = None
    client_name: str | None = None
    device_name: str | None = None
    device_id: str | None = None
    app_version: str | None = None


@dataclass(slots=True, frozen=True)
class EmbyAuthContext:
    """Authenticated Emby request context."""

    user: User
    token_record: UserToken
    raw_token: str
    client_info: ClientInfo


def parse_emby_auth_header(header_value: str | None) -> dict[str, str]:
    """Parse an Emby/MediaBrowser authorization header into lowercase key/value pairs."""
    if not header_value:
        return {}
    text = header_value.strip()
    if not text:
        return {}
    text = _AUTH_SCHEME_RE.sub("", text, count=1)
    result: dict[str, str] = {}
    for match in _AUTH_PARAM_RE.finditer(text):
        key = match.group(1).lower()
        quoted = match.group(2)
        unquoted = match.group(3)
        if quoted is not None:
            value = quoted.replace('\\"', '"').replace("\\\\", "\\")
        else:
            value = unquoted or ""
        if value:
            result[key] = value.strip()
    return result


def extract_client_info(request: Request, query: EmbyQueryParams) -> ClientInfo:
    """Extract Emby token and client metadata from all 4 supported channels.

    Priority for token:
    1. `X-Emby-Token` header
    2. `X-MediaBrowser-Token` header (legacy compatibility)
    3. `Token` inside `X-Emby-Authorization` header
    4. `Token` inside `Authorization: MediaBrowser ...` header
    5. URL query `api_key` (case-insensitive)
    """
    params: dict[str, str] = {}

    # Lower-priority Authorization header first so X-Emby-Authorization overrides duplicates
    auth_header = request.headers.get("authorization")
    if auth_header and _AUTH_SCHEME_RE.match(auth_header):
        params.update(parse_emby_auth_header(auth_header))

    x_emby_auth = request.headers.get("x-emby-authorization")
    if x_emby_auth:
        params.update(parse_emby_auth_header(x_emby_auth))

    token: str | None = (
        (request.headers.get("x-emby-token") or "").strip()
        or (request.headers.get("x-mediabrowser-token") or "").strip()
        or params.get("token")
        or (query.get("api_key") or "").strip()
        or None
    )

    return ClientInfo(
        token=token,
        client_name=params.get("client") or None,
        device_name=params.get("device") or None,
        device_id=params.get("deviceid") or None,
        app_version=params.get("version") or None,
    )


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    """Yield an AsyncSession from app.state.session_factory."""
    factory = request.app.state.session_factory
    async with factory() as session:
        yield session


def get_auth_service(request: Request) -> AuthService:
    return request.app.state.auth_service


async def optional_emby_auth(
    request: Request,
    query: EmbyQueryParams = Depends(get_emby_query),
    session: AsyncSession = Depends(get_db),
    auth_service: AuthService = Depends(get_auth_service),
) -> EmbyAuthContext | None:
    """Resolve EmbyAuthContext if a valid emby-scoped token is present, else None."""
    client_info = extract_client_info(request, query)
    if not client_info.token:
        return None
    verified = await auth_service.verify_token(
        session,
        client_info.token,
        required_scope="emby",
    )
    if verified is None:
        return None
    user, token_record = verified
    return EmbyAuthContext(
        user=user,
        token_record=token_record,
        raw_token=client_info.token,
        client_info=client_info,
    )


async def require_emby_auth(
    request: Request,
    query: EmbyQueryParams = Depends(get_emby_query),
    session: AsyncSession = Depends(get_db),
    auth_service: AuthService = Depends(get_auth_service),
) -> EmbyAuthContext:
    """Require a valid emby-scoped token or raise 401 Unauthorized."""
    client_info = extract_client_info(request, query)
    if not client_info.token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Emby authentication token",
            headers={"WWW-Authenticate": 'MediaBrowser realm="CloudEmby"'},
        )
    verified = await auth_service.verify_token(
        session,
        client_info.token,
        required_scope="emby",
    )
    if verified is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Emby token",
            headers={"WWW-Authenticate": 'MediaBrowser realm="CloudEmby"'},
        )
    user, token_record = verified
    return EmbyAuthContext(
        user=user,
        token_record=token_record,
        raw_token=client_info.token,
        client_info=client_info,
    )
