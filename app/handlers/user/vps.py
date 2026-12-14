"""VPS: catalogue by location, plan details, Ubuntu version choice, purchase, the server panel
(ServiceCB kind='vps'), renewal, the request system (rebuild / reboot / power / settings / problem)
and the host health check. Entry point: MenuCB(action='vps').

Owner: feature C1.
"""

from __future__ import annotations

import contextlib
import secrets
from collections.abc import AsyncIterator
from datetime import datetime, timedelta, timezone

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ProductKind, ServiceStatus, VpsAction
from app.db.models import Product, Service, User, VpsRequest
from app.filters import IsPrivate
from app.keyboards import vps as kb
from app.keyboards.common import MenuCB, ServiceCB, insufficient_balance
from app.services import health
from app.services import vps as svc
from app.services.notify import notify_admins, safe_send
from app.services.purchase import DiscountError, InsufficientBalance, Quote, quote_price
from app.services.settings import K
from app.states.vps import VpsReq, VpsShop
from app.texts import common
from app.texts import vps as T
from app.ui import rich as rich_ui
from app.ui.screen import render
from app.utils.jalali import jdate, jdatetime_str, remaining_days
from app.utils.text import esc, fit, money, num

router = Router(name="user.vps")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

TOKEN_KEY = "vps_token"  # one-time token of the confirm screen currently shown (double-click guard)
CODES_KEY = "vps_codes"  # discount codes typed by the user: {"p<plan id>": code, "r<service id>": code}
LOCK_KEY = "vipbot:vps:pay:{user_id}"


def _not_command(message: Message) -> bool:
    """Let /start, /menu, ... reach their own handlers even while a VPS form is open."""
    return not (message.text or "").startswith("/")


async def _alert(call: CallbackQuery, text: str) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(text[:200], show_alert=True)


def _with_notice(notice: str | None, text: str) -> str:
    return f"{notice}\n\n{text}" if notice else text


# ---------------------------------------------------------------- FSM data helpers


async def _codes(state: FSMContext) -> dict[str, str]:
    return dict((await state.get_data()).get(CODES_KEY) or {})


async def _set_code(state: FSMContext, key: str, code: str | None) -> None:
    codes = await _codes(state)
    if code:
        codes[key] = code
    else:
        codes.pop(key, None)
    await state.update_data({CODES_KEY: codes})


async def _new_token(state: FSMContext) -> str:
    token = secrets.token_hex(4)
    await state.update_data({TOKEN_KEY: token})
    return token


async def _take_token(state: FSMContext, token: str) -> bool:
    data = await state.get_data()
    if not token or data.get(TOKEN_KEY) != token:
        return False
    await state.update_data({TOKEN_KEY: None})
    return True


@contextlib.asynccontextmanager
async def _user_lock(app: App, user_id: int) -> AsyncIterator[bool]:
    """Serialises payments of one user (two fast clicks on «pay»)."""
    key = LOCK_KEY.format(user_id=user_id)
    try:
        acquired = bool(await app.redis.set(key, 1, ex=30, nx=True))
    except Exception:  # Redis trouble: rely on the token + DB locks
        acquired, key = True, ""
    try:
        yield acquired
    finally:
        if acquired and key:
            with contextlib.suppress(Exception):
                await app.redis.delete(key)


async def _quote(session: AsyncSession, state: FSMContext, user_id: int, key: str, base_price: int, app: App | None = None) -> Quote:
    """Price with festival/stored discount code (dropped silently if it is no longer valid)."""
    code = (await _codes(state)).get(key)
    if code:
        try:
            return await quote_price(session, user_id=user_id, kind=ProductKind.VPS, base_price=base_price, code=code, app=app)
        except DiscountError:
            await _set_code(state, key, None)
    return await quote_price(session, user_id=user_id, kind=ProductKind.VPS, base_price=base_price, code=None, app=app)


async def _notify_referrer(bot: Bot, referrer_id: int | None, amount: int) -> None:
    if referrer_id and amount:
        await safe_send(bot, referrer_id, T.REFERRAL_REWARD.format(amount=money(amount)))


# ================================================================================  catalogue


@router.callback_query(MenuCB.filter(F.action == "vps"))
async def shop_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.set_state(None)
    await _show_shop(call, app, session)


@router.callback_query(MenuCB.filter(F.action == "host"))
async def host_shop_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.set_state(None)
    await _show_host_shop(call, app, session)


async def _show_host_shop(event: Message | CallbackQuery, app: App, session: AsyncSession, notice: str | None = None) -> None:
    plans = await svc.host_plans(session)
    if not plans:
        await render(event, app, _with_notice(notice, T.HOST_SHOP_EMPTY), kb.host_empty())
        return
    prices = [p.price for p in plans if svc.in_stock(p)]
    if await app.settings.get(K.RICH_UI_ENABLED):
        summary_rows: list[tuple[str, str]] = [
            ("📦 پلن‌های هاست", f"<b>{num(len(plans))} پلن هاست</b>"),
        ]
        if prices:
            summary_rows.append(("💰 شروع قیمت از", f"<b>{money(min(prices))}</b>"))
        plan_rows = [
            [
                esc(fit(p.title, 22)),
                esc(str((p.specs or {}).get("host_panel") or "میزبانی وب")),
                money(p.price),
            ]
            for p in plans[:10]
        ]
        text = "\n\n".join([
            rich_ui.heading("🌐 خرید هاست"),
            rich_ui.kv_table(summary_rows),
            rich_ui.grid_table(["🌐 پلن هاست", "🧰 کنترل‌پنل", "💰 قیمت"], plan_rows),
            rich_ui.quote("برای مشاهده مشخصات کامل و سفارش، پلن مورد نظر را انتخاب کنید 👇"),
        ])
    else:
        text = T.HOST_SHOP_HOME.format(
            count=num(len(plans)),
            price=T.LOCATION_PLANS_FROM.format(price=money(min(prices))) if prices else "",
        )
    await render(event, app, _with_notice(notice, text), kb.host_shop(plans))


async def _show_shop(event: Message | CallbackQuery, app: App, session: AsyncSession, notice: str | None = None) -> None:
    infos = await svc.shop_locations(session)
    if not infos:
        await render(event, app, _with_notice(notice, T.SHOP_EMPTY), kb.shop_empty())
        return
    options = await svc.os_options(app, enabled_only=True)
    versions = " / ".join(o["label"] for o in options)
    if await app.settings.get(K.RICH_UI_ENABLED):
        loc_rows = [
            [
                f"{(i.category.icon or '').strip()} {esc(fit(i.category.title, 24))}".strip(),
                f"🟢 {num(i.available)} موجود" if i.available else "🔴 ناموجود",
            ]
            for i in infos[:10]
        ]
        text = "\n\n".join([
            rich_ui.heading("🖥 خرید سرور مجازی (VPS)"),
            rich_ui.grid_table(["📍 لوکیشن", "📊 وضعیت"], loc_rows),
            rich_ui.kv_table([("💿 سیستم‌عامل‌های پشتیبانی‌شده", versions or "—")]),
            rich_ui.quote("لوکیشن مورد نظر خود را از دکمه‌های زیر انتخاب کنید 👇"),
        ])
    else:
        text = T.SHOP_HOME.format(versions=versions)
    await render(event, app, _with_notice(notice, text), kb.shop_home(infos))


