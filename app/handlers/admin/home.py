"""Admin home menu (AdminCB section='home') and statistics (section='stats'). /admin command.

Also holds small helpers shared by the admin shell routers: one-shot confirmation tokens, user
reference parsing (id / @username / forwarded message) and the statistics queries (used by the
daily report job too).

Owner: feature F.
"""

from __future__ import annotations

import re
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, MessageOriginHiddenUser, MessageOriginUser
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, ServiceStatus, TicketStatus
from app.db.models import Invoice, Product, Service, Ticket, User
from app.filters import IsAdmin, IsPrivate
from app.keyboards import admin as kb
from app.keyboards.common import AdminCB
from app.services import botlicense, github_updater
from app.services.settings import K
from app.texts import admin as t
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, money, to_en_digits

router = Router(name="admin.home")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

ONCE_TTL = 24 * 3600
_USERNAME_RE = re.compile(r"^@?([A-Za-z][A-Za-z0-9_]{3,31})$")


# ================================================================ shared helpers


def new_token() -> str:
    """Random token stored in a confirmation form; `claim_once()` lets only one click use it."""
    return secrets.token_hex(6)


async def claim_once(app: App, token: str | None) -> bool:
    """True for the first caller of a token (guards confirm buttons against double clicks)."""
    if not token:
        return False
    try:
        return bool(await app.redis.set(f"vipbot:admin:once:{token}", 1, nx=True, ex=ONCE_TTL))
    except Exception:  # Redis down: the FSM state check still protects most double clicks
        return True


def display_name(user: User | None, fallback: object = "—") -> str:
    """Escaped human name of a user for HTML texts."""
    if user is None:
        return esc(fallback)
    return esc(user.full_name or (f"@{user.username}" if user.username else user.id))


@dataclass(frozen=True)
class UserRef:
    kind: str  # id | username | hidden | invalid
    user_id: int | None = None
    username: str | None = None
    name: str | None = None


def parse_user_ref(message: Message) -> UserRef:
    """A user reference typed or forwarded by an admin: numeric id, @username or a forwarded message."""
    origin = message.forward_origin
    if isinstance(origin, MessageOriginUser):
        return UserRef("id", user_id=origin.sender_user.id, name=origin.sender_user.full_name)
    if isinstance(origin, MessageOriginHiddenUser):
        return UserRef("hidden", name=origin.sender_user_name)
    if origin is not None or not message.text:
        return UserRef("invalid")
    text = to_en_digits(message.text.strip())
    if text.isdigit() and 0 < int(text) < 10**15:
        return UserRef("id", user_id=int(text))
    match = _USERNAME_RE.match(text)
    if match:
        return UserRef("username", username=match.group(1))
    return UserRef("invalid")


async def find_user(session: AsyncSession, ref: UserRef) -> User | None:
    if ref.kind == "id" and ref.user_id:
        return await session.get(User, ref.user_id)
    if ref.kind == "username" and ref.username:
        return (
            await session.execute(
                select(User).where(func.lower(User.username) == ref.username.lower()).limit(1)
            )
        ).scalar_one_or_none()
    return None


def local_day_start(app: App, now: datetime | None = None) -> datetime:
    """Midnight of the current local (config.tz) day, as an aware datetime."""
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(app.config.tz)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def now_text(app: App) -> str:
    return jdatetime_str(datetime.now(timezone.utc), app.config.tz)


# ================================================================ statistics


@dataclass
class Stats:
    new_users: int = 0
    active_users: int = 0
    total_users: int = 0
    balances: int = 0
    topup_count: int = 0
    topup_sum: int = 0
    ref_count: int = 0
    ref_sum: int = 0
    # kind -> {"purchase": (count, sum), "renewal": (count, sum)}
    sales: dict[str, dict[str, tuple[int, int]]] = field(default_factory=dict)
    active_services: dict[str, int] = field(default_factory=dict)
    tickets: int = 0

    @property
    def sales_total(self) -> int:
        return sum(s for kinds in self.sales.values() for _, s in kinds.values())

    def total_for(self, invoice_kind: str) -> tuple[int, int]:
        count = sum(kinds.get(invoice_kind, (0, 0))[0] for kinds in self.sales.values())
        amount = sum(kinds.get(invoice_kind, (0, 0))[1] for kinds in self.sales.values())
        return count, amount


