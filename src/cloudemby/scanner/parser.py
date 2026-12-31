"""Read-only filename and directory heuristic media parser (zero ffprobe)."""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from functools import lru_cache

from guessit import guessit

from cloudemby.core.text import (
    normalize_drive_path,
    normalize_match_token,
    sha256_hex,
    strip_invisible_chars,
)

VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".mkv",
        ".mp4",
        ".mov",
        ".avi",
        ".ts",
        ".m2ts",
        ".webm",
        ".flv",
        ".wmv",
        ".m4v",
        ".rmvb",
    }
)

SUBTITLE_EXTENSIONS: frozenset[str] = frozenset({".srt", ".ass", ".ssa", ".vtt"})

_CN_NUM_MAP: dict[str, int] = {
    "零": 0,
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
    "百": 100,
}

_MULTI_SPACE_RE = re.compile(r"\s+")
_SUBSTANTIVE_CHAR_RE = re.compile(
    r"[A-Za-z0-9\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]"
)
_HAS_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]")

_REGULAR_SEASON_DIR_RE = re.compile(
    r"^(?:season\s*0*(\d{1,2})|s\s*0*(\d{1,2})|第\s*0*(\d{1,2}|[零一二三四五六七八九十]{1,3})\s*[季部])$",
    re.IGNORECASE,
)
_EXPLICIT_SPECIAL_DIRS = frozenset(
    {
        "specials",
        "special",
        "sp",
        "sps",
        "ova",
        "oad",
        "extras",
        "extra",
        "featurettes",
        "featurette",
        "特典",
        "番外",
        "特别篇",
        "特別篇",
        "特辑",
        "特輯",
        "sp合集",
        "花絮",
        "幕后",
        "幕後",
    }
)
_SPECIAL_PREFIX_DIR_RE = re.compile(
    r"^(?:特辑|特輯|番外|特别篇|特別篇|特典|花絮|幕后|幕後|SP|Specials?|OVA|OAD)"
    r"(?:\s*[-–—:：_·]\s*.+|\s*0*\d+)$",
    re.IGNORECASE,
)
_GENERIC_SPECIAL_LABEL_RE = re.compile(
    r"^(?:season\s*0+|s\s*0+|第\s*0+\s*[季部]|零季|specials?|sps?|ova|oad|"
    r"extras?|featurettes?|特典|番外|特别篇|特別篇|特辑|特輯|sp合集|花絮|幕后|幕後)$",
    re.IGNORECASE,
)

# Noise / ad / release tags
_TMDB_TAG_RE = re.compile(r"(?:\{|\[)tmdb(?:id)?[-=:]\d+(?:\}|\])", re.IGNORECASE)
_EDITION_TAG_RE = re.compile(r"\{edition-[^}]*\}", re.IGNORECASE)
_AD_BRACKET_RE = re.compile(
    r"\[[^\]]*(?:关注|微信|公众号|扫码|更多|资源|分享|频道|群|字幕组|压制|发布|转载|www\.|http)[^\]]*\]"
    r"|【[^】]*(?:关注|微信|公众号|扫码|更多|资源|分享|频道|群|字幕组|压制|发布|转载|www\.|http)[^】]*】"
    r"|（[^）]*(?:关注|微信|公众号|扫码|更多|资源|分享|频道|群|字幕组|压制|发布|转载)[^）]*）",
    re.IGNORECASE,
)
_DOUBAN_PREFIX_RE = re.compile(r"^\s*豆瓣\s*Top\s*\d+\s*[-._:：\s]*", re.IGNORECASE)
_TRAILING_SUBGROUP_RE = re.compile(r"[\s._\-]+[^\s._\-]+字幕组\s*$")
_TRAILING_COPY_INDEX_RE = re.compile(r"\s*[（(]\s*\d{1,2}\s*[)）]\s*$")

# Year extraction (fullwidth & halfwidth brackets, or delimited)
_BRACKETED_YEAR_RE = re.compile(r"[\(\[（【〔{]\s*((?:19|20)\d{2})\s*[\)\]）】〕}]")
_TRAILING_BRACKETED_YEAR_RE = re.compile(r"\s*[\(\[（【〔{]\s*((?:19|20)\d{2})\s*[\)\]）】〕}]\s*$")
_YEAR_RE = re.compile(r"(?:^|[\s._\-(（【〔\[{])((?:19|20)\d{2})(?:$|[\s._\-)）】〕\]}])")

# Series root embedded season / season range
_SERIES_SEASON_RANGE_RE = re.compile(
    r"[\s._\-]*(?<![A-Za-z0-9])(?:"
    r"S0*\d{1,2}\s*[-~～至到]\s*S?0*\d{1,2}"
    r"|Season\s*0*\d{1,2}\s*[-~～至到]\s*(?:Season\s*)?0*\d{1,2}"
    r"|第\s*[0-9一二三四五六七八九十]{1,3}\s*[-~～至到]\s*[0-9一二三四五六七八九十]{1,3}\s*季"
    r"|全\s*\d{1,2}\s*季"
    r")\s*$",
    re.IGNORECASE,
)
_SERIES_SINGLE_SEASON_RE = re.compile(
    r"[\s._\-]*(?<![A-Za-z0-9])(?:"
    r"S0*(\d{1,2})"
    r"|Season\s*0*(\d{1,2})"
    r"|第\s*0*(\d{1,2}|[零一二三四五六七八九十]{1,3})\s*[季部]"
    r")\s*$",
    re.IGNORECASE,
)

