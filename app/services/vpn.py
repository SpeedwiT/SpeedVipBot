"""VPN shop service layer: orders, panel resolution, provisioning, renewals, usage sync, delivery.

Used by `app.handlers.user.vpn` and `app.jobs.vpn`. Panel access goes through the module attribute
`get_client` (tests monkeypatch `app.services.vpn.get_client` with a fake PanelClient).

Money rules: every charge goes through `purchase.checkout()` inside a SAVEPOINT (`place_order`), so a
failure (insufficient balance, username taken, out of stock) leaves no half-written invoice behind;
refunds go through `purchase.refund()`.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import string
from collections.abc import Awaitable
from dataclasses import dataclass, replace
import contextlib
from datetime import datetime, timedelta, timezone
from typing import Any, TypeVar

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup
from sqlalchemy import exists, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, ProductKind, ServiceStatus
from app.db.models import Category, Invoice, Panel, Product, Service, User, VpnAccount
from app.keyboards import vpn as keyboards
from app.services import purchase
from app.services.expiry import reset_reminders
from app.services.notify import notify_admins, safe_send
from app.services.panels.base import PanelClient, PanelError, UserExists, UserNotFound, VpnUserInfo, VpnUserSpec
from app.services.panels.base import get_client as _base_get_client
from app.services.qr import subscription_qr
from app.services.settings import K
from app.texts import common
from app.texts import vpn as texts
from app.utils.codes import random_username, valid_username
from app.utils.jalali import jdate, jdatetime_str
from app.utils.text import esc, fit, gb_to_bytes, money

logger = logging.getLogger(__name__)

T = TypeVar("T")

PANEL_TIMEOUT = 45.0  # seconds for one panel API call (clients use ~20s HTTP timeouts)
USAGE_WARN_RATIO = 0.85
CAPTION_LIMIT = 1000  # Telegram photo captions are limited to 1024 characters
GB_PRESETS = (10, 20, 50, 100)
RETRY_DELAYS_MIN = {1: 1, 2: 3, 3: 5}  # delivery retry attempt -> minutes to wait before it
MAX_DELIVERY_ATTEMPTS = 3
DAYS_PRESETS = (30, 60, 90, 180)
RENEWABLE_STATUSES = (ServiceStatus.ACTIVE.value, ServiceStatus.EXPIRED.value)
_USERNAME_UNIQUE = "uq_vpn_accounts_panel_username"


def get_client(panel: Panel, app: App) -> PanelClient:
    """Panel client factory (module attribute so tests can replace it with a fake)."""
    return _base_get_client(panel, app)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def _call(awaitable: Awaitable[T]) -> T:
    return await asyncio.wait_for(awaitable, PANEL_TIMEOUT)


def short_error(exc: BaseException) -> str:
    text = str(exc).strip() or type(exc).__name__
    if isinstance(exc, asyncio.TimeoutError):
        text = "timeout"
    return fit(text, 180)


# ---------------------------------------------------------------- formatting


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def fmt_volume(gb: int | float) -> str:
    val = float(gb or 0)
    if val <= 0:
        return texts.UNLIMITED
    if val < 1:
        mb = max(1, round(val * 1024))
        return f"{mb:,} مگابایت"
    if abs(val - round(val)) < 1e-6:
        return texts.GB.format(n=int(round(val)))
    return f"{val:g} گیگابایت"


def fmt_duration(days: int | float) -> str:
    val = float(days or 0)
    if val <= 0:
        return texts.UNLIMITED
    if val < 1:
        hours = max(1, round(val * 24))
        return f"{hours:,} ساعت"
    if abs(val - round(val)) < 1e-6:
        return texts.DAYS.format(n=int(round(val)))
    total_hours = max(1, round(val * 24))
    d, h = divmod(total_hours, 24)
    if h == 0:
        return texts.DAYS.format(n=d)
    if d == 0:
        return f"{h:,} ساعت"
    return f"{d:,} روز و {h:,} ساعت"


def fmt_used(account: VpnAccount) -> str:
    return fmt_bytes(int(getattr(account, "used_bytes", 0) or 0))


def fmt_remaining(account: VpnAccount) -> str:
    """Remaining quota in human form. Unlimited plans report '∞'."""
    if not account.data_limit_gb:
        return texts.UNLIMITED
    total = int(float(account.data_limit_gb) * (1024 ** 3))
    used = int(getattr(account, "used_bytes", 0) or 0)
    return fmt_bytes(max(0, total - used))


def fmt_users(count: int) -> str:
    return texts.USERS.format(n=count) if count else texts.UNLIMITED


def _words(value: str) -> str:
    """∞ -> 'نامحدود' (the QR card font may lack the ∞ glyph)."""
    return value.replace(texts.UNLIMITED, "نامحدود")


def fmt_bytes(value: int | None) -> str:
    value = max(0, int(value or 0))
    if value < 1024**3:
        return f"{value / 1024**2:,.0f} مگ"
    gb_value = value / 1024**3
    return f"{gb_value:,.2f}".rstrip("0").rstrip(".") + " گیگ"


def usage_bar(ratio: float, size: int = 10) -> str:
    filled = max(0, min(size, round(ratio * size)))
    return "▰" * filled + "▱" * (size - filled)


def display_username(account: VpnAccount) -> str:
    """Accounts of failed orders release their name as 'name~<service id>'; show the original."""
    return account.username.split("~", 1)[0]


# ---------------------------------------------------------------- settings


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class CustomConfig:
    enabled: bool
    per_gb: int
    per_day: int
    min_gb: int
    max_gb: int
    min_days: int
    max_days: int
    panel_id: int | None

    def price(self, gb: int, days: int) -> int:
        return gb * self.per_gb + days * self.per_day

    def gb_presets(self) -> list[int]:
        return [v for v in GB_PRESETS if self.min_gb <= v <= self.max_gb]

    def days_presets(self) -> list[int]:
        return [v for v in DAYS_PRESETS if self.min_days <= v <= self.max_days]


async def custom_config(app: App) -> CustomConfig:
    s = app.settings
    panel_id = _int(await s.get(K.VPN_CUSTOM_PANEL_ID), 0) or None
    min_gb = max(1, _int(await s.get(K.VPN_CUSTOM_MIN_GB), 1))
    min_days = max(1, _int(await s.get(K.VPN_CUSTOM_MIN_DAYS), 1))
    return CustomConfig(
        enabled=bool(await s.get(K.VPN_CUSTOM_ENABLED)),
        per_gb=max(0, _int(await s.get(K.VPN_PRICE_PER_GB))),
        per_day=max(0, _int(await s.get(K.VPN_PRICE_PER_DAY))),
        min_gb=min_gb,
        max_gb=max(min_gb, _int(await s.get(K.VPN_CUSTOM_MAX_GB), min_gb)),
        min_days=min_days,
        max_days=max(min_days, _int(await s.get(K.VPN_CUSTOM_MAX_DAYS), min_days)),
        panel_id=panel_id,
    )


def custom_breakdown(cfg: CustomConfig, gb: int, days: int) -> str:
    return texts.CUSTOM_BREAKDOWN.format(
        gb=fmt_volume(gb),
        per_gb=money(cfg.per_gb),
        gb_price=money(gb * cfg.per_gb),
        days=fmt_duration(days),
        per_day=money(cfg.per_day),
        days_price=money(days * cfg.per_day),
        total=money(cfg.price(gb, days)),
    )


async def test_config(app: App) -> tuple[bool, float, float]:
    """(enabled, GB (supports fractional MB >= 50MB), days (supports fractional hours >= 1h)) of test accounts."""
    return (
        bool(await app.settings.get(K.TEST_ENABLED)),
        max(0.0, _float(await app.settings.get(K.TEST_DATA_GB), 1.0)),
        max(0.0, _float(await app.settings.get(K.TEST_DAYS), 1.0)),
    )


# ---------------------------------------------------------------- catalogue


def _in_stock():
    return or_(Product.stock.is_(None), Product.stock > 0)


def is_quota_product(product: Product) -> bool:
    specs = getattr(product, "specs", None) or {}
    return bool(specs.get("is_quota"))


async def available_products(session: AsyncSession, category_id: int) -> list[Product]:
    rows = await session.execute(
        select(Product)
        .where(
            Product.kind == ProductKind.VPN.value,
            Product.category_id == category_id,
            Product.is_active.is_(True),
            _in_stock(),
        )
        .order_by(Product.sort_order, Product.price, Product.id)
    )
    return [p for p in rows.scalars().all() if not is_quota_product(p)]


async def available_quota_products(session: AsyncSession) -> list[Product]:
    rows = await session.execute(
        select(Product)
        .where(
            Product.kind == ProductKind.VPN.value,
            Product.is_active.is_(True),
            _in_stock(),
        )
        .order_by(Product.sort_order, Product.price, Product.id)
    )
    return [p for p in rows.scalars().all() if is_quota_product(p)]


async def buy_categories(session: AsyncSession) -> list[Category]:
    """Active VPN categories that have at least one plan for sale."""
    has_products = exists().where(
        Product.category_id == Category.id,
        Product.kind == ProductKind.VPN.value,
        Product.is_active.is_(True),
        _in_stock(),
    )
    rows = await session.execute(
        select(Category)
        .where(Category.kind == ProductKind.VPN.value, Category.is_active.is_(True), has_products)
        .order_by(Category.sort_order, Category.id)
    )
    return list(rows.scalars().all())


async def _active_panel(session: AsyncSession, panel_id: int | None) -> Panel | None:
    if not panel_id:
        return None
    panel = await session.get(Panel, panel_id)
    return panel if panel is not None and panel.is_active else None


async def resolve_panel(
    app: App,
    session: AsyncSession,
    *,
    product: Product | None = None,
    category: Category | None = None,
    custom: bool = False,
) -> Panel | None:
    """product.panel_id -> category.panel_id -> K.VPN_CUSTOM_PANEL_ID (custom) -> None (manual)."""
    candidates: list[int | None] = []
    if product is not None:
        candidates.append(product.panel_id)
        if category is None and product.category_id:
            category = await session.get(Category, product.category_id)
    if category is not None:
        candidates.append(category.panel_id)
    if custom:
        candidates.append((await custom_config(app)).panel_id)
    for panel_id in candidates:
        panel = await _active_panel(session, panel_id)
        if panel is not None:
            return panel
    return None


async def test_categories(session: AsyncSession) -> list[Category]:
    """Categories offering test accounts that have an active panel to create them on."""
    rows = await session.execute(
        select(Category)
        .join(Panel, Panel.id == Category.panel_id)
        .where(
            Category.kind == ProductKind.VPN.value,
            Category.is_active.is_(True),
            Category.test_enabled.is_(True),
            Panel.is_active.is_(True),
        )
        .order_by(Category.sort_order, Category.id)
    )
    return list(rows.scalars().all())


# ---------------------------------------------------------------- usernames


async def username_taken(session: AsyncSession, panel_id: int | None, username: str) -> bool:
    panel_cond = VpnAccount.panel_id == panel_id if panel_id is not None else VpnAccount.panel_id.is_(None)
    row = await session.execute(
        select(VpnAccount.service_id).where(panel_cond, VpnAccount.username == username.lower()).limit(1)
    )
    return row.first() is not None


async def free_random_username(session: AsyncSession, panel_id: int | None) -> str:
    for _ in range(10):
        name = random_username(8)
        if not await username_taken(session, panel_id, name):
            return name
    return random_username(12)


async def username_on_panel(app: App, session: AsyncSession, panel_id: int | None, username: str) -> bool:
    """True if the name already exists on the panel the order will use. Best-effort: if the panel cannot
    be reached or resolved, returns False (the name step must not be blocked by a panel hiccup; provisioning
    still falls back to a suffixed name if needed)."""
    if panel_id is None:
        return False
    panel = await session.get(Panel, panel_id)
    if panel is None:
        return False
    try:
        await _call(get_client(panel, app).get_user(username))
    except UserNotFound:
        return False
    except Exception:
        logger.debug("Could not check the name on panel %s", panel_id, exc_info=True)
        return False
    return True


async def suffixed_username(session: AsyncSession, panel_id: int | None, base: str) -> str:
    alphabet = string.ascii_lowercase + string.digits
    for _ in range(10):
        candidate = f"{base[:24]}_{''.join(secrets.choice(alphabet) for _ in range(4))}"
        if valid_username(candidate) and not await username_taken(session, panel_id, candidate):
            return candidate
    return await free_random_username(session, panel_id)


# ---------------------------------------------------------------- orders


class OrderError(Exception):
    """The order cannot continue. `alert=True`: show as a popup; otherwise as a screen."""

    def __init__(self, message: str, *, alert: bool = True, code: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.alert = alert
        self.code = code  # e.g. "no_plans", "manual"


class UsernameTaken(Exception):
    pass


@dataclass
class Order:
    flow: str  # buy | custom | test | renew
    plan_title: str
    category_title: str | None
    gb: int | float
    days: int | float
    user_limit: int
    base_price: int
    product_id: int | None = None
    category_id: int | None = None
    panel_id: int | None = None
    custom: bool = False
    service_id: int | None = None
    username: str | None = None
    code: str | None = None
    gift_to: int | None = None

    @property
    def is_test(self) -> bool:
        return self.flow == "test"

    @property
    def plan_label(self) -> str:
        if self.category_title and self.flow in ("buy", "renew"):
            return f"{self.plan_title} ({self.category_title})"
        return self.plan_title


def service_title(username: str, plan_title: str) -> str:
    return fit(f"{username} · {plan_title}", 128)


async def order_for_product(app: App, session: AsyncSession, product_id: int) -> Order:
    product = await session.get(Product, product_id)
    if product is None or product.kind != ProductKind.VPN.value or not product.is_active:
        raise OrderError(texts.PRODUCT_UNAVAILABLE)
    if product.stock is not None and product.stock <= 0:
        raise OrderError(texts.OUT_OF_STOCK)
    category = await session.get(Category, product.category_id) if product.category_id else None
    if category is not None and not category.is_active:
        raise OrderError(texts.PRODUCT_UNAVAILABLE)
    panel = await resolve_panel(app, session, product=product, category=category)
    return Order(
        flow="buy",
        plan_title=product.title,
        category_title=category.title if category else None,
        gb=product.data_gb,
        days=product.days,
        user_limit=product.user_limit,
        base_price=product.price,
        product_id=product.id,
        category_id=category.id if category else None,
        panel_id=panel.id if panel else None,
    )


async def order_for_custom(app: App, session: AsyncSession, gb: int, days: int) -> Order:
    cfg = await custom_config(app)
    if not cfg.enabled:
        raise OrderError(texts.CUSTOM_DISABLED)
    if not (cfg.min_gb <= gb <= cfg.max_gb) or not (cfg.min_days <= days <= cfg.max_days):
        raise OrderError(texts.ORDER_EXPIRED)
    panel = await resolve_panel(app, session, custom=True)
    return Order(
        flow="custom",
        plan_title=texts.CUSTOM_PLAN_TITLE.format(gb=fmt_volume(gb), days=fmt_duration(days)),
        category_title=None,
        gb=gb,
        days=days,
        user_limit=0,
        base_price=cfg.price(gb, days),
        panel_id=panel.id if panel else None,
        custom=True,
    )


async def order_for_test(app: App, session: AsyncSession, category_id: int) -> Order:
    enabled, gb, days = await test_config(app)
    if not enabled:
        raise OrderError(texts.TEST_DISABLED)
    category = await session.get(Category, category_id)
    if (
        category is None
        or category.kind != ProductKind.VPN.value
        or not category.is_active
        or not category.test_enabled
    ):
        raise OrderError(texts.TEST_CATEGORY_UNAVAILABLE)
    panel = await resolve_panel(app, session, category=category)
    if panel is None:
        raise OrderError(texts.TEST_CATEGORY_UNAVAILABLE)
    return Order(
        flow="test",
        plan_title=texts.TEST_PLAN_TITLE,
        category_title=category.title,
        gb=gb,
        days=days,
        user_limit=0,
        base_price=0,
        category_id=category.id,
        panel_id=panel.id,
    )


async def load_vpn_service(
    session: AsyncSession, service_id: int, *, lock: bool = False
) -> tuple[Service | None, VpnAccount | None]:
    query = select(Service).where(Service.id == service_id, Service.kind == ProductKind.VPN.value)
    if lock:
        query = query.with_for_update()
    service = (await session.execute(query)).scalar_one_or_none()
    if service is None:
        return None, None
    return service, await session.get(VpnAccount, service.id)


async def renew_options(session: AsyncSession, service: Service, account: VpnAccount) -> list[Product]:
    """Plans the service may be renewed with: the same category, or plans on the account's panel."""
    current = await session.get(Product, service.product_id) if service.product_id else None
    query = select(Product).where(Product.kind == ProductKind.VPN.value, Product.is_active.is_(True))
    if current is not None and current.category_id:
        query = query.where(Product.category_id == current.category_id)
    products = list((await session.execute(query.order_by(Product.sort_order, Product.price, Product.id))).scalars())
    if current is not None and current.category_id:
        return products
    result = []
    for product in products:
        category = await session.get(Category, product.category_id) if product.category_id else None
        if category is not None and not category.is_active:
            continue
        candidates = [product.panel_id, category.panel_id if category else None]
        if next((p for p in candidates if p), None) == account.panel_id:
            result.append(product)
    return result


