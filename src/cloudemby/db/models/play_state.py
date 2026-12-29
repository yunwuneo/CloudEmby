"""User play state ORM model."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from cloudemby.db.base import Base, UTCDateTime, UUID32PrimaryKeyMixin, utcnow


class UserPlayState(Base, UUID32PrimaryKeyMixin):
    """Per-user playback progress, completion, and favorite state linked to logical MediaItem."""

    __tablename__ = "user_play_states"
    __table_args__ = (
        UniqueConstraint("user_id", "media_item_id", name="uq_user_play_states_user_item"),
        Index("ix_user_play_states_user_played_last", "user_id", "played", "last_played_at"),
        Index("ix_user_play_states_user_fav", "user_id", "is_favorite"),
    )

    user_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    media_item_id: Mapped[str] = mapped_column(
        String(32),
        ForeignKey("media_items.id", ondelete="RESTRICT"),
        nullable=False,
    )
    position_ticks: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    played: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    play_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_favorite: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_media_source_id: Mapped[str | None] = mapped_column(
        String(32),
        ForeignKey("media_files.id", ondelete="SET NULL"),
        nullable=True,
    )
    last_played_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(),
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )
