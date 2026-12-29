"""Built-in MockDriveProvider for out-of-the-box playback and subtitle testing."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cloudemby.core.text import normalize_drive_path, validate_http_url
from cloudemby.providers.base import (
    CloudDriveProvider,
    ConnectionCheckResult,
    CredentialsUpdatedCallback,
    DirectUrlResult,
    DriveDirRef,
    DriveEntry,
    DriveError,
    DriveFileRef,
)

DEFAULT_MOCK_STREAM_URL = ""

MOCK_VIDEO_FILENAMES: dict[str, str] = {
    "mock:file:bbb_2160p": "bbb_2160p.mkv",
    "mock:file:bbb_1080p": "bbb_1080p.mp4",
    "mock:file:demo_s01e01": "demo_s01e01.mp4",
    "mock:file:demo_s01e02": "demo_s01e02.mp4",
    "mock:file:demo_s01e03": "demo_s01e03.mkv",
}
_DEFAULT_MOCK_VIDEO_FILENAME = "bbb_1080p.mp4"
_DEFAULT_MOCK_VIDEO_FALLBACK_SIZE = 700_000
_PROJECT_ROOT = Path(__file__).resolve().parents[3]


def get_mock_video_size(
    external_file_id: str,
    *,
    mock_media_dir: Path | None = None,
) -> int:
    """Return actual byte size of the bundled mock video file if present on disk."""
    filename = MOCK_VIDEO_FILENAMES.get(external_file_id, _DEFAULT_MOCK_VIDEO_FILENAME)
    roots: list[Path] = []
    if mock_media_dir is not None:
        roots.append(mock_media_dir)
    roots.append(Path.cwd() / "assets" / "mock-media")
    roots.append(_PROJECT_ROOT / "assets" / "mock-media")
    for root in roots:
        candidate = root / "videos" / filename
        if candidate.is_file():
            return candidate.stat().st_size
    return _DEFAULT_MOCK_VIDEO_FALLBACK_SIZE

_SAMPLE_SRT_ZH = """1
00:00:01,000 --> 00:00:05,000
欢迎使用 CloudEmby 轻量级自建网盘媒体服务！

2
00:00:06,000 --> 00:00:11,000
当前播放的是内置 Mock 示例视频，支持多源切换与字幕代理缓存。

3
00:00:12,000 --> 00:00:18,000
您可在 /console 控制台挂载 OpenList 网盘体验真实 302 直链播放。
"""

_SAMPLE_SRT_EN = """1
00:00:01,000 --> 00:00:05,000
Welcome to CloudEmby - lightweight self-hosted cloud drive media server!

2
00:00:06,000 --> 00:00:11,000
You are watching a built-in Mock stream with multi-version & subtitle proxy support.

