"""Managed hosting: a customer's bot that the seller runs on the seller's own server.

Instead of installing the bot on their own server, a customer can have the seller host it: the seller's
host agent runs a separate, isolated container (its own bot token, admin id and database) and the seller
manages every hosted bot from the admin panel. One `ManagedBot` row is one hosted customer bot.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, bool_column


class ManagedBot(TimestampMixin, Base):
    """A customer bot hosted on the seller's server (one isolated container + database per row)."""

    __tablename__ = "managed_bots"

    id: Mapped[int] = mapped_column(primary_key=True)
    owner_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), index=True)
    service_id: Mapped[int | None] = mapped_column(ForeignKey("services.id", ondelete="SET NULL"), index=True)
    license_id: Mapped[int | None] = mapped_column(ForeignKey("issued_bot_licenses.id", ondelete="SET NULL"))

    slug: Mapped[str] = mapped_column(String(32), unique=True)  # container / compose project / db name base
    bot_id: Mapped[int | None] = mapped_column(BigInteger, index=True)  # telegram bot id (from the token)
    bot_username: Mapped[str | None] = mapped_column(String(64))
    token_enc: Mapped[str] = mapped_column(Text)  # Fernet-encrypted BOT_TOKEN
    admin_telegram_id: Mapped[int] = mapped_column(BigInteger)  # the customer's own admin id
    db_name: Mapped[str] = mapped_column(String(64))  # per-tenant postgres database
    env_enc: Mapped[str | None] = mapped_column(Text)  # Fernet-encrypted generated secrets (reused on restart)
    license_code: Mapped[str | None] = mapped_column(Text)  # the license this hosted bot runs under

    # lifecycle: what the agent reports vs. what we want it to be
    status: Mapped[str] = mapped_column(String(16), index=True, default="pending", server_default="pending")
    desired: Mapped[str] = mapped_column(String(16), default="running", server_default="running")
    last_error: Mapped[str | None] = mapped_column(Text)
    last_job_id: Mapped[str | None] = mapped_column(String(48))
    last_status_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # bot reported itself alive
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))  # hosting period end (0 days = None)

    site_enabled: Mapped[bool] = bool_column(False)  # also run the SpeedShop website for this bot
    # The tenant's own website: domain it asked for, and the certificate state the provider's agent
    # reported back ("" | pending | ok | internal | none | error). The website runs as a per-tenant
    # container behind the provider's shared reverse proxy, which gets a certificate per domain.
    site_domain: Mapped[str | None] = mapped_column(String(253))
    site_state: Mapped[str] = mapped_column(String(16), default="", server_default="")
    site_message: Mapped[str | None] = mapped_column(Text)
    site_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    suspended: Mapped[bool] = bool_column(False)  # seller paused it (kept, not running)
    note: Mapped[str | None] = mapped_column(Text)
    restarts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


# lifecycle states the agent reports
STATUS_PENDING = "pending"        # created, provision job queued
STATUS_PROVISIONING = "provisioning"
STATUS_RUNNING = "running"
STATUS_STOPPED = "stopped"
STATUS_ERROR = "error"
STATUS_REMOVING = "removing"
STATUS_REMOVED = "removed"

# desired states the seller sets
DESIRED_RUNNING = "running"
DESIRED_STOPPED = "stopped"
DESIRED_REMOVED = "removed"