async def renewable_product(session: AsyncSession, service: Service) -> Product | None:
    product = await session.get(Product, service.product_id) if service.product_id else None
    if product is None or product.kind != ProductKind.VPN.value or not product.is_active:
        return None
    return product


async def order_for_renew(
    app: App, session: AsyncSession, user_id: int, service_id: int, product_id: int | None = None
) -> Order:
    """The renewal order for one of the user's VPN services (raises OrderError)."""
    service, account = await load_vpn_service(session, service_id)
    if service is None or account is None or service.user_id != user_id:
        raise OrderError(common.NOT_ALLOWED)
    if account.is_test:
        raise OrderError(texts.RENEW_TEST)
    if service.status not in RENEWABLE_STATUSES:
        raise OrderError(texts.RENEW_NOT_ALLOWED)
    if account.panel_id is None or await session.get(Panel, account.panel_id) is None:
        raise OrderError(texts.RENEW_MANUAL, alert=False, code="manual")

    product: Product | None = None
    if product_id:
        options = await renew_options(session, service, account)
        product = next((p for p in options if p.id == product_id), None)
        if product is None:
            same = await renewable_product(session, service)
            product = same if same is not None and same.id == product_id else None
        if product is None:
            raise OrderError(texts.PRODUCT_UNAVAILABLE)
    elif not account.custom:
        product = await renewable_product(session, service)
        if product is None:
            raise OrderError(texts.RENEW_NO_PLANS, alert=False, code="no_plans")

    base = Order(
        flow="renew",
        plan_title="",
        category_title=None,
        gb=0,
        days=0,
        user_limit=0,
        base_price=0,
        panel_id=account.panel_id,
        service_id=service.id,
        username=account.username,
    )
    if product is not None:
        category = await session.get(Category, product.category_id) if product.category_id else None
        return replace(
            base,
            plan_title=product.title,
            category_title=category.title if category else None,
            gb=product.data_gb,
            days=product.days,
            user_limit=product.user_limit,
            base_price=product.price,
            product_id=product.id,
            category_id=product.category_id,
        )
    cfg = await custom_config(app)
    gb, days = account.data_limit_gb, account.days
    return replace(
        base,
        plan_title=texts.CUSTOM_PLAN_TITLE.format(gb=fmt_volume(gb), days=fmt_duration(days)),
        gb=gb,
        days=days,
        user_limit=account.user_limit,
        base_price=cfg.price(gb, days),
        custom=True,
    )


