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
from app.db.models.kara import (
    AdminLoginAttempt,
    AdminSession,
    AuditLog,
    Classified,
    ClassifiedFavorite,
    ClassifiedPhoto,
    KaraNotification,
    MobileIdentity,
    OtpCode,
    PushToken,
    SmsMessage,
    StayBooking,
    StayListing,
    StayPhoto,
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
from app.db.models.system import EmojiReplacement, ForceJoinChannel, KvEntry, Setting, Tutorial
from app.db.models.user import Admin, User
from app.db.models.web import WebIdentity

__all__ = [
    "WebIdentity",
    "Admin",
    "AdminLoginAttempt",
    "AdminSession",
    "AuditLog",
    "AiChat",
    "AiMessage",
    "BotLicenseActivation",
    "CardVerification",
    "BotLicensePlan",
    "Broadcast",
    "Category",
    "Classified",
    "ClassifiedFavorite",
    "ClassifiedPhoto",
    "DiscountCode",
    "DiscountUsage",
    "DomainOrder",
    "DomainTld",
    "EmojiReplacement",
    "ForceJoinChannel",
    "HostAccount",
    "Invoice",
    "IssuedBotLicense",
    "KaraNotification",
    "KvEntry",
    "ManagedBot",
    "MobileIdentity",
    "OtpCode",
    "Panel",
    "PaymentCard",
    "Product",
    "PushToken",
    "ResellerAccount",
    "Service",
    "Setting",
    "SmsMessage",
    "StayBooking",
    "StayListing",
    "StayPhoto",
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
