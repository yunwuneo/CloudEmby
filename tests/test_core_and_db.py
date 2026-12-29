"""Tests for core utilities (ticks, security, cache, singleflight) and DB constraints."""

from __future__ import annotations

import asyncio
import stat
import time
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby.core.cache import AsyncSingleflight, BoundedTTLCache
from cloudemby.core.security import (
    CredentialCipher,
    generate_token,
    hash_password,
    hash_token,
    mask_secret,
    redact_url,
    verify_password,
)
from cloudemby.core.text import sha256_hex
from cloudemby.core.ticks import (
    TICKS_PER_MILLISECOND,
    TICKS_PER_MINUTE,
    TICKS_PER_SECOND,
    minutes_to_ticks,
    played_percentage,
    seconds_to_ticks,
    ticks_to_seconds,
)
from cloudemby.db.models import (
    DriveAccount,
    Library,
    MediaFile,
    MediaItem,
    MediaSubtitle,
    User,
    UserPlayState,
)
from cloudemby.db.session import create_async_engine_from_url

PROJECT_ROOT = Path(__file__).resolve().parents[1]


# ── Core: .NET Ticks ──────────────────────────────────────────────────────────


def test_ticks_conversion_precision() -> None:
    assert TICKS_PER_SECOND == 10_000_000
    assert TICKS_PER_MILLISECOND == 10_000
    assert TICKS_PER_MINUTE == 600_000_000

    assert seconds_to_ticks(1) == 10_000_000
    assert seconds_to_ticks(596) == 5_960_000_000
    assert seconds_to_ticks(1.5) == 15_000_000
    assert minutes_to_ticks(90) == 54_000_000_000
    assert ticks_to_seconds(5_960_000_000) == pytest.approx(596.0)
    assert ticks_to_seconds(None) == 0.0
    assert ticks_to_seconds(0) == 0.0

    assert played_percentage(9_000_000_000, 10_000_000_000) == pytest.approx(90.0)
    assert played_percentage(12_000_000_000, 10_000_000_000) == 100.0
    assert played_percentage(100, 0) == 0.0
    assert played_percentage(None, 10_000) == 0.0


# ── Core: Security & Redaction ────────────────────────────────────────────────


def test_credential_cipher_roundtrip_and_keyfile_permissions(tmp_path: Path) -> None:
    key_file = tmp_path / "nested" / ".secret_key"
    cipher = CredentialCipher(key_file=key_file)
    assert key_file.is_file()
    mode = stat.S_IMODE(key_file.stat().st_mode)
    assert mode == 0o600

    payload = {
        "auth_mode": "token",
        "token": "openlist-secret-token-xyz",
        "nested": {"中文": "测试凭证"},
    }
    encrypted = cipher.encrypt_json(payload)
    assert "openlist-secret-token-xyz" not in encrypted
    assert cipher.decrypt_json(encrypted) == payload

    # Re-loading from the same key file must decrypt identically
    cipher2 = CredentialCipher(key_file=key_file)
    assert cipher2.decrypt_json(encrypted) == payload

    # Different key must fail decryption
    other_cipher = CredentialCipher(secret_key="different-secret-key")
    with pytest.raises(ValueError, match="Failed to decrypt"):
        other_cipher.decrypt_json(encrypted)


def test_password_token_mask_and_redact() -> None:
    pw = "StrongPass!2026"
    hashed = hash_password(pw)
    assert hashed != pw
    assert verify_password(pw, hashed) is True
    assert verify_password("wrong", hashed) is False
    assert verify_password("", hashed) is False

    raw_token = generate_token(32)
    digest = hash_token(raw_token)
    assert len(digest) == 64
    assert digest != raw_token

    assert mask_secret("abcdef123456") == "••••3456"
    assert mask_secret("ab") == "••••"
    assert mask_secret("") == ""
    assert mask_secret(None) == ""

    redacted = redact_url(
        "https://user:pass@cdn.example.com/d/Movies/demo.mkv?sign=secret123&token=abc#frag"
    )
    assert "user:pass" not in redacted
    assert "secret123" not in redacted
    assert "token=abc" not in redacted
    assert "***@cdn.example.com" in redacted
    assert "sign=%2A%2A%2A" in redacted
    assert "token=%2A%2A%2A" in redacted
    assert "#" not in redacted


# ── Core: BoundedTTLCache & AsyncSingleflight ─────────────────────────────────


