"""SQLAlchemy models. Every model module is imported here so Alembic and create_all see all tables."""

from app.db.models.catalog import Category, DomainTld, Panel, Product
from app.db.models.finance import (
    CardVerification,
    DiscountCode,
    DiscountUsage,
    Invoice,
    PaymentCard,
    WalletTransaction,
)
from app.db.models.license import BotLicenseActivation, BotLicensePlan, IssuedBotLicense
from app.db.models.managed import ManagedBot
from app.db.models.service import (
    DomainOrder,
    HostAccount,
    ResellerAccount,
    Service,
    VirtualOrder,
    VpnAccount,
    VpsRequest,
    VpsServer,
)
from app.db.models.support import AiChat, AiMessage, Broadcast, Ticket, TicketLink, TicketMessage
from app.db.models.system import EmojiReplacement, ForceJoinChannel, Setting, Tutorial
from app.db.models.user import Admin, User
from app.db.models.web import WebIdentity

__all__ = [
    "WebIdentity",
    "Admin",
    "AiChat",
    "AiMessage",
    "BotLicenseActivation",
    "CardVerification",
    "BotLicensePlan",
    "Broadcast",
    "Category",
    "DiscountCode",
    "DiscountUsage",
    "DomainOrder",
    "DomainTld",
    "EmojiReplacement",
    "ForceJoinChannel",
    "HostAccount",
    "Invoice",
    "IssuedBotLicense",
    "ManagedBot",
    "Panel",
    "PaymentCard",
    "Product",
    "ResellerAccount",
    "Service",
    "Setting",
    "Ticket",
    "TicketLink",
    "TicketMessage",
    "Tutorial",
    "User",
    "VirtualOrder",
    "VpnAccount",
    "VpsRequest",
    "VpsServer",
    "WalletTransaction",
]

import app.db.pricing  # noqa: E402,F401  (registers the dollar-price guard)