async def collect_stats(session: AsyncSession, since: datetime | None, until: datetime | None = None) -> Stats:
    """Statistics for the period [since, until) (since=None means all time)."""
    stats = Stats()

    def in_period(column):  # noqa: ANN001, ANN202
        conditions = []
        if since is not None:
            conditions.append(column >= since)
        if until is not None:
            conditions.append(column < until)
        return conditions

    user_new = func.count(User.id)
    user_active = func.count(User.id)
    if since is not None or until is not None:
        user_new = user_new.filter(*in_period(User.created_at))
        user_active = user_active.filter(*in_period(User.last_seen_at))
    row = (
        await session.execute(
            select(func.count(User.id), user_new, user_active, func.coalesce(func.sum(User.balance), 0))
        )
    ).one()
    stats.total_users, stats.new_users, stats.active_users, stats.balances = (int(v or 0) for v in row)

    paid = [Invoice.status == InvoiceStatus.PAID.value, *in_period(Invoice.paid_at)]
    rows = (
        await session.execute(
            select(Invoice.kind, func.count(Invoice.id), func.coalesce(func.sum(Invoice.amount), 0))
            .where(*paid, Invoice.kind.in_([InvoiceKind.TOPUP.value, InvoiceKind.REFERRAL.value]))
            .group_by(Invoice.kind)
        )
    ).all()
    for kind, count, amount in rows:
        if kind == InvoiceKind.TOPUP.value:
            stats.topup_count, stats.topup_sum = int(count), int(amount)
        else:
            stats.ref_count, stats.ref_sum = int(count), int(amount)

    product_kind = func.coalesce(Service.kind, Product.kind, "other")
    rows = (
        await session.execute(
            select(Invoice.kind, product_kind, func.count(Invoice.id), func.coalesce(func.sum(Invoice.amount), 0))
            .select_from(Invoice)
            .outerjoin(Service, Service.id == Invoice.service_id)
            .outerjoin(Product, Product.id == Invoice.product_id)
            .where(*paid, Invoice.kind.in_([InvoiceKind.PURCHASE.value, InvoiceKind.RENEWAL.value]))
            .group_by(Invoice.kind, product_kind)
        )
    ).all()
    for invoice_kind, kind, count, amount in rows:
        stats.sales.setdefault(kind, {})[invoice_kind] = (int(count), int(amount))

    rows = (
        await session.execute(
            select(Service.kind, func.count(Service.id))
            .where(Service.status == ServiceStatus.ACTIVE.value)
            .group_by(Service.kind)
        )
    ).all()
    stats.active_services = {kind: int(count) for kind, count in rows}

    stats.tickets = int(
        (await session.execute(select(func.count(Ticket.id)).where(*in_period(Ticket.created_at)))).scalar_one()
    )
    return stats


def _ordered_kinds(kinds: dict) -> list[str]:
    order = list(t.KIND_TITLES)
    return sorted(kinds, key=lambda k: (order.index(k) if k in order else len(order), k))


def sales_lines(stats: Stats) -> str:
    if not stats.sales:
        return t.STATS_NO_SALES
    lines = []
    for kind in _ordered_kinds(stats.sales):
        values = stats.sales[kind]
        buy_count, buy_sum = values.get(InvoiceKind.PURCHASE.value, (0, 0))
        renew_count, renew_sum = values.get(InvoiceKind.RENEWAL.value, (0, 0))
        lines.append(
            t.STATS_SALES_LINE.format(
                icon=t.KIND_ICONS.get(kind, "•"),
                kind=t.KIND_TITLES.get(kind, esc(kind)),
                buy_count=buy_count,
                buy_sum=money(buy_sum),
                renew_count=renew_count,
                renew_sum=money(renew_sum),
            )
        )
    return "\n".join(lines)


def active_lines(stats: Stats) -> str:
    if not stats.active_services:
        return t.STATS_NO_ACTIVE
    return "\n".join(
        t.STATS_ACTIVE_LINE.format(
            icon=t.KIND_ICONS.get(kind, "•"), kind=t.KIND_TITLES.get(kind, esc(kind)), count=stats.active_services[kind]
        )
        for kind in _ordered_kinds(stats.active_services)
    )


def period_start(app: App, period: str, now: datetime | None = None) -> datetime | None:
    now = now or datetime.now(timezone.utc)
    if period == "today":
        return local_day_start(app, now)
    if period == "week":
        return now - timedelta(days=7)
    if period == "month":
        return now - timedelta(days=30)
    return None


