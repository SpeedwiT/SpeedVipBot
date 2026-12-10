"""Things a user owns after buying: VPN accounts, VPS servers, domains, reseller accounts and virtual services.

Every purchase creates one `Service` row (shown in "سرویس‌های من") plus a kind-specific detail row.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, bool_column
from app.db.models.system import JSONType


class Service(TimestampMixin, Base):
    __tablename__ = "services"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)  # ProductKind
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(128))
    status: Mapped[str] = mapped_column(String(16), index=True)  # ServiceStatus
    price: Mapped[int] = mapped_column(default=0, server_default="0")  # what the user paid (Toman)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    # Expiry reminders already sent for the current period, as day thresholds (e.g. [3, 1], 0 = expired).
    # Cleared on renewal by app.services.expiry.reset_reminders().
    reminders_sent: Mapped[list[int]] = mapped_column(JSONType, default=list)
    notified_usage: Mapped[bool] = bool_column(False)  # VPN: low-traffic warning sent
    force_join_suspended: Mapped[bool] = bool_column(False)  # temporarily disabled while owner left sponsor channel(s)
    admin_note: Mapped[str | None] = mapped_column(Text)  # internal note shown to admins only

    vpn: Mapped[VpnAccount | None] = relationship(back_populates="service", uselist=False, lazy="selectin")
    vps: Mapped[VpsServer | None] = relationship(back_populates="service", uselist=False, lazy="selectin")
    host: Mapped[HostAccount | None] = relationship(back_populates="service", uselist=False, lazy="selectin")
    domain: Mapped[DomainOrder | None] = relationship(back_populates="service", uselist=False, lazy="selectin")
    reseller: Mapped[ResellerAccount | None] = relationship(
        back_populates="service", uselist=False, lazy="selectin"
    )
    virtual: Mapped[VirtualOrder | None] = relationship(back_populates="service", uselist=False, lazy="selectin")


class VpnAccount(TimestampMixin, Base):
    __tablename__ = "vpn_accounts"
    __table_args__ = (UniqueConstraint("panel_id", "username", name="uq_vpn_accounts_panel_username"),)

    service_id: Mapped[int] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"), primary_key=True)
    panel_id: Mapped[int | None] = mapped_column(ForeignKey("panels.id", ondelete="SET NULL"), index=True)
    username: Mapped[str] = mapped_column(String(64))
    data_limit_gb: Mapped[int] = mapped_column(default=0, server_default="0")  # 0 = unlimited
    days: Mapped[int] = mapped_column(default=0, server_default="0")  # 0 = unlimited
    user_limit: Mapped[int] = mapped_column(default=0, server_default="0")
    used_bytes: Mapped[int] = mapped_column(default=0, server_default="0")
    sub_url: Mapped[str | None] = mapped_column(Text)
    links: Mapped[list[str]] = mapped_column(JSONType, default=list)  # individual config links, if any
    panel_ref: Mapped[str | None] = mapped_column(String(128))  # panel-side id (e.g. 3x-ui client uuid)
    is_test: Mapped[bool] = bool_column(False)
    custom: Mapped[bool] = bool_column(False)  # bought with the custom size/days form
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    service: Mapped[Service] = relationship(back_populates="vpn")


class VpsServer(TimestampMixin, Base):
    __tablename__ = "vps_servers"

    service_id: Mapped[int] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"), primary_key=True)
    os_version: Mapped[str] = mapped_column(String(16))  # Ubuntu version: 22.04 / 24.04 / 26.04
    ip_address: Mapped[str | None] = mapped_column(String(64))
    ssh_port: Mapped[int] = mapped_column(default=22, server_default="22")
    username: Mapped[str] = mapped_column(String(64), default="root", server_default="root")
    password_enc: Mapped[str | None] = mapped_column(Text)  # Fernet-encrypted
    specs: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    admin_note: Mapped[str | None] = mapped_column(Text)

    service: Mapped[Service] = relationship(back_populates="vps")


class VpsRequest(TimestampMixin, Base):
    """A request a user sends about a server (rebuild, reboot, power, settings change, problem report).

    Admins review it, can move it to "in progress", reply, and finish or reject it; the user is
    notified at every step and sees the history under the server's management menu.
    """

    __tablename__ = "vps_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(16))  # VpsAction
    os_version: Mapped[str | None] = mapped_column(String(16))  # for rebuild
    details: Mapped[str | None] = mapped_column(Text)  # the user's description (settings change / problem)
    file_id: Mapped[str | None] = mapped_column(String(256))  # optional screenshot from the user
    status: Mapped[str] = mapped_column(String(16), index=True)  # RequestStatus
    admin_note: Mapped[str | None] = mapped_column(Text)  # admin's reply / reason, shown to the user
    handled_by: Mapped[int | None]
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class HostAccount(TimestampMixin, Base):
    """Web-hosting account delivered by an admin (cPanel / DirectAdmin / Plesk).

    Stored separately from VpsServer so the host panel never shows SSH fields.
    """

    __tablename__ = "host_accounts"

    service_id: Mapped[int] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"), primary_key=True)
    panel_url: Mapped[str | None] = mapped_column(String(256))   # e.g. https://cp.example.com:2083
    username: Mapped[str | None] = mapped_column(String(128))
    password_enc: Mapped[str | None] = mapped_column(Text)        # Fernet-encrypted
    domain: Mapped[str | None] = mapped_column(String(253))       # primary domain on this account
    specs: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)   # location/plan snapshot
    admin_note: Mapped[str | None] = mapped_column(Text)          # shown to user on the panel

    service: Mapped[Service] = relationship(back_populates="host")


class DomainOrder(TimestampMixin, Base):
    __tablename__ = "domain_orders"

    service_id: Mapped[int] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"), primary_key=True)
    domain: Mapped[str] = mapped_column(String(253), index=True)
    years: Mapped[int] = mapped_column(default=1, server_default="1")
    status: Mapped[str] = mapped_column(String(16), index=True)  # DomainStatus
    nameservers: Mapped[list[str]] = mapped_column(JSONType, default=list)  # applied
    requested_nameservers: Mapped[list[str]] = mapped_column(JSONType, default=list)  # waiting for review
    admin_note: Mapped[str | None] = mapped_column(Text)

    service: Mapped[Service] = relationship(back_populates="domain")


class ResellerAccount(TimestampMixin, Base):
    """Reseller panel access, delivered manually by an admin."""

    __tablename__ = "reseller_accounts"

    service_id: Mapped[int] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"), primary_key=True)
    # Automatic delivery: the admin account is created on this panel through its API. When that is not
    # possible (no panel / panel without admin API / API error) an admin delivers manually.
    panel_id: Mapped[int | None] = mapped_column(ForeignKey("panels.id", ondelete="SET NULL"), index=True)
    auto: Mapped[bool] = bool_column(False)  # delivered automatically
    panel_url: Mapped[str | None] = mapped_column(String(256))
    username: Mapped[str | None] = mapped_column(String(128))
    password_enc: Mapped[str | None] = mapped_column(Text)  # Fernet-encrypted
    notes: Mapped[str | None] = mapped_column(Text)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_by: Mapped[int | None]

    service: Mapped[Service] = relationship(back_populates="reseller")


class VirtualOrder(TimestampMixin, Base):
    """A virtual service order (Telegram Premium, AI subscriptions, ...), delivered by an admin."""

    __tablename__ = "virtual_orders"

    service_id: Mapped[int] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"), primary_key=True)
    customer_input: Mapped[str | None] = mapped_column(Text)  # what the product asked for (e.g. @username, email)
    delivery_text: Mapped[str | None] = mapped_column(Text)  # what the admin delivered (account info, note)
    # Optional Telegram file the admin attached with the delivery text (screenshot, PDF, archive).
    # `delivery_file_type` is "photo" or "document" so the sender picks the right API.
    delivery_file_id: Mapped[str | None] = mapped_column(String(256))
    delivery_file_type: Mapped[str | None] = mapped_column(String(16))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_by: Mapped[int | None]
    reject_reason: Mapped[str | None] = mapped_column(Text)
    # Virtual numbers: the buyer asks for the login code, an admin sends it (history kept here).
    code_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    login_codes: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)

    service: Mapped[Service] = relationship(back_populates="virtual")
