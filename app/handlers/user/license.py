"""Bot license (user side): status, buy a plan with the wallet, activate a code.

The license gate itself lives in `app.middlewares.license`; this router only shows the screens.
"""

from __future__ import annotations

import secrets

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import LicensePlan, User
from app.filters import IsPrivate
from app.keyboards import license as kb
from app.keyboards.common import MenuCB, insufficient_balance
from app.services import license as lic
from app.services.notify import notify_admins
from app.services.settings import K
from app.services.wallet import InsufficientBalance
from app.states.license import LicenseCode
from app.texts import common
from app.texts import license as t
from app.ui.screen import render
from app.utils.jalali import jdate, jdatetime_str
from app.utils.text import esc, money

router = Router(name="user.license")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

PAY_LOCK = "vipbot:lic:pay:{user_id}"


async def license_info(app: App) -> str:
    return str(await app.settings.get(K.LICENSE_INFO) or "")


async def show_home(event: Message | CallbackQuery, app: App, session: AsyncSession, user: User) -> None:
    state = await lic.state_of(session, user.id)
    if state.active and state.expires_at:
        days = max(0, (state.expires_at - lic.now()).days)
        item = state.license
        text = t.HOME_ACTIVE.format(
            code=esc(item.code) if item else "—",
            activated=jdatetime_str(item.activated_at, app.config.tz) if item and item.activated_at else "—",
            expires=jdatetime_str(state.expires_at, app.config.tz), days=days, user_id=user.id,
        )
    else:
        last = t.HOME_EXPIRED_LINE.format(date=jdate(state.expires_at, app.config.tz)) if state.expires_at else ""
        text = t.HOME_INACTIVE.format(info=await license_info(app), last=last)
    await render(event, app, text, kb.gate())


async def show_gate(event: Message | CallbackQuery, app: App) -> None:
    """Shown by the license middleware instead of a locked screen."""
    await render(event, app, t.GATE.format(info=await license_info(app)), kb.gate())


@router.callback_query(MenuCB.filter(F.action == "license"))
@router.callback_query(kb.LicCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    await state.clear()
    await show_home(call, app, session, user)


@router.callback_query(kb.LicCB.filter(F.action == "plans"))
async def cb_plans(call: CallbackQuery, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    await state.clear()
    items = (
        await session.execute(
            select(LicensePlan).where(LicensePlan.is_active.is_(True)).order_by(LicensePlan.sort_order, LicensePlan.days)
        )
    ).scalars().all()
    if not items:
        await render(call, app, t.PLANS_EMPTY, kb.plans([]))
        return
    await render(call, app, t.PLANS.format(balance=money(user.balance)), kb.plans(list(items)))


@router.callback_query(kb.LicCB.filter(F.action == "plan"))
async def cb_plan(
    call: CallbackQuery, callback_data: kb.LicCB, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    plan = await session.get(LicensePlan, callback_data.id)
    if plan is None or not plan.is_active:
        await call.answer(t.CODE_ERRORS["plan_unavailable"], show_alert=True)
        return
    current = await lic.state_of(session, user.id)
    start_note = (
        t.START_AFTER.format(date=jdate(current.expires_at, app.config.tz))
        if current.active and current.expires_at else t.START_NOW
    )
    token = secrets.token_hex(4)
    await state.update_data(lic_token=token, lic_plan=plan.id)
    text = t.PLAN_CONFIRM.format(
        title=esc(plan.title), days=plan.days, price=money(plan.price), balance=money(user.balance),
        start_note=start_note, user_id=user.id,
    )
    await render(call, app, text, kb.plan_confirm(plan.id, token))


@router.callback_query(kb.LicCB.filter(F.action == "pay"))
async def cb_pay(
    call: CallbackQuery, callback_data: kb.LicCB, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    data = await state.get_data()
    if not callback_data.token or data.get("lic_token") != callback_data.token or data.get("lic_plan") != callback_data.id:
        await call.answer(common.EXPIRED_BUTTON, show_alert=True)  # double click or an old pre-invoice
        return
    lock = PAY_LOCK.format(user_id=user.id)
    if not await app.redis.set(lock, 1, nx=True, ex=30):
        await call.answer(common.EXPIRED_BUTTON, show_alert=True)
        return
    try:
        await state.update_data(lic_token=None)
        plan = await session.get(LicensePlan, callback_data.id)
        try:
            item = await lic.buy(session, app, user.id, callback_data.id)
        except lic.LicenseError as exc:
            await call.answer(t.CODE_ERRORS.get(exc.reason, common.ERROR), show_alert=True)
            return
        except InsufficientBalance as exc:
            text = common.INSUFFICIENT_BALANCE.format(
                balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
            )
            await render(call, app, text, insufficient_balance(exc.missing, kb.LicCB(action="plans")))
            return
        await session.commit()
        await render(
            call, app, t.BOUGHT.format(code=esc(item.code), expires=jdate(item.expires_at, app.config.tz)), kb.done()
        )
        if plan is not None:
            await notify_admins(
                call.bot, app,
                t.ADMIN_SOLD.format(
                    user=f"{esc(user.full_name or '—')} (<code>{user.id}</code>)", plan=esc(plan.title),
                    days=plan.days, price=money(plan.price), expires=jdate(item.expires_at, app.config.tz),
                ),
            )
    finally:
        await app.redis.delete(lock)


@router.callback_query(kb.LicCB.filter(F.action == "code"))
async def cb_code(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(LicenseCode.code)
    await render(call, app, t.ASK_CODE, kb.code_prompt())


@router.message(StateFilter(LicenseCode.code), F.text)
async def msg_code(message: Message, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    try:
        item = await lic.activate(session, user.id, message.text or "")
    except lic.LicenseError as exc:
        await render(message, app, t.CODE_ERRORS[exc.reason] + "\n\n" + t.ASK_CODE, kb.code_prompt())
        return
    await session.commit()
    await state.clear()
    text = t.ACTIVATED.format(code=esc(item.code), expires=jdate(item.expires_at, app.config.tz), user_id=user.id)
    await render(message, app, text, kb.done())


@router.message(StateFilter(LicenseCode.code))
async def msg_code_not_text(message: Message, app: App) -> None:
    await render(message, app, t.TEXT_ONLY + "\n\n" + t.ASK_CODE, kb.code_prompt())
