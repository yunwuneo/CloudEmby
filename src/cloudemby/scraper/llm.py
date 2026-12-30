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
from cloudemby.core.text import strip_invisible_chars, validate_http_url

logger = logging.getLogger(__name__)

# Prevent httpx/httpcore from logging upstream request details at INFO/DEBUG.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

_MAX_LLM_RESPONSE_BYTES = 65536
_MAX_PROMPT_PATH_CHARS = 300
_MAX_SEARCH_QUERIES = 5
_MAX_SAMPLE_PATHS = 5
_MAX_SAMPLE_PATH_CHARS = 200
_MAX_SEASONS = 20
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_MULTI_SPACE_RE = re.compile(r"\s+")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK_RE = re.compile(r"<think>.*$", re.IGNORECASE | re.DOTALL)
_FENCE_MARKER_RE = re.compile(r"```(?:json)?", re.IGNORECASE)
_TYPE_ALIASES: dict[str, Literal["movie", "tv"]] = {
    "movie": "movie",
    "film": "movie",
    "cinema": "movie",
    "tv": "tv",
    "series": "tv",
    "tvshow": "tv",
    "tv_show": "tv",
    "show": "tv",
    "drama": "tv",
    "anime": "tv",
}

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
    "You are a media filename and directory parser for Chinese/English/Japanese/Korean cloud "
    "drives. Given a JSON input with `path`, `hint_type`, and optional `sample_paths` / "
    "`seasons`, strip ads, fansub/release tags, quality/subtitle/edition wrapper folders, "
    "stray single-letter prefixes (e.g. `H欢迎来龙餐馆` -> `欢迎来龙餐馆`), and season suffixes "
    "in show folder names (e.g. `幸福伽菜子的快乐杀手生活S2（2026）` -> "
    "`幸福伽菜子的快乐杀手生活`), "
    "and expand common short aliases to official titles (e.g. `鬼怪` -> `孤单又灿烂的神：鬼怪`). "
    "When `hint_type` is \"tv\", you MUST output the series-level canonical title and the "
    "Season 1 premiere year (do NOT output Season 2/3 air years). "
    "Return ONLY a single JSON object with keys: "
    '{"type": "movie"|"tv", "title": "<canonical Chinese or primary title>", '
    '"original_title": "<official original language title or null>", '
    '"search_queries": ["<up to 4 prioritized TMDB search terms>"], '
    '"year": <int|null>, "season": <int|null>, "episode": <int|null>}. '
    "Return JSON only, with no prose, no markdown fences, and no URLs."
)


