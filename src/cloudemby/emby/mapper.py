"""Mappers converting CloudEmby ORM entities into Emby PascalCase DTOs."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby.core.security import CredentialCipher
from cloudemby.core.ticks import played_percentage
from cloudemby.db.models.drive import DriveAccount
from cloudemby.db.models.library import Library
from cloudemby.db.models.media import MediaFile, MediaItem
from cloudemby.db.models.play_state import UserPlayState
from cloudemby.db.models.system import SystemSetting
from cloudemby.db.models.user import User
from cloudemby.providers.baidu import BAIDU_PAN_USER_AGENT, normalize_baidu_stream_mode

_RESOLUTION_DIMENSIONS: dict[str, tuple[int, int]] = {
    "2160p": (3840, 2160),
    "4k": (3840, 2160),
    "1440p": (2560, 1440),
    "1080p": (1920, 1080),
    "720p": (1280, 720),
    "480p": (854, 480),
}

_RESOLUTION_RANK: dict[str, int] = {
    "2160p": 400,
    "4k": 400,
    "1440p": 300,
    "1080p": 200,
    "720p": 100,
    "480p": 50,
}


def format_emby_datetime(dt: datetime | None) -> str | None:
    """Format a datetime as UTC ISO-8601 string with trailing `Z`."""
    if dt is None:
        return None
    utc_dt = dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_json_str_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    return [str(x) for x in parsed if x is not None]


def _parse_people_list(raw: str | None, *, limit: int = 15) -> list[dict[str, str]]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(parsed, list):
        return []
    people: list[dict[str, str]] = []
    for entry in parsed:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("Name") or "").strip()
        ptype = str(entry.get("Type") or "Actor").strip() or "Actor"
        if not name:
            continue
        item: dict[str, str] = {"Name": name, "Type": ptype}
        role = entry.get("Role")
        if role is not None:
            role_str = str(role).strip()
            if role_str:
                item["Role"] = role_str
        people.append(item)
        if len(people) >= limit:
            break
    return people


def _normalize_container(container: str | None) -> str:
    value = (container or "mkv").strip().lower().lstrip(".")
    return value or "mkv"


def _sorted_available_files(item: MediaItem) -> list[MediaFile]:
    available = [mf for mf in item.files if mf.is_available]
    available.sort(
        key=lambda mf: (-_RESOLUTION_RANK.get((mf.resolution or "").lower(), 0), mf.id)
    )
    return available


async def get_system_settings_map(session: AsyncSession) -> dict[str, str]:
    rows = (await session.scalars(select(SystemSetting))).all()
    return {row.key: row.value for row in rows}


async def resolve_required_headers_by_drive(
    session: AsyncSession,
    cipher: CredentialCipher,
    files: list[MediaFile],
) -> dict[str, dict[str, str]]:
    """Return optional RequiredHttpHeaders per drive_account_id (e.g. Baidu redirect mode)."""
    baidu_drive_ids = {
        mf.drive_account_id
        for mf in files
        if mf.drive_type.lower() == "baidu_netdisk" and mf.drive_account_id
    }
    if not baidu_drive_ids:
        return {}
    drives = (
        await session.scalars(select(DriveAccount).where(DriveAccount.id.in_(baidu_drive_ids)))
    ).all()
    headers_by_drive: dict[str, dict[str, str]] = {}
    for drive in drives:
        if not drive.encrypted_credentials:
            continue
        try:
            creds = cipher.decrypt_json(drive.encrypted_credentials)
        except ValueError:
            continue
        if normalize_baidu_stream_mode(creds.get("stream_mode")) == "redirect":
            headers_by_drive[drive.id] = {"User-Agent": BAIDU_PAN_USER_AGENT}
    return headers_by_drive


def map_user_dto(user: User, server_id: str) -> dict[str, Any]:
    return {
        "Name": user.username,
        "ServerId": server_id,
        "Id": user.id,
        "HasPassword": True,
        "HasConfiguredPassword": True,
        "HasConfiguredEasyPassword": False,
        "EnableAutoLogin": False,
        "LastLoginDate": format_emby_datetime(user.updated_at),
        "LastActivityDate": format_emby_datetime(user.updated_at),
        "Configuration": {
            "PlayDefaultAudioTrack": True,
            "DisplayMissingEpisodes": False,
            "SubtitleMode": "Default",
            "EnableLocalPassword": False,
            "OrderedViews": [],
            "LatestItemsExcludes": [],
            "MyMediaExcludes": [],
            "HidePlayedInLatest": True,
            "RememberAudioSelections": True,
            "RememberSubtitleSelections": True,
        },
        "Policy": {
            "IsAdministrator": bool(user.is_admin),
            "IsHidden": False,
            "IsDisabled": not bool(user.is_active),
            "EnableAllFolders": True,
            "EnabledFolders": [],
            "EnableContentDownloading": True,
            "EnableMediaPlayback": True,
            "EnableAudioPlaybackTranscoding": False,
            "EnableVideoPlaybackTranscoding": False,
            "EnablePlaybackRemuxing": False,
            "EnableRemoteAccess": True,
            "EnableLiveTvAccess": False,
            "EnableLiveTvManagement": False,
            "EnableSharedDeviceControl": False,
            "EnableAllDevices": True,
        },
    }


def map_user_data(
    state: UserPlayState | None,
    item: MediaItem,
    *,
    unplayed_item_count: int | None = None,
    played_override: bool | None = None,
) -> dict[str, Any]:
    pos = int(state.position_ticks) if state is not None else 0
    played = bool(played_override) if played_override is not None else (
        bool(state.played) if state is not None else False
    )
    play_count = int(state.play_count) if state is not None else 0
    is_favorite = bool(state.is_favorite) if state is not None else False
    pct = 100.0 if played else round(played_percentage(pos, item.runtime_ticks), 2)

    data: dict[str, Any] = {
        "PlaybackPositionTicks": pos,
        "PlayCount": play_count,
        "IsFavorite": is_favorite,
        "Played": played,
        "PlayedPercentage": pct,
        "Key": item.id,
    }
    if unplayed_item_count is not None:
        data["UnplayedItemCount"] = max(0, int(unplayed_item_count))
    if state is not None and state.last_played_at is not None:
        data["LastPlayedDate"] = format_emby_datetime(state.last_played_at)
    return data


def map_library_view_dto(
    library: Library,
    server_id: str,
    *,
    child_count: int | None = None,
) -> dict[str, Any]:
    dto: dict[str, Any] = {
        "Name": library.name,
        "ServerId": server_id,
        "Id": library.id,
        "SortName": library.name.lower(),
        "Type": "CollectionFolder",
        "CollectionType": library.collection_type,
        "IsFolder": True,
        "CanDownload": False,
        "LocationType": "FileSystem",
        "PlayAccess": "Full",
        "DateCreated": format_emby_datetime(library.created_at),
        "ImageTags": {},
        "BackdropImageTags": [],
    }
    if child_count is not None:
        dto["ChildCount"] = child_count
    return dto


def map_media_streams(
    item: MediaItem,
    mf: MediaFile,
    *,
    token: str | None = None,
) -> tuple[list[dict[str, Any]], int | None]:
    """Build deterministic MediaStreams: 0=Video, 1=Audio, 2+=external subtitles (id ASC)."""
    width, height = _RESOLUTION_DIMENSIONS.get((mf.resolution or "").lower(), (1920, 1080))
    video_codec = (mf.video_codec or "h264").lower()
    audio_codec = (mf.audio_codec or "aac").lower()
    video_range = mf.hdr_type or "SDR"
    video_label = " ".join(
        p for p in (mf.resolution or "", video_codec.upper(), mf.hdr_type or "") if p
    ).strip()

    streams: list[dict[str, Any]] = [
        {
            "Codec": video_codec,
            "DisplayTitle": video_label or video_codec.upper(),
            "Type": "Video",
            "Index": 0,
            "IsExternal": False,
            "IsDefault": True,
            "IsForced": False,
            "IsInterlaced": False,
            "Width": width,
            "Height": height,
            "VideoRange": video_range,
        },
        {
            "Codec": audio_codec,
            "Language": "und",
            "DisplayTitle": audio_codec.upper(),
            "Type": "Audio",
            "Index": 1,
            "IsExternal": False,
            "IsDefault": True,
            "IsForced": False,
            "Channels": 2,
        },
    ]

    default_sub_index: int | None = None
    sorted_subs = sorted(mf.subtitles, key=lambda s: s.id)
    token_qs = f"?api_key={quote(token, safe='')}" if token else ""
    for offset, sub in enumerate(sorted_subs):
        idx = 2 + offset
        codec = (sub.codec or "srt").lower().lstrip(".")
        if sub.is_default and default_sub_index is None:
            default_sub_index = idx
        streams.append(
            {
                "Codec": codec,
                "Language": sub.language or "und",
                "DisplayTitle": sub.display_title or f"{sub.language} ({codec.upper()})",
                "Title": sub.display_title or sub.file_name,
                "Type": "Subtitle",
                "Index": idx,
                "IsExternal": True,
                "IsDefault": bool(sub.is_default),
                "IsForced": bool(sub.is_forced),
                "IsTextSubtitleStream": True,
                "SupportsExternalStream": True,
                "DeliveryMethod": "External",
                "DeliveryUrl": (
                    f"/emby/Videos/{item.id}/{mf.id}/Subtitles/{idx}/Stream.{codec}{token_qs}"
                ),
            }
        )

    return streams, default_sub_index


def map_media_source(
    item: MediaItem,
    mf: MediaFile,
    *,
    token: str | None = None,
    required_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Map a physical MediaFile to a direct-play-only Emby MediaSourceInfo.

    Never resolves upstream cloud drive URLs at PlaybackInfo time.
    """
    container = _normalize_container(mf.container)
    query_parts = ["Static=true", f"MediaSourceId={quote(mf.id, safe='')}"]
    if token:
        query_parts.append(f"api_key={quote(token, safe='')}")
    stream_url = f"/emby/Videos/{item.id}/stream.{container}?{'&'.join(query_parts)}"

    streams, default_sub_idx = map_media_streams(item, mf, token=token)

    label_parts = [p for p in (mf.resolution, mf.video_codec, mf.hdr_type) if p]
    name = f"{' '.join(label_parts)} · {mf.file_name}" if label_parts else mf.file_name

    source: dict[str, Any] = {
        "Protocol": "Http",
        "Id": mf.id,
        "Path": stream_url,
        "Type": "Default",
        "Container": container,
        "Size": int(mf.file_size or 0),
        "Name": name,
        "IsRemote": True,
        "RunTimeTicks": mf.runtime_ticks if mf.runtime_ticks is not None else item.runtime_ticks,
        "ReadAtNativeFramerate": False,
        "SupportsTranscoding": False,
        "SupportsDirectStream": True,
        "SupportsDirectPlay": True,
        "SupportsProbing": False,
        "IsInfiniteStream": False,
        "RequiresOpening": False,
        "RequiresClosing": False,
        "RequiresLooping": False,
        "CanDownload": True,
        "DirectStreamUrl": stream_url,
        "DefaultAudioStreamIndex": 1,
        "MediaStreams": streams,
        "RequiredHttpHeaders": dict(required_headers) if required_headers else {},
        "Formats": [container],
    }
    if default_sub_idx is not None:
        source["DefaultSubtitleStreamIndex"] = default_sub_idx
    return source


