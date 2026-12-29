"""Aggregate Emby core protocol router (Layer 3)."""

from __future__ import annotations

from fastapi import APIRouter

from cloudemby.emby.routers import library, media_assets, playback, sessions, shows, system
from cloudemby.emby.routing import CaseInsensitiveAPIRoute

emby_router = APIRouter(route_class=CaseInsensitiveAPIRoute)

emby_router.include_router(system.router)
emby_router.include_router(library.router)
emby_router.include_router(shows.router)
emby_router.include_router(playback.router)
emby_router.include_router(sessions.router)
emby_router.include_router(media_assets.router)

__all__ = ["emby_router"]
