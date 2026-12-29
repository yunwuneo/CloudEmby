"""Comprehensive Emby protocol compatibility tests (Rex & Infuse direct-play loop)."""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import respx
from conftest import (
    TEST_ADMIN_PASSWORD,
    TEST_ADMIN_USERNAME,
    EmbySession,
)
from fastapi import FastAPI
from PIL import Image
from sqlalchemy import select

from cloudemby.config import Settings
from cloudemby.core.security import CredentialCipher
from cloudemby.core.text import sha256_hex
from cloudemby.core.ticks import seconds_to_ticks
from cloudemby.db.models import (
    DriveAccount,
    Library,
    MediaFile,
    MediaItem,
    MediaSubtitle,
    SystemSetting,
    User,
    UserPlayState,
)
from cloudemby.scanner.seed import seed_initial_data


async def _get_seeded_ids(async_client: httpx.AsyncClient, emby: EmbySession) -> dict[str, Any]:
    views_resp = await async_client.get(f"/emby/Users/{emby.user_id}/Views", headers=emby.headers)
    assert views_resp.status_code == 200
    views = views_resp.json()["Items"]
    movies_lib = next(v for v in views if v["CollectionType"] == "movies")
    tv_lib = next(v for v in views if v["CollectionType"] == "tvshows")

    movies_resp = await async_client.get(
        f"/emby/Users/{emby.user_id}/Items",
        params={"ParentId": movies_lib["Id"], "IncludeItemTypes": "Movie"},
        headers=emby.headers,
    )
    assert movies_resp.status_code == 200
    movie = movies_resp.json()["Items"][0]

    series_resp = await async_client.get(
        f"/emby/Users/{emby.user_id}/Items",
        params={"ParentId": tv_lib["Id"], "IncludeItemTypes": "Series"},
        headers=emby.headers,
    )
    assert series_resp.status_code == 200
    series = series_resp.json()["Items"][0]

    eps_resp = await async_client.get(
        f"/emby/Shows/{series['Id']}/Episodes",
        headers=emby.headers,
    )
    assert eps_resp.status_code == 200
    episodes = eps_resp.json()["Items"]

    return {
        "movies_lib": movies_lib,
        "tv_lib": tv_lib,
        "movie": movie,
        "series": series,
        "episodes": episodes,
    }


async def test_emby_dual_prefix_case_insensitivity_and_four_way_auth(
    async_client: httpx.AsyncClient,
    emby_session: EmbySession,
) -> None:
    # Dual prefix & mixed casing on /System/Ping
    for path in ("/EMBY/system/PING", "/system/ping", "/emby/System/Ping"):
        resp = await async_client.get(path)
        assert resp.status_code == 200
        assert resp.headers["content-type"].startswith("text/plain")
        assert resp.text == "Emby Server"

    # Case-insensitive query params (parentId/ParentId, api_key/Api_Key)
    ids = await _get_seeded_ids(async_client, emby_session)
    movies_lib_id = ids["movies_lib"]["Id"]

    r_mixed_qs = await async_client.get(
        f"/users/{emby_session.user_id}/items",
        params={"parentId": movies_lib_id, "Api_Key": emby_session.token},
    )
    assert r_mixed_qs.status_code == 200
    assert r_mixed_qs.json()["TotalRecordCount"] == 1

    # All 4 authentication channels must succeed
    auth_variants = [
        ({"X-Emby-Token": emby_session.token}, {}),
        (
            {
                "Authorization": (
                    f'MediaBrowser Client="Infuse-Direct", Device="Apple TV", '
                    f'DeviceId="atv-1", Version="8.0.5", Token="{emby_session.token}"'
                )
            },
            {},
        ),
        (
            {
                "X-Emby-Authorization": (
                    f'MediaBrowser Client="Rex", Device="iPhone", '
                    f'DeviceId="rex-1", Version="2.0", Token="{emby_session.token}"'
                )
            },
            {},
        ),
        ({}, {"api_key": emby_session.token}),
    ]
    for headers, params in auth_variants:
        resp = await async_client.get(
            f"/emby/Users/{emby_session.user_id}/Views",
            headers=headers,
            params=params,
        )
        assert resp.status_code == 200, f"Failed for headers={headers} params={params}"

    # Invalid token or missing token must return 401
    r_bad = await async_client.get(
        f"/emby/Users/{emby_session.user_id}/Views",
        headers={"X-Emby-Token": "definitely-invalid-token"},
    )
    assert r_bad.status_code == 401
    r_missing = await async_client.get(f"/emby/Users/{emby_session.user_id}/Views")
    assert r_missing.status_code == 401