class LlmError(RuntimeError):
    """Sanitized error raised when communicating with an OpenAI-compatible LLM endpoint."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


def _clean_llm_text(value: str, *, max_len: int = 200) -> str:
    cleaned = strip_invisible_chars(value)
    cleaned = _CTRL_CHARS_RE.sub(" ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    return cleaned[:max_len]


class LlmParseResult(BaseModel):
    """Strictly validated structured output parsed from an LLM response."""

    model_config = ConfigDict(extra="ignore")

    type: Literal["movie", "tv"]
    title: str = Field(min_length=1, max_length=200)
    original_title: str | None = Field(default=None, max_length=200)
    search_queries: list[str] = Field(default_factory=list)
    year: int | None = Field(default=None, ge=1888, le=2100)
    season: int | None = Field(default=None, ge=0, le=200)
    episode: int | None = Field(default=None, ge=0, le=9999)

    @field_validator("type", mode="before")
    @classmethod
    def _normalize_type(cls, value: object) -> object:
        if isinstance(value, str):
            norm = _MULTI_SPACE_RE.sub("_", value.strip().lower()).replace("-", "_")
            if norm in _TYPE_ALIASES:
                return _TYPE_ALIASES[norm]
        return value

    @field_validator("title", mode="before")
    @classmethod
    def _clean_title(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("title must be a string")
        cleaned = _clean_llm_text(value, max_len=200)
        if not cleaned:
            raise ValueError("title must not be empty")
        return cleaned

    @field_validator("original_title", mode="before")
    @classmethod
    def _clean_original_title(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("original_title must be a string or null")
        cleaned = _clean_llm_text(value, max_len=200)
        return cleaned or None

    @field_validator("search_queries", mode="before")
    @classmethod
    def _clean_search_queries(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            items: list[object] = [value]
        elif isinstance(value, list):
            items = value
        else:
            return []
        result: list[str] = []
        seen: set[str] = set()
        for item in items:
            if not isinstance(item, str):
                continue
            cleaned = _clean_llm_text(item, max_len=200)
            if not cleaned:
                continue
            key = cleaned.casefold()
            if key in seen:
                continue
            seen.add(key)
            result.append(cleaned)
            if len(result) >= _MAX_SEARCH_QUERIES:
                break
        return result

    @field_validator("year", mode="before")
    @classmethod
    def _normalize_year(cls, value: object) -> object:
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        if isinstance(value, str):
            stripped = strip_invisible_chars(value).strip()
            if not stripped:
                return None
            if re.fullmatch(r"\d+", stripped):
                return int(stripped)
            return None
        return value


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


def sanitize_prompt_path(relative_path: str, max_chars: int = _MAX_PROMPT_PATH_CHARS) -> str:
    """Strip invisible/control characters, collapse whitespace, and cap path length."""
    cleaned = strip_invisible_chars(relative_path or "")
    cleaned = _CTRL_CHARS_RE.sub(" ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    if max_chars > 0 and len(cleaned) > max_chars:
        cleaned = cleaned[-max_chars:]
    return cleaned


def _strip_reasoning_and_fences(raw_text: str) -> str:
    text = _THINK_BLOCK_RE.sub(" ", raw_text)
    text = _UNCLOSED_THINK_RE.sub(" ", text)
    text = _FENCE_MARKER_RE.sub(" ", text)
    return text.strip()


def _iter_balanced_json_objects(text: str) -> list[dict[str, Any]]:
    """Scan all valid top-level JSON objects using stdlib C-accelerated raw_decode."""
    objs: list[dict[str, Any]] = []
    last_close = text.rfind("}")
    if last_close == -1:
        return objs
    decoder = json.JSONDecoder()
    i = 0
    recursion_errors = 0
    while True:
        start = text.find("{", i)
        if start == -1 or start > last_close:
            break
        try:
            parsed, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            i = start + 1
            continue
        except RecursionError:
            recursion_errors += 1
            if recursion_errors >= 5:
                break
            i = start + 1
            continue
        if isinstance(parsed, dict):
            objs.append(parsed)
        i = end if end > start else start + 1
    return objs


def _extract_valid_result_from_text(
    raw_text: str,
) -> tuple[LlmParseResult | None, int, ValidationError | None]:
    cleaned = _strip_reasoning_and_fences(raw_text)
    if not cleaned:
        return None, 0, None
    objs = _iter_balanced_json_objects(cleaned)
    if not objs:
        return None, 0, None
    last_err: ValidationError | None = None
    for obj in reversed(objs):
        try:
            return LlmParseResult.model_validate(obj), len(objs), None
        except ValidationError as exc:
            last_err = exc
    return None, len(objs), last_err


def _extract_json_content(raw_content: str) -> dict[str, Any]:
    cleaned = _strip_reasoning_and_fences(raw_content)
    objs = _iter_balanced_json_objects(cleaned)
    if not objs:
        raise LlmError("LLM returned non-JSON content")
    return objs[-1]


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
        except (UnicodeDecodeError, ValueError, RecursionError):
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
        sample_paths: list[str] | None = None,
        season_numbers: list[int] | None = None,
    ) -> LlmParseResult:
        """Extract clean structured metadata from a messy relative path and optional context."""
        safe_path = sanitize_prompt_path(relative_path)
        if not safe_path:
            raise LlmError("Empty path provided to LLM parser")

        user_obj: dict[str, Any] = {"path": safe_path, "hint_type": hint_type}
        if sample_paths:
            cleaned_samples: list[str] = []
            seen_samples: set[str] = set()
            for raw_sample in sample_paths:
                cleaned = sanitize_prompt_path(raw_sample, max_chars=_MAX_SAMPLE_PATH_CHARS)
                if not cleaned or cleaned in seen_samples:
                    continue
                seen_samples.add(cleaned)
                cleaned_samples.append(cleaned)
                if len(cleaned_samples) >= _MAX_SAMPLE_PATHS:
                    break
            if cleaned_samples:
                user_obj["sample_paths"] = cleaned_samples
        if season_numbers:
            cleaned_seasons = sorted(
                {
                    s
                    for s in season_numbers
                    if isinstance(s, int) and not isinstance(s, bool) and 0 <= s <= 200
                }
            )[:_MAX_SEASONS]
            if cleaned_seasons:
                user_obj["seasons"] = cleaned_seasons

        user_content = json.dumps(user_obj, ensure_ascii=False)
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": _SYSTEM_PROMPT},
                {"role": "user", "content": user_content},
            ],
            "temperature": 0,
            "max_tokens": 1024,
            "response_format": {"type": "json_object"},
        }
        try:
            data = await self._post_chat_completions(payload)
        except LlmError as exc:
            if exc.status_code not in {400, 422}:
                raise
            retry_payload = dict(payload)
            retry_payload.pop("response_format", None)
            data = await self._post_chat_completions(retry_payload)

        choices = data.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LlmError("LLM response missing choices")
        first = choices[0]
        if not isinstance(first, dict):
            raise LlmError("LLM choice entry is invalid")
        message = first.get("message")
        if not isinstance(message, dict):
            raise LlmError("LLM choice missing message")

        raw_content = message.get("content")
        raw_reasoning = message.get("reasoning_content")
        if not isinstance(raw_content, str) and not isinstance(raw_reasoning, str):
            raise LlmError("LLM choice missing message.content")

        content_str = raw_content if isinstance(raw_content, str) else ""
        result, obj_count, last_err = _extract_valid_result_from_text(content_str)
        if result is not None:
            return result

        # Fallback to reasoning_content only when content yielded no valid result.
        if (
            not _strip_reasoning_and_fences(content_str)
            and isinstance(raw_reasoning, str)
            and raw_reasoning.strip()
        ):
            r_result, r_count, r_err = _extract_valid_result_from_text(raw_reasoning)
            if r_result is not None:
                return r_result
            obj_count = obj_count or r_count
            last_err = last_err or r_err

        if last_err is not None:
            raise LlmError(
                f"LLM output failed schema validation: {last_err.error_count()} error(s)"
            ) from None
        if obj_count == 0:
            raise LlmError("LLM returned non-JSON content")
        raise LlmError("LLM output did not contain a valid JSON result")
