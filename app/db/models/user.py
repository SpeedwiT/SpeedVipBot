from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, bool_column


class User(TimestampMixin, Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("balance >= 0", name="balance_non_negative"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)  # Telegram user id
    username: Mapped[str | None] = mapped_column(String(64))
    full_name: Mapped[str] = mapped_column(String(256), default="", server_default="")
    balance: Mapped[int] = mapped_column(default=0, server_default="0")  # Toman
    is_banned: Mapped[bool] = bool_column(False)
    referred_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    referral_earned: Mapped[int] = mapped_column(default=0, server_default="0")  # Toman, lifetime
    test_used: Mapped[bool] = bool_column(False)
    is_joined: Mapped[bool] = bool_column(False)  # passed the force-join check at least once
    force_join_suspended: Mapped[bool] = bool_column(False)  # temporarily disabled after leaving sponsor channel(s)
    ai_day: Mapped[date | None] = mapped_column(Date)
    ai_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    @property
    def mention(self) -> str:
        return f"@{self.username}" if self.username else self.full_name or str(self.id)


class Admin(TimestampMixin, Base):
    """Admins added from the panel (super admins come from ADMIN_IDS in .env)."""

    __tablename__ = "admins"

    user_id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    added_by: Mapped[int | None]
