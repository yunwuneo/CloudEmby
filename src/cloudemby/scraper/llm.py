"""OpenAI-compatible LLM media filename parser with strict SSRF and prompt-injection guards."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import socket
import time
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from cloudemby.core.security import redact_url
from cloudemby.core.text import validate_http_url

logger = logging.getLogger(__name__)

# Prevent httpx/httpcore from logging upstream request details at INFO/DEBUG.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_MAX_LLM_RESPONSE_BYTES = 65536
_MAX_PROMPT_PATH_CHARS = 300
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)

_BLOCKED_METADATA_HOSTS = frozenset(
    {
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "metadata.azure.internal",
        "instance-data",
    }
)
_ALIBABA_METADATA_IP = ipaddress.IPv4Address("100.100.100.200")
_UNSPECIFIED_V4_NET = ipaddress.IPv4Network("0.0.0.0/8")
_AWS_IPV6_IMDS_NET = ipaddress.IPv6Network("fd00:ec2::/32")

_SYSTEM_PROMPT = (
    "You are a media filename parser. Given a JSON object with a relative media file path "
    "and hint_type, extract ONLY a single JSON object with keys: "
    '{"type": "movie"|"tv", "title": "<clean title>", "year": <int|null>, '
    '"season": <int|null>, "episode": <int|null>}. '
    "Return JSON only, with no prose, no markdown fences, and no URLs."
)


class LlmError(RuntimeError):
    """Sanitized error raised when communicating with an OpenAI-compatible LLM endpoint."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class LlmParseResult(BaseModel):
    """Strictly validated structured output parsed from an LLM response."""

    model_config = ConfigDict(extra="ignore")

    type: Literal["movie", "tv"]
    title: str = Field(min_length=1, max_length=200)
    year: int | None = Field(default=None, ge=1888, le=2100)
    season: int | None = Field(default=None, ge=0, le=200)
    episode: int | None = Field(default=None, ge=0, le=9999)

    @field_validator("title", mode="before")
    @classmethod
    def _clean_title(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("title must be a string")
        cleaned = _CTRL_CHARS_RE.sub(" ", value)
        cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
        if not cleaned:
            raise ValueError("title must not be empty")
        return cleaned[:200]


def _check_llm_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address, raw_host: str) -> None:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip in _AWS_IPV6_IMDS_NET:
            raise ValueError(f"LLM base_url targets disallowed metadata IP range: {raw_host!r}")
        if ip.ipv4_mapped is not None:
            _check_llm_ip(ip.ipv4_mapped, raw_host)
            return
        if ip.sixtofour is not None:
            _check_llm_ip(ip.sixtofour, raw_host)
        if ip.teredo is not None:
            teredo_server, teredo_client = ip.teredo
            _check_llm_ip(teredo_server, raw_host)
            _check_llm_ip(teredo_client, raw_host)
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        raise ValueError(f"LLM base_url targets disallowed IP range: {raw_host!r}")
    if isinstance(ip, ipaddress.IPv4Address) and (
        ip == _ALIBABA_METADATA_IP or ip in _UNSPECIFIED_V4_NET
    ):
        raise ValueError(f"LLM base_url targets disallowed metadata/unspecified IP: {raw_host!r}")


def _is_ip_literal(host_no_zone: str) -> bool:
    try:
        ipaddress.ip_address(host_no_zone)
        return True
    except ValueError:
        pass
    try:
        socket.inet_aton(host_no_zone)
        return True
    except OSError:
        return False


def validate_llm_base_url(url: str) -> str:
    """Validate an OpenAI-compatible LLM base URL.

    Allows localhost and RFC1918 LAN IPs (for self-hosted Ollama/vLLM/One-API),
    while blocking cloud metadata endpoints, link-local, multicast, unspecified IPs,
    userinfo, query strings, fragments, and non-http(s) schemes.
    """
    cleaned = validate_http_url(url)
    parts = urlsplit(cleaned)
    if parts.username is not None or parts.password is not None:
        raise ValueError("LLM base_url must not contain userinfo credentials")
    if parts.query or parts.fragment:
        raise ValueError("LLM base_url must not contain query string or fragment")

    host = (parts.hostname or "").strip().lower().rstrip(".")
    host_no_zone = host.split("%", 1)[0]
    if not host_no_zone:
        raise ValueError("LLM base_url must include a valid hostname")
    if host_no_zone in _BLOCKED_METADATA_HOSTS or host_no_zone.endswith(".internal"):
        raise ValueError(f"LLM base_url targets disallowed metadata host: {host!r}")

    try:
        ip_obj = ipaddress.ip_address(host_no_zone)
    except ValueError:
        ip_obj = None

    if ip_obj is not None:
        _check_llm_ip(ip_obj, host)
    else:
        try:
            packed = socket.inet_aton(host_no_zone)
        except OSError:
            packed = None
        if packed is not None:
            _check_llm_ip(ipaddress.IPv4Address(packed), host)

    return cleaned.rstrip("/")


def sanitize_prompt_path(relative_path: str) -> str:
    """Strip control characters, collapse whitespace, and cap path length at 300 chars."""
    cleaned = _CTRL_CHARS_RE.sub(" ", relative_path or "")
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    if len(cleaned) > _MAX_PROMPT_PATH_CHARS:
        cleaned = cleaned[-_MAX_PROMPT_PATH_CHARS:]
    return cleaned


