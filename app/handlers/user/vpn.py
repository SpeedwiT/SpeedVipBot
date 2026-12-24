"""VPN: buy (categories -> plans -> details -> discount -> pay), custom plan FSM, test account, VPN service view (ServiceCB kind='vpn'), renew list (MenuCB action='renew') and VPN renewals. Entry points: MenuCB(action in buy|cat|test|renew).

Owner: feature B2.

Double clicks: "pay" carries the confirm screen's nonce; the first click takes a Redis lock for it and
clears the FSM order, so a second click is refused. Money moves inside `vpn.place_order()` (one
SAVEPOINT) and the test account keeps the user row locked until it is created.
"""

from __future__ import annotations

from datetime import datetime, timezone

import contextlib
import logging
import secrets
from dataclasses import replace
from typing import Any

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, ProductKind, ServiceStatus
from app.db.models import Category, Panel, Product, Service, User, VpnAccount
from app.filters import IsPrivate
from app.handlers.admin.home import find_user, parse_user_ref
from app.keyboards import common as common_kb
from app.keyboards import vpn as keyboards
from app.keyboards.common import MenuCB, ServiceCB
from app.keyboards.vpn import VCatCB, VFlowCB, VPlanCB, VRenewCB, VTestCB
from app.ui.buttons import Kb, blue
from app.services import purchase
from app.services import vpn
from app.services.notify import notify_admins
from app.services.purchase import DiscountError, InsufficientBalance, Quote
from app.services.qr import subscription_qr
from app.services.settings import K
from app.states.vpn import VpnStates
from app.texts import common
from app.texts import vpn as texts
from app.ui import rich as rich_ui
from app.ui.screen import render
from app.utils.codes import valid_username
from app.utils.jalali import jdatetime_str, remaining_days
from app.utils.text import esc, fit, gb_to_bytes, money, parse_int

logger = logging.getLogger(__name__)

router = Router(name="user.vpn")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

LOCK_TTL = 300  # seconds a "pay"/"create test" click stays locked
RENEW_PAGE = 10
RENEWABLE_KINDS = (
    ProductKind.VPN.value, ProductKind.VPS.value, ProductKind.DOMAIN.value, ProductKind.RESELLER.value,
    ProductKind.BOTLICENSE.value,
)
OTHER_KINDS = {ProductKind.VPS.value: "vps", ProductKind.DOMAIN.value: "domain", ProductKind.RESELLER.value: "reseller"}


# ---------------------------------------------------------------- helpers


async def _alert(call: CallbackQuery, text: str) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(fit(text, 200), show_alert=True)


async def _acquire(app: App, key: str, ttl: int = LOCK_TTL) -> bool:
    try:
        return bool(await app.redis.set(key, 1, nx=True, ex=ttl))
    except Exception:  # Redis hiccup: the DB row locks still prevent double charges
        logger.warning("Redis lock %s unavailable", key, exc_info=True)
        return True


async def _release(app: App, key: str) -> None:
    with contextlib.suppress(Exception):
        await app.redis.delete(key)


def _nonce() -> str:
    return secrets.token_hex(4)


async def _problem(event: Message | CallbackQuery, app: App, text: str, markup: InlineKeyboardMarkup) -> None:
    """Short problems become popups on clicks; typed messages get a screen."""
    if isinstance(event, CallbackQuery):
        await _alert(event, text)
        return
    await render(event, app, text, markup)


def _cancel_target(flow: str | None, data: dict[str, Any]) -> CallbackData:
    if flow == "buy" and data.get("pid"):
        return VPlanCB(id=int(data["pid"]))
    if flow == "test":
        return MenuCB(action="test")
    if flow == "renew" and data.get("sid"):
        return ServiceCB(kind="vpn", id=int(data["sid"]), action="view")
    return MenuCB(action="buy")


def _topup_back(order: vpn.Order) -> CallbackData:
    if order.flow == "buy" and order.product_id:
        return VPlanCB(id=order.product_id)
    if order.flow == "renew" and order.service_id:
        return ServiceCB(kind="vpn", id=order.service_id, action="renew")
    return VFlowCB(action="custom")


def _price_block(quote: Quote) -> str:
    if quote.discount_amount:
        return texts.PRICE_DISCOUNTED.format(
            price=money(quote.base_price),
            code=esc(quote.code or ""),
            discount=money(quote.discount_amount),
            final=money(quote.final_price),
        )
    return texts.PRICE.format(price=money(quote.base_price))


async def _quote(session: AsyncSession, user_id: int, order: vpn.Order, app: App | None = None) -> tuple[Quote, str]:
    """Price of the order with festival/discount code; an invalid code is dropped (error text returned)."""
    if order.base_price > 0:
        try:
            quote = await purchase.quote_price(
                session, user_id=user_id, kind=ProductKind.VPN, base_price=order.base_price, code=order.code, app=app
            )
            return quote, ""
        except DiscountError as exc:
            quote = await purchase.quote_price(
                session, user_id=user_id, kind=ProductKind.VPN, base_price=order.base_price, code=None, app=app
            )
            return quote, common.DISCOUNT_ERRORS.get(exc.reason, common.ERROR)
    return Quote(base_price=order.base_price), ""


# ---------------------------------------------------------------- buy: categories and plans


async def _show_categories(event: Message | CallbackQuery, app: App, session: AsyncSession, user_id: int | None = None) -> None:
    from app.services import festival

    categories = await vpn.buy_categories(session)
    quota_products = await vpn.available_quota_products(session)
    cfg = await vpn.custom_config(app)
    uid = user_id or (event.from_user.id if event.from_user else None)
    first_offer_label: str | None = None
    first_cfg = await festival.get_first_vpn_offer(app)
    if (
        uid
        and first_cfg.get("enabled")
        and (int(first_cfg.get("percent") or 0) > 0 or int(first_cfg.get("amount") or 0) > 0)
        and await festival.is_first_vpn_buyer(session, uid)
    ):
        pct = int(first_cfg.get("percent") or 0)
        amt = int(first_cfg.get("amount") or 0)
        badge = f"{pct}% تخفیف" if pct > 0 else f"{money(amt)} تخفیف"
        first_offer_label = f"🎁 پیشنهاد ویژه اولین خرید ({badge})"

    if categories or quota_products:
        if await app.settings.get(K.RICH_UI_ENABLED):
            rows = [
                [f"{c.icon or '🌐'} {esc(fit(c.title, 26))}", "✅ فعال"]
                for c in categories[:10]
            ]
            if quota_products:
                rows.append([f"🎯 محصولات سهمیه‌بندی ({len(quota_products)})", "✅ فعال"])
            if cfg.enabled:
                rows.append(["⚙️ ساخت پلن دلخواه", "✅ فعال"])
            parts = [
                rich_ui.heading("🛒 خرید اشتراک VPN"),
                rich_ui.grid_table(["🌍 دسته‌بندی", "📊 وضعیت"], rows),
            ]
            if first_offer_label:
                parts.append(rich_ui.quote(f"{first_offer_label}\nاین تخفیف فقط یک‌بار روی اولین خرید VPN شما به‌صورت خودکار اعمال می‌شود."))
            parts.append(rich_ui.quote("یک دسته‌بندی انتخاب کنید:"))
            text = "\n\n".join(parts)
        else:
            text = texts.BUY_CATEGORIES
            if first_offer_label:
                text = f"{first_offer_label}\n(فقط یک‌بار برای اولین خرید VPN شما)\n\n{text}"
    else:
        text = texts.BUY_EMPTY_CUSTOM if cfg.enabled else texts.BUY_EMPTY
    await render(
        event,
        app,
        text,
        keyboards.categories(
            categories,
            cfg.enabled,
            first_offer_label=first_offer_label,
            quota_count=len(quota_products),
        ),
    )


@router.callback_query(VFlowCB.filter(F.action == "quota"))
async def cb_quota_plans(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, user: User) -> None:
    from app.services import purchase as _purchase

    await state.clear()
    products = await vpn.available_quota_products(session)
    back = MenuCB(action="buy")
    if not products:
        await render(call, app, "🎯 در حال حاضر محصول سهمیه‌بندی فعالی موجود نیست.", keyboards.plans([], back))
        return
    rows = []
    for p in products[:15]:
        vol = f"{p.data_gb} گیگ" if p.data_gb else "نامحدود"
        dur = f"{p.days} روز" if p.days else "دائمی"
        total_txt = f"{p.stock} عدد" if p.stock is not None else "نامحدود"
        max_u = _purchase.product_max_per_user(p)
        if max_u > 0:
            used_u = await _purchase.user_product_purchases(session, user.id, p.id)
            rem_u = max(0, max_u - used_u)
            user_txt = f"{rem_u}/{max_u}"
        else:
            user_txt = "نامحدود"
        rows.append([esc(fit(p.title, 20)), f"{vol} • {dur}", f"کل:{total_txt} | شما:{user_txt}", money(p.price)])
    text = "\n\n".join([
        rich_ui.heading("🎯 محصولات سهمیه‌بندی ویژه"),
        rich_ui.grid_table(["📦 محصول", "📊 حجم / مدت", "🎟 سهمیه", "💰 قیمت"], rows),
        rich_ui.quote("این محصولات دارای سهمیه محدود کل یا سهمیه خرید برای هر کاربر هستند 👇"),
    ])
    await render(call, app, text, keyboards.plans(products, back))


