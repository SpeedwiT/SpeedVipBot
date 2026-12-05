"""kara tables: the KARA mobile SuperApp (identities, classifieds, stay bookings, notifications)

Revision ID: b7e9c2d4f1a3
Revises: a1b2c3d4e5f6
Create Date: 2026-12-04
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b7e9c2d4f1a3"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None

TABLES = (
    "mobile_identities",
    "otp_codes",
    "push_tokens",
    "classifieds",
    "classified_photos",
    "classified_favorites",
    "stay_listings",
    "stay_photos",
    "stay_bookings",
    "kara_notifications",
    "admin_sessions",
    "admin_login_attempts",
    "audit_logs",
    "sms_messages",
)

JSON_ = sa.JSON().with_variant(sa.dialects.postgresql.JSONB(), "postgresql")


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing = set(inspector.get_table_names())

    if "mobile_identities" not in existing:
        op.create_table(
            "mobile_identities",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("phone", sa.String(20), nullable=False),
            sa.Column("user_id", sa.BigInteger(), nullable=False),
            sa.Column("provider", sa.String(16), server_default="phone", nullable=False),
            sa.Column("subject", sa.String(256), nullable=True),
            sa.Column("email", sa.String(256), nullable=True),
            sa.Column("display_name", sa.String(256), nullable=True),
            sa.Column("avatar_url", sa.String(512), nullable=True),
            sa.Column("device_id", sa.String(128), nullable=True),
            sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("is_blocked", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
            *_timestamps(),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("phone", name="uq_mobile_identities_phone"),
        )
        op.create_index("ix_mobile_identities_phone", "mobile_identities", ["phone"])
        op.create_index("ix_mobile_identities_user_id", "mobile_identities", ["user_id"])
        op.create_index("ix_mobile_identities_email", "mobile_identities", ["email"])

    if "otp_codes" not in existing:
        op.create_table(
            "otp_codes",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("phone", sa.String(20), nullable=False),
            sa.Column("code_hash", sa.String(128), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
            sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("provider", sa.String(16), server_default="sms", nullable=False),
            sa.Column("request_ip", sa.String(64), nullable=True),
            *_timestamps(),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_otp_codes_phone", "otp_codes", ["phone"])
        op.create_index("ix_otp_codes_expires_at", "otp_codes", ["expires_at"])
        op.create_index("ix_otp_codes_phone_created", "otp_codes", ["phone", "created_at"])

    if "push_tokens" not in existing:
        op.create_table(
            "push_tokens",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("user_id", sa.BigInteger(), nullable=False),
            sa.Column("token", sa.String(256), nullable=False),
            sa.Column("platform", sa.String(16), server_default="android", nullable=False),
            sa.Column("device_name", sa.String(128), nullable=True),
            sa.Column("is_active", sa.Boolean(), server_default=sa.text("TRUE"), nullable=False),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
            *_timestamps(),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("token", name="uq_push_tokens_token"),
        )
        op.create_index("ix_push_tokens_user_id", "push_tokens", ["user_id"])
        op.create_index("ix_push_tokens_token", "push_tokens", ["token"])

    if "classifieds" not in existing:
        op.create_table(
            "classifieds",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("user_id", sa.BigInteger(), nullable=False),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("description", sa.Text(), server_default="", nullable=False),
            sa.Column("category", sa.String(32), nullable=False),
            sa.Column("price", sa.BigInteger(), server_default="0", nullable=False),
            sa.Column("city", sa.String(64), nullable=True),
            sa.Column("neighborhood", sa.String(96), nullable=True),
            sa.Column("specs", JSON_, server_default="{}", nullable=False),
            sa.Column("contact_phone", sa.String(20), nullable=True),
            sa.Column("status", sa.String(16), server_default="pending", nullable=False),
            sa.Column("is_featured", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
            sa.Column("is_vip", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
            sa.Column("views", sa.Integer(), server_default="0", nullable=False),
            sa.Column("reject_reason", sa.Text(), nullable=True),
            sa.Column("reviewed_by", sa.BigInteger(), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            *_timestamps(),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_classifieds_user_id", "classifieds", ["user_id"])
        op.create_index("ix_classifieds_category", "classifieds", ["category"])
        op.create_index("ix_classifieds_status", "classifieds", ["status"])
        op.create_index("ix_classifieds_city", "classifieds", ["city"])
        op.create_index("ix_classifieds_category_status", "classifieds", ["category", "status"])
        op.create_index("ix_classifieds_city_neighborhood", "classifieds", ["city", "neighborhood"])

    if "classified_photos" not in existing:
        op.create_table(
            "classified_photos",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("classified_id", sa.BigInteger(), nullable=False),
            sa.Column("url", sa.String(512), nullable=False),
            sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
            sa.Column("width", sa.Integer(), nullable=True),
            sa.Column("height", sa.Integer(), nullable=True),
            *_timestamps(),
            sa.ForeignKeyConstraint(["classified_id"], ["classifieds.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_classified_photos_classified_id", "classified_photos", ["classified_id"])
        op.create_index("ix_classified_photos_ad_sort", "classified_photos", ["classified_id", "sort_order"])

    if "classified_favorites" not in existing:
        op.create_table(
            "classified_favorites",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("classified_id", sa.BigInteger(), nullable=False),
            sa.Column("user_id", sa.BigInteger(), nullable=False),
            *_timestamps(),
            sa.ForeignKeyConstraint(["classified_id"], ["classifieds.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("classified_id", "user_id", name="uq_classified_favorites"),
        )
        op.create_index("ix_classified_favorites_classified_id", "classified_favorites", ["classified_id"])
        op.create_index("ix_classified_favorites_user_id", "classified_favorites", ["user_id"])

    if "stay_listings" not in existing:
        op.create_table(
            "stay_listings",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("kind", sa.String(32), server_default="hotel", nullable=False),
            sa.Column("city", sa.String(64), nullable=False),
            sa.Column("address", sa.String(256), nullable=True),
            sa.Column("neighborhood", sa.String(96), nullable=True),
            sa.Column("description", sa.Text(), server_default="", nullable=False),
            sa.Column("stars", sa.Integer(), server_default="0", nullable=False),
            sa.Column("rating", sa.Float(), server_default="0", nullable=False),
            sa.Column("price_per_night", sa.BigInteger(), server_default="0", nullable=False),
            sa.Column("old_price", sa.BigInteger(), nullable=True),
            sa.Column("discount_percent", sa.Integer(), server_default="0", nullable=False),
            sa.Column("max_guests", sa.Integer(), server_default="2", nullable=False),
            sa.Column("amenities", JSON_, server_default="[]", nullable=False),
            sa.Column("specs", JSON_, server_default="{}", nullable=False),
            sa.Column("rooms", JSON_, server_default="[]", nullable=False),
            sa.Column("reviews", JSON_, server_default="[]", nullable=False),
            sa.Column("status", sa.String(16), server_default="active", nullable=False),
            sa.Column("is_featured", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
            *_timestamps(),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_stay_listings_kind", "stay_listings", ["kind"])
        op.create_index("ix_stay_listings_city", "stay_listings", ["city"])
        op.create_index("ix_stay_listings_status", "stay_listings", ["status"])
        op.create_index("ix_stay_listings_city_status", "stay_listings", ["city", "status"])

    if "stay_photos" not in existing:
        op.create_table(
            "stay_photos",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("listing_id", sa.BigInteger(), nullable=False),
            sa.Column("url", sa.String(512), nullable=False),
            sa.Column("sort_order", sa.Integer(), server_default="0", nullable=False),
            *_timestamps(),
            sa.ForeignKeyConstraint(["listing_id"], ["stay_listings.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_stay_photos_listing_id", "stay_photos", ["listing_id"])
        op.create_index("ix_stay_photos_listing_sort", "stay_photos", ["listing_id", "sort_order"])

    if "stay_bookings" not in existing:
        op.create_table(
            "stay_bookings",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("code", sa.String(24), nullable=False),
            sa.Column("user_id", sa.BigInteger(), nullable=False),
            sa.Column("listing_id", sa.BigInteger(), nullable=False),
            sa.Column("guest_name", sa.String(128), nullable=False),
            sa.Column("guest_phone", sa.String(20), nullable=True),
            sa.Column("room_name", sa.String(96), nullable=True),
            sa.Column("check_in", sa.Date(), nullable=False),
            sa.Column("check_out", sa.Date(), nullable=False),
            sa.Column("nights", sa.Integer(), server_default="1", nullable=False),
            sa.Column("guests", sa.Integer(), server_default="1", nullable=False),
            sa.Column("price_per_night", sa.BigInteger(), server_default="0", nullable=False),
            sa.Column("taxes", sa.BigInteger(), server_default="0", nullable=False),
            sa.Column("service_fee", sa.BigInteger(), server_default="0", nullable=False),
            sa.Column("total", sa.BigInteger(), server_default="0", nullable=False),
            sa.Column("status", sa.String(16), server_default="pending", nullable=False),
            sa.Column("invoice_id", sa.BigInteger(), nullable=True),
            sa.Column("admin_note", sa.Text(), nullable=True),
            *_timestamps(),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["listing_id"], ["stay_listings.id"], ondelete="CASCADE"),
            sa.ForeignKeyConstraint(["invoice_id"], ["invoices.id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("code", name="uq_stay_bookings_code"),
        )
        op.create_index("ix_stay_bookings_code", "stay_bookings", ["code"])
        op.create_index("ix_stay_bookings_user_id", "stay_bookings", ["user_id"])
        op.create_index("ix_stay_bookings_listing_id", "stay_bookings", ["listing_id"])
        op.create_index("ix_stay_bookings_user_start", "stay_bookings", ["user_id", "check_in"])

    if "kara_notifications" not in existing:
        op.create_table(
            "kara_notifications",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("user_id", sa.BigInteger(), nullable=True),
            sa.Column("event", sa.String(48), nullable=False),
            sa.Column("title", sa.String(160), nullable=False),
            sa.Column("body", sa.Text(), server_default="", nullable=False),
            sa.Column("channel", sa.String(16), server_default="push", nullable=False),
            sa.Column("phone", sa.String(20), nullable=True),
            sa.Column("status", sa.String(16), server_default="queued", nullable=False),
            sa.Column("provider_ref", sa.String(256), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
            *_timestamps(),
            sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_kara_notifications_user_id", "kara_notifications", ["user_id"])
        op.create_index("ix_kara_notifications_event", "kara_notifications", ["event"])
        op.create_index("ix_kara_notifications_user_created", "kara_notifications", ["user_id", "created_at"])

    if "admin_sessions" not in existing:
        op.create_table(
            "admin_sessions",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("token", sa.String(128), nullable=False),
            sa.Column("admin_id", sa.BigInteger(), nullable=False),
            sa.Column("device_id", sa.String(128), nullable=True),
            sa.Column("ip", sa.String(64), nullable=True),
            sa.Column("user_agent", sa.String(256), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True),
            *_timestamps(),
            sa.ForeignKeyConstraint(["admin_id"], ["admins.user_id"], ondelete="CASCADE"),
            sa.PrimaryKeyConstraint("id"),
            sa.UniqueConstraint("token", name="uq_admin_sessions_token"),
        )
        op.create_index("ix_admin_sessions_token", "admin_sessions", ["token"])
        op.create_index("ix_admin_sessions_admin_id", "admin_sessions", ["admin_id"])
        op.create_index("ix_admin_sessions_expires_at", "admin_sessions", ["expires_at"])
        op.create_index("ix_admin_sessions_token_expires", "admin_sessions", ["token", "expires_at"])

    if "admin_login_attempts" not in existing:
        op.create_table(
            "admin_login_attempts",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("username", sa.String(64), nullable=False),
            sa.Column("ip", sa.String(64), nullable=True),
            sa.Column("success", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
            sa.Column("reason", sa.String(128), nullable=True),
            *_timestamps(),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_admin_login_attempts_username", "admin_login_attempts", ["username"])
        op.create_index("ix_admin_login_attempts_username_at", "admin_login_attempts", ["username", "created_at"])

    if "audit_logs" not in existing:
        op.create_table(
            "audit_logs",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("admin_id", sa.BigInteger(), nullable=True),
            sa.Column("action", sa.String(64), nullable=False),
            sa.Column("target_type", sa.String(32), nullable=True),
            sa.Column("target_id", sa.String(64), nullable=True),
            sa.Column("detail", sa.Text(), nullable=True),
            sa.Column("ip", sa.String(64), nullable=True),
            *_timestamps(),
            sa.ForeignKeyConstraint(["admin_id"], ["admins.user_id"], ondelete="SET NULL"),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_audit_logs_admin_id", "audit_logs", ["admin_id"])
        op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
        op.create_index("ix_audit_logs_admin_created", "audit_logs", ["admin_id", "created_at"])

    if "sms_messages" not in existing:
        op.create_table(
            "sms_messages",
            sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
            sa.Column("phone", sa.String(20), nullable=False),
            sa.Column("body", sa.Text(), nullable=False),
            sa.Column("event", sa.String(48), nullable=True),
            sa.Column("provider", sa.String(32), server_default="sms.ir", nullable=False),
            sa.Column("status", sa.String(16), server_default="sent", nullable=False),
            sa.Column("provider_ref", sa.String(256), nullable=True),
            sa.Column("error", sa.Text(), nullable=True),
            *_timestamps(),
            sa.PrimaryKeyConstraint("id"),
        )
        op.create_index("ix_sms_messages_phone", "sms_messages", ["phone"])
        op.create_index("ix_sms_messages_status", "sms_messages", ["status"])
        op.create_index("ix_sms_messages_phone_created", "sms_messages", ["phone", "created_at"])


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing = set(inspector.get_table_names())
    for name in reversed(TABLES):
        if name in existing:
            op.drop_table(name)
