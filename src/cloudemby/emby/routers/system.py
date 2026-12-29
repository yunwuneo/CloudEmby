"""Emby system discovery, health ping, public users, and authentication routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby import __version__
from cloudemby.db.models.user import User
from cloudemby.emby.auth import (
    EmbyAuthContext,
    extract_client_info,
    get_auth_service,
    get_db,
    require_emby_auth,
)
from cloudemby.emby.mapper import get_system_settings_map, map_user_dto
from cloudemby.emby.routers._helpers import (
    ci_get,
    parse_request_payload,
    resolve_authorized_user_id,
)
from cloudemby.emby.routing import CaseInsensitiveAPIRoute, EmbyQueryParams, get_emby_query
from cloudemby.services.auth import AuthError, AuthService

router = APIRouter(route_class=CaseInsensitiveAPIRoute)


@router.get("/System/Ping")
@router.post("/System/Ping")
async def system_ping() -> PlainTextResponse:
    return PlainTextResponse("Emby Server")


@router.get("/System/Info/Public")
async def system_info_public(
    request: Request,
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cfg = await get_system_settings_map(session)
    server_id = cfg.get("server_id", "")
    server_name = cfg.get("server_name", "CloudEmby")
    local_addr = str(request.base_url).rstrip("/")
    return {
        "LocalAddress": local_addr,
        "ServerName": server_name,
        "Version": __version__,
        "ProductName": "Emby Server",
        "OperatingSystem": "Linux",
        "Id": server_id,
        "StartupWizardCompleted": True,
    }


@router.get("/System/Info")
async def system_info(
    request: Request,
    _auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cfg = await get_system_settings_map(session)
    server_id = cfg.get("server_id", "")
    server_name = cfg.get("server_name", "CloudEmby")
    local_addr = str(request.base_url).rstrip("/")
    port = request.app.state.settings.port
    return {
        "LocalAddress": local_addr,
        "WanAddress": local_addr,
        "ServerName": server_name,
        "Version": __version__,
        "ProductName": "Emby Server",
        "OperatingSystem": "Linux",
        "OperatingSystemDisplayName": "Linux",
        "Id": server_id,
        "StartupWizardCompleted": True,
        "HasPendingRestart": False,
        "IsShuttingDown": False,
        "SupportsLibraryMonitor": False,
        "CanSelfRestart": False,
        "CanSelfUpdate": False,
        "WebSocketPortNumber": port,
        "HttpServerPortNumber": port,
        "EnableHttps": request.url.scheme == "https",
    }


@router.get("/Users/Public")
async def users_public(session: AsyncSession = Depends(get_db)) -> list[dict[str, Any]]:
    cfg = await get_system_settings_map(session)
    if cfg.get("enable_public_users", "true").lower() != "true":
        return []
    server_id = cfg.get("server_id", "")
    users = (
        await session.scalars(
            select(User).where(User.is_active.is_(True)).order_by(User.created_at.asc())
        )
    ).all()
    return [map_user_dto(user, server_id) for user in users]


@router.post("/Users/AuthenticateByName")
async def authenticate_by_name(
    request: Request,
    query: EmbyQueryParams = Depends(get_emby_query),
    session: AsyncSession = Depends(get_db),
    auth_service: AuthService = Depends(get_auth_service),
) -> dict[str, Any]:
    body = await parse_request_payload(request)
    username = str(ci_get(body, "Username", default="") or "").strip()
    password = str(ci_get(body, "Pw", "Password", default="") or "")

    client_info = extract_client_info(request, query)
    try:
        issued = await auth_service.login(
            session,
            username,
            password,
            token_scope="emby",
            client_name=client_info.client_name,
            device_name=client_info.device_name,
            device_id=client_info.device_id,
            app_version=client_info.app_version,
        )
    except AuthError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc

    cfg = await get_system_settings_map(session)
    server_id = cfg.get("server_id", "")
    user_dto = map_user_dto(issued.user, server_id)
    return {
        "User": user_dto,
        "AccessToken": issued.token,
        "ServerId": server_id,
        "SessionInfo": {
            "Id": issued.token_id,
            "UserId": issued.user.id,
            "UserName": issued.user.username,
            "Client": client_info.client_name or "Emby",
            "DeviceName": client_info.device_name or "Unknown",
            "DeviceId": client_info.device_id or issued.token_id,
            "ApplicationVersion": client_info.app_version or "1.0",
            "SupportsRemoteControl": False,
        },
    }


@router.get("/Users/Me")
async def get_current_user(
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    cfg = await get_system_settings_map(session)
    return map_user_dto(auth.user, cfg.get("server_id", ""))


@router.get("/Users/{user_id}")
async def get_user_by_id(
    user_id: str,
    auth: EmbyAuthContext = Depends(require_emby_auth),
    session: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    target_id = resolve_authorized_user_id(user_id, auth)
    user = auth.user if target_id == auth.user.id else await session.get(User, target_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    cfg = await get_system_settings_map(session)
    return map_user_dto(user, cfg.get("server_id", ""))
