"""Server-side poster & external subtitle proxy with atomic sha256 disk cache."""

from __future__ import annotations

import contextlib
import io
import logging
import math
import os
import re
import tempfile
import time
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cloudemby.core.cache import AsyncSingleflight
from cloudemby.core.security import CredentialCipher, redact_url
from cloudemby.core.text import sha256_hex, validate_http_url
from cloudemby.db.models.drive import DriveAccount
from cloudemby.db.models.media import MediaItem, MediaSubtitle
from cloudemby.providers.base import DriveError, DriveFileRef
from cloudemby.providers.factory import (
    DriveAccountSnapshot,
    create_managed_provider,
    create_provider,
)

logger = logging.getLogger(__name__)

_MAX_ASSET_BYTES = 10 * 1024 * 1024
_MAX_IMAGE_DIMENSION = 4096
_MAX_IMAGE_REDIRECTS = 5
_REDIRECT_STATUS_CODES = frozenset({301, 302, 303, 307, 308})
_ALLOWED_REMOTE_IMAGE_HOSTS = frozenset({"image.tmdb.org"})
_TMDB_PROXY_PATH_RE = re.compile(r"^/[A-Za-z0-9_.-]+\.(jpg|jpeg|png|webp)$", re.IGNORECASE)
_ALLOWED_TMDB_PROXY_SIZES = frozenset({"w92", "w185", "w342"})
_ALLOWED_IMAGE_CONTENT_TYPES = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
_PRUNE_INTERVAL_SECONDS = 60.0
_PRUNE_EVERY_N_WRITES = 16

_MOCK_POSTER_FILES: dict[str, str] = {
    "mock://movie/big-buck-bunny/poster": "bbb_poster.png",
    "mock://movie/big-buck-bunny/backdrop": "bbb_backdrop.png",
    "mock://series/cloudemby-demo/poster": "demo_series_poster.png",
    "mock://series/cloudemby-demo/backdrop": "demo_series_backdrop.png",
    "mock://series/cloudemby-demo/season1": "demo_s1_poster.png",
    "mock://episode/cloudemby-demo-s01e01/still": "demo_e01_still.png",
    "mock://episode/cloudemby-demo-s01e02/still": "demo_e02_still.png",
    "mock://episode/cloudemby-demo-s01e03/still": "demo_e03_still.png",
}

_FONT_CANDIDATES_BOLD = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
)

_FONT_CANDIDATES_REGULAR = (
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
)


@dataclass(slots=True, frozen=True)
class AssetResult:
    """Cached asset bytes/path with HTTP content metadata."""

    data: bytes
    content_type: str
    etag: str


def _hex_to_rgb(color: str) -> tuple[int, int, int]:
    cleaned = color.lstrip("#")
    if len(cleaned) != 6:
        return (29, 78, 216)
    return (int(cleaned[0:2], 16), int(cleaned[2:4], 16), int(cleaned[4:6], 16))


