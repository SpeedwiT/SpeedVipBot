"""Bot licenses: signed codes that let an installation of the bot run (see app.services.botlicense).

`BotLicenseActivation` lives on every installation; `IssuedBotLicense` and `BotLicensePlan` are used by the
seller's bot, which issues, sells and checks the codes.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, bool_column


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
    lease: Mapped[str | None] = mapped_column(Text)  # seller's signed confirmation of an online activation
    revoked: Mapped[bool] = bool_column(False)  # revoked by the seller (learned from the license server)


class BotLicensePlan(TimestampMixin, Base):
    """Seller's bot: bot licenses sold to customers (days, 0 = permanent)."""

    __tablename__ = "bot_license_plans"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(64))
    days: Mapped[int] = mapped_column(Integer)
    price: Mapped[int]  # Toman (follows price_usd and the dollar rate when price_usd is set)
    price_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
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
    # The buyer's «سرویس‌های من» entry; a renewal code points to the same service as the first code
    service_id: Mapped[int | None] = mapped_column(ForeignKey("services.id", ondelete="SET NULL"), index=True)
    renewal: Mapped[bool] = bool_column(False)
    # License server: the bot that activated it (bot_id 0 codes bind here on first activation)
    bound_bot_id: Mapped[int | None] = mapped_column(BigInteger, index=True)
    bound_username: Mapped[str | None] = mapped_column(String(64))
    bound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_check_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_ip: Mapped[str | None] = mapped_column(String(64))
    downloads: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    revoked: Mapped[bool] = bool_column(False)
    revoke_reason: Mapped[str | None] = mapped_column(Text)
    site_enabled: Mapped[bool] = bool_column(False)  # seller lets this customer run the SpeedShop website