async def test_emby_full_browsing_flow_and_public_users_toggle(
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    emby_session: EmbySession,
) -> None:
    # /System/Info/Public returns stable persisted ServerId
    pub1 = await async_client.get("/emby/System/Info/Public")
    pub2 = await async_client.get("/System/Info/Public")
    assert pub1.status_code == 200
    assert pub1.json()["Id"] == pub2.json()["Id"] == emby_session.server_id

    # /Users/Public enabled by default
    users_pub = await async_client.get("/emby/Users/Public")
    assert users_pub.status_code == 200
    assert any(u["Name"] == TEST_ADMIN_USERNAME for u in users_pub.json())

    # Toggle enable_public_users off via admin settings
    cur_settings = (await async_client.get("/api/admin/settings", headers=admin_headers)).json()
    upd = await async_client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "server_name": cur_settings["server_name"],
            "enable_public_users": False,
            "mock_stream_url": cur_settings["mock_stream_url"],
            "redirect_cache_ttl": cur_settings["redirect_cache_ttl"],
        },
    )
    assert upd.status_code == 200
    users_pub_off = await async_client.get("/emby/Users/Public")
    assert users_pub_off.status_code == 200
    assert users_pub_off.json() == []

    # AuthenticateByName with Pw field
    login_resp = await async_client.post(
        "/Users/AuthenticateByName",
        json={"Username": TEST_ADMIN_USERNAME, "Pw": TEST_ADMIN_PASSWORD},
    )
    assert login_resp.status_code == 200
    assert login_resp.json()["AccessToken"]

    # Views -> Items (filter/search/sort/paginate) -> Latest (bare array)
    # -> Seasons -> Episodes -> Detail
    ids = await _get_seeded_ids(async_client, emby_session)
    movie_id = ids["movie"]["Id"]
    series_id = ids["series"]["Id"]

    search_resp = await async_client.get(
        f"/emby/Users/{emby_session.user_id}/Items",
        params={
            "SearchTerm": "Big Buck",
            "SortBy": "SortName",
            "SortOrder": "Ascending",
            "Limit": 10,
        },
        headers=emby_session.headers,
    )
    assert search_resp.status_code == 200
    assert search_resp.json()["TotalRecordCount"] == 1

    latest_resp = await async_client.get(
        f"/emby/Users/{emby_session.user_id}/Items/Latest",
        params={"ParentId": ids["movies_lib"]["Id"]},
        headers=emby_session.headers,
    )
    assert latest_resp.status_code == 200
    latest_data = latest_resp.json()
    assert isinstance(latest_data, list)  # bare JSON array per Emby spec
    assert len(latest_data) == 1

    seasons_resp = await async_client.get(
        f"/emby/Shows/{series_id}/Seasons",
        headers=emby_session.headers,
    )
    assert seasons_resp.status_code == 200
    assert seasons_resp.json()["TotalRecordCount"] == 1

    assert len(ids["episodes"]) == 3

    detail_resp = await async_client.get(
        f"/emby/Users/{emby_session.user_id}/Items/{movie_id}",
        headers=emby_session.headers,
    )
    assert detail_resp.status_code == 200
    assert detail_resp.json()["Id"] == movie_id
    assert len(detail_resp.json()["MediaSources"]) == 2


