"""Emby image proxy (anonymous) and external subtitle proxy (authenticated) routes."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select

from cloudemby.db.models.media import MediaFile
from cloudemby.emby.auth import EmbyAuthContext, require_emby_auth
from cloudemby.emby.routing import CaseInsensitiveAPIRoute, EmbyQueryParams, get_emby_query
from cloudemby.providers.base import DriveError
from cloudemby.services.assets import AssetProxyService

logger = logging.getLogger(__name__)
router = APIRouter(route_class=CaseInsensitiveAPIRoute)


def _get_asset_service(request: Request) -> AssetProxyService:
    return request.app.state.asset_service


def _etag_matches(if_none_match: str | None, etag: str) -> bool:
    if not if_none_match:
        return False
    target = etag.strip()
    for candidate in if_none_match.split(","):
        cleaned = candidate.strip()
        if cleaned == "*" or cleaned == target or cleaned.removeprefix("W/") == target:
            return True
    return False


@router.api_route("/Items/{item_id}/Images/{image_type}", methods=["GET", "HEAD"])
@router.api_route("/Items/{item_id}/Images/{image_type}/{image_index}", methods=["GET", "HEAD"])
async def get_item_image(
    item_id: str,
    image_type: str,
    request: Request,
    image_index: int = 0,  # noqa: ARG001
    query: EmbyQueryParams = Depends(get_emby_query),
    asset_service: AssetProxyService = Depends(_get_asset_service),
) -> Response:
    """Serve cached poster/backdrop/thumb anonymously for Rex & Infuse poster walls."""
    max_width = query.get_int("maxwidth")
    max_height = query.get_int("maxheight")
    try:
        asset = await asset_service.get_item_image(
            item_id,
            image_type=image_type,
            max_width=max_width,
            max_height=max_height,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Item not found") from exc
    except PermissionError as exc:
        logger.warning("Blocked disallowed remote image for item=%s: %s", item_id, exc)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Remote image source is not allowed",
        ) from exc
    except (DriveError, ValueError) as exc:
        logger.warning("Failed to fetch image for item=%s: %s", item_id, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to fetch item image",
        ) from exc

    headers = {
        "ETag": asset.etag,
        "Cache-Control": "public, max-age=86400",
        "X-Content-Type-Options": "nosniff",
    }
    if _etag_matches(request.headers.get("if-none-match"), asset.etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)

    if request.method == "HEAD":
        headers["Content-Length"] = str(len(asset.data))
        return Response(
            status_code=status.HTTP_200_OK,
            media_type=asset.content_type,
            headers=headers,
        )
    return Response(
        content=asset.data,
        status_code=status.HTTP_200_OK,
        media_type=asset.content_type,
        headers=headers,
    )


@router.api_route(
    "/Videos/{item_id}/{media_source_id}/Subtitles/{index}/Stream.{fmt}",
    methods=["GET", "HEAD"],
)
async def get_external_subtitle(
    item_id: str,
    media_source_id: str,
    index: int,
    fmt: str,  # noqa: ARG001
    request: Request,
    _auth: EmbyAuthContext = Depends(require_emby_auth),
    asset_service: AssetProxyService = Depends(_get_asset_service),
) -> Response:
    """Serve UTF-8 transcoded external subtitles mapped deterministically by id ASC."""
    # Short DB session closed strictly BEFORE any remote subtitle download
    async with request.app.state.session_factory() as session:
        owner_row = (
            await session.execute(
                select(MediaFile.media_item_id, MediaFile.is_available).where(
                    MediaFile.id == media_source_id
                )
            )
        ).first()
        if owner_row is None or owner_row.media_item_id != item_id or not owner_row.is_available:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="MediaSource is unavailable or does not belong to specified item",
            )

        sub = await asset_service.get_subtitle_by_file_and_index(session, media_source_id, index)
        if sub is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Subtitle not found")
        sub_id = sub.id

    try:
        asset = await asset_service.get_subtitle_content(sub_id)
    except LookupError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subtitle not found",
        ) from exc
    except DriveError as exc:
        logger.warning(
            "DriveError fetching subtitle=%s source=%s status=%s detail=%s",
            sub_id,
            media_source_id,
            exc.status_code,
            exc,
        )
        if exc.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Drive account is unavailable",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Failed to fetch external subtitle",
        ) from exc

    headers = {
        "ETag": asset.etag,
        "Cache-Control": "private, max-age=3600",
        "X-Content-Type-Options": "nosniff",
    }
    if _etag_matches(request.headers.get("if-none-match"), asset.etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)

    if request.method == "HEAD":
        headers["Content-Length"] = str(len(asset.data))
        return Response(
            status_code=status.HTTP_200_OK,
            media_type=asset.content_type,
            headers=headers,
        )
    return Response(
        content=asset.data,
        status_code=status.HTTP_200_OK,
        media_type=asset.content_type,
        headers=headers,
    )