# CJK-safe episode / season / special regexes
_SXXEXX_RE = re.compile(
    r"(?<![A-Za-z0-9])S(\d{1,2})[\s._-]*E(?:P)?(\d{1,4})(?=$|[^0-9A-Za-z]|v\d|E\d)",
    re.IGNORECASE,
)
_NXNN_RE = re.compile(
    r"(?<![A-Za-z0-9])(\d{1,2})x(\d{2,3})(?=$|[^0-9A-Za-z]|v\d)",
    re.IGNORECASE,
)
_CN_SEASON_EP_RE = re.compile(
    r"第\s*(\d{1,2}|[零一二三四五六七八九十]{1,3})\s*[季部].*?"
    r"第\s*(\d{1,4}|[零一二三四五六七八九十百]{1,4})\s*[集话話回期]"
)
_CN_SEASON_RE = re.compile(r"第\s*(\d{1,2}|[零一二三四五六七八九十]{1,3})\s*[季部]")
_CN_EPISODE_RE = re.compile(r"第\s*(\d{1,4}|[零一二三四五六七八九十百]{1,4})\s*[集话話回期]")
_EP_RE = re.compile(
    r"(?<![A-Za-z0-9])(Episode|EP|E)(\.?)(\s*)(\d{1,4})"
    r"(?=$|[\s._\-\[\]()（）【】集话話回期\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]|v\d)",
    re.IGNORECASE,
)
_SPECIAL_NUM_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:SP|OVA|OAD|Special|特辑|特輯|特别篇|特別篇|番外|特典)"
    r"[\s._-]*0*(\d{1,3})(?=$|[\s._\-\[\]()（）【】]|v\d)",
    re.IGNORECASE,
)
_SPECIAL_KEYWORD_RE = re.compile(
    r"(?:特辑|特輯|特别篇|特別篇|番外|特典|花絮|幕后|幕後|采访|採訪|"
    r"Extras?|Featurettes?|(?<![A-Za-z0-9])(?:SP|Special|OVA|OAD)(?![A-Za-z0-9]))",
    re.IGNORECASE,
)
_LEADING_NUM_RE = re.compile(
    r"^\s*(?:[\[(（【]\s*(\d{1,4})\s*[\])）】]|(?:[-–—]\s*)?(\d{1,4})(?=[\s._\-–—]|$))(.*)$"
)
_HYPHEN_CODE_PREFIX_RE = re.compile(r"^\s*\d+-\d+-\d+(?:[\s._\-]|$)")
_NUM_UNIT_TAIL_RE = re.compile(
    r"^(?:[KkPpIi](?![A-Za-z])|bit\b|fps\b|帧|天|周年|年|月)", re.IGNORECASE
)
_EXCLUDED_PURE_EP_NUMS = frozenset({480, 720, 1080, 2160})
_MAX_MATCH_KEY_LEN = 255
_SPECIAL_LEADING_BRACKET_RE = re.compile(r"^\s*(?:[\[(（【][^\])）】]{1,40}[\])）】]\s*)+")
_SPECIAL_TITLE_TECH_RE = re.compile(
    r"(?:"
    r"4K\s*\d{2,3}\s*(?:fps|帧)|8K\s*\d{2,3}\s*(?:fps|帧)|\d{2,3}\s*(?:fps|帧)"
    r"|无字幕版本|无字幕|软字幕|硬字幕|内嵌简中字幕|内嵌繁中字幕|内嵌中英字幕|内嵌字幕"
    r"|内封简繁英字幕|内封简繁英|内封简繁字幕|内封字幕"
    r"|简繁英字|简繁英|简繁字幕|简繁|简中|繁中|中英双语|中英字幕|中英|中字|英字|日字|韩字"
    r"|杜比视界|杜比全景声|杜比|高码率|高码版|高码|蓝光原盘|原盘|臻彩|帧享"
    r"|(?<![A-Za-z0-9])(?:"
    r"2160p|1080p|1080i|720p|480p|4k|8k|2k|uhd"
    r"|hdr10\+|hdr10plus|hdr10|dolby[\s._-]?vision|dovi|dv|hlg|hdr|sdr"
    r"|web-?dl|webrip|bdremux|bdrip|blu-?ray|remux|hdtv|dvdrip"
    r"|h\.?265|h\.?264|hevc|avc|x265|x264|av1|vp9|10bit|8bit|12bit"
    r"|truehd|atmos|dts-?hd(?:\s*ma)?|dts|eac3|ddp(?:\s*\d\.\d)?|dd\+?\s*\d\.\d|ac3|aac|flac|opus"
    r"|edition-[A-Za-z0-9._-]+"
    r")(?![A-Za-z0-9])"
    r")",
    re.IGNORECASE,
)

_HDR_RE = re.compile(
    r"(?<![A-Za-z0-9])(DV|DoVi|Dolby[\s._-]?Vision|杜比视界|杜比|HDR10\+|HDR10Plus|HDR10|HLG|HDR)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_RES_FALLBACK_RE = re.compile(
    r"(?<![A-Za-z0-9])(2160p|4k|uhd|1080p|1080i|720p|480p)(?![A-Za-z])",
    re.IGNORECASE,
)
_VCODEC_FALLBACK_RE = re.compile(
    r"(?<![A-Za-z0-9])(h\.?\s*265|x265|hevc|h\.?\s*264|x264|avc|av1|vp9)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
_ACODEC_FALLBACK_RE = re.compile(
    r"(?<![A-Za-z0-9])(truehd|atmos|dts-?hd|dts|eac3|ddp(?:\s*\d\.\d)?|dd\+?\s*\d\.\d|ac3|aac|flac|opus)(?![A-Za-z0-9])",
    re.IGNORECASE,
)

# Bracket block scanner for edition/quality dir detection
_BRACKET_BLOCK_RE = re.compile(
    r"\(([^()]*)\)|（([^（）]*)）|\[([^\[\]]*)\]|【([^【】]*)】|\{([^{}]*)\}|〔([^〔〕]*)〕"
)

# Packaging/edition/technical token matcher (ordered longer -> shorter)
_PACKAGING_TOKEN_RE = re.compile(
    r"(?:"
    r"4K\s*\d{2,3}\s*(?:fps|帧)|8K\s*\d{2,3}\s*(?:fps|帧)|\d{2,3}\s*(?:fps|帧)"
    r"|全\s*\d{1,4}\s*集|全集|完结|合集"
    r"|无字幕版本|无字幕|软字幕|硬字幕|内嵌简中字幕|内嵌繁中字幕|内嵌中英字幕|内嵌字幕"
    r"|内封简繁英字幕|内封简繁英|内封简繁字幕|内封字幕"
    r"|简繁英字|简繁英|简繁字幕|简繁|简中|繁中|中英双语|中英字幕|中英|中字|英字|日字|韩字"
    r"|国粤双语|国粤|双语|国语|粤语|日语|韩语|英语|字幕"
    r"|内嵌|内封|外挂"
    r"|杜比视界|杜比全景声|杜比|高码率|高码版|高码|官方正式版|正式版|未删减版|未删减"
    r"|导演剪辑版|加长版|蓝光原盘|蓝光|原盘|重制版|修复版|收藏版|典藏版|臻彩|帧享|超清|高清"
    r"|B站|版本|版"
    r"|(?<![A-Za-z0-9])(?:"
    r"2160p|1080p|1080i|720p|480p|4k|8k|2k|uhd"
    r"|hdr10\+|hdr10plus|hdr10|dolby[\s._-]?vision|dovi|dv|hlg|hdr|sdr"
    r"|web-?dl|webrip|bdremux|bdrip|blu-?ray|remux|hdtv|dvdrip"
    r"|h\.?265|h\.?264|hevc|avc|x265|x264|av1|vp9|10bit|8bit|12bit"
    r"|truehd|atmos|dts-?hd(?:\s*ma)?|dts|eac3|ddp(?:\s*\d\.\d)?|dd\+?\s*\d\.\d|ac3|aac|flac|opus"
    r"|netflix|nf|amzn|dsnp|atvp|hmax|hbo|iqiyi|iq|youku|bilibili|tx"
    r"|edition-[A-Za-z0-9._-]+"
    r"|(?:5\.1|7\.1|2\.0)(?:ch)?"
    r")(?![A-Za-z0-9])"
    r")(?:\s*-\s*[A-Za-z0-9_@]+)?",
    re.IGNORECASE,
)

# Extra loose tokens allowed inside bracketed tech blocks (e.g. release group name like `Celdra`)
_BRACKET_TECH_BLOCK_RES_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:2160p|1080p|1080i|720p|480p|4k|8k|uhd|web-?dl|webrip|blu-?ray|remux|"
    r"h\.?265|h\.?264|hevc|avc|x265|x264|hdr10\+?|dovi|dv|eac3|ddp|ac3|truehd|atmos|dts|aac|"
    r"10bit|8bit|nf|amzn|dsnp|atvp|hmax|iq|edition-)(?![A-Za-z0-9])",
    re.IGNORECASE,
)

