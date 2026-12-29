"""Idempotent initial system settings, admin bootstrap, and Mock library seed."""

from __future__ import annotations

import json
import logging

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby.config import Settings
from cloudemby.core.security import CredentialCipher, generate_password, hash_password
from cloudemby.core.text import normalize_match_token, sha256_hex
from cloudemby.core.ticks import seconds_to_ticks
from cloudemby.db.base import new_uuid32, utcnow
from cloudemby.db.models.drive import DriveAccount
from cloudemby.db.models.library import Library, LibraryMount
from cloudemby.db.models.media import MediaFile, MediaItem, MediaSubtitle
from cloudemby.db.models.system import SystemSetting
from cloudemby.db.models.user import User
from cloudemby.providers.mock import (
    MOCK_VIDEO_FILENAMES,
    get_mock_subtitle_bytes,
    get_mock_video_size,
)

logger = logging.getLogger(__name__)

_LEGACY_GOOGLEAPIS_PREFIX = "https://commondatastorage.googleapis.com/"
_MOCK_RUNTIME_SECONDS = 30


async def _ensure_system_settings(session: AsyncSession, settings: Settings) -> None:
    defaults = {
        "server_id": new_uuid32(),
        "server_name": settings.server_name,
        "enable_public_users": "true" if settings.enable_public_users else "false",
        "mock_stream_url": settings.mock_stream_url,
        "redirect_cache_ttl": str(settings.redirect_cache_ttl),
    }
    existing_keys = set((await session.scalars(select(SystemSetting.key))).all())
    for key, value in defaults.items():
        if key not in existing_keys:
            session.add(SystemSetting(key=key, value=value))


async def _ensure_initial_admin(session: AsyncSession, settings: Settings) -> None:
    admin_count = await session.scalar(
        select(func.count(User.id)).where(User.is_admin.is_(True))
    )
    if admin_count and admin_count > 0:
        return

    username = (settings.admin_username or "admin").strip() or "admin"
    existing_user = await session.scalar(select(User).where(User.username == username))
    if existing_user is not None:
        existing_user.is_admin = True
        existing_user.is_active = True
        return

    password = settings.admin_password
    generated = False
    if not password:
        password = generate_password(20)
        generated = True

    session.add(
        User(
            username=username,
            password_hash=hash_password(password),
            is_admin=True,
            is_active=True,
        )
    )
    if generated:
        logger.warning(
            "========================================================================\n"
            "Initial admin account created!\n"
            "  Username: %s\n"
            "  Password: %s\n"
            "Please sign in at /console and change this password immediately.\n"
            "========================================================================",
            username,
            password,
        )
    else:
        logger.info("Initial admin account %r created from configured password.", username)


