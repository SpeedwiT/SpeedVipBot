"""Money: invoices (with TXN-xxxxxxxxxx tracking codes), the wallet ledger, cards and discount codes."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, bool_column
from app.db.models.system import JSONType


class PaymentCard(TimestampMixin, Base):
    """Bank card shown for card-to-card top-ups."""

    __tablename__ = "payment_cards"

    id: Mapped[int] = mapped_column(primary_key=True)
    card_number: Mapped[str] = mapped_column(String(19))  # 16 digits
    holder_name: Mapped[str] = mapped_column(String(128))
    bank_name: Mapped[str | None] = mapped_column(String(64))
    is_active: Mapped[bool] = bool_column(True)
    sort_order: Mapped[int] = mapped_column(default=0, server_default="0")


class Invoice(TimestampMixin, Base):
    __tablename__ = "invoices"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)  # TXN-xxxxxxxxxx
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16))  # InvoiceKind
    method: Mapped[str] = mapped_column(String(16))  # PaymentMethod
    status: Mapped[str] = mapped_column(String(16), index=True)  # InvoiceStatus
    amount: Mapped[int]  # Toman actually paid/credited (after discount)
    original_amount: Mapped[int | None]  # before discount
    discount_code_id: Mapped[int | None] = mapped_column(ForeignKey("discount_codes.id", ondelete="SET NULL"))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    service_id: Mapped[int | None] = mapped_column(ForeignKey("services.id", ondelete="SET NULL"), index=True)
    card_id: Mapped[int | None] = mapped_column(ForeignKey("payment_cards.id", ondelete="SET NULL"))
    receipt_file_id: Mapped[str | None] = mapped_column(String(256))
    gateway_ref: Mapped[str | None] = mapped_column(String(128), index=True)  # Zarinpal authority / NowPayments id
    gateway_data: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    admin_note: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[int | None]
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WalletTransaction(Base):
    """Append-only ledger; every balance change has exactly one row."""

    __tablename__ = "wallet_transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    amount: Mapped[int]  # signed, Toman
    balance_after: Mapped[int]
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", ondelete="SET NULL"), index=True)
    reason: Mapped[str] = mapped_column(String(32))  # InvoiceKind value or a short tag
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    created_by: Mapped[int | None]  # admin id for manual changes
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DiscountCode(TimestampMixin, Base):
    __tablename__ = "discount_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)  # stored upper-case
    percent: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # 1..100, or 0 when amount is used
    amount: Mapped[int] = mapped_column(default=0, server_default="0")  # fixed Toman discount
    kind: Mapped[str | None] = mapped_column(String(16))  # restrict to a ProductKind; None = all
    max_uses: Mapped[int | None]  # total; None = unlimited
    per_user_limit: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    used_count: Mapped[int] = mapped_column(default=0, server_default="0")
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = bool_column(True)


class DiscountUsage(Base):
    __tablename__ = "discount_usages"
    __table_args__ = (UniqueConstraint("invoice_id", name="uq_discount_usages_invoice"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    code_id: Mapped[int] = mapped_column(ForeignKey("discount_codes.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CardVerification(TimestampMixin, Base):
    """A user's bank-card verification (KYC) for large card-to-card top-ups.

    The user sends their own phone number (Telegram contact), the card number and a photo of the card with
    the expiry date and CVV2 covered; an admin checks and approves or rejects it. Card-to-card top-ups above
    K.KYC_THRESHOLD need an approved verification and must be paid from that card."""

    __tablename__ = "card_verifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    phone: Mapped[str] = mapped_column(String(20))
    card_number_enc: Mapped[str] = mapped_column(Text)  # Fernet-encrypted 16 digits
    card_last4: Mapped[str] = mapped_column(String(4))
    photo_file_id: Mapped[str] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(16), index=True)  # pending | approved | rejected
    reject_reason: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[int | None]
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