async def load_order(app: App, session: AsyncSession, user_id: int, data: dict[str, Any]) -> Order:
    """Rebuild (and re-validate) the order kept in the FSM data."""
    flow = data.get("flow")
    try:
        if flow == "buy":
            order = await order_for_product(app, session, int(data["pid"]))
        elif flow == "custom":
            order = await order_for_custom(app, session, int(data["gb"]), int(data["days"]))
        elif flow == "test":
            order = await order_for_test(app, session, int(data["cid"]))
        elif flow == "renew":
            order = await order_for_renew(app, session, user_id, int(data["sid"]), _int(data.get("pid")) or None)
        else:
            raise OrderError(texts.ORDER_EXPIRED)
    except (KeyError, TypeError, ValueError) as exc:
        raise OrderError(texts.ORDER_EXPIRED) from exc
    if flow == "buy":
        prod = await session.get(Product, order.product_id) if order.product_id else None
        if prod is not None:
            limit = purchase.product_max_per_user(prod)
            if limit > 0 and await purchase.user_product_purchases(session, user_id, prod.id) >= limit:
                raise OrderError(
                    f"⛔️ شما حداکثر تعداد مجاز خرید این محصول ({limit} بار) را استفاده کرده‌اید.",
                    alert=True,
                )
    if flow != "renew":
        order.username = data.get("username")
    if flow in ("buy", "custom"):
        order.gift_to = _int(data.get("gift_to")) or None
    order.code = data.get("code") or None
    return order


