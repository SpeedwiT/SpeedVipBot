"""Licenses.

User licenses (`License`, `LicensePlan`): a code bound to one Telegram user that unlocks the bot's services
until it expires. The gate is off by default (`K.LICENSE_ENABLED`).

Bot licenses (`BotLicenseActivation`, and on the seller's bot `IssuedBotLicense`, `BotLicensePlan`): signed
codes that let a whole installation of the bot run (see app.services.botlicense).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, bool_column


class LicensePlan(TimestampMixin, Base):
    """What users can buy in the bot (days + price)."""

    __tablename__ = "license_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(64))
    days: Mapped[int] = mapped_column(Integer)
    price: Mapped[int]  # Toman
    sort_order: Mapped[int] = mapped_column(default=0, server_default="0")
    is_active: Mapped[bool] = bool_column(True)


class License(TimestampMixin, Base):
    """One license code. Unused codes have no user; activation binds the code to that Telegram ID for good."""

    __tablename__ = "licenses"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)  # SVB-XXXX-XXXX-XXXX
    days: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    activate_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # unused code expires then
    revoked: Mapped[bool] = bool_column(False)
    source: Mapped[str] = mapped_column(String(16), default="admin", server_default="admin")  # admin | purchase
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("license_plans.id", ondelete="SET NULL"))
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", ondelete="SET NULL"))
    created_by: Mapped[int | None]
    note: Mapped[str | None] = mapped_column(Text)
    reminded: Mapped[bool] = bool_column(False)  # expiry reminder sent for the current period


class BotLicenseActivation(TimestampMixin, Base):
    """A bot license code activated on this installation. The latest period decides whether the bot runs."""

    __tablename__ = "bot_license_activations"

    id: Mapped[int] = mapped_column(primary_key=True)
    nonce: Mapped[int] = mapped_column(BigInteger, unique=True)  # from the signed code: one activation only
    code: Mapped[str] = mapped_column(Text)
    days: Mapped[int] = mapped_column(Integer)  # 0 = permanent
    activate_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    activated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # None = permanent
    activated_by: Mapped[int | None] = mapped_column(BigInteger)


class BotLicensePlan(TimestampMixin, Base):
    """Seller's bot: bot licenses sold to customers (days, 0 = permanent)."""

    __tablename__ = "bot_license_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(64))
    days: Mapped[int] = mapped_column(Integer)
    price: Mapped[int]  # Toman
    sort_order: Mapped[int] = mapped_column(default=0, server_default="0")
    is_active: Mapped[bool] = bool_column(True)


class IssuedBotLicense(TimestampMixin, Base):
    """Seller's bot: every bot license code it signed (by an admin or sold in the shop)."""

    __tablename__ = "issued_bot_licenses"

    id: Mapped[int] = mapped_column(primary_key=True)
    nonce: Mapped[int] = mapped_column(BigInteger, unique=True)
    bot_id: Mapped[int] = mapped_column(BigInteger, index=True)
    days: Mapped[int] = mapped_column(Integer)  # 0 = permanent
    activate_before: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    code: Mapped[str] = mapped_column(Text)
    buyer_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("bot_license_plans.id", ondelete="SET NULL"))
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", ondelete="SET NULL"))
    created_by: Mapped[int | None] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(Text)
