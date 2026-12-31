"""Safe NFO XML parser (defusedxml) and explicit path TMDB tag extractor."""

from __future__ import annotations

import re
import xml.etree.ElementTree as std_et
from dataclasses import dataclass, field
from typing import Literal

import defusedxml.ElementTree as DefusedET
from defusedxml.common import DefusedXmlException

from cloudemby.core.ticks import minutes_to_ticks

MAX_NFO_BYTES: int = 256 * 1024
_MAX_TMDB_ID: int = 2_147_483_647

_TMDB_TAG_RE = re.compile(r"(?:\{|\[)tmdb(?:id)?[-=:](\d+)(?:\}|\])", re.IGNORECASE)
_IMDB_ID_RE = re.compile(r"^tt\d{5,}$")
_YEAR_PREFIX_RE = re.compile(r"(\d{4})")
_DTD_OR_ENTITY_RE = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_UNESCAPED_AMP_RE = re.compile(r"&(?!amp;|lt;|gt;|quot;|apos;|#\d+;|#x[0-9a-fA-F]+;)")


class NfoSecurityError(ValueError):
    """Raised when an NFO payload contains forbidden DTD/XXE/external entity constructs."""


@dataclass(slots=True)
class ParsedNfoData:
    """Structured metadata extracted safely from a Kodi/Emby `.nfo` XML file."""

    tmdb_id: int | None = None
    imdb_id: str | None = None
    media_type: Literal["movie", "tv", "episode", "season"] | None = None
    title: str | None = None
    original_title: str | None = None
    year: int | None = None
    overview: str | None = None
    runtime_ticks: int | None = None
    genres: list[str] = field(default_factory=list)
    official_rating: str | None = None
    community_rating: float | None = None


def extract_explicit_tmdb_id(path: str) -> int | None:
    """Extract an explicit `{tmdb-12345}` / `[tmdbid=12345]` tag from a path or filename."""
    if not path:
        return None
    m = _TMDB_TAG_RE.search(path)
    if not m:
        return None
    val = int(m.group(1))
    return val if 0 < val <= _MAX_TMDB_ID else None


def _clean_text(elem: std_et.Element | None) -> str | None:
    if elem is None or elem.text is None:
        return None
    cleaned = elem.text.strip()
    return cleaned or None


def _parse_positive_int(raw: str | None) -> int | None:
    if not raw:
        return None
    try:
        val = int(raw.strip())
    except ValueError:
        return None
    return val if 0 < val <= _MAX_TMDB_ID else None


def _safe_parse_xml(raw: bytes) -> std_et.Element:
    if len(raw) > MAX_NFO_BYTES:
        raise ValueError(f"NFO payload exceeds {MAX_NFO_BYTES} byte limit")
    stripped = raw.lstrip(b"\xef\xbb\xbf").strip()
    if not stripped:
        raise ValueError("NFO payload is empty")

    # Never allow DTD/ENTITY constructs under any circumstance.
    if _DTD_OR_ENTITY_RE.search(stripped):
        raise NfoSecurityError("DTD/ENTITY declarations are forbidden in NFO XML")

    try:
        return DefusedET.fromstring(
            stripped,
            forbid_dtd=True,
            forbid_entities=True,
            forbid_external=True,
        )
    except DefusedXmlException as exc:
        raise NfoSecurityError(f"Unsafe XML payload rejected: {type(exc).__name__}") from None
    except std_et.ParseError as exc:
        # Handle benign malformed XML (e.g., unescaped '&' in plot descriptions),
        # while STILL enforcing defusedxml parsing and forbidding DTD/ENTITY.
        if _DTD_OR_ENTITY_RE.search(stripped):
            raise NfoSecurityError("DTD/ENTITY declarations are forbidden in NFO XML") from None
        text = stripped.decode("utf-8", errors="replace")
        sanitized_text = _UNESCAPED_AMP_RE.sub("&amp;", text)
        try:
            return DefusedET.fromstring(
                sanitized_text.encode("utf-8"),
                forbid_dtd=True,
                forbid_entities=True,
                forbid_external=True,
            )
        except DefusedXmlException as def_exc:
            raise NfoSecurityError(
                f"Unsafe XML payload rejected: {type(def_exc).__name__}"
            ) from None
        except std_et.ParseError:
            raise ValueError(f"Invalid NFO XML: {exc}") from None


