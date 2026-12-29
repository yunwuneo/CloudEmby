"""Library and mount ORM models."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from cloudemby.db.base import Base, TimestampMixin, UTCDateTime, UUID32PrimaryKeyMixin, utcnow


class Library(Base, UUID32PrimaryKeyMixin, TimestampMixin):
    """Logical media library (Movies / TV Shows)."""

    __tablename__ = "libraries"
    __table_args__ = (
        CheckConstraint("collection_type IN ('movies', 'tvshows')", name="collection_type_valid"),
    )

    name: Mapped[str] = mapped_column(String(128), nullable=False)
    collection_type: Mapped[str] = mapped_column(String(32), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    mounts: Mapped[list[LibraryMount]] = relationship(
        back_populates="library",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )


class LibraryMount(Base, UUID32PrimaryKeyMixin):
    """Binding between a logical Library and a remote cloud drive directory."""

    __tablename__ = "library_mounts"

    library_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("libraries.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    drive_account_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("drive_accounts.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    root_external_id: Mapped[str] = mapped_column(Text, default="/", nullable=False)
    root_path: Mapped[str] = mapped_column(Text, default="/", nullable=False)
    scan_mode: Mapped[str] = mapped_column(
        String(16),
        default="full",
        server_default="full",
        nullable=False,
    )
    scan_interval_minutes: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )
    last_scanned_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)

    library: Mapped[Library] = relationship(back_populates="mounts")
