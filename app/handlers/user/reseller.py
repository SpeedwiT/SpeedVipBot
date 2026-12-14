"""Reseller panel: products, purchase (automatic delivery through the panel API with a manual
fallback), "my accounts" (ServiceCB kind='reseller') and renewal. Entry point: MenuCB(action='reseller').

Automatic delivery: when the product points to an active Marzban/Pasarguard panel, an admin
(reseller) account is created with `PanelClient.create_admin()` right after payment. If that is not
possible (no panel, NotSupported, UserExists after retries, any PanelError/timeout) the order stays
PENDING and the admins get a notification with "deliver" (manual FSM) and "retry automatic" buttons.
The helpers here are shared with `app.handlers.admin.reseller`.

Owner: feature D.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, PanelType, ProductKind, ServiceStatus
from app.db.models import Invoice, Panel, Product, ResellerAccount, Service, User
from app.filters import IsPrivate
from app.keyboards import reseller as kb
from app.keyboards.common import MenuCB, ServiceCB, insufficient_balance
from app.services.expiry import reset_reminders
from app.services.notify import notify_admins, safe_send
from app.services.panels import base as panel_base
from app.services.panels.base import AdminAccount, AdminUsage, NotSupported, PanelClient, PanelError, UserExists
from app.services.purchase import DiscountError, InsufficientBalance, Quote, checkout, create_service, quote_price
from app.services.settings import K
from app.states.reseller import ResellerBuy, ResellerRenew, ResellerTest
from app.texts import common
from app.texts import reseller as texts
from app.ui import rich as rich_ui
from app.ui.screen import render
from app.utils.codes import random_password, random_username, valid_username
from app.utils.jalali import jdate, jdatetime_str, remaining_days
from app.utils.text import esc, fit, gb, gb_to_bytes, money, num, to_en_digits

logger = logging.getLogger(__name__)

router = Router(name="user.reseller")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

R = kb.ResellerCB
KIND = ProductKind.RESELLER
PAGE = 10
AUTO_PANEL_TYPES = frozenset({PanelType.MARZBAN.value, PanelType.PASARGUARD.value, PanelType.HMPANEL.value, PanelType.NOVA.value})
USAGE_TIMEOUT = 30  # seconds for reading a reseller's live usage
GIB = 1024**3
API_TIMEOUT = 90  # seconds for one create_admin call (HMPanel may take up to 60 s, then a lookup)
USERNAME_RETRIES = 2  # extra random usernames tried when the panel says the username exists
DELIVERY_LOCK = "vipbot:reseller:deliver:{id}"
DELIVERY_LOCK_TTL = 4 * API_TIMEOUT
BUY_LOCK = "vipbot:reseller:buy:{id}"


# ======================================================================= small helpers


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def acquire_lock(app: App, key: str, ttl: int) -> bool:
    """Short Redis lock against double clicks / concurrent admins. Fails open if Redis is down
    (row locks and state checks still protect the data)."""
    try:
        return bool(await app.redis.set(key, "1", nx=True, ex=ttl))
    except Exception:
        logger.warning("Redis lock %s unavailable", key, exc_info=True)
        return True


async def release_lock(app: App, key: str) -> None:
    with contextlib.suppress(Exception):
        await app.redis.delete(key)


async def lock_held(app: App, key: str) -> bool:
    try:
        return bool(await app.redis.exists(key))
    except Exception:  # noqa: BLE001  # Redis down: rely on row locks
        return False


def valid_url(value: str | None) -> str | None:
    """Return the URL if it is a usable http(s) address (for url buttons), else None."""
    if not value:
        return None
    value = value.strip()
    if len(value) > 256 or any(ch.isspace() for ch in value):
        return None
    try:
        parsed = urlsplit(value)
        parsed.port  # noqa: B018  # raises ValueError for an invalid port
    except ValueError:
        return None
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    return value


def product_specs(product: Product | None) -> tuple[int, int, str]:
    """(traffic_gb, users, panel_type label) from Product.specs; 0 means unlimited."""
    specs = (product.specs if product is not None else None) or {}

    def as_int(value: object) -> int:
        try:
            return max(0, int(value))  # type: ignore[call-overload]
        except (TypeError, ValueError):
            return 0

    return as_int(specs.get("traffic_gb")), as_int(specs.get("users")), str(specs.get("panel_type") or "")


def fmt_traffic(value: int) -> str:
    return gb(value) if value else texts.UNLIMITED


def fmt_users(value: int) -> str:
    return texts.USERS_FMT.format(n=num(value)) if value else texts.UNLIMITED


def fmt_days(value: int) -> str:
    return texts.DAYS_FMT.format(n=num(value)) if value else texts.UNLIMITED


def fmt_expiry(app: App, expires_at: datetime | None) -> str:
    return jdate(expires_at, app.config.tz) if expires_at else texts.UNLIMITED


def decrypt_password(app: App, account: ResellerAccount) -> str | None:
    try:
        return app.cipher.decrypt(account.password_enc) if account.password_enc else None
    except ValueError:
        logger.error("Cannot decrypt reseller password of service %s", account.service_id)
        return None


async def describe_user(session: AsyncSession, user_id: int) -> str:
    row = await session.get(User, user_id)
    if row is None:
        return f"<code>{user_id}</code>"
    handle = f" @{esc(row.username)}" if row.username else ""
    return f"{esc(row.full_name or '—')}{handle} (<code>{row.id}</code>)"


async def usable_panel(session: AsyncSession, panel_id: int | None) -> Panel | None:
    """The panel if it can create admin accounts right now (active Marzban/Pasarguard)."""
    if panel_id is None:
        return None
    panel = await session.get(Panel, panel_id)
    if panel is None or not panel.is_active or panel.type not in AUTO_PANEL_TYPES:
        return None
    return panel


async def auto_panel(session: AsyncSession, product: Product) -> Panel | None:
    return await usable_panel(session, product.panel_id)


async def load_order(
    session: AsyncSession, service_id: int, *, lock: bool = False
) -> tuple[Service | None, ResellerAccount | None]:
    """Fresh copies of a reseller service and its account row (optionally row-locked)."""
    query = select(Service).where(Service.id == service_id, Service.kind == KIND.value)
    if lock:
        query = query.with_for_update()
    service = (await session.execute(query.execution_options(populate_existing=True))).scalar_one_or_none()
    if service is None:
        return None, None
    account_query = select(ResellerAccount).where(ResellerAccount.service_id == service_id)
    if lock:
        account_query = account_query.with_for_update()
    account = (
        await session.execute(account_query.execution_options(populate_existing=True))
    ).scalar_one_or_none()
    return service, account


async def purchase_invoice(session: AsyncSession, service_id: int) -> Invoice | None:
    return (
        await session.execute(
            select(Invoice)
            .where(
                Invoice.service_id == service_id,
                Invoice.kind == InvoiceKind.PURCHASE.value,
                Invoice.status == InvoiceStatus.PAID.value,
            )
            .order_by(Invoice.id)
            .limit(1)
        )
    ).scalar_one_or_none()


def start_period(service: Service, now: datetime) -> None:
    """The paid period starts at delivery: move expires_at forward by the time the order waited."""
    if service.expires_at is None or service.created_at is None:
        return
    waited = now - service.created_at
    if waited > timedelta(minutes=1):
        service.expires_at = service.expires_at + waited


async def username_taken(session: AsyncSession, panel_id: int, username: str) -> bool:
    return bool(
        (
            await session.execute(
                select(
                    exists().where(
                        ResellerAccount.panel_id == panel_id,
                        ResellerAccount.username == username,
                        ResellerAccount.service_id == Service.id,
                        Service.status != ServiceStatus.CANCELLED.value,
                    )
                )
            )
        ).scalar()
    )


def _alternative_username(base: str) -> str:
    stem = base[:27].rstrip("_")
    candidate = f"{stem}{secrets.randbelow(90000) + 10000}"
    return candidate if valid_username(candidate) else random_username(10)


# ======================================================================= automatic delivery


@dataclass
class AutoResult:
    ok: bool
    reason: str = ""  # HTML-safe Persian reason for admins
    busy: bool = False  # another delivery of this order is running
    closed: bool = False  # delivered / cancelled meanwhile
    password: str = ""  # plain password for the delivery message (stored encrypted only)
    panel_name: str = ""


async def _create_admin(
    client: PanelClient,
    username: str,
    password: str,
    data_limit: int | None,
    users_limit: int | None,
    expire_at: datetime | None = None,
) -> AdminAccount:
    candidates = [username] + [_alternative_username(username) for _ in range(USERNAME_RETRIES)]
    last: UserExists | None = None
    for name in candidates:
        try:
            return await asyncio.wait_for(
                client.create_admin(name, password, data_limit_bytes=data_limit, users_limit=users_limit,
                                    expire_at=expire_at),
                timeout=API_TIMEOUT,
            )
        except UserExists as exc:
            last = exc
    assert last is not None
    raise last


async def _discard_admin(client: PanelClient, username: str) -> None:
    """Best effort: remove an admin account we created but could not hand over."""
    try:
        await asyncio.wait_for(client.delete_admin(username), timeout=API_TIMEOUT)
    except Exception:
        logger.warning("Could not delete orphan reseller admin %s", username, exc_info=True)


async def deliver_automatically(
    app: App, session: AsyncSession, service_id: int, *, admin_id: int | None = None
) -> AutoResult:
    """Create the reseller's admin account on the panel and activate the order.

    Commits the session. Never raises for panel problems: the result tells why it did not work.
    """
    key = DELIVERY_LOCK.format(id=service_id)
    if not await acquire_lock(app, key, DELIVERY_LOCK_TTL):
        return AutoResult(False, reason=texts.DELIVERY_BUSY, busy=True)
    try:
        return await _deliver_automatically(app, session, service_id, admin_id)
    finally:
        await release_lock(app, key)


async def _deliver_automatically(
    app: App, session: AsyncSession, service_id: int, admin_id: int | None
) -> AutoResult:
    service, account = await load_order(session, service_id)
    if service is None or account is None or account.delivered_at is not None or service.status != ServiceStatus.PENDING:
        return AutoResult(False, reason=texts.NOT_PENDING, closed=True)
    product = await session.get(Product, service.product_id) if service.product_id else None
    panel_id = account.panel_id or (product.panel_id if product is not None else None)
    panel = await session.get(Panel, panel_id) if panel_id else None
    if panel is None:
        return AutoResult(False, reason=texts.REASON_NO_PANEL)
    panel_name = esc(panel.name)
    if not panel.is_active:
        return AutoResult(False, reason=texts.REASON_PANEL_INACTIVE.format(panel=panel_name))
    if panel.type not in AUTO_PANEL_TYPES:
        return AutoResult(False, reason=texts.REASON_NOT_SUPPORTED.format(panel=panel_name))
    if product is None:
        return AutoResult(False, reason=texts.REASON_PRODUCT_GONE)

    traffic_gb, users, _ = product_specs(product)
    days = product.days or 0
    expire_at = datetime.now(timezone.utc) + timedelta(days=days) if days > 0 else None
    username = account.username if account.username and valid_username(account.username) else random_username()
    chosen = decrypt_password(app, account) if account.password_enc else None
    password = chosen if chosen and valid_panel_password(chosen, panel.type) else random_password()
    await session.commit()  # never keep a transaction (and row locks) open during the API call

    client: PanelClient | None = None
    try:
        client = panel_base.get_client(panel, app)
        created = await _create_admin(
            client, username, password, gb_to_bytes(traffic_gb) if traffic_gb else None, users or None, expire_at
        )
    except NotSupported:
        return AutoResult(False, reason=texts.REASON_NOT_SUPPORTED.format(panel=panel_name))
    except UserExists:
        return AutoResult(False, reason=texts.REASON_USER_EXISTS)
    except TimeoutError:
        return AutoResult(False, reason=texts.REASON_TIMEOUT.format(panel=panel_name))
    except PanelError as exc:
        logger.warning("Reseller auto delivery failed on panel %s: %s", panel.id, exc)
        error = fit(str(exc) or type(exc).__name__, 200)
        return AutoResult(False, reason=texts.REASON_PANEL_ERROR.format(panel=panel_name, error=esc(error)))
    except Exception as exc:
        logger.exception("Reseller auto delivery crashed on panel %s", panel.id)
        return AutoResult(False, reason=texts.REASON_PANEL_ERROR.format(panel=panel_name, error=esc(type(exc).__name__)))

    final_password = created.password or password
    try:
        service, account = await load_order(session, service_id, lock=True)
        if (
            service is None
            or account is None
            or account.delivered_at is not None
            or service.status != ServiceStatus.PENDING
        ):
            await session.commit()
            await _discard_admin(client, created.username)
            return AutoResult(False, reason=texts.NOT_PENDING, closed=True)
        now = utcnow()
        account.panel_id = panel.id
        account.auto = True
        account.panel_url = (valid_url(created.login_url) or panel.base_url)[:256]
        account.username = created.username
        account.password_enc = app.cipher.encrypt(final_password)
        account.delivered_at = now
        account.delivered_by = admin_id
        start_period(service, now)
        service.status = ServiceStatus.ACTIVE.value
        await session.commit()
    except Exception:
        logger.exception("Could not store the automatically created reseller account of service %s", service_id)
        await session.rollback()
        await _discard_admin(client, created.username)
        return AutoResult(False, reason=texts.REASON_INTERNAL)
    return AutoResult(True, password=final_password, panel_name=panel.name)


async def credentials_text(
    app: App,
    session: AsyncSession,
    service: Service,
    account: ResellerAccount,
    *,
    title_line: str,
    password: str | None = None,
    code: str | None = None,
) -> str:
    product = await session.get(Product, service.product_id) if service.product_id else None
    traffic, users, _ = product_specs(product)
    if password is None:
        password = decrypt_password(app, account) or texts.NO_VALUE
    return texts.CREDENTIALS.format(
        title_line=title_line,
        product=esc(service.title),
        url=esc(account.panel_url or texts.NO_VALUE),
        username=esc(account.username or texts.NO_VALUE),
        password=esc(password),
        traffic=fmt_traffic(traffic) if product is not None else texts.NO_VALUE,
        users=fmt_users(users) if product is not None else texts.NO_VALUE,
        expires=fmt_expiry(app, service.expires_at),
        notes=texts.CREDENTIALS_NOTES.format(notes=esc(account.notes)) if account.notes else "",
        code_line=texts.CREDENTIALS_CODE.format(code=esc(code)) if code else "",
    )


async def notify_manual_order(bot: Bot, app: App, session: AsyncSession, service_id: int, reason: str) -> None:
    """Tell the admins that an order waits for manual delivery (with deliver / retry / reject)."""
    service, account = await load_order(session, service_id)
    if service is None or account is None:
        return
    product = await session.get(Product, service.product_id) if service.product_id else None
    traffic, users, _ = product_specs(product)
    invoice = await purchase_invoice(session, service.id)
    requested = (
        texts.VIEW_REQUESTED_USERNAME.format(username=esc(account.username))
        if account.username and account.delivered_at is None
        else ""
    )
    text = texts.NOTIFY_MANUAL.format(time=jdatetime_str(datetime.now(timezone.utc), app.config.tz), 
        id=service.id,
        user=await describe_user(session, service.user_id),
        title=esc(service.title),
        traffic=fmt_traffic(traffic),
        users=fmt_users(users),
        days=fmt_days(product.days if product is not None else 0),
        requested=requested,
        amount=money(service.price),
        code=esc(invoice.code if invoice else texts.NO_VALUE),
        reason=reason,
    )
    can_retry = bool(account.panel_id or (product is not None and product.panel_id))
    await notify_admins(bot, app, text, kb.notify_manual_kb(service.id, can_retry))


# ======================================================================= menu, info, shop


async def _pick_nova_test_panel(app: App, session: AsyncSession) -> Panel | None:
    panel_id = int(await app.settings.get(K.NOVA_TEST_PANEL_ID) or 0)
    if panel_id:
        p = await session.get(Panel, panel_id)
        if p is not None and p.type == PanelType.NOVA.value and p.is_active:
            return p
    return (
        await session.execute(
            select(Panel)
            .where(Panel.type == PanelType.NOVA.value, Panel.is_active.is_(True))
            .order_by(Panel.id)
            .limit(1)
        )
    ).scalar_one_or_none()


async def _has_nova_test(session: AsyncSession, user_id: int) -> bool:
    return bool(
        await session.scalar(
            select(
                exists().where(
                    Service.user_id == user_id,
                    Service.kind == KIND.value,
                    Service.price == 0,
                    Service.status != ServiceStatus.CANCELLED.value,
                )
            )
        )
    )


@router.callback_query(MenuCB.filter(F.action == "reseller"))
@router.callback_query(R.filter(F.action == "home"))
async def reseller_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.set_state(None)
    enabled = bool(await app.settings.get(K.NOVA_TEST_PANEL_ENABLED))
    nova_test = enabled and (await _pick_nova_test_panel(app, session)) is not None
    if await app.settings.get(K.RICH_UI_ENABLED):
        text = "\n\n".join([
            rich_ui.heading("💎 پنل نمایندگی"),
            rich_ui.kv_table([
                ("💎 نوع سرویس", "پنل اختصاصی نمایندگی"),
                ("⚡ نحوه تحویل", "خودکار و آنی (در پنل‌های متصل)"),
                ("🧪 اکانت تست نوا", "✅ فعال" if nova_test else "❌ غیرفعال"),
            ]),
            rich_ui.quote("اکانت ادمین پنل خود را بخرید، مدیریت کنید یا اکانت بسازید 👇"),
        ])
    else:
        text = texts.HOME
    await render(call, app, text, kb.home_kb(nova_test=nova_test))


@router.callback_query(R.filter(F.action == "test"))
async def nova_test_start(
    call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    if not await app.settings.get(K.NOVA_TEST_PANEL_ENABLED):
        await call.answer(texts.NOVA_TEST_DISABLED, show_alert=True)
        return
    if await _has_nova_test(session, user.id):
        await call.answer(texts.NOVA_TEST_ALREADY_USED, show_alert=True)
        return
    if await _pick_nova_test_panel(app, session) is None:
        await call.answer(texts.NOVA_TEST_UNAVAILABLE, show_alert=True)
        return
    gb = int(await app.settings.get(K.NOVA_TEST_PANEL_GB) or 0)
    days = int(await app.settings.get(K.NOVA_TEST_PANEL_DAYS) or 1)
    await state.set_state(ResellerTest.username)
    await render(
        call,
        app,
        texts.NOVA_TEST_ASK_USERNAME.format(gb=f"{gb} گیگابایت" if gb else "نامحدود", days=days),
        kb.test_username_kb(),
    )


async def _issue_nova_test(
    event: CallbackQuery | Message,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
    username: str,
    *,
    is_random: bool = False,
) -> None:
    if not await app.settings.get(K.NOVA_TEST_PANEL_ENABLED):
        await state.set_state(None)
        await render(event, app, texts.NOVA_TEST_DISABLED, kb.back_home_kb())
        return
    if await _has_nova_test(session, user.id):
        await state.set_state(None)
        await render(event, app, texts.NOVA_TEST_ALREADY_USED, kb.back_home_kb())
        return
    panel = await _pick_nova_test_panel(app, session)
    if panel is None:
        await state.set_state(None)
        await render(event, app, texts.NOVA_TEST_UNAVAILABLE, kb.back_home_kb())
        return
    gb = int(await app.settings.get(K.NOVA_TEST_PANEL_GB) or 0)
    days = int(await app.settings.get(K.NOVA_TEST_PANEL_DAYS) or 1)
    password = random_password()
    now = utcnow()
    expires_at = now + timedelta(days=days)
    data_limit_bytes = gb * (1024 ** 3) if gb > 0 else None
    client = panel_base.get_client(panel, app)

    acc: AdminAccount | None = None
    candidates = [username] + ([f"nt_{secrets.token_hex(4)}" for _ in range(4)] if is_random else [])
    for candidate in candidates:
        if await username_taken(session, panel.id, candidate):
            continue
        try:
            acc = await client.create_admin(candidate, password, data_limit_bytes=data_limit_bytes, expire_at=expires_at)
            break
        except UserExists:
            continue
        except PanelError as exc:
            logger.warning("Nova test panel create_admin failed on panel #%s: %s", panel.id, exc)
            await state.set_state(None)
            await render(event, app, f"{texts.NOVA_TEST_UNAVAILABLE}\n\n<code>{esc(str(exc)[:180])}</code>", kb.back_home_kb())
            return

    if acc is None:
        logger.warning("Nova test username_taken for panel #%s: %s", panel.id, username)
        await render(event, app, texts.NOVA_TEST_USERNAME_TAKEN, kb.test_username_kb())
        return

    service = await create_service(
        session,
        user_id=user.id,
        kind=KIND,
        title=fit(f"تست پنل نوا ({panel.name})", 128),
        price=0,
        status=ServiceStatus.ACTIVE,
        expires_at=expires_at,
    )
    account = ResellerAccount(
        service_id=service.id,
        panel_id=panel.id,
        auto=True,
        panel_url=acc.login_url,
        username=acc.username,
        password_enc=app.cipher.encrypt(acc.password),
        delivered_at=now,
    )
    session.add(account)
    await session.commit()
    await state.set_state(None)

    gb_text = f"{gb} گیگابایت" if gb else "نامحدود"
    msg_text = texts.NOVA_TEST_DELIVERED.format(
        url=esc(acc.login_url),
        username=esc(acc.username),
        password=esc(acc.password),
        gb=gb_text,
        days=days,
        expiry=jdate(expires_at, app.config.tz),
    )
    await render(event, app, msg_text, kb.view_service_kb(service.id))
    await notify_admins(
        bot,
        app,
        texts.NOVA_TEST_ADMIN_NOTIFY.format(
            user=await describe_user(session, user.id),
            user_id=user.id,
            panel=esc(panel.name),
            username=esc(acc.username),
            gb=gb_text,
            days=days,
        ),
    )


@router.message(ResellerTest.username, ~F.text.startswith("/"))
async def nova_test_username_input(
    message: Message, app: App, session: AsyncSession, state: FSMContext, user: User, bot: Bot
) -> None:
    raw = to_en_digits((message.text or "").strip())
    if not re.fullmatch(r"[A-Za-z0-9_]{3,24}", raw):
        await render(message, app, texts.NOVA_TEST_ERR_USERNAME, kb.test_username_kb())
        return
    await _issue_nova_test(message, app, session, state, user, bot, raw)


@router.callback_query(R.filter(F.action == "trand"))
async def nova_test_random_username(
    call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, user: User, bot: Bot
) -> None:
    if await state.get_state() != ResellerTest.username.state:
        await call.answer(common.EXPIRED_BUTTON, show_alert=True)
        return
    panel = await _pick_nova_test_panel(app, session)
    if panel is None:
        await state.set_state(None)
        await render(call, app, texts.NOVA_TEST_UNAVAILABLE, kb.back_home_kb())
        return
    username = f"nt_{secrets.token_hex(4)}"
    for _ in range(5):
        if not await username_taken(session, panel.id, username):
            break
        username = f"nt_{secrets.token_hex(4)}"
    await _issue_nova_test(call, app, session, state, user, bot, username, is_random=True)


@router.callback_query(R.filter(F.action == "info"))
async def reseller_info(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(None)
    info = await app.settings.get(K.RESELLER_INFO)
    await render(call, app, texts.INFO.format(text=info), kb.back_home_kb())


def _product_label(product: Product) -> str:
    price = f" - {num(product.price)} تومان"
    return fit(product.title, max(8, 32 - len(price))) + price


async def _show_shop(event: CallbackQuery | Message, app: App, session: AsyncSession) -> None:
    products = (
        await session.execute(
            select(Product)
            .where(Product.kind == KIND.value, Product.is_active.is_(True))
            .order_by(Product.sort_order, Product.price, Product.id)
            .limit(50)
        )
    ).scalars().all()
    if not products:
        await render(event, app, texts.SHOP_EMPTY, kb.back_home_kb())
        return
    await render(event, app, texts.SHOP, kb.shop_kb([(p.id, _product_label(p)) for p in products]))


@router.callback_query(R.filter(F.action == "shop"))
async def reseller_shop(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.set_state(None)
    await _show_shop(call, app, session)


async def _sellable(session: AsyncSession, product_id: int | None) -> Product | None:
    if not product_id:
        return None
    product = await session.get(Product, product_id)
    if product is None or product.kind != KIND.value or not product.is_active:
        return None
    return product


async def _product_or_shop(call: CallbackQuery, app: App, session: AsyncSession, product_id: int) -> Product | None:
    product = await _sellable(session, product_id)
    if product is None:
        await call.answer(texts.PRODUCT_UNAVAILABLE, show_alert=True)
        await _show_shop(call, app, session)
    return product


def _code_for(data: dict, key: str, target_id: int) -> str | None:
    entry = data.get(key) or {}
    return entry.get("code") if entry.get("id") == target_id else None


async def _quote(
    session: AsyncSession, state: FSMContext, user: User, base_price: int, key: str, target_id: int, app: App | None = None
) -> Quote:
    """Price with festival/stored discount code (dropped if no longer valid)."""
    code = _code_for(await state.get_data(), key, target_id)
    if code:
        try:
            return await quote_price(session, user_id=user.id, kind=KIND, base_price=base_price, code=code, app=app)
        except DiscountError:
            await state.update_data({key: None})
    return await quote_price(session, user_id=user.id, kind=KIND, base_price=base_price, code=None, app=app)


async def product_details_text(session: AsyncSession, product: Product) -> str:
    traffic, users, panel_type = product_specs(product)
    delivery = texts.DELIVERY_AUTO if await auto_panel(session, product) is not None else texts.DELIVERY_MANUAL
    return texts.PRODUCT_DETAILS.format(
        title=esc(product.title),
        traffic=fmt_traffic(traffic),
        users=fmt_users(users),
        panel_type=esc(panel_type) if panel_type else texts.NO_VALUE,
        days=fmt_days(product.days),
        delivery=delivery,
        price=money(product.price),
    )


async def _show_product(
    event: CallbackQuery | Message,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    product: Product,
    notice: str | None = None,
) -> None:
    text = await product_details_text(session, product)
    if product.description:
        text += texts.DESCRIPTION_BLOCK.format(description=product.description)
    quote = await _quote(session, state, user, product.price, "rs_code", product.id, app)
    if quote.discount_amount:
        applied = common.DISCOUNT_APPLIED.format(code=esc(quote.code), amount=money(quote.discount_amount))
        text += texts.PRICE_AFTER_DISCOUNT.format(applied=applied, final=money(quote.final_price))
    if notice:
        text = f"{notice}\n\n{text}"
    await render(event, app, text, kb.product_kb(product.id))


@router.callback_query(R.filter(F.action == "prod"))
async def reseller_product(
    call: CallbackQuery, callback_data: kb.ResellerCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    await state.set_state(None)
    product = await _product_or_shop(call, app, session, callback_data.id)
    if product is not None:
        await _show_product(call, app, session, state, user, product)


# ======================================================================= discount code (purchase)


@router.callback_query(R.filter(F.action == "disc"))
async def reseller_discount(
    call: CallbackQuery, callback_data: kb.ResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    product = await _product_or_shop(call, app, session, callback_data.id)
    if product is None:
        return
    await state.set_state(ResellerBuy.discount)
    await state.update_data(rs_disc=product.id)
    await render(call, app, common.ENTER_DISCOUNT, kb.cancel_kb(R(action="prod", id=product.id)))


@router.message(ResellerBuy.discount)
async def reseller_discount_input(
    message: Message, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    product = await _sellable(session, (await state.get_data()).get("rs_disc"))
    if product is None:
        await state.set_state(None)
        await _show_shop(message, app, session)
        return
    cancel = kb.cancel_kb(R(action="prod", id=product.id))
    if not message.text:
        await render(message, app, f"{common.SEND_TEXT}\n\n{common.ENTER_DISCOUNT}", cancel)
        return
    try:
        quote = await quote_price(session, user_id=user.id, kind=KIND, base_price=product.price, code=message.text[:64], app=app)
    except DiscountError as exc:
        error = common.DISCOUNT_ERRORS.get(exc.reason, common.DISCOUNT_ERRORS["not_found"])
        await render(message, app, f"{error}\n\n{common.ENTER_DISCOUNT}", cancel)
        return
    await state.set_state(None)
    await state.update_data(rs_code={"id": product.id, "code": quote.code})
    await _show_product(message, app, session, state, user, product)


# ======================================================================= purchase


PASSWORD_RE = re.compile(r"^[A-Za-z0-9!@#$%^&*._-]{8,64}$")


STRICT_PASSWORD_PANELS = {PanelType.PASARGUARD.value}  # >= 12 chars, 2 upper, 2 lower, 2 digits, 1 symbol


def valid_panel_password(value: str, panel_type: str | None = None) -> bool:
    if not PASSWORD_RE.match(value or ""):
        return False
    if panel_type in STRICT_PASSWORD_PANELS:
        return (
            len(value) >= 12
            and sum(c.isupper() for c in value) >= 2
            and sum(c.islower() for c in value) >= 2
            and sum(c.isdigit() for c in value) >= 2
            and any(not c.isalnum() for c in value)
        )
    return True


async def _ask_password(
    event: CallbackQuery | Message,
    app: App,
    state: FSMContext,
    product: Product,
    username: str,
    error: str | None = None,
    panel_type: str | None = None,
) -> None:
    await state.set_state(ResellerBuy.password)
    await state.update_data(rs_buy=product.id, rs_user=username)
    text = texts.PASSWORD_PROMPT.format(title=esc(product.title), username=esc(username))
    if panel_type in STRICT_PASSWORD_PANELS:
        text += texts.PASSWORD_RULES_STRICT
    await render(event, app, f"{error}\n\n{text}" if error else text, kb.password_kb(product.id))


def _username_prompt(product: Product, error: str | None = None) -> str:
    text = texts.USERNAME_PROMPT.format(title=esc(product.title))
    return f"{error}\n\n{text}" if error else text


async def _show_confirm(
    event: CallbackQuery | Message,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    product: Product,
    username: str | None,
    password_enc: str | None = None,
) -> None:
    """`password_enc`: the encrypted panel password the user chose (None = a random one)."""
    quote = await _quote(session, state, user, product.price, "rs_code", product.id, app)
    discount_line = (
        texts.CONFIRM_DISCOUNT_LINE.format(code=esc(quote.code), amount=money(quote.discount_amount))
        if quote.discount_amount
        else ""
    )
    text = texts.CONFIRM.format(
        title=esc(product.title),
        username_line=(
            texts.CONFIRM_USERNAME_LINE.format(username=esc(username))
            + texts.CONFIRM_PASSWORD_LINE.format(
                password=texts.CONFIRM_PASSWORD_OWN if password_enc else texts.CONFIRM_PASSWORD_RANDOM
            )
            if username
            else ""
        ),
        delivery=texts.DELIVERY_AUTO if username else texts.DELIVERY_MANUAL,
        price=money(product.price),
        discount_line=discount_line,
        final=money(quote.final_price),
        balance=money(user.balance),
    )
    await state.update_data(rs_pay={"product": product.id, "username": username, "password_enc": password_enc})
    await render(event, app, text, kb.confirm_kb(product.id))


@router.callback_query(R.filter(F.action == "buy"))
async def reseller_buy(
    call: CallbackQuery, callback_data: kb.ResellerCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    product = await _product_or_shop(call, app, session, callback_data.id)
    if product is None:
        return
    if await auto_panel(session, product) is not None:
        await state.set_state(ResellerBuy.username)
        await state.update_data(rs_buy=product.id)
        await render(call, app, _username_prompt(product), kb.username_kb(product.id))
        return
    await state.set_state(None)
    await _show_confirm(call, app, session, state, user, product, None)


@router.message(ResellerBuy.username)
async def reseller_username_input(
    message: Message, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    product = await _sellable(session, (await state.get_data()).get("rs_buy"))
    if product is None:
        await state.set_state(None)
        await _show_shop(message, app, session)
        return
    panel = await auto_panel(session, product)
    if panel is None:  # the product switched to manual delivery meanwhile
        await state.set_state(None)
        await _show_confirm(message, app, session, state, user, product, None)
        return
    if not message.text:
        await render(message, app, _username_prompt(product, common.SEND_TEXT), kb.username_kb(product.id))
        return
    value = to_en_digits(message.text.strip()).lower()
    if not valid_username(value):
        error = texts.USERNAME_INVALID.format(value=esc(fit(message.text.strip(), 40)))
        await render(message, app, _username_prompt(product, error), kb.username_kb(product.id))
        return
    if await username_taken(session, panel.id, value):
        error = texts.USERNAME_TAKEN.format(value=esc(value))
        await render(message, app, _username_prompt(product, error), kb.username_kb(product.id))
        return
    await _ask_password(message, app, state, product, value, panel_type=panel.type)


@router.callback_query(R.filter(F.action == "rand"))
async def reseller_random_username(
    call: CallbackQuery, callback_data: kb.ResellerCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    product = await _product_or_shop(call, app, session, callback_data.id)
    if product is None:
        return
    panel = await auto_panel(session, product)
    await state.set_state(None)
    if panel is None:
        await _show_confirm(call, app, session, state, user, product, None)
        return
    name = random_username()
    for _ in range(5):
        if not await username_taken(session, panel.id, name):
            break
        name = random_username()
    await _ask_password(call, app, state, product, name, panel_type=panel.type)


async def _password_step_product(
    event: CallbackQuery | Message, app: App, session: AsyncSession, state: FSMContext, user: User
) -> tuple[Product, str, Panel] | None:
    """Product, username and panel of the password step (None after showing the right screen instead)."""
    data = await state.get_data()
    product = await _sellable(session, data.get("rs_buy"))
    username = data.get("rs_user")
    if product is None:
        await state.set_state(None)
        await _show_shop(event, app, session)
        return None
    panel = await auto_panel(session, product)
    if panel is None:  # switched to manual delivery meanwhile
        await state.set_state(None)
        await _show_confirm(event, app, session, state, user, product, None)
        return None
    if not username or not valid_username(username):
        await state.set_state(ResellerBuy.username)
        await render(event, app, _username_prompt(product), kb.username_kb(product.id))
        return None
    return product, username, panel


@router.message(ResellerBuy.password)
async def reseller_password_input(
    message: Message, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    value = (message.text or "").strip()
    with contextlib.suppress(Exception):
        await message.delete()  # never leave the password in the chat
    found = await _password_step_product(message, app, session, state, user)
    if found is None:
        return
    product, username, panel = found
    if not valid_panel_password(value, panel.type):
        await _ask_password(message, app, state, product, username, texts.PASSWORD_INVALID, panel.type)
        return
    await state.set_state(None)
    await _show_confirm(message, app, session, state, user, product, username, app.cipher.encrypt(value))


@router.callback_query(R.filter(F.action == "rpw"))
async def reseller_random_password(
    call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    found = await _password_step_product(call, app, session, state, user)
    if found is None:
        return
    product, username, _ = found
    await state.set_state(None)
    await _show_confirm(call, app, session, state, user, product, username, None)


@router.callback_query(R.filter(F.action == "pay"))
async def reseller_pay(
    call: CallbackQuery,
    callback_data: kb.ResellerCB,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
) -> None:
    key = BUY_LOCK.format(id=user.id)
    if not await acquire_lock(app, key, 120):
        await call.answer(texts.PROCESSING, show_alert=True)
        return
    try:
        await _pay(call, callback_data.id, app, session, state, user, bot)
    finally:
        await release_lock(app, key)


async def _pay(
    call: CallbackQuery, product_id: int, app: App, session: AsyncSession, state: FSMContext, user: User, bot: Bot
) -> None:
    pending = (await state.get_data()).get("rs_pay") or {}
    if pending.get("product") != product_id:
        await call.answer(texts.ORDER_EXPIRED, show_alert=True)
        product = await _sellable(session, product_id)
        if product is not None:
            await _show_product(call, app, session, state, user, product)
        else:
            await _show_shop(call, app, session)
        return
    await state.update_data(rs_pay=None)  # one click = one purchase
    product = await _product_or_shop(call, app, session, product_id)
    if product is None:
        return
    panel = await auto_panel(session, product)
    username = pending.get("username")
    if username is not None and not valid_username(username):
        username = None
    if panel is not None:
        if username is None:  # the product became automatic after the invoice was shown
            await call.answer(texts.ORDER_EXPIRED, show_alert=True)
            await _show_product(call, app, session, state, user, product)
            return
        if await username_taken(session, panel.id, username):
            await state.set_state(ResellerBuy.username)
            await state.update_data(rs_buy=product.id)
            error = texts.USERNAME_TAKEN.format(value=esc(username))
            await render(call, app, _username_prompt(product, error), kb.username_kb(product.id))
            return

    code = _code_for(await state.get_data(), "rs_code", product.id)
    try:
        # A savepoint: if the wallet is short, nothing of the checkout (e.g. the invoice row) survives.
        async with session.begin_nested():
            quote = await quote_price(session, user_id=user.id, kind=KIND, base_price=product.price, code=code, app=app)
            result = await checkout(
                session, app, user_id=user.id, kind=KIND, quote=quote, title=product.title, product_id=product.id
            )
    except DiscountError as exc:
        await state.update_data(rs_code=None)
        await call.answer(common.DISCOUNT_ERRORS.get(exc.reason, common.ERROR), show_alert=True)
        await _show_product(call, app, session, state, user, product)
        return
    except InsufficientBalance as exc:
        text = common.INSUFFICIENT_BALANCE.format(
            balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
        )
        await render(call, app, text, insufficient_balance(exc.missing, R(action="prod", id=product.id)))
        return

    now = utcnow()
    service = await create_service(
        session,
        user_id=user.id,
        kind=KIND,
        title=product.title,
        price=quote.final_price,
        product_id=product.id,
        status=ServiceStatus.PENDING,
        expires_at=now + timedelta(days=product.days) if product.days > 0 else None,
    )
    result.invoice.service_id = service.id
    password_enc = pending.get("password_enc") if panel is not None and username else None
    session.add(
        ResellerAccount(service_id=service.id, panel_id=product.panel_id, username=username, password_enc=password_enc)
    )
    service_id, invoice_code, title = service.id, result.invoice.code, product.title
    await session.commit()
    await state.update_data(rs_code=None)
    if result.referrer_id:
        await safe_send(bot, result.referrer_id, texts.REFERRAL_REWARD.format(amount=money(result.referral_amount)))

    if product.panel_id is None:
        reason = texts.REASON_MANUAL
    else:
        if panel is not None:
            await render(call, app, texts.CREATING)
        outcome = await deliver_automatically(app, session, service_id)
        if outcome.ok:
            await _after_auto_delivery(call, app, session, bot, service_id, outcome, invoice_code)
            return
        reason = outcome.reason

    text = texts.ORDER_REGISTERED.format(
        title=esc(title), amount=money(quote.final_price), code=esc(invoice_code)
    )
    await render(call, app, text, kb.order_registered_kb(service_id))
    await notify_manual_order(bot, app, session, service_id, reason)


async def _after_auto_delivery(
    call: CallbackQuery, app: App, session: AsyncSession, bot: Bot, service_id: int, outcome: AutoResult, code: str
) -> None:
    service, account = await load_order(session, service_id)
    assert service is not None and account is not None
    text = await credentials_text(
        app, session, service, account, title_line=texts.TITLE_READY, password=outcome.password, code=code
    )
    await render(call, app, text, kb.delivered_kb(service.id, valid_url(account.panel_url)))
    note = texts.NOTIFY_AUTO.format(time=jdatetime_str(datetime.now(timezone.utc), app.config.tz), 
        id=service.id,
        user=await describe_user(session, service.user_id),
        title=esc(service.title),
        panel=esc(outcome.panel_name),
        username=esc(account.username or texts.NO_VALUE),
        amount=money(service.price),
        code=esc(code),
    )
    await notify_admins(bot, app, note, kb.notify_view_kb(service.id))


# ======================================================================= my accounts


def _status_text(service: Service) -> str:
    if service.status == ServiceStatus.PENDING:
        return texts.STATUS_PENDING
    return common.SERVICE_STATUS.get(service.status, service.status)


def account_label(service: Service) -> str:
    icon = _status_text(service).split(" ")[0]
    return f"{fit(f'#{service.id} {service.title}', 29)} {icon}"


@router.callback_query(R.filter(F.action == "accts"))
async def reseller_accounts(
    call: CallbackQuery, callback_data: kb.ResellerCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    await state.set_state(None)
    page = max(0, callback_data.id)
    services = (
        await session.execute(
            select(Service)
            .where(
                Service.user_id == user.id,
                Service.kind == KIND.value,
                Service.status != ServiceStatus.CANCELLED.value,
            )
            .order_by(Service.id.desc())
            .offset(page * PAGE)
            .limit(PAGE + 1)
        )
    ).scalars().all()
    if not services:
        if page > 0:
            await reseller_accounts(call, kb.ResellerCB(action="accts", id=0), app, session, state, user)
            return
        await render(call, app, texts.ACCOUNTS_EMPTY, kb.accounts_empty_kb())
        return
    items = [(s.id, account_label(s)) for s in services[:PAGE]]
    await render(call, app, texts.ACCOUNTS, kb.accounts_kb(items, page, len(services) > PAGE))


async def _own_service(call: CallbackQuery, session: AsyncSession, user: User, service_id: int) -> Service | None:
    service, _ = await load_order(session, service_id)
    if service is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
        return None
    if service.user_id != user.id:
        await call.answer(common.NOT_ALLOWED, show_alert=True)
        return None
    return service


def _renew_problem(service: Service, product: Product | None) -> str | None:
    if service.status == ServiceStatus.PENDING:
        return "pending"
    if service.status == ServiceStatus.SUSPENDED:
        return "suspended"
    if service.status not in (ServiceStatus.ACTIVE, ServiceStatus.EXPIRED):
        return "closed"
    if service.expires_at is None:
        return "unlimited"
    if product is None or product.kind != KIND.value:
        return "no_product"
    if product.days <= 0:
        return "unlimited"
    return None


async def account_view(app: App, session: AsyncSession, service: Service, account: ResellerAccount | None) -> tuple[str, str | None, bool]:
    """(text, login url, renewable) of the user's account screen."""
    product = await session.get(Product, service.product_id) if service.product_id else None
    traffic, users, _ = product_specs(product)
    lines: list[str] = []
    url = None
    delivered = account is not None and account.delivered_at is not None
    if delivered:
        url = valid_url(account.panel_url)
        lines.append(texts.VIEW_URL.format(url=esc(account.panel_url or texts.NO_VALUE)))
        lines.append(texts.VIEW_USERNAME.format(username=esc(account.username or texts.NO_VALUE)))
        password = decrypt_password(app, account)
        lines.append(
            texts.VIEW_PASSWORD.format(password=esc(password)) if password else texts.VIEW_PASSWORD_UNREADABLE
        )
    elif account is not None and account.username:
        lines.append(texts.VIEW_REQUESTED_USERNAME.format(username=esc(account.username)))
    if product is not None:
        lines.append(texts.VIEW_TRAFFIC.format(traffic=fmt_traffic(traffic)))
        lines.append(texts.VIEW_USERS.format(users=fmt_users(users)))
    if delivered and account.notes:
        lines.append(texts.VIEW_NOTES.format(notes=esc(account.notes)))
    lines.append(texts.VIEW_CREATED.format(date=jdate(service.created_at, app.config.tz)))
    if service.expires_at is None:
        expires = texts.UNLIMITED
    else:
        left = remaining_days(service.expires_at)
        date = jdate(service.expires_at, app.config.tz)
        expires = texts.VIEW_DAYS_LEFT.format(date=date, left=left) if left else texts.VIEW_EXPIRED.format(date=date)
    lines.append(texts.VIEW_EXPIRES.format(date=expires))
    body = "".join(lines)
    if service.status == ServiceStatus.PENDING:
        body += texts.VIEW_PENDING_NOTE
    elif service.status == ServiceStatus.SUSPENDED:
        body += texts.VIEW_SUSPENDED_NOTE
    text = texts.ACCOUNT_VIEW.format(title=esc(service.title), status=_status_text(service), body=body)
    return text, url, _renew_problem(service, product) is None