@dataclass
class PlacedOrder:
    service: Service
    account: VpnAccount
    checkout: purchase.CheckoutResult | None

    @property
    def invoice(self) -> Invoice | None:
        return self.checkout.invoice if self.checkout else None


async def place_order(
    app: App, session: AsyncSession, *, user_id: int, order: Order, quote: purchase.Quote | None
) -> PlacedOrder:
    """Charge the wallet and create the PENDING service + VPN account, atomically (one SAVEPOINT).

    Raises OrderError, UsernameTaken, InsufficientBalance or DiscountError; on any error nothing is
    written. The caller commits.
    """
    if not order.username:
        raise OrderError(texts.ORDER_EXPIRED)
    title = service_title(order.username, order.plan_title)
    try:
        async with session.begin_nested():
            product: Product | None = None
            if order.product_id is not None:
                product = (
                    await session.execute(select(Product).where(Product.id == order.product_id).with_for_update())
                ).scalar_one_or_none()
                if product is None or not product.is_active:
                    raise OrderError(texts.PRODUCT_UNAVAILABLE)
                if product.stock is not None and product.stock <= 0:
                    raise OrderError(texts.OUT_OF_STOCK)
            if await username_taken(session, order.panel_id, order.username):
                raise UsernameTaken(order.username)
            result: purchase.CheckoutResult | None = None
            if not order.is_test:
                result = await purchase.checkout(
                    session,
                    app,
                    user_id=user_id,
                    kind=ProductKind.VPN,
                    quote=quote or purchase.Quote(base_price=order.base_price),
                    title=title,
                    product_id=order.product_id,
                )
            owner_id = order.gift_to or user_id
            service = await purchase.create_service(
                session,
                user_id=owner_id,
                kind=ProductKind.VPN,
                title=title,
                price=result.invoice.amount if result else 0,
                product_id=order.product_id,
                status=ServiceStatus.PENDING,
            )
            if order.gift_to:
                service.admin_note = f"هدیه از طرف کاربر {user_id}"
            if result is not None:
                result.invoice.service_id = service.id
                if order.gift_to:
                    result.invoice.gateway_data = {**(result.invoice.gateway_data or {}), "gift_to": order.gift_to}
            account = VpnAccount(
                service_id=service.id,
                panel_id=order.panel_id,
                username=order.username,
                data_limit_gb=int(order.gb) if float(order.gb) >= 1 else 0,
                days=int(order.days) if float(order.days) >= 1 else 0,
                user_limit=order.user_limit,
                is_test=order.is_test,
                custom=order.custom,
                links=[],
            )
            session.add(account)
            await session.flush()
            if product is not None and product.stock is not None:
                product.stock -= 1
    except IntegrityError as exc:
        if _USERNAME_UNIQUE in str(exc.orig):
            raise UsernameTaken(order.username) from exc
        raise
    return PlacedOrder(service, account, result)


# ---------------------------------------------------------------- panel operations


@dataclass
class ProvisionResult:
    status: str  # ok | no_panel | error
    error: str = ""
    renamed_from: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def apply_info(
    service: Service, account: VpnAccount, info: VpnUserInfo, *, now: datetime, fallback_expire: datetime | None
) -> None:
    if info.sub_url:
        account.sub_url = info.sub_url
    if info.links:
        account.links = list(info.links)
    if info.panel_ref:
        account.panel_ref = info.panel_ref
    account.used_bytes = max(0, int(info.used_bytes or 0))
    account.last_synced_at = now
    service.expires_at = info.expire_at or fallback_expire


async def _create_renamed(
    session: AsyncSession, client: PanelClient, spec: VpnUserSpec, account: VpnAccount
) -> tuple[VpnUserInfo, str]:
    """The chosen name exists on the panel (created outside the bot): use the name with a short suffix."""
    original = account.username
    for _ in range(3):
        candidate = await suffixed_username(session, account.panel_id, original)
        try:
            info = await _call(client.create_user(replace(spec, username=candidate)))
        except UserExists:
            continue
        account.username = candidate
        return info, original
    raise PanelError("username already exists on the panel")


