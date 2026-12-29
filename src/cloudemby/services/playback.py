"""Playback source resolution, UA-forwarded 302 redirect caching, and Singleflight."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby.core.cache import AsyncSingleflight, BoundedTTLCache
from cloudemby.core.security import CredentialCipher, redact_url
from cloudemby.core.text import sanitize_user_agent, validate_http_url
from cloudemby.db.models.drive import DriveAccount
from cloudemby.db.models.media import MediaFile
from cloudemby.db.models.play_state import UserPlayState
from cloudemby.providers.base import DriveError, DriveFileRef
from cloudemby.providers.factory import DriveAccountSnapshot, create_provider

logger = logging.getLogger(__name__)

_RESOLUTION_RANK: dict[str, int] = {
    "2160p": 400,
    "4k": 400,
    "1440p": 300,
    "1080p": 200,
    "720p": 100,
    "480p": 50,
}


@dataclass(slots=True, frozen=True)
class ResolvedStream:
    """Resolved 302 direct playback link and metadata."""

    url: str
    media_source_id: str
    drive_account_id: str
    cache_hit: bool
    container: str | None


def _source_sort_key(mf: MediaFile) -> tuple[int, str]:
    res_key = (mf.resolution or "").lower()
    rank = _RESOLUTION_RANK.get(res_key, 0)
    # Higher resolution first, tie-break deterministically by id
    return (-rank, mf.id)


class PlaybackService:
    """Resolves valid MediaSources and caches UA-scoped 302 direct URLs safely."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        cipher: CredentialCipher,
        *,
        redirect_cache_ttl: int = 1200,
        cache_max_entries: int = 4096,
        mock_stream_url: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._cipher = cipher
        self._default_ttl = float(redirect_cache_ttl)
        self._mock_stream_url = mock_stream_url
        self._cache: BoundedTTLCache[tuple[str, str, str], str] = BoundedTTLCache(
            maxsize=cache_max_entries,
            default_ttl=self._default_ttl,
        )
        self._singleflight = AsyncSingleflight()

    async def select_media_file(
        self,
        session: AsyncSession,
        *,
        item_id: str,
        user_id: str | None = None,
        media_source_id: str | None = None,
    ) -> MediaFile:
        """Select and strictly validate an available MediaFile belonging to `item_id`."""
        if media_source_id:
            mf = await session.scalar(
                select(MediaFile).where(
                    MediaFile.id == media_source_id,
                    MediaFile.media_item_id == item_id,
                    MediaFile.is_available.is_(True),
                )
            )
            if mf is None:
                raise LookupError(
                    f"MediaSource {media_source_id!r} is unavailable "
                    f"or does not belong to {item_id!r}"
                )
            return mf

        candidates = list(
            (
                await session.scalars(
                    select(MediaFile).where(
                        MediaFile.media_item_id == item_id,
                        MediaFile.is_available.is_(True),
                    )
                )
            ).all()
        )
        if not candidates:
            raise LookupError(f"No available media source found for item {item_id!r}")

        if user_id:
            play_state = await session.scalar(
                select(UserPlayState).where(
                    UserPlayState.user_id == user_id,
                    UserPlayState.media_item_id == item_id,
                )
            )
            if play_state and play_state.last_media_source_id:
                for mf in candidates:
                    if mf.id == play_state.last_media_source_id:
                        return mf

        candidates.sort(key=_source_sort_key)
        return candidates[0]

    async def resolve_direct_url(
        self,
        *,
        item_id: str,
        user_id: str | None = None,
        media_source_id: str | None = None,
        user_agent: str | None = None,
    ) -> ResolvedStream:
        """Resolve a 302 direct playback URL with UA passthrough, LRU+TTL cache & Singleflight."""
        sanitized_ua = sanitize_user_agent(user_agent)

        # Short read transaction (closed before any upstream HTTP call)
        async with self._session_factory() as session:
            mf = await self.select_media_file(
                session,
                item_id=item_id,
                user_id=user_id,
                media_source_id=media_source_id,
            )
            account = await session.get(DriveAccount, mf.drive_account_id)
            if account is None or not account.is_enabled:
                raise DriveError("Associated drive account is missing or disabled", status_code=503)

            file_ref = DriveFileRef(
                external_id=mf.external_file_id,
                path=mf.file_path,
                pick_code=mf.pick_code,
            )
            account_id = account.id
            ext_hash = mf.external_file_id_hash
            source_id = mf.id
            container = mf.container

            cache_key = (account_id, ext_hash, sanitized_ua)
            cached = self._cache.get(cache_key)
            if cached is not None:
                logger.debug(
                    "302 cache HIT item=%s source=%s url=%s",
                    item_id,
                    source_id,
                    redact_url(cached),
                )
                return ResolvedStream(
                    url=cached,
                    media_source_id=source_id,
                    drive_account_id=account_id,
                    cache_hit=True,
                    container=container,
                )

            account_snapshot = DriveAccountSnapshot.from_account(account)

        async def _persist_creds(updated: dict[str, Any]) -> None:
            async with self._session_factory() as cred_session:
                acc = await cred_session.get(DriveAccount, account_id)
                if acc is not None:
                    acc.encrypted_credentials = self._cipher.encrypt_json(updated)
                    await cred_session.commit()

        async def _fetch_upstream() -> str:
            provider = create_provider(
                account_snapshot,
                self._cipher,
                mock_stream_url=self._mock_stream_url,
                on_credentials_updated=_persist_creds,
            )
            try:
                result = await provider.get_direct_url(file_ref, user_agent=sanitized_ua)
            finally:
                await provider.aclose()

            if account_snapshot.provider_type.lower() == "mock" and result.url.startswith(
                "/mock-media/"
            ):
                validated_url = result.url
            else:
                try:
                    validated_url = validate_http_url(result.url)
                except ValueError as exc:
                    raise DriveError(
                        "Drive adapter returned an invalid direct playback URL"
                    ) from exc

            if result.expires_in_seconds is not None:
                effective_ttl = min(self._default_ttl, float(result.expires_in_seconds) - 60.0)
            else:
                effective_ttl = self._default_ttl

            if effective_ttl > 0:
                self._cache.set(cache_key, validated_url, ttl=effective_ttl)

            logger.debug(
                "302 cache MISS item=%s source=%s ttl=%.0fs url=%s",
                item_id,
                source_id,
                max(0.0, effective_ttl),
                redact_url(validated_url),
            )
            return validated_url

        url = await self._singleflight.do(cache_key, _fetch_upstream, timeout=30.0)

        return ResolvedStream(
            url=url,
            media_source_id=source_id,
            drive_account_id=account_id,
            cache_hit=False,
            container=container,
        )

    def cache_stats(self) -> dict[str, Any]:
        """Return redirect cache metrics and in-flight coalescing count."""
        stats = self._cache.stats()
        stats["inflight"] = self._singleflight.inflight_count
        return stats

    def invalidate_drive_account(self, drive_account_id: str) -> int:
        """Invalidate all cached 302 direct links belonging to a drive account."""
        return self._cache.invalidate_prefix(drive_account_id)

    def clear_cache(self) -> None:
        """Clear all cached 302 direct links."""
        self._cache.clear()

    def update_runtime_config(
        self,
        *,
        redirect_cache_ttl: int | None = None,
        mock_stream_url: str | None = None,
    ) -> None:
        """Refresh TTL and default mock stream URL without recreating the service."""
        if redirect_cache_ttl is not None:
            ttl = float(redirect_cache_ttl)
            self._default_ttl = ttl
            self._cache.set_default_ttl(ttl)
        if mock_stream_url is not None:
            self._mock_stream_url = mock_stream_url
