"""What the shop sells: VPN panels, categories, products and domain TLD prices."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy import ForeignKey, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, bool_column
from app.db.models.system import JSONType


class Panel(TimestampMixin, Base):
    """A VPN management panel the bot creates users on (Marzban, 3x-ui, Pasarguard)."""

    __tablename__ = "panels"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    type: Mapped[str] = mapped_column(String(16))  # PanelType
    base_url: Mapped[str] = mapped_column(String(256))  # e.g. https://panel.example.com:8000
    username: Mapped[str] = mapped_column(String(128))
    password_enc: Mapped[str] = mapped_column(Text)  # Fernet-encrypted (app.core.security)
    api_token_enc: Mapped[str | None] = mapped_column(Text)  # optional, Fernet-encrypted
    sub_url: Mapped[str | None] = mapped_column(String(256))  # public subscription base URL
    # Panel-specific options, e.g. {"inbound_ids": [1, 2]} for 3x-ui or
    # {"inbounds": {"vless": ["VLESS TCP REALITY"]}} for Marzban / Pasarguard.
    options: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    is_active: Mapped[bool] = bool_column(True)


class Category(TimestampMixin, Base):
    """A group of products of one kind (e.g. VPN: "ویژه تانل", "اقتصادی", "گیمینگ")."""

    __tablename__ = "categories"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)  # ProductKind
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    icon: Mapped[str | None] = mapped_column(String(16))  # emoji shown on the button
    panel_id: Mapped[int | None] = mapped_column(ForeignKey("panels.id", ondelete="SET NULL"))  # VPN only
    test_enabled: Mapped[bool] = bool_column(False)  # VPN: offer test accounts in this category
    # VPN/Nova: which protocols the test account may be issued on (subset of xray/openvpn/wireguard).
    # Empty list = all protocols the panel supports (backward-compatible default).
    test_modes: Mapped[list[str]] = mapped_column(JSONType, default=list)
    is_featured: Mapped[bool] = bool_column(False)  # shown as its own button on the main menu
    sort_order: Mapped[int] = mapped_column(default=0, server_default="0")
    is_active: Mapped[bool] = bool_column(True)


class Product(TimestampMixin, Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), index=True)  # ProductKind
    category_id: Mapped[int | None] = mapped_column(ForeignKey("categories.id", ondelete="SET NULL"), index=True)
    title: Mapped[str] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(Text, default="", server_default="")
    price: Mapped[int]  # Toman (follows price_usd and the dollar rate when price_usd is set)
    price_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    # VPN
    data_gb: Mapped[int] = mapped_column(default=0, server_default="0")  # 0 = unlimited
    days: Mapped[int] = mapped_column(default=0, server_default="0")  # 0 = unlimited
    user_limit: Mapped[int] = mapped_column(default=0, server_default="0")  # devices; 0 = unlimited
    panel_id: Mapped[int | None] = mapped_column(ForeignKey("panels.id", ondelete="SET NULL"))  # overrides category
    # VPS / reseller: free-form specs shown to the user, e.g. {"cpu": "2 vCPU", "ram": "4 GB", ...}
    specs: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    stock: Mapped[int | None]  # None = unlimited
    sort_order: Mapped[int] = mapped_column(default=0, server_default="0")
    is_active: Mapped[bool] = bool_column(True)


class DomainTld(TimestampMixin, Base):
    __tablename__ = "domain_tlds"

    id: Mapped[int] = mapped_column(primary_key=True)
    tld: Mapped[str] = mapped_column(String(32), unique=True)  # without the dot, e.g. "com", "ir"
    register_price: Mapped[int]  # Toman per year (follows the USD price + rate when *_usd is set)
    renew_price: Mapped[int]
    register_price_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    renew_price_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    is_active: Mapped[bool] = bool_column(True)