async def provision(
    app: App, session: AsyncSession, service: Service, *,
    adopt_existing: bool = False, nova_delivery: str | None = None,
) -> ProvisionResult:
    """Create the service's user on its panel and store the result (no commit).

    `adopt_existing` (delivery retries): a UserExists error means an earlier timed-out attempt
    created the user, so its limits are set again with renew_user instead of picking a new name.

    `nova_delivery` (test flows): the caller already knows which Nova protocol the buyer picked
    (`xray` / `openvpn` / `wireguard`); test accounts have no Product to read it from.
    """
    account = await session.get(VpnAccount, service.id)
    if account is None:
        return ProvisionResult("error", "vpn account row missing")
    panel = await session.get(Panel, account.panel_id) if account.panel_id else None
    if panel is None:
        return ProvisionResult("no_panel")
    now = utcnow()
    # Nova panels let the admin pick delivery mode (xray / openvpn / wireguard) on each product.
    # The choice rides along in `spec.extras` so NovaClient can route create/get/renew/delete
    # to the right endpoint without leaking the plumbing into XuiClient.
    extras: dict[str, Any] = {}
    if panel.type == "nova":
        if nova_delivery:
            extras["nova_delivery"] = nova_delivery.lower()
        elif service.product_id:
            product = await session.get(Product, service.product_id)
            mode = ((product.specs or {}).get("nova_delivery") if product else None) or "xray"
            extras["nova_delivery"] = str(mode).lower()
    eff_gb: float = float(account.data_limit_gb or 0)
    eff_days: float = float(account.days or 0)
    if account.is_test:
        # Sub-1GB / sub-1day test accounts store fractional values in settings (VpnAccount columns are INT).
        _, t_gb, t_days = await test_config(app)
        if t_gb > 0 and (eff_gb == 0 or (t_gb < 1 and eff_gb <= 1)):
            eff_gb = t_gb
        if t_days > 0 and (eff_days == 0 or (t_days < 1 and eff_days <= 1)):
            eff_days = t_days
    spec = VpnUserSpec(
        username=account.username,
        data_limit_bytes=gb_to_bytes(eff_gb) if eff_gb > 0 else None,
        expire_at=now + timedelta(days=eff_days) if eff_days > 0 else None,
        user_limit=account.user_limit or 0,
        note=f"SpeedVipBot tg:{service.user_id} #{service.id}",
        extras=extras,
    )
    renamed_from: str | None = None
    try:
        client = get_client(panel, app)
        try:
            info = await _call(client.create_user(spec))
        except UserExists:
            if adopt_existing:
                # When the first attempt created the client on the panel but its response was lost
                # (common on Nova OpenVPN whose easy-rsa shell-out can take ~45 s and times out the
                # wrapper), the retry lands here with an empty account.panel_ref. Synthesize the
                # mode-specific marker so NovaClient.renew_user still picks the right endpoint
                # instead of falling back to the xray flow.
                panel_ref_hint = account.panel_ref
                if not panel_ref_hint and panel.type == "nova":
                    hint_mode = extras.get("nova_delivery")
                    if hint_mode == "openvpn":
                        panel_ref_hint = f"ovpn:{spec.username}"
                    elif hint_mode == "wireguard":
                        panel_ref_hint = f"wg:{spec.username}"
                info = await _call(
                    client.renew_user(
                        spec.username,
                        data_limit_bytes=spec.data_limit_bytes,
                        expire_at=spec.expire_at,
                        reset_usage=True,
                        panel_ref=panel_ref_hint,
                    )
                )
            else:
                # Never silently rename a buyer's config: if the chosen name clashes on the panel at
                # creation time, fail the order so the handler refunds and the buyer can try a
                # different name. "name_taken" is a distinct outcome so the UI doesn't suggest
                # waiting for a retry (which would never succeed against the same name).
                logger.info(
                    "VPN provisioning refused: username %s already exists on panel %s",
                    spec.username, panel.id,
                )
                return ProvisionResult("name_taken", "username already exists on the panel")
    except Exception as exc:  # PanelError, timeouts, unexpected client bugs: never lose the order
        logger.warning("VPN provisioning failed for service %s on panel %s: %r", service.id, panel.id, exc)
        return ProvisionResult("error", short_error(exc))
    if renamed_from:
        service.title = service.title.replace(renamed_from, account.username, 1)
    apply_info(service, account, info, now=now, fallback_expire=spec.expire_at)
    service.status = ServiceStatus.ACTIVE.value
    return ProvisionResult("ok", renamed_from=renamed_from)


async def renew_on_panel(
    app: App, session: AsyncSession, service: Service, account: VpnAccount, *, gb: int, days: int
) -> VpnUserInfo:
    """Apply a paid renewal on the panel (new absolute limits, usage reset). Raises on failure."""
    panel = await session.get(Panel, account.panel_id) if account.panel_id else None
    if panel is None:
        raise PanelError("no panel for this account")
    now = utcnow()
    expire_at = now + timedelta(days=days) if days else None
    client = get_client(panel, app)
    info = await _call(
        client.renew_user(
            account.username,
            data_limit_bytes=gb_to_bytes(gb) if gb else None,
            expire_at=expire_at,
            reset_usage=True,
            panel_ref=account.panel_ref,
        )
    )
    apply_info(service, account, info, now=now, fallback_expire=expire_at)
    account.data_limit_gb = gb
    account.days = days
    service.status = ServiceStatus.ACTIVE.value
    reset_reminders(service)
    return info


@dataclass
class SyncResult:
    info: VpnUserInfo | None
    error: str | None = None  # no_panel | not_found | unreachable
    event: str | None = None  # usage | limited | disabled | expired | reactivated


def apply_sync(service: Service, account: VpnAccount, info: VpnUserInfo, now: datetime) -> str | None:
    """Store live panel data; returns the event worth telling the user about (or None)."""
    account.used_bytes = max(0, int(info.used_bytes or 0))
    if info.sub_url:
        account.sub_url = info.sub_url
    if info.links:
        account.links = list(info.links)
    if info.panel_ref and not account.panel_ref:
        account.panel_ref = info.panel_ref
    account.last_synced_at = now
    if info.expire_at is not None:
        if service.expires_at is None or abs(info.expire_at - service.expires_at) > timedelta(hours=1):
            if service.expires_at is not None and info.expire_at > service.expires_at + timedelta(days=1):
                service.reminders_sent = []  # extended on the panel: remind again before the new date
            service.expires_at = info.expire_at

    limit = info.data_limit_bytes
    status = (info.status or "").lower()
    used_up = bool(limit) and account.used_bytes >= limit
    if service.status == ServiceStatus.ACTIVE.value:
        if status == "limited" or used_up:
            service.status = ServiceStatus.EXPIRED.value
            return "limited"
        if status == "disabled":
            service.status = ServiceStatus.EXPIRED.value
            return "disabled"
        if status == "expired":
            if service.expires_at is not None and service.expires_at <= now + timedelta(hours=1):
                return None  # the foundation expiry job announces time-based expiry
            service.status = ServiceStatus.EXPIRED.value
            return "expired"
        if limit and not service.notified_usage and account.used_bytes >= limit * USAGE_WARN_RATIO:
            service.notified_usage = True
            return "usage"
        return None
    if (
        service.status == ServiceStatus.EXPIRED.value
        and status in ("active", "on_hold")
        and not used_up
        and (service.expires_at is None or service.expires_at > now)
    ):
        service.status = ServiceStatus.ACTIVE.value
        return "reactivated"
    return None


async def fetch_info(app: App, panel: Panel, account: VpnAccount) -> VpnUserInfo:
    client = get_client(panel, app)
    return await _call(client.get_user(account.username, panel_ref=account.panel_ref))


