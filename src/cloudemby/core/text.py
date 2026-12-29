"""Text, path, hashing, LIKE escaping, and User-Agent normalization helpers."""

from __future__ import annotations

import hashlib
import posixpath
import re
import unicodedata
from urllib.parse import urlsplit

_NON_WORD_RE = re.compile(r"[^\w\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_ALLOWED_HTTP_SCHEMES = frozenset({"http", "https"})


def validate_http_url(url: str) -> str:
    """Validate that `url` is a clean http/https URL with a hostname and no CR/LF chars."""
    if not isinstance(url, str):
        raise ValueError("URL must be a string")
    if "\r" in url or "\n" in url:
        raise ValueError("URL must not contain CR/LF characters")
    cleaned = url.strip()
    if not cleaned:
        raise ValueError("URL must not be empty")
    if _CTRL_CHARS_RE.search(cleaned):
        raise ValueError("URL must not contain control characters")
    parts = urlsplit(cleaned)
    scheme = parts.scheme.lower()
    if scheme not in _ALLOWED_HTTP_SCHEMES:
        raise ValueError(f"URL scheme must be http or https, got {scheme!r}")
    hostname = parts.hostname
    if not hostname:
        raise ValueError("URL must include a valid hostname")
    # Trigger port validation if a port is specified
    _ = parts.port
    return cleaned


def sha256_hex(value: str) -> str:
    """Return lowercase 64-character SHA-256 hex digest of a UTF-8 string."""
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_drive_path(path: str | None) -> str:
    """Normalize a cloud drive path to NFC with leading `/`, no trailing `/`, and no `..`."""
    if not path:
        return "/"
    normalized = unicodedata.normalize("NFC", path).replace("\\", "/")
    # Collapse relative traversal segments safely rooted at "/"
    parts: list[str] = []
    for segment in normalized.split("/"):
        if not segment or segment == ".":
            continue
        if segment == "..":
            if parts:
                parts.pop()
            continue
        parts.append(segment)
    if not parts:
        return "/"
    cleaned = posixpath.normpath("/" + "/".join(parts))
    if not cleaned.startswith("/"):
        cleaned = "/" + cleaned
    if len(cleaned) > 1 and cleaned.endswith("/"):
        cleaned = cleaned.rstrip("/")
    return cleaned


def parent_drive_path(path: str | None) -> str:
    """Return normalized parent directory path for a normalized drive path."""
    norm = normalize_drive_path(path)
    if norm == "/":
        return "/"
    parent = posixpath.dirname(norm)
    return normalize_drive_path(parent)


def normalize_match_token(text: str | None) -> str:
    """Normalize a movie/series title for fuzzy grouping across CJK and Latin scripts."""
    if not text:
        return ""
    nfkc = unicodedata.normalize("NFKC", text).lower()
    # Replace underscores and punctuation with single spaces
    cleaned = _NON_WORD_RE.sub(" ", nfkc.replace("_", " "))
    return _MULTI_SPACE_RE.sub(" ", cleaned).strip()


def escape_like_pattern(value: str, escape_char: str = "\\") -> str:
    """Escape LIKE/ILIKE wildcards (\\, %, _) for safe SQL substring queries."""
    return (
        value.replace(escape_char, escape_char + escape_char)
        .replace("%", escape_char + "%")
        .replace("_", escape_char + "_")
    )


def sanitize_user_agent(ua: str | None, max_bytes: int = 512) -> str:
    """Strip CR/LF/control chars and cap UTF-8 byte length; return empty string if absent."""
    if not ua:
        return ""
    cleaned = _CTRL_CHARS_RE.sub(" ", ua).strip()
    if not cleaned:
        return ""
    encoded = cleaned.encode("utf-8")
    if len(encoded) <= max_bytes:
        return cleaned
    return encoded[:max_bytes].decode("utf-8", errors="ignore").strip()
