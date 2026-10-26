"""Domain orders: input normalisation (IDN -> punycode), TLD matching, duplicate guard, WHOIS cache and
every state transition of a `DomainOrder` (purchase, admin approval/rejection with refund, nameserver
requests, manual status/NS changes, renewal).

All transitions lock the service and order rows (`SELECT ... FOR UPDATE`) and check the current state
first, so double clicks and two admins clicking at once can never apply an action twice. They flush
but do not commit; the caller commits.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import DomainStatus, InvoiceKind, InvoiceStatus, ProductKind, ServiceStatus
from app.db.models import DomainOrder, DomainTld, Invoice, Service, User
from app.services import purchase, whois
from app.services.expiry import reset_reminders
from app.services.purchase import CheckoutResult
from app.texts import common
from app.texts import domain as texts
from app.utils.jalali import jdate, jdatetime_str
from app.utils.text import esc, fit, money

logger = logging.getLogger(__name__)

YEARS_OPTIONS = (1, 2, 3)
DAYS_PER_YEAR = 365
MIN_NAMESERVERS = 2
MAX_NAMESERVERS = 4
# An expired domain still blocks new orders for this long (registries keep it in grace/redemption).
EXPIRED_HOLD_DAYS = 60
# Users can renew an expired domain from the bot during this many days after expiry.
RENEW_GRACE_DAYS = 30
NOTE_MAX = 500
MAX_PRICE = 1_000_000_000
WHOIS_SEARCH_TTL = 300  # seconds a search result is cached
WHOIS_LIVE_TTL = 30  # owner/admin checks: short cache only against button spamming

# Statuses an order can be moved to by an admin, in display order.
STATUS_ORDER = (
    DomainStatus.AWAITING_ADMIN,
    DomainStatus.AWAITING_NS,
    DomainStatus.NS_REVIEW,
    DomainStatus.ACTIVE,
    DomainStatus.REJECTED,
)

_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_SCHEME_RE = re.compile(r"^[a-z][a-z0-9+.-]*://", re.IGNORECASE)
_DOTS = str.maketrans({"。": ".", "．": ".", "｡": "."})


class DomainInputError(ValueError):
    """reason: empty | invalid | too_long | no_tld | idna | ip | subdomain | unsupported"""

    def __init__(self, reason: str, **info: str) -> None:
        super().__init__(reason)
        self.reason = reason
        self.info = info


class DomainStateError(Exception):
    """The action is not possible in the current state.

    reason: not_found | owner | handled | state | duplicate | tld | years | same | no_request | changed |
    too_late | no_price
    """

    def __init__(self, reason: str, service: Service | None = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.service = service


# ---------------------------------------------------------------------------------------- names


def to_ascii(value: str) -> str:
    """IDN -> punycode ('دامنه.ir' -> 'xn--mgbp1eef.ir'); ASCII is just lower-cased."""
    if value.isascii():
        return value.lower()
    try:
        import idna  # IDNA 2008 + UTS 46 (allows the Persian ZWNJ); a dependency of aiohttp/yarl
    except ImportError:  # pragma: no cover - fallback to the standard library (IDNA 2003)
        try:
            return value.encode("idna").decode("ascii").lower()
        except UnicodeError as exc:
            raise DomainInputError("idna") from exc
    try:
        return idna.encode(value, uts46=True).decode("ascii").lower()
    except (idna.IDNAError, UnicodeError) as exc:
        raise DomainInputError("idna") from exc


def to_unicode(value: str) -> str:
    """Punycode -> readable form for display; unchanged if it is not an IDN or cannot be decoded."""
    if "xn--" not in value:
        return value
    try:
        import idna

        return idna.decode(value)
    except Exception:  # noqa: BLE001 - display only
        try:
            return value.encode("ascii").decode("idna")
        except Exception:  # noqa: BLE001
            return value


def _check_labels(labels: list[str]) -> None:
    for label in labels:
        if not label:
            raise DomainInputError("invalid")
        if len(label) > 63:
            raise DomainInputError("too_long")
        if not _LABEL_RE.match(label):
            raise DomainInputError("invalid")
        if label[2:4] == "--" and not label.startswith("xn--"):
            raise DomainInputError("invalid")


def _valid_tld_label(label: str) -> bool:
    return (label.isalpha() and len(label) >= 2) or label.startswith("xn--")


def _strip_url(value: str) -> str:
    value = _SCHEME_RE.sub("", value.strip())
    value = re.split(r"[/?#\\]", value, maxsplit=1)[0]
    if "@" in value:
        value = value.rsplit("@", 1)[1]
    host, sep, port = value.rpartition(":")
    if sep and port.isdigit():
        value = host
    return value.translate(_DOTS).strip().rstrip(".")


def normalize_domain(raw: str | None) -> str:
    """User input ('https://www.Example.com/', 'دامنه.ir', 'example.com.') -> ASCII domain name."""
    value = _strip_url(raw or "")
    if not value:
        raise DomainInputError("empty")
    value = value.lower()
    if value.startswith("www."):
        value = value[4:]
    if any(ch.isspace() for ch in value):
        raise DomainInputError("invalid")
    ascii_value = to_ascii(value)
    labels = ascii_value.split(".")
    if len(labels) < 2:
        raise DomainInputError("no_tld")
    _check_labels(labels)
    if len(ascii_value) > 253:
        raise DomainInputError("too_long")
    if not _valid_tld_label(labels[-1]):
        raise DomainInputError("invalid")
    return ascii_value


def normalize_tld(raw: str | None) -> str:
    """Admin input ('.COM', 'co.ir', '.ایران') -> stored TLD without the leading dot."""
    value = (raw or "").strip().lower().lstrip("*").strip().strip(".").translate(_DOTS)
    if not value:
        raise DomainInputError("empty")
    if any(ch.isspace() for ch in value):
        raise DomainInputError("invalid")
    ascii_value = to_ascii(value)
    labels = ascii_value.split(".")
    if len(labels) > 3:
        raise DomainInputError("invalid")
    _check_labels(labels)
    if not _valid_tld_label(labels[-1]):
        raise DomainInputError("invalid")
    if len(ascii_value) > 32:
        raise DomainInputError("too_long")
    return ascii_value


def normalize_hostname(raw: str | None) -> str:
    """A nameserver host name ('NS1.Example.com.') -> 'ns1.example.com'. IP addresses are refused."""
    value = _strip_url(raw or "")
    if not value:
        raise DomainInputError("empty")
    value = value.lower()
    if re.fullmatch(r"[\d.]+", value) or ":" in value:
        raise DomainInputError("ip")
    if any(ch.isspace() for ch in value):
        raise DomainInputError("invalid")
    ascii_value = to_ascii(value)
    labels = ascii_value.split(".")
    if len(labels) < 2 or len(ascii_value) > 253:
        raise DomainInputError("invalid")
    _check_labels(labels)
    if not _valid_tld_label(labels[-1]):
        raise DomainInputError("invalid")
    return ascii_value


def validate_nameservers(values: list[str]) -> list[str]:
    hosts: list[str] = []
    for value in values:
        host = normalize_hostname(value)
        if host in hosts:
            raise DomainInputError("duplicate")
        hosts.append(host)
    if not MIN_NAMESERVERS <= len(hosts) <= MAX_NAMESERVERS:
        raise DomainInputError("count")
    return hosts


# ---------------------------------------------------------------------------------------- TLDs


async def active_tlds(session: AsyncSession) -> list[DomainTld]:
    return list(
        (
            await session.execute(
                select(DomainTld).where(DomainTld.is_active.is_(True)).order_by(DomainTld.register_price, DomainTld.tld)
            )
        ).scalars()
    )


def match_tld(tlds: list[DomainTld], domain: str) -> DomainTld:
    """The longest TLD the domain ends with; the rest must be a single label (no subdomains)."""
    for tld in sorted(tlds, key=lambda t: len(t.tld), reverse=True):
        if domain.endswith("." + tld.tld):
            name = domain[: -len(tld.tld) - 1]
            if not name:
                break
            if "." in name:
                raise DomainInputError("subdomain")
            return tld
    raise DomainInputError("unsupported", tld=to_unicode(domain.split(".", 1)[1] if "." in domain else domain))


async def find_tld(session: AsyncSession, domain: str, *, active_only: bool = True) -> DomainTld | None:
    query = select(DomainTld)
    if active_only:
        query = query.where(DomainTld.is_active.is_(True))
    tlds = list((await session.execute(query)).scalars())
    try:
        return match_tld(tlds, domain)
    except DomainInputError:
        return None


def tld_of(domain: str, tlds: list[DomainTld]) -> str:
    for tld in sorted(tlds, key=lambda t: len(t.tld), reverse=True):
        if domain.endswith("." + tld.tld):
            return tld.tld
    return domain.rsplit(".", 1)[-1]


# ---------------------------------------------------------------------------------------- lookups


def _blocking_clause(now: datetime):
    hold_since = now - timedelta(days=EXPIRED_HOLD_DAYS)
    return and_(
        DomainOrder.status != DomainStatus.REJECTED.value,
        or_(
            Service.status.in_(
                [ServiceStatus.PENDING.value, ServiceStatus.ACTIVE.value, ServiceStatus.SUSPENDED.value]
            ),
            and_(
                Service.status == ServiceStatus.EXPIRED.value,
                or_(Service.expires_at.is_(None), Service.expires_at > hold_since),
            ),
        ),
    )


async def active_order(session: AsyncSession, domain: str, now: datetime | None = None) -> Service | None:
    """A service that still holds this domain (pending, active or recently expired), if any."""
    now = now or datetime.now(timezone.utc)
    return (
        await session.execute(
            select(Service)
            .join(DomainOrder, DomainOrder.service_id == Service.id)
            .where(DomainOrder.domain == domain, _blocking_clause(now))
            .order_by(Service.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def lock_domain_name(session: AsyncSession, domain: str) -> None:
    """Serialise concurrent orders of the same domain until the transaction ends."""
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"vipbot:domain:{domain}"})


async def get_domain(session: AsyncSession, service_id: int) -> tuple[Service, DomainOrder] | None:
    service = await session.get(Service, service_id)
    if service is None or service.kind != ProductKind.DOMAIN.value:
        return None
    order = await session.get(DomainOrder, service_id)
    if order is None:
        return None
    return service, order


async def lock_domain(session: AsyncSession, service_id: int) -> tuple[Service, DomainOrder]:
    """Lock the service and its order (always in this order, so transitions never deadlock)."""
    service = (
        await session.execute(
            select(Service)
            .where(Service.id == service_id, Service.kind == ProductKind.DOMAIN.value)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if service is None:
        raise DomainStateError("not_found")
    order = (
        await session.execute(
            select(DomainOrder)
            .where(DomainOrder.service_id == service_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if order is None:
        raise DomainStateError("not_found")
    return service, order


async def purchase_invoice(session: AsyncSession, service: Service) -> Invoice | None:
    return (
        await session.execute(
            select(Invoice)
            .where(
                Invoice.service_id == service.id,
                Invoice.kind == InvoiceKind.PURCHASE.value,
                Invoice.status == InvoiceStatus.PAID.value,
                Invoice.user_id == service.user_id,
            )
            .order_by(Invoice.id)
            .limit(1)
        )
    ).scalar_one_or_none()


async def admin_counts(session: AsyncSession) -> dict[str, int]:
    rows = (
        await session.execute(
            select(
                func.count().filter(
                    DomainOrder.status == DomainStatus.AWAITING_ADMIN.value,
                    Service.status == ServiceStatus.PENDING.value,
                ),
                func.count().filter(
                    DomainOrder.status == DomainStatus.NS_REVIEW.value, Service.status == ServiceStatus.ACTIVE.value
                ),
                func.count().filter(Service.status == ServiceStatus.ACTIVE.value),
                func.count(),
            ).select_from(DomainOrder).join(Service, Service.id == DomainOrder.service_id)
        )
    ).one()
    tlds = (
        await session.execute(select(func.count(), func.count().filter(DomainTld.is_active.is_(True))).select_from(DomainTld))
    ).one()
    return {
        "pending": rows[0],
        "ns_review": rows[1],
        "active": rows[2],
        "total": rows[3],
        "tlds_total": tlds[0],
        "tlds_active": tlds[1],
    }


# ---------------------------------------------------------------------------------------- WHOIS


async def whois_lookup(app: App, domain: str, *, ttl: int = WHOIS_SEARCH_TTL) -> whois.WhoisResult:
    """WHOIS check with a short Redis cache (only definite answers are cached)."""
    key = f"vipbot:whois:{ttl}:{domain}"
    try:
        cached = await app.redis.get(key)
        if cached:
            return whois.WhoisResult.from_dict(json.loads(cached))
    except Exception:  # noqa: BLE001 - Redis down: just query
        logger.debug("WHOIS cache read failed", exc_info=True)
    result = await whois.check(domain)
    if result.available is not None:
        try:
            await app.redis.set(key, json.dumps(result.to_dict()), ex=ttl)
        except Exception:  # noqa: BLE001
            logger.debug("WHOIS cache write failed", exc_info=True)
    return result


# ---------------------------------------------------------------------------------------- purchase


@dataclass
class OrderResult:
    checkout: CheckoutResult
    service: Service
    order: DomainOrder
    tld: DomainTld


def order_price(tld: DomainTld, years: int) -> int:
    return tld.register_price * years


async def create_order(
    session: AsyncSession,
    app: App,
    *,
    user_id: int,
    domain: str,
    years: int,
    code: str | None = None,
    whois_status: str = "unknown",
) -> OrderResult:
    """Charge the wallet and create the PENDING service + AWAITING_ADMIN order.

    Raises DomainStateError (years | tld | duplicate), InsufficientBalance or DiscountError; on any of
    them nothing is written.
    """
    if years not in YEARS_OPTIONS:
        raise DomainStateError("years")
    tld = await find_tld(session, domain)
    if tld is None:
        raise DomainStateError("tld")
    await lock_domain_name(session, domain)
    existing = await active_order(session, domain)
    if existing is not None:
        raise DomainStateError("duplicate", existing)
    quote = await purchase.quote_price(
        session, user_id=user_id, kind=ProductKind.DOMAIN, base_price=order_price(tld, years), code=code
    )
    display = to_unicode(domain)
    # checkout() inserts the invoice before charging; the savepoint drops it if the balance is too low.
    async with session.begin_nested():
        result = await purchase.checkout(
            session,
            app,
            user_id=user_id,
            kind=ProductKind.DOMAIN,
            quote=quote,
            title=f"ثبت دامنه {display} ({years} ساله)",
        )
    service = await purchase.create_service(
        session, user_id=user_id, kind=ProductKind.DOMAIN, title=fit(display, 128), price=quote.final_price
    )
    order = DomainOrder(
        service_id=service.id,
        domain=domain,
        years=years,
        status=DomainStatus.AWAITING_ADMIN.value,
        nameservers=[],
        requested_nameservers=[],
    )
    session.add(order)
    result.invoice.service_id = service.id
    result.invoice.gateway_data = {"domain": domain, "years": years, "tld": tld.tld, "whois": whois_status}
    await session.flush()
    return OrderResult(result, service, order, tld)


async def approve_order(
    session: AsyncSession, service_id: int, *, now: datetime | None = None
) -> tuple[Service, DomainOrder]:
    now = now or datetime.now(timezone.utc)
    service, order = await lock_domain(session, service_id)
    if order.status != DomainStatus.AWAITING_ADMIN.value or service.status != ServiceStatus.PENDING.value:
        raise DomainStateError("handled", service)
    order.status = DomainStatus.AWAITING_NS.value
    order.admin_note = None
    service.status = ServiceStatus.ACTIVE.value
    service.expires_at = now + timedelta(days=DAYS_PER_YEAR * order.years)
    reset_reminders(service)
    await session.flush()
    return service, order


async def reject_order(
    session: AsyncSession, service_id: int, *, admin_id: int | None, reason: str | None
) -> tuple[Service, DomainOrder, int]:
    """Reject a paid order and give the money back (via purchase.refund). Returns the refunded amount."""
    service, order = await lock_domain(session, service_id)
    if order.status != DomainStatus.AWAITING_ADMIN.value or service.status != ServiceStatus.PENDING.value:
        raise DomainStateError("handled", service)
    refunded = 0
    already = (
        await session.execute(
            select(func.count())
            .select_from(Invoice)
            .where(Invoice.service_id == service.id, Invoice.kind == InvoiceKind.REFUND.value)
        )
    ).scalar_one()
    invoice = await purchase_invoice(session, service)
    if invoice is not None and not already:
        refund = await purchase.refund(
            session, invoice, reason=f"رد سفارش دامنه {to_unicode(order.domain)}", admin_id=admin_id
        )
        refunded = refund.amount if refund is not None else 0
    service.status = ServiceStatus.CANCELLED.value
    order.status = DomainStatus.REJECTED.value
    order.admin_note = reason or None
    await session.flush()
    return service, order, refunded


# ---------------------------------------------------------------------------------------- nameservers


def can_submit_nameservers(service: Service, order: DomainOrder) -> bool:
    return service.status == ServiceStatus.ACTIVE.value and order.status in (
        DomainStatus.AWAITING_NS.value,
        DomainStatus.ACTIVE.value,
    )


def _previous_status(order: DomainOrder) -> str:
    return DomainStatus.ACTIVE.value if order.nameservers else DomainStatus.AWAITING_NS.value


async def submit_nameservers(
    session: AsyncSession, service_id: int, *, user_id: int, nameservers: list[str]
) -> tuple[Service, DomainOrder]:
    service, order = await lock_domain(session, service_id)
    if service.user_id != user_id:
        raise DomainStateError("owner", service)
    if not can_submit_nameservers(service, order):
        raise DomainStateError("state", service)
    hosts = validate_nameservers(nameservers)
    if hosts == list(order.nameservers or []):
        raise DomainStateError("same", service)
    order.requested_nameservers = hosts
    order.status = DomainStatus.NS_REVIEW.value
    order.admin_note = None
    await session.flush()
    return service, order


async def approve_nameservers(session: AsyncSession, service_id: int) -> tuple[Service, DomainOrder]:
    service, order = await lock_domain(session, service_id)
    if order.status != DomainStatus.NS_REVIEW.value or not order.requested_nameservers:
        raise DomainStateError("handled", service)
    order.nameservers = list(order.requested_nameservers)
    order.requested_nameservers = []
    order.status = DomainStatus.ACTIVE.value
    order.admin_note = None
    await session.flush()
    return service, order


async def reject_nameservers(
    session: AsyncSession, service_id: int, *, reason: str | None
) -> tuple[Service, DomainOrder]:
    service, order = await lock_domain(session, service_id)
    if order.status != DomainStatus.NS_REVIEW.value:
        raise DomainStateError("handled", service)
    order.status = _previous_status(order)
    order.requested_nameservers = []
    order.admin_note = reason or None
    await session.flush()
    return service, order


async def cancel_nameserver_request(
    session: AsyncSession, service_id: int, *, user_id: int
) -> tuple[Service, DomainOrder]:
    service, order = await lock_domain(session, service_id)
    if service.user_id != user_id:
        raise DomainStateError("owner", service)
    if order.status != DomainStatus.NS_REVIEW.value:
        raise DomainStateError("state", service)
    order.status = _previous_status(order)
    order.requested_nameservers = []
    await session.flush()
    return service, order


async def set_nameservers(session: AsyncSession, service_id: int, nameservers: list[str]) -> tuple[Service, DomainOrder]:
    """Admin sets the applied nameservers directly (e.g. after changing them at the registrar)."""
    service, order = await lock_domain(session, service_id)
    if order.status not in (DomainStatus.AWAITING_NS.value, DomainStatus.NS_REVIEW.value, DomainStatus.ACTIVE.value):
        raise DomainStateError("state", service)
    order.nameservers = validate_nameservers(nameservers)
    order.requested_nameservers = []
    order.status = DomainStatus.ACTIVE.value
    await session.flush()
    return service, order


async def set_status(
    session: AsyncSession, service_id: int, status: DomainStatus, *, now: datetime | None = None
) -> tuple[Service, DomainOrder]:
    """Admin override of the order status (no money moves; rejecting with a refund is reject_order)."""
    now = now or datetime.now(timezone.utc)
    service, order = await lock_domain(session, service_id)
    if order.status == status.value:
        raise DomainStateError("same", service)
    if status == DomainStatus.NS_REVIEW and not order.requested_nameservers:
        raise DomainStateError("no_request", service)
    if status != DomainStatus.NS_REVIEW:
        order.requested_nameservers = []
    order.status = status.value
    if status == DomainStatus.AWAITING_ADMIN:
        service.status = ServiceStatus.PENDING.value
    elif status == DomainStatus.REJECTED:
        service.status = ServiceStatus.CANCELLED.value
    else:
        if service.expires_at is None:
            service.expires_at = now + timedelta(days=DAYS_PER_YEAR * order.years)
        if service.status != ServiceStatus.SUSPENDED.value:
            service.status = (
                ServiceStatus.ACTIVE.value if service.expires_at > now else ServiceStatus.EXPIRED.value
            )
    await session.flush()
    return service, order


# ---------------------------------------------------------------------------------------- renewal


def expiry_token(service: Service) -> int:
    """Changes whenever the service is renewed: a stale "pay" button can never renew twice."""
    return int(service.expires_at.timestamp()) if service.expires_at else 0


def renew_block_reason(service: Service, order: DomainOrder, now: datetime | None = None) -> str | None:
    """None when the owner may renew now, otherwise state | too_late."""
    now = now or datetime.now(timezone.utc)
    if service.status not in (ServiceStatus.ACTIVE.value, ServiceStatus.EXPIRED.value):
        return "state"
    if order.status not in (DomainStatus.AWAITING_NS.value, DomainStatus.NS_REVIEW.value, DomainStatus.ACTIVE.value):
        return "state"
    if service.expires_at is not None and now - service.expires_at > timedelta(days=RENEW_GRACE_DAYS):
        return "too_late"
    return None


def renewed_expiry(service: Service, years: int, now: datetime | None = None) -> datetime:
    """Registries extend from the current expiry date (also during the grace period)."""
    base = service.expires_at or now or datetime.now(timezone.utc)
    return base + timedelta(days=DAYS_PER_YEAR * years)


@dataclass
class RenewResult:
    checkout: CheckoutResult
    service: Service
    order: DomainOrder
    years: int


async def renew_domain(
    session: AsyncSession,
    app: App,
    *,
    service_id: int,
    user_id: int,
    years: int,
    token: int,
    code: str | None = None,
    now: datetime | None = None,
) -> RenewResult:
    """Charge the renewal and extend the expiry. Raises DomainStateError / InsufficientBalance / DiscountError."""
    now = now or datetime.now(timezone.utc)
    if years not in YEARS_OPTIONS:
        raise DomainStateError("years")
    service, order = await lock_domain(session, service_id)
    if service.user_id != user_id:
        raise DomainStateError("owner", service)
    reason = renew_block_reason(service, order, now)
    if reason:
        raise DomainStateError(reason, service)
    if token != expiry_token(service):
        raise DomainStateError("changed", service)
    tld = await find_tld(session, order.domain, active_only=False)
    if tld is None:
        raise DomainStateError("no_price", service)
    quote = await purchase.quote_price(
        session, user_id=user_id, kind=ProductKind.DOMAIN, base_price=tld.renew_price * years, code=code
    )
    async with session.begin_nested():
        result = await purchase.checkout(
            session,
            app,
            user_id=user_id,
            kind=ProductKind.DOMAIN,
            quote=quote,
            title=f"تمدید دامنه {to_unicode(order.domain)} ({years} ساله)",
            service_id=service.id,
            invoice_kind=InvoiceKind.RENEWAL,
        )
    result.invoice.gateway_data = {"domain": order.domain, "years": years, "renewal": True}
    service.expires_at = renewed_expiry(service, years, now)
    if service.status == ServiceStatus.EXPIRED.value and service.expires_at > now:
        service.status = ServiceStatus.ACTIVE.value
    reset_reminders(service)
    await session.flush()
    return RenewResult(result, service, order, years)


# ---------------------------------------------------------------------------------------- presentation


def domain_lines(domain: str) -> str:
    """'🌐 دامنه: ...' line(s); IDNs show the readable form and the punycode."""
    display = to_unicode(domain)
    if display != domain:
        return texts.DOMAIN_IDN_LINE.format(display=esc(display), domain=esc(domain))
    return texts.DOMAIN_LINE.format(domain=esc(domain))


def ns_list(hosts: list[str] | tuple[str, ...] | None) -> str:
    if not hosts:
        return texts.NS_NONE
    return "\n".join(texts.NS_ITEM.format(index=i, host=esc(host)) for i, host in enumerate(hosts, 1))


def status_text(service: Service, order: DomainOrder) -> str:
    """Persian status of a domain (service-level states such as expired win over the order state)."""
    if service.status in texts.SERVICE_OVERRIDE and order.status != DomainStatus.REJECTED.value:
        return texts.SERVICE_OVERRIDE[service.status]
    return texts.DOMAIN_STATUS.get(order.status, order.status)


def status_icon(service: Service, order: DomainOrder) -> str:
    if service.status in texts.SERVICE_OVERRIDE and order.status != DomainStatus.REJECTED.value:
        return texts.STATUS_ICON.get(service.status, "•")
    return texts.STATUS_ICON.get(order.status, "•")


def domain_label(service: Service, order: DomainOrder) -> str:
    return fit(texts.DOMAIN_LABEL.format(domain=to_unicode(order.domain), icon=status_icon(service, order)), 32)


def tlds_text(tlds: list[DomainTld]) -> str:
    return " · ".join(f"<b>.{esc(to_unicode(t.tld))}</b>" for t in tlds) or "—"


def ns_prompt(template: str, domain: str, collected: list[str], error: str = "") -> str:
    step = min(len(collected) + 1, MAX_NAMESERVERS)
    done = texts.NS_COLLECTED.format(nameservers=ns_list(collected)) if collected else ""
    text = template.format(
        step=step, domain=esc(to_unicode(domain)), collected=done, question=texts.NS_QUESTIONS[step]
    )
    return f"{error}\n\n{text}" if error else text


def _gregorian_with_jalali(value: str | None, tz) -> str | None:
    """'2027-08-22' -> '2027-08-22 (1406/05/31)'; other values unchanged."""
    if not value:
        return None
    try:
        when = datetime.strptime(value[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return esc(value)
    return f"{esc(value[:10])} ({jdate(when, tz)})"


def whois_details(result: whois.WhoisResult, tz) -> str:
    """Full registration card of a registered domain (empty for free / unknown results)."""
    if result.available is not False:
        return ""
    parts: list[str] = [texts.DETAILS_TITLE]
    if result.registrar:
        parts.append(texts.DETAIL_REGISTRAR.format(value=esc(result.registrar)))
    created = _gregorian_with_jalali(result.created, tz)
    if created:
        parts.append(texts.DETAIL_CREATED.format(value=created))
    expires = _gregorian_with_jalali(result.expires, tz)
    if expires:
        try:
            when = datetime.strptime((result.expires or "")[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            days = (when - datetime.now(timezone.utc)).days
            expires = (
                texts.DETAIL_DAYS_LEFT.format(date=expires, days=days) if days >= 0
                else texts.DETAIL_EXPIRED.format(date=expires)
            )
        except ValueError:
            pass
        parts.append(texts.DETAIL_EXPIRES.format(value=expires))
    updated = _gregorian_with_jalali(result.updated, tz)
    if updated:
        parts.append(texts.DETAIL_UPDATED.format(value=updated))
    if result.statuses:
        names: list[str] = []
        for code in result.statuses:
            name = texts.STATUS_NAMES.get(code.lower().strip(), code)
            if name not in names:
                names.append(name)
        parts.append(texts.DETAIL_STATUSES.format(value=esc("، ".join(names))))
    if result.dnssec:
        parts.append(texts.DETAIL_DNSSEC.format(value=esc(texts.DNSSEC_NAMES.get(result.dnssec.lower(), result.dnssec))))
    if result.nameservers:
        parts.append(texts.DETAIL_NAMESERVERS.format(value=ns_list(list(result.nameservers))))
    if result.source:
        parts.append(texts.DETAIL_SOURCE.format(value=texts.SOURCE_NAMES.get(result.source, esc(result.source))))
    return "".join(parts)


def whois_text(result: whois.WhoisResult, domain: str, tz=None) -> str:
    return texts.WHOIS_VIEW.format(
        domain_lines=domain_lines(domain),
        result=texts.WHOIS_RESULT[result.status],
        server=texts.WHOIS_SERVER.format(server=esc(result.server)) if result.server else "",
        details=whois_details(result, tz),
        raw=texts.WHOIS_RAW.format(raw=esc(result.raw)) if result.raw else "",
        failed=texts.WHOIS_FAILED if result.available is None else "",
    )


def user_text(owner: User | None, user_id: int) -> str:
    if owner is None:
        return f"<code>{user_id}</code>"
    return texts.ADMIN_USER.format(
        name=esc(owner.full_name or "—"),
        username=f"(@{esc(owner.username)}) " if owner.username else "",
        user_id=user_id,
    )


async def admin_domain_text(
    session: AsyncSession, app: App, service: Service, order: DomainOrder, title: str
) -> str:
    """The admin card of a domain (used in notifications and in the admin lists)."""
    owner = await session.get(User, service.user_id)
    invoice = await purchase_invoice(session, service)
    whois_status = (invoice.gateway_data or {}).get("whois") if invoice is not None else None
    requested = (
        texts.ADMIN_REQUESTED.format(nameservers=ns_list(order.requested_nameservers))
        if order.requested_nameservers
        else ""
    )
    return texts.ADMIN_DOMAIN.format(
        title=title,
        domain_lines=domain_lines(order.domain),
        user=user_text(owner, service.user_id),
        status=texts.DOMAIN_STATUS.get(order.status, order.status),
        service_status=common.SERVICE_STATUS.get(service.status, service.status),
        years=order.years,
        amount=money(invoice.amount) if invoice is not None else "—",
        code=f"<code>{esc(invoice.code)}</code>" if invoice is not None else "—",
        whois=texts.WHOIS_STATUS.get(whois_status, "—") if whois_status else "—",
        created=jdatetime_str(service.created_at, app.config.tz),
        expires=jdate(service.expires_at, app.config.tz),
        nameservers=ns_list(order.nameservers),
        requested=requested,
        note=texts.ADMIN_NOTE.format(note=esc(order.admin_note)) if order.admin_note else "",
    )


__all__ = [
    "MAX_NAMESERVERS",
    "MIN_NAMESERVERS",
    "STATUS_ORDER",
    "YEARS_OPTIONS",
    "DomainInputError",
    "DomainStateError",
    "OrderResult",
    "RenewResult",
    "active_order",
    "active_tlds",
    "admin_counts",
    "admin_domain_text",
    "domain_label",
    "domain_lines",
    "ns_list",
    "ns_prompt",
    "status_icon",
    "status_text",
    "tlds_text",
    "whois_text",
    "approve_nameservers",
    "approve_order",
    "cancel_nameserver_request",
    "create_order",
    "expiry_token",
    "find_tld",
    "get_domain",
    "lock_domain",
    "match_tld",
    "normalize_domain",
    "normalize_hostname",
    "normalize_tld",
    "reject_nameservers",
    "reject_order",
    "renew_block_reason",
    "renew_domain",
    "renewed_expiry",
    "set_nameservers",
    "set_status",
    "submit_nameservers",
    "to_ascii",
    "to_unicode",
    "validate_nameservers",
    "whois_lookup",
]