@respx.mock
async def test_playback_info_no_upstream_call_and_302_ua_scoped_cache(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    emby_session: EmbySession,
) -> None:
    openlist_base = "http://openlist.playback:5244"
    fs_get_calls: list[str | None] = []

    def _fs_get_handler(request: httpx.Request) -> httpx.Response:
        ua = request.headers.get("user-agent")
        fs_get_calls.append(ua)
        tag = "infuse" if ua and "Infuse" in ua else "rex"
        return httpx.Response(
            200,
            json={
                "code": 200,
                "data": {
                    "raw_url": f"https://cdn.example.com/{tag}/matrix.mkv?sig={len(fs_get_calls)}"
                },
            },
        )

    respx.post(f"{openlist_base}/api/fs/get").mock(side_effect=_fs_get_handler)

    # Seed an OpenList movie with 2 external subtitles directly into DB
    cipher: CredentialCipher = app.state.cipher
    async with app.state.session_factory() as session:
        lib = await session.scalar(select(Library).where(Library.collection_type == "movies"))
        assert lib is not None
        drive = DriveAccount(
            name="Playback OpenList",
            provider_type="openlist",
            base_url=openlist_base,
            encrypted_credentials=cipher.encrypt_json({"auth_mode": "token", "token": "tok-pb"}),
            rate_limit_qps=50.0,
        )
        session.add(drive)
        await session.flush()

        movie = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="name:the matrix:1999",
            title="The Matrix",
            sort_title="the matrix",
            year=1999,
            runtime_ticks=seconds_to_ticks(8160),
            runtime_source="tmdb",
        )
        session.add(movie)
        await session.flush()

        mf = MediaFile(
            media_item_id=movie.id,
            drive_account_id=drive.id,
            drive_type="openlist",
            external_file_id="/Movies/Matrix.mkv",
            external_file_id_hash=sha256_hex("/Movies/Matrix.mkv"),
            file_name="The.Matrix.1999.2160p.HEVC.mkv",
            file_path="/Movies/Matrix.mkv",
            parent_dir_path="/Movies",
            file_size=123456,
            container="mkv",
            resolution="2160p",
            video_codec="HEVC",
            is_available=True,
        )
        session.add(mf)
        await session.flush()

        sub1 = MediaSubtitle(
            media_file_id=mf.id,
            drive_account_id=drive.id,
            external_file_id="/Movies/Matrix.chs.srt",
            external_file_id_hash=sha256_hex("/Movies/Matrix.chs.srt"),
            file_name="The.Matrix.1999.chs.srt",
            codec="srt",
            language="chi",
            display_title="简体中文",
            is_default=True,
        )
        sub2 = MediaSubtitle(
            media_file_id=mf.id,
            drive_account_id=drive.id,
            external_file_id="/Movies/Matrix.eng.srt",
            external_file_id_hash=sha256_hex("/Movies/Matrix.eng.srt"),
            file_name="The.Matrix.1999.eng.srt",
            codec="srt",
            language="eng",
            display_title="English",
        )
        session.add_all([sub1, sub2])
        await session.commit()
        movie_id = movie.id
        source_id = mf.id

    # PlaybackInfo GET & POST (with and without DeviceProfile) MUST NOT call /api/fs/get
    for method, payload in (
        ("GET", None),
        ("POST", {}),
        ("POST", {"DeviceProfile": {"MaxStreamingBitrate": 100000000}}),
    ):
        resp = await async_client.request(
            method,
            f"/emby/Items/{movie_id}/PlaybackInfo",
            headers=emby_session.headers,
            json=payload,
        )
        assert resp.status_code == 200
        ms_list = resp.json()["MediaSources"]
        assert len(ms_list) == 1
        ms = ms_list[0]
        assert ms["SupportsDirectPlay"] is True
        assert ms["SupportsDirectStream"] is True
        assert ms["SupportsTranscoding"] is False
        assert ms["CanDownload"] is True
        assert f"/Videos/{movie_id}/stream.mkv" in ms["DirectStreamUrl"]
        subs = [s for s in ms["MediaStreams"] if s["Type"] == "Subtitle"]
        assert [s["Index"] for s in subs] == [2, 3]
        assert all(f"api_key={emby_session.token}" in s["DeliveryUrl"] for s in subs)

    assert fs_get_calls == []  # ZERO upstream calls during PlaybackInfo!

    # Stream & Download GET/HEAD with Infuse vs Rex UA -> separate caches, never cross-linked
    infuse_headers = {**emby_session.headers, "User-Agent": "Infuse-Direct/8.0.5"}
    rex_headers = {**emby_session.headers, "User-Agent": "Rex/2.1.0"}

    r_inf1 = await async_client.get(
        f"/emby/Videos/{movie_id}/stream.mkv",
        params={"MediaSourceId": source_id},
        headers=infuse_headers,
    )
    assert r_inf1.status_code == 302
    assert r_inf1.headers["cache-control"] == "no-store, no-cache, must-revalidate"
    inf_url = r_inf1.headers["location"]
    assert "/infuse/" in inf_url

    # Second call (HEAD) with same Infuse UA hits cache (no extra /api/fs/get)
    r_inf2 = await async_client.head(
        f"/Videos/{movie_id}/stream",
        params={"MediaSourceId": source_id},
        headers=infuse_headers,
    )
    assert r_inf2.status_code == 302
    assert r_inf2.headers["location"] == inf_url
    assert r_inf2.content == b""

    # Download with Rex UA gets a distinct cached link
    r_rex1 = await async_client.get(
        f"/emby/Items/{movie_id}/Download",
        params={"MediaSourceId": source_id},
        headers=rex_headers,
    )
    assert r_rex1.status_code == 302
    rex_url = r_rex1.headers["location"]
    assert "/rex/" in rex_url
    assert rex_url != inf_url

    # HEAD on Download with Rex UA also hits cache
    r_rex2 = await async_client.head(
        f"/emby/Items/{movie_id}/Download",
        params={"MediaSourceId": source_id},
        headers=rex_headers,
    )
    assert r_rex2.status_code == 302
    assert r_rex2.headers["location"] == rex_url

    assert fs_get_calls == ["Infuse-Direct/8.0.5", "Rex/2.1.0"]

    # Invalid / cross-item MediaSourceId returns 404
    ids = await _get_seeded_ids(async_client, emby_session)
    other_movie_id = ids["movie"]["Id"]
    r_cross = await async_client.get(
        f"/emby/Videos/{other_movie_id}/stream.mkv",
        params={"MediaSourceId": source_id},
        headers=infuse_headers,
    )
    assert r_cross.status_code == 404