_GENERIC_DIRS = frozenset(
    {
        "movies",
        "movie",
        "film",
        "films",
        "tv",
        "tvshows",
        "tv shows",
        "series",
        "shows",
        "anime",
        "电影",
        "剧集",
        "电视剧",
        "动漫",
        "番剧",
        "视频",
        "media",
    }
)

# Subtitle language token -> (BCP/ISO code, human-readable display title)
_SUB_BILINGUAL_COMPOUND_RE = re.compile(
    r"(?:chs&eng|chs\.eng|sc&en|zh[-_]en|bilingual)",
    re.IGNORECASE,
)
_SUB_FLAG_TOKENS: frozenset[str] = frozenset({"default", "def", "forced", "sdh", "hi", "cc"})
_SUB_LANG_TOKENS: list[tuple[tuple[str, ...], str, str]] = [
    (("chs&eng", "chs.eng", "sc&en", "zh-en", "zh_en", "bilingual", "双语"), "zh", "中英双语"),
    (
        ("chs", "sc", "gb", "zh-cn", "zh_cn", "zh-hans", "zh_hans", "hans", "简体", "简中"),
        "chi",
        "简体中文",
    ),
    (
        (
            "cht",
            "tc",
            "big5",
            "zh-tw",
            "zh_tw",
            "zh-hk",
            "zh_hk",
            "zh-hant",
            "zh_hant",
            "hant",
            "繁体",
            "繁中",
        ),
        "chi",
        "繁体中文",
    ),
    (("chi", "zho", "zh", "cn", "中文", "中字"), "chi", "中文"),
    (("eng", "en", "english", "英文", "英字"), "eng", "English"),
    (("jpn", "jp", "ja", "japanese", "日文", "日字"), "jpn", "日本語"),
    (("kor", "kr", "ko", "korean", "韩文"), "kor", "한국어"),
    (("fre", "fra", "fr", "french"), "fre", "Français"),
    (("deu", "ger", "de", "german"), "deu", "Deutsch"),
    (("spa", "es", "spanish"), "spa", "Español"),
    (("rus", "ru", "russian"), "rus", "Русский"),
]


@dataclass(slots=True, frozen=True)
class ParsedMediaInfo:
    """Structured metadata extracted purely from file path & filename."""

    item_type: str  # 'Movie' | 'Episode'
    title: str
    year: int | None
    series_title: str | None
    series_year: int | None
    season: int | None
    episode: int | None
    resolution: str | None
    video_codec: str | None
    audio_codec: str | None
    hdr_type: str | None
    container: str
    match_key: str  # Movie match_key or Series match_key base
    is_special: bool = False
    year_is_season_year: bool = False
    filename_title: str | None = None


@dataclass(slots=True, frozen=True)
class ParsedSubtitleInfo:
    """Structured subtitle language/codec metadata from filename."""

    codec: str
    language: str
    display_title: str
    is_default: bool
    is_forced: bool


def _parse_cn_or_int(raw: str) -> int | None:
    if not raw:
        return None
    if raw.isdigit():
        return int(raw)
    if raw in _CN_NUM_MAP:
        return _CN_NUM_MAP[raw]
    total = 0
    current = 0
    for ch in raw:
        val = _CN_NUM_MAP.get(ch)
        if val is None:
            return None
        if val in {10, 100}:
            if current == 0:
                current = 1
            total += current * val
            current = 0
        else:
            current = current * 10 + val
    return total + current


def _clean_noise_text(value: str) -> str:
    cleaned = strip_invisible_chars(value)
    cleaned = _TMDB_TAG_RE.sub(" ", cleaned)
    cleaned = _EDITION_TAG_RE.sub(" ", cleaned)
    cleaned = _AD_BRACKET_RE.sub(" ", cleaned)
    cleaned = _DOUBAN_PREFIX_RE.sub("", cleaned)
    cleaned = _TRAILING_SUBGROUP_RE.sub("", cleaned)
    cleaned = _TRAILING_COPY_INDEX_RE.sub("", cleaned)
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


def _strip_tech_bracket_blocks(text: str) -> tuple[str, bool]:
    """Remove bracketed blocks dominated by technical/source/codec/subtitle tokens."""
    removed_any = False

    def _replace(match: re.Match[str]) -> str:
        nonlocal removed_any
        inner = next((g for g in match.groups() if g is not None), "").strip()
        if not inner:
            return " "
        stripped = _PACKAGING_TOKEN_RE.sub(" ", inner)
        if not _SUBSTANTIVE_CHAR_RE.search(stripped):
            if stripped != inner:
                removed_any = True
                return " "
            return match.group(0)
        # Also allow a trailing release group name inside a multi-token tech block
        if _BRACKET_TECH_BLOCK_RES_RE.search(inner):
            tokens_left = [
                tok
                for tok in re.split(r"[\s._\-/+]+", stripped)
                if tok and _SUBSTANTIVE_CHAR_RE.search(tok)
            ]
            if len(tokens_left) <= 1 and all(
                re.fullmatch(r"[A-Za-z0-9@]+", tok) for tok in tokens_left
            ):
                removed_any = True
                return " "
        return match.group(0)

    out = _BRACKET_BLOCK_RE.sub(_replace, text)
    return out, removed_any


def is_season_or_special_dir(segment: str) -> tuple[bool, int | None, bool, str | None]:
    """Classify a directory segment as regular season or specials directory.

    Returns `(matched, season_number, is_special, special_label)`.
    """
    cleaned = _MULTI_SPACE_RE.sub(" ", strip_invisible_chars(segment)).strip()
    if not cleaned:
        return False, None, False, None

    low = cleaned.lower()
    if low in _EXPLICIT_SPECIAL_DIRS:
        return True, 0, True, cleaned

    if _SPECIAL_PREFIX_DIR_RE.match(cleaned):
        return True, 0, True, cleaned

    m_season = _REGULAR_SEASON_DIR_RE.match(cleaned)
    if m_season:
        raw_num = m_season.group(1) or m_season.group(2) or m_season.group(3)
        num = _parse_cn_or_int(raw_num) if raw_num is not None else None
        if num is not None:
            if num == 0:
                return True, 0, True, cleaned
            return True, num, False, None

    return False, None, False, None


