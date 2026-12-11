"""Bot-wide configuration tables: key/value settings, premium emojis, force-join channels, tutorials."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import ForeignKey, JSON, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UtcDateTime, bool_column

JSONType = JSON().with_variant(JSONB(), "postgresql")


class Setting(TimestampMixin, Base):
    """Business settings edited from the admin panel. Defaults live in app.services.settings."""

    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONType, nullable=True)


class EmojiReplacement(TimestampMixin, Base):
    """Normal emoji -> premium (custom) emoji, applied to every outgoing message and button."""

    __tablename__ = "emoji_replacements"

    id: Mapped[int] = mapped_column(primary_key=True)
    emoji: Mapped[str] = mapped_column(String(32), unique=True)
    custom_emoji_id: Mapped[str] = mapped_column(String(64))


class ForceJoinChannel(TimestampMixin, Base):
    __tablename__ = "force_join_channels"

    id: Mapped[int] = mapped_column(primary_key=True)
    chat_id: Mapped[int] = mapped_column(unique=True)
    title: Mapped[str] = mapped_column(String(128))
    invite_link: Mapped[str] = mapped_column(String(256))
    is_active: Mapped[bool] = bool_column(True)


class Tutorial(TimestampMixin, Base):
    __tablename__ = "tutorials"

    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text, default="", server_default="")
    media_type: Mapped[str | None] = mapped_column(String(16))  # photo | video | document | animation
    file_id: Mapped[str | None] = mapped_column(String(256))
    # Optional inline "glass" buttons shown under the tutorial: deep links into bot sections
    # (buy config, wallet, …) or custom URLs. Each: {"label","color","target"|"url"}.
    buttons: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    sort_order: Mapped[int] = mapped_column(default=0, server_default="0")
    is_active: Mapped[bool] = bool_column(True)


class KvEntry(Base):
    """Persistent Redis-compatible key/value store used automatically when Redis is absent."""

    __tablename__ = "kv_cache"

    key: Mapped[str] = mapped_column(String(256), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="", server_default="")
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), index=True)