async def _seed_mock_libraries(
    session: AsyncSession,
    settings: Settings,
    cipher: CredentialCipher,
) -> None:
    lib_count = await session.scalar(select(func.count(Library.id)))
    if lib_count and lib_count > 0:
        return

    now = utcnow()
    mock_account = DriveAccount(
        name="内置 Mock 演示网盘",
        provider_type="mock",
        base_url="mock://local",
        public_base_url=None,
        encrypted_credentials=cipher.encrypt_json({"mock_stream_url": settings.mock_stream_url}),
        rate_limit_qps=20.0,
        is_enabled=True,
    )
    session.add(mock_account)
    await session.flush()

    movies_lib = Library(name="电影", collection_type="movies", sort_order=1)
    tv_lib = Library(name="剧集", collection_type="tvshows", sort_order=2)
    session.add_all([movies_lib, tv_lib])
    await session.flush()

    movies_mount = LibraryMount(
        library_id=movies_lib.id,
        drive_account_id=mock_account.id,
        root_external_id="mock:dir:/Movies",
        root_path="/Movies",
        last_scanned_at=now,
    )
    tv_mount = LibraryMount(
        library_id=tv_lib.id,
        drive_account_id=mock_account.id,
        root_external_id="mock:dir:/TVShows",
        root_path="/TVShows",
        last_scanned_at=now,
    )
    session.add_all([movies_mount, tv_mount])
    await session.flush()

    mock_media_dir = settings.resolve_mock_media_dir()
    mock_runtime = seconds_to_ticks(_MOCK_RUNTIME_SECONDS)

    # Movie: Big Buck Bunny (2008) with 2 MediaFiles (2160p HDR10 MKV + 1080p H264 MP4) + subtitles
    bbb = MediaItem(
        library_id=movies_lib.id,
        item_type="Movie",
        match_key=f"name:{normalize_match_token('Big Buck Bunny')}:2008",
        match_source="filename",
        is_available=True,
        title="Big Buck Bunny",
        original_title="Big Buck Bunny",
        sort_title="big buck bunny",
        overview=(
            "一只善良却又被三只调皮啮齿动物戏弄的大兔子决定展开反击。"
            "（CloudEmby 内置多版本演示电影：支持 4K HDR10 与 1080p 选流及中英外挂字幕。）"
        ),
        year=2008,
        runtime_ticks=mock_runtime,
        runtime_source="mock",
        community_rating=8.2,
        official_rating="G",
        genres_json=json.dumps(["动画", "喜剧", "短片"], ensure_ascii=False),
        poster_path="mock://movie/big-buck-bunny/poster",
        backdrop_path="mock://movie/big-buck-bunny/backdrop",
        image_tag="mock-bbb-v2",
        date_added=now,
    )
    session.add(bbb)
    await session.flush()

    bbb_4k = MediaFile(
        media_item_id=bbb.id,
        drive_account_id=mock_account.id,
        library_mount_id=movies_mount.id,
        drive_type="mock",
        external_file_id="mock:file:bbb_2160p",
        external_file_id_hash=sha256_hex("mock:file:bbb_2160p"),
        pick_code="mock_bbb_2160p",
        file_name="Big.Buck.Bunny.2008.2160p.HEVC.HDR10.mkv",
        file_path="/Movies/Big Buck Bunny (2008)/Big.Buck.Bunny.2008.2160p.HEVC.HDR10.mkv",
        parent_dir_path="/Movies/Big Buck Bunny (2008)",
        file_size=get_mock_video_size("mock:file:bbb_2160p", mock_media_dir=mock_media_dir),
        container="mkv",
        resolution="2160p",
        video_codec="HEVC",
        audio_codec="EAC3",
        hdr_type="HDR10",
        runtime_ticks=mock_runtime,
        scrape_status="parsed",
        is_available=True,
    )
    bbb_1080p = MediaFile(
        media_item_id=bbb.id,
        drive_account_id=mock_account.id,
        library_mount_id=movies_mount.id,
        drive_type="mock",
        external_file_id="mock:file:bbb_1080p",
        external_file_id_hash=sha256_hex("mock:file:bbb_1080p"),
        pick_code="mock_bbb_1080p",
        file_name="Big.Buck.Bunny.2008.1080p.H264.mp4",
        file_path="/Movies/Big Buck Bunny (2008)/Big.Buck.Bunny.2008.1080p.H264.mp4",
        parent_dir_path="/Movies/Big Buck Bunny (2008)",
        file_size=get_mock_video_size("mock:file:bbb_1080p", mock_media_dir=mock_media_dir),
        container="mp4",
        resolution="1080p",
        video_codec="H264",
        audio_codec="AAC",
        hdr_type=None,
        runtime_ticks=mock_runtime,
        scrape_status="parsed",
        is_available=True,
    )
    session.add_all([bbb_4k, bbb_1080p])
    await session.flush()

    for mf in (bbb_4k, bbb_1080p):
        session.add_all(
            [
                MediaSubtitle(
                    media_file_id=mf.id,
                    drive_account_id=mock_account.id,
                    external_file_id="mock:sub:bbb_chs_srt",
                    external_file_id_hash=sha256_hex("mock:sub:bbb_chs_srt"),
                    pick_code="mock_sub_bbb_chs",
                    file_name="Big.Buck.Bunny.2008.chs.default.srt",
                    codec="srt",
                    language="chi",
                    display_title="简体中文",
                    is_default=True,
                    is_forced=False,
                ),
                MediaSubtitle(
                    media_file_id=mf.id,
                    drive_account_id=mock_account.id,
                    external_file_id="mock:sub:bbb_eng_srt",
                    external_file_id_hash=sha256_hex("mock:sub:bbb_eng_srt"),
                    pick_code="mock_sub_bbb_eng",
                    file_name="Big.Buck.Bunny.2008.eng.srt",
                    codec="srt",
                    language="eng",
                    display_title="English",
                    is_default=False,
                    is_forced=False,
                ),
            ]
        )

    # Ensure sample subtitle bytes are referenced cleanly
    _ = get_mock_subtitle_bytes("chs.srt")

    # Series: 1 Season, 3 Episodes
    series = MediaItem(
        library_id=tv_lib.id,
        item_type="Series",
        match_key=f"name:{normalize_match_token('CloudEmby Demo Series')}:2025",
        match_source="filename",
        is_available=True,
        title="CloudEmby 演示剧集",
        original_title="CloudEmby Demo Series",
        sort_title="cloudemby demo series",
        overview=(
            "用于验证 Rex / Infuse 剧集展示、季/集切换、外挂 ASS/SRT 字幕代理、"
            "续播断点与 NextUp 自动推进的内置演示剧集。"
        ),
        year=2025,
        runtime_ticks=mock_runtime,
        runtime_source="mock",
        community_rating=8.8,
        official_rating="TV-PG",
        genres_json=json.dumps(["科技", "演示", "纪录"], ensure_ascii=False),
        poster_path="mock://series/cloudemby-demo/poster",
        backdrop_path="mock://series/cloudemby-demo/backdrop",
        image_tag="mock-demo-series-v2",
        date_added=now,
    )
    session.add(series)
    await session.flush()

    season = MediaItem(
        library_id=tv_lib.id,
        item_type="Season",
        match_key=f"season:{series.id}:1",
        match_source="filename",
        is_available=True,
        parent_id=series.id,
        series_id=series.id,
        title="第 1 季",
        sort_title="0001",
        season_number=1,
        runtime_source="mock",
        poster_path="mock://series/cloudemby-demo/season1",
        image_tag="mock-demo-s1-v2",
        date_added=now,
    )
    session.add(season)
    await session.flush()

    episodes_spec = [
        (
            1,
            "直链播放与 UA 透传",
            "演示播放器请求 PlaybackInfo 后通过 302 直链转发并透传 User-Agent。",
            "mock:file:demo_s01e01",
            "CloudEmby.Demo.S01E01.1080p.H264.mp4",
            "mp4",
            "1080p",
            "H264",
            "AAC",
            get_mock_video_size("mock:file:demo_s01e01", mock_media_dir=mock_media_dir),
            "mock:sub:demo_s01e01_ass",
            "CloudEmby.Demo.S01E01.chs.default.ass",
            "ass",
            "双语特效字幕",
            True,
        ),
        (
            2,
            "逻辑与物理严格解耦",
            "演示 MediaItem 与 MediaFile 分离后，多版本聚合与洗版均不丢失播放进度。",
            "mock:file:demo_s01e02",
            "CloudEmby.Demo.S01E02.1080p.H264.mp4",
            "mp4",
            "1080p",
            "H264",
            "AAC",
            get_mock_video_size("mock:file:demo_s01e02", mock_media_dir=mock_media_dir),
            "mock:sub:demo_s01e02_srt",
            "CloudEmby.Demo.S01E02.chs.srt",
            "srt",
            "简体中文",
            True,
        ),
        (
            3,
            "海报与字幕本地缓存",
            "演示服务端流式代理拉取、编码转 UTF-8 与 sha256 原子磁盘缓存。",
            "mock:file:demo_s01e03",
            "CloudEmby.Demo.S01E03.2160p.HEVC.mkv",
            "mkv",
            "2160p",
            "HEVC",
            "EAC3",
            get_mock_video_size("mock:file:demo_s01e03", mock_media_dir=mock_media_dir),
            "mock:sub:demo_s01e03_srt",
            "CloudEmby.Demo.S01E03.chs.srt",
            "srt",
            "简体中文",
            True,
        ),
    ]

    for (
        ep_num,
        ep_title,
        ep_overview,
        ext_id,
        file_name,
        container,
        resolution,
        v_codec,
        a_codec,
        size,
        sub_ext_id,
        sub_name,
        sub_codec,
        sub_title,
        sub_default,
    ) in episodes_spec:
        ep = MediaItem(
            library_id=tv_lib.id,
            item_type="Episode",
            match_key=f"episode:{series.id}:s01e{ep_num:02d}",
            match_source="filename",
            is_available=True,
            parent_id=season.id,
            series_id=series.id,
            title=ep_title,
            sort_title=f"0001{ep_num:04d}",
            overview=ep_overview,
            year=2025,
            season_number=1,
            episode_number=ep_num,
            runtime_ticks=mock_runtime,
            runtime_source="mock",
            still_path=f"mock://episode/cloudemby-demo-s01e{ep_num:02d}/still",
            image_tag=f"mock-demo-e{ep_num:02d}-v2",
            date_added=now,
        )
        session.add(ep)
        await session.flush()

        mf = MediaFile(
            media_item_id=ep.id,
            drive_account_id=mock_account.id,
            library_mount_id=tv_mount.id,
            drive_type="mock",
            external_file_id=ext_id,
            external_file_id_hash=sha256_hex(ext_id),
            pick_code=f"mock_s01e{ep_num:02d}",
            file_name=file_name,
            file_path=f"/TVShows/CloudEmby Demo Series (2025)/Season 1/{file_name}",
            parent_dir_path="/TVShows/CloudEmby Demo Series (2025)/Season 1",
            file_size=size,
            container=container,
            resolution=resolution,
            video_codec=v_codec,
            audio_codec=a_codec,
            hdr_type=None,
            runtime_ticks=mock_runtime,
            scrape_status="parsed",
            is_available=True,
        )
        session.add(mf)
        await session.flush()

        session.add(
            MediaSubtitle(
                media_file_id=mf.id,
                drive_account_id=mock_account.id,
                external_file_id=sub_ext_id,
                external_file_id_hash=sha256_hex(sub_ext_id),
                pick_code=f"mock_sub_s01e{ep_num:02d}",
                file_name=sub_name,
                codec=sub_codec,
                language="chi",
                display_title=sub_title,
                is_default=sub_default,
                is_forced=False,
            )
        )

    logger.info(
        "Seeded Mock drive, 2 libraries (movies/tvshows), "
        "1 multi-source movie, and 1 series (3 episodes)."
    )