def is_edition_or_quality_dir(segment: str) -> bool:
    """Return True if a directory name contains only quality/edition/subtitle/release tags."""
    cleaned = _MULTI_SPACE_RE.sub(" ", strip_invisible_chars(segment)).strip()
    if not cleaned:
        return False

    after_brackets, matched_bracket = _strip_tech_bracket_blocks(cleaned)
    after_tokens = _PACKAGING_TOKEN_RE.sub(" ", after_brackets)
    matched_token = after_tokens != after_brackets

    if not matched_bracket and not matched_token:
        return False

    # Reject if any substantive word/number remains outside punctuation/separators
    return not _SUBSTANTIVE_CHAR_RE.search(after_tokens)


def _split_relative_dir(dir_path: str, mount_root: str) -> tuple[str, list[str]]:
    norm_dir = normalize_drive_path(dir_path)
    norm_root = normalize_drive_path(mount_root)
    if norm_root != "/" and (norm_dir == norm_root or norm_dir.startswith(norm_root + "/")):
        base_prefix = norm_root
        rel = norm_dir[len(norm_root) :].strip("/")
    else:
        base_prefix = "/"
        rel = norm_dir.strip("/")
    segments = [seg for seg in rel.split("/") if seg] if rel else []
    return base_prefix, segments


def _join_mount_segments(base_prefix: str, segments: list[str]) -> str:
    if not segments:
        return base_prefix
    if base_prefix == "/":
        return normalize_drive_path("/" + "/".join(segments))
    return normalize_drive_path(base_prefix + "/" + "/".join(segments))


def _is_generic_container_dir(segment: str) -> bool:
    return normalize_match_token(segment) in _GENERIC_DIRS


def resolve_series_root_dir(dir_path: str, mount_root: str = "/") -> str:
    """Resolve the logical Series root directory from any episode/season/packaging directory."""
    base_prefix, segments = _split_relative_dir(dir_path, mount_root)
    if not segments:
        return base_prefix

    first_season_idx: int | None = None
    for idx, seg in enumerate(segments):
        matched, _, _, _ = is_season_or_special_dir(seg)
        if matched:
            first_season_idx = idx
            break

    scan_end = (
        first_season_idx
        if (first_season_idx is not None and first_season_idx > 0)
        else len(segments)
    )
    for idx in range(scan_end - 1, -1, -1):
        seg = segments[idx]
        if _is_generic_container_dir(seg) or is_edition_or_quality_dir(seg):
            continue
        return _join_mount_segments(base_prefix, segments[: idx + 1])
    return base_prefix


def resolve_movie_root_dir(dir_path: str, mount_root: str = "/") -> str:
    """Resolve the logical Movie root directory, skipping generic and packaging subdirectories."""
    base_prefix, segments = _split_relative_dir(dir_path, mount_root)
    if not segments:
        return base_prefix

    for idx in range(len(segments) - 1, -1, -1):
        seg = segments[idx]
        if _is_generic_container_dir(seg) or is_edition_or_quality_dir(seg):
            continue
        return _join_mount_segments(base_prefix, segments[: idx + 1])
    return base_prefix


@lru_cache(maxsize=2048)
def _resolve_tv_dir_structure(
    segments: tuple[str, ...],
) -> tuple[str | None, int | None, bool, str | None, tuple[str, ...]]:
    """Analyze TV path segments.

    Returns `(series_dir, dir_season, is_special_dir, special_label, packaging_dirs)`.
    Inner special directories override outer season directories.
    """
    if not segments:
        return None, None, False, None, ()

    first_season_idx: int | None = None
    for idx, seg in enumerate(segments):
        matched, _, _, _ = is_season_or_special_dir(seg)
        if matched:
            first_season_idx = idx
            break

    dir_season: int | None = None
    is_special_dir = False
    special_label: str | None = None
    packaging_dirs: list[str] = []

    if first_season_idx is not None:
        for seg in segments[first_season_idx:]:
            matched, s_num, is_spec, spec_label = is_season_or_special_dir(seg)
            if matched:
                if is_spec:
                    is_special_dir = True
                    dir_season = 0
                    special_label = spec_label
                elif s_num is not None and not is_special_dir:
                    dir_season = s_num
            elif is_edition_or_quality_dir(seg):
                packaging_dirs.append(seg)

        series_dir: str | None = None
        for idx in range(first_season_idx - 1, -1, -1):
            seg = segments[idx]
            if _is_generic_container_dir(seg):
                continue
            if is_edition_or_quality_dir(seg):
                packaging_dirs.append(seg)
                continue
            series_dir = seg
            break
        return series_dir, dir_season, is_special_dir, special_label, tuple(packaging_dirs)

    series_dir = None
    for idx in range(len(segments) - 1, -1, -1):
        seg = segments[idx]
        if _is_generic_container_dir(seg):
            continue
        if is_edition_or_quality_dir(seg):
            packaging_dirs.append(seg)
            continue
        series_dir = seg
        break
    return series_dir, None, False, None, tuple(packaging_dirs)


def _resolve_movie_dir_structure(segments: list[str]) -> tuple[str | None, list[str]]:
    packaging_dirs: list[str] = []
    for idx in range(len(segments) - 1, -1, -1):
        seg = segments[idx]
        if _is_generic_container_dir(seg):
            continue
        if is_edition_or_quality_dir(seg):
            packaging_dirs.append(seg)
            continue
        return seg, packaging_dirs
    return None, packaging_dirs


def is_video_file(file_name: str) -> bool:
    """Return True if filename extension is in VIDEO_EXTENSIONS."""
    _, ext = posixpath.splitext(file_name)
    return ext.lower() in VIDEO_EXTENSIONS


def is_subtitle_file(file_name: str) -> bool:
    """Return True if filename extension is in SUBTITLE_EXTENSIONS."""
    _, ext = posixpath.splitext(file_name)
    return ext.lower() in SUBTITLE_EXTENSIONS


def _normalize_hdr(value: str | list[str] | None, file_name: str) -> str | None:
    m = _HDR_RE.search(file_name)
    if m:
        token = m.group(1).upper().replace(" ", "").replace("-", "").replace("_", "")
        if token in {"DV", "DOVI", "DOLBYVISION", "杜比视界", "杜比"}:
            return "DoVi"
        if token in {"HDR10+", "HDR10PLUS"}:
            return "HDR10+"
        if token == "HDR10":
            return "HDR10"
        if token == "HLG":
            return "HLG"
        return "HDR"
    if not value:
        return None
    joined = " ".join(value) if isinstance(value, list) else str(value)
    upper = joined.upper()
    if "DOLBY VISION" in upper or "DOVI" in upper:
        return "DoVi"
    if "HDR10+" in upper:
        return "HDR10+"
    if "HDR10" in upper:
        return "HDR10"
    if "HDR" in upper:
        return "HDR"
    return None


def _normalize_video_codec(raw: object) -> str | None:
    if not raw:
        return None
    s = str(raw).upper()
    if "265" in s or "HEVC" in s:
        return "HEVC"
    if "264" in s or "AVC" in s:
        return "H264"
    if "AV1" in s:
        return "AV1"
    if "VP9" in s:
        return "VP9"
    return s