async def sync_service(app: App, session: AsyncSession, service: Service, account: VpnAccount) -> SyncResult:
    panel = await session.get(Panel, account.panel_id) if account.panel_id else None
    if panel is None:
        return SyncResult(None, "no_panel")
    try:
        info = await fetch_info(app, panel, account)
    except UserNotFound:
        return SyncResult(None, "not_found")
    except Exception as exc:
        logger.info("VPN sync failed for service %s: %r", service.id, exc)
        return SyncResult(None, "unreachable")
    return SyncResult(info, None, apply_sync(service, account, info, utcnow()))


async def fail_and_refund(session: AsyncSession, service: Service, *, reason: str) -> int:
    """Final delivery failure: refund the purchase once, mark FAILED, restore stock, free the name."""
    locked = (
        await session.execute(select(Service).where(Service.id == service.id).with_for_update())
    ).scalar_one()
    if locked.status != ServiceStatus.PENDING.value:
        return 0
    invoice = (
        await session.execute(
            select(Invoice)
            .where(
                Invoice.service_id == locked.id,
                Invoice.kind == InvoiceKind.PURCHASE.value,
                Invoice.status == InvoiceStatus.PAID.value,
            )
            .order_by(Invoice.id)
            .limit(1)
            .with_for_update()
        )
    ).scalar_one_or_none()
    refunded = (
        await session.execute(
            select(func.count())
            .select_from(Invoice)
            .where(Invoice.service_id == locked.id, Invoice.kind == InvoiceKind.REFUND.value)
        )
    ).scalar_one()
    amount = 0
    if invoice is not None and not refunded:
        refund_invoice = await purchase.refund(session, invoice, reason=reason)
        amount = refund_invoice.amount if refund_invoice else 0
    locked.status = ServiceStatus.FAILED.value
    account = await session.get(VpnAccount, locked.id)
    if account is not None and "~" not in account.username:
        account.username = f"{account.username}~{locked.id}"[:64]
    if locked.product_id:
        product = (
            await session.execute(select(Product).where(Product.id == locked.product_id).with_for_update())
        ).scalar_one_or_none()
        if product is not None and product.stock is not None:
            product.stock += 1
    await session.flush()
    return amount


# ---------------------------------------------------------------- delivery / notifications


async def describe_plan(session: AsyncSession, service: Service, account: VpnAccount) -> tuple[str, str | None]:
    """(plan title, category title) of a VPN service for screens."""
    if account.is_test:
        return texts.TEST_PLAN_TITLE, None
    product = await session.get(Product, service.product_id) if service.product_id else None
    if product is not None and not account.custom:
        category = await session.get(Category, product.category_id) if product.category_id else None
        return product.title, category.title if category else None
    if account.custom:
        return (
            texts.CUSTOM_PLAN_TITLE.format(gb=fmt_volume(account.data_limit_gb), days=fmt_duration(account.days)),
            None,
        )
    plan = service.title.split(" · ", 1)[-1]
    return plan, None


async def panel_name(session: AsyncSession, panel_id: int | None) -> str:
    panel = await session.get(Panel, panel_id) if panel_id else None
    return panel.name if panel is not None else texts.ADMIN_UNKNOWN_PANEL


def plan_label(plan: str, category: str | None) -> str:
    return f"{plan} ({category})" if category else plan


def is_config_file_marker(raw: str) -> bool:
    """Whether a `links[]` entry is a packed config file rather than a share link.

    Nova OpenVPN / WireGuard sales store the whole .ovpn or .conf body in `links[]` behind a
    `file:…;base64,` marker. Those are several KB long and are not links: shown as one they push
    the service screen past Telegram's 4096-character message limit, and the screen fails to
    render at all."""
    from app.services.panels.nova import OPENVPN_FILE_PREFIX, WG_FILE_PREFIX

    return raw.startswith(OPENVPN_FILE_PREFIX) or raw.startswith(WG_FILE_PREFIX)


def share_links(account: VpnAccount) -> list[str]:
    """`account.links[]` without the packed config files — what can be shown or copied."""
    return [link for link in (account.links or []) if not is_config_file_marker(link)]


def config_files(account: VpnAccount) -> list[tuple[str, bytes]]:
    """`(filename, payload)` of every config file stored on the account, for (re-)delivery."""
    from app.services.panels.nova import unpack_openvpn_file, unpack_wireguard_file

    files: list[tuple[str, bytes]] = []
    for raw in account.links or []:
        unpacked = unpack_openvpn_file(raw) or unpack_wireguard_file(raw)
        if unpacked is not None:
            files.append(unpacked)
    return files


def is_config_capable(account: VpnAccount) -> bool:
    """Whether the service hands out a config file (OpenVPN / WireGuard) — so the «get the config
    file» button belongs on its screens. True when a file is already stored, or when the delivery
    mode produces one (it is then fetched live from the panel on demand)."""
    return bool(config_files(account)) or _nova_mode_of(account) in ("openvpn", "wireguard")


async def deliver_config_files(
    app: App, session: AsyncSession, service: Service, account: VpnAccount
) -> list[tuple[str, bytes]]:
    """Config files to (re-)send: the stored ones, or — when none are cached yet (e.g. a WireGuard
    account whose .conf was never persisted) — fetched live from the panel and persisted so the
    next tap is instant. Returns `[]` only when the panel has nothing to offer."""
    files = config_files(account)
    if files or not account.panel_id or _nova_mode_of(account) not in ("openvpn", "wireguard"):
        return files
    await session.commit()  # release row locks before the slow panel call
    with contextlib.suppress(Exception):
        await sync_service(app, session, service, account)
    return config_files(account)


def service_link(account: VpnAccount) -> str | None:
    """The subscription link to show the buyer, or None when the service has none."""
    if account.sub_url and not is_config_file_marker(account.sub_url):
        if _nova_mode_of(account) == "openvpn" and not str(account.panel_ref or "").startswith("ovpn:inb:"):
            from app.services.panels.nova import format_openvpn_sub_url

            return format_openvpn_sub_url(account.sub_url) or account.sub_url
        return account.sub_url
    links = share_links(account)
    return links[0] if links else None


def qr_lines(app: App, service: Service, account: VpnAccount, label: str) -> list[str]:
    """Persian info lines printed on the designed QR card."""
    expiry = jdate(service.expires_at, app.config.tz) if service.expires_at else texts.UNLIMITED
    limits = texts.QR_LINE_LIMITS.format(volume=fmt_volume(account.data_limit_gb), duration=fmt_duration(account.days))
    return [
        texts.QR_LINE_SERVICE.format(username=display_username(account), category=label),
        _words(limits),
        _words(texts.QR_LINE_EXPIRY.format(expiry=expiry)),
    ]


async def enqueue_retry(app: App, service_id: int, attempt: int) -> bool:
    """Schedule delivery retry `attempt` (1..MAX_DELIVERY_ATTEMPTS) for a PENDING service."""
    return await app.enqueue(
        "vpn_retry_delivery",
        service_id,
        attempt=attempt,
        _defer_by=timedelta(minutes=RETRY_DELAYS_MIN.get(attempt, 5)),
        _job_id=f"vpn-retry-{service_id}-{attempt}",
    )


