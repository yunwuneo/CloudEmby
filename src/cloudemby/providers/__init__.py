"""Cloud drive provider abstraction and concrete adapters."""

from cloudemby.providers.base import (
    CloudDriveProvider,
    ConnectionCheckResult,
    CredentialsUpdatedCallback,
    DirectUrlResult,
    DriveDirRef,
    DriveEntry,
    DriveError,
    DriveFileRef,
)
from cloudemby.providers.factory import create_provider
from cloudemby.providers.mock import MockDriveProvider
from cloudemby.providers.openlist import OpenListDriveProvider

__all__ = [
    "CloudDriveProvider",
    "ConnectionCheckResult",
    "CredentialsUpdatedCallback",
    "DirectUrlResult",
    "DriveDirRef",
    "DriveEntry",
    "DriveError",
    "DriveFileRef",
    "MockDriveProvider",
    "OpenListDriveProvider",
    "create_provider",
]
