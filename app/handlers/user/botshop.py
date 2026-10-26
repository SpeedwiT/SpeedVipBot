"""Seller's bot only: «خرید ربات 🤖». Customers pick a plan, pay from the wallet and get the license code,
the one-line install command and the install guide at once (`/start bl_<bot id>` from a customer's
activation screen opens the same shop). Every purchase is a service in «سرویس‌های من» (status, expiry,
days left, the code and install guide again, renewal)."""

from __future__ import annotations

import logging
import secrets
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod, ProductKind, ServiceStatus
from app.db.models import BotLicensePlan, IssuedBotLicense, Service, User
from app.filters import IsPrivate
from app.handlers.admin.vendor import delivery_text
from app.keyboards import botlicense as kb
from app.keyboards.common import MenuCB, ServiceCB, insufficient_balance
from app.services import botlicense as bl
from app.services.notify import notify_admins
from app.services.purchase import create_service
from app.services.settings import K
from app.services.wallet import InsufficientBalance, change_balance, create_invoice
from app.texts import botlicense as t
from app.texts import common
from app.ui.buttons import Kb, blue, green
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, money

logger = logging.getLogger(__name__)

router = Router(name="user.botshop")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

DEADLINE_DAYS = 7  # a bought code must be activated within a week
RENEWAL_DEADLINE_DAYS = 30  # the customer's bot picks a renewal up at its next online check
PAY_LOCK = "vipbot:botshop:pay:{user_id}"
KIND = ProductKind.BOTLICENSE
Event = Message | CallbackQuery


async def active_plans(session: AsyncSession) -> list[BotLicensePlan]:
    rows = await session.execute(
        select(BotLicensePlan).where(BotLicensePlan.is_active.is_(True)).order_by(BotLicensePlan.sort_order, BotLicensePlan.id)
    )
    return list(rows.scalars().all())


async def show_plans(event: Event, app: App, session: AsyncSession, user: User) -> None:
    plans = await active_plans(session)
    if not plans:
        await render(event, app, t.SHOP_EMPTY, kb.shop_plans([]))
        return
    info = str(await app.settings.get(K.BOT_SHOP_INFO) or "")
    await render(event, app, t.SHOP_PLANS.format(info=info, balance=money(user.balance)), kb.shop_plans(plans))


@router.message(CommandStart(deep_link=True, magic=F.args.regexp(r"^bl_\d{1,19}$")))
async def start_from_customer_bot(message: Message, app: App, session: AsyncSession, user: User, state: FSMContext,
                                  is_admin: bool = False) -> None:
    await state.clear()
    if not bl.is_vendor(app):
        from app.handlers.user.start import show_main_menu

        await show_main_menu(message, app, session, is_admin)
        return
    await show_plans(message, app, session, user)