@respx.mock
async def test_poster_anonymous_etag_and_subtitle_gbk_to_utf8_proxy(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    emby_session: EmbySession,
) -> None:
    ids = await _get_seeded_ids(async_client, emby_session)
    movie_id = ids["movie"]["Id"]

    # Poster is accessible anonymously with ETag + If-None-Match 304 + nosniff + real PNG
    p1 = await async_client.get(f"/emby/Items/{movie_id}/Images/Primary")
    assert p1.status_code == 200
    assert p1.headers["content-type"] == "image/png"
    assert p1.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert p1.headers["x-content-type-options"] == "nosniff"
    etag = p1.headers["etag"]
    assert etag

    p2 = await async_client.get(
        f"/emby/Items/{movie_id}/Images/Primary",
        headers={"If-None-Match": etag},
    )
    assert p2.status_code == 304

    # Scaled PNG via maxWidth query param returns valid resized PNG with distinct ETag
    p_scaled = await async_client.get(
        f"/emby/Items/{movie_id}/Images/Primary",
        params={"maxWidth": "342"},
    )
    assert p_scaled.status_code == 200
    assert p_scaled.headers["content-type"] == "image/png"
    assert p_scaled.content.startswith(b"\x89PNG\r\n\x1a\n")
    assert p_scaled.headers["etag"] != etag
    with Image.open(io.BytesIO(p_scaled.content)) as scaled_img:
        assert scaled_img.width == 342
        assert scaled_img.height == 513

    # Seed an OpenList item with a GBK-encoded external subtitle
    openlist_base = "http://openlist.subs:5244"
    gbk_text = "1\n00:00:01,000 --> 00:00:03,000\n你好，世界！GBK 字幕转码测试\n"
    gbk_bytes = gbk_text.encode("gbk")

    respx.post(f"{openlist_base}/api/fs/get").mock(
        return_value=httpx.Response(
            200,
            json={"code": 200, "data": {"raw_url": "https://cdn.example.com/sub-gbk.srt"}},
        )
    )
    respx.get("https://cdn.example.com/sub-gbk.srt").mock(
        return_value=httpx.Response(200, content=gbk_bytes)
    )

    cipher: CredentialCipher = app.state.cipher
    async with app.state.session_factory() as session:
        lib = await session.scalar(select(Library).where(Library.collection_type == "movies"))
        assert lib is not None
        drive = DriveAccount(
            name="Subs OpenList",
            provider_type="openlist",
            base_url=openlist_base,
            encrypted_credentials=cipher.encrypt_json({"auth_mode": "token", "token": "tok-sub"}),
            rate_limit_qps=50.0,
        )
        session.add(drive)
        await session.flush()

        movie = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="name:gbk demo:2024",
            title="GBK Demo",
            sort_title="gbk demo",
            year=2024,
        )
        session.add(movie)
        await session.flush()

        mf = MediaFile(
            media_item_id=movie.id,
            drive_account_id=drive.id,
            drive_type="openlist",
            external_file_id="/Movies/gbk.mkv",
            external_file_id_hash=sha256_hex("/Movies/gbk.mkv"),
            file_name="gbk.mkv",
            file_path="/Movies/gbk.mkv",
            parent_dir_path="/Movies",
            container="mkv",
            is_available=True,
        )
        session.add(mf)
        await session.flush()

        sub = MediaSubtitle(
            media_file_id=mf.id,
            drive_account_id=drive.id,
            external_file_id="/Movies/gbk.chs.srt",
            external_file_id_hash=sha256_hex("/Movies/gbk.chs.srt"),
            file_name="gbk.chs.srt",
            codec="srt",
            language="chi",
            display_title="简体中文",
            is_default=True,
        )
        session.add(sub)
        await session.commit()
        sub_movie_id = movie.id
        sub_source_id = mf.id

    sub_path = f"/emby/Videos/{sub_movie_id}/{sub_source_id}/Subtitles/2/Stream.srt"

    # Unauthenticated subtitle request must return 401
    r_unauth = await async_client.get(sub_path)
    assert r_unauth.status_code == 401

    # Authenticated with api_key returns UTF-8 transcoded content + nosniff
    r_sub = await async_client.get(sub_path, params={"api_key": emby_session.token})
    assert r_sub.status_code == 200
    assert r_sub.headers["x-content-type-options"] == "nosniff"
    assert "utf-8" in r_sub.headers["content-type"].lower()
    assert r_sub.content.decode("utf-8") == gbk_text


