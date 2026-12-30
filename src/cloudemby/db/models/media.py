"""Media item, physical media file, and external subtitle ORM models."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from cloudemby.db.base import Base, TimestampMixin, UTCDateTime, UUID32PrimaryKeyMixin, utcnow


class MediaItem(Base, UUID32PrimaryKeyMixin, TimestampMixin):
    """Logical Emby media entity (Movie, Series, Season, Episode).

    Strictly decoupled from physical drive file IDs so multi-version files
    and future metadata upgrades never break Emby ItemIds or user play states.
    """

    __tablename__ = "media_items"
    __table_args__ = (
        CheckConstraint(
            "item_type IN ('Movie', 'Series', 'Season', 'Episode')",
            name="item_type_valid",
        ),
        CheckConstraint(
            "match_source IN ('filename', 'nfo', 'rule', 'llm', 'tmdb', 'manual')",
            name="match_source_valid",
        ),
        CheckConstraint(
            "runtime_source IN ('none', 'estimated', 'mock', 'tmdb', 'nfo', 'probe')",
            name="runtime_source_valid",
        ),
        UniqueConstraint(
            "library_id",
            "item_type",
            "match_key",
            name="uq_media_items_library_type_match_key",
        ),
        # Cross-database partial unique indexes (SQLite + PostgreSQL)
        Index(
            "uq_media_items_tmdb",
            "library_id",
            "item_type",
            "tmdb_id",
            unique=True,
            sqlite_where=text("tmdb_id IS NOT NULL AND item_type IN ('Movie', 'Series')"),
            postgresql_where=text("tmdb_id IS NOT NULL AND item_type IN ('Movie', 'Series')"),
        ),
        Index(
            "uq_media_items_series_season",
            "series_id",
            "season_number",
            unique=True,
            sqlite_where=text("item_type = 'Season' AND series_id IS NOT NULL"),
            postgresql_where=text("item_type = 'Season' AND series_id IS NOT NULL"),
        ),
        Index(
            "uq_media_items_series_episode",
            "series_id",
            "season_number",
            "episode_number",
            unique=True,
            sqlite_where=text("item_type = 'Episode' AND series_id IS NOT NULL"),
            postgresql_where=text("item_type = 'Episode' AND series_id IS NOT NULL"),
        ),
        # High-frequency query composite indexes
        Index(
            "ix_media_items_lib_type_avail_sort",
            "library_id",
            "item_type",
            "is_available",
            "sort_title",
        ),
        Index(
            "ix_media_items_lib_type_avail_added",
            "library_id",
            "item_type",
            "is_available",
            "date_added",
        ),
        Index(
            "ix_media_items_series_type_s_e",
            "series_id",
            "item_type",
            "season_number",
            "episode_number",
        ),
    )

    library_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("libraries.id", ondelete="CASCADE"),
        nullable=False,
    )
    item_type: Mapped[str] = mapped_column(String(16), nullable=False)
    match_key: Mapped[str] = mapped_column(String(255), nullable=False)
    match_source: Mapped[str] = mapped_column(String(16), default="filename", nullable=False)
    metadata_locked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_available: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    parent_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("media_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    series_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("media_items.id", ondelete="SET NULL"),
        nullable=True,
    )

    tmdb_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    imdb_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    original_title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    sort_title: Mapped[str] = mapped_column(String(512), nullable=False)
    overview: Mapped[str | None] = mapped_column(Text, nullable=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    premiere_date: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    season_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    episode_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    runtime_ticks: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    runtime_source: Mapped[str] = mapped_column(String(16), default="none", nullable=False)
    community_rating: Mapped[float | None] = mapped_column(Float, nullable=True)
    official_rating: Mapped[str | None] = mapped_column(String(32), nullable=True)
    genres_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    people_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    poster_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    backdrop_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    still_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_tag: Mapped[str | None] = mapped_column(String(64), nullable=True)
    scrape_attempted_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    scrape_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    date_added: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)

    files: Mapped[list[MediaFile]] = relationship(back_populates="media_item")


class MediaFile(Base, UUID32PrimaryKeyMixin, TimestampMixin):
    """Physical cloud drive video file mapped to an Emby MediaSource."""

    __tablename__ = "media_files"
    __table_args__ = (
        UniqueConstraint(
            "drive_account_id",
            "external_file_id_hash",
            name="uq_media_files_drive_ext_hash",
        ),
    )

    media_item_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("media_items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    drive_account_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("drive_accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    library_mount_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("library_mounts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    drive_type: Mapped[str] = mapped_column(String(32), nullable=False)
    external_file_id: Mapped[str] = mapped_column(Text, nullable=False)
    external_file_id_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pick_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    file_name: Mapped[str] = mapped_column(String(512), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    parent_dir_path: Mapped[str] = mapped_column(Text, nullable=False)
    file_size: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    container: Mapped[str | None] = mapped_column(String(32), nullable=True)
    resolution: Mapped[str | None] = mapped_column(String(32), nullable=True)
    video_codec: Mapped[str | None] = mapped_column(String(32), nullable=True)
    audio_codec: Mapped[str | None] = mapped_column(String(32), nullable=True)
    hdr_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    runtime_ticks: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    media_streams_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    scrape_status: Mapped[str] = mapped_column(String(32), default="parsed", nullable=False)
    remote_mtime: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    is_available: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    media_item: Mapped[MediaItem | None] = relationship(back_populates="files")
    subtitles: Mapped[list[MediaSubtitle]] = relationship(
        back_populates="media_file",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class MediaSubtitle(Base, UUID32PrimaryKeyMixin):
    """External subtitle sidecar file associated with a physical MediaFile."""

    __tablename__ = "media_subtitles"
    __table_args__ = (
        UniqueConstraint(
            "media_file_id",
            "drive_account_id",
            "external_file_id_hash",
            name="uq_media_subtitles_file_drive_ext_hash",
        ),
    )

    media_file_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("media_files.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    drive_account_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("drive_accounts.id", ondelete="RESTRICT"),
        nullable=False,
    )
    external_file_id: Mapped[str] = mapped_column(Text, nullable=False)
    external_file_id_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    pick_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    file_name: Mapped[str] = mapped_column(String(512), nullable=False)
    codec: Mapped[str] = mapped_column(String(32), nullable=False)
    language: Mapped[str] = mapped_column(String(32), default="und", nullable=False)
    display_title: Mapped[str] = mapped_column(String(128), nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_forced: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)

    media_file: Mapped[MediaFile] = relationship(back_populates="subtitles")
