"""Background periodic scan scheduler for configured LibraryMounts."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby.core.security import CredentialCipher
from cloudemby.db.base import utcnow
from cloudemby.db.models.drive import DriveAccount
from cloudemby.db.models.library import LibraryMount
from cloudemby.db.models.scan import ScanTask
from cloudemby.scanner.service import ScannerService

logger = logging.getLogger(__name__)

_MIN_FAILURE_COOLDOWN_MINUTES = 15
_DEFAULT_POLL_INTERVAL_SECONDS = 60.0


def _to_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def compute_next_scheduled_scan_at(
    mount: LibraryMount,
    latest_scan: ScanTask | None,
    *,
    now: datetime | None = None,
) -> datetime | None:
    """Compute the next scheduled scan UTC timestamp for a mount, or None if manual-only."""
    interval = int(mount.scan_interval_minutes or 0)
    if interval <= 0:
        return None

    candidates: list[datetime] = []
    if mount.last_scanned_at is not None:
        candidates.append(_to_utc(mount.last_scanned_at))
    if latest_scan is not None:
        task_ts = latest_scan.finished_at or latest_scan.started_at
        if task_ts is not None:
            candidates.append(_to_utc(task_ts))

    if not candidates:
        return _to_utc(now or utcnow())

    last_ref = max(candidates)
    effective_minutes = interval
    if latest_scan is not None and latest_scan.status == "failed":
        effective_minutes = max(interval, _MIN_FAILURE_COOLDOWN_MINUTES)
    return last_ref + timedelta(minutes=effective_minutes)


class ScanScheduler:
    """Periodically checks LibraryMounts and triggers scheduled incremental/full scans."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        scanner_service: ScannerService,
        *,
        cipher: CredentialCipher | None = None,
        poll_interval_seconds: float = _DEFAULT_POLL_INTERVAL_SECONDS,
        background_tasks: set[asyncio.Task[Any]] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._scanner = scanner_service
        self._cipher = cipher if cipher is not None else getattr(scanner_service, "cipher", None)
        self._poll_interval = max(1.0, float(poll_interval_seconds))
        self._background_tasks = background_tasks if background_tasks is not None else set()
        self._loop_task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()

    def start(self) -> None:
        """Start the periodic scheduler loop if not already running."""
        if self._loop_task is not None and not self._loop_task.done():
            return
        self._stop_event.clear()
        self._loop_task = asyncio.create_task(self._run_loop())

    async def stop(self) -> None:
        """Gracefully stop the scheduler loop and wait for termination."""
        self._stop_event.set()
        if self._loop_task is not None:
            self._loop_task.cancel()
            await asyncio.gather(self._loop_task, return_exceptions=True)
            self._loop_task = None

    async def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Error inside ScanScheduler tick")

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=self._poll_interval)
            except TimeoutError:
                continue

    async def run_once(self, *, now: datetime | None = None) -> list[str]:
        """Evaluate scheduled mounts once and spawn due scans (at most one active per drive)."""
        check_time = _to_utc(now or utcnow())
        spawned_task_ids: list[str] = []

        async with self._session_factory() as session:
            mount_rows = (
                await session.execute(
                    select(LibraryMount, DriveAccount)
                    .join(DriveAccount, DriveAccount.id == LibraryMount.drive_account_id)
                    .order_by(LibraryMount.created_at.asc())
                )
            ).all()

            if not mount_rows:
                return []

            all_mount_ids = [m.id for m, _ in mount_rows]
            ranked_subq = (
                select(
                    ScanTask.id.label("task_id"),
                    func.row_number()
                    .over(
                        partition_by=ScanTask.library_mount_id,
                        order_by=(
                            ScanTask.started_at.desc().nulls_last(),
                            ScanTask.id.desc(),
                        ),
                    )
                    .label("rn"),
                )
                .where(ScanTask.library_mount_id.in_(all_mount_ids))
                .subquery()
            )
            latest_tasks = (
                await session.scalars(
                    select(ScanTask)
                    .join(ranked_subq, ScanTask.id == ranked_subq.c.task_id)
                    .where(ranked_subq.c.rn == 1)
                )
            ).all()
            latest_by_mount: dict[str, ScanTask] = {
                t.library_mount_id: t for t in latest_tasks if t.library_mount_id
            }

            # Prevent concurrent scheduled scans on the same drive_account_id
            busy_drive_ids: set[str] = set()
            for mount, _drive in mount_rows:
                latest = latest_by_mount.get(mount.id)
                if self._scanner.is_mount_scanning(mount.id) or (
                    latest is not None and latest.status in {"pending", "running"}
                ):
                    busy_drive_ids.add(mount.drive_account_id)

            reauth_cache: dict[str, bool] = {}

            def _is_drive_reauth_required(drive: DriveAccount) -> bool:
                cached = reauth_cache.get(drive.id)
                if cached is not None:
                    return cached
                result = False
                if (
                    drive.provider_type.lower() in {"115_open", "baidu_netdisk"}
                    and self._cipher is not None
                    and drive.encrypted_credentials
                ):
                    try:
                        creds = self._cipher.decrypt_json(drive.encrypted_credentials)
                        result = str(creds.get("auth_status") or "").strip() == "reauth_required"
                    except ValueError:
                        logger.warning(
                            "Failed to decrypt credentials for drive %s in ScanScheduler",
                            drive.id,
                        )
                reauth_cache[drive.id] = result
                return result

            due_candidates: list[tuple[datetime, LibraryMount, DriveAccount]] = []
            for mount, drive in mount_rows:
                if not drive.is_enabled:
                    continue
                if _is_drive_reauth_required(drive):
                    continue
                if int(mount.scan_interval_minutes or 0) <= 0:
                    continue

                latest = latest_by_mount.get(mount.id)
                due_at = compute_next_scheduled_scan_at(mount, latest, now=check_time)
                if due_at is None or check_time < due_at:
                    continue
                due_candidates.append((due_at, mount, drive))

            # Fair scheduling: earliest due_at first (preserving created_at ASC on ties)
            due_candidates.sort(key=lambda item: item[0])

            for _due_at, mount, _drive in due_candidates:
                if mount.drive_account_id in busy_drive_ids:
                    continue

                if not self._scanner.try_reserve_mount(mount.id):
                    busy_drive_ids.add(mount.drive_account_id)
                    continue

                scan_mode = (
                    mount.scan_mode
                    if mount.scan_mode in {"full", "incremental"}
                    else "full"
                )
                task_row = ScanTask(
                    library_mount_id=mount.id,
                    status="pending",
                    scan_mode=scan_mode,
                    trigger_source="scheduled",
                    skipped_dirs=0,
                    started_at=check_time,
                )
                try:
                    session.add(task_row)
                    await session.commit()
                    await session.refresh(task_row)
                except BaseException:
                    self._scanner.release_mount_reservation(mount.id)
                    raise

                busy_drive_ids.add(mount.drive_account_id)
                spawned_task_ids.append(task_row.id)
                self._spawn_background_scan(
                    mount_id=mount.id,
                    task_id=task_row.id,
                    scan_mode=scan_mode,
                )

        return spawned_task_ids

    def _spawn_background_scan(self, *, mount_id: str, task_id: str, scan_mode: str) -> None:
        async def _run() -> None:
            try:
                await self._scanner.scan_mount(
                    mount_id,
                    existing_task_id=task_id,
                    scan_mode=scan_mode,
                    trigger_source="scheduled",
                    _reserved=True,
                )
            except asyncio.CancelledError:
                try:
                    await asyncio.shield(
                        self._scanner.mark_task_failed(task_id, "Scan cancelled")
                    )
                except BaseException:
                    logger.warning("Failed to mark cancelled scheduled task %s", task_id)
                raise
            except BaseException as exc:
                logger.exception(
                    "Scheduled scan task failed task_id=%s mount_id=%s",
                    task_id,
                    mount_id,
                )
                try:
                    await self._scanner.mark_task_failed(task_id, str(exc))
                except Exception:
                    logger.warning(
                        "Failed to mark scheduled task %s failed",
                        task_id,
                        exc_info=True,
                    )
            finally:
                self._scanner.release_mount_reservation(mount_id)

        try:
            bg_task = asyncio.create_task(_run())
        except BaseException:
            self._scanner.release_mount_reservation(mount_id)
            raise

        self._background_tasks.add(bg_task)
        bg_task.add_done_callback(self._background_tasks.discard)