def parse_nfo_bytes(raw: bytes) -> ParsedNfoData:
    """Parse Kodi/Emby NFO XML safely with defusedxml (strictly rejecting XXE/DTD)."""
    root = _safe_parse_xml(raw)
    root_tag = root.tag.rsplit("}", 1)[-1].strip().lower()
    if root_tag == "movie":
        media_type: Literal["movie", "tv", "episode", "season"] | None = "movie"
    elif root_tag == "tvshow":
        media_type = "tv"
    elif root_tag == "episodedetails":
        media_type = "episode"
    elif root_tag == "season":
        media_type = "season"
    else:
        media_type = None

    tmdb_id = _parse_positive_int(_clean_text(root.find("tmdbid")))
    if tmdb_id is None:
        for uid in root.findall("uniqueid"):
            if (uid.attrib.get("type") or "").strip().lower() == "tmdb":
                tmdb_id = _parse_positive_int(_clean_text(uid))
                if tmdb_id is not None:
                    break
    if tmdb_id is None:
        for id_elem in root.findall("id"):
            if (id_elem.attrib.get("type") or "").strip().lower() == "tmdb":
                tmdb_id = _parse_positive_int(_clean_text(id_elem))
                if tmdb_id is not None:
                    break

    imdb_id: str | None = None
    raw_imdb = _clean_text(root.find("imdbid"))
    if raw_imdb and _IMDB_ID_RE.fullmatch(raw_imdb):
        imdb_id = raw_imdb
    if imdb_id is None:
        for uid in root.findall("uniqueid"):
            if (uid.attrib.get("type") or "").strip().lower() == "imdb":
                cand = _clean_text(uid)
                if cand and _IMDB_ID_RE.fullmatch(cand):
                    imdb_id = cand
                    break

    title = _clean_text(root.find("title"))
    original_title = _clean_text(root.find("originaltitle"))

    year: int | None = None
    raw_year = _clean_text(root.find("year"))
    if raw_year:
        m_yr = _YEAR_PREFIX_RE.search(raw_year)
        if m_yr:
            y_val = int(m_yr.group(1))
            if 1888 <= y_val <= 2100:
                year = y_val
    if year is None:
        for date_tag in ("premiered", "aired", "releasedate"):
            raw_date = _clean_text(root.find(date_tag))
            if raw_date:
                m_yr = _YEAR_PREFIX_RE.search(raw_date)
                if m_yr:
                    y_val = int(m_yr.group(1))
                    if 1888 <= y_val <= 2100:
                        year = y_val
                        break

    overview = _clean_text(root.find("plot")) or _clean_text(root.find("outline"))

    runtime_ticks: int | None = None
    raw_runtime = _clean_text(root.find("runtime"))
    if raw_runtime:
        m_rt = re.search(r"^\s*(\d+(?:\.\d+)?)\b", raw_runtime)
        if m_rt:
            try:
                minutes_val = float(m_rt.group(1))
                if 1.0 <= minutes_val <= 1440.0:
                    runtime_ticks = minutes_to_ticks(minutes_val)
            except ValueError:
                pass

    genres: list[str] = []
    seen_genres: set[str] = set()
    for g_elem in root.findall("genre"):
        g_txt = _clean_text(g_elem)
        if g_txt and g_txt not in seen_genres:
            seen_genres.add(g_txt)
            genres.append(g_txt)

    official_rating = _clean_text(root.find("mpaa"))

    community_rating: float | None = None
    raw_rating = _clean_text(root.find("rating"))
    if not raw_rating:
        raw_rating = _clean_text(root.find("ratings/rating/value"))
    if raw_rating:
        try:
            r_val = float(raw_rating)
            if 0.0 <= r_val <= 10.0:
                community_rating = round(r_val, 2)
        except ValueError:
            pass

    return ParsedNfoData(
        tmdb_id=tmdb_id,
        imdb_id=imdb_id,
        media_type=media_type,
        title=title,
        original_title=original_title,
        year=year,
        overview=overview,
        runtime_ticks=runtime_ticks,
        genres=genres,
        official_rating=official_rating,
        community_rating=community_rating,
    )