@dataclass
class HomeCounters:
    users: int
    users_today: int
    receipts: int
    open_tickets: int
    pending_services: int
    topups_today: int


async def home_counters(session: AsyncSession, app: App, now: datetime | None = None) -> HomeCounters:
    today = local_day_start(app, now)
    users, users_today = (
        await session.execute(select(func.count(User.id), func.count(User.id).filter(User.created_at >= today)))
    ).one()
    receipts = (
        await session.execute(select(func.count(Invoice.id)).where(Invoice.status == InvoiceStatus.REVIEW.value))
    ).scalar_one()
    tickets = (
        await session.execute(select(func.count(Ticket.id)).where(Ticket.status == TicketStatus.OPEN.value))
    ).scalar_one()
    pending = (
        await session.execute(select(func.count(Service.id)).where(Service.status == ServiceStatus.PENDING.value))
    ).scalar_one()
    topups = (
        await session.execute(
            select(func.coalesce(func.sum(Invoice.amount), 0)).where(
                Invoice.kind == InvoiceKind.TOPUP.value,
                Invoice.status == InvoiceStatus.PAID.value,
                Invoice.paid_at >= today,
            )
        )
    ).scalar_one()
    return HomeCounters(int(users), int(users_today), int(receipts), int(tickets), int(pending), int(topups))


# ================================================================ handlers


async def last_backup_text(app: App) -> str:
    """Time of the last successful backup (written by the backup feature), or "—"."""
    try:
        value = await app.settings.get(K.BACKUP_LAST_AT)
        if not value:
            return t.NOT_SET
        return jdatetime_str(datetime.fromisoformat(str(value)), app.config.tz)
    except (KeyError, ValueError, TypeError):
        return t.NOT_SET


async def show_home(event: Message | CallbackQuery, app: App, session: AsyncSession) -> None:
    counters = await home_counters(session, app)
    text = t.ADMIN_HOME.format(
        shop=esc(await app.settings.get(K.SHOP_NAME)),
        users=f"{counters.users:,}",
        users_today=f"{counters.users_today:,}",
        receipts=counters.receipts,
        tickets=counters.open_tickets,
        pending=counters.pending_services,
        topups=money(counters.topups_today),
        backup=await last_backup_text(app),
        now=now_text(app),
    )
    user_id = event.from_user.id if event.from_user else None
    vendor = botlicense.is_vendor(app) and app.config.is_super_admin(user_id)
    creator = not vendor and await botlicense.is_creator(app, user_id)
    host_mode = github_updater.is_host_environment(app)
    from app.services import admin_perms

    allowed = await admin_perms.allowed_sections(app, user_id) if user_id is not None else None
    await render(event, app, text, kb.admin_home(vendor=vendor, creator=creator, host_mode=host_mode, allowed=allowed))


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await show_home(message, app, session)


@router.callback_query(AdminCB.filter(F.section == "home"))
async def cb_home(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await show_home(call, app, session)


async def show_stats(call: CallbackQuery, app: App, session: AsyncSession, period: str) -> None:
    if period not in t.PERIOD_TITLES:
        period = "today"
    stats = await collect_stats(session, period_start(app, period))
    text = t.STATS.format(
        period=t.PERIOD_TITLES[period],
        new_users=f"{stats.new_users:,}",
        active_users=f"{stats.active_users:,}",
        total_users=f"{stats.total_users:,}",
        topup_count=stats.topup_count,
        topup_sum=money(stats.topup_sum),
        ref_count=stats.ref_count,
        ref_sum=money(stats.ref_sum),
        balances=money(stats.balances),
        sales=sales_lines(stats),
        sales_total=money(stats.sales_total),
        active_services=active_lines(stats),
        tickets=stats.tickets,
        now=now_text(app),
    )
    await render(call, app, text, kb.stats(period))


@router.callback_query(AdminCB.filter(F.section == "stats"))
async def cb_stats(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await show_stats(call, app, session, "today")


@router.callback_query(kb.StatsCB.filter())
async def cb_stats_period(call: CallbackQuery, callback_data: kb.StatsCB, app: App, session: AsyncSession) -> None:
    await show_stats(call, app, session, callback_data.period)


__all__ = [
    "HomeCounters",
    "Stats",
    "UserRef",
    "active_lines",
    "claim_once",
    "collect_stats",
    "display_name",
    "find_user",
    "home_counters",
    "local_day_start",
    "new_token",
    "parse_user_ref",
    "router",
    "sales_lines",
    "show_home",
]
