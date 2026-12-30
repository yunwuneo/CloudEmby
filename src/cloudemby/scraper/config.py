"""Encrypted scraper & LLM runtime configuration helpers stored in system_settings."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from cloudemby.core.security import CredentialCipher, mask_secret
from cloudemby.db.models.system import SystemSetting

SCRAPER_SECRETS_KEY = "scraper_secrets_encrypted"

TmdbAuthMode = Literal["bearer", "api_key"]

_PLAIN_DEFAULTS: dict[str, str] = {
    "tmdb_enabled": "false",
    "tmdb_auth_mode": "bearer",
    "tmdb_language": "zh-CN",
    "tmdb_fallback_en": "true",
    "auto_scrape_on_scan": "false",
    "llm_enabled": "false",
    "llm_base_url": "",
    "llm_model": "gpt-4o-mini",
}


def _parse_bool(raw: str | None, default: bool) -> bool:
    if raw is None:
        return default
    cleaned = raw.strip().lower()
    if cleaned in {"true", "1", "yes", "on"}:
        return True
    if cleaned in {"false", "0", "no", "off"}:
        return False
    return default


def normalize_url_origin(url: str) -> tuple[str, str, int]:
    """Return normalized `(scheme, hostname, port)` tuple for host-matching guards."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").strip().lower().rstrip(".")
    port = parts.port
    if port is None:
        port = 443 if scheme == "https" else 80
    return (scheme, host, port)


@dataclass(slots=True, frozen=True)
class ScraperRuntimeConfig:
    """Decrypted runtime configuration for TMDB and OpenAI-compatible LLM clients."""

    tmdb_enabled: bool = False
    tmdb_auth_mode: TmdbAuthMode = "bearer"
    tmdb_credential: str = ""
    tmdb_language: str = "zh-CN"
    tmdb_fallback_en: bool = True
    auto_scrape_on_scan: bool = False
    llm_enabled: bool = False
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = "gpt-4o-mini"

    @property
    def tmdb_has_credential(self) -> bool:
        return bool(self.tmdb_credential)

    @property
    def tmdb_credential_mask(self) -> str:
        return mask_secret(self.tmdb_credential) if self.tmdb_credential else ""

    @property
    def llm_has_api_key(self) -> bool:
        return bool(self.llm_api_key)

    @property
    def llm_api_key_mask(self) -> str:
        return mask_secret(self.llm_api_key) if self.llm_api_key else ""

    @property
    def is_tmdb_ready(self) -> bool:
        return self.tmdb_enabled and bool(self.tmdb_credential)

    @property
    def is_llm_ready(self) -> bool:
        return self.llm_enabled and bool(self.llm_base_url) and bool(self.llm_model)


def load_scraper_config_from_map(
    cfg: dict[str, str],
    cipher: CredentialCipher,
) -> ScraperRuntimeConfig:
    """Build a ScraperRuntimeConfig from a preloaded `system_settings` key-value map."""
    auth_mode_raw = (cfg.get("tmdb_auth_mode") or _PLAIN_DEFAULTS["tmdb_auth_mode"]).strip().lower()
    auth_mode: TmdbAuthMode = "api_key" if auth_mode_raw == "api_key" else "bearer"
    language = (cfg.get("tmdb_language") or _PLAIN_DEFAULTS["tmdb_language"]).strip() or "zh-CN"
    llm_base_url = (cfg.get("llm_base_url") or "").strip().rstrip("/")
    llm_model = (cfg.get("llm_model") or _PLAIN_DEFAULTS["llm_model"]).strip() or "gpt-4o-mini"

    tmdb_credential = ""
    llm_api_key = ""
    enc = cfg.get(SCRAPER_SECRETS_KEY, "")
    if enc:
        try:
            secrets = cipher.decrypt_json(enc)
            tmdb_credential = str(secrets.get("tmdb_credential") or "").strip()
            llm_api_key = str(secrets.get("llm_api_key") or "").strip()
        except ValueError:
            tmdb_credential = ""
            llm_api_key = ""

    return ScraperRuntimeConfig(
        tmdb_enabled=_parse_bool(cfg.get("tmdb_enabled"), False),
        tmdb_auth_mode=auth_mode,
        tmdb_credential=tmdb_credential,
        tmdb_language=language,
        tmdb_fallback_en=_parse_bool(cfg.get("tmdb_fallback_en"), True),
        auto_scrape_on_scan=_parse_bool(cfg.get("auto_scrape_on_scan"), False),
        llm_enabled=_parse_bool(cfg.get("llm_enabled"), False),
        llm_base_url=llm_base_url,
        llm_api_key=llm_api_key,
        llm_model=llm_model,
    )


async def load_scraper_config(
    session: AsyncSession,
    cipher: CredentialCipher,
) -> ScraperRuntimeConfig:
    """Query `system_settings` and return the decrypted ScraperRuntimeConfig."""
    rows = (await session.scalars(select(SystemSetting))).all()
    cfg = {row.key: row.value for row in rows}
    return load_scraper_config_from_map(cfg, cipher)


async def upsert_system_settings(
    session: AsyncSession,
    updates: dict[str, str],
) -> None:
    """Insert or update key-value entries in `system_settings`."""
    for key, value in updates.items():
        row = await session.get(SystemSetting, key)
        if row is None:
            session.add(SystemSetting(key=key, value=value))
        else:
            row.value = value