async def test_progress_resume_completion_nextup_isolation_and_favorites(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    emby_session: EmbySession,
) -> None:
    ids = await _get_seeded_ids(async_client, emby_session)
    movie = ids["movie"]
    movie_id = movie["Id"]
    movie_runtime = movie["RunTimeTicks"]
    series_id = ids["series"]["Id"]
    ep1, ep2 = ids["episodes"][0], ids["episodes"][1]

    # Playing -> Progress (50%) -> Resume hit
    assert (
        await async_client.post(
            "/emby/Sessions/Playing",
            headers=emby_session.headers,
            json={"ItemId": movie_id, "PositionTicks": 0},
        )
    ).status_code == 204

    half_ticks = int(movie_runtime * 0.5)
    assert (
        await async_client.post(
            "/emby/Sessions/Playing/Progress",
            headers=emby_session.headers,
            json={"ItemId": movie_id, "PositionTicks": half_ticks},
        )
    ).status_code == 204

    resume = await async_client.get(
        f"/emby/Users/{emby_session.user_id}/Items/Resume",
        headers=emby_session.headers,
    )
    assert resume.status_code == 200
    assert any(item["Id"] == movie_id for item in resume.json()["Items"])

    # Report >= 90% on trusted mock runtime -> auto-marked Played & breakpoint cleared
    ninety_pct = int(movie_runtime * 0.92)
    assert (
        await async_client.post(
            "/emby/Sessions/Playing/Progress",
            headers=emby_session.headers,
            json={"ItemId": movie_id, "PositionTicks": ninety_pct},
        )
    ).status_code == 204

    detail = (
        await async_client.get(
            f"/emby/Users/{emby_session.user_id}/Items/{movie_id}",
            headers=emby_session.headers,
        )
    ).json()
    assert detail["UserData"]["Played"] is True
    assert detail["UserData"]["PlaybackPositionTicks"] == 0

    # Estimated runtime item must NOT auto-complete at >= 90%
    async with app.state.session_factory() as session:
        lib = await session.scalar(select(Library).where(Library.collection_type == "movies"))
        assert lib is not None
        est_movie = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="name:estimated film:2025",
            title="Estimated Film",
            sort_title="estimated film",
            runtime_ticks=seconds_to_ticks(6000),
            runtime_source="estimated",
        )
        session.add(est_movie)
        await session.commit()
        est_id = est_movie.id

    await async_client.post(
        "/emby/Sessions/Playing/Progress",
        headers=emby_session.headers,
        json={"ItemId": est_id, "PositionTicks": seconds_to_ticks(5800)},
    )
    est_detail = (
        await async_client.get(
            f"/emby/Users/{emby_session.user_id}/Items/{est_id}",
            headers=emby_session.headers,
        )
    ).json()
    assert est_detail["UserData"]["Played"] is False
    assert est_detail["UserData"]["PlaybackPositionTicks"] == seconds_to_ticks(5800)

    # Complete EP1 -> NextUp advances to EP2 & UnplayedItemCount decrements (2)
    await async_client.post(
        "/emby/Sessions/Playing/Stopped",
        headers=emby_session.headers,
        json={"ItemId": ep1["Id"], "PositionTicks": int(ep1["RunTimeTicks"] * 0.95)},
    )

    nextup1 = (await async_client.get("/emby/Shows/NextUp", headers=emby_session.headers)).json()
    assert len(nextup1["Items"]) == 1
    assert nextup1["Items"][0]["Id"] == ep2["Id"]

    nextup_section = (
        await async_client.get(
            f"/emby/Users/{emby_session.user_id}/Sections/nextup/Items",
            headers=emby_session.headers,
        )
    ).json()
    assert nextup_section["Items"][0]["Id"] == ep2["Id"]

    series_admin = (
        await async_client.get(
            f"/emby/Users/{emby_session.user_id}/Items/{series_id}",
            headers=emby_session.headers,
        )
    ).json()
    assert series_admin["UserData"]["UnplayedItemCount"] == 2

    # Second user sees isolated UnplayedItemCount == 3
    u2_resp = await async_client.post(
        "/api/admin/users",
        headers=admin_headers,
        json={"username": "bob", "password": "BobPassword123!", "is_admin": False},
    )
    assert u2_resp.status_code == 201
    bob_login = (
        await async_client.post(
            "/emby/Users/AuthenticateByName",
            json={"Username": "bob", "Pw": "BobPassword123!"},
        )
    ).json()
    bob_headers = {"X-Emby-Token": bob_login["AccessToken"]}
    bob_series = (
        await async_client.get(
            f"/emby/Users/{bob_login['User']['Id']}/Items/{series_id}",
            headers=bob_headers,
        )
    ).json()
    assert bob_series["UserData"]["UnplayedItemCount"] == 3

    # PlayedItems & FavoriteItems toggle
    fav_on = await async_client.post(
        f"/emby/Users/{emby_session.user_id}/FavoriteItems/{movie_id}",
        headers=emby_session.headers,
    )
    assert fav_on.status_code == 200
    assert fav_on.json()["IsFavorite"] is True

    fav_off = await async_client.delete(
        f"/emby/Users/{emby_session.user_id}/FavoriteItems/{movie_id}",
        headers=emby_session.headers,
    )
    assert fav_off.status_code == 200
    assert fav_off.json()["IsFavorite"] is False

    unplayed = await async_client.delete(
        f"/emby/Users/{emby_session.user_id}/PlayedItems/{movie_id}",
        headers=emby_session.headers,
    )
    assert unplayed.status_code == 200
    assert unplayed.json()["Played"] is False

    played = await async_client.post(
        f"/emby/Users/{emby_session.user_id}/PlayedItems/{movie_id}",
        headers=emby_session.headers,
    )
    assert played.status_code == 200
    assert played.json()["Played"] is True


async def test_edge_fallbacks_and_strict_root_boundary_isolation(
    async_client: httpx.AsyncClient,
    emby_session: EmbySession,
) -> None:
    ids = await _get_seeded_ids(async_client, emby_session)
    movie_id = ids["movie"]["Id"]

    ok_or_no_content = {200, 204}
    for method, path in (
        ("GET", f"/emby/Items/{movie_id}/Similar"),
        ("GET", f"/emby/Items/{movie_id}/ThemeMedia"),
        ("GET", f"/emby/Users/{emby_session.user_id}/Items/{movie_id}/Intros"),
        ("GET", f"/emby/Users/{emby_session.user_id}/Items/{movie_id}/SpecialFeatures"),
        ("POST", "/emby/Sessions/Capabilities"),
        ("GET", "/emby/DisplayPreferences/usersettings"),
        ("POST", "/emby/DisplayPreferences/usersettings"),
    ):
        resp = await async_client.request(method, path, headers=emby_session.headers)
        assert resp.status_code in ok_or_no_content, f"{method} {path} returned {resp.status_code}"

    # /emby/UnknownPath requires auth (401 unauth, 200/204 authed)
    assert (await async_client.get("/emby/UnknownPath")).status_code == 401
    r_unk = await async_client.get("/emby/UnknownPath", headers=emby_session.headers)
    assert r_unk.status_code in ok_or_no_content

    # Root boundaries MUST strictly return 404 (never swallowed by Emby catch-all)
    assert (await async_client.get("/api/admin/does-not-exist")).status_code == 404
    assert (await async_client.get("/unknown-root")).status_code == 404