def test_bounded_ttl_cache_lru_expiration_and_stats(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_now = [100.0]
    monkeypatch.setattr(time, "monotonic", lambda: fake_now[0])

    cache: BoundedTTLCache[str, str] = BoundedTTLCache(maxsize=2, default_ttl=10.0)
    cache.set("k1", "v1")
    cache.set("k2", "v2")

    # Access k1 so k2 becomes least-recently-used
    assert cache.get("k1") == "v1"
    cache.set("k3", "v3")
    assert cache.get("k2") is None  # evicted
    assert cache.get("k1") == "v1"
    assert cache.get("k3") == "v3"

    # Expire entries after TTL elapses
    fake_now[0] += 11.0
    assert cache.get("k1") is None
    stats = cache.stats()
    assert stats["hits"] == 3
    assert stats["misses"] == 2
    assert stats["evictions"] == 1
    assert stats["expirations"] >= 1
    assert stats["hit_rate"] == pytest.approx(0.6)


async def test_singleflight_coalescing_cancellation_and_no_exception_cache() -> None:
    sf = AsyncSingleflight()
    call_count = 0
    started = asyncio.Event()
    release = asyncio.Event()

    async def upstream_ok() -> str:
        nonlocal call_count
        call_count += 1
        started.set()
        await release.wait()
        return "resolved-url"

    t1 = asyncio.create_task(sf.do(("d1", "f1", "Infuse"), upstream_ok))
    t2 = asyncio.create_task(sf.do(("d1", "f1", "Infuse"), upstream_ok))
    t3 = asyncio.create_task(sf.do(("d1", "f1", "Infuse"), upstream_ok))
    await started.wait()

    # Cancel one waiter; other waiters must still succeed without aborting upstream
    t1.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t1

    release.set()
    r2, r3 = await asyncio.gather(t2, t3)
    assert r2 == "resolved-url"
    assert r3 == "resolved-url"
    assert call_count == 1
    assert sf.inflight_count == 0

    # Exceptions must never be cached
    fail_calls = 0

    async def flaky() -> str:
        nonlocal fail_calls
        fail_calls += 1
        if fail_calls == 1:
            raise RuntimeError("upstream boom")
        return "recovered"

    with pytest.raises(RuntimeError, match="upstream boom"):
        await sf.do("flaky-key", flaky)
    assert await sf.do("flaky-key", flaky) == "recovered"
    assert fail_calls == 2


# ── DB: Alembic, SQLite PRAGMAs, Constraints & Progress Preservation ──────────


async def test_alembic_upgrade_sqlite_pragmas_and_decoupled_constraints(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "alembic_test.db"
    db_url = f"sqlite+aiosqlite:///{db_path}"
    engine = create_async_engine_from_url(db_url)
    try:
        async with engine.begin() as conn:

            def _upgrade(sync_conn: object) -> None:
                alembic_cfg = Config(str(PROJECT_ROOT / "alembic.ini"))
                alembic_cfg.attributes["connection"] = sync_conn
                command.upgrade(alembic_cfg, "head")

            await conn.run_sync(_upgrade)

        session_factory = async_sessionmaker(
            bind=engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
        cipher = CredentialCipher(secret_key="test-db-cipher-key")

        async with session_factory() as session:
            fk_on = await session.scalar(text("PRAGMA foreign_keys"))
            journal_mode = await session.scalar(text("PRAGMA journal_mode"))
            assert fk_on == 1
            assert str(journal_mode).lower() == "wal"

            user = User(username="viewer", password_hash=hash_password("viewer123"))
            lib = Library(name="Movies", collection_type="movies", sort_order=0)
            drive = DriveAccount(
                name="Primary Drive",
                provider_type="openlist",
                base_url="https://pan.example.com",
                encrypted_credentials=cipher.encrypt_json({"auth_mode": "token", "token": "t1"}),
            )
            session.add_all([user, lib, drive])
            await session.flush()

            movie = MediaItem(
                library_id=lib.id,
                item_type="Movie",
                match_key="name:dune:2021",
                title="Dune",
                sort_title="dune",
                year=2021,
                runtime_ticks=seconds_to_ticks(9300),
                runtime_source="tmdb",
            )
            session.add(movie)
            await session.flush()

            # Duplicate (library_id, item_type, match_key) must fail UNIQUE constraint
            dup_movie = MediaItem(
                library_id=lib.id,
                item_type="Movie",
                match_key="name:dune:2021",
                title="Dune Duplicate",
                sort_title="dune duplicate",
            )
            session.add(dup_movie)
            with pytest.raises(IntegrityError):
                await session.flush()
            await session.rollback()

            # Re-fetch ids after rollback and insert valid fixtures
            user = await session.scalar(select(User).where(User.username == "viewer"))
            lib = await session.scalar(select(Library).where(Library.name == "Movies"))
            drive = await session.scalar(
                select(DriveAccount).where(DriveAccount.name == "Primary Drive")
            )
            assert user is None  # rolled back

            user = User(username="viewer", password_hash=hash_password("viewer123"))
            lib = Library(name="Movies", collection_type="movies", sort_order=0)
            drive = DriveAccount(
                name="Primary Drive",
                provider_type="openlist",
                base_url="https://pan.example.com",
                encrypted_credentials=cipher.encrypt_json({"auth_mode": "token", "token": "t1"}),
            )
            session.add_all([user, lib, drive])
            await session.flush()

            movie = MediaItem(
                library_id=lib.id,
                item_type="Movie",
                match_key="name:dune:2021",
                title="Dune",
                sort_title="dune",
                year=2021,
                runtime_ticks=seconds_to_ticks(9300),
                runtime_source="tmdb",
            )
            session.add(movie)
            await session.flush()

            mf_1080 = MediaFile(
                media_item_id=movie.id,
                drive_account_id=drive.id,
                drive_type="openlist",
                external_file_id="/Movies/Dune/Dune.2021.1080p.mkv",
                external_file_id_hash=sha256_hex("/Movies/Dune/Dune.2021.1080p.mkv"),
                file_name="Dune.2021.1080p.mkv",
                file_path="/Movies/Dune/Dune.2021.1080p.mkv",
                parent_dir_path="/Movies/Dune",
                file_size=10_000,
                resolution="1080p",
            )
            mf_4k = MediaFile(
                media_item_id=movie.id,
                drive_account_id=drive.id,
                drive_type="openlist",
                external_file_id="/Movies/Dune/Dune.2021.2160p.mkv",
                external_file_id_hash=sha256_hex("/Movies/Dune/Dune.2021.2160p.mkv"),
                file_name="Dune.2021.2160p.mkv",
                file_path="/Movies/Dune/Dune.2021.2160p.mkv",
                parent_dir_path="/Movies/Dune",
                file_size=30_000,
                resolution="2160p",
            )
            session.add_all([mf_1080, mf_4k])
            await session.flush()

            # Shared sidecar subtitle across two versions of the same movie must NOT conflict
            sub_ext_id = "/Movies/Dune/Dune.2021.chs.srt"
            sub_hash = sha256_hex(sub_ext_id)
            session.add_all(
                [
                    MediaSubtitle(
                        media_file_id=mf_1080.id,
                        drive_account_id=drive.id,
                        external_file_id=sub_ext_id,
                        external_file_id_hash=sub_hash,
                        file_name="Dune.2021.chs.srt",
                        codec="srt",
                        language="chi",
                        display_title="简体中文",
                        is_default=True,
                        is_forced=False,
                    ),
                    MediaSubtitle(
                        media_file_id=mf_4k.id,
                        drive_account_id=drive.id,
                        external_file_id=sub_ext_id,
                        external_file_id_hash=sub_hash,
                        file_name="Dune.2021.chs.srt",
                        codec="srt",
                        language="chi",
                        display_title="简体中文",
                        is_default=True,
                        is_forced=False,
                    ),
                ]
            )

            # UserPlayState linked to logical MediaItem, referencing old 1080p file
            play_state = UserPlayState(
                user_id=user.id,
                media_item_id=movie.id,
                position_ticks=seconds_to_ticks(1800),
                played=False,
                play_count=0,
                is_favorite=True,
                last_media_source_id=mf_1080.id,
            )
            session.add(play_state)
            await session.commit()

            movie_id = movie.id
            user_id = user.id
            mf_1080_id = mf_1080.id
            drive_id = drive.id

        # Simulate replacing/deleting old 1080p file (洗版) -> progress MUST survive
        async with session_factory() as session:
            old_file = await session.get(MediaFile, mf_1080_id)
            assert old_file is not None
            await session.delete(old_file)
            await session.commit()

        async with session_factory() as session:
            st = await session.scalar(
                select(UserPlayState).where(
                    UserPlayState.user_id == user_id,
                    UserPlayState.media_item_id == movie_id,
                )
            )
            assert st is not None
            assert st.position_ticks == seconds_to_ticks(1800)
            assert st.is_favorite is True
            assert st.last_media_source_id is None  # ON DELETE SET NULL

        # Simulate deleting the drive account after detaching physical files -> progress survives
        async with session_factory() as session:
            await session.execute(
                delete(MediaSubtitle).where(MediaSubtitle.drive_account_id == drive_id)
            )
            await session.execute(delete(MediaFile).where(MediaFile.drive_account_id == drive_id))
            drive = await session.get(DriveAccount, drive_id)
            assert drive is not None
            await session.delete(drive)
            await session.commit()

        async with session_factory() as session:
            st = await session.scalar(
                select(UserPlayState).where(
                    UserPlayState.user_id == user_id,
                    UserPlayState.media_item_id == movie_id,
                )
            )
            assert st is not None
            assert st.position_ticks == seconds_to_ticks(1800)
            assert st.is_favorite is True
    finally:
        await engine.dispose()
