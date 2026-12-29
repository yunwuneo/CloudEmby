"""Rate-limited library mount scanner with unlocked network I/O and short DB transactions."""

from __future__ import annotations

import asyncio
import logging
import posixpath
from collections import defaultdict, deque
from dataclasses import dataclass

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby.core.security import CredentialCipher
from cloudemby.core.text import normalize_drive_path, parent_drive_path, sha256_hex
from cloudemby.db.base import utcnow
from cloudemby.db.models.drive import DriveAccount, DriveDirectory
from cloudemby.db.models.library import Library, LibraryMount
from cloudemby.db.models.media import MediaFile, MediaItem, MediaSubtitle
from cloudemby.db.models.scan import ScanTask
from cloudemby.providers.base import CloudDriveProvider, DriveDirRef, DriveEntry
from cloudemby.providers.factory import create_provider
from cloudemby.scanner.parser import (
    is_subtitle_file,
    is_video_file,
    match_subtitles_to_video,
    parse_media_path,
    parse_subtitle_name,
)

logger = logging.getLogger(__name__)

MAX_SCAN_DEPTH = 20
MAX_SCAN_DIRS = 10_000


@dataclass(slots=True, frozen=True)
class ScanResult:
    """Summary of a completed scan task."""

    task_id: str
    library_mount_id: str
    status: str
    scanned_dirs: int
    added_files: int
    updated_files: int
    unavailable_files: int
    error_message: str | None = None


@dataclass(slots=True)
class _CollectedMountSnapshot:
    dirs: list[DriveEntry]
    videos: list[DriveEntry]
    subtitles_by_dir: dict[str, list[DriveEntry]]