async def test_mock_media_range_requests_and_dynamic_302_host(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    admin_headers: dict[str, str],
    emby_session: EmbySession,
) -> None:
    mock_videos_dir = Path(__file__).resolve().parents[1] / "assets" / "mock-media" / "videos"
    mp4_bytes = (mock_videos_dir / "bbb_1080p.mp4").read_bytes()
    mkv_bytes = (mock_videos_dir / "bbb_2160p.mkv").read_bytes()

    # GET & HEAD for MP4 and MKV
    r_mp4_head = await async_client.head("/mock-media/bbb_1080p.mp4")
    assert r_mp4_head.status_code == 200
    assert r_mp4_head.headers["content-type"] == "video/mp4"
    assert r_mp4_head.headers["accept-ranges"] == "bytes"
    assert r_mp4_head.headers["content-length"] == str(len(mp4_bytes))
    assert r_mp4_head.content == b""

    r_mkv_get = await async_client.get("/mock-media/bbb_2160p.mkv")
    assert r_mkv_get.status_code == 200
    assert r_mkv_get.headers["content-type"] == "video/x-matroska"
    assert r_mkv_get.content == mkv_bytes

    # Byte-range requests (206 Partial Content) & out-of-bounds (416) & traversal (404)
    r_range = await async_client.get(
        "/mock-media/bbb_1080p.mp4",
        headers={"Range": "bytes=0-1023"},
    )
    assert r_range.status_code == 206
    assert r_range.headers["content-range"] == f"bytes 0-1023/{len(mp4_bytes)}"
    assert r_range.headers["content-length"] == "1024"
    assert r_range.content == mp4_bytes[:1024]

    r_suffix = await async_client.get(
        "/mock-media/bbb_2160p.mkv",
        headers={"Range": "bytes=-256"},
    )
    assert r_suffix.status_code == 206
    assert r_suffix.content == mkv_bytes[-256:]

    r_oob = await async_client.get(
        "/mock-media/bbb_1080p.mp4",
        headers={"Range": f"bytes={len(mp4_bytes) + 100}-"},
    )
    assert r_oob.status_code == 416
    assert r_oob.headers["content-range"] == f"bytes */{len(mp4_bytes)}"

    for bad_path in (
        "/mock-media/..%2f..%2fpyproject.toml",
        "/mock-media/does_not_exist.mp4",
    ):
        assert (await async_client.get(bad_path)).status_code == 404

    # Clear mock_stream_url via admin settings -> switches to built-in /mock-media/*
    cur = (await async_client.get("/api/admin/settings", headers=admin_headers)).json()
    upd = await async_client.put(
        "/api/admin/settings",
        headers=admin_headers,
        json={
            "server_name": cur["server_name"],
            "enable_public_users": cur["enable_public_users"],
            "mock_stream_url": "",
            "redirect_cache_ttl": cur["redirect_cache_ttl"],
        },
    )
    assert upd.status_code == 200
    assert upd.json()["mock_stream_url"] == ""

    ids = await _get_seeded_ids(async_client, emby_session)
    movie = ids["movie"]
    movie_id = movie["Id"]
    mp4_source = next(s for s in movie["MediaSources"] if s["Container"] == "mp4")

    # Request with custom Host + X-Forwarded-* dynamically builds absolute 302 Location
    redir_lan = await async_client.get(
        f"/emby/Videos/{movie_id}/stream.mp4",
        params={"MediaSourceId": mp4_source["Id"]},
        headers={
            **emby_session.headers,
            "Host": "192.168.31.208:8096",
            "User-Agent": "Rex/2.1.0",
        },
    )
    assert redir_lan.status_code == 302
    assert redir_lan.headers["location"] == "http://192.168.31.208:8096/mock-media/bbb_1080p.mp4"

    # Following the path against our ASGI server yields real video bytes
    followed = await async_client.get("/mock-media/bbb_1080p.mp4")
    assert followed.status_code == 200
    assert followed.content == mp4_bytes

    redir_proxy = await async_client.get(
        f"/emby/Videos/{movie_id}/stream.mp4",
        params={"MediaSourceId": mp4_source["Id"]},
        headers={
            **emby_session.headers,
            "X-Forwarded-Proto": "https",
            "X-Forwarded-Host": "emby.example.com",
            "User-Agent": "Infuse-Direct/8.0.5",
        },
    )
    assert redir_proxy.status_code == 302
    assert redir_proxy.headers["location"] == "https://emby.example.com/mock-media/bbb_1080p.mp4"