def _normalize_audio_codec(raw: object) -> str | None:
    if not raw:
        return None
    s = str(raw).upper()
    if "TRUEHD" in s:
        return "TrueHD"
    if "ATMOS" in s:
        return "Atmos"
    if "DTS" in s:
        return "DTS"
    if "EAC3" in s or "DDP" in s or "DD+" in s or "DOLBY DIGITAL PLUS" in s:
        return "EAC3"
    if "AC3" in s or "DOLBY DIGITAL" in s:
        return "AC3"
    if "AAC" in s:
        return "AAC"
    if "FLAC" in s:
        return "FLAC"
    if "OPUS" in s:
        return "Opus"
    return s


def _normalize_resolution(raw: object, file_name: str) -> str | None:
    text = f"{raw or ''} {file_name}".lower()
    if "2160p" in text or "4k" in text or "uhd" in text:
        return "2160p"
    if "1080p" in text or "1080i" in text:
        return "1080p"
    if "720p" in text:
        return "720p"
    if "480p" in text:
        return "480p"
    return str(raw) if raw else None


def _extract_tech_specs(text: str) -> tuple[str | None, str | None, str | None, str | None]:
    """Regex-extract `(resolution, video_codec, audio_codec, hdr_type)` from packaging text."""
    cleaned = strip_invisible_chars(text)
    resolution: str | None = None
    m_res = _RES_FALLBACK_RE.search(cleaned)
    if m_res:
        resolution = _normalize_resolution(m_res.group(1), cleaned)

    video_codec: str | None = None
    m_vc = _VCODEC_FALLBACK_RE.search(cleaned)
    if m_vc:
        video_codec = _normalize_video_codec(m_vc.group(1))

    audio_codec: str | None = None
    m_ac = _ACODEC_FALLBACK_RE.search(cleaned)
    if m_ac:
        audio_codec = _normalize_audio_codec(m_ac.group(1))

    hdr_type = _normalize_hdr(None, cleaned)
    return resolution, video_codec, audio_codec, hdr_type


@lru_cache(maxsize=2048)
def _extract_title_and_year(text: str) -> tuple[str, int | None]:
    cleaned = _clean_noise_text(text)
    cleaned_no_tech, _ = _strip_tech_bracket_blocks(cleaned)
    cleaned_no_tech = _MULTI_SPACE_RE.sub(" ", cleaned_no_tech).strip()

    year: int | None = None
    m_by = _BRACKETED_YEAR_RE.search(cleaned_no_tech)
    if m_by:
        year = int(m_by.group(1))
    else:
        m_year = _YEAR_RE.search(cleaned_no_tech)
        if m_year:
            year = int(m_year.group(1))

    # Strip trailing bracketed year while preserving pure-year titles like "1917" / "2012"
    stripped = _TRAILING_BRACKETED_YEAR_RE.sub("", cleaned_no_tech).strip()

    if _HAS_CJK_RE.search(stripped):
        # Avoid guessit mangling CJK titles such as "W-两个世界" or "A计划"
        return (stripped or cleaned_no_tech or text.strip()), year

    if re.fullmatch(r"(?:19|20)\d{2}", stripped):
        return stripped, int(stripped)

    try:
        info = guessit(cleaned_no_tech, options={"type": "movie"})
        guess_title = info.get("title")
        guess_year = info.get("year")
        if isinstance(guess_year, int) and year is None:
            year = guess_year
        if guess_title:
            title = str(guess_title).strip()
            if title and normalize_match_token(title):
                return title, year
    except Exception:
        pass

    fallback = re.sub(r"\s*[\(\[（【〔]?(?:19|20)\d{2}[\)\]）】〕]?\s*$", "", stripped).strip()
    return (fallback or stripped or cleaned_no_tech or text.strip()), year


