"""String enums stored in the database (as plain VARCHAR columns)."""

from __future__ import annotations

try:
    from enum import StrEnum
except ImportError:  # Python 3.10 compatibility (shared hosting)
    from enum import Enum

    class StrEnum(str, Enum):  # type: ignore[no-redef]
        def __str__(self) -> str:
            return str(self.value)


class ProductKind(StrEnum):
    VPN = "vpn"
    VPS = "vps"
    DOMAIN = "domain"
    RESELLER = "reseller"
    VIRTUAL = "virtual"
    BOTLICENSE = "botlicense"  # seller's bot: a license for the bot itself (app.services.botlicense)  # virtual services: Telegram Premium, AI subscriptions, ... (delivered by an admin)


class PanelType(StrEnum):
    MARZBAN = "marzban"
    XUI = "xui"  # 3x-ui (MHSanaei) and forks that keep its API
    PASARGUARD = "pasarguard"
    HMPANEL = "hmpanel"  # HMPanel: reseller/management layer on top of 3x-ui (username/password login only)
    NOVA = "nova"  # Nova-X Panel (github.com/NOVA-X-PANEL/NOVA-X-PANEL): 3x-ui v3 fork + OpenVPN plugin, config-sales only


class InvoiceKind(StrEnum):
    TOPUP = "topup"  # wallet charge
    PURCHASE = "purchase"  # product bought with wallet balance
    RENEWAL = "renewal"
    REFUND = "refund"
    ADMIN = "admin"  # manual balance change by an admin
    REFERRAL = "referral"  # commission for an invited user's purchase
    BOT_LICENSE = "bot_license"  # seller's bot: a bot license sold to a customer


class InvoiceStatus(StrEnum):
    PENDING = "pending"  # created, waiting for payment / receipt
    REVIEW = "review"  # card-to-card receipt uploaded, waiting for an admin
    PAID = "paid"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    EXPIRED = "expired"


class PaymentMethod(StrEnum):
    CARD = "card"
    ZARINPAL = "zarinpal"
    CUBEPAY = "cubepay"  # card-to-card with automatic confirmation (cubevps.ir)
    NOWPAYMENTS = "nowpayments"
    TG_WALLET = "tg_wallet"
    WALLET = "wallet"
    ADMIN = "admin"
    SYSTEM = "system"


class ServiceStatus(StrEnum):
    PENDING = "pending"  # paid, waiting for delivery (automatic or by an admin)
    ACTIVE = "active"
    EXPIRED = "expired"
    SUSPENDED = "suspended"
    CANCELLED = "cancelled"
    FAILED = "failed"  # automatic delivery failed; admins are notified


class DomainStatus(StrEnum):
    AWAITING_ADMIN = "awaiting_admin"  # paid; admin registers the domain
    AWAITING_NS = "awaiting_ns"  # registered; waiting for the user's nameservers
    NS_REVIEW = "ns_review"  # nameservers submitted; admin applies them
    ACTIVE = "active"
    REJECTED = "rejected"


class VpsAction(StrEnum):
    REBUILD = "rebuild"  # reinstall Ubuntu (admin sets a new password)
    RESTART = "restart"
    SHUTDOWN = "shutdown"
    START = "start"
    SETTINGS = "settings"  # change settings (e.g. hostname, rDNS, firewall) - free text
    PROBLEM = "problem"  # any other problem - free text (+ optional screenshot)


class RequestStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    REJECTED = "rejected"
    CANCELLED = "cancelled"  # withdrawn by the user while still pending


class TicketPriority(StrEnum):
    URGENT = "urgent"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class TicketStatus(StrEnum):
    OPEN = "open"  # waiting for support
    ANSWERED = "answered"  # support replied, waiting for the user
    CLOSED = "closed"


class Sender(StrEnum):
    USER = "user"
    ADMIN = "admin"
    AI = "ai"
    SYSTEM = "system"


class BroadcastStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    CANCELLED = "cancelled"
