"""Cloud drive provider abstraction and concrete adapters."""

from cloudemby.providers.baidu import BaiduNetdiskProvider, BaiduOAuthManager
from cloudemby.providers.base import (
    CloudDriveProvider,
    ConnectionCheckResult,
    CredentialsLoaderCallback,
    CredentialsUpdatedCallback,
    DirectUrlResult,
    DriveDirRef,
    DriveEntry,
    DriveError,
    DriveFileRef,
)
from cloudemby.providers.drive115 import Drive115OAuthManager, Drive115OpenProvider
from cloudemby.providers.factory import create_managed_provider, create_provider
from cloudemby.providers.mock import MockDriveProvider
from cloudemby.providers.openlist import OpenListDriveProvider

__all__ = [
    "BaiduNetdiskProvider",
    "BaiduOAuthManager",
    "CloudDriveProvider",
    "ConnectionCheckResult",
    "CredentialsLoaderCallback",
    "CredentialsUpdatedCallback",
    "DirectUrlResult",
    "Drive115OAuthManager",
    "Drive115OpenProvider",
    "DriveDirRef",
    "DriveEntry",
    "DriveError",
    "DriveFileRef",
    "MockDriveProvider",
    "OpenListDriveProvider",
    "create_managed_provider",
    "create_provider",
]
