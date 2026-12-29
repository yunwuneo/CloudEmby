"""Directory-level scrape cache ORM model (prepared for Phase 3)."""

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