async def test_emby_ids_provider_ids_and_sort_by_compat(
    app: FastAPI,
    async_client: httpx.AsyncClient,
    emby_session: EmbySession,
) -> None:
    now = datetime(2026, 5, 1, 12, 0, 0, tzinfo=UTC)
    async with app.state.session_factory() as session:
        lib = await session.scalar(select(Library).where(Library.collection_type == "movies"))
        assert lib is not None
        m_alpha = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="tmdb:253797",
            title="Alpha Provider Movie",
            sort_title="alpha provider movie",
            tmdb_id=253797,
            imdb_id="tt36200170",
            date_added=now - timedelta(days=3),
            is_available=True,
        )
        m_beta = MediaItem(
            library_id=lib.id,
            item_type="Movie",
            match_key="tmdb:991122",
            title="Beta Newer Movie",
            sort_title="beta newer movie",
            tmdb_id=991122,
            imdb_id="tt9911220",
            date_added=now,
            is_available=True,
        )
        session.add_all([m_alpha, m_beta])
        await session.flush()
        session.add_all(
            [
                UserPlayState(
                    user_id=emby_session.user_id,
                    media_item_id=m_alpha.id,
                    played=True,
                    play_count=1,
                    last_played_at=now - timedelta(hours=1),
                ),
                UserPlayState(
                    user_id=emby_session.user_id,
                    media_item_id=m_beta.id,
                    played=False,
                    position_ticks=100,
                    last_played_at=now,
                ),
            ]
        )
        await session.commit()
        alpha_id = m_alpha.id
        beta_id = m_beta.id

    # Ids filter returns only specified items (including episodes)
    ids = await _get_seeded_ids(async_client, emby_session)
    ep1_id = ids["episodes"][0]["Id"]
    r_ids = await async_client.get(
        f"/emby/Users/{emby_session.user_id}/Items",
        params={"Ids": f"{alpha_id},{ep1_id}"},
        headers=emby_session.headers,
    )
    assert r_ids.status_code == 200
    assert {item["Id"] for item in r_ids.json()["Items"]} == {alpha_id, ep1_id}

    # AnyProviderIdEquals exact match & empty on unmatched
    r_prov = await async_client.get(
        f"/emby/Users/{emby_session.user_id}/Items",
        params={"AnyProviderIdEquals": "imdb.tt36200170,tmdb.253797"},
        headers=emby_session.headers,
    )
    assert r_prov.status_code == 200
    assert [item["Id"] for item in r_prov.json()["Items"]] == [alpha_id]

    r_prov_miss = await async_client.get(
        f"/emby/Users/{emby_session.user_id}/Items",
        params={"AnyProviderIdEquals": "imdb.tt0000000,tvdb.12345"},
        headers=emby_session.headers,
    )
    assert r_prov_miss.status_code == 200
    assert r_prov_miss.json()["Items"] == []
    assert r_prov_miss.json()["TotalRecordCount"] == 0

    # SortBy=DateLastContentAdded Descending puts Beta before Alpha
    r_added = await async_client.get(
        f"/emby/Users/{emby_session.user_id}/Items",
        params={
            "Ids": f"{alpha_id},{beta_id}",
            "SortBy": "DateLastContentAdded",
            "SortOrder": "Descending",
        },
        headers=emby_session.headers,
    )
    assert r_added.status_code == 200
    assert [item["Id"] for item in r_added.json()["Items"]] == [beta_id, alpha_id]

    # SortBy=DatePlayed orders by UserPlayState.last_played_at DESC NULLS LAST
    r_played = await async_client.get(
        f"/emby/Users/{emby_session.user_id}/Items",
        params={
            "IncludeItemTypes": "Movie",
            "SortBy": "DatePlayed",
            "SortOrder": "Descending",
        },
        headers=emby_session.headers,
    )
    assert r_played.status_code == 200
    played_ids = [item["Id"] for item in r_played.json()["Items"]]
    assert played_ids[:2] == [beta_id, alpha_id]