@router.callback_query(VFlowCB.filter(F.action == "first_offer"))
async def cb_first_offer_info(call: CallbackQuery, app: App, session: AsyncSession, user: User) -> None:
    from app.services import festival
    from app.ui.buttons import Kb, green, red

    cfg = await festival.get_first_vpn_offer(app)
    eligible = await festival.is_first_vpn_buyer(session, user.id)
    if not cfg.get("enabled") or not eligible:
        await _alert(call, "ℹ️ این پیشنهاد ویژه فقط برای اولین خرید VPN قابل استفاده است.")
        await _show_categories(call, app, session, user.id)
        return
    title = str(cfg.get("title") or "🎁 پیشنهاد ویژه اولین خرید")
    pct = int(cfg.get("percent") or 0)
    amt = int(cfg.get("amount") or 0)
    val_txt = f"{pct}% تخفیف" if pct > 0 else money(amt)
    text = (
        f"<b>{esc(title)}</b>\n\n"
        f"💎 مقدار تخفیف: <b>{val_txt}</b>\n"
        "📌 شرایط استفاده:\n"
        "• این پیشنهاد ویژه مخصوص کاربران جدید است و <b>فقط یک‌بار</b> روی اولین خرید اشتراک VPN شما قابل استفاده می‌باشد.\n"
        "• به محض انتخاب هر پلن VPN، تخفیف به‌صورت خودکار روی قیمت نهایی محاسبه و اعمال می‌شود.\n\n"
        "برای استفاده، روی دکمه زیر بزنید و پلن دلخواه خود را انتخاب کنید 👇"
    )
    markup = (
        Kb()
        .row(green("🛒 مشاهده پلن‌ها و خرید با تخفیف", MenuCB(action="buy")))
        .row(red(texts.BTN_BACK, MenuCB(action="home")))
        .markup()
    )
    await render(call, app, text, markup)