@dataclass
class Delivery:
    text: str
    photo: bytes | None
    markup: InlineKeyboardMarkup
    # `(payload, filename)` for a document-based delivery (Nova OpenVPN / WireGuard): the caller
    # sends the file with `text` as its caption instead of a photo + separate document pair, so
    # the buyer sees one atomic message with both the config file and the service card.
    document: tuple[bytes, str] | None = None


def _parse_ovpn_fields(body: str) -> dict[str, str]:
    """Pull the four display fields out of an .ovpn profile: server host, port, protocol, and the
    stored credentials (which our NovaClient writes into the comment header on creation)."""
    server, port, proto, user, pw = "-", "-", "-", "", ""
    for raw in body.splitlines():
        line = raw.strip()
        if line.startswith("remote "):
            parts = line.split()
            if len(parts) >= 2:
                server = parts[1]
            if len(parts) >= 3 and parts[2].isdigit():
                port = parts[2]
        elif line.startswith("proto "):
            proto = line.split(None, 1)[1].strip()
        elif line.startswith("# username:"):
            user = line.split(":", 1)[1].strip()
        elif line.startswith("# password:"):
            pw = line.split(":", 1)[1].strip()
    return {"server": server, "port": port, "proto": proto, "user": user, "password": pw}


def _nova_mode_of(account: VpnAccount) -> str:
    """Pick the Nova delivery template from the `VpnAccount.panel_ref` prefix set at creation."""
    from app.services.panels.nova import OVPN_PANEL_REF_PREFIX

    ref = str(account.panel_ref or "")
    if ref.startswith(OVPN_PANEL_REF_PREFIX):
        return "openvpn"
    if ref.startswith(texts.WG_PANEL_REF_PREFIX):
        return "wireguard"
    return "xray"


def _openvpn_file_body(account: VpnAccount) -> str | None:
    """Decode the stored .ovpn body from `account.links[]` (first file marker wins)."""
    from app.services.panels.nova import unpack_openvpn_file

    for raw in account.links or []:
        unpacked = unpack_openvpn_file(raw)
        if unpacked is not None:
            _, payload = unpacked
            return payload.decode("utf-8", errors="ignore")
    return None


def user_display(user: User | None, fallback_id: int) -> str:
    if user is None:
        return str(fallback_id)
    if user.full_name and user.username:
        return f"{user.full_name} (@{user.username})"
    if user.username:
        return f"@{user.username}"
    return user.full_name or str(user.id)


async def build_delivery(
    app: App,
    bot: Bot,
    session: AsyncSession,
    service: Service,
    *,
    category: str | None = None,
    renamed_from: str | None = None,
    invoice_code: str | None = None,
    gift_from: str | None = None,
) -> Delivery:
    """The "your service is ready" screen: details + subscription link + the designed QR card.

    Nova-X Panel products deliver via per-mode templates (OpenVPN / WireGuard with their own
    credentials and files), the rest keep the generic xray template with the QR card."""
    account = await session.get(VpnAccount, service.id)
    assert account is not None
    plan, plan_category = await describe_plan(session, service, account)
    category = category or plan_category
    expiry = jdate(service.expires_at, app.config.tz) if service.expires_at else texts.UNLIMITED
    link = service_link(account)
    extra = ""
    if renamed_from:
        extra += texts.DELIVERY_RENAMED.format(old=esc(renamed_from), new=esc(account.username))
    if invoice_code:
        extra += texts.DELIVERY_PAID.format(code=esc(invoice_code))

    gift_banner = texts.GIFT_BANNER.format(sender=esc(gift_from)) if gift_from else ""
    mode = _nova_mode_of(account)
    if mode in ("openvpn", "wireguard"):
        from app.services.panels.nova import unpack_openvpn_file, unpack_wireguard_file

        unpacker = unpack_openvpn_file if mode == "openvpn" else unpack_wireguard_file
        document: tuple[bytes, str] | None = None
        for raw in account.links or []:
            unpacked = unpacker(raw)
            if unpacked is not None:
                filename, payload = unpacked
                document = (payload, filename)
                break
        # Server location: the category carries the admin's chosen flag + title. The hard-coded
        # "🇺🇸 OpenVPN" wasn't a real location and misled Iranian buyers; we now show whatever
        # the admin named the category.
        location_text = f"{category or ''}".strip() or texts.NONE
        if mode == "openvpn":
            fields = _parse_ovpn_fields(_openvpn_file_body(account) or "")
            text = gift_banner + texts.DELIVERY_NOVA_OVPN.format(
                username=esc(account.username),
                plan=esc(plan_label(plan, category)),
                location=esc(location_text),
                volume=fmt_volume(account.data_limit_gb),
                used=fmt_used(account),
                remaining=fmt_remaining(account),
                duration=fmt_duration(account.days),
                expiry=expiry,
                server=esc(fields["server"]),
                port=esc(fields["port"]),
                proto=esc(fields["proto"]),
                password=esc(fields["password"] or "—"),
                link_block=f"\n{texts.DELIVERY_LINK.format(link=esc(link))}" if link else "",
            )
        else:
            text = gift_banner + texts.DELIVERY_NOVA_WG.format(
                username=esc(account.username),
                plan=esc(plan_label(plan, category)),
                location=esc(location_text),
                volume=fmt_volume(account.data_limit_gb),
                used=fmt_used(account),
                remaining=fmt_remaining(account),
                duration=fmt_duration(account.days),
                expiry=expiry,
                link_block=texts.DELIVERY_LINK.format(link=esc(link)) if link else texts.DELIVERY_NO_LINK,
            )
        return Delivery(
            text,
            None,
            keyboards.delivered(service.id, link, has_config_file=is_config_capable(account)),
            document=document,
        )

    disp_gb: float = float(account.data_limit_gb or 0)
    disp_days: float = float(account.days or 0)
    if account.is_test and (disp_gb == 0 or disp_days == 0):
        _, t_gb, t_days = await test_config(app)
        if disp_gb == 0 and t_gb > 0:
            disp_gb = t_gb
        if disp_days == 0 and t_days > 0:
            disp_days = t_days
    values = {
        "title": texts.DELIVERY_TITLE_TEST if account.is_test else texts.DELIVERY_TITLE,
        "username": esc(account.username),
        "plan": esc(plan_label(plan, category)),
        "volume": fmt_volume(disp_gb),
        "duration": fmt_duration(disp_days),
        "expiry": expiry,
        "extra": extra,
        "link_block": texts.DELIVERY_LINK.format(link=esc(link)) if link else texts.DELIVERY_NO_LINK,
        "apps": texts.APPS_HINT,
    }
    text = gift_banner + texts.DELIVERY.format(**values)
    if len(text) > CAPTION_LIMIT:
        text = gift_banner + texts.DELIVERY.format(**{**values, "apps": ""}).rstrip()
    photo: bytes | None = None
    if link and len(text) <= CAPTION_LIMIT:
        try:
            photo = await subscription_qr(app, bot, link, lines=qr_lines(app, service, account, category or plan))
        except Exception:
            logger.exception("Could not render the QR card for service %s", service.id)
    return Delivery(
        text, photo, keyboards.delivered(service.id, link, has_config_file=is_config_capable(account))
    )


