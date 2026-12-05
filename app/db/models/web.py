"""Website (SpeedShop) tables. The storefront shares this database; a WebIdentity links a site login
(Google / Telegram / email) to a shared `users` row so the wallet and orders are the same as in the bot."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, bool_column


class WebIdentity(TimestampMixin, Base):
    __tablename__ = "web_identities"
    __table_args__ = (UniqueConstraint("provider", "subject"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(16))  # google | telegram | email
    subject: Mapped[str] = mapped_column(String(256))  # google sub / telegram id / email (lowercased)
    email: Mapped[str | None] = mapped_column(String(256), index=True)
    password_hash: Mapped[str | None] = mapped_column(String(256))
    display_name: Mapped[str | None] = mapped_column(String(256))
    avatar_url: Mapped[str | None] = mapped_column(String(512))
    is_admin: Mapped[bool] = bool_column(False)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
