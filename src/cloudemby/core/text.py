"""Text, path, hashing, LIKE escaping, and User-Agent normalization helpers."""

from __future__ import annotations

import hashlib
import ipaddress
import posixpath
import re
import socket
import unicodedata
from urllib.parse import parse_qsl, urlsplit

_NON_WORD_RE = re.compile(r"[^\w\u3400-\u4dbf\u4e00-\u9fff\u3040-\u30ff\uac00-\ud7af]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_ALLOWED_HTTP_SCHEMES = frozenset({"http", "https"})
_BLOCKED_SSRF_HOSTS = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "ip6-localhost",
        "ip6-loopback",
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "metadata.azure.internal",
    }
)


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


def _is_disallowed_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None and _is_disallowed_ip(
        ip.ipv4_mapped
    ):
        return True
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def validate_public_http_url(url: str, *, require_https: bool = False) -> str:
    """Validate http(s) URL and reject private/loopback/link-local/metadata IPs."""
    cleaned = validate_http_url(url)
    parts = urlsplit(cleaned)
    if require_https and parts.scheme.lower() != "https":
        raise ValueError(f"URL scheme must be https, got {parts.scheme.lower()!r}")

    host = (parts.hostname or "").strip().lower().rstrip(".")
    host_no_zone = host.split("%", 1)[0]
    if (
        not host_no_zone
        or host_no_zone in _BLOCKED_SSRF_HOSTS
        or host_no_zone.endswith((".localhost", ".internal"))
    ):
        raise ValueError(f"URL targets disallowed local/metadata host: {host!r}")

    try:
        ip_obj = ipaddress.ip_address(host_no_zone)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        if _is_disallowed_ip(ip_obj):
            raise ValueError(f"URL targets disallowed IP address: {host!r}")
    else:
        # Reject shorthand/octal/hex/decimal IPv4 literals (e.g. 127.1, 0x7f000001) without DNS
        try:
            packed = socket.inet_aton(host_no_zone)
        except OSError:
            packed = None
        if packed is not None and _is_disallowed_ip(ipaddress.IPv4Address(packed)):
            raise ValueError(f"URL targets disallowed IPv4 literal: {host!r}")

    return cleaned


def url_has_query_param(url: str, key: str) -> bool:
    """Return True if `url` query string contains `key` (case-insensitive)."""
    target = key.lower()
    parts = urlsplit(url)
    return any(k.lower() == target for k, _ in parse_qsl(parts.query, keep_blank_values=True))


def is_domain_suffix(hostname: str | None, suffixes: tuple[str, ...]) -> bool:
    """Return True if `hostname` equals or is a subdomain of any suffix in `suffixes`."""
    host = (hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    return any(host == suffix or host.endswith(f".{suffix}") for suffix in suffixes)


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


def strip_invisible_chars(value: str) -> str:
    """Remove Unicode format/zero-width (Cf) chars and replace control (Cc) chars with spaces."""
    if not value:
        return ""
    out: list[str] = []
    for ch in value:
        cat = unicodedata.category(ch)
        if cat == "Cf":
            continue
        if cat == "Cc":
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def normalize_match_token(text: str | None) -> str:
    """Normalize a movie/series title for fuzzy grouping across CJK and Latin scripts."""
    if not text:
        return ""
    sanitized = strip_invisible_chars(text)
    nfkc = unicodedata.normalize("NFKC", sanitized).lower()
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