async def send_attachments(bot: Bot, chat_id: int, account: VpnAccount) -> None:
    """Send config files (`file:openvpn:…` or `file:wireguard:…` markers inside `account.links[]`)
    as Telegram documents. Only used when the delivery itself was a plain message (Xray mode); the
    Nova OpenVPN / WireGuard templates ship the file as the message document itself via
    `Delivery.document` and `send_delivery_to()`."""
    from aiogram.types import BufferedInputFile

    from app.services.panels.nova import unpack_openvpn_file, unpack_wireguard_file

    for raw in list(account.links or []):
        ovpn = unpack_openvpn_file(raw)
        if ovpn is not None:
            filename, payload = ovpn
            caption = texts.DELIVERY_OPENVPN_FILE
        else:
            wg = unpack_wireguard_file(raw)
            if wg is None:
                continue
            filename, payload = wg
            caption = texts.DELIVERY_WIREGUARD_FILE
        with contextlib.suppress(Exception):
            await bot.send_document(
                chat_id,
                BufferedInputFile(payload, filename=filename),
                caption=caption,
            )


async def send_delivery_to(bot: Bot, chat_id: int, delivery: Delivery) -> bool:
    """Send a prepared Delivery to a chat. Returns True if delivered, False if chat unreachable."""
    from aiogram.types import BufferedInputFile

    from app.services.notify import safe_send

    if delivery.document is not None:
        payload, filename = delivery.document
        with contextlib.suppress(Exception):
            await bot.send_document(
                chat_id,
                BufferedInputFile(payload, filename=filename),
                caption=delivery.text,
                reply_markup=delivery.markup,
                parse_mode="HTML",
            )
            return True
        # Falls back to a plain message on any Telegram-side failure (caption too long, file size, …)
    return (await safe_send(bot, chat_id, delivery.text, delivery.markup, photo=delivery.photo)) is not None


async def purchase_invoice(session: AsyncSession, service: Service) -> Invoice | None:
    row = await session.execute(
        select(Invoice)
        .where(Invoice.service_id == service.id, Invoice.kind == InvoiceKind.PURCHASE.value)
        .order_by(Invoice.id)
        .limit(1)
    )
    return row.scalar_one_or_none()


async def send_delivery(app: App, bot: Bot, session: AsyncSession, service: Service) -> int | None:
    """Deliver from a background job (no screen to edit). Returns payer_id if this was a gift."""
    invoice = await purchase_invoice(session, service)
    gift_from: str | None = None
    payer_id: int | None = None
    if invoice is not None and invoice.user_id != service.user_id:
        payer_id = invoice.user_id
        buyer = await session.get(User, payer_id)
        gift_from = user_display(buyer, payer_id)
    delivery = await build_delivery(
        app,
        bot,
        session,
        service,
        invoice_code=invoice.code if invoice else None,
        gift_from=gift_from,
    )
    delivered = await send_delivery_to(bot, service.user_id, delivery)
    if delivered and delivery.document is None:
        account = await session.get(VpnAccount, service.id)
        if account is not None:
            await send_attachments(bot, service.user_id, account)
    return payer_id


async def purchase_code(session: AsyncSession, service: Service) -> str | None:
    row = await session.execute(
        select(Invoice.code)
        .where(Invoice.service_id == service.id, Invoice.kind == InvoiceKind.PURCHASE.value)
        .order_by(Invoice.id)
        .limit(1)
    )
    return row.scalar_one_or_none()


async def deliver_manual(session: AsyncSession, service: Service, account: VpnAccount, *, raw: str | None = None) -> None:
    """Activate a manually-delivered VPN order: start its period and (if a URL was sent) store it."""
    now = utcnow()
    days = account.days or 0
    service.expires_at = (now + timedelta(days=days)) if days else None
    service.status = ServiceStatus.ACTIVE.value
    if raw:
        url = next((w for w in raw.split() if w.startswith(("http://", "https://", "vless://", "vmess://", "trojan://", "ss://"))), None)
        if url and url.startswith(("http://", "https://")):
            account.sub_url = url[:2048]
        links = list(account.links or [])
        if raw.strip() and raw.strip() not in links:
            links.append(raw.strip()[:4096])
            account.links = links
    reset_reminders(service)


async def notify_sale(
    bot: Bot,
    app: App,
    user: User,
    order: Order,
    placed: PlacedOrder,
    status_line: str,
    *,
    manual: bool = False,
    recipient: User | None = None,
) -> None:
    from app.keyboards.admin_vpn import deliver_kb

    invoice = placed.invoice
    if order.gift_to:
        status_line += texts.ADMIN_SALE_GIFT.format(
            recipient=esc(user_display(recipient, order.gift_to)),
            recipient_id=order.gift_to,
        )
    await notify_admins(
        bot,
        app,
        texts.ADMIN_SALE.format(time=jdatetime_str(datetime.now(timezone.utc), app.config.tz),
            user=esc(user.mention),
            user_id=user.id,
            plan=esc(order.plan_label),
            username=esc(placed.account.username),
            service_id=placed.service.id,
            amount=money(invoice.amount if invoice else 0),
            code=invoice.code if invoice else "—",
            status=status_line,
        ),
        deliver_kb(placed.service.id) if manual else None,
    )


async def notify_referral(bot: Bot, result: purchase.CheckoutResult | None) -> None:
    if result is not None and result.referrer_id and result.referral_amount:
        await safe_send(bot, result.referrer_id, texts.REFERRAL_REWARD.format(amount=money(result.referral_amount)))


__all__ = [
    "MAX_DELIVERY_ATTEMPTS",
    "CustomConfig",
    "Delivery",
    "Order",
    "OrderError",
    "PlacedOrder",
    "ProvisionResult",
    "SyncResult",
    "UsernameTaken",
    "apply_sync",
    "build_delivery",
    "custom_config",
    "fail_and_refund",
    "get_client",
    "load_order",
    "place_order",
    "provision",
    "renew_on_panel",
    "resolve_panel",
    "sync_service",
]

