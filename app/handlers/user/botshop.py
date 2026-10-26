"""Seller's bot only: customers buy a license for their own bot (`/start bl_<bot id>` from their activation
screen, or "خرید لایسنس ربات" in the main menu). Paid from the wallet; the signed code is delivered at once."""

from __future__ import annotations

import logging
import secrets

from aiogram import Bot, F, Router
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod
from app.db.models import BotLicensePlan, User
from app.filters import IsPrivate
from app.handlers.admin.vendor import parse_bot_id
from app.keyboards import botlicense as kb
from app.keyboards.common import MenuCB, insufficient_balance
from app.services import botlicense as bl
from app.services.notify import notify_admins
from app.services.wallet import InsufficientBalance, change_balance, create_invoice
from app.states.botlicense import BotShop
from app.texts import botlicense as t
from app.texts import common
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, money

logger = logging.getLogger(__name__)

router = Router(name="user.botshop")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

DEADLINE_DAYS = 7  # a bought code must be activated within a week
PAY_LOCK = "vipbot:botshop:pay:{user_id}"
Event = Message | CallbackQuery


async def active_plans(session: AsyncSession) -> list[BotLicensePlan]:
    rows = await session.execute(
        select(BotLicensePlan).where(BotLicensePlan.is_active.is_(True)).order_by(BotLicensePlan.sort_order, BotLicensePlan.id)
    )
    return list(rows.scalars().all())


async def show_plans(event: Event, app: App, session: AsyncSession, user: User, bot_id: int) -> None:
    plans = await active_plans(session)
    if not plans:
        await render(event, app, t.SHOP_EMPTY, kb.shop_plans(bot_id, []))
        return
    text = t.SHOP_PLANS.format(bot_id=bot_id, balance=money(user.balance))
    await render(event, app, text, kb.shop_plans(bot_id, plans))


@router.message(CommandStart(deep_link=True, magic=F.args.regexp(r"^bl_\d{1,19}$")))
async def start_with_bot(message: Message, command: CommandObject, app: App, session: AsyncSession, user: User,
                         state: FSMContext, is_admin: bool = False) -> None:
    await state.clear()
    bot_id = parse_bot_id((command.args or "")[3:])
    if not bl.is_vendor(app) or bot_id is None:
        from app.handlers.user.start import show_main_menu

        await show_main_menu(message, app, session, is_admin)
        return
    await show_plans(message, app, session, user, bot_id)


@router.callback_query(MenuCB.filter(F.action == "botlic"))
async def cb_menu(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not bl.is_vendor(app):
        await call.answer(t.SHOP_UNAVAILABLE, show_alert=True)
        return
    await state.set_state(BotShop.bot_id)
    await render(call, app, t.SHOP_ASK_BOT, kb.shop_ask_bot())


@router.message(BotShop.bot_id, F.text, ~F.text.startswith("/"))
async def msg_bot_id(message: Message, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    bot_id = parse_bot_id(message.text)
    if bot_id is None:
        await render(message, app, f"{t.ERR_BOT_ID}\n\n{t.SHOP_ASK_BOT}", kb.shop_ask_bot())
        return
    await state.clear()
    await show_plans(message, app, session, user, bot_id)


@router.callback_query(kb.BsCB.filter(F.action == "plans"))
async def cb_plans(call: CallbackQuery, callback_data: kb.BsCB, app: App, session: AsyncSession, user: User) -> None:
    if not bl.is_vendor(app) or callback_data.bot <= 0:
        await call.answer(t.SHOP_UNAVAILABLE, show_alert=True)
        return
    await show_plans(call, app, session, user, callback_data.bot)


@router.callback_query(kb.BsCB.filter(F.action == "plan"))
async def cb_plan(call: CallbackQuery, callback_data: kb.BsCB, app: App, session: AsyncSession, user: User,
                  state: FSMContext) -> None:
    plan = await session.get(BotLicensePlan, callback_data.id)
    if not bl.is_vendor(app) or plan is None or not plan.is_active or callback_data.bot <= 0:
        await call.answer(t.SHOP_UNAVAILABLE, show_alert=True)
        return
    token = secrets.token_hex(4)
    await state.update_data(bs_token=token, bs_plan=plan.id, bs_bot=callback_data.bot)
    text = t.SHOP_CONFIRM.format(
        bot_id=callback_data.bot, title=esc(plan.title), kind=kb.kind(plan.days), price=money(plan.price),
        balance=money(user.balance),
    )
    await render(call, app, text, kb.shop_confirm(callback_data.bot, plan.id, token))


@router.callback_query(kb.BsCB.filter(F.action == "pay"))
async def cb_pay(call: CallbackQuery, callback_data: kb.BsCB, app: App, session: AsyncSession, user: User,
                 state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    if (not callback_data.token or data.get("bs_token") != callback_data.token or data.get("bs_plan") != callback_data.id
            or data.get("bs_bot") != callback_data.bot):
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
        plan = await session.get(BotLicensePlan, callback_data.id)
        if not bl.is_vendor(app) or plan is None or not plan.is_active:
            await call.answer(t.SHOP_UNAVAILABLE, show_alert=True)
            return
        title, days, price, bot_id = plan.title, plan.days, plan.price, callback_data.bot
        try:
            async with session.begin_nested():  # a short wallet leaves nothing behind
                invoice = await create_invoice(
                    session, user_id=user.id, kind=InvoiceKind.BOT_LICENSE, method=PaymentMethod.WALLET, amount=price,
                    status=InvoiceStatus.PAID, description=f"لایسنس ربات {bot_id}: {title}",
                )
                await change_balance(
                    session, user.id, -price, reason=InvoiceKind.BOT_LICENSE.value, description=invoice.description,
                    invoice_id=invoice.id,
                )
                item = await bl.issue(
                    app, session, bot_id=bot_id, days=days, deadline_days=DEADLINE_DAYS, admin_id=None,
                    buyer_id=user.id, plan_id=plan.id, invoice_id=invoice.id,
                )
        except InsufficientBalance as exc:
            text = common.INSUFFICIENT_BALANCE.format(
                balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
            )
            await render(call, app, text, insufficient_balance(exc.missing, kb.BsCB(action="plans", bot=bot_id)))
            return
        code, deadline = item.code, item.activate_before
        await session.commit()
        text = t.SHOP_DONE.format(bot_id=bot_id, kind=kb.kind(days), deadline=jdatetime_str(deadline, app.config.tz),
                                  code=code)
        await render(call, app, text, kb.after_activation())
        await notify_admins(bot, app, t.SHOP_ADMIN.format(
            user=f"{esc(user.full_name or '—')} (<code>{user.id}</code>)", bot_id=bot_id, title=esc(title),
            kind=kb.kind(days), price=money(price),
        ))
    finally:
        try:
            await app.redis.delete(lock)
        except Exception:
            logger.warning("Could not release %s", lock, exc_info=True)


@router.message(BotShop.bot_id)
async def msg_not_text(message: Message, app: App) -> None:
    await render(message, app, f"{t.TEXT_ONLY}\n\n{t.SHOP_ASK_BOT}", kb.shop_ask_bot())
