"""Application configuration loaded from YAML file and CLOUDEMBY_* environment variables."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field, field_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
)

from cloudemby.core.text import validate_http_url

_YAML_SECTION_KEYS = ("server", "database", "auth", "cache", "mock_seed")
_PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _load_yaml_flat(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        return {}
    flat: dict[str, Any] = {}
    for key, value in raw.items():
        if key in _YAML_SECTION_KEYS and isinstance(value, dict):
            for nested_key, nested_val in value.items():
                flat[nested_key] = nested_val
        else:
            flat[key] = value
    return flat


class YamlConfigSettingsSource(PydanticBaseSettingsSource):
    """Settings source reading flat or grouped keys from a YAML config file."""

    def __init__(self, settings_cls: type[BaseSettings], yaml_path: Path) -> None:
        super().__init__(settings_cls)
        self._data = _load_yaml_flat(yaml_path)

    def get_field_value(self, field: Any, field_name: str) -> tuple[Any, str, bool]:
        if field_name in self._data:
            return self._data[field_name], field_name, False
        return None, field_name, False

    def __call__(self) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for field_name in self.settings_cls.model_fields:
            if field_name in self._data:
                value = self._data[field_name]
                # Treat empty strings for optional secret fields as unset
                if field_name in {"secret_key", "admin_password"} and value == "":
                    continue
                result[field_name] = value
        return result


class Settings(BaseSettings):
    """Runtime settings for CloudEmby."""

    model_config = SettingsConfigDict(
        env_prefix="CLOUDEMBY_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    host: str = "0.0.0.0"
    port: int = Field(default=8096, ge=1, le=65535)
    server_name: str = "CloudEmby"
    data_dir: Path = Path("./data")
    enable_public_users: bool = True

    database_url: str = "sqlite+aiosqlite:///./data/cloudemby.db"

    secret_key: str | None = None
    admin_username: str = "admin"
    admin_password: str | None = None

    seed_mock: bool = True
    mock_stream_url: str = ""
    mock_media_dir: str = ""

    redirect_cache_ttl: int = Field(default=1200, ge=900, le=1800)
    cache_max_entries: int = Field(default=4096, ge=1)
    asset_cache_max_mb: int = Field(default=512, ge=16)
    enable_scan_scheduler: bool = True

    @field_validator("secret_key", "admin_password", mode="before")
    @classmethod
    def _empty_to_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("data_dir", mode="before")
    @classmethod
    def _coerce_path(cls, value: Any) -> Any:
        if isinstance(value, str):
            return Path(value)
        return value

    @field_validator("mock_stream_url")
    @classmethod
    def _validate_mock_stream_url(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            return ""
        return validate_http_url(cleaned)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        yaml_path = Path(os.environ.get("CLOUDEMBY_CONFIG_FILE", "config.yaml"))
        yaml_source = YamlConfigSettingsSource(settings_cls, yaml_path)
        return (
            init_settings,
            env_settings,
            dotenv_settings,
            yaml_source,
            file_secret_settings,
        )

    @property
    def poster_cache_dir(self) -> Path:
        return self.data_dir / "cache" / "posters"

    @property
    def subtitle_cache_dir(self) -> Path:
        return self.data_dir / "cache" / "subtitles"

    @property
    def secret_key_path(self) -> Path:
        return self.data_dir / ".secret_key"

    def resolve_mock_media_dir(self) -> Path:
        """Resolve local mock-media directory in priority order."""
        configured = self.mock_media_dir.strip()
        if configured:
            return Path(configured)
        for candidate in (
            Path.cwd() / "assets" / "mock-media",
            _PROJECT_ROOT / "assets" / "mock-media",
        ):
            if candidate.is_dir():
                return candidate
        return self.data_dir / "mock-media"

    def ensure_data_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.poster_cache_dir.mkdir(parents=True, exist_ok=True)
        self.subtitle_cache_dir.mkdir(parents=True, exist_ok=True)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime Settings instance."""
    return Settings()


def reset_settings_cache() -> None:
    """Clear cached settings (primarily for testing)."""
    get_settings.cache_clear()