@router.callback_query(ServiceCB.filter((F.kind == "reseller") & (F.action == "view")))
async def reseller_view(
    call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    service = await _own_service(call, session, user, callback_data.id)
    if service is None:
        return
    await state.set_state(None)
    _, account = await load_order(session, service.id)
    text, url, renewable = await account_view(app, session, service, account)
    usage = await _usage_panel(session, service, account) is not None
    await render(call, app, text, kb.account_kb(service.id, url, renewable, usage))


async def _usage_panel(session: AsyncSession, service: Service, account: ResellerAccount | None) -> Panel | None:
    """The panel live usage can be read from (delivered account with a username on an automatic panel)."""
    if account is None or account.delivered_at is None or not account.username or not account.panel_id:
        return None
    if service.status not in (ServiceStatus.ACTIVE, ServiceStatus.SUSPENDED, ServiceStatus.EXPIRED):
        return None
    panel = await session.get(Panel, account.panel_id)
    return panel if panel is not None and panel.type in AUTO_PANEL_TYPES else None


def usage_bar(percent: int, width: int = 10) -> str:
    filled = max(0, min(width, round(percent * width / 100)))
    return "🟩" * filled + "⬜️" * (width - filled) if percent < 80 else "🟥" * filled + "⬜️" * (width - filled)


def usage_text(app: App, service: Service, username: str, usage: AdminUsage, product: Product | None) -> str:
    plan_traffic, plan_users, _ = product_specs(product)
    limit_bytes = usage.data_limit_bytes or (gb_to_bytes(plan_traffic) if plan_traffic else None)
    users_limit = usage.users_limit or plan_users or None
    from_plan = (not usage.data_limit_bytes and bool(plan_traffic)) or (not usage.users_limit and bool(plan_users))
    used = usage.used_bytes
    if used is None:
        traffic = texts.USAGE_TRAFFIC_UNKNOWN.format(total=gb(limit_bytes / GIB) if limit_bytes else texts.UNLIMITED)
    elif limit_bytes:
        percent = min(100, round(used * 100 / limit_bytes)) if limit_bytes else 0
        traffic = texts.USAGE_TRAFFIC_LIMITED.format(
            total=gb(limit_bytes / GIB), used=gb(used / GIB), left=gb(max(0, limit_bytes - used) / GIB),
            bar=usage_bar(percent), percent=num(percent),
        )
    else:
        traffic = texts.USAGE_TRAFFIC_UNLIMITED.format(used=gb(used / GIB))
    active = texts.USAGE_USERS_ACTIVE.format(active=num(usage.users_active)) if usage.users_active is not None else ""
    if usage.users_total is None:
        users = texts.USAGE_USERS_UNKNOWN
    elif users_limit:
        users = texts.USAGE_USERS_LIMITED.format(
            total=num(usage.users_total), limit=num(users_limit), active=active,
            left=num(max(0, users_limit - usage.users_total)),
        )
    else:
        users = texts.USAGE_USERS_UNLIMITED.format(total=num(usage.users_total), active=active)
    if from_plan:
        users += texts.USAGE_PLAN_NOTE
    expires_at = usage.expire_at or service.expires_at
    return texts.USAGE.format(
        title=esc(service.title),
        username=esc(username),
        state=texts.USAGE_STATE_DISABLED if usage.disabled else texts.USAGE_STATE_ACTIVE,
        traffic=traffic,
        users=users,
        expires=texts.USAGE_EXPIRES.format(date=fmt_expiry(app, expires_at)) if expires_at else "",
        time=jdatetime_str(utcnow(), app.config.tz),
    )


@router.callback_query(ServiceCB.filter((F.kind == "reseller") & (F.action == "usage")))
async def reseller_usage(
    call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    service = await _own_service(call, session, user, callback_data.id)
    if service is None:
        return
    await state.set_state(None)
    _, account = await load_order(session, service.id)
    panel = await _usage_panel(session, service, account)
    if panel is None or account is None or not account.username:
        await call.answer(texts.USAGE_NOT_READY, show_alert=True)
        return
    with contextlib.suppress(Exception):
        await call.answer(texts.USAGE_LOADING)
    product = await session.get(Product, service.product_id) if service.product_id else None
    username = account.username
    await session.commit()  # no open transaction during the API call
    try:
        usage = await asyncio.wait_for(panel_base.get_client(panel, app).admin_usage(username), timeout=USAGE_TIMEOUT)
    except panel_base.UserNotFound:
        text = texts.USAGE_NOT_FOUND
    except (PanelError, NotSupported, TimeoutError):
        logger.warning("Reseller usage of service %s unavailable", service.id, exc_info=True)
        text = texts.USAGE_UNAVAILABLE
    else:
        text = usage_text(app, service, username, usage, product)
    with contextlib.suppress(Exception):
        await render(call, app, text, kb.usage_kb(service.id))


# ======================================================================= renewal


async def _show_renew(
    event: CallbackQuery | Message, app: App, session: AsyncSession, state: FSMContext, user: User, service: Service, product: Product
) -> None:
    _, account = await load_order(session, service.id)
    quote = await _quote(session, state, user, product.price, "rs_rcode", service.id, app)
    now = utcnow()
    base = max(now, service.expires_at) if service.expires_at else now
    discount_line = (
        texts.CONFIRM_DISCOUNT_LINE.format(code=esc(quote.code), amount=money(quote.discount_amount))
        if quote.discount_amount
        else ""
    )
    text = texts.RENEW.format(
        title=esc(service.title),
        username=esc((account.username if account else None) or texts.NO_VALUE),
        current=fmt_expiry(app, service.expires_at),
        days=num(product.days),
        new=jdate(base + timedelta(days=product.days), app.config.tz),
        price=money(product.price),
        discount_line=discount_line,
        final=money(quote.final_price),
    )
    await state.update_data(rs_rpay=service.id)
    await render(event, app, text, kb.renew_kb(service.id))


async def _renewable(call: CallbackQuery, session: AsyncSession, user: User, service_id: int) -> tuple[Service, Product] | None:
    service = await _own_service(call, session, user, service_id)
    if service is None:
        return None
    product = await session.get(Product, service.product_id) if service.product_id else None
    problem = _renew_problem(service, product)
    if problem is not None:
        await call.answer(texts.RENEW_NOT_ALLOWED[problem], show_alert=True)
        return None
    assert product is not None
    return service, product


@router.callback_query(ServiceCB.filter((F.kind == "reseller") & (F.action == "renew")))
async def reseller_renew(
    call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    found = await _renewable(call, session, user, callback_data.id)
    if found is None:
        return
    await state.set_state(None)
    await _show_renew(call, app, session, state, user, *found)


@router.callback_query(R.filter(F.action == "rdisc"))
async def reseller_renew_discount(
    call: CallbackQuery, callback_data: kb.ResellerCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    found = await _renewable(call, session, user, callback_data.id)
    if found is None:
        return
    await state.set_state(ResellerRenew.discount)
    await state.update_data(rs_rdisc=found[0].id)
    await render(call, app, common.ENTER_DISCOUNT, kb.renew_discount_kb(found[0].id))


@router.message(ResellerRenew.discount)
async def reseller_renew_discount_input(
    message: Message, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    service_id = (await state.get_data()).get("rs_rdisc") or 0
    service, _ = await load_order(session, service_id)
    product = await session.get(Product, service.product_id) if service is not None and service.product_id else None
    if service is None or service.user_id != user.id or _renew_problem(service, product) is not None:
        await state.set_state(None)
        await render(message, app, texts.HOME, kb.home_kb())
        return
    assert product is not None
    cancel = kb.renew_discount_kb(service.id)
    if not message.text:
        await render(message, app, f"{common.SEND_TEXT}\n\n{common.ENTER_DISCOUNT}", cancel)
        return
    try:
        quote = await quote_price(session, user_id=user.id, kind=KIND, base_price=product.price, code=message.text[:64], app=app)
    except DiscountError as exc:
        error = common.DISCOUNT_ERRORS.get(exc.reason, common.DISCOUNT_ERRORS["not_found"])
        await render(message, app, f"{error}\n\n{common.ENTER_DISCOUNT}", cancel)
        return
    await state.set_state(None)
    await state.update_data(rs_rcode={"id": service.id, "code": quote.code})
    await _show_renew(message, app, session, state, user, service, product)


@router.callback_query(R.filter(F.action == "rpay"))
async def reseller_renew_pay(
    call: CallbackQuery,
    callback_data: kb.ResellerCB,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
) -> None:
    key = BUY_LOCK.format(id=user.id)
    if not await acquire_lock(app, key, 120):
        await call.answer(texts.PROCESSING, show_alert=True)
        return
    try:
        await _renew_pay(call, callback_data.id, app, session, state, user, bot)
    finally:
        await release_lock(app, key)


async def _renew_pay(
    call: CallbackQuery, service_id: int, app: App, session: AsyncSession, state: FSMContext, user: User, bot: Bot
) -> None:
    data = await state.get_data()
    if data.get("rs_rpay") != service_id:
        await call.answer(texts.ORDER_EXPIRED, show_alert=True)
        return
    await state.update_data(rs_rpay=None)
    service, account = await load_order(session, service_id, lock=True)
    if service is None or service.user_id != user.id:
        await call.answer(common.NOT_ALLOWED, show_alert=True)
        return
    product = await session.get(Product, service.product_id) if service.product_id else None
    problem = _renew_problem(service, product)
    if problem is not None:
        await call.answer(texts.RENEW_NOT_ALLOWED[problem], show_alert=True)
        return
    assert product is not None
    code = _code_for(data, "rs_rcode", service.id)
    try:
        async with session.begin_nested():
            quote = await quote_price(session, user_id=user.id, kind=KIND, base_price=product.price, code=code, app=app)
            result = await checkout(
                session,
                app,
                user_id=user.id,
                kind=KIND,
                quote=quote,
                title=f"تمدید {service.title}",
                product_id=product.id,
                service_id=service.id,
                invoice_kind=InvoiceKind.RENEWAL,
            )
    except DiscountError as exc:
        await state.update_data(rs_rcode=None)
        await call.answer(common.DISCOUNT_ERRORS.get(exc.reason, common.ERROR), show_alert=True)
        await _show_renew(call, app, session, state, user, service, product)
        return
    except InsufficientBalance as exc:
        text = common.INSUFFICIENT_BALANCE.format(
            balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
        )
        back = ServiceCB(kind="reseller", id=service.id, action="renew")
        await render(call, app, text, insufficient_balance(exc.missing, back))
        return

    now = utcnow()
    base = max(now, service.expires_at) if service.expires_at else now
    service.expires_at = base + timedelta(days=product.days)
    service.status = ServiceStatus.ACTIVE.value
    reset_reminders(service)
    expires_at, title, code_str = service.expires_at, service.title, result.invoice.code
    username = account.username if account is not None else None
    await session.commit()
    await state.update_data(rs_rcode=None)
    if result.referrer_id:
        await safe_send(bot, result.referrer_id, texts.REFERRAL_REWARD.format(amount=money(result.referral_amount)))
    text = texts.RENEWED.format(
        title=esc(title),
        expires=jdate(expires_at, app.config.tz),
        amount=money(quote.final_price),
        code=esc(code_str),
    )
    await render(call, app, text, kb.renewed_kb(service_id))
    note = texts.NOTIFY_RENEWED.format(
        id=service_id,
        user=await describe_user(session, user.id),
        title=esc(title),
        username=esc(username or texts.NO_VALUE),
        expires=jdate(expires_at, app.config.tz),
        amount=money(quote.final_price),
        code=esc(code_str),
    )
    await notify_admins(bot, app, note, kb.notify_view_kb(service_id))


__all__ = [
    "AutoResult",
    "account_view",
    "acquire_lock",
    "credentials_text",
    "deliver_automatically",
    "load_order",
    "notify_manual_order",
    "release_lock",
    "router",
    "usable_panel",
    "valid_url",
]
