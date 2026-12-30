"""Directory-level scrape cache and library scrape task ORM models."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from cloudemby.db.base import Base, UTCDateTime, UUID32PrimaryKeyMixin, utcnow


class ScrapeDirectoryCache(Base, UUID32PrimaryKeyMixin):
    """Cached directory-level identification result to avoid repeated LLM/TMDB lookups."""

    __tablename__ = "scrape_directory_cache"
    __table_args__ = (
        CheckConstraint(
            "scope_type IN ('single_movie', 'series', 'season', 'mixed_directory')",
            name="scope_type_valid",
        ),
        CheckConstraint(
            "source IN ('nfo', 'rule', 'llm', 'manual')",
            name="source_valid",
        ),
        UniqueConstraint(
            "drive_account_id",
            "dir_path_hash",
            name="uq_scrape_dir_cache_drive_path_hash",
        ),
    )

    drive_account_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("drive_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    dir_path: Mapped[str] = mapped_column(Text, nullable=False)
    dir_path_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    scope_type: Mapped[str] = mapped_column(String(32), nullable=False)
    media_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    tmdb_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    season_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str] = mapped_column(String(16), default="rule", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )


class ScrapeTask(Base, UUID32PrimaryKeyMixin):
    """Execution record for an asynchronous library-wide metadata scrape batch."""

    __tablename__ = "scrape_tasks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed')",
            name="status_valid",
        ),
    )

    library_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("libraries.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    total_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    processed_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    succeeded_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped_locked_items: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
