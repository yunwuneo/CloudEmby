"""Regression tests for Phase 1 security/correctness fixes (H1-H5, M1-M9, L1, L3)."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from conftest import EmbySession
from fastapi import FastAPI
from sqlalchemy import select

from cloudemby.config import Settings
from cloudemby.core.security import CredentialCipher, _coerce_fernet_key
from cloudemby.core.text import validate_http_url
from cloudemby.db.models import (
    DriveAccount,
    DriveDirectory,
    Library,
    LibraryMount,
    MediaFile,
    MediaItem,
    MediaSubtitle,
    ScanTask,
    UserPlayState,
)
from cloudemby.providers.base import (
    ConnectionCheckResult,
    DirectUrlResult,
    DriveDirRef,
    DriveEntry,
    DriveFileRef,
)
from cloudemby.providers.factory import (
    DriveAccountSnapshot,
    create_provider,
    remove_drive_runtime_state,
)
from cloudemby.providers.openlist import OpenListDriveProvider
from cloudemby.scanner.parser import _relative_dir_segments, parse_subtitle_name
from cloudemby.scanner.service import MAX_SCAN_DEPTH, ScannerService, _CollectedMountSnapshot
from cloudemby.services.assets import AssetProxyService, _detect_and_decode_subtitle
from cloudemby.services.playback import PlaybackService

# ── H1: Singleflight caller cancellation must not close shared provider ───────


async def test_h1_singleflight_cancel_does_not_close_shared_playback_provider(
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = asyncio.Event()
    allow_finish = asyncio.Event()
    closed_while_running = False
    running = False

    class _SlowProvider:
        def __init__(self) -> None:
            self._closed = False

        async def get_direct_url(
            self, file_ref: DriveFileRef, user_agent: str | None = None
        ) -> DirectUrlResult:
            nonlocal running, closed_while_running
            running = True
            started.set()
            await allow_finish.wait()
            if self._closed:
                closed_while_running = True
                raise RuntimeError("Provider client was closed prematurely!")
            running = False
            return DirectUrlResult(
                url="https://cdn.example.com/shared.mp4",
                expires_in_seconds=1800,
            )

        async def aclose(self) -> None:
            nonlocal closed_while_running
            if running:
                closed_while_running = True
            self._closed = True

    monkeypatch.setattr(
        "cloudemby.services.playback.create_provider",
        lambda *args, **kwargs: _SlowProvider(),
    )

    async with app.state.session_factory() as session:
        movie = await session.scalar(select(MediaItem).where(MediaItem.item_type == "Movie"))
        assert movie is not None
        item_id = movie.id

    playback: PlaybackService = app.state.playback_service
    playback.clear_cache()

    t1 = asyncio.create_task(
        playback.resolve_direct_url(item_id=item_id, user_agent="Infuse-Cancel-Test/1.0")
    )
    await started.wait()
    t2 = asyncio.create_task(
        playback.resolve_direct_url(item_id=item_id, user_agent="Infuse-Cancel-Test/1.0")
    )
    await asyncio.sleep(0.02)

    # Cancel first caller while upstream request is still in-flight
    t1.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t1

    # Second caller must still complete without premature aclose()
    allow_finish.set()
    res = await t2
    assert res.url == "https://cdn.example.com/shared.mp4"
    assert closed_while_running is False


async def test_h1_singleflight_cancel_does_not_close_shared_subtitle_provider(
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started = asyncio.Event()
    allow_finish = asyncio.Event()
    closed_while_running = False
    running = False

    class _SlowSubProvider:
        def __init__(self) -> None:
            self._closed = False

        async def download_file(
            self, file_ref: DriveFileRef, *, max_bytes: int = 10 * 1024 * 1024
        ) -> bytes:
            nonlocal running, closed_while_running
            running = True
            started.set()
            await allow_finish.wait()
            if self._closed:
                closed_while_running = True
                raise RuntimeError("Provider client was closed prematurely!")
            running = False
            return "1\n00:00:01,000 --> 00:00:02,000\n你好\n".encode()

        async def aclose(self) -> None:
            nonlocal closed_while_running
            if running:
                closed_while_running = True
            self._closed = True

    monkeypatch.setattr(
        "cloudemby.services.assets.create_provider",
        lambda *args, **kwargs: _SlowSubProvider(),
    )

    async with app.state.session_factory() as session:
        sub = await session.scalar(select(MediaSubtitle))
        assert sub is not None
        sub_id = sub.id

    assets: AssetProxyService = app.state.asset_service
    # Remove any pre-existing cached file for deterministic slow-path run
    for f in app.state.settings.subtitle_cache_dir.rglob("*"):
        if f.is_file():
            f.unlink()

    t1 = asyncio.create_task(assets.get_subtitle_content(sub_id))
    await started.wait()
    t2 = asyncio.create_task(assets.get_subtitle_content(sub_id))
    await asyncio.sleep(0.02)

    t1.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t1

    allow_finish.set()
    res = await t2
    assert "你好" in res.data.decode("utf-8")
    assert closed_while_running is False


# ── H2: Subtitle encoding detection (even-byte GBK vs UTF-16) ─────────────────


def test_h2_even_byte_gbk_srt_and_utf16_bom_decoding() -> None:
    gbk_text = "1\n00:00:01,000 --> 00:00:03,000\n你好世界!\n"
    gbk_bytes = gbk_text.encode("gbk")
    # Ensure test vector genuinely exercises the even-byte-length trap
    assert len(gbk_bytes) % 2 == 0
    assert _detect_and_decode_subtitle(gbk_bytes) == gbk_text

    utf16_le_bom = gbk_text.encode("utf-16")
    assert _detect_and_decode_subtitle(utf16_le_bom) == gbk_text

    utf16_be_bom = b"\xfe\xff" + gbk_text.encode("utf-16-be")
    assert _detect_and_decode_subtitle(utf16_be_bom) == gbk_text

    en_text = "1\n00:00:01,000 --> 00:00:02,000\nHello World\n"
    utf16_no_bom = en_text.encode("utf-16-le")
    assert _detect_and_decode_subtitle(utf16_no_bom) == en_text


# ── H3: Remote image proxy 302 redirect SSRF protection ───────────────────────


@respx.mock
async def test_h3_remote_image_proxy_blocks_302_ssrf_before_request(
    app: FastAPI,
    async_client: httpx.AsyncClient,
) -> None:
    tmdb_url = "https://image.tmdb.org/t/p/w500/ssrf-test.jpg"
    meta_url = "http://169.254.169.254/latest/meta-data/"

    tmdb_route = respx.get(tmdb_url).mock(
        return_value=httpx.Response(302, headers={"Location": meta_url})
    )
    meta_route = respx.get(meta_url).mock(return_value=httpx.Response(200, text="SECRET-CREDS"))

    async with app.state.session_factory() as session:
        lib = await session.scalar(select(Library).where(Library.collection_type == "movies"))
        assert lib is not None
        item = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="ssrf-test:0",
            title="SSRF Test",
            sort_title="ssrf test",
            poster_path=tmdb_url,
            is_available=True,
        )
        session.add(item)
        await session.commit()
        item_id = item.id

    resp = await async_client.get(f"/emby/Items/{item_id}/Images/Primary")
    assert resp.status_code == 403
    assert tmdb_route.call_count == 1
    assert meta_route.call_count == 0


# ── H4 & H5: Scanner depth/cycle/root guards, reservation, cancellation ───────


async def test_h4_scanner_cycle_depth_and_root_boundary_guards(app: FastAPI) -> None:
    scanner: ScannerService = app.state.scanner_service

    class _CyclicDeepProvider:
        def __init__(self) -> None:
            self.listed: list[str] = []

        async def test_connection(self) -> ConnectionCheckResult:
            return ConnectionCheckResult(ok=True, message="ok")

        async def list_directory(self, dir_ref: DriveDirRef) -> list[DriveEntry]:
            self.listed.append(dir_ref.path)
            if dir_ref.path == "/Root":
                return [
                    # Symlink loop sharing the same external_id as another dir
                    DriveEntry(external_id="dir-A", path="/Root/A", name="A", is_dir=True),
                    DriveEntry(
                        external_id="dir-A",
                        path="/Root/A_link",
                        name="A_link",
                        is_dir=True,
                    ),
                    # Out-of-root escape attempt
                    DriveEntry(external_id="dir-esc", path="/Root2/evil", name="evil", is_dir=True),
                    # Deep chain exceeding MAX_SCAN_DEPTH
                    DriveEntry(external_id="d-1", path="/Root/d1", name="d1", is_dir=True),
                ]
            if dir_ref.path.startswith("/Root/d"):
                depth_num = int(dir_ref.path.rsplit("/d", 1)[-1])
                next_num = depth_num + 1
                return [
                    DriveEntry(
                        external_id=f"d-{next_num}",
                        path=f"{dir_ref.path}/d{next_num}",
                        name=f"d{next_num}",
                        is_dir=True,
                    )
                ]
            return []

        async def get_direct_url(
            self, file_ref: DriveFileRef, user_agent: str | None = None
        ) -> DirectUrlResult:
            raise NotImplementedError

        async def download_file(
            self, file_ref: DriveFileRef, *, max_bytes: int = 10 * 1024 * 1024
        ) -> bytes:
            raise NotImplementedError

        async def aclose(self) -> None:
            return None

    provider = _CyclicDeepProvider()
    snap = await scanner._crawl_remote(provider, "root-id", "/Root")  # type: ignore[arg-type]
    paths = {d.path for d in snap.dirs}
    assert "/Root/A" in paths
    assert "/Root/A_link" not in paths
    assert "/Root2/evil" not in paths
    assert f"/Root/{'/'.join(f'd{i}' for i in range(1, MAX_SCAN_DEPTH + 1))}" in paths
    assert f"/Root/{'/'.join(f'd{i}' for i in range(1, MAX_SCAN_DEPTH + 2))}" not in paths


async def test_h5_scanner_atomic_reservation_and_cancel_marks_failed(
    app: FastAPI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scanner: ScannerService = app.state.scanner_service
    async with app.state.session_factory() as session:
        mount = await session.scalar(select(LibraryMount))
        assert mount is not None
        mount_id = mount.id
        task_row = ScanTask(library_mount_id=mount_id, status="pending")
        session.add(task_row)
        await session.commit()
        task_id = task_row.id

    assert scanner.try_reserve_mount(mount_id) is True
    assert scanner.try_reserve_mount(mount_id) is False
    scanner.release_mount_reservation(mount_id)

    started = asyncio.Event()

    async def _hang_crawl(*args: Any, **kwargs: Any) -> _CollectedMountSnapshot:
        started.set()
        await asyncio.sleep(30)
        raise AssertionError("unreachable")

    monkeypatch.setattr(scanner, "_crawl_remote", _hang_crawl)
    t = asyncio.create_task(scanner.scan_mount(mount_id, existing_task_id=task_id))
    await started.wait()
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t

    async with app.state.session_factory() as session:
        updated = await session.get(ScanTask, task_id)
        assert updated is not None
        assert updated.status == "failed"
        assert updated.finished_at is not None
    assert scanner.is_mount_scanning(mount_id) is False


# ── M1: validate_http_url enforcement ─────────────────────────────────────────


def test_m1_validate_http_url_rejects_unsafe_inputs(tmp_path: Path) -> None:
    assert validate_http_url("https://example.com/a.mp4") == "https://example.com/a.mp4"
    for bad in ("file:///etc/passwd", "ftp://example.com/a", "http:///nohost", "https://a.com/\r\n"):
        with pytest.raises(ValueError):
            validate_http_url(bad)

    with pytest.raises(ValueError):
        Settings(data_dir=tmp_path, mock_stream_url="file:///etc/passwd")

    with pytest.raises(ValueError):
        OpenListDriveProvider(base_url="ftp://internal:5244", token="tok")

    with pytest.raises(ValueError):
        OpenListDriveProvider(
            base_url="http://internal:5244",
            public_base_url="javascript:alert(1)",
            token="tok",
        )


async def test_m1_admin_drive_test_validates_public_base_url(
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    resp = await async_client.post(
        "/api/admin/drives/test",
        headers=admin_headers,
        json={
            "provider_type": "openlist",
            "base_url": "http://ol.internal:5244",
            "public_base_url": "javascript:alert(1)",
            "auth_mode": "token",
            "token": "abc",
        },
    )
    assert resp.status_code == 200
    assert resp.json()["ok"] is False
    assert "public_base_url" in resp.json()["message"]


# ── M2: OpenList 401 never leaked to Emby client (returns 502) ────────────────


@respx.mock
async def test_m2_openlist_401_returns_502_to_emby_and_sanitizes_network_errors(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    emby_session: EmbySession,
) -> None:
    ol_base = "http://ol-secret.internal:5244"
    respx.post(f"{ol_base}/api/fs/get").mock(
        return_value=httpx.Response(401, json={"code": 401, "message": "bad static token"})
    )

    cipher: CredentialCipher = app.state.cipher
    async with app.state.session_factory() as session:
        lib = await session.scalar(select(Library).where(Library.collection_type == "movies"))
        assert lib is not None
        drive = DriveAccount(
            name="OL 401 Drive",
            provider_type="openlist",
            base_url=ol_base,
            encrypted_credentials=cipher.encrypt_json({"auth_mode": "token", "token": "bad-tok"}),
            rate_limit_qps=20.0,
            is_enabled=True,
        )
        session.add(drive)
        await session.flush()
        movie = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="ol401-test:2025",
            title="OL401 Movie",
            sort_title="ol401 movie",
            is_available=True,
        )
        session.add(movie)
        await session.flush()
        mf = MediaFile(
            media_item_id=movie.id,
            drive_account_id=drive.id,
            drive_type="openlist",
            external_file_id="f-ol401",
            external_file_id_hash="h-ol401",
            file_name="OL401.mkv",
            file_path="/Movies/OL401.mkv",
            parent_dir_path="/Movies",
            is_available=True,
        )
        session.add(mf)
        await session.commit()
        movie_id = movie.id
        mf_id = mf.id

    stream_resp = await async_client.get(
        f"/emby/Videos/{movie_id}/stream",
        params={"MediaSourceId": mf_id},
        headers=emby_session.headers,
    )
    assert stream_resp.status_code == 502
    assert "bad static token" not in stream_resp.text
    assert "ol-secret.internal" not in stream_resp.text

    # Verify httpx.HTTPError wrapping does not leak query secret or internal IP
    respx.post("http://10.99.88.77:5244/api/fs/list").mock(
        side_effect=httpx.ConnectError("failed http://10.99.88.77:5244/x?sign=TOPSECRET")
    )
    provider = OpenListDriveProvider(base_url="http://10.99.88.77:5244", token="tok")
    try:
        with pytest.raises(Exception) as exc_info:
            await provider.list_directory(DriveDirRef("/", "/"))
        assert "TOPSECRET" not in str(exc_info.value)
        assert "10.99.88.77" not in str(exc_info.value)
    finally:
        await provider.aclose()


# ── M4: Cross-library remount, subtitle cleanup, DriveDirectory dedup ─────────


async def test_m4_scanner_cross_lib_remount_subtitle_cleanup_and_dir_dedup(app: FastAPI) -> None:
    scanner: ScannerService = app.state.scanner_service
    cipher: CredentialCipher = app.state.cipher

    async with app.state.session_factory() as session:
        drive = DriveAccount(
            name="M4 Drive",
            provider_type="mock",
            base_url="mock://m4",
            encrypted_credentials=cipher.encrypt_json({}),
            is_enabled=True,
        )
        lib_a = Library(name="Lib A", collection_type="movies")
        lib_b = Library(name="Lib B", collection_type="movies")
        session.add_all([drive, lib_a, lib_b])
        await session.flush()
        mount_a = LibraryMount(
            library_id=lib_a.id,
            drive_account_id=drive.id,
            root_external_id="/LibA",
            root_path="/LibA",
        )
        mount_b = LibraryMount(
            library_id=lib_b.id,
            drive_account_id=drive.id,
            root_external_id="/LibB",
            root_path="/LibB",
        )
        session.add_all([mount_a, mount_b])
        await session.commit()
        drive_id, lib_a_id, lib_b_id, mount_a_id, mount_b_id = (
            drive.id,
            lib_a.id,
            lib_b.id,
            mount_a.id,
            mount_b.id,
        )

    dup_dir = DriveEntry(external_id="dup-dir-id", path="/LibA", name="LibA", is_dir=True)
    vid = DriveEntry(
        external_id="same-file-id",
        path="/LibA/Film.2024.1080p.mkv",
        name="Film.2024.1080p.mkv",
        is_dir=False,
        size=100,
    )
    sub1 = DriveEntry(
        external_id="sub-1",
        path="/LibA/Film.2024.chs.srt",
        name="Film.2024.chs.srt",
        is_dir=False,
        size=10,
    )

    # Scan into Lib A with duplicate dir entry and sidecar subtitle
    await scanner._persist_snapshot(
        library_id=lib_a_id,
        library_mount_id=mount_a_id,
        drive_account_id=drive_id,
        drive_type="mock",
        collection_type="movies",
        mount_root="/LibA",
        snapshot=_CollectedMountSnapshot(
            dirs=[dup_dir, dup_dir],
            videos=[vid],
            subtitles_by_dir={"/LibA": [sub1]},
        ),
    )

    async with app.state.session_factory() as session:
        dirs = (
            await session.scalars(
                select(DriveDirectory).where(DriveDirectory.drive_account_id == drive_id)
            )
        ).all()
        assert len(dirs) == 1
        subs = (
            await session.scalars(
                select(MediaSubtitle).where(MediaSubtitle.drive_account_id == drive_id)
            )
        ).all()
        assert len(subs) == 1
        old_item = await session.scalar(select(MediaItem).where(MediaItem.library_id == lib_a_id))
        assert old_item is not None and old_item.is_available is True
        old_item_id = old_item.id

    # Remount same file into Lib B with subtitles removed
    vid_b = DriveEntry(
        external_id="same-file-id",
        path="/LibB/Film.2024.1080p.mkv",
        name="Film.2024.1080p.mkv",
        is_dir=False,
        size=100,
    )
    await scanner._persist_snapshot(
        library_id=lib_b_id,
        library_mount_id=mount_b_id,
        drive_account_id=drive_id,
        drive_type="mock",
        collection_type="movies",
        mount_root="/LibB",
        snapshot=_CollectedMountSnapshot(
            dirs=[DriveEntry(external_id="dir-b", path="/LibB", name="LibB", is_dir=True)],
            videos=[vid_b],
            subtitles_by_dir={},
        ),
    )

    async with app.state.session_factory() as session:
        old_item = await session.get(MediaItem, old_item_id)
        assert old_item is not None and old_item.is_available is False
        new_item = await session.scalar(select(MediaItem).where(MediaItem.library_id == lib_b_id))
        assert new_item is not None and new_item.is_available is True
        mf = await session.scalar(
            select(MediaFile).where(MediaFile.external_file_id == "same-file-id")
        )
        assert mf is not None and mf.media_item_id == new_item.id
        subs = (
            await session.scalars(
                select(MediaSubtitle).where(MediaSubtitle.drive_account_id == drive_id)
            )
        ).all()
        assert subs == []


# ── M5: Shared limiter/lock and prefer_internal subtitle download ─────────────


@respx.mock
async def test_m5_shared_runtime_state_and_prefer_internal_download() -> None:
    cipher = CredentialCipher(secret_key="m5-test-key")
    snap = DriveAccountSnapshot(
        id="shared-drive-m5",
        provider_type="openlist",
        base_url="http://10.0.0.2:5244",
        public_base_url="https://pan.example.com",
        encrypted_credentials=cipher.encrypt_json({"auth_mode": "token", "token": "tok"}),
        rate_limit_qps=5.0,
    )
    p1 = create_provider(snap, cipher)
    p2 = create_provider(snap, cipher)
    assert isinstance(p1, OpenListDriveProvider) and isinstance(p2, OpenListDriveProvider)
    try:
        assert p1._rate_limiter is p2._rate_limiter
        assert p1._login_lock is p2._login_lock

        # download_file MUST hit internal base_url rather than public_base_url
        respx.post("http://10.0.0.2:5244/api/fs/get").mock(
            return_value=httpx.Response(
                200,
                json={
                    "code": 200,
                    "data": {"raw_url": "https://pan.example.com/d/Movies/a.srt?sign=1"},
                },
            )
        )
        internal_dl = respx.get("http://10.0.0.2:5244/d/Movies/a.srt?sign=1").mock(
            return_value=httpx.Response(200, content=b"1\n00:00:01,000 --> 00:00:02,000\nHi\n")
        )
        pub_dl = respx.get("https://pan.example.com/d/Movies/a.srt?sign=1").mock(
            return_value=httpx.Response(500)
        )
        data = await p1.download_file(DriveFileRef("s1", "/Movies/a.srt"))
        assert b"Hi" in data
        assert internal_dl.call_count == 1
        assert pub_dl.call_count == 0
    finally:
        await p1.aclose()
        await p2.aclose()
        remove_drive_runtime_state("shared-drive-m5")


# ── M6: Subtitle language false-positive prevention & path boundary ───────────


def test_m6_subtitle_language_detection_and_relative_dir_boundary() -> None:
    assert parse_subtitle_name("Watchmen.2009.eng.srt").language == "eng"
    assert parse_subtitle_name("Scream.2022.eng.srt").language == "eng"
    assert parse_subtitle_name("Oppenheimer.2023.jpn.srt").language == "jpn"
    assert parse_subtitle_name("Avengers.2012.fre.srt").language == "fre"
    assert parse_subtitle_name("Watchmen.2009.srt").language == "und"
    assert parse_subtitle_name("Dune.2021.zh-cn.default.srt").language == "chi"
    assert parse_subtitle_name("我的电影.简体.srt").language == "chi"
    assert _relative_dir_segments("/Movies2/Sub/a.mkv", "/Movies") == ["Movies2", "Sub"]
    assert _relative_dir_segments("/Movies/Sub/a.mkv", "/Movies") == ["Sub"]


# ── M7: Empty key rejected ────────────────────────────────────────────────────


def test_m7_empty_secret_key_and_empty_key_file_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        _coerce_fernet_key(b"")

    empty_file = tmp_path / ".secret_key"
    empty_file.write_bytes(b"")
    with pytest.raises(ValueError):
        CredentialCipher(key_file=empty_file)


# ── M8: Password mask fixed & delete library clears orphan MediaFile stats ────


async def test_m8_password_mask_and_delete_library_stats(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
) -> None:
    create_drive = await async_client.post(
        "/api/admin/drives",
        headers=admin_headers,
        json={
            "name": "Pass OL",
            "provider_type": "openlist",
            "base_url": "http://ol-pass.internal:5244",
            "auth_mode": "password",
            "username": "alice",
            "password": "SuperSecretPassword9876",
        },
    )
    assert create_drive.status_code == 201
    assert create_drive.json()["credential_mask"] == "••••••••"
    assert "9876" not in create_drive.json()["credential_mask"]

    # Create a library with an unplayed item+file, delete it, verify dashboard file count matches
    lib_resp = await async_client.post(
        "/api/admin/libraries",
        headers=admin_headers,
        json={"name": "TempLib", "collection_type": "movies"},
    )
    assert lib_resp.status_code == 201
    lib_id = lib_resp.json()["id"]

    before_files = (
        await async_client.get("/api/admin/dashboard", headers=admin_headers)
    ).json()["counts"]["media_files"]

    async with app.state.session_factory() as session:
        drive = await session.scalar(select(DriveAccount).where(DriveAccount.name == "Pass OL"))
        assert drive is not None
        item = MediaItem(
            library_id=lib_id,
            item_type="Movie",
            match_key="templib:1",
            title="Temp Movie",
            sort_title="temp movie",
            is_available=True,
        )
        session.add(item)
        await session.flush()
        session.add(
            MediaFile(
                media_item_id=item.id,
                drive_account_id=drive.id,
                drive_type="openlist",
                external_file_id="tmp-f1",
                external_file_id_hash="tmp-h1",
                file_name="temp.mkv",
                file_path="/temp.mkv",
                parent_dir_path="/",
                is_available=True,
            )
        )
        await session.commit()

    during_files = (
        await async_client.get("/api/admin/dashboard", headers=admin_headers)
    ).json()["counts"]["media_files"]
    assert during_files == before_files + 1

    del_resp = await async_client.delete(f"/api/admin/libraries/{lib_id}", headers=admin_headers)
    assert del_resp.status_code == 200

    after_files = (
        await async_client.get("/api/admin/dashboard", headers=admin_headers)
    ).json()["counts"]["media_files"]
    assert after_files == before_files


# ── M9: Series played cascade, cache prune, placeholder PNG headers ───────────


async def test_m9_series_played_cascade_cache_prune_and_png_headers(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    emby_session: EmbySession,
) -> None:
    async with app.state.session_factory() as session:
        series = await session.scalar(select(MediaItem).where(MediaItem.item_type == "Series"))
        assert series is not None
        series_id = series.id
        eps = (
            await session.scalars(
                select(MediaItem).where(
                    MediaItem.series_id == series_id, MediaItem.item_type == "Episode"
                )
            )
        ).all()
        ep_ids = [e.id for e in eps]
        assert len(ep_ids) >= 2

    # Mark whole series played -> all episodes become played
    resp = await async_client.post(
        f"/emby/Users/{emby_session.user_id}/PlayedItems/{series_id}",
        headers=emby_session.headers,
    )
    assert resp.status_code == 200
    async with app.state.session_factory() as session:
        states = (
            await session.scalars(
                select(UserPlayState).where(
                    UserPlayState.user_id == emby_session.user_id,
                    UserPlayState.media_item_id.in_(ep_ids),
                )
            )
        ).all()
        assert len(states) == len(ep_ids)
        assert all(s.played is True for s in states)

    # Mark whole series unplayed -> all episodes become unplayed
    resp2 = await async_client.delete(
        f"/emby/Users/{emby_session.user_id}/PlayedItems/{series_id}",
        headers=emby_session.headers,
    )
    assert resp2.status_code == 200
    async with app.state.session_factory() as session:
        states = (
            await session.scalars(
                select(UserPlayState).where(
                    UserPlayState.user_id == emby_session.user_id,
                    UserPlayState.media_item_id.in_(ep_ids),
                )
            )
        ).all()
        assert all(s.played is False for s in states)

    # Non-mock placeholder poster returns real PNG bitmap (never SVG)
    async with app.state.session_factory() as session:
        lib = await session.scalar(select(Library).where(Library.collection_type == "movies"))
        assert lib is not None
        plain_item = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="plain:2024",
            title="Plain Film",
            sort_title="plain film",
            poster_path=None,
            is_available=True,
        )
        session.add(plain_item)
        await session.commit()
        plain_id = plain_item.id

    img = await async_client.get(f"/emby/Items/{plain_id}/Images/Primary")
    assert img.status_code == 200
    assert img.headers["content-type"] == "image/png"
    assert img.headers["x-content-type-options"] == "nosniff"
    assert img.content.startswith(b"\x89PNG\r\n\x1a\n")

    # Disk cache pruning evicts oldest file by mtime
    assets: AssetProxyService = app.state.asset_service
    old_max = assets._max_cache_bytes
    assets._max_cache_bytes = 100
    try:
        f_old = app.state.settings.poster_cache_dir / "old.jpg"
        f_new = app.state.settings.poster_cache_dir / "new.jpg"
        f_old.write_bytes(b"a" * 80)
        f_new.write_bytes(b"b" * 80)
        past = time.time() - 3600
        os.utime(f_old, (past, past))
        removed = assets.prune_cache()
        assert removed == 1
        assert not f_old.exists()
        assert f_new.exists()
    finally:
        assets._max_cache_bytes = old_max


# ── L3 + Admin Media Library enhancements ─────────────────────────────────────


async def test_l3_emby_compat_and_admin_media_enhancements(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    emby_session: EmbySession,
    admin_headers: dict[str, str],
) -> None:
    # Uppercase user UUID & trailing slash without 307
    views_resp = await async_client.get(
        f"/emby/Users/{emby_session.user_id.upper()}/Views/",
        headers=emby_session.headers,
    )
    assert views_resp.status_code == 200

    user_resp = await async_client.get(
        f"/emby/Users/{emby_session.user_id.upper()}",
        headers=emby_session.headers,
    )
    assert user_resp.status_code == 200
    assert user_resp.json()["Id"] == emby_session.user_id

    # Limit=0 returns empty Items with accurate TotalRecordCount
    zero_resp = await async_client.get(
        "/emby/Items",
        params={"Limit": "0"},
        headers=emby_session.headers,
    )
    assert zero_resp.status_code == 200
    assert zero_resp.json()["Items"] == []
    assert zero_resp.json()["TotalRecordCount"] >= 2

    # Filters=IsResumable with IncludeItemTypes & StartIndex
    res_resp = await async_client.get(
        "/emby/Items",
        params={"Filters": "IsResumable", "IncludeItemTypes": "Movie", "StartIndex": "0"},
        headers=emby_session.headers,
    )
    assert res_resp.status_code == 200
    assert "TotalRecordCount" in res_resp.json()

    # Layer 4 auth: BitrateTest requires auth; Branding/Configuration remains public
    assert (await async_client.get("/emby/Playback/BitrateTest")).status_code == 401
    assert (
        await async_client.get("/emby/Playback/BitrateTest", headers=emby_session.headers)
    ).status_code == 200
    assert (await async_client.get("/emby/Branding/Configuration")).status_code == 200

    # Admin media: Series.source_count aggregates available episode files; search by year & id
    all_media = (await async_client.get("/api/admin/media", headers=admin_headers)).json()
    series_entry = next(i for i in all_media["items"] if i["item_type"] == "Series")
    movie_entry = next(i for i in all_media["items"] if i["item_type"] == "Movie")
    assert series_entry["source_count"] == 3

    by_year = (
        await async_client.get("/api/admin/media", params={"q": "2008"}, headers=admin_headers)
    ).json()
    assert any(i["id"] == movie_entry["id"] for i in by_year["items"])

    by_id = (
        await async_client.get(
            "/api/admin/media",
            params={"q": movie_entry["id"].upper()},
            headers=admin_headers,
        )
    ).json()
    assert by_id["total"] == 1
    assert by_id["items"][0]["id"] == movie_entry["id"]