def map_base_item_dto(
    item: MediaItem,
    *,
    server_id: str,
    play_state: UserPlayState | None = None,
    token: str | None = None,
    include_media_sources: bool = True,
    series_map: dict[str, MediaItem] | None = None,
    season_map: dict[str, MediaItem] | None = None,
    unplayed_item_count: int | None = None,
    child_count: int | None = None,
    played_override: bool | None = None,
    required_headers_by_drive: dict[str, dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Map a MediaItem ORM object to an Emby BaseItemDto dict."""
    is_folder = item.item_type in {"Series", "Season"}
    is_video = item.item_type in {"Movie", "Episode"}
    tag = item.image_tag or item.id[:12]

    dto: dict[str, Any] = {
        "Name": item.title,
        "ServerId": server_id,
        "Id": item.id,
        "SortName": item.sort_title or item.title.lower(),
        "Type": item.item_type,
        "IsFolder": is_folder,
        "CanDownload": is_video,
        "LocationType": "FileSystem",
        "PlayAccess": "Full",
        "DateCreated": format_emby_datetime(item.date_added),
        "Genres": _parse_json_str_list(item.genres_json),
        "ImageTags": {"Primary": tag},
        "PrimaryImageTag": tag,
        "BackdropImageTags": [tag] if item.item_type in {"Movie", "Series"} else [],
        "ParentId": item.parent_id or item.library_id,
        "UserData": map_user_data(
            play_state,
            item,
            unplayed_item_count=unplayed_item_count,
            played_override=played_override,
        ),
    }

    if is_video:
        dto["MediaType"] = "Video"
    if item.original_title:
        dto["OriginalTitle"] = item.original_title
    if item.overview:
        dto["Overview"] = item.overview
    if item.year is not None:
        dto["ProductionYear"] = item.year
    if item.premiere_date is not None:
        dto["PremiereDate"] = format_emby_datetime(item.premiere_date)
    elif item.year is not None and item.item_type in {"Movie", "Series"}:
        dto["PremiereDate"] = f"{item.year:04d}-01-01T00:00:00Z"
    if item.runtime_ticks is not None:
        dto["RunTimeTicks"] = int(item.runtime_ticks)
    if item.community_rating is not None:
        dto["CommunityRating"] = float(item.community_rating)
    if item.official_rating:
        dto["OfficialRating"] = item.official_rating

    people = _parse_people_list(item.people_json, limit=15)
    if people:
        dto["People"] = people

    provider_ids: dict[str, str] = {}
    if item.tmdb_id is not None:
        provider_ids["Tmdb"] = str(item.tmdb_id)
    if item.imdb_id:
        provider_ids["Imdb"] = item.imdb_id
    if provider_ids:
        dto["ProviderIds"] = provider_ids

    if child_count is not None:
        dto["ChildCount"] = child_count
        if item.item_type == "Series":
            dto["RecursiveItemCount"] = child_count

    if item.item_type == "Season":
        if item.series_id:
            dto["SeriesId"] = item.series_id
            parent_series = series_map.get(item.series_id) if series_map else None
            if parent_series is not None:
                series_tag = parent_series.image_tag or parent_series.id[:12]
                dto["SeriesName"] = parent_series.title
                dto["SeriesPrimaryImageTag"] = series_tag
                dto["ParentBackdropItemId"] = parent_series.id
                dto["ParentBackdropImageTags"] = [series_tag]
        if item.season_number is not None:
            dto["IndexNumber"] = item.season_number

    elif item.item_type == "Episode":
        if item.series_id:
            dto["SeriesId"] = item.series_id
            parent_series = series_map.get(item.series_id) if series_map else None
            if parent_series is not None:
                series_tag = parent_series.image_tag or parent_series.id[:12]
                dto["SeriesName"] = parent_series.title
                dto["SeriesPrimaryImageTag"] = series_tag
                dto["ParentBackdropItemId"] = parent_series.id
                dto["ParentBackdropImageTags"] = [series_tag]
        if item.parent_id:
            dto["SeasonId"] = item.parent_id
            parent_season = season_map.get(item.parent_id) if season_map else None
            if parent_season is not None:
                dto["SeasonName"] = parent_season.title
        if item.episode_number is not None:
            dto["IndexNumber"] = item.episode_number
        if item.season_number is not None:
            dto["ParentIndexNumber"] = item.season_number

    if is_video and include_media_sources:
        available_files = _sorted_available_files(item)
        if available_files:
            dto["Container"] = _normalize_container(available_files[0].container)
            dto["HasSubtitles"] = any(bool(mf.subtitles) for mf in available_files)
            dto["MediaSources"] = [
                map_media_source(
                    item,
                    mf,
                    token=token,
                    required_headers=(
                        required_headers_by_drive.get(mf.drive_account_id)
                        if required_headers_by_drive
                        else None
                    ),
                )
                for mf in available_files
            ]
        else:
            dto["MediaSources"] = []

    return dto