@router.callback_query(MenuCB.filter(F.action == "buy"))
async def cb_buy(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await _show_categories(call, app, session)


async def _show_plans(
    call: CallbackQuery, app: App, session: AsyncSession, category_id: int, *, from_home: bool
) -> None:
    category = await session.get(Category, category_id)
    if category is None or not category.is_active:
        await _alert(call, common.NOT_FOUND)
        await _show_categories(call, app, session)
        return
    name = esc(f"{category.title} {category.icon or ''}".strip())
    if category.kind != ProductKind.VPN.value:
        action = OTHER_KINDS.get(category.kind)
        if action is None:
            await _alert(call, common.NOT_FOUND)
            return
        await render(call, app, texts.OTHER_KIND_CATEGORY.format(category=name), keyboards.other_kind(action))
        return
    products = await vpn.available_products(session, category.id)
    back = MenuCB(action="home") if from_home else MenuCB(action="buy")
    if not products:
        await render(call, app, texts.PLANS_EMPTY.format(category=name), keyboards.plans([], back))
        return
    if await app.settings.get(K.RICH_UI_ENABLED):
        rows = []
        for p in products[:10]:
            vol = f"{p.data_gb} گیگ" if p.data_gb else "نامحدود"
            dur = f"{p.days} روز" if p.days else "دائمی"
            rows.append([esc(fit(p.title, 22)), f"{vol} • {dur}", money(p.price)])
        parts = [
            rich_ui.heading(f"📦 انتخاب محصول — {name}"),
        ]
        if category.description:
            parts.append(esc(category.description))
        parts.extend([
            rich_ui.grid_table(["📦 پلن", "📊 حجم / مدت", "💰 قیمت"], rows),
            rich_ui.quote("برای مشاهده جزئیات و خرید، پلن مورد نظر را انتخاب کنید 👇"),
        ])
        text = "\n\n".join(parts)
    else:
        description = f"\n\n{esc(category.description)}" if category.description else ""
        text = texts.PLANS.format(category=name, description=description)
    await render(call, app, text, keyboards.plans(products, back))


@router.callback_query(MenuCB.filter(F.action == "cat"))
async def cb_featured_category(
    call: CallbackQuery, callback_data: MenuCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.clear()
    await _show_plans(call, app, session, callback_data.arg, from_home=True)


@router.callback_query(VCatCB.filter())
async def cb_category(
    call: CallbackQuery, callback_data: VCatCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.set_state(None)
    await _show_plans(call, app, session, callback_data.id, from_home=bool(callback_data.home))


# ---------------------------------------------------------------- product details and discount


async def _show_details(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    product_id: int,
    *,
    notice: str = "",
) -> None:
    try:
        order = await vpn.order_for_product(app, session, product_id)
    except vpn.OrderError as exc:
        if isinstance(event, CallbackQuery):
            await _alert(event, exc.message)
        await _show_categories(event, app, session)
        return
    product = await session.get(Product, product_id)
    assert product is not None
    data = await state.get_data()
    code = data.get("code") if data.get("code_for") == f"p{product_id}" else None
    quote, error = await _quote(session, user.id, replace(order, code=code), app)
    if error:
        await state.update_data(code=None, code_for=None)
        notice = error
    text = texts.PRODUCT_DETAILS.format(
        title=esc(product.title),
        category=esc(order.category_title or texts.NO_CATEGORY),
        volume=vpn.fmt_volume(product.data_gb),
        duration=vpn.fmt_duration(product.days),
        users=vpn.fmt_users(product.user_limit),
        price=_price_block(quote),
        description=f"\n\n{esc(product.description)}" if product.description else "",
    )
    if notice:
        text = f"{notice}\n\n{text}"
    markup = keyboards.product_details(product, discount_applied=quote.discount_code_id is not None)
    await render(event, app, text, markup)


@router.callback_query(VPlanCB.filter(F.action == "view"))
async def cb_plan(
    call: CallbackQuery, callback_data: VPlanCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    await state.set_state(None)
    await _show_details(call, app, session, state, user, callback_data.id)


@router.callback_query(VPlanCB.filter(F.action == "disc"))
async def cb_plan_discount(
    call: CallbackQuery, callback_data: VPlanCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    try:
        await vpn.order_for_product(app, session, callback_data.id)
    except vpn.OrderError as exc:
        await _alert(call, exc.message)
        return
    await state.update_data(disc_back="details", disc_pid=callback_data.id)
    await state.set_state(VpnStates.discount)
    await render(call, app, common.ENTER_DISCOUNT, keyboards.cancel(VPlanCB(id=callback_data.id)))


@router.callback_query(VFlowCB.filter(F.action == "disc"))
async def cb_order_discount(call: CallbackQuery, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    if await state.get_state() != VpnStates.confirm.state or data.get("flow") not in ("buy", "custom", "renew"):
        await _alert(call, texts.ORDER_EXPIRED)
        return
    await state.update_data(disc_back="confirm")
    await state.set_state(VpnStates.discount)
    await render(call, app, common.ENTER_DISCOUNT, keyboards.cancel(VFlowCB(action="confirm")))


@router.message(VpnStates.discount)
async def msg_discount(
    message: Message, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    data = await state.get_data()
    to_details = data.get("disc_back") == "details"
    cancel_cb: CallbackData = VPlanCB(id=int(data.get("disc_pid") or 0)) if to_details else VFlowCB(action="confirm")
    try:
        if to_details:
            order = await vpn.order_for_product(app, session, int(data.get("disc_pid") or 0))
        else:
            order = await vpn.load_order(app, session, user.id, data)
    except vpn.OrderError as exc:
        await state.clear()
        await render(message, app, exc.message, keyboards.back_only(MenuCB(action="buy")))
        return
    if not message.text or not message.text.strip():
        await render(message, app, f"{common.SEND_TEXT}\n\n{common.ENTER_DISCOUNT}", keyboards.cancel(cancel_cb))
        return
    if order.base_price <= 0:
        await state.set_state(None if to_details else VpnStates.confirm)
        await render(message, app, texts.DISCOUNT_NOT_NEEDED, keyboards.back_only(cancel_cb))
        return
    try:
        quote = await purchase.quote_price(
            session, user_id=user.id, kind=ProductKind.VPN, base_price=order.base_price, code=message.text.strip()[:64], app=app
        )
    except DiscountError as exc:
        error = common.DISCOUNT_ERRORS.get(exc.reason, common.ERROR)
        await render(message, app, f"{error}\n\n{common.ENTER_DISCOUNT}", keyboards.cancel(cancel_cb))
        return
    notice = common.DISCOUNT_APPLIED.format(code=esc(quote.code or ""), amount=money(quote.discount_amount))
    if to_details:
        await state.set_state(None)
        await state.update_data(code=quote.code, code_for=f"p{order.product_id}")
        await _show_details(message, app, session, state, user, int(order.product_id or 0), notice=notice)
    else:
        await state.update_data(code=quote.code)
        await _show_confirm(message, app, session, state, user, notice=notice)


# ---------------------------------------------------------------- username step


async def _ask_username(event: Message | CallbackQuery, app: App, order: vpn.Order, error: str = "") -> None:
    if order.flow == "test":
        header = texts.USERNAME_HEADER_TEST.format(
            category=esc(order.category_title or ""),
            volume=vpn.fmt_volume(order.gb),
            duration=vpn.fmt_duration(order.days),
        )
        cancel_cb: CallbackData = MenuCB(action="test")
    elif order.flow == "custom":
        cfg = await vpn.custom_config(app)
        header = texts.USERNAME_HEADER_CUSTOM.format(breakdown=vpn.custom_breakdown(cfg, order.gb, order.days))
        cancel_cb = MenuCB(action="buy")
    else:
        header = texts.USERNAME_HEADER_BUY.format(plan=esc(order.plan_label))
        cancel_cb = VPlanCB(id=order.product_id or 0)
    text = f"{header}\n\n{texts.USERNAME_RULES}"
    if error:
        text = f"{error}\n\n{text}"
    await render(event, app, text, keyboards.username_step(cancel_cb))


@router.callback_query(VPlanCB.filter(F.action == "buy"))
async def cb_plan_buy(
    call: CallbackQuery, callback_data: VPlanCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    try:
        order = await vpn.order_for_product(app, session, callback_data.id)
    except vpn.OrderError as exc:
        await _alert(call, exc.message)
        return
    data = await state.get_data()
    code_for = f"p{order.product_id}"
    code = data.get("code") if data.get("code_for") == code_for else None
    await state.set_data({"flow": "buy", "pid": order.product_id, "code": code, "code_for": code_for if code else None})
    await state.set_state(VpnStates.username)
    await _ask_username(call, app, order)


async def _ask_gift_recipient(
    event: Message | CallbackQuery, app: App, order: vpn.Order, back_cb: CallbackData, error: str = ""
) -> None:
    text = texts.GIFT_ASK_RECIPIENT.format(plan=esc(order.plan_label))
    if error:
        text = f"{error}\n\n{text}"
    await render(event, app, text, keyboards.cancel(back_cb))


@router.callback_query(VPlanCB.filter(F.action == "gift"))
async def cb_plan_gift(
    call: CallbackQuery, callback_data: VPlanCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    try:
        order = await vpn.order_for_product(app, session, callback_data.id)
    except vpn.OrderError as exc:
        await _alert(call, exc.message)
        return
    data = await state.get_data()
    code_for = f"p{order.product_id}"
    code = data.get("code") if data.get("code_for") == code_for else None
    await state.set_data(
        {"flow": "buy", "pid": order.product_id, "code": code, "code_for": code_for if code else None, "gift_back": "details"}
    )
    await state.set_state(VpnStates.gift_recipient)
    await _ask_gift_recipient(call, app, order, VPlanCB(id=order.product_id or 0))


@router.callback_query(VFlowCB.filter(F.action == "gift"))
async def cb_flow_gift(
    call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    data = await state.get_data()
    if await state.get_state() != VpnStates.confirm.state or data.get("flow") not in ("buy", "custom"):
        await _alert(call, texts.ORDER_EXPIRED)
        return
    try:
        order = await vpn.load_order(app, session, user.id, data)
    except vpn.OrderError as exc:
        await state.clear()
        await _alert(call, exc.message)
        return
    await state.update_data(gift_back="confirm")
    await state.set_state(VpnStates.gift_recipient)
    await _ask_gift_recipient(call, app, order, VFlowCB(action="confirm"))


@router.callback_query(VFlowCB.filter(F.action == "ungift"))
async def cb_flow_ungift(
    call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    data = await state.get_data()
    if await state.get_state() != VpnStates.confirm.state or data.get("flow") not in ("buy", "custom"):
        await _alert(call, texts.ORDER_EXPIRED)
        return
    data.pop("gift_to", None)
    data.pop("gift_name", None)
    await state.set_data(data)
    await _show_confirm(call, app, session, state, user)


@router.message(VpnStates.gift_recipient)
async def msg_gift_recipient(
    message: Message, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    data = await state.get_data()
    to_confirm = data.get("gift_back") == "confirm"
    back_cb: CallbackData = (
        VFlowCB(action="confirm") if to_confirm else VPlanCB(id=int(data.get("pid") or 0))
    )
    try:
        order = await vpn.load_order(app, session, user.id, {**data, "username": data.get("username")})
    except vpn.OrderError as exc:
        await state.clear()
        await render(message, app, exc.message, keyboards.back_only(MenuCB(action="buy")))
        return

    ref = parse_user_ref(message)
    error = None
    recipient: User | None = None
    if ref.kind == "hidden":
        error = texts.GIFT_RECIPIENT_HIDDEN
    elif ref.kind == "invalid":
        error = texts.GIFT_RECIPIENT_INVALID
    else:
        recipient = await find_user(session, ref)
        if recipient is None:
            error = texts.GIFT_RECIPIENT_NOT_FOUND
        elif recipient.id == user.id:
            error = texts.GIFT_SELF_NOT_ALLOWED
        elif recipient.is_banned:
            error = texts.GIFT_BANNED_RECIPIENT
    if error or recipient is None:
        await _ask_gift_recipient(message, app, order, back_cb, error=error or texts.GIFT_RECIPIENT_INVALID)
        return

    await state.update_data(gift_to=recipient.id, gift_name=vpn.user_display(recipient, recipient.id))
    if to_confirm and data.get("username"):
        await _show_confirm(message, app, session, state, user)
        return
    await state.set_state(VpnStates.username)
    await _ask_username(message, app, order)


@router.message(VpnStates.username)
async def msg_username(
    message: Message, state: FSMContext, app: App, session: AsyncSession, user: User, bot: Bot
) -> None:
    data = await state.get_data()
    try:
        order = await vpn.load_order(app, session, user.id, {**data, "username": None})
    except vpn.OrderError as exc:
        await state.clear()
        await render(message, app, exc.message, keyboards.back_only(MenuCB(action="home")))
        return
    if not message.text or not message.text.strip():
        await _ask_username(message, app, order, error=common.SEND_TEXT)
        return
    raw = message.text.strip()
    username = raw.lower()
    if not valid_username(username):
        await _ask_username(message, app, order, error=texts.USERNAME_INVALID.format(value=esc(fit(raw, 40))))
        return
    if await vpn.username_taken(session, order.panel_id, username) or \
            await vpn.username_on_panel(app, session, order.panel_id, username):
        await _ask_username(message, app, order, error=texts.USERNAME_TAKEN.format(value=esc(username)))
        return
    await _username_chosen(message, app, session, state, user, bot, order, username)


@router.callback_query(VFlowCB.filter(F.action == "rnd"))
async def cb_random_username(
    call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, user: User, bot: Bot
) -> None:
    if await state.get_state() != VpnStates.username.state:
        await _alert(call, texts.ORDER_EXPIRED)
        return
    try:
        order = await vpn.load_order(app, session, user.id, {**await state.get_data(), "username": None})
    except vpn.OrderError as exc:
        await state.clear()
        await _alert(call, exc.message)
        return
    username = await vpn.free_random_username(session, order.panel_id)
    await _username_chosen(call, app, session, state, user, bot, order, username)


async def _username_chosen(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
    order: vpn.Order,
    username: str,
) -> None:
    if order.is_test:
        await _create_test(event, app, session, state, user, bot, order, username)
        return
    await state.update_data(username=username)
    await _show_confirm(event, app, session, state, user)


# ---------------------------------------------------------------- confirm and pay


async def _show_confirm(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    *,
    notice: str = "",
) -> None:
    data = await state.get_data()
    try:
        order = await vpn.load_order(app, session, user.id, data)
    except vpn.OrderError as exc:
        await state.clear()
        await render(event, app, exc.message, keyboards.back_only(_cancel_target(data.get("flow"), data)))
        return
    if order.flow != "renew" and not order.username:
        await state.clear()
        await render(event, app, texts.ORDER_EXPIRED, keyboards.back_only(MenuCB(action="buy")))
        return
    quote, error = await _quote(session, user.id, order, app)
    if error:
        data["code"] = None
        notice = error
    nonce = _nonce()
    data["nonce"] = nonce
    await state.set_data(data)
    await state.set_state(VpnStates.confirm)

    lines = []
    if order.flow == "renew":
        lines.append(texts.LINE_SERVICE.format(username=esc(order.username or "")))
    lines.append(texts.LINE_PLAN.format(plan=esc(order.plan_label)))
    recipient: User | None = None
    if order.gift_to:
        recipient = await session.get(User, order.gift_to)
        recipient_label = vpn.user_display(recipient, order.gift_to) if recipient else str(data.get("gift_name") or order.gift_to)
        lines.append(texts.LINE_GIFT_TO.format(recipient=esc(recipient_label), user_id=order.gift_to))
    if order.flow != "renew":
        lines.append(texts.LINE_USERNAME.format(username=esc(order.username or "")))
    lines.append(texts.LINE_VOLUME.format(volume=vpn.fmt_volume(order.gb)))
    lines.append(texts.LINE_DURATION.format(duration=vpn.fmt_duration(order.days)))
    if order.user_limit:
        lines.append(texts.LINE_USERS.format(users=vpn.fmt_users(order.user_limit)))
    lines.append(texts.LINE_PRICE.format(price=money(quote.base_price)))
    if quote.discount_amount:
        lines.append(texts.LINE_DISCOUNT.format(code=esc(quote.code or ""), amount=money(quote.discount_amount)))
    lines.append(texts.LINE_PAYABLE.format(amount=money(quote.final_price)))
    body = "\n".join(lines)
    if order.custom:
        cfg = await vpn.custom_config(app)
        body = f"{body}\n\n{vpn.custom_breakdown(cfg, order.gb, order.days)}"
    missing = quote.final_price - user.balance
    note = (
        texts.CONFIRM_NOTE_RENEW
        if order.flow == "renew"
        else (texts.CONFIRM_NOTE_GIFT if order.gift_to else texts.CONFIRM_NOTE)
    )
    text = texts.CONFIRM.format(
        title=texts.RENEW_TITLE if order.flow == "renew" else texts.CONFIRM_TITLE,
        lines=body,
        balance=money(user.balance),
        low=texts.CONFIRM_LOW_BALANCE.format(missing=money(missing)) if missing > 0 else "",
        note=note,
    )
    if notice:
        text = f"{notice}\n\n{text}"
    allow_discount = quote.discount_code_id is None and order.base_price > 0
    if order.flow == "renew":
        service, account = await vpn.load_vpn_service(session, int(order.service_id or 0))
        options = await vpn.renew_options(session, service, account) if service and account else []
        other_plans = any(p.id != order.product_id for p in options)
        markup = keyboards.renew_confirm(
            int(order.service_id or 0), nonce, allow_discount=allow_discount, other_plans=other_plans
        )
    else:
        markup = keyboards.confirm(
            nonce,
            allow_discount=allow_discount,
            cancel_cb=_cancel_target(order.flow, data),
            is_gift=bool(order.gift_to),
            allow_gift=order.flow in ("buy", "custom"),
        )
    await render(event, app, text, markup)


@router.callback_query(VFlowCB.filter(F.action == "confirm"))
async def cb_back_to_confirm(
    call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    data = await state.get_data()
    flow = data.get("flow")
    if flow not in ("buy", "custom", "renew") or (flow != "renew" and not data.get("username")):
        await state.clear()
        await _alert(call, texts.ORDER_EXPIRED)
        await _show_categories(call, app, session)
        return
    await _show_confirm(call, app, session, state, user)


@router.message(VpnStates.confirm)
async def msg_while_confirm(
    message: Message, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    await _show_confirm(message, app, session, state, user, notice=texts.CONFIRM_USE_BUTTONS)


@router.callback_query(VFlowCB.filter(F.action == "pay"))
async def cb_pay(
    call: CallbackQuery,
    callback_data: VFlowCB,
    state: FSMContext,
    app: App,
    session: AsyncSession,
    user: User,
    bot: Bot,
) -> None:
    data = await state.get_data()
    if (
        await state.get_state() != VpnStates.confirm.state
        or not callback_data.n
        or data.get("nonce") != callback_data.n
    ):
        await _alert(call, texts.ORDER_EXPIRED)
        return
    if not await _acquire(app, f"vipbot:vpn:pay:{user.id}:{callback_data.n}"):
        await _alert(call, texts.PROCESSING_ALERT)
        return
    await state.clear()
    if data.get("flow") == "renew":
        await _pay_renewal(call, app, session, state, user, bot, data)
    else:
        await _pay_purchase(call, app, session, state, user, bot, data)


async def _insufficient(call: CallbackQuery, app: App, exc: InsufficientBalance, back: CallbackData) -> None:
    text = common.INSUFFICIENT_BALANCE.format(
        balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
    )
    await render(call, app, text, common_kb.insufficient_balance(exc.missing, back))


async def _pay_purchase(
    call: CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
    data: dict[str, Any],
) -> None:
    order: vpn.Order | None = None
    recipient: User | None = None
    try:
        order = await vpn.load_order(app, session, user.id, data)
        if order.gift_to:
            recipient = await session.get(User, order.gift_to)
            if recipient is None or recipient.id == user.id or recipient.is_banned:
                raise vpn.OrderError(texts.GIFT_BANNED_RECIPIENT if (recipient and recipient.is_banned) else texts.GIFT_RECIPIENT_NOT_FOUND)
        quote = await purchase.quote_price(
            session, user_id=user.id, kind=ProductKind.VPN, base_price=order.base_price, code=order.code, app=app
        )
        placed = await vpn.place_order(app, session, user_id=user.id, order=order, quote=quote)
    except vpn.OrderError as exc:
        await render(call, app, exc.message, keyboards.back_only(MenuCB(action="buy")))
        return
    except DiscountError as exc:
        await state.set_data({**data, "code": None})
        await _show_confirm(call, app, session, state, user, notice=common.DISCOUNT_ERRORS.get(exc.reason, common.ERROR))
        return
    except vpn.UsernameTaken:
        assert order is not None
        await state.set_data({**data, "username": None, "nonce": None})
        await state.set_state(VpnStates.username)
        await _ask_username(call, app, order, error=texts.USERNAME_TAKEN.format(value=esc(order.username or "")))
        return
    except InsufficientBalance as exc:
        assert order is not None
        with contextlib.suppress(Exception):
            import json as _json

            payload = {
                "flow": data.get("flow"),
                "pid": data.get("pid"),
                "gb": data.get("gb"),
                "days": data.get("days"),
                "cid": data.get("cid"),
                "username": data.get("username"),
                "code": data.get("code"),
                "gift_to": data.get("gift_to"),
                "required": exc.required,
            }
            await app.redis.set(f"vipbot:pending_auto_buy:{user.id}", _json.dumps(payload), ex=3600)
        await _insufficient(call, app, exc, _topup_back(order))
        return

    await session.commit()  # paid + reserved: safe before the slow panel call
    await vpn.notify_referral(bot, placed.checkout)
    await render(call, app, texts.PROCESSING)
    invoice_code = placed.invoice.code if placed.invoice else "—"
    outcome = await vpn.provision(app, session, placed.service)
    if outcome.ok:
        await session.commit()
        gift_from = vpn.user_display(user, user.id) if order.gift_to else None
        delivery = await vpn.build_delivery(
            app,
            bot,
            session,
            placed.service,
            category=order.category_title,
            renamed_from=outcome.renamed_from,
            invoice_code=invoice_code,
            gift_from=gift_from,
        )
        if order.gift_to:
            delivered_ok = await vpn.send_delivery_to(bot, order.gift_to, delivery)
            if delivered_ok and delivery.document is None:
                await vpn.send_attachments(bot, order.gift_to, placed.account)
            buyer_text = texts.GIFT_SENT_BUYER.format(
                recipient=esc(vpn.user_display(recipient, order.gift_to)),
                recipient_id=order.gift_to,
                plan=esc(order.plan_label),
                username=esc(placed.account.username),
                volume=vpn.fmt_volume(order.gb),
                duration=vpn.fmt_duration(order.days),
                code=esc(invoice_code),
            )
            if not delivered_ok:
                buyer_text += texts.GIFT_SENT_BLOCKED_NOTE
            await render(call, app, buyer_text, keyboards.after_order())
        elif delivery.document is not None:
            # Nova OpenVPN / WireGuard: ship the config file with the service card as its caption
            # so the buyer sees one atomic message instead of a message + a separately-attached file.
            await vpn.send_delivery_to(bot, user.id, delivery)
        else:
            await render(call, app, delivery.text, delivery.markup, photo=delivery.photo)
            await vpn.send_attachments(bot, user.id, placed.account)
        status = texts.ADMIN_STATUS_OK
    elif outcome.status == "no_panel":
        await session.commit()
        if order.gift_to:
            text = texts.GIFT_MANUAL_BUYER.format(
                recipient=esc(vpn.user_display(recipient, order.gift_to)),
                recipient_id=order.gift_to,
                username=esc(placed.account.username),
                code=esc(invoice_code),
            )
        else:
            text = texts.DELIVERY_MANUAL.format(username=esc(placed.account.username), code=invoice_code)
        await render(call, app, text, keyboards.after_order())
        status = texts.ADMIN_STATUS_MANUAL
    elif outcome.status == "name_taken":
        # Retrying against the same name would fail the same way, so refund right now and tell the
        # buyer to pick a different name. We also skip the admin "sale" notification because the
        # service was never delivered.
        amount = await vpn.fail_and_refund(
            session, placed.service, reason="نام کاربری انتخاب‌شده قبلاً روی پنل ثبت شده است",
        )
        await session.commit()
        text = texts.DELIVERY_NAME_TAKEN_REFUNDED.format(
            username=esc(placed.account.username), amount=money(amount),
        )
        await render(call, app, text, keyboards.failed_order())
        return
    elif await vpn.enqueue_retry(app, placed.service.id, 1):
        await session.commit()
        if order.gift_to:
            text = texts.GIFT_QUEUED_BUYER.format(
                recipient=esc(vpn.user_display(recipient, order.gift_to)),
                recipient_id=order.gift_to,
                username=esc(placed.account.username),
                code=esc(invoice_code),
            )
        else:
            text = texts.DELIVERY_QUEUED.format(username=esc(placed.account.username), code=invoice_code)
        await render(call, app, text, keyboards.after_order())
        status = texts.ADMIN_STATUS_RETRY.format(error=esc(outcome.error))
    else:  # no job queue: refund right away instead of leaving the order hanging
        amount = await vpn.fail_and_refund(session, placed.service, reason="خطای ساخت سرویس روی پنل")
        await session.commit()
        text = texts.DELIVERY_FAILED_REFUNDED.format(username=esc(order.username or ""), amount=money(amount))
        await render(call, app, text, keyboards.failed_order())
        await notify_admins(
            bot,
            app,
            texts.ADMIN_DELIVERY_FAILED.format(
                user_id=user.id,
                username=esc(order.username or ""),
                service_id=placed.service.id,
                panel=esc(await vpn.panel_name(session, order.panel_id)),
                error=esc(outcome.error),
                amount=money(amount),
            ),
        )
        return
    await vpn.notify_sale(
        bot, app, user, order, placed, status, manual=status == texts.ADMIN_STATUS_MANUAL, recipient=recipient
    )


async def _pay_renewal(
    call: CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
    data: dict[str, Any],
) -> None:
    order: vpn.Order | None = None
    try:
        order = await vpn.load_order(app, session, user.id, data)
        quote = await purchase.quote_price(
            session, user_id=user.id, kind=ProductKind.VPN, base_price=order.base_price, code=order.code, app=app
        )
        async with session.begin_nested():  # nothing is written if the wallet is short
            result = await purchase.checkout(
                session,
                app,
                user_id=user.id,
                kind=ProductKind.VPN,
                quote=quote,
                title=texts.INVOICE_RENEW_TITLE.format(username=order.username),
                product_id=order.product_id,
                service_id=order.service_id,
                invoice_kind=InvoiceKind.RENEWAL,
            )
    except vpn.OrderError as exc:
        back = ServiceCB(kind="vpn", id=int(data.get("sid") or 0), action="view")
        markup = keyboards.back_only(back) if exc.alert else keyboards.support_only(back)
        await render(call, app, exc.message, markup)
        return
    except DiscountError as exc:
        await state.set_data({**data, "code": None})
        await _show_confirm(call, app, session, state, user, notice=common.DISCOUNT_ERRORS.get(exc.reason, common.ERROR))
        return
    except InsufficientBalance as exc:
        assert order is not None
        with contextlib.suppress(Exception):
            import json as _json

            payload = {
                "flow": data.get("flow"),
                "pid": data.get("pid"),
                "gb": data.get("gb"),
                "days": data.get("days"),
                "cid": data.get("cid"),
                "username": data.get("username"),
                "code": data.get("code"),
                "gift_to": data.get("gift_to"),
                "required": exc.required,
            }
            await app.redis.set(f"vipbot:pending_auto_buy:{user.id}", _json.dumps(payload), ex=3600)
        await _insufficient(call, app, exc, _topup_back(order))
        return

    await session.commit()
    await vpn.notify_referral(bot, result)
    await render(call, app, texts.PROCESSING_RENEW)
    service, account = await vpn.load_vpn_service(session, int(order.service_id or 0))
    assert service is not None and account is not None
    try:
        await vpn.renew_on_panel(app, session, service, account, gb=order.gb, days=order.days)
    except Exception as exc:
        logger.warning("VPN renewal failed for service %s: %r", service.id, exc)
        await purchase.refund(session, result.invoice, reason="خطای پنل در تمدید")
        await session.commit()
        amount = result.invoice.amount
        await render(
            call,
            app,
            texts.RENEW_FAILED.format(amount=money(amount)),
            keyboards.support_only(ServiceCB(kind="vpn", id=service.id, action="view")),
        )
        await notify_admins(
            bot,
            app,
            texts.ADMIN_RENEW_FAILED.format(
                user_id=user.id,
                username=esc(order.username or ""),
                service_id=service.id,
                error=esc(vpn.short_error(exc)),
                amount=money(amount),
            ),
        )
        return
    if order.product_id:
        service.product_id = order.product_id
        account.custom = False
    account.user_limit = order.user_limit
    service.title = vpn.service_title(account.username, order.plan_title)
    await session.commit()
    expiry = jdatetime_str(service.expires_at, app.config.tz) if service.expires_at else texts.UNLIMITED
    text = texts.RENEW_DONE.format(
        username=esc(account.username),
        plan=esc(order.plan_label),
        volume=vpn.fmt_volume(order.gb),
        duration=vpn.fmt_duration(order.days),
        expiry=expiry,
        amount=money(result.invoice.amount),
        code=result.invoice.code,
    )
    await render(call, app, text, keyboards.after_renew(service.id))
    await notify_admins(
        bot,
        app,
        texts.ADMIN_RENEW.format(time=jdatetime_str(datetime.now(timezone.utc), app.config.tz), 
            user=esc(user.mention),
            user_id=user.id,
            username=esc(account.username),
            service_id=service.id,
            plan=esc(order.plan_label),
            amount=money(result.invoice.amount),
            code=result.invoice.code,
        ),
    )


# ---------------------------------------------------------------- custom plan


async def _custom_gb_screen(event: Message | CallbackQuery, app: App, cfg: vpn.CustomConfig, error: str = "") -> None:
    text = texts.CUSTOM_GB.format(min=cfg.min_gb, max=cfg.max_gb, per_gb=money(cfg.per_gb))
    if error:
        text = f"{error}\n\n{text}"
    await render(event, app, text, keyboards.presets("gb", cfg.gb_presets(), texts.GB))


async def _custom_days_screen(
    event: Message | CallbackQuery, app: App, cfg: vpn.CustomConfig, gb: int, error: str = ""
) -> None:
    text = texts.CUSTOM_DAYS.format(
        gb=vpn.fmt_volume(gb), min=cfg.min_days, max=cfg.max_days, per_day=money(cfg.per_day)
    )
    if error:
        text = f"{error}\n\n{text}"
    await render(event, app, text, keyboards.presets("days", cfg.days_presets(), texts.DAYS))


@router.callback_query(VFlowCB.filter(F.action == "custom"))
async def cb_custom(call: CallbackQuery, state: FSMContext, app: App) -> None:
    cfg = await vpn.custom_config(app)
    if not cfg.enabled:
        await _alert(call, texts.CUSTOM_DISABLED)
        return
    await state.set_data({"flow": "custom"})
    await state.set_state(VpnStates.custom_gb)
    await _custom_gb_screen(call, app, cfg)


async def _custom_gb_chosen(event: Message | CallbackQuery, app: App, state: FSMContext, gb: int | None) -> None:
    cfg = await vpn.custom_config(app)
    if not cfg.enabled:
        await state.clear()
        await _problem(event, app, texts.CUSTOM_DISABLED, keyboards.back_only(MenuCB(action="buy")))
        return
    if gb is None:
        await _custom_gb_screen(event, app, cfg, common.INVALID_NUMBER)
        return
    if not cfg.min_gb <= gb <= cfg.max_gb:
        error = texts.CUSTOM_RANGE_ERROR.format(min=cfg.min_gb, max=cfg.max_gb)
        if isinstance(event, CallbackQuery):
            await _alert(event, error)
        await _custom_gb_screen(event, app, cfg, error)
        return
    await state.update_data(gb=gb)
    await state.set_state(VpnStates.custom_days)
    await _custom_days_screen(event, app, cfg, gb)


@router.callback_query(VFlowCB.filter(F.action == "gb"))
async def cb_custom_gb(call: CallbackQuery, callback_data: VFlowCB, state: FSMContext, app: App) -> None:
    if await state.get_state() != VpnStates.custom_gb.state:
        await _alert(call, texts.ORDER_EXPIRED)
        return
    await _custom_gb_chosen(call, app, state, callback_data.v)


@router.message(VpnStates.custom_gb)
async def msg_custom_gb(message: Message, state: FSMContext, app: App) -> None:
    await _custom_gb_chosen(message, app, state, parse_int(message.text))


async def _custom_days_chosen(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    days: int | None,
) -> None:
    cfg = await vpn.custom_config(app)
    data = await state.get_data()
    gb = data.get("gb")
    if not cfg.enabled or not isinstance(gb, int):
        await state.clear()
        await _problem(event, app, texts.CUSTOM_DISABLED if not cfg.enabled else texts.ORDER_EXPIRED,
                       keyboards.back_only(MenuCB(action="buy")))
        return
    if days is None:
        await _custom_days_screen(event, app, cfg, gb, common.INVALID_NUMBER)
        return
    if not cfg.min_days <= days <= cfg.max_days:
        error = texts.CUSTOM_RANGE_ERROR.format(min=cfg.min_days, max=cfg.max_days)
        if isinstance(event, CallbackQuery):
            await _alert(event, error)
        await _custom_days_screen(event, app, cfg, gb, error)
        return
    try:
        order = await vpn.order_for_custom(app, session, gb, days)
    except vpn.OrderError as exc:
        await state.clear()
        await _problem(event, app, exc.message, keyboards.back_only(MenuCB(action="buy")))
        return
    await state.update_data(days=days)
    await state.set_state(VpnStates.username)
    await _ask_username(event, app, order)


@router.callback_query(VFlowCB.filter(F.action == "days"))
async def cb_custom_days(
    call: CallbackQuery, callback_data: VFlowCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    if await state.get_state() != VpnStates.custom_days.state:
        await _alert(call, texts.ORDER_EXPIRED)
        return
    await _custom_days_chosen(call, app, session, state, callback_data.v)


@router.message(VpnStates.custom_days)
async def msg_custom_days(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    await _custom_days_chosen(message, app, session, state, parse_int(message.text))


# ---------------------------------------------------------------- test account


@router.callback_query(MenuCB.filter(F.action == "test"))
async def cb_test(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, user: User) -> None:
    await state.clear()
    from app.handlers.user.downloader import DlCB
    from app.services import downloader as dl_svc

    enabled, gb, days = await vpn.test_config(app)
    dl_test_on = bool(await app.settings.get(K.DL_ENABLED)) and bool(await app.settings.get(K.DL_TEST_ENABLED))
    dl_test_mb = int(await app.settings.get(K.DL_TEST_MB) or 0)
    dl_q = await dl_svc.get_user_quota(app, user.id) if dl_test_on else {"test_claimed": True}
    can_dl_test = dl_test_on and dl_test_mb > 0 and not dl_q.get("test_claimed")

    if not enabled and not can_dl_test:
        await _alert(call, texts.TEST_DISABLED)
        return
    categories = await vpn.test_categories(session) if (enabled and not user.test_used) else []
    if not categories and not can_dl_test:
        if user.test_used:
            await _alert(call, texts.TEST_USED)
        else:
            await render(call, app, texts.TEST_UNAVAILABLE, keyboards.back_only(MenuCB(action="home")))
        return
    if categories:
        markup = keyboards.test_categories(categories)
        if can_dl_test:
            markup.inline_keyboard.insert(-1, [blue(f"📥 تست دانلودر ({dl_test_mb} MB)", DlCB(action="test"))])
        text = texts.TEST_CATEGORIES.format(volume=vpn.fmt_volume(gb), duration=vpn.fmt_duration(days))
        await render(call, app, text, markup)
    else:
        kb = Kb().row(blue(f"📥 دریافت تست دانلودر ({dl_test_mb} MB)", DlCB(action="test"))).back(MenuCB(action="home"))
        await render(call, app, f"🧪 <b>تست رایگان دانلودر</b>\n\nمی‌توانید <b>{dl_test_mb} مگابایت</b> حجم تست دانلود یوتیوب و اینستاگرام دریافت کنید:", kb.markup())


_NOVA_TEST_MODES = (
    ("xray", "📦 V2Ray / Xray"),
    ("openvpn", "🔐 OpenVPN"),
    ("wireguard", "🛡 WireGuard"),
)
_NOVA_TEST_MODE_VALUES = tuple(v for v, _ in _NOVA_TEST_MODES)


@router.callback_query(VTestCB.filter())
async def cb_test_category(
    call: CallbackQuery, callback_data: VTestCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    if user.test_used:
        await _alert(call, texts.TEST_USED)
        return
    try:
        order = await vpn.order_for_test(app, session, callback_data.id)
    except vpn.OrderError as exc:
        await _alert(call, exc.message)
        return
    panel = await session.get(Panel, order.panel_id) if order.panel_id else None
    # On Nova the buyer first picks which protocol they want the test on (Xray / OpenVPN /
    # WireGuard). The admin can restrict this per category via `test_modes`; we only offer the
    # protocols they enabled. On every other panel type (and when only one protocol is allowed)
    # we skip the picker and go straight to the username step.
    if panel is not None and panel.type == "nova":
        category = await session.get(Category, order.category_id)
        allowed = [m for m in (category.test_modes or []) if m in _NOVA_TEST_MODE_VALUES] if category else []
        modes = [(v, label) for v, label in _NOVA_TEST_MODES if not allowed or v in allowed]
        if not callback_data.mode and len(modes) > 1:
            kb = Kb()
            for value, label in modes:
                kb.row(blue(label, VTestCB(id=callback_data.id, mode=value)))
            kb.back(MenuCB(action="test"))
            await render(call, app, texts.TEST_PICK_MODE, kb.markup())
            return
        # Resolve the chosen mode, constrained to the allowed set.
        picked = (callback_data.mode or "").lower()
        allowed_values = [v for v, _ in modes]
        mode = picked if picked in allowed_values else (allowed_values[0] if allowed_values else "xray")
    else:
        mode = (callback_data.mode or "xray").lower()
    await state.set_data({"flow": "test", "cid": order.category_id, "nova_mode": mode})
    await state.set_state(VpnStates.username)
    await _ask_username(call, app, order)


async def _create_test(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
    order: vpn.Order,
    username: str,
) -> None:
    """Create the free test account. The user row stays locked until the account exists, so a second
    (double) click waits and then sees `test_used`; `test_used` is set only after the panel succeeded."""
    lock_key = f"vipbot:vpn:test:{user.id}"
    if not await _acquire(app, lock_key, 120):
        await _problem(event, app, texts.PROCESSING_ALERT, keyboards.back_only(MenuCB(action="home")))
        return
    try:
        user_id = user.id
        locked = (
            await session.execute(
                select(User).where(User.id == user_id).with_for_update().execution_options(populate_existing=True)
            )
        ).scalar_one()
        if locked.test_used:
            await state.clear()
            await _problem(event, app, texts.TEST_USED, keyboards.back_only(MenuCB(action="home")))
            return
        order.username = username
        try:
            placed = await vpn.place_order(app, session, user_id=user_id, order=order, quote=None)
        except vpn.UsernameTaken:
            await _ask_username(event, app, order, error=texts.USERNAME_TAKEN.format(value=esc(username)))
            return
        except vpn.OrderError as exc:
            await state.clear()
            await _problem(event, app, exc.message, keyboards.back_only(MenuCB(action="home")))
            return
        data = await state.get_data()
        nova_mode = str(data.get("nova_mode") or "").lower() or None
        await state.clear()
        await render(event, app, texts.PROCESSING)
        outcome = await vpn.provision(app, session, placed.service, nova_delivery=nova_mode)
        if not outcome.ok:
            if outcome.status == "name_taken":
                # Panel-side race: the chosen name was taken at creation time. Drop the attempt and
                # bounce the buyer back to the username step so they can pick another name.
                await session.rollback()
                await _ask_username(
                    event, app, order, error=texts.USERNAME_TAKEN.format(value=esc(username)),
                )
                return
            await session.rollback()  # nothing is kept; the user may try again later
            await render(event, app, texts.TEST_FAILED, keyboards.back_only(MenuCB(action="home")))
            return
        locked.test_used = True
        await session.commit()
        delivery = await vpn.build_delivery(
            app, bot, session, placed.service, category=order.category_title, renamed_from=outcome.renamed_from
        )
        if delivery.document is not None:
            # Nova OpenVPN / WireGuard test: the config file rides as the document with the service
            # card as caption, matching the paid flow.
            await vpn.send_delivery_to(bot, user.id, delivery)
        else:
            await render(event, app, delivery.text, delivery.markup, photo=delivery.photo)
            await vpn.send_attachments(bot, user.id, placed.account)
        await notify_admins(
            bot,
            app,
            texts.ADMIN_TEST.format(
                user=esc(locked.mention),
                user_id=user_id,
                username=esc(placed.account.username),
                category=esc(order.category_title or ""),
            ),
        )
    finally:
        await _release(app, lock_key)


# ---------------------------------------------------------------- my VPN service


async def _owned_service(
    call: CallbackQuery, session: AsyncSession, user: User, service_id: int
) -> tuple[Service, VpnAccount] | None:
    service, account = await vpn.load_vpn_service(session, service_id)
    if service is None or account is None or service.user_id != user.id:
        await _alert(call, common.NOT_ALLOWED)
        return None
    return service, account


def _view_text(
    app: App, service: Service, account: VpnAccount, plan: str, result: vpn.SyncResult | None
) -> str:
    info = result.info if result else None
    if info is not None:
        limit = info.data_limit_bytes
    else:
        limit = gb_to_bytes(account.data_limit_gb) if account.data_limit_gb else None
    used = account.used_bytes or 0
    if limit:
        ratio = min(1.0, used / limit)
        usage = texts.VIEW_USAGE_PERCENT.format(
            used=vpn.fmt_bytes(used), total=vpn.fmt_bytes(limit), percent=round(ratio * 100)
        )
        bar = vpn.usage_bar(ratio) + "\n"
    else:
        usage = texts.VIEW_USAGE.format(used=vpn.fmt_bytes(used), total=texts.UNLIMITED)
        bar = ""
    days_left = remaining_days(service.expires_at)
    if days_left is None:
        remaining = texts.UNLIMITED
    elif days_left == 0:
        remaining = texts.REMAINING_EXPIRED
    else:
        remaining = texts.REMAINING_DAYS.format(n=days_left)
    extra = ""
    if account.is_test:
        extra += texts.VIEW_TEST_BADGE
    if account.user_limit:
        extra += texts.VIEW_USERS.format(users=vpn.fmt_users(account.user_limit))
    if info is not None and info.online_at is not None:
        extra += texts.VIEW_ONLINE.format(online=jdatetime_str(info.online_at, app.config.tz))
    # Nova OpenVPN hands out credentials, not a link, so the screen has to print them — without
    # them it showed a service card with nothing actionable on it at all.
    mode = vpn._nova_mode_of(account)
    if mode == "openvpn":
        fields = vpn._parse_ovpn_fields(vpn._openvpn_file_body(account) or "")
        extra += texts.VIEW_OPENVPN.format(
            server=esc(fields["server"]),
            port=esc(fields["port"]),
            proto=esc(fields["proto"]),
            user=esc(fields["user"] or vpn.display_username(account)),
            password=esc(fields["password"] or "—"),
        )
    elif mode == "wireguard":
        extra += texts.VIEW_WIREGUARD
    if vpn.config_files(account):
        extra += texts.VIEW_FILE_HINT
    note = ""
    if result is not None and result.error == "unreachable":
        note = texts.VIEW_PANEL_DOWN
    elif result is not None and result.error == "not_found":
        note = texts.VIEW_NOT_FOUND_ON_PANEL
    link = vpn.service_link(account)
    return texts.SERVICE_VIEW.format(
        username=esc(vpn.display_username(account)),
        plan=esc(plan),
        status=common.SERVICE_STATUS.get(service.status, service.status),
        usage=usage,
        bar=bar,
        remaining=remaining,
        expiry=jdatetime_str(service.expires_at, app.config.tz) if service.expires_at else texts.UNLIMITED,
        extra=extra,
        link=texts.VIEW_LINK.format(link=esc(link)) if link else "",
        synced=jdatetime_str(account.last_synced_at, app.config.tz) if account.last_synced_at else texts.VIEW_NEVER,
        note=note,
    )


@router.callback_query(ServiceCB.filter((F.kind == "vpn") & F.action.in_({"view", "refresh"})))
async def cb_service_view(
    call: CallbackQuery, callback_data: ServiceCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    await state.clear()
    owned = await _owned_service(call, session, user, callback_data.id)
    if owned is None:
        return
    service, account = owned
    plan, category = await vpn.describe_plan(session, service, account)
    plan = vpn.plan_label(plan, category)
    if service.status == ServiceStatus.PENDING.value:
        text = texts.SERVICE_PENDING.format(username=esc(account.username), plan=esc(plan))
        await render(call, app, text, keyboards.service_simple(service.id))
        return
    if service.status == ServiceStatus.FAILED.value:
        text = texts.SERVICE_FAILED.format(username=esc(vpn.display_username(account)))
        await render(call, app, text, keyboards.back_only(MenuCB(action="services")))
        return
    result: vpn.SyncResult | None = None
    if service.status in vpn.RENEWABLE_STATUSES and account.panel_id:
        await session.commit()  # release row locks before the slow panel call
        result = await vpn.sync_service(app, session, service, account)
    if callback_data.action == "refresh":
        with contextlib.suppress(TelegramBadRequest):
            await call.answer(texts.REFRESHED if result is not None and result.info is not None else texts.REFRESH_FAILED)
    from app.services import menu_items
    from app.services.speedtest_render import resolve_speedtest_url

    st_on = menu_items.is_on(await menu_items.disabled(app), "speedtest")
    st_url = await resolve_speedtest_url(app) if st_on else None
    await render(call, app, _view_text(app, service, account, plan, result), keyboards.service_view(service, account, speedtest_url=st_url))


@router.callback_query(ServiceCB.filter((F.kind == "vpn") & (F.action == "pinghost")))
async def cb_service_pinghost(
    call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User, bot: Bot
) -> None:
    owned = await _owned_service(call, session, user, callback_data.id)
    if owned is None:
        return
    _, account = owned
    import ipaddress
    from urllib.parse import urlparse
    from aiogram.types import BufferedInputFile
    from app.db.models import Panel
    from app.handlers.user.checkhost import _bot_identity, _caption, _kb
    from app.services import checkhost as ch
    from app.services.checkhost_render import render_report_png

    candidates: list[str] = []
    link = vpn.service_link(account)
    if link:
        candidates.append(urlparse(link).hostname or "")
    for item_link in (account.links or []):
        if "://" in item_link:
            candidates.append(urlparse(item_link).hostname or "")
    if account.panel_id:
        panel = await session.get(Panel, account.panel_id)
        if panel is not None and panel.base_url:
            candidates.append(urlparse(panel.base_url).hostname or "")

    parsed: tuple[str, str] | None = None
    for host in candidates:
        host = (host or "").strip()
        if not host or host.lower() in ("localhost", "127.0.0.1", "::1"):
            continue
        try:
            ip_obj = ipaddress.ip_address(host)
            if ip_obj.is_private or ip_obj.is_loopback or ip_obj.is_link_local:
                continue
        except ValueError:
            pass
        parsed = ch.extract_target(host)
        if parsed is not None:
            break

    if parsed is None:
        await _alert(call, "❗️ آدرس عمومی سرور برای این سرویس یافت نشد.")
        return

    target, kind = parsed
    with contextlib.suppress(Exception):
        await call.answer("🏓 در حال بررسی پینگ سرور...")
    status_msg = await bot.send_message(
        call.from_user.id,
        f"🔄 در حال بررسی پینگ سرور <code>{esc(target)}</code>…",
    )
    brand_name, bot_handle = await _bot_identity(bot)
    try:
        report, detail_lines, raw = await ch.run_check(
            app, target, kind, mode="ping", brand_name=brand_name, bot_handle=bot_handle
        )
        try:
            png_bytes = await asyncio.to_thread(render_report_png, report)
            token = await ch.save_session_cache(app, target, kind, raw["info"], detail_lines)
            await bot.send_photo(
                chat_id=call.from_user.id,
                photo=BufferedInputFile(png_bytes, filename=f"checkhost-{target}.png"),
                caption=_caption(report.probe_label, target, raw["info"], bot_handle),
                reply_markup=_kb(token, "ping"),
            )
            with contextlib.suppress(Exception):
                await status_msg.delete()
        except Exception as photo_exc:
            logger.warning("Service pinghost photo send failed for %s: %s", target, photo_exc, exc_info=True)
            summary_lines = detail_lines[:]
            body = "\n".join(summary_lines) or "—"
            if len(body) > 3800:
                body = body[:3800] + "\n…"
            with contextlib.suppress(Exception):
                await status_msg.edit_text(
                    f"🏓 <b>نتیجه پینگ سرور</b> <code>{esc(target)}</code>\n\n{body}"
                )
    except Exception as exc:
        logger.warning("Service pinghost failed for %s: %s", target, exc)
        with contextlib.suppress(Exception):
            await status_msg.edit_text(
                f"❗️ خطا در بررسی پینگ سرور <code>{esc(target)}</code>. لطفاً چند لحظه دیگر دوباره تلاش کنید."
            )


@router.callback_query(ServiceCB.filter((F.kind == "vpn") & (F.action == "qr")))
async def cb_service_qr(
    call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User, bot: Bot
) -> None:
    owned = await _owned_service(call, session, user, callback_data.id)
    if owned is None:
        return
    service, account = owned
    link = vpn.service_link(account)
    if not link or service.status in (ServiceStatus.PENDING.value, ServiceStatus.FAILED.value):
        await _alert(call, texts.NO_LINK)
        return
    plan, category = await vpn.describe_plan(session, service, account)
    png = await subscription_qr(app, bot, link, lines=vpn.qr_lines(app, service, account, category or plan))
    caption = texts.QR_CAPTION.format(username=esc(vpn.display_username(account)), link=esc(link))
    if len(caption) > vpn.CAPTION_LIMIT:
        caption = texts.QR_CAPTION.format(username=esc(vpn.display_username(account)), link="…")
    await render(call, app, caption, keyboards.back_to_service(service.id), photo=png)


@router.callback_query(ServiceCB.filter((F.kind == "vpn") & (F.action == "monitor")))
async def cb_service_monitor(
    call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User
) -> None:
    """Live monitoring of the config's server from inside Iran (works for test and paid configs)."""
    owned = await _owned_service(call, session, user, callback_data.id)
    if owned is None:
        return
    service, account = owned
    from app.services import monitor
    from app.texts import monitor as mon_t
    # every inbound/location of this subscription, by name + flag — read live from the sub itself
    targets = await monitor.subscription_targets(app, account.sub_url or "")
    if not targets:  # sub unreachable → fall back to the stored config links / sub host
        targets = monitor.group_targets([(account.sub_url, account.links)])
    if not targets:
        await _alert(call, mon_t.USER_NO_HOST)
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()
    notice = None  # a visible "please wait" message, since the live check takes a few seconds
    with contextlib.suppress(Exception):
        notice = await call.message.answer(mon_t.USER_WAIT)
    intl = await monitor.check_international(app)  # fresh each press
    reports = await monitor.check_many(app, targets)
    up = sum(1 for r in reports if r.up)
    best = min((r.iran_avg for r in reports if r.iran_avg is not None), default=None)
    intl_label = {"good": "عالی 🟢", "degraded": "متوسط 🟡", "poor": "ضعیف 🔴"}.get(intl.status, mon_t.NONE)
    caption = mon_t.USER_RESULT.format(
        online=up, servers=len(reports),
        best=f"{best:.0f}ms" if best is not None else mon_t.NONE,
        intl=intl_label,
    )
    card = None
    with contextlib.suppress(Exception):
        import asyncio as _asyncio

        from app.services.settings import K
        from app.utils.monitorcards import render as render_card
        name = str(vpn.display_username(account))
        brand = str(await app.settings.get(K.QR_BRAND_NAME) or await app.settings.get(K.SHOP_NAME) or "SpeedVipBot")
        card = await _asyncio.to_thread(render_card, name, mon_t.USER_SUBTITLE.format(n=len(reports)), reports,
                                        intl, brand=brand)
    if notice is not None:
        with contextlib.suppress(Exception):
            await notice.delete()
    await render(call, app, caption, keyboards.back_to_service(service.id), photo=card)


@router.callback_query(ServiceCB.filter((F.kind == "vpn") & (F.action == "file")))
async def cb_service_config_file(
    call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User
) -> None:
    """Re-send the .ovpn / .conf of a Nova OpenVPN or WireGuard service.

    The buyer gets the file once at delivery; Telegram chats get cleared, so the service screen
    offers it again. We send the file stored on the account when there is one; otherwise (e.g. a
    WireGuard account whose .conf was never cached, or was wiped by a sync) it is fetched live from
    the panel and stored, so re-delivery works for every OpenVPN / WireGuard service."""
    owned = await _owned_service(call, session, user, callback_data.id)
    if owned is None:
        return
    service, account = owned
    if not await vpn.deliver_config_files(app, session, service, account):
        await _alert(call, texts.CONFIG_FILE_NONE)
        return
    await vpn.send_attachments(call.bot, call.from_user.id, account)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(texts.CONFIG_FILE_SENT)


@router.callback_query(ServiceCB.filter((F.kind == "vpn") & (F.action == "links")))
async def cb_service_links(
    call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User
) -> None:
    owned = await _owned_service(call, session, user, callback_data.id)
    if owned is None:
        return
    service, account = owned
    display_links = vpn.share_links(account)
    if not display_links:
        await _alert(call, texts.NO_LINK)
        return
    items: list[str] = []
    total = 0
    for index, link in enumerate(display_links, 1):
        line = f"{index}. <code>{esc(link)}</code>"
        if total + len(line) > 3300:
            items.append(texts.LINKS_MORE.format(n=len(account.links) - index + 1))
            break
        items.append(line)
        total += len(line)
    text = texts.LINKS.format(username=esc(account.username), links="\n\n".join(items))
    await vpn.send_attachments(call.bot, call.from_user.id, account)
    await render(call, app, text, keyboards.back_to_service(service.id))


# ---------------------------------------------------------------- renewals


@router.callback_query(MenuCB.filter(F.action == "renew"))
async def cb_renew_list(
    call: CallbackQuery, callback_data: MenuCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    await state.clear()
    page = max(0, callback_data.arg)
    query = (
        select(Service)
        .outerjoin(VpnAccount, VpnAccount.service_id == Service.id)
        .where(
            Service.user_id == user.id,
            Service.kind.in_(RENEWABLE_KINDS),
            Service.status.in_(vpn.RENEWABLE_STATUSES),
            or_(VpnAccount.service_id.is_(None), VpnAccount.is_test.is_(False)),
        )
        .order_by(Service.expires_at.asc().nulls_last(), Service.id.desc())
    )
    services = (await session.execute(query.offset(page * RENEW_PAGE).limit(RENEW_PAGE + 1))).scalars().all()
    if not services:
        await render(call, app, texts.RENEW_EMPTY, keyboards.renew_empty())
        return
    markup = keyboards.renew_list(services[:RENEW_PAGE], page, len(services) > RENEW_PAGE)
    await render(call, app, texts.RENEW_LIST, markup)


async def _show_renew_plans(
    call: CallbackQuery, app: App, session: AsyncSession, service: Service, account: VpnAccount
) -> None:
    options = await vpn.renew_options(session, service, account)
    back = ServiceCB(kind="vpn", id=service.id, action="view")
    if not options:
        await render(call, app, texts.RENEW_NO_PLANS, keyboards.support_only(back))
        return
    text = texts.RENEW_PLANS.format(username=esc(account.username))
    await render(call, app, text, keyboards.renew_plans(service.id, options))


async def _renew_problem(call: CallbackQuery, app: App, service_id: int, exc: vpn.OrderError) -> None:
    if exc.alert:
        await _alert(call, exc.message)
        return
    back = ServiceCB(kind="vpn", id=service_id, action="view")
    await render(call, app, exc.message, keyboards.support_only(back))


@router.callback_query(ServiceCB.filter((F.kind == "vpn") & (F.action == "renew")))
async def cb_service_renew(
    call: CallbackQuery, callback_data: ServiceCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    await state.clear()
    owned = await _owned_service(call, session, user, callback_data.id)
    if owned is None:
        return
    service, account = owned
    try:
        order = await vpn.order_for_renew(app, session, user.id, service.id)
    except vpn.OrderError as exc:
        if exc.code == "no_plans":
            await _show_renew_plans(call, app, session, service, account)
        else:
            await _renew_problem(call, app, service.id, exc)
        return
    await state.set_data({"flow": "renew", "sid": service.id, "pid": order.product_id})
    await _show_confirm(call, app, session, state, user)


@router.callback_query(VRenewCB.filter(F.action == "plans"))
async def cb_renew_plans(
    call: CallbackQuery, callback_data: VRenewCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    owned = await _owned_service(call, session, user, callback_data.id)
    if owned is None:
        return
    service, account = owned
    try:
        await vpn.order_for_renew(app, session, user.id, service.id)
    except vpn.OrderError as exc:
        if exc.code != "no_plans":
            await _renew_problem(call, app, service.id, exc)
            return
    await state.set_state(None)
    await _show_renew_plans(call, app, session, service, account)


@router.callback_query(VRenewCB.filter(F.action == "pick"))
async def cb_renew_pick(
    call: CallbackQuery, callback_data: VRenewCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    owned = await _owned_service(call, session, user, callback_data.id)
    if owned is None:
        return
    try:
        order = await vpn.order_for_renew(app, session, user.id, callback_data.id, callback_data.arg or None)
    except vpn.OrderError as exc:
        await _renew_problem(call, app, callback_data.id, exc)
        return
    await state.set_data({"flow": "renew", "sid": callback_data.id, "pid": order.product_id})
    await _show_confirm(call, app, session, state, user)


__all__ = ["router"]