@lru_cache(maxsize=32)
def _load_font(size: int, *, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = _FONT_CANDIDATES_BOLD if bold else _FONT_CANDIDATES_REGULAR
    for font_path in candidates:
        if Path(font_path).is_file():
            try:
                return ImageFont.truetype(font_path, size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _wrap_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    max_lines: int = 2,
) -> list[str]:
    if not text:
        return [""]
    if draw.textlength(text, font=font) <= max_width:
        return [text]
    lines: list[str] = []
    current = ""
    for ch in text:
        cand = current + ch
        if draw.textlength(cand, font=font) <= max_width:
            current = cand
        else:
            if current:
                lines.append(current)
            current = ch
            if len(lines) >= max_lines:
                break
    if current and len(lines) < max_lines:
        lines.append(current)
    if len(lines) == max_lines and len("".join(lines)) < len(text):
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > max_width:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def _render_placeholder_png(
    *,
    title: str,
    subtitle: str,
    badge: str,
    width: int,
    height: int,
    accent_start: str,
    accent_end: str,
) -> bytes:
    """Render a crisp PNG cinema poster/backdrop without external dependencies."""
    c1 = (12, 20, 38)
    c2 = _hex_to_rgb(accent_start)
    c3 = _hex_to_rgb(accent_end)

    grid = Image.new("RGB", (48, 48))
    px = grid.load()
    if px is not None:
        for y in range(48):
            for x in range(48):
                t = (x * 0.35 + y * 0.65) / 47.0
                if t < 0.5:
                    u = t * 2.0
                    r = int(c1[0] + (c2[0] - c1[0]) * u)
                    g = int(c1[1] + (c2[1] - c1[1]) * u)
                    b = int(c1[2] + (c2[2] - c1[2]) * u)
                else:
                    u = (t - 0.5) * 2.0
                    r = int(c2[0] + (c3[0] - c2[0]) * u)
                    g = int(c2[1] + (c3[1] - c2[1]) * u)
                    b = int(c2[2] + (c3[2] - c2[2]) * u)
                px[x, y] = (r, g, b)
    base = grid.resize((width, height), Image.Resampling.BILINEAR).convert("RGBA")

    # Radial glow layer
    gw = 120
    gh = max(1, int(120 * height / width))
    glow = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
    gpx = glow.load()
    if gpx is not None:
        cx_g, cy_g = gw * 0.78, gh * 0.24
        rad_g = max(1.0, min(gw, gh) * 0.56)
        for y in range(gh):
            for x in range(gw):
                dist = math.hypot(x - cx_g, y - cy_g) / rad_g
                if dist < 1.0:
                    alpha = int(85 * ((1.0 - dist) ** 2.0))
                    gpx[x, y] = (255, 255, 255, alpha)
    base = Image.alpha_composite(base, glow.resize((width, height), Image.Resampling.BILINEAR))

    deco = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ddraw = ImageDraw.Draw(deco)
    cx = int(width * 0.78)
    cy = int(height * 0.25)
    radius = int(min(width, height) * 0.22)
    ddraw.ellipse(
        (cx - radius, cy - radius, cx + radius, cy + radius),
        outline=(255, 255, 255, 28),
        width=2,
    )
    ddraw.ellipse(
        (
            cx - int(radius * 1.38),
            cy - int(radius * 1.38),
            cx + int(radius * 1.38),
            cy + int(radius * 1.38),
        ),
        outline=(255, 255, 255, 16),
        width=2,
    )
    scrim_h = int(height * 0.44)
    for y in range(height - scrim_h, height):
        t = (y - (height - scrim_h)) / max(1, scrim_h)
        alpha = int(190 * (t**1.25))
        ddraw.line([(0, y), (width, y)], fill=(7, 11, 20, alpha))
    ddraw.rounded_rectangle(
        (12, 12, width - 13, height - 13),
        radius=16,
        outline=(255, 255, 255, 24),
        width=1,
    )
    img = Image.alpha_composite(base, deco)
    draw = ImageDraw.Draw(img)

    pad = int(width * 0.075)
    is_portrait = height > width
    badge_font = _load_font(16 if is_portrait else 18, bold=True)
    title_font = _load_font(42 if is_portrait else 52, bold=True)
    sub_font = _load_font(21 if is_portrait else 24, bold=False)
    wm_font = _load_font(15 if is_portrait else 17, bold=True)

    safe_badge = badge[:24]
    by = int(height * 0.065)
    bw = int(draw.textlength(safe_badge, font=badge_font)) + 32
    bh = 36 if is_portrait else 40
    draw.rounded_rectangle(
        (pad, by, pad + bw, by + bh),
        radius=bh // 2,
        fill=(10, 15, 28, 175),
        outline=(255, 255, 255, 70),
        width=1,
    )
    draw.text((pad + 16, by + 8), safe_badge, font=badge_font, fill=(248, 250, 252, 255))

    wm_text = "CLOUDEMBY"
    wm_w = draw.textlength(wm_text, font=wm_font)
    draw.text((width - pad - wm_w, by + 8), wm_text, font=wm_font, fill=(226, 232, 240, 170))

    max_tw = max(80, width - pad * 2 - 22)
    lines = _wrap_text(draw, title[:64], title_font, max_tw, max_lines=2)
    title_size = getattr(title_font, "size", 42)
    sub_size = getattr(sub_font, "size", 21)
    line_h = int(title_size * 1.24)
    title_block_h = len(lines) * line_h

    bottom_margin = int(height * 0.075)
    sub_y = height - bottom_margin - sub_size - 4
    title_y = sub_y - title_block_h - 14

    draw.rounded_rectangle(
        (pad, title_y + 4, pad + 6, sub_y + sub_size),
        radius=3,
        fill=(c3[0], c3[1], c3[2], 240),
    )
    tx = pad + 22
    for idx, line in enumerate(lines):
        draw.text((tx, title_y + idx * line_h), line, font=title_font, fill=(255, 255, 255, 255))
    draw.text((tx, sub_y), subtitle[:64], font=sub_font, fill=(226, 232, 240, 230))

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _resize_to_png(
    data: bytes,
    *,
    max_width: int | None,
    max_height: int | None,
) -> tuple[bytes, bool]:
    """Scale image proportionally within (max_width, max_height) and output PNG bytes."""
    target_w = min(max_width, _MAX_IMAGE_DIMENSION) if max_width and max_width > 0 else None
    target_h = min(max_height, _MAX_IMAGE_DIMENSION) if max_height and max_height > 0 else None
    if target_w is None and target_h is None:
        return data, False

    with Image.open(io.BytesIO(data)) as img:
        box = (target_w or _MAX_IMAGE_DIMENSION, target_h or _MAX_IMAGE_DIMENSION)
        if img.width <= box[0] and img.height <= box[1]:
            if img.format == "PNG":
                return data, False
            out_buf = io.BytesIO()
            img.convert("RGBA" if "A" in img.getbands() else "RGB").save(
                out_buf, format="PNG", optimize=True
            )
            return out_buf.getvalue(), True

        resized = img.copy()
        resized.thumbnail(box, Image.Resampling.LANCZOS)
        out_buf = io.BytesIO()
        resized.convert("RGBA" if "A" in resized.getbands() else "RGB").save(
            out_buf, format="PNG", optimize=True
        )
        return out_buf.getvalue(), True


def _detect_and_decode_subtitle(raw: bytes) -> str:
    if not raw:
        return ""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        candidates: tuple[str, ...] = ("utf-16", "utf-16-le", "utf-16-be", "utf-8-sig", "gb18030")
    else:
        sample = raw[:1024]
        nul_ratio = sample.count(b"\x00") / len(sample) if sample else 0.0
        if nul_ratio > 0.20:
            candidates = ("utf-16-le", "utf-16-be", "utf-16", "utf-8-sig", "utf-8", "gb18030")
        else:
            candidates = ("utf-8-sig", "utf-8", "gb18030")

    for enc in candidates:
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _validate_remote_image_url(url: str) -> str:
    try:
        cleaned = validate_http_url(url)
    except ValueError as exc:
        raise PermissionError(f"Remote image URL is invalid: {exc}") from exc
    parts = urlsplit(cleaned)
    host = (parts.hostname or "").lower()
    if host not in _ALLOWED_REMOTE_IMAGE_HOSTS:
        raise PermissionError(f"Remote image host is not allowlisted: {host!r}")
    return cleaned


def _sharded_cache_path(cache_root: Path, digest: str, suffix: str) -> Path:
    root_resolved = cache_root.resolve()
    target = (root_resolved / digest[:2] / digest[2:4] / f"{digest}{suffix}").resolve()
    if not target.is_relative_to(root_resolved):
        raise ValueError("Computed cache path escaped cache_root")
    return target


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            fd = -1
            f.write(data)
        os.replace(tmp_name, target)
    except Exception:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
        if os.path.exists(tmp_name):
            with contextlib.suppress(OSError):
                os.unlink(tmp_name)
        raise


class AssetProxyService:
    """Fetches, sanitizes, transcodes, and atomically caches posters and subtitles."""

    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        cipher: CredentialCipher,
        *,
        poster_cache_dir: Path,
        subtitle_cache_dir: Path,
        asset_cache_max_mb: int = 512,
        mock_stream_url: str | None = None,
        mock_media_dir: Path | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._cipher = cipher
        self._poster_cache_dir = poster_cache_dir
        self._subtitle_cache_dir = subtitle_cache_dir
        self._max_cache_bytes = max(16, asset_cache_max_mb) * 1024 * 1024
        self._mock_stream_url = mock_stream_url
        self._mock_media_dir = mock_media_dir
        self._singleflight = AsyncSingleflight()
        self._writes_since_prune = 0
        self._last_prune_at = 0.0
        self._poster_cache_dir.mkdir(parents=True, exist_ok=True)
        self._subtitle_cache_dir.mkdir(parents=True, exist_ok=True)

    def _maybe_prune_cache(self, *, force: bool = False) -> None:
        self._writes_since_prune += 1
        now = time.monotonic()
        if (
            not force
            and self._writes_since_prune < _PRUNE_EVERY_N_WRITES
            and (now - self._last_prune_at) < _PRUNE_INTERVAL_SECONDS
        ):
            return
        self._writes_since_prune = 0
        self._last_prune_at = now
        self.prune_cache()

    def prune_cache(self) -> int:
        """Evict oldest cached poster/subtitle files by mtime when over max cache size."""
        entries: list[tuple[float, int, Path]] = []
        total_bytes = 0
        for root in (self._poster_cache_dir, self._subtitle_cache_dir):
            if not root.is_dir():
                continue
            for path in root.rglob("*"):
                if not path.is_file() or path.name.startswith(".tmp."):
                    continue
                try:
                    st = path.stat()
                except OSError:
                    continue
                entries.append((st.st_mtime, st.st_size, path))
                total_bytes += st.st_size

        if total_bytes <= self._max_cache_bytes:
            return 0

        entries.sort(key=lambda item: item[0])
        removed = 0
        for _, size, path in entries:
            if total_bytes <= self._max_cache_bytes:
                break
            try:
                path.unlink()
            except OSError:
                continue
            total_bytes -= size
            removed += 1
        if removed:
            logger.info("Pruned %d cached asset file(s); remaining=%d bytes", removed, total_bytes)
        return removed

    def set_mock_stream_url(self, mock_stream_url: str | None) -> None:
        """Update default mock stream URL used when constructing mock providers."""
        self._mock_stream_url = mock_stream_url

    async def get_item_image(
        self,
        item_id: str,
        image_type: str = "Primary",
        *,
        max_width: int | None = None,
        max_height: int | None = None,
    ) -> AssetResult:
        """Serve a cached local/mock PNG poster or stream-proxy an allowlisted TMDB image."""
        norm_type = image_type.lower()
        async with self._session_factory() as session:
            item = await session.get(MediaItem, item_id)
            if item is None:
                raise LookupError(f"MediaItem not found: {item_id}")

            raw_ref: str | None
            if item.item_type in {"Season", "Episode"}:
                if norm_type == "backdrop":
                    raw_ref = item.backdrop_path
                elif norm_type == "thumb":
                    raw_ref = item.still_path or item.backdrop_path
                elif item.item_type == "Episode":
                    raw_ref = item.still_path or item.poster_path
                else:
                    raw_ref = item.poster_path

                if not raw_ref:
                    parent_season: MediaItem | None = None
                    if (
                        item.item_type == "Episode"
                        and item.parent_id
                        and item.parent_id != item.series_id
                    ):
                        parent_season = await session.get(MediaItem, item.parent_id)
                    series_lookup_id = item.series_id or (
                        item.parent_id if item.item_type == "Season" else None
                    )
                    parent_series = (
                        await session.get(MediaItem, series_lookup_id)
                        if series_lookup_id
                        else None
                    )
                    if norm_type in {"backdrop", "thumb"}:
                        raw_ref = (
                            (parent_series.backdrop_path if parent_series else None)
                            or item.poster_path
                            or (parent_season.poster_path if parent_season else None)
                            or (parent_series.poster_path if parent_series else None)
                            or item.still_path
                            or item.backdrop_path
                        )
                    elif item.item_type == "Season":
                        raw_ref = (
                            (parent_series.poster_path if parent_series else None)
                            or item.backdrop_path
                            or (parent_series.backdrop_path if parent_series else None)
                        )
                    else:
                        raw_ref = (
                            (parent_season.poster_path if parent_season else None)
                            or (parent_series.poster_path if parent_series else None)
                            or item.backdrop_path
                            or (parent_series.backdrop_path if parent_series else None)
                        )
            elif norm_type == "backdrop":
                raw_ref = item.backdrop_path or item.poster_path or item.still_path
            elif norm_type == "thumb":
                raw_ref = item.still_path or item.backdrop_path or item.poster_path
            else:
                raw_ref = item.poster_path or item.still_path or item.backdrop_path

            title = item.title
            year = item.year
            item_type = item.item_type
            season_no = item.season_number
            ep_no = item.episode_number

        if not raw_ref or raw_ref.startswith("mock://"):
            is_mock = bool(raw_ref and raw_ref.startswith("mock://"))
            asset = self._get_mock_or_placeholder_poster(
                item_id=item_id,
                raw_ref=raw_ref,
                image_type=norm_type,
                title=title,
                year=year,
                item_type=item_type,
                season_no=season_no,
                ep_no=ep_no,
                is_mock=is_mock,
            )
        else:
            asset = await self._fetch_and_cache_remote_image(raw_ref)

        return self._maybe_resize_asset(asset, max_width=max_width, max_height=max_height)

    async def get_tmdb_proxy_image(self, *, path: str, size: str = "w185") -> AssetResult:
        """Fetch and disk-cache a TMDB thumbnail image for the admin search UI."""
        cleaned_path = (path or "").strip()
        if not _TMDB_PROXY_PATH_RE.fullmatch(cleaned_path):
            raise ValueError("Invalid TMDB image path")
        if size not in _ALLOWED_TMDB_PROXY_SIZES:
            raise ValueError(f"Invalid TMDB thumbnail size: {size!r}")
        url = f"https://image.tmdb.org/t/p/{size}{cleaned_path}"
        return await self._fetch_and_cache_remote_image(url)

    def _maybe_resize_asset(
        self,
        asset: AssetResult,
        *,
        max_width: int | None,
        max_height: int | None,
    ) -> AssetResult:
        if (not max_width or max_width <= 0) and (not max_height or max_height <= 0):
            return asset
        resized_bytes, changed = _resize_to_png(
            asset.data,
            max_width=max_width,
            max_height=max_height,
        )
        if not changed and asset.content_type == "image/png":
            return asset
        new_etag = f'"{sha256_hex(f"{asset.etag}:{max_width or 0}:{max_height or 0}")[:16]}"'
        return AssetResult(data=resized_bytes, content_type="image/png", etag=new_etag)

    def _resolve_prerendered_mock_poster(self, raw_ref: str | None) -> Path | None:
        if not raw_ref or self._mock_media_dir is None:
            return None
        filename = _MOCK_POSTER_FILES.get(raw_ref)
        if filename is None:
            # Also allow matching by trailing key if prefix differs
            for key, mapped in _MOCK_POSTER_FILES.items():
                if raw_ref.endswith(key.removeprefix("mock://")):
                    filename = mapped
                    break
        if filename is None:
            return None
        posters_root = (self._mock_media_dir / "posters").resolve()
        candidate = (posters_root / filename).resolve()
        if candidate.is_relative_to(posters_root) and candidate.is_file():
            return candidate
        return None

    def _get_mock_or_placeholder_poster(
        self,
        *,
        item_id: str,
        raw_ref: str | None,
        image_type: str,
        title: str,
        year: int | None,
        item_type: str,
        season_no: int | None,
        ep_no: int | None,
        is_mock: bool = False,
    ) -> AssetResult:
        prerendered = self._resolve_prerendered_mock_poster(raw_ref)
        if prerendered is not None:
            png_bytes = prerendered.read_bytes()
            etag = f'"{sha256_hex(f"{prerendered.name}:{len(png_bytes)}")[:16]}"'
            return AssetResult(data=png_bytes, content_type="image/png", etag=etag)

        if image_type in {"backdrop", "thumb"} or item_type == "Episode":
            width, height = 1280, 720
        else:
            width, height = 600, 900

        if item_type == "Movie":
            accent_start, accent_end = "#1d4ed8", "#0e7490"
            badge = "MOVIE · DEMO" if is_mock else "MOVIE"
            subtitle = (
                f"{year or ''} · 4K HDR10 / 1080p".strip(" ·")
                if is_mock
                else f"{year or ''} · CloudEmby Library".strip(" ·")
            )
        elif item_type == "Episode":
            accent_start, accent_end = "#4f46e5", "#0f766e"
            badge_season = season_no if season_no is not None else 1
            badge_ep = ep_no if ep_no is not None else 1
            badge = f"S{badge_season:02d}E{badge_ep:02d}"
            subtitle = "CloudEmby Demo Series" if is_mock else "CloudEmby Series"
        else:
            accent_start, accent_end = "#6d28d9", "#0f766e"
            badge = "SERIES · DEMO" if is_mock else "SERIES"
            subtitle = (
                f"{year or ''} · CloudEmby Mock Library".strip(" ·")
                if is_mock
                else f"{year or ''} · CloudEmby Library".strip(" ·")
            )

        png_bytes = _render_placeholder_png(
            title=title,
            subtitle=subtitle,
            badge=badge,
            width=width,
            height=height,
            accent_start=accent_start,
            accent_end=accent_end,
        )
        etag = f'"{sha256_hex(f"{item_id}:{image_type}:{title}:{int(is_mock)}:png")[:16]}"'
        return AssetResult(data=png_bytes, content_type="image/png", etag=etag)

    async def _fetch_and_cache_remote_image(self, url: str) -> AssetResult:
        initial_url = _validate_remote_image_url(url)

        digest = sha256_hex(initial_url)
        for suffix, ctype in (
            (".jpg", "image/jpeg"),
            (".png", "image/png"),
            (".webp", "image/webp"),
            (".gif", "image/gif"),
        ):
            candidate = _sharded_cache_path(self._poster_cache_dir, digest, suffix)
            if candidate.is_file():
                data = candidate.read_bytes()
                return AssetResult(data=data, content_type=ctype, etag=f'"{digest[:16]}"')

        async def _download() -> AssetResult:
            chunks: list[bytes] = []
            total = 0
            current_url = initial_url
            raw_ct = ""
            ext = ""
            try:
                async with httpx.AsyncClient(
                    timeout=httpx.Timeout(15.0),
                    follow_redirects=False,
                ) as client:
                    for hop in range(_MAX_IMAGE_REDIRECTS + 1):
                        current_url = _validate_remote_image_url(current_url)
                        async with client.stream("GET", current_url) as response:
                            if response.status_code in _REDIRECT_STATUS_CODES:
                                if hop >= _MAX_IMAGE_REDIRECTS:
                                    raise DriveError(
                                        "Too many redirects while fetching remote image",
                                        status_code=502,
                                    )
                                location = response.headers.get("location", "").strip()
                                if not location:
                                    raise DriveError(
                                        "Remote image redirect missing Location header",
                                        status_code=502,
                                    )
                                current_url = _validate_remote_image_url(
                                    urljoin(current_url, location)
                                )
                                continue
                            if response.status_code != 200:
                                raise DriveError(
                                    f"Remote image fetch failed with HTTP {response.status_code}",
                                    status_code=response.status_code,
                                )
                            raw_ct = (
                                response.headers.get("content-type", "")
                                .split(";", 1)[0]
                                .strip()
                                .lower()
                            )
                            ext = _ALLOWED_IMAGE_CONTENT_TYPES.get(raw_ct, "")
                            if not ext:
                                raise ValueError(
                                    f"Disallowed remote image content-type: {raw_ct!r}"
                                )
                            async for chunk in response.aiter_bytes(chunk_size=65536):
                                total += len(chunk)
                                if total > _MAX_ASSET_BYTES:
                                    raise ValueError("Remote image exceeds 10 MB limit")
                                chunks.append(chunk)
                            break
            except httpx.HTTPError as exc:
                raise DriveError(
                    f"Remote image network error ({type(exc).__name__})",
                    status_code=502,
                ) from None

            data = b"".join(chunks)
            target = _sharded_cache_path(self._poster_cache_dir, digest, ext)
            _atomic_write_bytes(target, data)
            self._maybe_prune_cache()
            logger.debug("Cached remote poster %s (%d bytes)", redact_url(initial_url), len(data))
            return AssetResult(data=data, content_type=raw_ct, etag=f'"{digest[:16]}"')

        return await self._singleflight.do(("poster", digest), _download, timeout=20.0)

    async def get_subtitle_content(self, subtitle_id: str) -> AssetResult:
        """Fetch an external subtitle via drive adapter, transcode to UTF-8, and cache."""
        async with self._session_factory() as session:
            sub = await session.get(MediaSubtitle, subtitle_id)
            if sub is None:
                raise LookupError(f"MediaSubtitle not found: {subtitle_id}")
            account = await session.get(DriveAccount, sub.drive_account_id)
            if account is None or not account.is_enabled:
                raise DriveError("Associated drive account is missing or disabled", status_code=503)

            account_id = sub.drive_account_id
            ext_hash = sub.external_file_id_hash
            codec = sub.codec.lower()
            file_ref = DriveFileRef(
                external_id=sub.external_file_id,
                path=sub.file_name,
                pick_code=sub.pick_code,
            )

            cache_key_str = f"{account_id}:{ext_hash}"
            digest = sha256_hex(cache_key_str)
            suffix = f".{codec}" if codec in {"srt", "ass", "ssa", "vtt"} else ".srt"
            target = _sharded_cache_path(self._subtitle_cache_dir, digest, suffix)
            content_type = (
                "text/vtt; charset=utf-8" if codec == "vtt" else "text/plain; charset=utf-8"
            )

            if target.is_file():
                data = target.read_bytes()
                return AssetResult(data=data, content_type=content_type, etag=f'"{digest[:16]}"')

            # Need full path for OpenList subtitle download; resolve from owning MediaFile dir
            from cloudemby.db.models.media import MediaFile

            mf = await session.get(MediaFile, sub.media_file_id)
            if mf is not None and mf.parent_dir_path:
                parent = mf.parent_dir_path.rstrip("/")
                full_sub_path = f"{parent}/{sub.file_name}"
                file_ref = DriveFileRef(
                    external_id=sub.external_file_id,
                    path=full_sub_path,
                    pick_code=sub.pick_code,
                )

            account_snapshot = DriveAccountSnapshot.from_account(account)

        async def _download_and_transcode() -> AssetResult:
            provider = await create_managed_provider(
                self._session_factory,
                self._cipher,
                account_snapshot,
                mock_stream_url=self._mock_stream_url,
                _provider_builder=create_provider,
            )
            try:
                raw_bytes = await provider.download_file(file_ref, max_bytes=_MAX_ASSET_BYTES)
            finally:
                await provider.aclose()
            utf8_text = _detect_and_decode_subtitle(raw_bytes)
            utf8_bytes = utf8_text.encode("utf-8")
            _atomic_write_bytes(target, utf8_bytes)
            self._maybe_prune_cache()
            return AssetResult(
                data=utf8_bytes,
                content_type=content_type,
                etag=f'"{digest[:16]}"',
            )

        return await self._singleflight.do(
            ("subtitle", digest),
            _download_and_transcode,
            timeout=30.0,
        )

    async def get_subtitle_by_file_and_index(
        self,
        session: AsyncSession,
        media_file_id: str,
        subtitle_index: int,
    ) -> MediaSubtitle | None:
        """Resolve an external subtitle by deterministic Emby stream Index (starting at 2)."""
        if subtitle_index < 2:
            return None
        subs = list(
            (
                await session.scalars(
                    select(MediaSubtitle)
                    .where(MediaSubtitle.media_file_id == media_file_id)
                    .order_by(MediaSubtitle.id.asc())
                )
            ).all()
        )
        offset = subtitle_index - 2
        if 0 <= offset < len(subs):
            return subs[offset]
        return None
