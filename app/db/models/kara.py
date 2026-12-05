"""KARA SuperApp tables: classifieds, stay bookings, mobile identities, notifications and audit logs.

These tables belong to the mobile application (KARA) and live next to the bot's tables in the same
database, so the Telegram bot and the app share one wallet, one user table and one settings table.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, bool_column
from app.db.models.system import JSONType


class MobileIdentity(TimestampMixin, Base):
    """A phone number signed in to the mobile app, linked to the shared `users` row."""

    __tablename__ = "mobile_identities"
    __table_args__ = (UniqueConstraint("phone", name="uq_mobile_identities_phone"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(16), default="phone", server_default="phone")  # phone | google
    subject: Mapped[str | None] = mapped_column(String(256))  # google sub, when provider = google
    email: Mapped[str | None] = mapped_column(String(256), index=True)
    display_name: Mapped[str | None] = mapped_column(String(256))
    avatar_url: Mapped[str | None] = mapped_column(String(512))
    device_id: Mapped[str | None] = mapped_column(String(128))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_blocked: Mapped[bool] = bool_column(False)


class OtpCode(TimestampMixin, Base):
    """A one-time password sent by SMS. `code_hash` never stores the plain code."""

    __tablename__ = "otp_codes"
    __table_args__ = (Index("ix_otp_codes_phone_created", "phone", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), index=True)
    code_hash: Mapped[str] = mapped_column(String(128))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    provider: Mapped[str] = mapped_column(String(16), default="sms", server_default="sms")
    request_ip: Mapped[str | None] = mapped_column(String(64))


class PushToken(TimestampMixin, Base):
    """An FCM / APNs token, so the app can receive push notifications."""

    __tablename__ = "push_tokens"
    __table_args__ = (UniqueConstraint("token", name="uq_push_tokens_token"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token: Mapped[str] = mapped_column(String(256), index=True)
    platform: Mapped[str] = mapped_column(String(16), default="android", server_default="android")
    device_name: Mapped[str | None] = mapped_column(String(128))
    is_active: Mapped[bool] = bool_column(True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Classified(TimestampMixin, Base):
    """A classifieds listing (Divar-style). Category drives the dynamic `specs` fields."""

    __tablename__ = "classifieds"
    __table_args__ = (
        Index("ix_classifieds_category_status", "category", "status"),
        Index("ix_classifieds_city_neighborhood", "city", "neighborhood"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    category: Mapped[str] = mapped_column(String(32), index=True)
    price: Mapped[int] = mapped_column(default=0, server_default="0")  # Toman; 0 = "توافقی"
    city: Mapped[str | None] = mapped_column(String(64), index=True)
    neighborhood: Mapped[str | None] = mapped_column(String(96))
    specs: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)  # dynamic per-category fields
    contact_phone: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending", index=True)
    is_featured: Mapped[bool] = bool_column(False)
    is_vip: Mapped[bool] = bool_column(False)
    views: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    reject_reason: Mapped[str | None] = mapped_column(Text)
    reviewed_by: Mapped[int | None]
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ClassifiedPhoto(TimestampMixin, Base):
    """One photo of a classified; at least 10 are expected for a premium listing."""

    __tablename__ = "classified_photos"
    __table_args__ = (Index("ix_classified_photos_ad_sort", "classified_id", "sort_order"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    classified_id: Mapped[int] = mapped_column(ForeignKey("classifieds.id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(String(512))
    sort_order: Mapped[int] = mapped_column(default=0, server_default="0")
    width: Mapped[int | None]
    height: Mapped[int | None]


class ClassifiedFavorite(TimestampMixin, Base):
    __tablename__ = "classified_favorites"
    __table_args__ = (UniqueConstraint("classified_id", "user_id", name="uq_classified_favorites"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    classified_id: Mapped[int] = mapped_column(ForeignKey("classifieds.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)


class StayListing(TimestampMixin, Base):
    """A hotel / villa / apartment available for booking."""

    __tablename__ = "stay_listings"
    __table_args__ = (Index("ix_stay_listings_city_status", "city", "status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(32), default="hotel", server_default="hotel", index=True)
    city: Mapped[str] = mapped_column(String(64), index=True)
    address: Mapped[str | None] = mapped_column(String(256))
    neighborhood: Mapped[str | None] = mapped_column(String(96))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    stars: Mapped[int] = mapped_column(default=0, server_default="0")
    rating: Mapped[float] = mapped_column(default=0.0, server_default="0")
    price_per_night: Mapped[int] = mapped_column(default=0, server_default="0")  # Toman
    old_price: Mapped[int | None]
    discount_percent: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    max_guests: Mapped[int] = mapped_column(default=2, server_default="2")
    amenities: Mapped[list[str]] = mapped_column(JSONType, default=list)
    specs: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    rooms: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    reviews: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    status: Mapped[str] = mapped_column(String(16), default="active", server_default="active", index=True)
    is_featured: Mapped[bool] = bool_column(False)


class StayPhoto(TimestampMixin, Base):
    __tablename__ = "stay_photos"
    __table_args__ = (Index("ix_stay_photos_listing_sort", "listing_id", "sort_order"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("stay_listings.id", ondelete="CASCADE"), index=True)
    url: Mapped[str] = mapped_column(String(512))
    sort_order: Mapped[int] = mapped_column(default=0, server_default="0")


class StayBooking(TimestampMixin, Base):
    """A reservation. `code` is the voucher code shown in the app."""

    __tablename__ = "stay_bookings"
    __table_args__ = (Index("ix_stay_bookings_user_start", "user_id", "check_in"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(24), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("stay_listings.id", ondelete="CASCADE"), index=True)
    guest_name: Mapped[str] = mapped_column(String(128))
    guest_phone: Mapped[str | None] = mapped_column(String(20))
    room_name: Mapped[str | None] = mapped_column(String(96))
    check_in: Mapped[date] = mapped_column(Date)
    check_out: Mapped[date] = mapped_column(Date)
    nights: Mapped[int] = mapped_column(default=1, server_default="1")
    guests: Mapped[int] = mapped_column(default=1, server_default="1")
    price_per_night: Mapped[int] = mapped_column(default=0, server_default="0")
    taxes: Mapped[int] = mapped_column(default=0, server_default="0")
    service_fee: Mapped[int] = mapped_column(default=0, server_default="0")
    total: Mapped[int] = mapped_column(default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(16), default="pending", server_default="pending", index=True)
    invoice_id: Mapped[int | None] = mapped_column(ForeignKey("invoices.id", ondelete="SET NULL"))
    admin_note: Mapped[str | None] = mapped_column(Text)


class KaraNotification(TimestampMixin, Base):
    """An in-app notification (and the log of the SMS/push that was sent with it)."""

    __tablename__ = "kara_notifications"
    __table_args__ = (Index("ix_kara_notifications_user_created", "user_id", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    event: Mapped[str] = mapped_column(String(48), index=True)  # purchase, topup, ticket, ad, booking, ...
    title: Mapped[str] = mapped_column(String(160))
    body: Mapped[str] = mapped_column(Text, default="", server_default="")
    channel: Mapped[str] = mapped_column(String(16), default="push", server_default="push")  # push | sms | both
    phone: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(16), default="queued", server_default="queued")
    provider_ref: Mapped[str | None] = mapped_column(String(256))
    error: Mapped[str | None] = mapped_column(Text)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AdminSession(TimestampMixin, Base):
    """A signed-in admin session for the app's admin panel (full-ownership access)."""

    __tablename__ = "admin_sessions"
    __table_args__ = (Index("ix_admin_sessions_token_expires", "token", "expires_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    token: Mapped[str] = mapped_column(String(128), unique=True, index=True)
    # The `admins` table's primary key is `user_id`, not a surrogate `id`.
    admin_id: Mapped[int] = mapped_column(ForeignKey("admins.user_id", ondelete="CASCADE"), index=True)
    device_id: Mapped[str | None] = mapped_column(String(128))
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(256))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AdminLoginAttempt(TimestampMixin, Base):
    """Brute-force protection for the admin panel."""

    __tablename__ = "admin_login_attempts"
    __table_args__ = (Index("ix_admin_login_attempts_username_at", "username", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), index=True)
    ip: Mapped[str | None] = mapped_column(String(64))
    success: Mapped[bool] = bool_column(False)
    reason: Mapped[str | None] = mapped_column(String(128))


class AuditLog(TimestampMixin, Base):
    """Every administrative action, for the panel's audit trail."""

    __tablename__ = "audit_logs"
    __table_args__ = (Index("ix_audit_logs_admin_created", "admin_id", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    admin_id: Mapped[int | None] = mapped_column(ForeignKey("admins.user_id", ondelete="SET NULL"), index=True)
    action: Mapped[str] = mapped_column(String(64), index=True)
    target_type: Mapped[str | None] = mapped_column(String(32))
    target_id: Mapped[str | None] = mapped_column(String(64))
    detail: Mapped[str | None] = mapped_column(Text)
    ip: Mapped[str | None] = mapped_column(String(64))


class SmsMessage(TimestampMixin, Base):
    """Outgoing SMS, with the provider's answer, so the panel can show a delivery log."""

    __tablename__ = "sms_messages"
    __table_args__ = (Index("ix_sms_messages_phone_created", "phone", "created_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), index=True)
    body: Mapped[str] = mapped_column(Text)
    event: Mapped[str | None] = mapped_column(String(48))
    provider: Mapped[str] = mapped_column(String(32), default="sms.ir", server_default="sms.ir")
    status: Mapped[str] = mapped_column(String(16), default="sent", server_default="sent", index=True)
    provider_ref: Mapped[str | None] = mapped_column(String(256))
    error: Mapped[str | None] = mapped_column(Text)
