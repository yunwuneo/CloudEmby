"""Abstract CloudDriveProvider contract and shared value types."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

CredentialsUpdatedCallback = Callable[[dict[str, Any]], Awaitable[None]]
CredentialsLoaderCallback = Callable[[], Awaitable[dict[str, Any] | None]]


class DriveError(RuntimeError):
    """Error raised when communicating with a cloud drive backend."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(slots=True, frozen=True)
class DriveDirRef:
    """Reference to a remote cloud drive directory."""

    external_id: str
    path: str


@dataclass(slots=True, frozen=True)
class DriveFileRef:
    """Reference to a remote cloud drive file."""

    external_id: str
    path: str
    pick_code: str | None = None
    sign: str | None = None


@dataclass(slots=True, frozen=True)
class DriveEntry:
    """Unified directory entry returned by list_directory."""

    external_id: str
    path: str
    name: str
    is_dir: bool
    size: int = 0
    modified_at: datetime | None = None
    pick_code: str | None = None
    sign: str | None = None


@dataclass(slots=True, frozen=True)
class DirectUrlResult:
    """Resolved direct playback URL and optional metadata."""

    url: str
    expires_in_seconds: int | None = None
    required_headers: dict[str, str] | None = None
    proxy_stream: bool = False


@dataclass(slots=True, frozen=True)
class ConnectionCheckResult:
    """Result of testing connectivity and authentication against a drive."""

    ok: bool
    message: str
    details: dict[str, Any] | None = None


class CloudDriveProvider(ABC):
    """Abstract base class for all cloud drive adapters."""

    provider_type: str
    supports_dir_mtime_pruning: bool = False

    def __init__(
        self,
        *,
        on_credentials_updated: CredentialsUpdatedCallback | None = None,
        load_credentials: CredentialsLoaderCallback | None = None,
    ) -> None:
        self._on_credentials_updated = on_credentials_updated
        self._load_credentials = load_credentials

    @abstractmethod
    async def test_connection(self) -> ConnectionCheckResult:
        """Verify drive credentials and root listing capability."""

    @abstractmethod
    async def list_directory(self, dir_ref: DriveDirRef) -> list[DriveEntry]:
        """List direct child entries (files and subdirectories) of a directory."""

    @abstractmethod
    async def get_direct_url(
        self,
        file_ref: DriveFileRef,
        user_agent: str | None = None,
    ) -> DirectUrlResult:
        """Resolve a direct HTTP/HTTPS playback URL for a file, forwarding UA."""

    @abstractmethod
    async def download_file(
        self,
        file_ref: DriveFileRef,
        *,
        max_bytes: int = 10 * 1024 * 1024,
    ) -> bytes:
        """Stream-download a small file (such as external subtitles) with size cap."""

    async def aclose(self) -> None:
        """Release any underlying HTTP client resources."""
        return None