async def test_sync_mock_media_metadata_migrates_legacy_googleapis_losslessly(
    tmp_path: Path,
) -> None:
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from cloudemby.db.session import create_async_engine_from_url
    from cloudemby.main import _ensure_schema_sync

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "migrate.db"
    settings = Settings(
        data_dir=data_dir,
        database_url=f"sqlite+aiosqlite:///{db_path}",
        admin_username="admin",
        admin_password="CustomSecretPassword!",
        seed_mock=False,
    )
    assert settings.mock_stream_url == ""

    cipher = CredentialCipher(secret_key="test-migrate-key")
    engine = create_async_engine_from_url(settings.database_url)
    try:
        async with engine.begin() as conn:
            await conn.run_sync(_ensure_schema_sync)

        sf = async_sessionmaker(bind=engine, class_=AsyncSession, expire_on_commit=False)
        async with sf() as session:
            legacy_url = (
                "https://commondatastorage.googleapis.com/gtv-videos-bucket/sample/BigBuckBunny.mp4"
            )
            session.add(SystemSetting(key="mock_stream_url", value=legacy_url))
            admin_user = User(
                username="admin",
                password_hash="custom-preserved-hash",
                is_admin=True,
                is_active=True,
            )
            mock_drive = DriveAccount(
                name="内置 Mock 演示网盘",
                provider_type="mock",
                base_url="mock://local",
                encrypted_credentials=cipher.encrypt_json({"mock_stream_url": legacy_url}),
            )
            openlist_drive = DriveAccount(
                name="User OpenList",
                provider_type="openlist",
                base_url="https://pan.example.com",
                encrypted_credentials=cipher.encrypt_json(
                    {"auth_mode": "token", "token": "ol-tok"}
                ),
            )
            lib = Library(name="电影", collection_type="movies", sort_order=1)
            tv_lib = Library(name="剧集", collection_type="tvshows", sort_order=2)
            session.add_all([admin_user, mock_drive, openlist_drive, lib, tv_lib])
            await session.flush()

            bbb = MediaItem(
                library_id=lib.id,
                item_type="Movie",
                match_key="name:big buck bunny:2008",
                title="Big Buck Bunny",
                sort_title="big buck bunny",
                runtime_ticks=seconds_to_ticks(596),
                runtime_source="mock",
                poster_path="mock://movie/big-buck-bunny/poster",
                backdrop_path="mock://movie/big-buck-bunny/backdrop",
                image_tag="mock-bbb-v1",
            )
            series = MediaItem(
                library_id=tv_lib.id,
                item_type="Series",
                match_key="name:cloudemby demo series:2025",
                title="CloudEmby 演示剧集",
                sort_title="cloudemby demo series",
                runtime_ticks=seconds_to_ticks(596),
                runtime_source="mock",
                poster_path="mock://series/cloudemby-demo/poster",
                image_tag="mock-demo-series-v1",
            )
            session.add_all([bbb, series])
            await session.flush()

            season = MediaItem(
                library_id=tv_lib.id,
                item_type="Season",
                match_key=f"season:{series.id}:1",
                parent_id=series.id,
                series_id=series.id,
                title="第 1 季",
                sort_title="0001",
                season_number=1,
                poster_path="mock://series/cloudemby-demo/poster",
                image_tag="mock-demo-s1-v1",
            )
            ol_movie = MediaItem(
                library_id=lib.id,
                item_type="Movie",
                match_key="name:user film:2024",
                title="User Film",
                sort_title="user film",
                runtime_ticks=seconds_to_ticks(7200),
                runtime_source="tmdb",
            )
            session.add_all([season, ol_movie])
            await session.flush()

            bbb_file = MediaFile(
                media_item_id=bbb.id,
                drive_account_id=mock_drive.id,
                drive_type="mock",
                external_file_id="mock:file:bbb_1080p",
                external_file_id_hash=sha256_hex("mock:file:bbb_1080p"),
                file_name="Big.Buck.Bunny.2008.1080p.H264.mp4",
                file_path="/Movies/bbb.mp4",
                parent_dir_path="/Movies",
                file_size=1_120_450_112,
                runtime_ticks=seconds_to_ticks(596),
            )
            session.add(bbb_file)
            await session.flush()

            play_state = UserPlayState(
                user_id=admin_user.id,
                media_item_id=bbb.id,
                position_ticks=123_000_000,
                played=False,
                is_favorite=True,
            )
            session.add(play_state)
            await session.commit()

            bbb_id = bbb.id
            series_id = series.id
            season_id = season.id
            bbb_file_id = bbb_file.id
            mock_drive_id = mock_drive.id
            ol_drive_id = openlist_drive.id
            ol_movie_id = ol_movie.id
            admin_id = admin_user.id

        # Run seed_initial_data -> triggers sync_mock_media_metadata
        async with sf() as session:
            await seed_initial_data(session, settings, cipher)

        async with sf() as session:
            url_row = await session.get(SystemSetting, "mock_stream_url")
            assert url_row is not None and url_row.value == ""

            md = await session.get(DriveAccount, mock_drive_id)
            assert md is not None
            assert cipher.decrypt_json(md.encrypted_credentials)["mock_stream_url"] == ""

            bbb_after = await session.get(MediaItem, bbb_id)
            assert bbb_after is not None
            assert bbb_after.runtime_ticks == seconds_to_ticks(30)
            assert bbb_after.image_tag == "mock-bbb-v2"

            series_after = await session.get(MediaItem, series_id)
            assert series_after is not None
            assert series_after.runtime_ticks == seconds_to_ticks(30)
            assert series_after.image_tag == "mock-demo-series-v2"

            season_after = await session.get(MediaItem, season_id)
            assert season_after is not None
            assert season_after.poster_path == "mock://series/cloudemby-demo/season1"
            assert season_after.image_tag == "mock-demo-s1-v2"

            mf_after = await session.get(MediaFile, bbb_file_id)
            assert mf_after is not None
            expected_sz = (
                Path(__file__).resolve().parents[1]
                / "assets"
                / "mock-media"
                / "videos"
                / "bbb_1080p.mp4"
            ).stat().st_size
            assert mf_after.file_size == expected_sz
            assert mf_after.runtime_ticks == seconds_to_ticks(30)

            # Admin password, watch progress, and user OpenList drive/items are untouched
            admin_after = await session.get(User, admin_id)
            assert admin_after is not None and admin_after.password_hash == "custom-preserved-hash"
            ps_after = await session.scalar(
                select(UserPlayState).where(
                    UserPlayState.user_id == admin_id,
                    UserPlayState.media_item_id == bbb_id,
                )
            )
            assert ps_after is not None
            assert ps_after.position_ticks == 123_000_000
            assert ps_after.is_favorite is True

            ol_drive_after = await session.get(DriveAccount, ol_drive_id)
            assert ol_drive_after is not None
            assert cipher.decrypt_json(ol_drive_after.encrypted_credentials)["token"] == "ol-tok"
            ol_movie_after = await session.get(MediaItem, ol_movie_id)
            assert ol_movie_after is not None
            assert ol_movie_after.runtime_ticks == seconds_to_ticks(7200)
    finally:
        await engine.dispose()
