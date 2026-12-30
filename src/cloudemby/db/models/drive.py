"""Drive account and scanned directory ORM models."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from cloudemby.db.base import Base, TimestampMixin, UTCDateTime, UUID32PrimaryKeyMixin, utcnow


class DriveAccount(Base, UUID32PrimaryKeyMixin, TimestampMixin):
    """Configured cloud drive account with Fernet-encrypted credentials."""

    __tablename__ = "drive_accounts"
    __table_args__ = (
        CheckConstraint(
            "provider_type IN ('mock', 'openlist', '115_open', 'baidu_netdisk')",
            name="provider_type_valid",
        ),
    )

    name: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_type: Mapped[str] = mapped_column(String(32), nullable=False)
    base_url: Mapped[str] = mapped_column(Text, default="", nullable=False)
    public_base_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    encrypted_credentials: Mapped[str] = mapped_column(Text, nullable=False)
    rate_limit_qps: Mapped[float] = mapped_column(Float, default=5.0, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class DriveDirectory(Base, UUID32PrimaryKeyMixin):
    """Tracked remote directory metadata for incremental scanning."""

    __tablename__ = "drive_directories"
    __table_args__ = (
        UniqueConstraint(
            "drive_account_id",
            "external_dir_id_hash",
            name="uq_drive_directories_drive_ext_hash",
        ),
        Index(
            "ix_drive_directories_account_path_hash",
            "drive_account_id",
            "dir_path_hash",
        ),
    )

    drive_account_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("drive_accounts.id", ondelete="CASCADE"),
        nullable=False,
    )
    library_mount_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("library_mounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    external_dir_id: Mapped[str] = mapped_column(Text, nullable=False)
    external_dir_id_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    dir_path: Mapped[str] = mapped_column(Text, nullable=False)
    dir_path_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    nfo_files_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    remote_mtime: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_scanned_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
