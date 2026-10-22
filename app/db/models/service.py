"""Things a user owns after buying: VPN accounts, VPS servers, domains and reseller accounts.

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
    notified_expiry: Mapped[bool] = bool_column(False)
    notified_usage: Mapped[bool] = bool_column(False)

    vpn: Mapped[VpnAccount | None] = relationship(back_populates="service", uselist=False, lazy="selectin")
    vps: Mapped[VpsServer | None] = relationship(back_populates="service", uselist=False, lazy="selectin")
    domain: Mapped[DomainOrder | None] = relationship(back_populates="service", uselist=False, lazy="selectin")
    reseller: Mapped[ResellerAccount | None] = relationship(
        back_populates="service", uselist=False, lazy="selectin"
    )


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
    """Rebuild / shutdown / restart request a user sends; an admin carries it out."""

    __tablename__ = "vps_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(16))  # VpsAction
    os_version: Mapped[str | None] = mapped_column(String(16))  # for rebuild
    status: Mapped[str] = mapped_column(String(16), index=True)  # RequestStatus
    admin_note: Mapped[str | None] = mapped_column(Text)
    handled_by: Mapped[int | None]
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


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
    panel_url: Mapped[str | None] = mapped_column(String(256))
    username: Mapped[str | None] = mapped_column(String(128))
    password_enc: Mapped[str | None] = mapped_column(Text)  # Fernet-encrypted
    notes: Mapped[str | None] = mapped_column(Text)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_by: Mapped[int | None]

    service: Mapped[Service] = relationship(back_populates="reseller")