3
00:00:12,000 --> 00:00:18,000
Open /console to mount your OpenList drive for real 302 direct playback.
"""

_SAMPLE_ASS_ZH = (
    "[Script Info]\n"
    "Title: CloudEmby Bilingual Sample\n"
    "ScriptType: v4.00+\n"
    "PlayResX: 1920\n"
    "PlayResY: 1080\n\n"
    "[V4+ Styles]\n"
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
    "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
    "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
    "Style: Default,Noto Sans CJK SC,48,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,"
    "0,0,0,0,100,100,0,0,1,2,1,2,40,40,36,1\n\n"
    "[Events]\n"
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    "Dialogue: 0,0:00:01.00,0:00:05.00,Default,,0,0,0,,欢迎使用 CloudEmby（双语特效字幕示例）"
    "\\NWelcome to CloudEmby (ASS Proxy Demo)\n"
    "Dialogue: 0,0:00:06.00,0:00:12.00,Default,,0,0,0,,服务端自动检测编码并转为 UTF-8 后缓存。"
    "\\NServer auto-detects encoding and caches as UTF-8.\n"
)

_FIXED_TIME = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)


def _default_mock_tree() -> dict[str, list[DriveEntry]]:
    return {
        "/": [
            DriveEntry(
                external_id="mock:dir:/Movies",
                path="/Movies",
                name="Movies",
                is_dir=True,
                size=0,
                modified_at=_FIXED_TIME,
            ),
            DriveEntry(
                external_id="mock:dir:/TVShows",
                path="/TVShows",
                name="TVShows",
                is_dir=True,
                size=0,
                modified_at=_FIXED_TIME,
            ),
        ],
        "/Movies": [
            DriveEntry(
                external_id="mock:dir:/Movies/Big Buck Bunny (2008)",
                path="/Movies/Big Buck Bunny (2008)",
                name="Big Buck Bunny (2008)",
                is_dir=True,
                size=0,
                modified_at=_FIXED_TIME,
            ),
        ],
        "/Movies/Big Buck Bunny (2008)": [
            DriveEntry(
                external_id="mock:file:bbb_2160p",
                path="/Movies/Big Buck Bunny (2008)/Big.Buck.Bunny.2008.2160p.HEVC.HDR10.mkv",
                name="Big.Buck.Bunny.2008.2160p.HEVC.HDR10.mkv",
                is_dir=False,
                size=get_mock_video_size("mock:file:bbb_2160p"),
                modified_at=_FIXED_TIME,
                pick_code="mock_bbb_2160p",
            ),
            DriveEntry(
                external_id="mock:file:bbb_1080p",
                path="/Movies/Big Buck Bunny (2008)/Big.Buck.Bunny.2008.1080p.H264.mp4",
                name="Big.Buck.Bunny.2008.1080p.H264.mp4",
                is_dir=False,
                size=get_mock_video_size("mock:file:bbb_1080p"),
                modified_at=_FIXED_TIME,
                pick_code="mock_bbb_1080p",
            ),
            DriveEntry(
                external_id="mock:sub:bbb_chs_srt",
                path="/Movies/Big Buck Bunny (2008)/Big.Buck.Bunny.2008.chs.default.srt",
                name="Big.Buck.Bunny.2008.chs.default.srt",
                is_dir=False,
                size=len(_SAMPLE_SRT_ZH.encode("utf-8")),
                modified_at=_FIXED_TIME,
                pick_code="mock_sub_bbb_chs",
            ),
            DriveEntry(
                external_id="mock:sub:bbb_eng_srt",
                path="/Movies/Big Buck Bunny (2008)/Big.Buck.Bunny.2008.eng.srt",
                name="Big.Buck.Bunny.2008.eng.srt",
                is_dir=False,
                size=len(_SAMPLE_SRT_EN.encode("utf-8")),
                modified_at=_FIXED_TIME,
                pick_code="mock_sub_bbb_eng",
            ),
        ],
        "/TVShows": [
            DriveEntry(
                external_id="mock:dir:/TVShows/CloudEmby Demo Series (2025)",
                path="/TVShows/CloudEmby Demo Series (2025)",
                name="CloudEmby Demo Series (2025)",
                is_dir=True,
                size=0,
                modified_at=_FIXED_TIME,
            ),
        ],
        "/TVShows/CloudEmby Demo Series (2025)": [
            DriveEntry(
                external_id="mock:dir:/TVShows/CloudEmby Demo Series (2025)/Season 1",
                path="/TVShows/CloudEmby Demo Series (2025)/Season 1",
                name="Season 1",
                is_dir=True,
                size=0,
                modified_at=_FIXED_TIME,
            ),
        ],
        "/TVShows/CloudEmby Demo Series (2025)/Season 1": [
            DriveEntry(
                external_id="mock:file:demo_s01e01",
                path=(
                    "/TVShows/CloudEmby Demo Series (2025)/Season 1/"
                    "CloudEmby.Demo.S01E01.1080p.H264.mp4"
                ),
                name="CloudEmby.Demo.S01E01.1080p.H264.mp4",
                is_dir=False,
                size=get_mock_video_size("mock:file:demo_s01e01"),
                modified_at=_FIXED_TIME,
                pick_code="mock_s01e01",
            ),
            DriveEntry(
                external_id="mock:sub:demo_s01e01_ass",
                path=(
                    "/TVShows/CloudEmby Demo Series (2025)/Season 1/"
                    "CloudEmby.Demo.S01E01.chs.default.ass"
                ),
                name="CloudEmby.Demo.S01E01.chs.default.ass",
                is_dir=False,
                size=len(_SAMPLE_ASS_ZH.encode("utf-8")),
                modified_at=_FIXED_TIME,
                pick_code="mock_sub_s01e01_ass",
            ),
            DriveEntry(
                external_id="mock:file:demo_s01e02",
                path=(
                    "/TVShows/CloudEmby Demo Series (2025)/Season 1/"
                    "CloudEmby.Demo.S01E02.1080p.H264.mp4"
                ),
                name="CloudEmby.Demo.S01E02.1080p.H264.mp4",
                is_dir=False,
                size=get_mock_video_size("mock:file:demo_s01e02"),
                modified_at=_FIXED_TIME,
                pick_code="mock_s01e02",
            ),
            DriveEntry(
                external_id="mock:sub:demo_s01e02_srt",
                path=(
                    "/TVShows/CloudEmby Demo Series (2025)/Season 1/"
                    "CloudEmby.Demo.S01E02.chs.srt"
                ),
                name="CloudEmby.Demo.S01E02.chs.srt",
                is_dir=False,
                size=len(_SAMPLE_SRT_ZH.encode("utf-8")),
                modified_at=_FIXED_TIME,
                pick_code="mock_sub_s01e02_srt",
            ),
            DriveEntry(
                external_id="mock:file:demo_s01e03",
                path=(
                    "/TVShows/CloudEmby Demo Series (2025)/Season 1/"
                    "CloudEmby.Demo.S01E03.2160p.HEVC.mkv"
                ),
                name="CloudEmby.Demo.S01E03.2160p.HEVC.mkv",
                is_dir=False,
                size=get_mock_video_size("mock:file:demo_s01e03"),
                modified_at=_FIXED_TIME,
                pick_code="mock_s01e03",
            ),
            DriveEntry(
                external_id="mock:sub:demo_s01e03_srt",
                path="/TVShows/CloudEmby Demo Series (2025)/Season 1/CloudEmby.Demo.S01E03.chs.srt",
                name="CloudEmby.Demo.S01E03.chs.srt",
                is_dir=False,
                size=len(_SAMPLE_SRT_ZH.encode("utf-8")),
                modified_at=_FIXED_TIME,
                pick_code="mock_sub_s01e03_srt",
            ),
        ],
    }


def get_mock_subtitle_bytes(file_name_or_id: str) -> bytes:
    """Return built-in UTF-8 bilingual subtitle bytes for mock subtitle files."""
    lowered = file_name_or_id.lower()
    if lowered.endswith(".ass") or "_ass" in lowered:
        return _SAMPLE_ASS_ZH.encode("utf-8")
    if "eng" in lowered or ".en." in lowered:
        return _SAMPLE_SRT_EN.encode("utf-8")
    return _SAMPLE_SRT_ZH.encode("utf-8")


class MockDriveProvider(CloudDriveProvider):
    """In-memory mock cloud drive for testing playback, multi-source, and subtitle caching."""

    provider_type = "mock"

    def __init__(
        self,
        *,
        mock_stream_url: str | None = None,
        stream_urls: dict[str, str] | None = None,
        on_credentials_updated: CredentialsUpdatedCallback | None = None,
        extra: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(on_credentials_updated=on_credentials_updated)
        self._default_stream_url = (mock_stream_url or "").strip()
        self._stream_urls = dict(stream_urls or {})
        self._tree = _default_mock_tree()
        self._extra = extra or {}

    async def test_connection(self) -> ConnectionCheckResult:
        return ConnectionCheckResult(
            ok=True,
            message="Mock 网盘连接正常（内置演示数据）",
            details={"provider": "mock", "directories": len(self._tree)},
        )

    async def list_directory(self, dir_ref: DriveDirRef) -> list[DriveEntry]:
        path = normalize_drive_path(dir_ref.path)
        return list(self._tree.get(path, []))

    async def get_direct_url(
        self,
        file_ref: DriveFileRef,
        user_agent: str | None = None,
    ) -> DirectUrlResult:
        # Prefer explicit per-file override, then configured custom URL, else local /mock-media/*
        override = (
            self._stream_urls.get(file_ref.external_id)
            or self._stream_urls.get(file_ref.path)
            or ""
        ).strip()
        url = override or self._default_stream_url
        if not url:
            filename = MOCK_VIDEO_FILENAMES.get(
                file_ref.external_id, _DEFAULT_MOCK_VIDEO_FILENAME
            )
            return DirectUrlResult(url=f"/mock-media/{filename}", expires_in_seconds=1800)
        if url.startswith("/mock-media/"):
            return DirectUrlResult(url=url, expires_in_seconds=1800)
        try:
            validated = validate_http_url(url)
        except ValueError as exc:
            raise DriveError("Invalid mock direct stream URL") from exc
        return DirectUrlResult(url=validated, expires_in_seconds=1800)

    async def download_file(
        self,
        file_ref: DriveFileRef,
        *,
        max_bytes: int = 10 * 1024 * 1024,
    ) -> bytes:
        name = file_ref.path.rsplit("/", 1)[-1]
        if any(name.lower().endswith(ext) for ext in (".srt", ".ass", ".ssa", ".vtt")):
            data = get_mock_subtitle_bytes(file_ref.external_id + "_" + name)
            if len(data) > max_bytes:
                raise DriveError("Mock subtitle exceeds max_bytes limit")
            return data
        raise DriveError(f"Mock provider does not support downloading: {file_ref.path}")