@router.callback_query(MenuCB.filter(F.action == "botlic"))
@router.callback_query(kb.BsCB.filter(F.action == "plans"))
async def cb_plans(call: CallbackQuery, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    await state.clear()
    if not bl.is_vendor(app):
        await call.answer(t.SHOP_UNAVAILABLE, show_alert=True)
        return
    await show_plans(call, app, session, user)


@router.callback_query(kb.BsCB.filter(F.action == "plan"))
async def cb_plan(call: CallbackQuery, callback_data: kb.BsCB, app: App, session: AsyncSession, user: User,
                  state: FSMContext) -> None:
    plan = await session.get(BotLicensePlan, callback_data.id)
    if not bl.is_vendor(app) or plan is None or not plan.is_active:
        await call.answer(t.SHOP_UNAVAILABLE, show_alert=True)
        return
    token = secrets.token_hex(4)
    await state.update_data(bs_token=token, bs_plan=plan.id, bs_svc=callback_data.svc)
    if callback_data.svc:
        service = await _own_service(session, user, callback_data.svc)
        if service is None:
            await call.answer(t.NOT_YOURS, show_alert=True)
            return
        text = t.RENEW_CONFIRM.format(title=esc(plan.title), kind=kb.kind(plan.days), price=money(plan.price),
                                      balance=money(user.balance), expires=_expiry(app, service))
    else:
        text = t.SHOP_CONFIRM.format(title=esc(plan.title), kind=kb.kind(plan.days), price=money(plan.price),
                                     balance=money(user.balance))
    await render(call, app, text, kb.shop_confirm(plan.id, token, callback_data.svc))


@router.callback_query(kb.BsCB.filter(F.action == "pay"))
async def cb_pay(call: CallbackQuery, callback_data: kb.BsCB, app: App, session: AsyncSession, user: User,
                 state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    if (not callback_data.token or data.get("bs_token") != callback_data.token or data.get("bs_plan") != callback_data.id
            or int(data.get("bs_svc") or 0) != callback_data.svc):
        await call.answer(t.SHOP_EXPIRED, show_alert=True)
        return
    lock = PAY_LOCK.format(user_id=user.id)
    try:
        locked = bool(await app.redis.set(lock, 1, nx=True, ex=60))
    except Exception:
        locked = True
    if not locked:
        await call.answer(t.SHOP_EXPIRED, show_alert=True)
        return
    try:
        await state.update_data(bs_token=None)  # one click = one purchase
        await _pay(call, callback_data, app, session, user, bot)
    finally:
        try:
            await app.redis.delete(lock)
        except Exception:
            logger.warning("Could not release %s", lock, exc_info=True)


async def _pay(call: CallbackQuery, callback_data: kb.BsCB, app: App, session: AsyncSession, user: User, bot: Bot) -> None:
    plan = await session.get(BotLicensePlan, callback_data.id)
    if not bl.is_vendor(app) or plan is None or not plan.is_active:
        await call.answer(t.SHOP_UNAVAILABLE, show_alert=True)
        return
    renew_of: Service | None = None
    bound: IssuedBotLicense | None = None
    if callback_data.svc:
        renew_of = await _own_service(session, user, callback_data.svc)
        bound = bl.service_bot(await bl.service_codes(session, renew_of.id)) if renew_of else None
        if renew_of is None or bound is None:
            await call.answer(t.RENEW_NOT_BOUND, show_alert=True)
            return
    title, days, price = plan.title, plan.days, plan.price
    try:
        async with session.begin_nested():  # a short wallet leaves nothing behind
            invoice = await create_invoice(
                session, user_id=user.id, kind=InvoiceKind.BOT_LICENSE, method=PaymentMethod.WALLET, amount=price,
                status=InvoiceStatus.PAID,
                description=(t.SHOP_WHAT_RENEW if renew_of else t.SHOP_WHAT_NEW) + f": {title}",
            )
            if price > 0:
                await change_balance(
                    session, user.id, -price, reason=InvoiceKind.BOT_LICENSE.value,
                    description=invoice.description, invoice_id=invoice.id,
                )
            service = renew_of or await create_service(
                session, user_id=user.id, kind=KIND, title=t.SERVICE_TITLE.format(plan=title)[:128], price=price,
                status=ServiceStatus.PENDING,
            )
            invoice.service_id = service.id
            item = await bl.issue(
                app, session, bot_id=bound.bound_bot_id if bound else 0, days=days,
                deadline_days=RENEWAL_DEADLINE_DAYS if renew_of else DEADLINE_DAYS, admin_id=None,
                buyer_id=user.id, plan_id=plan.id, invoice_id=invoice.id, note=user.full_name or None,
                service_id=service.id, renewal=renew_of is not None,
            )
    except InsufficientBalance as exc:
        text = common.INSUFFICIENT_BALANCE.format(
            balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
        )
        back = ServiceCB(kind=KIND.value, id=renew_of.id, action="renew") if renew_of else kb.BsCB(action="plans")
        await render(call, app, text, insufficient_balance(exc.missing, back))
        return
    invoice_code, service_id = invoice.code, service.id
    await session.commit()
    if renew_of is not None:
        service = await session.get(Service, service_id, populate_existing=True)
        text = t.RENEWED.format(expires=_expiry(app, service), code=item.code)
        markup = Kb().row(blue(t.BTN_BL_STATUS, ServiceCB(kind=KIND.value, id=service_id))).markup()
    else:
        text = delivery_text(app, item)
        markup = Kb().row(blue(common.BTN_MY_SERVICES, MenuCB(action="services"))).markup()
    await render(call, app, text, markup)
    bot_line = ""
    if bound is not None:
        name = f"@{esc(bound.bound_username)} " if bound.bound_username else ""
        bot_line = t.SHOP_BOT_LINE.format(bot=f"{name}<code>{bound.bound_bot_id}</code>")
    handle = f" @{esc(user.username)}" if user.username else ""
    await notify_admins(bot, app, t.SHOP_ADMIN.format(
        what=t.SHOP_WHAT_RENEW if renew_of else t.SHOP_WHAT_NEW,
        user=f"{esc(user.full_name or '—')}{handle} (<code>{user.id}</code>)", title=esc(title), kind=kb.kind(days),
        price=money(price), invoice=esc(invoice_code), id=item.id, bot=bot_line,
        time=jdatetime_str(datetime.now(app.config.tz), app.config.tz),
    ))


# ---------------------------------------------------------------------------- «سرویس‌های من»


async def _own_service(session: AsyncSession, user: User, service_id: int) -> Service | None:
    service = await session.get(Service, service_id)
    if service is None or service.user_id != user.id or service.kind != KIND.value:
        return None
    return service


def _expiry(app: App, service: Service) -> str:
    if service.status == ServiceStatus.PENDING.value:
        return t.NONE
    return jdatetime_str(service.expires_at, app.config.tz) if service.expires_at else t.PERMANENT


def _remaining(service: Service) -> str:
    if service.status in (ServiceStatus.PENDING.value, ServiceStatus.SUSPENDED.value):
        return t.NONE
    if service.expires_at is None:
        return t.PERMANENT
    delta = service.expires_at - bl.now()
    if delta.total_seconds() <= 0:
        return t.NONE
    return t.REMAINING.format(days=delta.days, hours=delta.seconds // 3600)


async def service_view(app: App, session: AsyncSession, service: Service) -> tuple[str, object]:
    await bl.recompute_service(session, service.id)
    codes = await bl.service_codes(session, service.id)
    first = bl.service_bot(codes)
    bot_text = t.NONE
    if first is not None:
        name = f"@{esc(first.bound_username)} " if first.bound_username else ""
        bot_text = f"{name}<code>{first.bound_bot_id}</code>"
    if service.status == ServiceStatus.SUSPENDED.value:
        hint = t.SERVICE_HINT_REVOKED
    elif first is None:
        hint = t.SERVICE_HINT_PENDING
    else:
        hint = t.SERVICE_HINT_ACTIVE
    text = t.SERVICE_VIEW.format(
        title=esc(service.title), status=common.SERVICE_STATUS.get(service.status, service.status), bot=bot_text,
        activated=jdatetime_str(first.bound_at, app.config.tz) if first and first.bound_at else t.NONE,
        expires=_expiry(app, service), remaining=_remaining(service), codes=len(codes), hint=hint,
    )
    markup = Kb()
    if first is not None and service.status != ServiceStatus.SUSPENDED.value:
        markup.row(green(t.BTN_SVC_RENEW, ServiceCB(kind=KIND.value, id=service.id, action="renew")))
    markup.row(blue(t.BTN_SVC_GUIDE, ServiceCB(kind=KIND.value, id=service.id, action="guide")))
    markup.back(MenuCB(action="services"))
    return text, markup.markup()


@router.callback_query(ServiceCB.filter((F.kind == KIND.value) & (F.action == "view")))
async def cb_service(call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User) -> None:
    service = await _own_service(session, user, callback_data.id)
    if service is None:
        await call.answer(t.NOT_YOURS, show_alert=True)
        return
    text, markup = await service_view(app, session, service)
    await session.commit()
    await render(call, app, text, markup)


@router.callback_query(ServiceCB.filter((F.kind == KIND.value) & (F.action == "guide")))
async def cb_guide(call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User) -> None:
    service = await _own_service(session, user, callback_data.id)
    codes = await bl.service_codes(session, service.id) if service else []
    if service is None or not codes:
        await call.answer(t.NOT_YOURS, show_alert=True)
        return
    first = next((c for c in codes if not c.renewal), codes[0])
    markup = Kb().back(ServiceCB(kind=KIND.value, id=service.id)).markup()
    await render(call, app, delivery_text(app, first), markup)


@router.callback_query(ServiceCB.filter((F.kind == KIND.value) & (F.action == "renew")))
async def cb_renew(call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User,
                   state: FSMContext) -> None:
    await state.clear()
    service = await _own_service(session, user, callback_data.id)
    if service is None:
        await call.answer(t.NOT_YOURS, show_alert=True)
        return
    if bl.service_bot(await bl.service_codes(session, service.id)) is None:
        await call.answer(t.RENEW_NOT_BOUND, show_alert=True)
        return
    plans = await active_plans(session)
    if not plans:
        await render(call, app, t.SHOP_EMPTY, Kb().back(ServiceCB(kind=KIND.value, id=service.id)).markup())
        return
    text = t.RENEW_PLANS.format(expires=_expiry(app, service), balance=money(user.balance))
    await render(call, app, text, kb.shop_plans(plans, svc=service.id))
