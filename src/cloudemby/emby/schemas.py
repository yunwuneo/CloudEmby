"""Emby PascalCase DTO schemas (aligned with Rex and Infuse expectations)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class PublicSystemInfo(BaseModel):
    LocalAddress: str
    ServerName: str
    Version: str
    ProductName: str = "Emby Server"
    OperatingSystem: str = "Linux"
    Id: str
    StartupWizardCompleted: bool = True


class SystemInfo(PublicSystemInfo):
    WanAddress: str | None = None
    OperatingSystemDisplayName: str = "Linux"
    HasPendingRestart: bool = False
    IsShuttingDown: bool = False
    SupportsLibraryMonitor: bool = False
    CanSelfRestart: bool = False
    CanSelfUpdate: bool = False
    WebSocketPortNumber: int = 8096
    HttpServerPortNumber: int = 8096
    EnableHttps: bool = False


class UserPolicy(BaseModel):
    IsAdministrator: bool
    IsHidden: bool = False
    IsDisabled: bool = False
    EnableAllFolders: bool = True
    EnabledFolders: list[str] = Field(default_factory=list)
    EnableContentDownloading: bool = True
    EnableMediaPlayback: bool = True
    EnableAudioPlaybackTranscoding: bool = False
    EnableVideoPlaybackTranscoding: bool = False
    EnablePlaybackRemuxing: bool = False
    EnableRemoteAccess: bool = True
    EnableLiveTvAccess: bool = False
    EnableLiveTvManagement: bool = False
    EnableSharedDeviceControl: bool = False
    EnableAllDevices: bool = True


class UserConfiguration(BaseModel):
    PlayDefaultAudioTrack: bool = True
    DisplayMissingEpisodes: bool = False
    SubtitleMode: str = "Default"
    EnableLocalPassword: bool = False
    OrderedViews: list[str] = Field(default_factory=list)
    LatestItemsExcludes: list[str] = Field(default_factory=list)
    MyMediaExcludes: list[str] = Field(default_factory=list)
    HidePlayedInLatest: bool = True
    RememberAudioSelections: bool = True
    RememberSubtitleSelections: bool = True


class UserDto(BaseModel):
    Name: str
    ServerId: str
    Id: str
    HasPassword: bool = True
    HasConfiguredPassword: bool = True
    HasConfiguredEasyPassword: bool = False
    EnableAutoLogin: bool = False
    LastLoginDate: str | None = None
    LastActivityDate: str | None = None
    Configuration: UserConfiguration = Field(default_factory=UserConfiguration)
    Policy: UserPolicy


class AuthenticationResult(BaseModel):
    User: UserDto
    AccessToken: str
    ServerId: str
    SessionInfo: dict[str, Any] = Field(default_factory=dict)


class UserItemDataDto(BaseModel):
    PlaybackPositionTicks: int = 0
    PlayCount: int = 0
    IsFavorite: bool = False
    Played: bool = False
    PlayedPercentage: float = 0.0
    UnplayedItemCount: int | None = None
    LastPlayedDate: str | None = None
    Key: str


class MediaStream(BaseModel):
    Codec: str | None = None
    Language: str | None = None
    DisplayTitle: str | None = None
    Title: str | None = None
    Type: str
    Index: int
    IsExternal: bool = False
    IsDefault: bool = False
    IsForced: bool = False
    IsTextSubtitleStream: bool | None = None
    SupportsExternalStream: bool | None = None
    DeliveryMethod: str | None = None
    DeliveryUrl: str | None = None
    Width: int | None = None
    Height: int | None = None
    VideoRange: str | None = None
    Channels: int | None = None
    IsInterlaced: bool | None = None


class MediaSourceInfo(BaseModel):
    Protocol: str = "Http"
    Id: str
    Path: str
    Type: str = "Default"
    Container: str
    Size: int = 0
    Name: str
    IsRemote: bool = True
    RunTimeTicks: int | None = None
    ReadAtNativeFramerate: bool = False
    SupportsTranscoding: bool = False
    SupportsDirectStream: bool = True
    SupportsDirectPlay: bool = True
    SupportsProbing: bool = False
    IsInfiniteStream: bool = False
    RequiresOpening: bool = False
    RequiresClosing: bool = False
    RequiresLooping: bool = False
    CanDownload: bool = True
    DirectStreamUrl: str
    DefaultAudioStreamIndex: int = 1
    DefaultSubtitleStreamIndex: int | None = None
    MediaStreams: list[MediaStream] = Field(default_factory=list)
    RequiredHttpHeaders: dict[str, str] = Field(default_factory=dict)
    Formats: list[str] = Field(default_factory=list)


class BaseItemDto(BaseModel):
    Name: str
    ServerId: str
    Id: str
    OriginalTitle: str | None = None
    SortName: str | None = None
    Type: str
    CollectionType: str | None = None
    MediaType: str | None = None
    IsFolder: bool = False
    CanDownload: bool = False
    Overview: str | None = None
    ProductionYear: int | None = None
    PremiereDate: str | None = None
    DateCreated: str | None = None
    RunTimeTicks: int | None = None
    CommunityRating: float | None = None
    OfficialRating: str | None = None
    Genres: list[str] = Field(default_factory=list)
    ParentId: str | None = None
    SeriesId: str | None = None
    SeriesName: str | None = None
    SeasonId: str | None = None
    SeasonName: str | None = None
    IndexNumber: int | None = None
    ParentIndexNumber: int | None = None
    ChildCount: int | None = None
    RecursiveItemCount: int | None = None
    Container: str | None = None
    HasSubtitles: bool | None = None
    LocationType: str = "FileSystem"
    PlayAccess: str = "Full"
    ImageTags: dict[str, str] = Field(default_factory=dict)
    PrimaryImageTag: str | None = None
    BackdropImageTags: list[str] = Field(default_factory=list)
    SeriesPrimaryImageTag: str | None = None
    ParentBackdropItemId: str | None = None
    ParentBackdropImageTags: list[str] | None = None
    ProviderIds: dict[str, str] = Field(default_factory=dict)
    MediaSources: list[MediaSourceInfo] | None = None
    UserData: UserItemDataDto | None = None


class ItemsResult(BaseModel):
    Items: list[BaseItemDto]
    TotalRecordCount: int
    StartIndex: int = 0


class PlaybackInfoResponse(BaseModel):
    MediaSources: list[MediaSourceInfo]
    PlaySessionId: str


class SearchHint(BaseModel):
    ItemId: str
    Id: str
    Name: str
    Type: str
    MediaType: str | None = None
    ProductionYear: int | None = None
    PrimaryImageTag: str | None = None
    Series: str | None = None
    ParentIndexNumber: int | None = None
    IndexNumber: int | None = None
    RunTimeTicks: int | None = None


class SearchHintResult(BaseModel):
    SearchHints: list[SearchHint]
    TotalRecordCount: int