@router.callback_query(kb.VpsCB.filter(F.action == "loc"))
async def location(call: CallbackQuery, callback_data: kb.VpsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.set_state(None)
    await _show_location(call, app, session, callback_data.id, dc=callback_data.arg)


async def _show_location(
    event: Message | CallbackQuery, app: App, session: AsyncSession, category_id: int, notice: str | None = None,
    dc: str = "",
) -> None:
    category = await svc.get_location(session, category_id)
    if category is None:
        await _show_shop(event, app, session, notice=T.LOCATION_UNAVAILABLE)
        return
    all_plans = await svc.location_plans(session, category.id)
    types = svc.datacenter_types(all_plans)
    if dc not in types:
        dc = ""
    plans = [p for p in all_plans if svc.datacenter_type(p) == dc] if dc else all_plans
    flag, title = category.icon or "📍", esc(category.title)
    if not all_plans:
        await render(event, app, _with_notice(notice, T.LOCATION_EMPTY.format(flag=flag, title=title)),
                     kb.location_plans([], category.id))
        return
    prices = [p.price for p in plans if svc.in_stock(p)]
    price_part = T.LOCATION_PLANS_FROM.format(price=money(min(prices))) if prices else ""
    if await app.settings.get(K.RICH_UI_ENABLED):
        parts = [rich_ui.heading(f"{flag} پلن‌های سرور — {title}".strip())]
        if category.description:
            parts.append(f"<i>{esc(category.description)}</i>")
        parts.extend([
            rich_ui.kv_table([
                ("📍 لوکیشن", f"{flag} {title}".strip()),
                ("📦 وضعیت پلن‌ها", f"{num(len(plans))} پلن{price_part}"),
            ]),
            rich_ui.quote("برای مشاهده مشخصات کامل و سفارش، پلن مورد نظر را انتخاب کنید 👇"),
        ])
        text = "\n\n".join(parts)
    else:
        description = f"<i>{esc(category.description)}</i>\n" if category.description else ""
        text = T.LOCATION_PLANS.format(
            flag=flag, title=title, description=description, count=num(len(plans)),
            price=price_part,
        )
    await render(event, app, _with_notice(notice, text), kb.location_plans(plans, category.id, types=types, selected=dc))


@router.callback_query(kb.VpsCB.filter(F.action == "soldout"))
async def plan_sold_out(call: CallbackQuery) -> None:
    await _alert(call, T.PLAN_SOLD_OUT_ALERT)


@router.callback_query(kb.VpsCB.filter(F.action == "plan"))
async def plan_details(
    call: CallbackQuery, callback_data: kb.VpsCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    await state.set_state(None)
    await _show_plan(call, app, session, state, user, callback_data.id)


async def _show_plan(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    product_id: int,
    notice: str | None = None,
) -> None:
    found = await svc.get_plan(session, product_id)
    if found is None:
        await _show_shop(event, app, session, notice=T.PLAN_UNAVAILABLE)
        return
    product, category = found
    quote = await _quote(session, state, user.id, f"p{product.id}", product.price, app)
    options = await svc.plan_os_options(app, product)
    tokens = [o["token"] for o in options]
    text = svc.plan_card(product, category, tokens, quote, options=options)
    await render(event, app, _with_notice(notice, text), kb.plan_details(product))


# ================================================================================  discount codes


@router.callback_query(kb.VpsCB.filter(F.action == "disc"))
async def plan_discount(
    call: CallbackQuery, callback_data: kb.VpsCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    found = await svc.get_plan(session, callback_data.id)
    if found is None:
        await _alert(call, T.PLAN_UNAVAILABLE)
        return
    await state.set_state(VpsShop.discount)
    await state.update_data(vd_ctx="p", vd_id=callback_data.id)
    await render(call, app, common.ENTER_DISCOUNT, kb.cancel_to(kb.VpsCB(action="plan", id=callback_data.id)))


@router.callback_query(kb.XsCB.filter(F.action == "rdisc"))
async def renew_discount(
    call: CallbackQuery, callback_data: kb.XsCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    service = await svc.get_own_server(session, user.id, callback_data.id)
    if service is None:
        await _alert(call, T.SERVER_NOT_FOUND)
        return
    await state.set_state(VpsShop.discount)
    await state.update_data(vd_ctx="r", vd_id=service.id)
    await render(call, app, common.ENTER_DISCOUNT, kb.cancel_to(ServiceCB(kind="vps", id=service.id, action="renew")))


@router.message(VpsShop.discount, _not_command)
async def discount_input(message: Message, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    data = await state.get_data()
    context, target_id = data.get("vd_ctx"), int(data.get("vd_id") or 0)
    if context == "p":
        found = await svc.get_plan(session, target_id)
        if found is None:
            await state.set_state(None)
            await _show_shop(message, app, session, notice=T.PLAN_UNAVAILABLE)
            return
        base_price, back = found[0].price, kb.VpsCB(action="plan", id=target_id)
    elif context == "r":
        service = await svc.get_own_server(session, user.id, target_id)
        if service is None:
            await state.set_state(None)
            await render(message, app, T.SERVER_NOT_FOUND, kb.cancel_to(MenuCB(action="services")))
            return
        base_price = svc.renewal_price(await svc.server_product(session, service), service)
        back = ServiceCB(kind="vps", id=target_id, action="renew")
    else:
        await state.set_state(None)
        await _show_shop(message, app, session)
        return

    if not message.text:
        await render(message, app, T.DISCOUNT_PROMPT_ERROR.format(error=common.SEND_TEXT, prompt=common.ENTER_DISCOUNT), kb.cancel_to(back))
        return
    try:
        quote = await quote_price(
            session, user_id=user.id, kind=ProductKind.VPS, base_price=base_price, code=message.text.strip()[:64], app=app
        )
    except DiscountError as exc:
        error = common.DISCOUNT_ERRORS.get(exc.reason, common.DISCOUNT_ERRORS["not_found"])
        await render(message, app, T.DISCOUNT_PROMPT_ERROR.format(error=error, prompt=common.ENTER_DISCOUNT), kb.cancel_to(back))
        return
    await state.set_state(None)
    await _set_code(state, f"{context}{target_id}", quote.code)
    notice = common.DISCOUNT_APPLIED.format(code=esc(quote.code), amount=money(quote.discount_amount))
    if context == "p":
        await _show_plan(message, app, session, state, user, target_id, notice=notice)
    else:
        await _show_renew(message, app, session, state, user, service, notice=notice)


# ================================================================================  purchase


@router.callback_query(kb.VpsCB.filter(F.action == "buy"))
async def choose_os(call: CallbackQuery, callback_data: kb.VpsCB, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    await state.set_state(None)
    found = await svc.get_plan(session, callback_data.id)
    if found is None:
        await _alert(call, T.PLAN_UNAVAILABLE)
        return
    product, category = found
    if not svc.in_stock(product):
        await _alert(call, T.PLAN_SOLD_OUT_ALERT)
        return

    # --- Hosting plans skip the OS picker entirely ---
    if svc.plan_type(product) == svc.PTYPE_HOST:
        quote = await _quote(session, state, user.id, f"p{product.id}", product.price, app)
        token = await _new_token(state)
        days = product.days or svc.DEFAULT_DAYS
        specs = product.specs or {}
        text = T.CONFIRM_HOST_ORDER.format(
            plan=esc(product.title),
            flag=category.icon or "📍",
            location=esc(category.title),
            specs=esc(svc.spec_summary(specs)),
            days=days,
            period=svc.period_label(days),
            price_lines=svc.price_lines(quote),
            balance=money(user.balance),
        )
        await render(call, app, text, kb.confirm_host_order(product.id, token))
        return

    # --- VPS: show OS picker as before ---
    options = await svc.plan_os_options(app, product)
    if not options:
        await _alert(call, T.PLAN_OS_EMPTY)
        return
    tokens = [opt["token"] for opt in options]
    text = T.CHOOSE_OS.format(
        plan=esc(product.title),
        flag=category.icon or "📍",
        location=esc(category.title),
        recommended=esc(svc.os_display(options, svc.recommended_os(tokens, options))),
    )
    await render(call, app, text, kb.choose_os(product.id, tokens, options=options))


def _family_note(family: str) -> str:
    return {
        svc.OS_FAMILY_UBUNTU: T.OS_DETAILS_UBUNTU,
        svc.OS_FAMILY_WINDOWS: T.OS_DETAILS_WINDOWS,
        svc.OS_FAMILY_DEBIAN: T.OS_DETAILS_DEBIAN,
    }.get(family, T.OS_DETAILS_UNKNOWN)


@router.callback_query(kb.VpsCB.filter(F.action == "os"))
async def os_details(
    call: CallbackQuery, callback_data: kb.VpsCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    """Shows the rich description of the picked OS before the final confirmation screen."""
    found = await svc.get_plan(session, callback_data.id)
    if found is None:
        await _alert(call, T.PLAN_UNAVAILABLE)
        return
    product, _ = found
    options = await svc.plan_os_options(app, product)
    if callback_data.arg not in {o["token"] for o in options}:
        await _alert(call, T.BAD_OS)
        return
    if not svc.in_stock(product):
        await _alert(call, T.PLAN_SOLD_OUT_ALERT)
        return
    opt = svc.os_option_sync(options, callback_data.arg)
    text = T.OS_DETAILS.format(
        label=esc(opt["label"]),
        description=esc(opt["description"]) if opt["description"] else T.OS_DETAILS_NO_DESCRIPTION,
        family_note=_family_note(opt["family"]),
    )
    await render(call, app, text, kb.os_details(product.id, callback_data.arg))


@router.callback_query(kb.VpsCB.filter(F.action == "osok"))
async def confirm_order(
    call: CallbackQuery, callback_data: kb.VpsCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    found = await svc.get_plan(session, callback_data.id)
    if found is None:
        await _alert(call, T.PLAN_UNAVAILABLE)
        return
    product, category = found
    options = await svc.plan_os_options(app, product)
    if callback_data.arg not in {o["token"] for o in options}:
        await _alert(call, T.BAD_OS)
        return
    if not svc.in_stock(product):
        await _alert(call, T.PLAN_SOLD_OUT_ALERT)
        return
    quote = await _quote(session, state, user.id, f"p{product.id}", product.price, app)
    token = await _new_token(state)
    days = product.days or svc.DEFAULT_DAYS
    specs = product.specs or {}
    text = T.CONFIRM_ORDER.format(
        plan=esc(product.title),
        flag=category.icon or "📍",
        location=esc(category.title),
        specs=esc(svc.spec_summary(specs)),
        dc=esc(svc.dc_text(specs)),
        os=esc(svc.os_display(options, callback_data.arg)),
        days=days,
        period=svc.period_label(days),
        price_lines=svc.price_lines(quote),
        balance=money(user.balance),
    )
    await render(call, app, text, kb.confirm_order(product.id, callback_data.arg, token))


@router.callback_query(kb.VpsCB.filter(F.action == "pay"))
async def pay_order(
    call: CallbackQuery,
    callback_data: kb.VpsCB,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
) -> None:
    product_id, version = callback_data.id, callback_data.arg
    async with _user_lock(app, user.id) as acquired:
        if not acquired:
            await _alert(call, T.ORDER_BUSY)
            return
        if not await _take_token(state, callback_data.t):
            await _alert(call, T.ORDER_STALE)
            return
        code = (await _codes(state)).get(f"p{product_id}")
        try:
            async with session.begin_nested():  # a failed checkout must leave nothing behind
                order = await svc.place_order(
                    session, app, user_id=user.id, product_id=product_id, os_version=version, code=code
                )
        except InsufficientBalance as exc:
            text = common.INSUFFICIENT_BALANCE.format(
                balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
            )
            await render(call, app, text, insufficient_balance(exc.missing, kb.VpsCB(action="osok", id=product_id, arg=version)))
            return
        except DiscountError as exc:
            await _set_code(state, f"p{product_id}", None)
            notice = common.DISCOUNT_ERRORS.get(exc.reason, common.DISCOUNT_ERRORS["not_found"])
            await _show_plan(call, app, session, state, user, product_id, notice=notice)
            return
        except svc.VpsError as exc:
            if exc.code == "sold_out":
                await _alert(call, T.PLAN_SOLD_OUT_ALERT)
                found = await svc.get_plan(session, product_id)
                if found is not None:
                    await _show_location(call, app, session, found[1].id)
                    return
            elif exc.code == "bad_os":
                await _alert(call, T.BAD_OS)
                return
            await _show_shop(call, app, session, notice=T.PLAN_UNAVAILABLE)
            return
        await session.commit()

    await _set_code(state, f"p{product_id}", None)
    service, quote, invoice = order.service, order.quote, order.result.invoice
    flag, location_title = order.category.icon or "📍", esc(order.category.title)
    text = T.ORDER_DONE.format(
        id=service.id,
        plan=esc(order.product.title),
        flag=flag,
        location=location_title,
        os=esc(svc.os_display(None, version)),
        price=money(quote.final_price),
        code=invoice.code,
    )
    await render(call, app, text, kb.order_done(service.id))
    await _notify_referrer(bot, order.result.referrer_id, order.result.referral_amount)
    specs = order.product.specs or {}
    admin_text = T.ADMIN_NEW_ORDER.format(time=jdatetime_str(datetime.now(timezone.utc), app.config.tz), 
        id=service.id,
        user=svc.user_display(user, user.id),
        user_id=user.id,
        flag=flag,
        location=location_title,
        plan=esc(order.product.title),
        specs=esc(" · ".join(x for x in (svc.spec_summary(specs), specs.get("port_speed") or "") if x)),
        dc=esc(" · ".join(x for x in (svc.dc_text(specs), specs.get("virtualization") or "") if x)),
        os=esc(svc.os_display(None, version)),
        days=order.days,
        price=money(quote.final_price),
        discount=T.ADMIN_ORDER_DISCOUNT.format(code=esc(quote.code)) if quote.code else "",
        code=invoice.code,
    )
    await notify_admins(bot, app, admin_text, kb.admin_new_order(service.id))


@router.callback_query(kb.VpsCB.filter(F.action == "hpay"))
async def pay_host_order(
    call: CallbackQuery,
    callback_data: kb.VpsCB,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
) -> None:
    """Pay for a hosting plan (no OS version involved)."""
    product_id = callback_data.id
    async with _user_lock(app, user.id) as acquired:
        if not acquired:
            await _alert(call, T.ORDER_BUSY)
            return
        if not await _take_token(state, callback_data.t):
            await _alert(call, T.ORDER_STALE)
            return
        code = (await _codes(state)).get(f"p{product_id}")
        try:
            async with session.begin_nested():
                order = await svc.place_host_order(
                    session, app, user_id=user.id, product_id=product_id, code=code
                )
        except InsufficientBalance as exc:
            text = common.INSUFFICIENT_BALANCE.format(
                balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
            )
            await render(call, app, text, insufficient_balance(exc.missing, kb.VpsCB(action="buy", id=product_id)))
            return
        except DiscountError as exc:
            await _set_code(state, f"p{product_id}", None)
            notice = common.DISCOUNT_ERRORS.get(exc.reason, common.DISCOUNT_ERRORS["not_found"])
            await _show_plan(call, app, session, state, user, product_id, notice=notice)
            return
        except svc.VpsError as exc:
            if exc.code == "sold_out":
                await _alert(call, T.PLAN_SOLD_OUT_ALERT)
            else:
                await _alert(call, T.PLAN_UNAVAILABLE)
            return
        await session.commit()

    await _set_code(state, f"p{product_id}", None)
    service, quote, invoice = order.service, order.quote, order.result.invoice
    flag, location_title = order.category.icon or "📍", esc(order.category.title)
    text = T.HOST_ORDER_DONE.format(
        id=service.id,
        plan=esc(order.product.title),
        flag=flag,
        location=location_title,
        price=money(quote.final_price),
        code=invoice.code,
    )
    await render(call, app, text, kb.order_done(service.id, is_host=True))
    await _notify_referrer(bot, order.result.referrer_id, order.result.referral_amount)
    specs = order.product.specs or {}
    admin_text = T.ADMIN_NEW_HOST_ORDER.format(
        time=jdatetime_str(datetime.now(timezone.utc), app.config.tz),
        id=service.id,
        user=svc.user_display(user, user.id),
        user_id=user.id,
        flag=flag,
        location=location_title,
        plan=esc(order.product.title),
        specs=esc(svc.spec_summary(specs)),
        days=order.days,
        price=money(quote.final_price),
        discount=T.ADMIN_ORDER_DISCOUNT.format(code=esc(quote.code)) if quote.code else "",
        code=invoice.code,
    )
    await notify_admins(bot, app, admin_text, kb.admin_new_order(service.id, is_host=True))


# ================================================================================  my servers / panel


@router.callback_query(kb.VpsCB.filter(F.action == "mine"))
async def my_servers(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    await state.set_state(None)
    services = await svc.user_servers(session, user.id, host=False)
    await render(call, app, T.MY_SERVERS if services else T.MY_SERVERS_EMPTY, kb.my_servers(services))


@router.callback_query(kb.VpsCB.filter(F.action == "hmine"))
async def my_hosts(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    await state.set_state(None)
    services = await svc.user_servers(session, user.id, host=True)
    await render(call, app, T.MY_HOSTS if services else T.MY_HOSTS_EMPTY, kb.my_servers(services, is_host=True))


async def _show_panel(event: Message | CallbackQuery, app: App, session: AsyncSession, service: Service, notice: str | None = None) -> None:
    product = await svc.server_product(session, service)
    open_req = await svc.open_request(session, service.id)
    text = svc.panel_text(
        app,
        service,
        open_req=open_req,
        renew_price=svc.renewal_price(product, service),
        renew_days=svc.renewal_days(product, service),
    )
    if svc.is_delivered(service):
        password = svc.host_password(app, service.host) if svc.is_host_service(service) else svc.server_password(app, service.vps)
    else:
        password = ""
    await render(event, app, _with_notice(notice, text), kb.server_panel(service, password))


@router.callback_query(ServiceCB.filter((F.kind == "vps") & (F.action == "view")))
async def server_panel(
    call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    await state.set_state(None)
    service = await svc.get_own_server(session, user.id, callback_data.id)
    if service is None:
        await _alert(call, T.SERVER_NOT_FOUND)
        return
    await _show_panel(call, app, session, service)


@router.callback_query(kb.XsCB.filter(F.action == "refresh"))
async def refresh_panel(call: CallbackQuery, callback_data: kb.XsCB, app: App, session: AsyncSession, user: User) -> None:
    service = await svc.get_own_server(session, user.id, callback_data.id)
    if service is None:
        await _alert(call, T.SERVER_NOT_FOUND)
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(T.PANEL_UPDATED)
    await _show_panel(call, app, session, service)


# ================================================================================  health check


def _health_text(app: App, service_id: int, report: health.HealthReport) -> str:
    if report.direct.ok:
        direct = T.HEALTH_DIRECT_OK.format(ms=report.direct.ms or 1)
    else:
        direct = T.HEALTH_DIRECT_FAIL.format(error=T.HEALTH_ERRORS.get(report.direct.error or "", T.HEALTH_ERRORS["failed"]))
    if report.nodes is None:
        nodes = T.HEALTH_NODES_UNAVAILABLE
    elif not report.nodes:
        nodes = T.HEALTH_NODES_EMPTY
    else:
        lines = []
        for node in report.nodes:
            country = T.COUNTRIES.get(node.cc) or esc(node.country)
            city = T.CITIES.get(node.city.lower()) or esc(node.city)
            place = f"{country}، {city}" if city else country
            flag = health.flag(node.cc)
            if node.ok is None:
                lines.append(T.HEALTH_NODE_UNKNOWN.format(flag=flag, place=place))
            elif node.ok:
                lines.append(T.HEALTH_NODE_OK.format(flag=flag, place=place, ms=node.ms or 1))
            else:
                error = T.HEALTH_ERRORS.get(node.error or "", T.HEALTH_ERRORS["failed"])
                lines.append(T.HEALTH_NODE_FAIL.format(flag=flag, place=place, error=error))
        nodes = "\n".join(lines)
    return T.HEALTH_REPORT.format(
        id=service_id,
        target=esc(health.target(report.host, report.port)),
        direct=direct,
        nodes=nodes,
        verdict=T.HEALTH_VERDICT[report.verdict],
        date=jdatetime_str(svc.utcnow(), app.config.tz),
    )


@router.callback_query(kb.XsCB.filter(F.action == "health"))
async def health_check(call: CallbackQuery, callback_data: kb.XsCB, app: App, session: AsyncSession, user: User) -> None:
    service = await svc.get_own_server(session, user.id, callback_data.id)
    if service is None:
        await _alert(call, T.SERVER_NOT_FOUND)
        return
    if not svc.is_delivered(service):
        await _alert(call, T.SERVER_NOT_READY)
        return
    if service.status not in (ServiceStatus.ACTIVE.value, ServiceStatus.EXPIRED.value):
        await _alert(call, T.SERVER_NOT_ACTIVE)
        return
    if svc.is_host_service(service) or service.vps is None:
        await _alert(call, T.HOST_HEALTH_UNSUPPORTED)
        return
    wait = await health.acquire_slot(app, service.id)
    if wait:
        await _alert(call, T.HEALTH_RATE_LIMIT.format(seconds=wait))
        return
    host, port = service.vps.ip_address or "", service.vps.ssh_port  # type: ignore[union-attr]
    await render(call, app, T.HEALTH_RUNNING.format(id=service.id), kb.back_to_panel(service.id))
    await session.commit()  # do not hold a DB transaction open during the slow external checks
    report = await health.run_health_check(app, host, port)
    await render(call, app, _health_text(app, service.id, report), kb.health(service, report.verdict))


# ================================================================================  renewal


async def _show_renew(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    service: Service,
    notice: str | None = None,
) -> None:
    reason = svc.renew_block_reason(service)
    if reason:
        if isinstance(event, CallbackQuery):
            await _alert(event, T.RENEW_NOT_ALLOWED[reason])
        else:
            await _show_panel(event, app, session, service, notice=T.RENEW_NOT_ALLOWED[reason])
        return
    product = await svc.server_product(session, service)
    days = svc.renewal_days(product, service)
    quote = await _quote(session, state, user.id, f"r{service.id}", svc.renewal_price(product, service), app)
    now = svc.utcnow()
    current = jdate(service.expires_at, app.config.tz)
    left = remaining_days(service.expires_at) if service.expires_at else None
    if left:
        current += f" ({left} روز مانده)"
    elif service.expires_at is not None:
        current += f" ({T.STATUS[ServiceStatus.EXPIRED.value]})"
    new_expiry = max(now, service.expires_at or now) + timedelta(days=days)
    specs = svc.server_specs(service)
    token = await _new_token(state)
    if svc.is_host_service(service):
        domain = (service.host.domain if service.host and service.host.domain else None) or T.EMPTY_VALUE
        text = T.HOST_RENEW.format(
            id=service.id,
            plan=esc(specs.get("plan_title") or service.title),
            flag=svc.flag_of(specs),
            location=svc.location_name(specs),
            domain=esc(domain),
            current=current,
            days=days,
            period=svc.period_label(days),
            new=jdate(new_expiry, app.config.tz),
            price_lines=svc.price_lines(quote),
            balance=money(user.balance),
        )
    else:
        text = T.RENEW.format(
            id=service.id,
            plan=esc(specs.get("plan_title") or service.title),
            flag=svc.flag_of(specs),
            location=svc.location_name(specs),
            ip=esc(service.vps.ip_address if service.vps else T.EMPTY_VALUE),
            current=current,
            days=days,
            period=svc.period_label(days),
            new=jdate(new_expiry, app.config.tz),
            price_lines=svc.price_lines(quote),
            balance=money(user.balance),
        )
    await render(event, app, _with_notice(notice, text), kb.renew(service.id, token))


@router.callback_query(ServiceCB.filter((F.kind == "vps") & (F.action == "renew")))
async def renew(
    call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    await state.set_state(None)
    service = await svc.get_own_server(session, user.id, callback_data.id)
    if service is None:
        await _alert(call, T.SERVER_NOT_FOUND)
        return
    await _show_renew(call, app, session, state, user, service)


@router.callback_query(kb.XsCB.filter(F.action == "rpay"))
async def renew_pay(
    call: CallbackQuery,
    callback_data: kb.XsCB,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
) -> None:
    service_id = callback_data.id
    async with _user_lock(app, user.id) as acquired:
        if not acquired:
            await _alert(call, T.ORDER_BUSY)
            return
        if await svc.get_own_server(session, user.id, service_id) is None:
            await _alert(call, T.SERVER_NOT_FOUND)
            return
        if not await _take_token(state, callback_data.t):
            await _alert(call, T.ORDER_STALE)
            return
        code = (await _codes(state)).get(f"r{service_id}")
        try:
            async with session.begin_nested():
                renewal = await svc.renew_server(session, app, user_id=user.id, service_id=service_id, code=code)
        except InsufficientBalance as exc:
            text = common.INSUFFICIENT_BALANCE.format(
                balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
            )
            await render(call, app, text, insufficient_balance(exc.missing, ServiceCB(kind="vps", id=service_id, action="renew")))
            return
        except DiscountError as exc:
            await _set_code(state, f"r{service_id}", None)
            service = await svc.get_own_server(session, user.id, service_id)
            notice = common.DISCOUNT_ERRORS.get(exc.reason, common.DISCOUNT_ERRORS["not_found"])
            if service is not None:
                await _show_renew(call, app, session, state, user, service, notice=notice)
            return
        except svc.VpsError as exc:
            await _alert(call, T.RENEW_NOT_ALLOWED.get(exc.code, T.SERVER_NOT_FOUND))
            return
        await session.commit()

    await _set_code(state, f"r{service_id}", None)
    service = renewal.service
    is_host = svc.is_host_service(service)
    done_tpl = T.HOST_RENEW_DONE if is_host else T.RENEW_DONE
    text = done_tpl.format(
        id=service.id,
        date=jdate(service.expires_at, app.config.tz),
        days=remaining_days(service.expires_at) or 0,
        price=money(renewal.quote.final_price),
        code=renewal.result.invoice.code,
    )
    if renewal.was_expired:
        text += T.HOST_RENEW_DONE_REACTIVATE if is_host else T.RENEW_DONE_REACTIVATE
    await render(call, app, text, kb.renew_done(service.id, is_host=is_host))
    await _notify_referrer(bot, renewal.result.referrer_id, renewal.result.referral_amount)
    specs = svc.server_specs(service)
    if is_host:
        domain = (service.host.domain if service.host and service.host.domain else None) or T.EMPTY_VALUE
        admin_text = T.ADMIN_HOST_RENEWED.format(
            time=jdatetime_str(datetime.now(timezone.utc), app.config.tz),
            id=service.id,
            flag=svc.flag_of(specs),
            location=svc.location_name(specs),
            domain=esc(domain),
            user=svc.user_display(user, user.id),
            user_id=user.id,
            price=money(renewal.quote.final_price),
            date=jdate(service.expires_at, app.config.tz),
        )
        if renewal.was_expired:
            admin_text += T.ADMIN_HOST_RENEWED_REACTIVATE
    else:
        admin_text = T.ADMIN_RENEWED.format(time=jdatetime_str(datetime.now(timezone.utc), app.config.tz), 
            id=service.id,
            flag=svc.flag_of(specs),
            location=svc.location_name(specs),
            ip=esc(service.vps.ip_address if service.vps else T.EMPTY_VALUE),
            user=svc.user_display(user, user.id),
            user_id=user.id,
            price=money(renewal.quote.final_price),
            date=jdate(service.expires_at, app.config.tz),
        )
        if renewal.was_expired:
            admin_text += T.ADMIN_RENEWED_REACTIVATE
    await notify_admins(bot, app, admin_text, kb.admin_server_button(service.id))


# ================================================================================  manage / requests


async def _active_server(call: CallbackQuery, session: AsyncSession, user: User, service_id: int) -> Service | None:
    service = await svc.get_own_server(session, user.id, service_id)
    if service is None:
        await _alert(call, T.SERVER_NOT_FOUND)
        return None
    if not svc.is_delivered(service) or service.status != ServiceStatus.ACTIVE.value:
        await _alert(call, T.SERVER_NOT_ACTIVE)
        return None
    return service


def _request_text(app: App, service_id: int, request: VpsRequest) -> str:
    icon, action = svc.request_label(request)
    details = T.REQUEST_DETAIL_DETAILS.format(details=esc(request.details)) if request.details else ""
    if request.file_id:
        details += T.REQUEST_DETAIL_PHOTO
    return T.REQUEST_DETAIL.format(
        rid=request.id,
        id=service_id,
        icon=icon,
        action=action,
        os=T.REQUEST_DETAIL_OS.format(os=esc(svc.os_display(None, request.os_version))) if request.os_version else "",
        status=T.REQ_STATUS.get(request.status, request.status),
        created=jdatetime_str(request.created_at, app.config.tz),
        handled=T.REQUEST_DETAIL_HANDLED.format(date=jdatetime_str(request.handled_at, app.config.tz))
        if request.handled_at
        else "",
        details=details,
        reply=T.REQUEST_DETAIL_REPLY.format(reply=esc(request.admin_note)) if request.admin_note else "",
    )


async def _show_open_exists(event: Message | CallbackQuery, app: App, service_id: int, request: VpsRequest) -> None:
    text = T.OPEN_EXISTS.format(request=_request_text(app, service_id, request))
    await render(event, app, text, kb.open_request(service_id, request))


@router.callback_query(kb.XsCB.filter(F.action == "manage"))
async def manage(call: CallbackQuery, callback_data: kb.XsCB, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    await state.set_state(None)
    service = await _active_server(call, session, user, callback_data.id)
    if service is None:
        return
    await _show_manage(call, app, session, service)


async def _show_manage(event: Message | CallbackQuery, app: App, session: AsyncSession, service: Service, notice: str | None = None) -> None:
    open_req = await svc.open_request(session, service.id)
    open_text = ""
    if open_req is not None:
        icon, action = svc.request_label(open_req)
        open_text = T.MANAGE_OPEN.format(rid=open_req.id, action=f"{icon} {action}", status=T.REQ_STATUS[open_req.status])
    is_host = svc.is_host_service(service)
    if is_host:
        host = service.host
        text = T.HOST_MANAGE.format(
            id=service.id,
            domain=esc((host.domain if host and host.domain else None) or T.EMPTY_VALUE),
            url=esc((host.panel_url if host and host.panel_url else None) or T.EMPTY_VALUE),
            open=open_text,
        )
    else:
        server = service.vps
        text = T.MANAGE.format(
            id=service.id,
            ip=esc(server.ip_address if server else T.EMPTY_VALUE),
            os=esc(svc.os_display(None, server.os_version) if server else T.EMPTY_VALUE),
            open=open_text,
        )
    await render(event, app, _with_notice(notice, text), kb.manage(service.id, is_host=is_host))


@router.callback_query(kb.XrCB.filter(F.action == "new"))
async def new_request(
    call: CallbackQuery, callback_data: kb.XrCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    service = await _active_server(call, session, user, callback_data.sid)
    if service is None:
        return
    action = callback_data.arg
    if action not in svc.ALL_ACTIONS:
        await _alert(call, common.NOT_FOUND)
        return
    if svc.is_host_service(service) and action not in svc.TEXT_ACTIONS:
        await _alert(call, T.HOST_REBUILD_UNSUPPORTED)
        return
    existing = await svc.open_request(session, service.id)
    if existing is not None:
        await _show_open_exists(call, app, service.id, existing)
        return
    await state.set_state(None)
    if action == VpsAction.REBUILD.value:
        product = await session.get(Product, service.product_id) if service.product_id else None
        options = await svc.plan_os_options(app, product) if product else await svc.os_options(app, enabled_only=True)
        if not options:
            await _alert(call, T.PLAN_OS_EMPTY)
            return
        tokens = [o["token"] for o in options]
        current = service.vps.os_version if service.vps else None
        text = T.REBUILD_CHOOSE_OS.format(
            id=service.id, os=esc(svc.os_display(options, current) if current else T.EMPTY_VALUE)
        )
        await render(call, app, text, kb.rebuild_os(service.id, tokens, current, options=options))
    elif action in svc.SIMPLE_ACTIONS:
        await render(call, app, T.POWER_CONFIRM[action].format(id=service.id), kb.confirm_request(service.id, action))
    else:
        await state.set_state(VpsReq.details)
        await state.update_data(rq_sid=service.id, rq_action=action, rq_details=None, rq_file=None)
        text = T.ASK_DETAILS[action].format(id=service.id, min=svc.DETAILS_MIN)
        await render(call, app, text, kb.cancel_to(kb.XsCB(action="manage", id=service.id)))


async def _plan_options_for_service(app: App, session: AsyncSession, service: Service) -> list[dict]:
    product = await session.get(Product, service.product_id) if service.product_id else None
    return await svc.plan_os_options(app, product) if product else await svc.os_options(app, enabled_only=True)


@router.callback_query(kb.XrCB.filter(F.action == "osdetails"))
async def rebuild_os_details(call: CallbackQuery, callback_data: kb.XrCB, app: App, session: AsyncSession, user: User) -> None:
    """Show rich OS description before the rebuild confirmation prompt."""
    service = await _active_server(call, session, user, callback_data.sid)
    if service is None:
        return
    options = await _plan_options_for_service(app, session, service)
    if callback_data.v not in {o["token"] for o in options}:
        await _alert(call, T.BAD_OS)
        return
    opt = svc.os_option_sync(options, callback_data.v)
    text = T.OS_DETAILS.format(
        label=esc(opt["label"]),
        description=esc(opt["description"]) if opt["description"] else T.OS_DETAILS_NO_DESCRIPTION,
        family_note=_family_note(opt["family"]),
    )
    await render(call, app, text, kb.rebuild_os_details(service.id, callback_data.v))


@router.callback_query(kb.XrCB.filter(F.action == "os"))
async def rebuild_os(call: CallbackQuery, callback_data: kb.XrCB, app: App, session: AsyncSession, user: User) -> None:
    service = await _active_server(call, session, user, callback_data.sid)
    if service is None:
        return
    options = await _plan_options_for_service(app, session, service)
    if callback_data.v not in {o["token"] for o in options}:
        await _alert(call, T.BAD_OS)
        return
    existing = await svc.open_request(session, service.id)
    if existing is not None:
        await _show_open_exists(call, app, service.id, existing)
        return
    text = T.REBUILD_CONFIRM.format(id=service.id, os=esc(svc.os_display(options, callback_data.v)))
    await render(call, app, text, kb.confirm_request(service.id, VpsAction.REBUILD.value, callback_data.v))


@router.callback_query(kb.XrCB.filter(F.action == "go"))
async def submit_simple(
    call: CallbackQuery,
    callback_data: kb.XrCB,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
) -> None:
    action = callback_data.arg
    if action not in (VpsAction.REBUILD.value, *svc.SIMPLE_ACTIONS):
        await _alert(call, common.NOT_FOUND)
        return
    version = None
    if action == VpsAction.REBUILD.value:
        version = callback_data.v
        service = await svc.get_own_server(session, user.id, callback_data.sid)
        options = await _plan_options_for_service(app, session, service) if service else []
        if version not in {o["token"] for o in options}:
            await _alert(call, T.BAD_OS)
            return
    await _submit(call, app, session, state, user, bot, callback_data.sid, action, os_version=version)


async def _submit(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
    service_id: int,
    action: str,
    *,
    os_version: str | None = None,
    details: str | None = None,
    file_id: str | None = None,
) -> None:
    try:
        request = await svc.create_request(
            session,
            service_id=service_id,
            user_id=user.id,
            action=action,
            os_version=os_version,
            details=details,
            file_id=file_id,
        )
    except svc.OpenRequestExists as exc:
        await state.set_state(None)
        await _show_open_exists(event, app, service_id, exc.request)
        return
    except svc.VpsError:
        await state.set_state(None)
        if isinstance(event, CallbackQuery):
            await _alert(event, T.SERVER_NOT_ACTIVE)
        else:
            await render(event, app, T.SERVER_NOT_ACTIVE, kb.back_to_panel(service_id))
        return
    await session.commit()
    await state.set_state(None)
    await state.update_data(rq_sid=None, rq_action=None, rq_details=None, rq_file=None)
    icon, name = svc.request_label(request)
    text = T.REQUEST_CREATED.format(
        rid=request.id,
        id=service_id,
        icon=icon,
        action=name,
        extra=T.REQUEST_CREATED_OS.format(os=esc(svc.os_display(None, os_version))) if os_version else "",
    )
    await render(event, app, text, kb.request_created(service_id))
    service = await svc.get_server(session, service_id)
    if service is not None:
        await _notify_admins_request(bot, app, service, request, user)


async def _notify_admins_request(bot: Bot, app: App, service: Service, request: VpsRequest, user: User) -> None:
    specs = svc.server_specs(service)
    icon, name = svc.request_label(request)
    limit = 500 if request.file_id else 2500  # photo captions are limited to 1024 characters
    details_txt = T.ADMIN_REQUEST_DETAILS.format(details=esc(fit(request.details, limit))) if request.details else ""
    if svc.is_host_service(service):
        host = service.host
        text = T.ADMIN_NEW_REQUEST_HOST.format(
            rid=request.id,
            icon=icon,
            action=name,
            id=service.id,
            flag=svc.flag_of(specs),
            location=svc.location_name(specs),
            domain=esc((host.domain if host and host.domain else None) or T.EMPTY_VALUE),
            url=esc((host.panel_url if host and host.panel_url else None) or T.EMPTY_VALUE),
            user=svc.user_display(user, user.id),
            user_id=user.id,
            details=details_txt,
        )
    else:
        server = service.vps
        text = T.ADMIN_NEW_REQUEST.format(
            rid=request.id,
            icon=icon,
            action=name,
            os=T.ADMIN_REQUEST_OS.format(
                os=esc(svc.os_display(None, request.os_version)),
                current=esc(svc.os_display(None, server.os_version) if server else "—"),
            )
            if request.os_version
            else "",
            id=service.id,
            flag=svc.flag_of(specs),
            location=svc.location_name(specs),
            ip=esc(server.ip_address if server else T.EMPTY_VALUE),
            port=server.ssh_port if server else 22,
            user=svc.user_display(user, user.id),
            user_id=user.id,
            details=details_txt,
        )
    await notify_admins(bot, app, text, kb.admin_request_actions(request, with_back=False), photo=request.file_id)


# ---- settings change / problem report form


async def _form_data(state: FSMContext) -> tuple[int, str]:
    data = await state.get_data()
    return int(data.get("rq_sid") or 0), str(data.get("rq_action") or "")


@router.message(VpsReq.details, _not_command)
async def details_input(message: Message, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    service_id, action = await _form_data(state)
    if not service_id or action not in svc.TEXT_ACTIONS:
        await state.set_state(None)
        await render(message, app, T.FORM_EXPIRED, kb.cancel_to(MenuCB(action="services")))
        return
    prompt = T.ASK_DETAILS[action].format(id=service_id, min=svc.DETAILS_MIN)
    cancel = kb.cancel_to(kb.XsCB(action="manage", id=service_id))
    text = (message.text or message.caption or "").strip()
    if not text:
        await render(message, app, f"{common.SEND_TEXT}\n\n{prompt}", cancel)
        return
    if len(text) < svc.DETAILS_MIN:
        await render(message, app, f"{T.DETAILS_TOO_SHORT.format(min=svc.DETAILS_MIN)}\n\n{prompt}", cancel)
        return
    if len(text) > svc.DETAILS_MAX:
        await render(message, app, f"{T.DETAILS_TOO_LONG.format(max=svc.DETAILS_MAX)}\n\n{prompt}", cancel)
        return
    file_id = message.photo[-1].file_id if message.photo else None
    await state.update_data(rq_details=text, rq_file=file_id)
    if file_id:  # a screenshot with a caption: nothing more to ask
        await _show_request_summary(message, app, state)
        return
    await state.set_state(VpsReq.photo)
    await render(message, app, T.ASK_PHOTO, kb.ask_photo(service_id))


@router.message(VpsReq.photo, _not_command)
async def photo_input(message: Message, app: App, state: FSMContext) -> None:
    service_id, _ = await _form_data(state)
    if not service_id:
        await state.set_state(None)
        await render(message, app, T.FORM_EXPIRED, kb.cancel_to(MenuCB(action="services")))
        return
    file_id = None
    if message.photo:
        file_id = message.photo[-1].file_id
    elif message.document and (message.document.mime_type or "").startswith("image/"):
        file_id = message.document.file_id
    if file_id is None:
        await render(message, app, f"{T.PHOTO_EXPECTED}\n\n{T.ASK_PHOTO}", kb.ask_photo(service_id))
        return
    await state.update_data(rq_file=file_id)
    await _show_request_summary(message, app, state)


@router.callback_query(kb.XrCB.filter(F.action == "skip"))
async def photo_skip(call: CallbackQuery, callback_data: kb.XrCB, app: App, state: FSMContext) -> None:
    service_id, _ = await _form_data(state)
    if await state.get_state() != VpsReq.photo.state or service_id != callback_data.sid:
        await _alert(call, T.FORM_EXPIRED)
        return
    await state.update_data(rq_file=None)
    await _show_request_summary(call, app, state)


async def _show_request_summary(event: Message | CallbackQuery, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    service_id, action = int(data.get("rq_sid") or 0), str(data.get("rq_action") or "")
    await state.set_state(VpsReq.confirm)
    text = T.REQUEST_SUMMARY.format(
        id=service_id,
        icon=T.ACTION_ICON.get(action, "•"),
        action=T.ACTION.get(action, action),
        details=esc(data.get("rq_details") or ""),
        photo=T.PHOTO_ATTACHED if data.get("rq_file") else T.PHOTO_NONE,
    )
    await render(event, app, text, kb.send_request(service_id))


@router.callback_query(kb.XrCB.filter(F.action == "send"))
async def send_request(
    call: CallbackQuery,
    callback_data: kb.XrCB,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    bot: Bot,
) -> None:
    data = await state.get_data()
    service_id, action = int(data.get("rq_sid") or 0), str(data.get("rq_action") or "")
    if (
        await state.get_state() != VpsReq.confirm.state
        or service_id != callback_data.sid
        or action not in svc.TEXT_ACTIONS
        or not data.get("rq_details")
    ):
        await _alert(call, T.FORM_EXPIRED)
        return
    await _submit(
        call,
        app,
        session,
        state,
        user,
        bot,
        service_id,
        action,
        details=str(data["rq_details"]),
        file_id=data.get("rq_file") or None,
    )


# ---- history / cancel


async def _own_request(session: AsyncSession, user: User, service_id: int, request_id: int) -> VpsRequest | None:
    request = await session.get(VpsRequest, request_id)
    if request is None or request.user_id != user.id or request.service_id != service_id:
        return None
    return request


@router.callback_query(kb.XrCB.filter(F.action == "list"))
async def my_requests(call: CallbackQuery, callback_data: kb.XrCB, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    await state.set_state(None)
    service = await svc.get_own_server(session, user.id, callback_data.sid)
    if service is None:
        await _alert(call, T.SERVER_NOT_FOUND)
        return
    await _show_requests(call, app, session, service.id)


async def _show_requests(event: Message | CallbackQuery, app: App, session: AsyncSession, service_id: int, notice: str | None = None) -> None:
    requests = await svc.user_requests(session, service_id)
    if not requests:
        text = T.MY_REQUESTS_EMPTY.format(id=service_id)
    else:
        lines = [
            T.REQUEST_LINE.format(
                icon=T.REQ_STATUS_ICON.get(r.status, "•"),
                rid=r.id,
                action=T.ACTION.get(r.action, r.action),
                date=jdatetime_str(r.created_at, app.config.tz),
            )
            for r in requests
        ]
        text = T.MY_REQUESTS.format(id=service_id, lines="\n".join(lines))
    await render(event, app, _with_notice(notice, text), kb.my_requests(service_id, requests))


@router.callback_query(kb.XrCB.filter(F.action == "view"))
async def view_request(call: CallbackQuery, callback_data: kb.XrCB, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    await state.set_state(None)
    request = await _own_request(session, user, callback_data.sid, callback_data.rid)
    if request is None:
        await _alert(call, T.REQUEST_NOT_FOUND)
        return
    await render(call, app, _request_text(app, callback_data.sid, request), kb.request_detail(callback_data.sid, request))


@router.callback_query(kb.XrCB.filter(F.action == "cancel"))
async def cancel_request(
    call: CallbackQuery, callback_data: kb.XrCB, app: App, session: AsyncSession, user: User, bot: Bot
) -> None:
    request = await _own_request(session, user, callback_data.sid, callback_data.rid)
    if request is None:
        await _alert(call, T.REQUEST_NOT_FOUND)
        return
    cancelled = await svc.cancel_request(session, request_id=request.id, user_id=user.id)
    if cancelled is None:
        await _alert(call, T.REQUEST_CANNOT_CANCEL)
        refreshed = await _own_request(session, user, callback_data.sid, callback_data.rid)
        if refreshed is not None:
            await session.refresh(refreshed)
            await render(call, app, _request_text(app, callback_data.sid, refreshed), kb.request_detail(callback_data.sid, refreshed))
        return
    await session.commit()
    icon, name = svc.request_label(cancelled)
    await _show_requests(call, app, session, callback_data.sid, notice=T.REQUEST_CANCELLED.format(rid=cancelled.id))
    await notify_admins(
        bot,
        app,
        T.ADMIN_REQUEST_CANCELLED.format(rid=cancelled.id, action=f"{icon} {name}", id=callback_data.sid),
        kb.admin_server_button(callback_data.sid),
    )


__all__ = ["router"]
