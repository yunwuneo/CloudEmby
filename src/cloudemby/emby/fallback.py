"""Layer 4 allowlisted edge-endpoint fallbacks and Layer 5 `/emby/*` catch-all router."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from cloudemby.core.text import sanitize_user_agent
from cloudemby.emby.auth import EmbyAuthContext, require_emby_auth
from cloudemby.emby.routing import CaseInsensitiveAPIRoute, EmbyQueryParams, get_emby_query

logger = logging.getLogger(__name__)

_EMPTY_ITEMS = {"Items": [], "TotalRecordCount": 0}
_EMPTY_THEME_MEDIA = {
    "ThemeVideosResult": {"Items": [], "TotalRecordCount": 0},
    "ThemeSongsResult": {"Items": [], "TotalRecordCount": 0},
    "SoundtrackSongsResult": {"Items": [], "TotalRecordCount": 0},
}

# Layer 4: mounted at both "/emby" and ""
emby_allowlist_fallback_router = APIRouter(route_class=CaseInsensitiveAPIRoute)


@emby_allowlist_fallback_router.get("/Items/{item_id}/Similar")
@emby_allowlist_fallback_router.get("/Items/{item_id}/ThemeSongs")
@emby_allowlist_fallback_router.get("/Items/{item_id}/ThemeVideos")
@emby_allowlist_fallback_router.get("/Users/{user_id}/Items/{item_id}/Intros")
@emby_allowlist_fallback_router.get("/Items/{item_id}/CriticReviews")
async def empty_items_result(
    _auth: EmbyAuthContext = Depends(require_emby_auth),
) -> dict[str, Any]:
    return dict(_EMPTY_ITEMS)


@emby_allowlist_fallback_router.get("/Items/{item_id}/ThemeMedia")
async def empty_theme_media(
    _auth: EmbyAuthContext = Depends(require_emby_auth),
) -> dict[str, Any]:
    return _EMPTY_THEME_MEDIA


@emby_allowlist_fallback_router.get("/Users/{user_id}/Items/{item_id}/SpecialFeatures")
@emby_allowlist_fallback_router.get("/Users/{user_id}/Items/{item_id}/LocalTrailers")
@emby_allowlist_fallback_router.get("/Items/{item_id}/Ancestors")
async def empty_list_result(
    _auth: EmbyAuthContext = Depends(require_emby_auth),
) -> list[Any]:
    return []


@emby_allowlist_fallback_router.post("/Sessions/Capabilities")
@emby_allowlist_fallback_router.post("/Sessions/Capabilities/Full")
@emby_allowlist_fallback_router.post("/Sessions/Logout")
async def noop_session_endpoint(
    _auth: EmbyAuthContext = Depends(require_emby_auth),
) -> Response:
    return Response(status_code=204)


@emby_allowlist_fallback_router.get("/DisplayPreferences/{pref_id}")
@emby_allowlist_fallback_router.get("/Users/{user_id}/DisplayPreferences/{pref_id}")
async def get_display_preferences(
    pref_id: str,
    query: EmbyQueryParams = Depends(get_emby_query),
    _auth: EmbyAuthContext = Depends(require_emby_auth),
) -> dict[str, Any]:
    return {
        "Id": pref_id,
        "Client": query.get("client", "emby"),
        "SortBy": "SortName",
        "SortOrder": "Ascending",
        "RememberIndexing": False,
        "RememberSorting": False,
        "CustomPrefs": {},
    }


@emby_allowlist_fallback_router.post("/DisplayPreferences/{pref_id}")
@emby_allowlist_fallback_router.post("/Users/{user_id}/DisplayPreferences/{pref_id}")
async def post_display_preferences(
    _auth: EmbyAuthContext = Depends(require_emby_auth),
) -> Response:
    return Response(status_code=204)


@emby_allowlist_fallback_router.get("/Branding/Configuration")
async def get_branding_configuration() -> dict[str, Any]:
    return {}


@emby_allowlist_fallback_router.get("/Plugins")
@emby_allowlist_fallback_router.get("/Library/VirtualFolders")
async def empty_array_endpoint(
    _auth: EmbyAuthContext = Depends(require_emby_auth),
) -> list[Any]:
    return []


@emby_allowlist_fallback_router.get("/LiveTv/Info")
async def get_livetv_info(
    _auth: EmbyAuthContext = Depends(require_emby_auth),
) -> dict[str, Any]:
    return {"Services": [], "IsEnabled": False, "EnabledUsers": []}


@emby_allowlist_fallback_router.get("/Playback/BitrateTest")
async def bitrate_test(
    query: EmbyQueryParams = Depends(get_emby_query),
    _auth: EmbyAuthContext = Depends(require_emby_auth),
) -> Response:
    size = max(0, min(query.get_int("size", 1024) or 0, 1024 * 64))
    return Response(content=b"\x00" * size, media_type="application/octet-stream")


# Layer 5: mounted ONLY at prefix="/emby" (NEVER at root "")
emby_catchall_router = APIRouter(route_class=CaseInsensitiveAPIRoute)


@emby_catchall_router.api_route(
    "/{rest:path}",
    methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD", "OPTIONS"],
)
async def emby_unhandled_catchall(
    rest: str,
    request: Request,
    _auth: EmbyAuthContext = Depends(require_emby_auth),
) -> Response:
    ua = sanitize_user_agent(request.headers.get("user-agent"), max_bytes=128)
    logger.warning(
        "Unhandled Emby endpoint fallback: method=%s path=/emby/%s ua=%r",
        request.method,
        rest,
        ua,
    )
    if request.method in {"GET", "HEAD"}:
        if request.method == "HEAD":
            return Response(status_code=200, media_type="application/json")
        return JSONResponse(status_code=200, content=_EMPTY_ITEMS)
    return Response(status_code=204)
