"""Read-only filename and directory heuristic media parser (zero ffprobe)."""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass

from guessit import guessit

from cloudemby.core.text import normalize_drive_path, normalize_match_token, sha256_hex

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
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}

_SEASON_DIR_RE = re.compile(
    r"^(?:season|s|第)\s*0*(\d{1,2}|[一二三四五六七八九十]{1,3})\s*(?:季)?$",
    re.IGNORECASE,
)
_CN_SEASON_RE = re.compile(r"第\s*(\d{1,2}|[一二三四五六七八九十]{1,3})\s*季")
_CN_EPISODE_RE = re.compile(r"第\s*(\d{1,4})\s*[集话話]")
_SXXEXX_RE = re.compile(r"\bS(\d{1,2})\s*E(\d{1,4})\b", re.IGNORECASE)
_EP_RE = re.compile(r"(?:^|[\s._\-\[])EP?\.?\s*(\d{1,4})(?:$|[\s._\-\]])", re.IGNORECASE)
_YEAR_RE = re.compile(r"(?:^|[\s._\-(])((?:19|20)\d{2})(?:$|[\s._\-)])")
_HDR_RE = re.compile(
    r"\b(DV|DoVi|Dolby[\s._-]?Vision|HDR10\+|HDR10Plus|HDR10|HLG|HDR)\b",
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


@dataclass(slots=True, frozen=True)
class ParsedSubtitleInfo:
    """Structured subtitle language/codec metadata from filename."""

    codec: str
    language: str
    display_title: str
    is_default: bool
    is_forced: bool


def _parse_cn_or_int(raw: str) -> int | None:
    if raw.isdigit():
        return int(raw)
    if raw == "十":
        return 10
    if raw.startswith("十") and len(raw) == 2 and raw[1] in _CN_NUM_MAP:
        return 10 + _CN_NUM_MAP[raw[1]]
    if raw.endswith("十") and len(raw) == 2 and raw[0] in _CN_NUM_MAP:
        return _CN_NUM_MAP[raw[0]] * 10
    if len(raw) == 3 and raw[1] == "十" and raw[0] in _CN_NUM_MAP and raw[2] in _CN_NUM_MAP:
        return _CN_NUM_MAP[raw[0]] * 10 + _CN_NUM_MAP[raw[2]]
    if raw in _CN_NUM_MAP:
        return _CN_NUM_MAP[raw]
    return None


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
        if token in {"DV", "DOVI", "DOLBYVISION"}:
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
    if "EAC3" in s or "DDP" in s or "DOLBY DIGITAL PLUS" in s:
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


def _extract_title_and_year(text: str) -> tuple[str, int | None]:
    cleaned = text.strip()
    year: int | None = None
    m_year = _YEAR_RE.search(cleaned)
    if m_year:
        year = int(m_year.group(1))
    try:
        info = guessit(cleaned, options={"type": "movie"})
        guess_title = info.get("title")
        guess_year = info.get("year")
        if isinstance(guess_year, int) and year is None:
            year = guess_year
        if guess_title:
            title = str(guess_title).strip()
            if title:
                return title, year
    except Exception:
        pass
    # Fallback: strip parenthesized year
    fallback = re.sub(r"\s*[\(\[]?(?:19|20)\d{2}[\)\]]?\s*$", "", cleaned).strip()
    return (fallback or cleaned), year


def _relative_dir_segments(file_path: str, mount_root: str) -> list[str]:
    norm_file = normalize_drive_path(file_path)
    norm_root = normalize_drive_path(mount_root)
    parent = posixpath.dirname(norm_file)
    if norm_root != "/" and (parent == norm_root or parent.startswith(norm_root + "/")):
        rel = parent[len(norm_root) :].strip("/")
    else:
        rel = parent.strip("/")
    if not rel:
        return []
    return [seg for seg in rel.split("/") if seg]


def _pick_movie_title_from_segments(segments: list[str]) -> tuple[str, int | None] | None:
    for seg in reversed(segments):
        if normalize_match_token(seg) in _GENERIC_DIRS:
            continue
        return _extract_title_and_year(seg)
    return None


def _pick_series_info_from_segments(
    segments: list[str],
) -> tuple[str | None, int | None, int | None]:
    season_from_dir: int | None = None
    series_dir: str | None = None
    for seg in reversed(segments):
        m_season = _SEASON_DIR_RE.match(seg.strip())
        if m_season and season_from_dir is None:
            season_from_dir = _parse_cn_or_int(m_season.group(1))
            continue
        if normalize_match_token(seg) in _GENERIC_DIRS:
            continue
        series_dir = seg
        break
    if series_dir:
        title, year = _extract_title_and_year(series_dir)
        return title, year, season_from_dir
    return None, None, season_from_dir


def parse_media_path(
    file_path: str,
    *,
    collection_type: str,
    mount_root: str = "/",
) -> ParsedMediaInfo:
    """Parse a cloud drive video path into structured media metadata without ffprobe."""
    norm_path = normalize_drive_path(file_path)
    file_name = posixpath.basename(norm_path)
    stem, ext = posixpath.splitext(file_name)
    container = ext.lstrip(".").lower() or "mp4"
    segments = _relative_dir_segments(norm_path, mount_root)

    is_tv = collection_type == "tvshows"
    guess_type = "episode" if is_tv else "movie"
    try:
        guessed = guessit(file_name, options={"type": guess_type})
    except Exception:
        guessed = {}

    resolution = _normalize_resolution(guessed.get("screen_size"), file_name)
    video_codec = _normalize_video_codec(guessed.get("video_codec"))
    audio_codec = _normalize_audio_codec(guessed.get("audio_codec"))
    hdr_type = _normalize_hdr(guessed.get("other"), file_name)

    if is_tv:
        dir_series_title, dir_series_year, dir_season = _pick_series_info_from_segments(segments)

        season: int | None = None
        episode: int | None = None

        m_se = _SXXEXX_RE.search(stem)
        if m_se:
            season = int(m_se.group(1))
            episode = int(m_se.group(2))
        else:
            m_cn_s = _CN_SEASON_RE.search(stem)
            if m_cn_s:
                season = _parse_cn_or_int(m_cn_s.group(1))
            m_cn_e = _CN_EPISODE_RE.search(stem)
            if m_cn_e:
                episode = int(m_cn_e.group(1))
            else:
                m_ep = _EP_RE.search(stem)
                if m_ep:
                    episode = int(m_ep.group(1))

        if season is None and isinstance(guessed.get("season"), int):
            season = guessed["season"]
        if episode is None and isinstance(guessed.get("episode"), int):
            episode = guessed["episode"]

        if season is None:
            season = dir_season if dir_season is not None else 1
        if episode is None:
            episode = 1

        raw_series_title = dir_series_title or str(guessed.get("title") or "").strip()
        series_year = dir_series_year or (
            guessed.get("year") if isinstance(guessed.get("year"), int) else None
        )
        if not raw_series_title:
            raw_series_title = stem

        norm_series = normalize_match_token(raw_series_title)
        if norm_series:
            series_match_key = f"name:{norm_series}:{series_year or 0}"
        else:
            series_match_key = f"file:{sha256_hex(norm_path)[:16]}"

        ep_title_raw = guessed.get("episode_title")
        ep_title = str(ep_title_raw).strip() if ep_title_raw else f"第 {episode} 集"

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
        )

    # Movie parsing
    raw_title = str(guessed.get("title") or "").strip()
    year = guessed.get("year") if isinstance(guessed.get("year"), int) else None

    if year is None:
        m_year = _YEAR_RE.search(stem)
        if m_year:
            year = int(m_year.group(1))

    if not raw_title or not normalize_match_token(raw_title):
        parent_info = _pick_movie_title_from_segments(segments)
        if parent_info:
            raw_title, parent_year = parent_info
            if year is None:
                year = parent_year

    if not raw_title:
        raw_title = stem

    norm_title = normalize_match_token(raw_title)
    if norm_title:
        match_key = f"name:{norm_title}:{year or 0}"
    else:
        match_key = f"file:{sha256_hex(norm_path)[:16]}"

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
    stem, ext = posixpath.splitext(file_name)
    codec = ext.lstrip(".").lower() or "srt"
    lowered = stem.lower()
    raw_tokens = [t for t in re.split(r"[\s._\-\[\]()]+", lowered) if t]
    compound_tokens = [t for t in re.split(r"[\s.\[\]()]+", lowered) if t]

    token_set = set(raw_tokens)
    is_default = "default" in token_set or "def" in token_set
    is_forced = "forced" in token_set

    # Build lookup map for exact token matching (Latin codes match ONLY trailing suffix tokens)
    exact_map: dict[str, tuple[str, str]] = {}
    cjk_substr_tokens: list[tuple[str, str, str]] = []
    for lang_tokens, iso_code, display_title in _SUB_LANG_TOKENS:
        for tok in lang_tokens:
            exact_map[tok] = (iso_code, display_title)
            if _is_cjk_multi_char_token(tok):
                cjk_substr_tokens.append((tok, iso_code, display_title))

    # Strip trailing flag tokens (default/forced/sdh/hi/cc) before checking 1-3 tail tokens
    non_flag_compound = list(compound_tokens)
    while non_flag_compound and non_flag_compound[-1] in _SUB_FLAG_TOKENS:
        non_flag_compound.pop()
    non_flag_raw = list(raw_tokens)
    while non_flag_raw and non_flag_raw[-1] in _SUB_FLAG_TOKENS:
        non_flag_raw.pop()

    tail_compound = non_flag_compound[-3:]
    tail_raw = non_flag_raw[-3:]

    # 1. Check bilingual compound forms in trailing suffix (e.g. `.chs.eng.`, `.chs&eng.`)
    tail_joined = ".".join(tail_compound[-2:]) if tail_compound else ""
    if tail_joined and _SUB_BILINGUAL_COMPOUND_RE.search(tail_joined):
        return ParsedSubtitleInfo(
            codec=codec,
            language="zh",
            display_title="中英双语",
            is_default=is_default,
            is_forced=is_forced,
        )

    # 2. Exact match on trailing compound tokens (right-to-left, e.g. `zh-cn`, `zh-hans`)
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

    # 3. Exact match on trailing split tokens (right-to-left, e.g. `eng`, `jpn`, `chs`)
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

    # 4. CJK multi-character descriptor substring match (e.g. 简体/繁体/双语/中字/特效)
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
    stem, _ = posixpath.splitext(sub_name)
    parts = re.split(r"([._\-])", stem)
    # Strip trailing language/flag tags from subtitle stem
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
    """Match same-directory subtitle files to a video file.

    Supports both multi-version shared movie subtitles (e.g. `Big.Buck.Bunny.2008.chs.srt`
    matching both `2160p.mkv` and `1080p.mp4`) and exact SxxExx matching for episodes.
    """
    if not subtitle_names:
        return []

    vid_stem, _ = posixpath.splitext(video_name)
    vid_norm = normalize_match_token(vid_stem)
    vid_se_match = _SXXEXX_RE.search(vid_stem)
    vid_se = (int(vid_se_match.group(1)), int(vid_se_match.group(2))) if vid_se_match else None

    matched: list[str] = []
    for sub_name in subtitle_names:
        sub_base = _strip_sub_suffix(sub_name)
        sub_norm = normalize_match_token(sub_base)

        if vid_se is not None:
            sub_se_match = _SXXEXX_RE.search(sub_name)
            if sub_se_match:
                sub_se = (int(sub_se_match.group(1)), int(sub_se_match.group(2)))
                if sub_se == vid_se:
                    matched.append(sub_name)
                continue

        if sub_norm and (
            sub_norm == vid_norm
            or vid_norm.startswith(sub_norm)
            or sub_norm.startswith(vid_norm)
        ):
            matched.append(sub_name)

    return matched
