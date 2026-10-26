"""Bot licenses: a code bound to one Telegram user that unlocks the bot's services until it expires.

The license gate is off by default (`K.LICENSE_ENABLED`). When it is on, users without an active license
can only open the license screen, the wallet (to pay for one) and support.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text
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
    revoked: Mapped[bool] = bool_column(False)
    source: Mapped[str] = mapped_column(String(16), default="admin", server_default="admin")  # admin | purchase
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("license_plans.id", ondelete="SET NULL"))
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", ondelete="SET NULL"))
    created_by: Mapped[int | None]
    note: Mapped[str | None] = mapped_column(Text)
    reminded: Mapped[bool] = bool_column(False)  # expiry reminder sent for the current period