async def sync_mock_media_metadata(
    session: AsyncSession,
    settings: Settings,
    cipher: CredentialCipher,
) -> None:
    """Idempotently migrate legacy googleapis mock URL and sync mock item metadata."""
    mock_media_dir = settings.resolve_mock_media_dir()
    mock_runtime = seconds_to_ticks(_MOCK_RUNTIME_SECONDS)

    # 1. Migrate legacy googleapis mock_stream_url in system_settings & mock DriveAccount
    url_setting = await session.get(SystemSetting, "mock_stream_url")
    if url_setting is not None and url_setting.value.startswith(_LEGACY_GOOGLEAPIS_PREFIX):
        url_setting.value = ""

    mock_drives = (
        await session.scalars(select(DriveAccount).where(DriveAccount.provider_type == "mock"))
    ).all()
    for mock_drive in mock_drives:
        if not mock_drive.encrypted_credentials:
            continue
        try:
            creds = cipher.decrypt_json(mock_drive.encrypted_credentials)
        except ValueError:
            continue
        raw_url = str(creds.get("mock_stream_url") or "")
        if raw_url.startswith(_LEGACY_GOOGLEAPIS_PREFIX):
            creds["mock_stream_url"] = ""
            mock_drive.encrypted_credentials = cipher.encrypt_json(creds)

    # 2. Sync existing Mock MediaItems (runtime_ticks, *-v2 image_tag, Season 1 poster_path)
    mock_items = (
        await session.scalars(
            select(MediaItem).where(
                MediaItem.poster_path.like("mock://%")
                | MediaItem.still_path.like("mock://%")
                | MediaItem.image_tag.in_(
                    ("mock-bbb-v1", "mock-demo-series-v1", "mock-demo-s1-v1")
                )
            )
        )
    ).all()
    for item in mock_items:
        if item.poster_path == "mock://movie/big-buck-bunny/poster":
            item.runtime_ticks = mock_runtime
            item.image_tag = "mock-bbb-v2"
        elif (
            item.poster_path == "mock://series/cloudemby-demo/poster"
            and item.item_type == "Series"
        ):
            item.runtime_ticks = mock_runtime
            item.image_tag = "mock-demo-series-v2"
        elif item.item_type == "Season" and (
            item.image_tag == "mock-demo-s1-v1"
            or item.poster_path in {
                "mock://series/cloudemby-demo/poster",
                "mock://series/cloudemby-demo/season1",
            }
        ):
            item.poster_path = "mock://series/cloudemby-demo/season1"
            item.image_tag = "mock-demo-s1-v2"
        elif (
            item.item_type == "Episode"
            and item.still_path
            and item.still_path.startswith("mock://episode/cloudemby-demo-s01e")
        ):
            ep_no = item.episode_number or 1
            item.runtime_ticks = mock_runtime
            item.image_tag = f"mock-demo-e{ep_no:02d}-v2"

    # 3. Sync existing Mock MediaFiles (real disk size & 30s runtime_ticks)
    mock_files = (
        await session.scalars(
            select(MediaFile).where(
                MediaFile.drive_type == "mock",
                MediaFile.external_file_id.in_(tuple(MOCK_VIDEO_FILENAMES.keys())),
            )
        )
    ).all()
    for mf in mock_files:
        mf.file_size = get_mock_video_size(mf.external_file_id, mock_media_dir=mock_media_dir)
        mf.runtime_ticks = mock_runtime


async def seed_initial_data(
    session: AsyncSession,
    settings: Settings,
    cipher: CredentialCipher,
) -> None:
    """Idempotently initialize settings, bootstrap admin user, and optional Mock libraries."""
    await _ensure_system_settings(session, settings)
    await _ensure_initial_admin(session, settings)
    if settings.seed_mock:
        await _seed_mock_libraries(session, settings, cipher)
    await sync_mock_media_metadata(session, settings, cipher)
    await session.commit()