def _extract_json_content(raw_content: str) -> dict[str, Any]:
    text = raw_content.strip()
    if text.startswith("```"):
        text = _FENCE_RE.sub("", text).strip()
    try:
        parsed = json.loads(text)
    except ValueError:
        # Try locating the outermost JSON object if wrapped in minor prose
        start = text.find("{")
        end = text.rfind("}")
        if start == -1 or end <= start:
            raise LlmError("LLM returned non-JSON content") from None
        try:
            parsed = json.loads(text[start : end + 1])
        except ValueError:
            raise LlmError("LLM returned malformed JSON") from None
    if not isinstance(parsed, dict):
        raise LlmError("LLM returned non-object JSON")
    return parsed


class OpenAICompatibleLlmClient:
    """Lightweight OpenAI-compatible `/chat/completions` client with strict security guards."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str = "",
        model: str = "gpt-4o-mini",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base_url = validate_llm_base_url(base_url)
        self._api_key = api_key.strip()
        self._model = model.strip() or "gpt-4o-mini"
        self._owns_client = http_client is None
        self._client = http_client or httpx.AsyncClient(
            follow_redirects=False,
            timeout=httpx.Timeout(connect=10.0, read=25.0, write=10.0, pool=10.0),
        )

    async def __aenter__(self) -> OpenAICompatibleLlmClient:
        return self

    async def __aexit__(self, *_args: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _validate_resolved_host_ips(self) -> None:
        parts = urlsplit(self._base_url)
        host_no_zone = (parts.hostname or "").strip().lower().rstrip(".").split("%", 1)[0]
        if not host_no_zone or _is_ip_literal(host_no_zone):
            return
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
        loop = asyncio.get_running_loop()
        try:
            infos = await loop.getaddrinfo(host_no_zone, port, type=socket.SOCK_STREAM)
        except socket.gaierror:
            return
        for _family, _type, _proto, _canonname, sockaddr in infos:
            if not sockaddr:
                continue
            raw_ip = str(sockaddr[0]).split("%", 1)[0]
            try:
                resolved_ip = ipaddress.ip_address(raw_ip)
                _check_llm_ip(resolved_ip, host_no_zone)
            except ValueError as exc:
                raise LlmError(str(exc), status_code=400) from None

    async def _post_chat_completions(self, payload: dict[str, Any]) -> dict[str, Any]:
        await self._validate_resolved_host_ips()
        url = f"{self._base_url}/chat/completions"
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"

        chunks: list[bytes] = []
        total = 0
        try:
            async with self._client.stream("POST", url, json=payload, headers=headers) as resp:
                if 300 <= resp.status_code < 400:
                    raise LlmError(
                        "LLM endpoint attempted redirect (disallowed)",
                        status_code=502,
                    )
                if resp.status_code in {401, 403}:
                    raise LlmError(
                        f"LLM authentication failed (HTTP {resp.status_code})",
                        status_code=resp.status_code,
                    )
                if resp.status_code >= 400:
                    raise LlmError(
                        f"LLM request failed (HTTP {resp.status_code})",
                        status_code=resp.status_code,
                    )
                async for chunk in resp.aiter_bytes(chunk_size=16384):
                    total += len(chunk)
                    if total > _MAX_LLM_RESPONSE_BYTES:
                        raise LlmError("LLM response exceeded 64 KB limit", status_code=502)
                    chunks.append(chunk)
        except LlmError:
            raise
        except httpx.HTTPError as exc:
            logger.warning(
                "LLM request failed for %s: %s",
                redact_url(url),
                type(exc).__name__,
            )
            raise LlmError(f"LLM network error ({type(exc).__name__})", status_code=502) from None

        raw_bytes = b"".join(chunks)
        try:
            data = json.loads(raw_bytes.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise LlmError("LLM returned invalid JSON payload", status_code=502) from None
        if not isinstance(data, dict):
            raise LlmError("LLM returned non-object JSON payload", status_code=502)
        return data

    async def test_connection(self) -> tuple[bool, int, str]:
        """Probe `/chat/completions` with a tiny deterministic request."""
        t0 = time.monotonic()
        payload = {
            "model": self._model,
            "messages": [{"role": "user", "content": "ping"}],
            "temperature": 0,
            "max_tokens": 5,
        }
        try:
            data = await self._post_chat_completions(payload)
            latency = int((time.monotonic() - t0) * 1000)
            choices = data.get("choices")
            if not isinstance(choices, list) or not choices:
                return False, latency, "LLM 响应缺少 choices 字段"
            return True, latency, f"模型 {self._model} 探活成功"
        except LlmError as exc:
            latency = int((time.monotonic() - t0) * 1000)
            return False, latency, f"LLM 探活失败：{exc}"

    async def parse_media_path(
        self,
        relative_path: str,
        *,
        hint_type: Literal["movie", "tv"],
    ) -> LlmParseResult:
        """Extract clean `(type, title, year, season, episode)` from a messy relative path."""
        safe_path = sanitize_prompt_path(relative_path)
        if not safe_path:
            raise LlmError("Empty path provided to LLM parser")

        user_content = json.dumps(
            {"path": safe_path, "hint_type": hint_type},
            ensure_ascii=False,
        )
        payload = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0,
            "max_tokens": 200,
        }
        data = await self._post_chat_completions(payload)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LlmError("LLM response missing choices")
        first = choices[0]
        if not isinstance(first, dict):
            raise LlmError("LLM choice entry is invalid")
        message = first.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise LlmError("LLM choice missing message.content")

        obj = _extract_json_content(message["content"])
        try:
            return LlmParseResult.model_validate(obj)
        except ValidationError as exc:
            raise LlmError(
                f"LLM output failed schema validation: {exc.error_count()} error(s)"
            ) from None