class ScannerService:
    """Orchestrates safe, non-blocking scans of cloud drive library mounts."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        cipher: CredentialCipher,
        *,
        mock_stream_url: str | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._cipher = cipher
        self._mock_stream_url = mock_stream_url
        self._mount_locks: dict[str, asyncio.Lock] = {}
        self._reserved_mounts: set[str] = set()

    def _get_mount_lock(self, mount_id: str) -> asyncio.Lock:
        lock = self._mount_locks.get(mount_id)
        if lock is None:
            lock = asyncio.Lock()
            self._mount_locks[mount_id] = lock
        return lock

    def try_reserve_mount(self, library_mount_id: str) -> bool:
        """Atomically reserve a mount before creating a ScanTask (prevents TOCTOU races)."""
        lock = self._mount_locks.get(library_mount_id)
        if library_mount_id in self._reserved_mounts or (lock is not None and lock.locked()):
            return False
        self._reserved_mounts.add(library_mount_id)
        return True

    def release_mount_reservation(self, library_mount_id: str) -> None:
        """Release a mount reservation if spawning failed before scan_mount started."""
        self._reserved_mounts.discard(library_mount_id)

    async def mark_task_failed(self, task_id: str, error_message: str) -> None:
        """Best-effort update of a ScanTask to failed state."""
        async with self._session_factory() as session:
            task = await session.get(ScanTask, task_id)
            if task is not None and task.status in {"pending", "running"}:
                task.status = "failed"
                task.error_message = error_message[:1000]
                task.finished_at = utcnow()
                await session.commit()

    async def recover_stale_scan_tasks(self) -> int:
        """Mark leftover pending/running scan tasks as failed on service startup."""
        async with self._session_factory() as session:
            result = await session.execute(
                update(ScanTask)
                .where(ScanTask.status.in_(("pending", "running")))
                .values(
                    status="failed",
                    error_message="Interrupted by server restart",
                    finished_at=utcnow(),
                )
            )
            await session.commit()
            return result.rowcount or 0

    async def scan_mount(
        self,
        library_mount_id: str,
        *,
        existing_task_id: str | None = None,
        _reserved: bool = False,
    ) -> ScanResult:
        """Scan a single LibraryMount with atomic reservation and mutual exclusion."""
        lock = self._get_mount_lock(library_mount_id)
        if not _reserved and not self.try_reserve_mount(library_mount_id):
            raise RuntimeError(f"Mount {library_mount_id} is already being scanned")

        try:
            async with lock:
                return await self._scan_mount_locked(
                    library_mount_id,
                    existing_task_id=existing_task_id,
                )
        finally:
            self._reserved_mounts.discard(library_mount_id)

    def is_mount_scanning(self, library_mount_id: str) -> bool:
        """Return True if the specified mount is reserved or currently holds the scan lock."""
        lock = self._mount_locks.get(library_mount_id)
        return library_mount_id in self._reserved_mounts or (lock is not None and lock.locked())

    async def _scan_mount_locked(
        self,
        library_mount_id: str,
        *,
        existing_task_id: str | None = None,
    ) -> ScanResult:
        task_id: str | None = existing_task_id
        # Phase 1: short DB read to load mount, library, account & create ScanTask
        try:
            async with self._session_factory() as session:
                mount = await session.get(LibraryMount, library_mount_id)
                if mount is None:
                    raise ValueError(f"LibraryMount not found: {library_mount_id}")
                library = await session.get(Library, mount.library_id)
                account = await session.get(DriveAccount, mount.drive_account_id)
                if library is None or account is None:
                    raise ValueError("Associated library or drive account is missing")
                if not account.is_enabled:
                    raise ValueError(f"Drive account {account.name!r} is disabled")

                task: ScanTask | None = None
                if existing_task_id:
                    task = await session.get(ScanTask, existing_task_id)
                if task is None:
                    task = ScanTask(
                        library_mount_id=mount.id,
                        status="running",
                        started_at=utcnow(),
                    )
                    session.add(task)
                else:
                    task.status = "running"
                    task.started_at = utcnow()
                    task.error_message = None
                await session.commit()
                task_id = task.id
                root_ext_id = mount.root_external_id
                root_path = normalize_drive_path(mount.root_path)
                collection_type = library.collection_type
                library_id = library.id
                account_id = account.id
                provider_type = account.provider_type

                async def _persist_creds(updated: dict[str, object]) -> None:
                    async with self._session_factory() as cred_session:
                        acc = await cred_session.get(DriveAccount, account_id)
                        if acc is not None:
                            acc.encrypted_credentials = self._cipher.encrypt_json(updated)
                            await cred_session.commit()

                provider = create_provider(
                    account,
                    self._cipher,
                    mock_stream_url=self._mock_stream_url,
                    on_credentials_updated=_persist_creds,
                )
        except BaseException as exc:
            if task_id:
                msg = "Scan cancelled" if isinstance(exc, asyncio.CancelledError) else str(exc)
                try:
                    await asyncio.shield(self.mark_task_failed(task_id, msg))
                except BaseException:
                    logger.warning(
                        "Failed to mark scan task %s failed during init abort", task_id
                    )
            raise

        # Phase 2: unlocked remote traversal
        try:
            try:
                snapshot = await self._crawl_remote(provider, root_ext_id, root_path)
            finally:
                await provider.aclose()
        except asyncio.CancelledError:
            if task_id:
                try:
                    await asyncio.shield(self.mark_task_failed(task_id, "Scan cancelled"))
                except BaseException:
                    logger.warning(
                        "Failed to mark scan task %s failed after cancellation", task_id
                    )
            raise
        except BaseException as exc:
            logger.exception("Scan failed during remote traversal for mount %s", library_mount_id)
            if task_id:
                try:
                    await self.mark_task_failed(task_id, str(exc))
                except Exception:
                    logger.warning("Failed to mark scan task %s failed", task_id, exc_info=True)
            if not isinstance(exc, Exception):
                raise
            return ScanResult(
                task_id=task_id or "",
                library_mount_id=library_mount_id,
                status="failed",
                scanned_dirs=0,
                added_files=0,
                updated_files=0,
                unavailable_files=0,
                error_message=str(exc),
            )

        # Phase 3: short DB write transaction for batch upsert + soft-unavailability
        try:
            added, updated, unavailable = await self._persist_snapshot(
                library_id=library_id,
                library_mount_id=library_mount_id,
                drive_account_id=account_id,
                drive_type=provider_type,
                collection_type=collection_type,
                mount_root=root_path,
                snapshot=snapshot,
            )
            async with self._session_factory() as session:
                mount = await session.get(LibraryMount, library_mount_id)
                if mount is not None:
                    mount.last_scanned_at = utcnow()
                task = await session.get(ScanTask, task_id)
                if task is not None:
                    task.status = "succeeded"
                    task.scanned_dirs = len(snapshot.dirs)
                    task.added_files = added
                    task.updated_files = updated
                    task.unavailable_files = unavailable
                    task.finished_at = utcnow()
                await session.commit()
            return ScanResult(
                task_id=task_id or "",
                library_mount_id=library_mount_id,
                status="succeeded",
                scanned_dirs=len(snapshot.dirs),
                added_files=added,
                updated_files=updated,
                unavailable_files=unavailable,
            )
        except asyncio.CancelledError:
            if task_id:
                try:
                    await asyncio.shield(self.mark_task_failed(task_id, "Scan cancelled"))
                except BaseException:
                    logger.warning(
                        "Failed to mark scan task %s failed after cancellation", task_id
                    )
            raise
        except BaseException as exc:
            logger.exception("Scan failed during DB persistence for mount %s", library_mount_id)
            if task_id:
                try:
                    await self.mark_task_failed(task_id, str(exc))
                except Exception:
                    logger.warning("Failed to mark scan task %s failed", task_id, exc_info=True)
            if not isinstance(exc, Exception):
                raise
            return ScanResult(
                task_id=task_id or "",
                library_mount_id=library_mount_id,
                status="failed",
                scanned_dirs=len(snapshot.dirs),
                added_files=0,
                updated_files=0,
                unavailable_files=0,
                error_message=str(exc),
            )

    async def _crawl_remote(
        self,
        provider: CloudDriveProvider,
        root_external_id: str,
        root_path: str,
    ) -> _CollectedMountSnapshot:
        """Breadth-first traversal with depth, dir-count, root-prefix, and cycle guards."""
        norm_root = normalize_drive_path(root_path)
        root_ref = DriveDirRef(external_id=root_external_id or norm_root, path=norm_root)
        queue: deque[tuple[DriveDirRef, int]] = deque([(root_ref, 0)])
        visited_paths: set[str] = set()
        visited_dir_ids: set[str] = set()
        queued_dir_ids: set[str] = (
            {root_ref.external_id} if root_ref.external_id != norm_root else set()
        )

        collected_dirs: list[DriveEntry] = [
            DriveEntry(
                external_id=root_ref.external_id,
                path=norm_root,
                name=posixpath.basename(norm_root) or "/",
                is_dir=True,
                size=0,
            )
        ]
        collected_videos: list[DriveEntry] = []
        subtitles_by_dir: dict[str, list[DriveEntry]] = defaultdict(list)

        while queue:
            current, depth = queue.popleft()
            norm_curr = normalize_drive_path(current.path)
            if norm_curr in visited_paths:
                continue
            if current.external_id != norm_curr and current.external_id in visited_dir_ids:
                logger.warning(
                    "Skipping cyclic directory reference id=%s path=%s",
                    current.external_id,
                    norm_curr,
                )
                continue
            if depth > MAX_SCAN_DEPTH:
                logger.warning(
                    "Skipping directory exceeding MAX_SCAN_DEPTH (%d): %s",
                    MAX_SCAN_DEPTH,
                    norm_curr,
                )
                continue
            if len(visited_paths) >= MAX_SCAN_DIRS:
                logger.warning(
                    "Reached MAX_SCAN_DIRS (%d); stopping traversal at %s",
                    MAX_SCAN_DIRS,
                    norm_curr,
                )
                break

            visited_paths.add(norm_curr)
            if current.external_id != norm_curr:
                visited_dir_ids.add(current.external_id)

            entries = await provider.list_directory(DriveDirRef(current.external_id, norm_curr))
            for entry in entries:
                entry_path = normalize_drive_path(entry.path)
                if norm_root != "/" and not entry_path.startswith(norm_root + "/"):
                    logger.warning(
                        "Skipping entry outside mount root (%s): %s",
                        norm_root,
                        entry_path,
                    )
                    continue

                if entry.is_dir:
                    if entry_path in visited_paths:
                        continue
                    if entry.external_id != entry_path and (
                        entry.external_id in visited_dir_ids or entry.external_id in queued_dir_ids
                    ):
                        logger.warning(
                            "Skipping cyclic child directory id=%s path=%s",
                            entry.external_id,
                            entry_path,
                        )
                        continue
                    if depth + 1 > MAX_SCAN_DEPTH:
                        logger.warning(
                            "Skipping directory exceeding MAX_SCAN_DEPTH (%d): %s",
                            MAX_SCAN_DEPTH,
                            entry_path,
                        )
                        continue
                    if len(collected_dirs) >= MAX_SCAN_DIRS:
                        logger.warning(
                            "Reached MAX_SCAN_DIRS (%d); skipping directory %s",
                            MAX_SCAN_DIRS,
                            entry_path,
                        )
                        continue
                    if entry.external_id != entry_path:
                        queued_dir_ids.add(entry.external_id)
                    collected_dirs.append(
                        DriveEntry(
                            external_id=entry.external_id,
                            path=entry_path,
                            name=entry.name,
                            is_dir=True,
                            size=0,
                            modified_at=entry.modified_at,
                        )
                    )
                    queue.append(
                        (DriveDirRef(external_id=entry.external_id, path=entry_path), depth + 1)
                    )
                elif is_video_file(entry.name):
                    collected_videos.append(entry)
                elif is_subtitle_file(entry.name):
                    dir_path = parent_drive_path(entry_path)
                    subtitles_by_dir[dir_path].append(entry)

        return _CollectedMountSnapshot(
            dirs=collected_dirs,
            videos=collected_videos,
            subtitles_by_dir=dict(subtitles_by_dir),
        )

    async def _persist_snapshot(
        self,
        *,
        library_id: str,
        library_mount_id: str,
        drive_account_id: str,
        drive_type: str,
        collection_type: str,
        mount_root: str,
        snapshot: _CollectedMountSnapshot,
    ) -> tuple[int, int, int]:
        now = utcnow()
        added_count = 0
        updated_count = 0
        unavailable_count = 0

        async with self._session_factory() as session:
            # 1. Preload & deduplicate tracked directories (avoids N+1 & IntegrityError)
            existing_dir_rows = (
                await session.scalars(
                    select(DriveDirectory).where(
                        DriveDirectory.drive_account_id == drive_account_id
                    )
                )
            ).all()
            dir_by_hash: dict[str, DriveDirectory] = {
                row.external_dir_id_hash: row for row in existing_dir_rows
            }
            seen_dir_hashes: set[str] = set()
            for d in snapshot.dirs:
                dir_hash = sha256_hex(d.external_id)
                if dir_hash in seen_dir_hashes:
                    continue
                seen_dir_hashes.add(dir_hash)
                norm_dir_path = normalize_drive_path(d.path)
                existing_dir = dir_by_hash.get(dir_hash)
                if existing_dir is None:
                    new_dir = DriveDirectory(
                        drive_account_id=drive_account_id,
                        library_mount_id=library_mount_id,
                        external_dir_id=d.external_id,
                        external_dir_id_hash=dir_hash,
                        dir_path=norm_dir_path,
                        remote_mtime=d.modified_at,
                        last_scanned_at=now,
                    )
                    session.add(new_dir)
                    dir_by_hash[dir_hash] = new_dir
                else:
                    existing_dir.library_mount_id = library_mount_id
                    existing_dir.dir_path = norm_dir_path
                    existing_dir.remote_mtime = d.modified_at
                    existing_dir.last_scanned_at = now

            # 2. Preload existing MediaItems for this library into lookup cache
            existing_items = (
                await session.scalars(
                    select(MediaItem).where(MediaItem.library_id == library_id)
                )
            ).all()
            item_by_key: dict[tuple[str, str], MediaItem] = {
                (item.item_type, item.match_key): item for item in existing_items
            }
            season_by_series_num: dict[tuple[str, int], MediaItem] = {
                (item.series_id, item.season_number): item
                for item in existing_items
                if item.item_type == "Season"
                and item.series_id is not None
                and item.season_number is not None
            }
            episode_by_series_se: dict[tuple[str, int, int], MediaItem] = {
                (item.series_id, item.season_number, item.episode_number): item
                for item in existing_items
                if item.item_type == "Episode"
                and item.series_id is not None
                and item.season_number is not None
                and item.episode_number is not None
            }

            async def _get_or_create_movie(
                *,
                match_key: str,
                title: str,
                year: int | None,
            ) -> MediaItem:
                key = ("Movie", match_key)
                item = item_by_key.get(key)
                if item is None:
                    item = MediaItem(
                        library_id=library_id,
                        item_type="Movie",
                        match_key=match_key,
                        match_source="filename",
                        is_available=True,
                        title=title,
                        sort_title=title.lower(),
                        year=year,
                        runtime_source="none",
                        date_added=now,
                    )
                    session.add(item)
                    await session.flush()
                    item_by_key[key] = item
                else:
                    item.is_available = True
                return item

            async def _get_or_create_episode(
                *,
                series_match_key: str,
                series_title: str,
                series_year: int | None,
                season_num: int,
                episode_num: int,
                episode_title: str,
            ) -> MediaItem:
                # Series
                s_key = ("Series", series_match_key)
                series = item_by_key.get(s_key)
                if series is None:
                    series = MediaItem(
                        library_id=library_id,
                        item_type="Series",
                        match_key=series_match_key,
                        match_source="filename",
                        is_available=True,
                        title=series_title,
                        sort_title=series_title.lower(),
                        year=series_year,
                        runtime_source="none",
                        date_added=now,
                    )
                    session.add(series)
                    await session.flush()
                    item_by_key[s_key] = series
                else:
                    series.is_available = True

                # Season
                season_key = (series.id, season_num)
                season = season_by_series_num.get(season_key)
                if season is None:
                    season_mk = f"season:{series.id}:{season_num}"
                    season = MediaItem(
                        library_id=library_id,
                        item_type="Season",
                        match_key=season_mk,
                        match_source="filename",
                        is_available=True,
                        parent_id=series.id,
                        series_id=series.id,
                        title=f"第 {season_num} 季",
                        sort_title=f"{season_num:04d}",
                        season_number=season_num,
                        runtime_source="none",
                        date_added=now,
                    )
                    session.add(season)
                    await session.flush()
                    item_by_key[("Season", season_mk)] = season
                    season_by_series_num[season_key] = season
                else:
                    season.is_available = True

                # Episode
                ep_key = (series.id, season_num, episode_num)
                ep = episode_by_series_se.get(ep_key)
                if ep is None:
                    ep_mk = f"episode:{series.id}:s{season_num:02d}e{episode_num:02d}"
                    ep = MediaItem(
                        library_id=library_id,
                        item_type="Episode",
                        match_key=ep_mk,
                        match_source="filename",
                        is_available=True,
                        parent_id=season.id,
                        series_id=series.id,
                        title=episode_title,
                        sort_title=f"{season_num:04d}{episode_num:04d}",
                        season_number=season_num,
                        episode_number=episode_num,
                        runtime_source="none",
                        date_added=now,
                    )
                    session.add(ep)
                    await session.flush()
                    item_by_key[("Episode", ep_mk)] = ep
                    episode_by_series_se[ep_key] = ep
                else:
                    ep.is_available = True
                return ep

            # 3. Upsert MediaFiles & synchronize external subtitles
            seen_hashes: set[str] = set()
            affected_lib_ids: set[str] = {library_id}
            existing_files = (
                await session.scalars(
                    select(MediaFile).where(MediaFile.drive_account_id == drive_account_id)
                )
            ).all()
            file_by_hash: dict[str, MediaFile] = {
                mf.external_file_id_hash: mf for mf in existing_files
            }
            existing_subs_by_file: dict[str, dict[str, MediaSubtitle]] = defaultdict(dict)
            if existing_files:
                file_ids = [mf.id for mf in existing_files]
                sub_rows = (
                    await session.scalars(
                        select(MediaSubtitle).where(
                            MediaSubtitle.drive_account_id == drive_account_id,
                            MediaSubtitle.media_file_id.in_(file_ids),
                        )
                    )
                ).all()
                for s in sub_rows:
                    existing_subs_by_file[s.media_file_id][s.external_file_id_hash] = s

            for video in snapshot.videos:
                norm_path = normalize_drive_path(video.path)
                dir_path = parent_drive_path(norm_path)
                ext_hash = sha256_hex(video.external_id)
                seen_hashes.add(ext_hash)

                parsed = parse_media_path(
                    norm_path,
                    collection_type=collection_type,
                    mount_root=mount_root,
                )
                if parsed.item_type == "Episode":
                    item = await _get_or_create_episode(
                        series_match_key=parsed.match_key,
                        series_title=parsed.series_title or parsed.title,
                        series_year=parsed.series_year,
                        season_num=parsed.season or 1,
                        episode_num=parsed.episode or 1,
                        episode_title=parsed.title,
                    )
                else:
                    item = await _get_or_create_movie(
                        match_key=parsed.match_key,
                        title=parsed.title,
                        year=parsed.year,
                    )

                mf = file_by_hash.get(ext_hash)
                if mf is None:
                    mf = MediaFile(
                        media_item_id=item.id,
                        drive_account_id=drive_account_id,
                        library_mount_id=library_mount_id,
                        drive_type=drive_type,
                        external_file_id=video.external_id,
                        external_file_id_hash=ext_hash,
                        pick_code=video.pick_code,
                        file_name=video.name,
                        file_path=norm_path,
                        parent_dir_path=dir_path,
                        file_size=video.size,
                        container=parsed.container,
                        resolution=parsed.resolution,
                        video_codec=parsed.video_codec,
                        audio_codec=parsed.audio_codec,
                        hdr_type=parsed.hdr_type,
                        scrape_status="parsed",
                        remote_mtime=video.modified_at,
                        is_available=True,
                    )
                    session.add(mf)
                    await session.flush()
                    file_by_hash[ext_hash] = mf
                    added_count += 1
                else:
                    mf.library_mount_id = library_mount_id
                    if mf.media_item_id is None:
                        mf.media_item_id = item.id
                    elif mf.media_item_id != item.id:
                        old_item = await session.get(MediaItem, mf.media_item_id)
                        if old_item is None or old_item.library_id != library_id:
                            if old_item is not None:
                                affected_lib_ids.add(old_item.library_id)
                            mf.media_item_id = item.id
                    mf.pick_code = video.pick_code
                    mf.file_name = video.name
                    mf.file_path = norm_path
                    mf.parent_dir_path = dir_path
                    mf.file_size = video.size
                    mf.container = parsed.container
                    mf.resolution = parsed.resolution
                    mf.video_codec = parsed.video_codec
                    mf.audio_codec = parsed.audio_codec
                    mf.hdr_type = parsed.hdr_type
                    mf.remote_mtime = video.modified_at
                    mf.is_available = True
                    updated_count += 1

                # Pair & synchronize sidecar subtitles in same directory (including deletions)
                dir_subs = snapshot.subtitles_by_dir.get(dir_path, [])
                sub_map = {s.name: s for s in dir_subs}
                matched_names = (
                    match_subtitles_to_video(video.name, list(sub_map.keys())) if dir_subs else []
                )
                existing_sub_map = existing_subs_by_file[mf.id]
                matched_hashes: set[str] = set()

                for sub_name in matched_names:
                    sub_entry = sub_map[sub_name]
                    sub_hash = sha256_hex(sub_entry.external_id)
                    if sub_hash in matched_hashes:
                        continue
                    matched_hashes.add(sub_hash)
                    sub_info = parse_subtitle_name(sub_name)
                    existing_sub = existing_sub_map.get(sub_hash)
                    if existing_sub is None:
                        new_sub = MediaSubtitle(
                            media_file_id=mf.id,
                            drive_account_id=drive_account_id,
                            external_file_id=sub_entry.external_id,
                            external_file_id_hash=sub_hash,
                            pick_code=sub_entry.pick_code,
                            file_name=sub_entry.name,
                            codec=sub_info.codec,
                            language=sub_info.language,
                            display_title=sub_info.display_title,
                            is_default=sub_info.is_default,
                            is_forced=sub_info.is_forced,
                        )
                        session.add(new_sub)
                        existing_sub_map[sub_hash] = new_sub
                    else:
                        existing_sub.external_file_id = sub_entry.external_id
                        existing_sub.pick_code = sub_entry.pick_code
                        existing_sub.file_name = sub_entry.name
                        existing_sub.codec = sub_info.codec
                        existing_sub.language = sub_info.language
                        existing_sub.display_title = sub_info.display_title
                        existing_sub.is_default = sub_info.is_default
                        existing_sub.is_forced = sub_info.is_forced

                stale_sub_hashes = [h for h in existing_sub_map if h not in matched_hashes]
                if stale_sub_hashes:
                    stale_ids = [existing_sub_map[h].id for h in stale_sub_hashes]
                    await session.execute(
                        delete(MediaSubtitle).where(MediaSubtitle.id.in_(stale_ids))
                    )
                    for h in stale_sub_hashes:
                        existing_sub_map.pop(h, None)

            # 4. Soft-mark disappeared files in this mount as unavailable (NEVER delete progress)
            for mf in existing_files:
                if (
                    mf.library_mount_id == library_mount_id
                    and mf.external_file_id_hash not in seen_hashes
                    and mf.is_available
                ):
                    mf.is_available = False
                    unavailable_count += 1

            await session.flush()

            # 5. Refresh parent MediaItem.is_available bottom-up
            avail_item_ids = set(
                (
                    await session.scalars(
                        select(MediaFile.media_item_id).where(
                            MediaFile.is_available.is_(True),
                            MediaFile.media_item_id.is_not(None),
                        )
                    )
                ).all()
            )
            lib_items = (
                await session.scalars(
                    select(MediaItem).where(MediaItem.library_id.in_(affected_lib_ids))
                )
            ).all()
            for item in lib_items:
                if item.item_type in {"Movie", "Episode"}:
                    item.is_available = item.id in avail_item_ids

            avail_season_ids = {
                item.parent_id
                for item in lib_items
                if item.item_type == "Episode" and item.is_available and item.parent_id
            }
            avail_series_ids = {
                item.series_id
                for item in lib_items
                if item.item_type == "Episode" and item.is_available and item.series_id
            }
            for item in lib_items:
                if item.item_type == "Season":
                    item.is_available = item.id in avail_season_ids
                elif item.item_type == "Series":
                    item.is_available = item.id in avail_series_ids

            await session.commit()

        return added_count, updated_count, unavailable_count