@lru_cache(maxsize=2048)
def _parse_series_dir(series_dir: str) -> tuple[str, int | None, int | None, bool]:
    """Parse `(title, year, embedded_season, year_is_season_year)` from Series root directory."""
    cleaned = _clean_noise_text(series_dir)
    cleaned, _ = _strip_tech_bracket_blocks(cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()

    year: int | None = None
    embedded_season: int | None = None
    work = cleaned

    # 1. Strip trailing bracketed year (e.g. `幸福伽菜子的快乐杀手生活S2（2026）`)
    m_trail_y = _TRAILING_BRACKETED_YEAR_RE.search(work)
    if m_trail_y:
        year = int(m_trail_y.group(1))
        work = work[: m_trail_y.start()].strip()

    # 2. Strip trailing season range (e.g. `S01-S04`, `第1-4季`, `全8季`) without fixing a season
    m_range = _SERIES_SEASON_RANGE_RE.search(work)
    if m_range:
        work = work[: m_range.start()].strip()
    else:
        # 3. Strip trailing single season (CJK-safe, rejects PS2/DS9/iOS2)
        m_single = _SERIES_SINGLE_SEASON_RE.search(work)
        if m_single:
            raw_s = m_single.group(1) or m_single.group(2) or m_single.group(3)
            parsed_s = _parse_cn_or_int(raw_s) if raw_s is not None else None
            if parsed_s is not None:
                embedded_season = parsed_s
                work = work[: m_single.start()].strip()

    # 4. Handle year bracket before season tag (e.g. `Foo (2022) S02`)
    if year is None:
        m_trail_y2 = _TRAILING_BRACKETED_YEAR_RE.search(work)
        if m_trail_y2:
            year = int(m_trail_y2.group(1))
            work = work[: m_trail_y2.start()].strip()

    title, fallback_year = _extract_title_and_year(work or cleaned)
    if year is None:
        year = fallback_year

    year_is_season_year = bool(
        embedded_season is not None and embedded_season >= 2 and year is not None
    )
    return title, year, embedded_season, year_is_season_year


def _build_safe_match_key(
    prefix: str, norm_token: str, year: int | None, fallback_path: str
) -> str:
    """Build a deterministic match_key strictly <= 255 characters for PostgreSQL compatibility."""
    if not norm_token:
        return f"file:{sha256_hex(fallback_path)[:16]}"
    full_key = f"{prefix}:{norm_token}:{year or 0}"
    if len(full_key) <= _MAX_MATCH_KEY_LEN:
        return full_key
    suffix = f":{sha256_hex(full_key)[:16]}"
    return f"{full_key[: _MAX_MATCH_KEY_LEN - len(suffix)]}{suffix}"


def _build_series_title_pattern(series_title: str | None) -> re.Pattern[str] | None:
    if not series_title:
        return None
    parts = [p for p in re.split(r"[\s._\-]+", series_title.strip()) if p]
    if not parts:
        return None
    return re.compile(r"[\s._\-]*".join(re.escape(p) for p in parts), re.IGNORECASE)


def _strip_series_title_from_stem(stem: str, series_title: str | None) -> str:
    pat = _build_series_title_pattern(series_title)
    if pat is None:
        return stem
    return pat.sub(" ", stem).strip()


def _find_ep_match(stem_clean: str) -> tuple[re.Match[str] | None, int | None]:
    for m in _EP_RE.finditer(stem_clean):
        prefix = m.group(1)
        dot = m.group(2)
        num_str = m.group(4)
        num = int(num_str)
        if prefix.upper() == "E" and len(num_str) == 4 and (1900 <= num <= 2099):
            continue
        if prefix.upper() == "E" and dot and len(num_str) == 4:
            continue
        return m, num
    return None, None


def _clean_special_title(stem_clean: str, special_label: str | None) -> str:
    # Strip leading fansub/release bracket tags (e.g. `【tvzongheba】上` -> `上`)
    # and technical tokens without mangling normal words containing `版` (e.g. `出版背后的故事`).
    display_stem = _SPECIAL_LEADING_BRACKET_RE.sub("", stem_clean)
    display_stem = _SPECIAL_TITLE_TECH_RE.sub(" ", display_stem)
    display_stem = _MULTI_SPACE_RE.sub(" ", display_stem).strip(" ._-–—")
    if not display_stem:
        display_stem = _SPECIAL_TITLE_TECH_RE.sub(" ", stem_clean)
        display_stem = _MULTI_SPACE_RE.sub(" ", display_stem).strip(" ._-–—")
    if not display_stem:
        display_stem = stem_clean.strip(" ._-–—")

    if special_label:
        clean_label = _MULTI_SPACE_RE.sub(" ", strip_invisible_chars(special_label)).strip()
        is_generic = bool(_GENERIC_SPECIAL_LABEL_RE.match(clean_label))
        if not is_generic:
            if display_stem and clean_label.lower() not in display_stem.lower():
                return f"{clean_label} - {display_stem}"
            return clean_label
    return display_stem or "特别篇"


def _extract_leading_episode_num(
    stem_clean: str, *, series_title: str | None = None
) -> int | None:
    stripped = stem_clean.strip()
    if not stripped:
        return None
    pat = _build_series_title_pattern(series_title)
    if pat is not None:
        m_prefix = re.match(
            rf"^\s*(?:{pat.pattern})(?:[\s._\-–—]+|$)(.*)$", stripped, re.IGNORECASE
        )
        if m_prefix:
            stripped = m_prefix.group(1).strip()
            if not stripped:
                return None
    if _HYPHEN_CODE_PREFIX_RE.match(stripped):
        return None
    if re.fullmatch(r"\d{1,4}", stripped):
        num = int(stripped)
        if (1800 <= num <= 2099) or num in _EXCLUDED_PURE_EP_NUMS:
            return None
        return num
    m = _LEADING_NUM_RE.match(stripped)
    if m:
        bracketed_num = m.group(1)
        plain_num = m.group(2)
        num_str = bracketed_num or plain_num
        tail = m.group(3) or ""
        if num_str is not None and (
            bracketed_num is not None or not _NUM_UNIT_TAIL_RE.match(tail)
        ):
            num = int(num_str)
            if not (1800 <= num <= 2099) and num not in _EXCLUDED_PURE_EP_NUMS:
                return num
    return None


def _relative_dir_segments(file_path: str, mount_root: str) -> list[str]:
    norm_file = normalize_drive_path(file_path)
    parent = posixpath.dirname(norm_file)
    _, segments = _split_relative_dir(parent, mount_root)
    return segments


def _extract_filename_title(
    stem_clean: str,
    guessed: dict[str, object],
    *,
    marker_start: int | None,
    has_leading_ep: bool,
) -> str | None:
    if marker_start is None or marker_start <= 0 or has_leading_ep:
        return None
    prefix_raw = stem_clean[:marker_start]
    prefix_clean = _clean_noise_text(prefix_raw)
    prefix_clean = _TRAILING_BRACKETED_YEAR_RE.sub("", prefix_clean)
    prefix_clean = re.sub(r"[\s._\-–—]+(?:19|20)\d{2}[\s._\-–—]*$", "", prefix_clean)
    prefix_clean = prefix_clean.strip(" ._-–—()（）[]【】")
    if not prefix_clean:
        return None
    if re.fullmatch(r"\d+", prefix_clean):
        return None
    if _SPECIAL_KEYWORD_RE.fullmatch(prefix_clean):
        return None
    if is_edition_or_quality_dir(prefix_clean):
        return None
    if not normalize_match_token(prefix_clean):
        return None

    # Prefer guessit's cleaned title for Latin strings when it matches prefix;
    # keep prefix directly for CJK so guessit never mangles titles like `顶楼S01E01`.
    if _HAS_CJK_RE.search(prefix_clean):
        return prefix_clean
    raw = guessed.get("title")
    if raw:
        cleaned = _clean_noise_text(str(raw))
        if (
            cleaned
            and not re.fullmatch(r"\d+", cleaned)
            and not _SPECIAL_KEYWORD_RE.fullmatch(cleaned)
            and normalize_match_token(cleaned)
        ):
            return cleaned
    return prefix_clean


def parse_media_path(
    file_path: str,
    *,
    collection_type: str,
    mount_root: str = "/",
) -> ParsedMediaInfo:
    """Parse a cloud drive video path into structured media metadata without ffprobe."""
    norm_path = normalize_drive_path(file_path)
    raw_file_name = posixpath.basename(norm_path)
    file_name = _MULTI_SPACE_RE.sub(" ", strip_invisible_chars(raw_file_name)).strip()
    raw_stem, ext = posixpath.splitext(file_name)
    stem_clean = _clean_noise_text(raw_stem)
    container = ext.lstrip(".").lower() or "mp4"
    segments = _relative_dir_segments(norm_path, mount_root)

    is_tv = collection_type == "tvshows"
    guess_type = "episode" if is_tv else "movie"
    guess_input = f"{stem_clean}{ext}" if stem_clean else file_name
    try:
        guessed = guessit(guess_input, options={"type": guess_type})
    except Exception:
        guessed = {}

    resolution = _normalize_resolution(guessed.get("screen_size"), file_name)
    video_codec = _normalize_video_codec(guessed.get("video_codec"))
    audio_codec = _normalize_audio_codec(guessed.get("audio_codec"))
    hdr_type = _normalize_hdr(guessed.get("other"), file_name)

    if is_tv:
        series_dir, dir_season, is_special_dir, special_label, packaging_dirs = (
            _resolve_tv_dir_structure(tuple(segments))
        )

        # Fill missing tech specs from skipped packaging subdirectories
        if packaging_dirs and (
            resolution is None or video_codec is None or audio_codec is None or hdr_type is None
        ):
            pkg_res, pkg_vc, pkg_ac, pkg_hdr = _extract_tech_specs(" ".join(packaging_dirs))
            resolution = resolution or pkg_res
            video_codec = video_codec or pkg_vc
            audio_codec = audio_codec or pkg_ac
            hdr_type = hdr_type or pkg_hdr

        dir_series_title: str | None = None
        dir_series_year: int | None = None
        dir_embedded_season: int | None = None
        year_is_season_year = False
        if series_dir:
            dir_series_title, dir_series_year, dir_embedded_season, year_is_season_year = (
                _parse_series_dir(series_dir)
            )

        season: int | None = None
        episode: int | None = None
        is_special = False
        has_regular_ep = False
        marker_start: int | None = None
        has_leading_ep = False

        # 1. CJK-safe SxxExx
        m_se = _SXXEXX_RE.search(stem_clean)
        if m_se:
            season = int(m_se.group(1))
            episode = int(m_se.group(2))
            has_regular_ep = True
            marker_start = m_se.start()
            if season == 0:
                is_special = True
        else:
            # 2. 1x02 format
            m_nx = _NXNN_RE.search(stem_clean)
            if m_nx:
                season = int(m_nx.group(1))
                episode = int(m_nx.group(2))
                has_regular_ep = True
                marker_start = m_nx.start()
                if season == 0:
                    is_special = True
            else:
                # 3. Chinese Season + Episode
                m_cn_se = _CN_SEASON_EP_RE.search(stem_clean)
                if m_cn_se:
                    season = _parse_cn_or_int(m_cn_se.group(1))
                    episode = _parse_cn_or_int(m_cn_se.group(2))
                    has_regular_ep = True
                    marker_start = m_cn_se.start()
                    if season == 0:
                        is_special = True
                else:
                    # 4. Explicit numbered special (overrides outer Season 01 dir!)
                    m_sp_num = _SPECIAL_NUM_RE.search(stem_clean)
                    if m_sp_num:
                        season = 0
                        episode = int(m_sp_num.group(1))
                        is_special = True
                        marker_start = m_sp_num.start()
                    else:
                        # 5. CJK-safe single episode (第X集 / EP03 / E01)
                        m_cn_s = _CN_SEASON_RE.search(stem_clean)
                        if m_cn_s:
                            season = _parse_cn_or_int(m_cn_s.group(1))
                            marker_start = m_cn_s.start()
                        m_cn_e = _CN_EPISODE_RE.search(stem_clean)
                        if m_cn_e:
                            episode = _parse_cn_or_int(m_cn_e.group(1))
                            has_regular_ep = True
                            if marker_start is None or m_cn_e.start() < marker_start:
                                marker_start = m_cn_e.start()
                        else:
                            m_ep, ep_num = _find_ep_match(stem_clean)
                            if m_ep is not None and ep_num is not None:
                                episode = ep_num
                                has_regular_ep = True
                                if marker_start is None or m_ep.start() < marker_start:
                                    marker_start = m_ep.start()

        # 5.5 Inside a regular season dir (>= 1), leading episode number takes priority over
        # _SPECIAL_KEYWORD_RE (e.g. `01.幕后之王.mkv`, `03.Special.Delivery.mkv`).
        if (
            not has_regular_ep
            and not is_special
            and not is_special_dir
            and dir_season is not None
            and dir_season >= 1
        ):
            lead_ep_reg = _extract_leading_episode_num(
                stem_clean, series_title=dir_series_title
            )
            if lead_ep_reg is not None:
                episode = lead_ep_reg
                has_regular_ep = True
                has_leading_ep = True

        # 6. Unnumbered special detection (strip series_title first so titles like `幕后之王`
        # do not trigger false special classification).
        stem_for_special = _strip_series_title_from_stem(stem_clean, dir_series_title)
        if not has_regular_ep and not is_special and (
            is_special_dir or _SPECIAL_KEYWORD_RE.search(stem_for_special)
        ):
            season = 0
            episode = None
            is_special = True

        # 7. Pure-numeric / leading-numeric episode (only for non-specials)
        if not is_special and episode is None:
            lead_ep = _extract_leading_episode_num(stem_clean, series_title=dir_series_title)
            if lead_ep is not None:
                episode = lead_ep
                has_leading_ep = True

        # 8. guessit fallback — strictly skipped when is_special=True (H1)
        if not is_special:
            if season is None and dir_season is not None:
                season = dir_season
            elif season is None and dir_embedded_season is not None:
                season = dir_embedded_season
            elif season is None and isinstance(guessed.get("season"), int):
                g_season = guessed["season"]
                if 0 <= g_season <= 200:
                    season = g_season
            if episode is None and isinstance(guessed.get("episode"), int):
                g_ep = guessed["episode"]
                # Avoid guessit hijacking title years/codes like `1899.The.Ship.mkv`
                if not (
                    1800 <= g_ep <= 2099
                    and re.match(rf"^\s*{g_ep}(?:[\s._\-]|$)", stem_clean)
                ):
                    episode = g_ep

        if season is None:
            if dir_season is not None:
                season = dir_season
            elif dir_embedded_season is not None:
                season = dir_embedded_season
            else:
                season = 1
        if season == 0:
            is_special = True

        if not is_special and episode is None:
            episode = 1

        filename_title = _extract_filename_title(
            stem_clean,
            guessed,
            marker_start=marker_start,
            has_leading_ep=has_leading_ep,
        )
        raw_series_title = dir_series_title or filename_title
        # Series root explicit year always takes priority over single-episode filename year
        series_year = (
            dir_series_year
            if dir_series_year is not None
            else (guessed.get("year") if isinstance(guessed.get("year"), int) else None)
        )
        if not raw_series_title:
            raw_series_title = stem_clean or raw_stem

        norm_series = normalize_match_token(raw_series_title)
        series_match_key = _build_safe_match_key("name", norm_series, series_year, norm_path)

        if is_special:
            ep_title = _clean_special_title(stem_clean, special_label)
        else:
            ep_title_raw = guessed.get("episode_title")
            ep_title = (
                _clean_noise_text(str(ep_title_raw))
                if ep_title_raw and _clean_noise_text(str(ep_title_raw))
                else f"第 {episode} 集"
            )

        return ParsedMediaInfo(
            item_type="Episode",
            title=ep_title,
            year=series_year,
            series_title=raw_series_title,
            series_year=series_year,
            season=season,
            episode=episode,
            resolution=resolution,
            video_codec=video_codec,
            audio_codec=audio_codec,
            hdr_type=hdr_type,
            container=container,
            match_key=series_match_key,
            is_special=is_special,
            year_is_season_year=year_is_season_year,
            filename_title=filename_title,
        )

    # Movie parsing
    movie_dir, packaging_dirs = _resolve_movie_dir_structure(segments)
    if packaging_dirs and (
        resolution is None or video_codec is None or audio_codec is None or hdr_type is None
    ):
        pkg_res, pkg_vc, pkg_ac, pkg_hdr = _extract_tech_specs(" ".join(packaging_dirs))
        resolution = resolution or pkg_res
        video_codec = video_codec or pkg_vc
        audio_codec = audio_codec or pkg_ac
        hdr_type = hdr_type or pkg_hdr

    raw_title = _clean_noise_text(str(guessed.get("title") or ""))
    year = guessed.get("year") if isinstance(guessed.get("year"), int) else None

    if year is None:
        m_by = _BRACKETED_YEAR_RE.search(stem_clean)
        if m_by:
            year = int(m_by.group(1))
        else:
            m_year = _YEAR_RE.search(stem_clean)
            if m_year:
                year = int(m_year.group(1))

    # Strip technical tokens from title check so e.g. `4K无字幕.mkv` falls back to movie dir
    title_check = _MULTI_SPACE_RE.sub(" ", _PACKAGING_TOKEN_RE.sub(" ", raw_title)).strip()
    need_dir_title = not raw_title or not normalize_match_token(title_check)

    if movie_dir and (need_dir_title or year is None):
        parent_title, parent_year = _extract_title_and_year(movie_dir)
        if need_dir_title and parent_title:
            raw_title = parent_title
        if year is None:
            year = parent_year

    if not raw_title:
        raw_title = stem_clean or raw_stem

    norm_title = normalize_match_token(raw_title)
    match_key = _build_safe_match_key("name", norm_title, year, norm_path)

    return ParsedMediaInfo(
        item_type="Movie",
        title=raw_title,
        year=year,
        series_title=None,
        series_year=None,
        season=None,
        episode=None,
        resolution=resolution,
        video_codec=video_codec,
        audio_codec=audio_codec,
        hdr_type=hdr_type,
        container=container,
        match_key=match_key,
    )


def _is_cjk_multi_char_token(tok: str) -> bool:
    return len(tok) >= 2 and any("\u3400" <= ch <= "\u9fff" for ch in tok)


def parse_subtitle_name(file_name: str) -> ParsedSubtitleInfo:
    """Detect subtitle codec, language, display title, default and forced flags."""
    cleaned_name = strip_invisible_chars(file_name)
    stem, ext = posixpath.splitext(cleaned_name)
    codec = ext.lstrip(".").lower() or "srt"
    lowered = stem.lower()
    raw_tokens = [t for t in re.split(r"[\s._\-\[\]()（）【】]+", lowered) if t]
    compound_tokens = [t for t in re.split(r"[\s.\[\]()（）【】]+", lowered) if t]

    token_set = set(raw_tokens)
    is_default = "default" in token_set or "def" in token_set
    is_forced = "forced" in token_set

    exact_map: dict[str, tuple[str, str]] = {}
    cjk_substr_tokens: list[tuple[str, str, str]] = []
    for lang_tokens, iso_code, display_title in _SUB_LANG_TOKENS:
        for tok in lang_tokens:
            exact_map[tok] = (iso_code, display_title)
            if _is_cjk_multi_char_token(tok):
                cjk_substr_tokens.append((tok, iso_code, display_title))

    non_flag_compound = list(compound_tokens)
    while non_flag_compound and non_flag_compound[-1] in _SUB_FLAG_TOKENS:
        non_flag_compound.pop()
    non_flag_raw = list(raw_tokens)
    while non_flag_raw and non_flag_raw[-1] in _SUB_FLAG_TOKENS:
        non_flag_raw.pop()

    tail_compound = non_flag_compound[-3:]
    tail_raw = non_flag_raw[-3:]

    tail_joined = ".".join(tail_compound[-2:]) if tail_compound else ""
    if tail_joined and _SUB_BILINGUAL_COMPOUND_RE.search(tail_joined):
        return ParsedSubtitleInfo(
            codec=codec,
            language="zh",
            display_title="中英双语",
            is_default=is_default,
            is_forced=is_forced,
        )

    for tok in reversed(tail_compound):
        matched = exact_map.get(tok)
        if matched is not None:
            iso_code, display_title = matched
            return ParsedSubtitleInfo(
                codec=codec,
                language=iso_code,
                display_title=display_title,
                is_default=is_default,
                is_forced=is_forced,
            )

    for tok in reversed(tail_raw):
        matched = exact_map.get(tok)
        if matched is not None:
            iso_code, display_title = matched
            return ParsedSubtitleInfo(
                codec=codec,
                language=iso_code,
                display_title=display_title,
                is_default=is_default,
                is_forced=is_forced,
            )

    for tok, iso_code, display_title in cjk_substr_tokens:
        if tok in lowered:
            return ParsedSubtitleInfo(
                codec=codec,
                language=iso_code,
                display_title=display_title,
                is_default=is_default,
                is_forced=is_forced,
            )

    return ParsedSubtitleInfo(
        codec=codec,
        language="und",
        display_title=f"外挂字幕 ({codec.upper()})",
        is_default=is_default,
        is_forced=is_forced,
    )


def _strip_sub_suffix(sub_name: str) -> str:
    stem, _ = posixpath.splitext(strip_invisible_chars(sub_name))
    parts = re.split(r"([._\-])", stem)
    known = {
        "default",
        "def",
        "forced",
        "sdh",
        "hi",
        "chs",
        "cht",
        "sc",
        "tc",
        "zh",
        "chi",
        "zho",
        "cn",
        "tw",
        "hk",
        "hans",
        "hant",
        "en",
        "eng",
        "jp",
        "jpn",
        "ja",
        "ko",
        "kor",
        "kr",
        "fr",
        "fre",
        "fra",
        "de",
        "deu",
        "ger",
        "es",
        "spa",
        "ru",
        "rus",
        "gb",
        "big5",
    }
    while len(parts) >= 2:
        last = parts[-1].lower()
        if last in known or re.fullmatch(r"(zh|en)[-_](cn|tw|hk|hans|hant|us|gb)", last):
            parts = parts[:-2]
        else:
            break
    return "".join(parts)


def match_subtitles_to_video(video_name: str, subtitle_names: list[str]) -> list[str]:
    """Match same-directory subtitle files to a video file with word-boundary safety.

    Supports both multi-version shared movie subtitles (e.g. `Big.Buck.Bunny.2008.chs.srt`
    matching both `2160p.mkv` and `1080p.mp4`) and exact CJK-safe SxxExx matching for episodes.
    """
    if not subtitle_names:
        return []

    vid_clean = strip_invisible_chars(video_name)
    vid_stem, _ = posixpath.splitext(vid_clean)
    vid_norm = normalize_match_token(vid_stem)
    vid_se_match = _SXXEXX_RE.search(vid_stem)
    vid_se = (int(vid_se_match.group(1)), int(vid_se_match.group(2))) if vid_se_match else None

    matched: list[str] = []
    for sub_name in subtitle_names:
        sub_clean = strip_invisible_chars(sub_name)
        sub_base = _strip_sub_suffix(sub_clean)
        sub_norm = normalize_match_token(sub_base)

        if vid_se is not None:
            sub_se_match = _SXXEXX_RE.search(sub_clean)
            if sub_se_match:
                sub_se = (int(sub_se_match.group(1)), int(sub_se_match.group(2)))
                if sub_se == vid_se:
                    matched.append(sub_name)
                continue

        if sub_norm and vid_norm and (
            sub_norm == vid_norm
            or vid_norm.startswith(sub_norm + " ")
            or sub_norm.startswith(vid_norm + " ")
        ):
            matched.append(sub_name)

    return matched
