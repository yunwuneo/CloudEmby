"""Scan task history ORM model."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from cloudemby.db.base import Base, UTCDateTime, UUID32PrimaryKeyMixin


class ScanTask(Base, UUID32PrimaryKeyMixin):
    """Execution record for a library mount scan."""

    __tablename__ = "scan_tasks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'running', 'succeeded', 'failed')",
            name="status_valid",
        ),
    )

    library_mount_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("library_mounts.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(16), default="pending", nullable=False)
    scan_mode: Mapped[str] = mapped_column(
        String(16),
        default="full",
        server_default="full",
        nullable=False,
    )
    trigger_source: Mapped[str] = mapped_column(
        String(16),
        default="manual",
        server_default="manual",
        nullable=False,
    )
    scanned_dirs: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped_dirs: Mapped[int] = mapped_column(
        Integer,
        default=0,
        server_default="0",
        nullable=False,
    )
    added_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unavailable_files: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
