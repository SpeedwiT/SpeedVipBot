"""Seller panel (section='vendor'), only on the seller's own bot (LICENSE_SIGNING_KEY) and only for the super
admins of .env: issue bot license codes, see every issued code, plans sold in the shop and creator tokens."""

from __future__ import annotations

import math

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import vendor
from app.core.context import App
from app.db.models import BotLicensePlan, IssuedBotLicense, User
from app.filters import IsAdmin
from app.keyboards import botlicense as kb
from app.keyboards.common import AdminCB
from app.services import botlicense as bl
from app.states.botlicense import VendorForm
from app.texts import botlicense as t
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, money, parse_int

router = Router(name="admin.vendor")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
PAGE = 10
MIN_PRICE, MAX_PRICE = 1_000, 10_000_000_000
MAX_BOT_ID = 2**63 - 1

Event = Message | CallbackQuery


def _with_note(note: str, text: str) -> str:
    return f"{note}\n\n{text}" if note else text


def _allowed(app: App, event: Event) -> bool:
    user = event.from_user
    return bl.is_vendor(app) and user is not None and app.config.is_super_admin(user.id)


async def _deny(event: Event, app: App) -> None:
    if isinstance(event, CallbackQuery):
        await event.answer(t.VD_NOT_VENDOR, show_alert=True)
    else:
        await render(event, app, t.VD_NOT_VENDOR)


async def show_home(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    issued = await session.scalar(select(func.count()).select_from(IssuedBotLicense))
    plans = await session.scalar(
        select(func.count()).select_from(BotLicensePlan).where(BotLicensePlan.is_active.is_(True))
    )
    link = t.VD_LINK_SET.format(bot=esc(vendor.VENDOR_BOT)) if vendor.VENDOR_BOT else t.VD_LINK_UNSET
    text = t.VD_HOME.format(fingerprint=bl.fingerprint(), issued=issued or 0, plans=plans or 0, link=link)
    await render(event, app, _with_note(note, text), kb.vendor_home())


@router.callback_query(AdminCB.filter(F.section == "vendor"))
@router.callback_query(kb.VdCB.filter(F.action.in_({"home", "cancel"})))
async def cb_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await show_home(call, app, session)


# ---------------------------------------------------------------------------- issue a code


def parse_bot_id(text: str | None) -> int | None:
    value = parse_int((text or "").split(":", 1)[0])  # a whole bot token is accepted too
    return value if value is not None and 0 < value <= MAX_BOT_ID else None


@router.callback_query(kb.VdCB.filter(F.action == "issue"))
async def cb_issue(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await state.clear()
    await state.set_state(VendorForm.bot_id)
    await render(call, app, t.ASK_BOT_ID, kb.vd_step())


@router.message(VendorForm.bot_id, F.text, NOT_COMMAND)
async def msg_bot_id(message: Message, app: App, state: FSMContext) -> None:
    bot_id = parse_bot_id(message.text)
    if bot_id is None:
        await render(message, app, _with_note(t.ERR_BOT_ID, t.ASK_BOT_ID), kb.vd_step(), delete_user_message=True)
        return
    await state.update_data(vd_bot=bot_id)
    await state.set_state(VendorForm.days)
    await render(message, app, t.ASK_DAYS, kb.vd_step(permanent=True), delete_user_message=True)


async def _ask_deadline(event: Event, app: App, state: FSMContext, days: int) -> None:
    await state.update_data(vd_days=days)
    await state.set_state(VendorForm.deadline)
    await render(event, app, t.ASK_DEADLINE, kb.vd_step())


@router.message(VendorForm.days, F.text, NOT_COMMAND)
async def msg_days(message: Message, app: App, state: FSMContext) -> None:
    days = parse_int(message.text)
    if days is None or not 1 <= days <= bl.MAX_DAYS:
        await render(message, app, _with_note(t.ERR_DAYS, t.ASK_DAYS), kb.vd_step(permanent=True))
        return
    await _ask_deadline(message, app, state, days)


@router.callback_query(VendorForm.days, kb.VdCB.filter(F.action == "perm"))
async def cb_days_permanent(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await _ask_deadline(call, app, state, 0)


@router.message(VendorForm.deadline, F.text, NOT_COMMAND)
async def msg_deadline(message: Message, app: App, state: FSMContext) -> None:
    deadline = parse_int(message.text)
    if deadline is None or not 1 <= deadline <= bl.MAX_DEADLINE_DAYS:
        await render(message, app, _with_note(t.ERR_DEADLINE, t.ASK_DEADLINE), kb.vd_step())
        return
    await state.update_data(vd_deadline=deadline)
    await state.set_state(VendorForm.note)
    await render(message, app, t.ASK_NOTE, kb.vd_step(skip=True))


async def _summary(event: Event, app: App, state: FSMContext, note: str | None) -> None:
    data = await state.update_data(vd_note=note)
    await state.set_state(VendorForm.confirm)
    text = t.ISSUE_SUMMARY.format(
        bot_id=data["vd_bot"], kind=kb.kind(data["vd_days"]), deadline=data["vd_deadline"], note=esc(note or t.NONE)
    )
    await render(event, app, text, kb.vd_confirm())


@router.message(VendorForm.note, F.text, NOT_COMMAND)
async def msg_note(message: Message, app: App, state: FSMContext) -> None:
    note = (message.text or "").strip()
    if len(note) > 200:
        await render(message, app, _with_note(t.ERR_NOTE, t.ASK_NOTE), kb.vd_step(skip=True))
        return
    await _summary(message, app, state, note or None)


@router.callback_query(VendorForm.note, kb.VdCB.filter(F.action == "skip"))
async def cb_note_skip(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await _summary(call, app, state, None)


# ---------------------------------------------------------------------------- plans (sold in the shop)


async def show_plans(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    items = (await session.execute(select(BotLicensePlan).order_by(BotLicensePlan.sort_order, BotLicensePlan.id))).scalars().all()
    await render(event, app, _with_note(note, t.VD_PLANS if items else t.VD_PLANS_EMPTY), kb.vd_plans(list(items)))


async def show_plan(event: Event, app: App, session: AsyncSession, plan: BotLicensePlan) -> None:
    sold = await session.scalar(select(func.count()).select_from(IssuedBotLicense).where(IssuedBotLicense.plan_id == plan.id))
    text = t.VD_PLAN.format(
        title=esc(plan.title), kind=kb.kind(plan.days), price=money(plan.price),
        state=t.PLAN_ACTIVE if plan.is_active else t.PLAN_INACTIVE, sold=sold or 0,
    )
    await render(event, app, text, kb.vd_plan(plan))


@router.callback_query(kb.VdCB.filter(F.action == "plans"))
async def cb_plans(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await show_plans(call, app, session)


@router.callback_query(kb.VdCB.filter(F.action.in_({"plan", "plan_toggle", "plan_del", "plan_del_ok"})))
async def cb_plan(call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    plan = await session.get(BotLicensePlan, callback_data.id)
    if plan is None:
        await show_plans(call, app, session)
        return
    if callback_data.action == "plan_toggle":
        plan.is_active = not plan.is_active
        await session.flush()
    elif callback_data.action == "plan_del":
        await render(call, app, t.VD_PLAN.format(
            title=esc(plan.title), kind=kb.kind(plan.days), price=money(plan.price),
            state=t.PLAN_ACTIVE if plan.is_active else t.PLAN_INACTIVE, sold="—",
        ), kb.vd_plan_delete(plan.id))
        return
    elif callback_data.action == "plan_del_ok":
        await session.delete(plan)  # issued codes keep their row (plan_id is SET NULL)
        await session.flush()
        await show_plans(call, app, session, t.PLAN_DELETED)
        return
    await show_plan(call, app, session, plan)


@router.callback_query(kb.VdCB.filter(F.action == "plan_add"))
async def cb_plan_add(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await state.clear()
    await state.set_state(VendorForm.plan_title)
    await render(call, app, t.ASK_PLAN_TITLE, kb.vd_step())


@router.message(VendorForm.plan_title, F.text, NOT_COMMAND)
async def msg_plan_title(message: Message, app: App, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if not title or len(title) > 40 or "\n" in title:
        await render(message, app, _with_note(t.ERR_TITLE, t.ASK_PLAN_TITLE), kb.vd_step())
        return
    await state.update_data(vp_title=title)
    await state.set_state(VendorForm.plan_days)
    await render(message, app, t.ASK_PLAN_DAYS, kb.vd_step(permanent=True))


async def _ask_plan_price(event: Event, app: App, state: FSMContext, days: int) -> None:
    await state.update_data(vp_days=days)
    await state.set_state(VendorForm.plan_price)
    await render(event, app, t.ASK_PLAN_PRICE, kb.vd_step())


@router.message(VendorForm.plan_days, F.text, NOT_COMMAND)
async def msg_plan_days(message: Message, app: App, state: FSMContext) -> None:
    days = parse_int(message.text)
    if days is None or not 1 <= days <= bl.MAX_DAYS:
        await render(message, app, _with_note(t.ERR_DAYS, t.ASK_PLAN_DAYS), kb.vd_step(permanent=True))
        return
    await _ask_plan_price(message, app, state, days)


@router.callback_query(VendorForm.plan_days, kb.VdCB.filter(F.action == "perm"))
async def cb_plan_permanent(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await _ask_plan_price(call, app, state, 0)


@router.message(VendorForm.plan_price, F.text, NOT_COMMAND)
async def msg_plan_price(message: Message, app: App, state: FSMContext) -> None:
    price = parse_int(message.text)
    if price is None or not MIN_PRICE <= price <= MAX_PRICE:
        await render(message, app, _with_note(t.ERR_PRICE, t.ASK_PLAN_PRICE), kb.vd_step())
        return
    data = await state.update_data(vp_price=price)
    await state.set_state(VendorForm.plan_confirm)
    text = t.PLAN_SUMMARY.format(title=esc(data["vp_title"]), kind=kb.kind(data["vp_days"]), price=money(price))
    await render(message, app, text, kb.vd_confirm())


# ---------------------------------------------------------------------------- confirm (issue / plan)


@router.callback_query(kb.VdCB.filter(F.action == "ok"))
async def cb_ok(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    current = await state.get_state()
    data = await state.get_data()
    await state.clear()
    if current == VendorForm.confirm.state and data.get("vd_bot"):
        item = await bl.issue(
            app, session, bot_id=data["vd_bot"], days=data["vd_days"], deadline_days=data["vd_deadline"],
            admin_id=call.from_user.id, note=data.get("vd_note"),
        )
        await session.commit()
        text = t.ISSUED.format(
            bot_id=item.bot_id, kind=kb.kind(item.days), deadline=jdatetime_str(item.activate_before, app.config.tz),
            code=item.code,
        )
        await render(call, app, text, kb.vd_back())
        return
    if current == VendorForm.plan_confirm.state and data.get("vp_title"):
        last = await session.scalar(select(func.coalesce(func.max(BotLicensePlan.sort_order), 0)))
        session.add(BotLicensePlan(title=data["vp_title"], days=data["vp_days"], price=data["vp_price"],
                                   sort_order=(last or 0) + 1))
        await session.flush()
        await show_plans(call, app, session, t.PLAN_SAVED)
        return
    await show_home(call, app, session)


# ---------------------------------------------------------------------------- issued list / card


@router.callback_query(kb.VdCB.filter(F.action == "issued"))
async def cb_issued(call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    if not _allowed(app, call):
        await _deny(call, app)
        return
    total = await session.scalar(select(func.count()).select_from(IssuedBotLicense)) or 0
    pages = max(1, math.ceil(total / PAGE))
    page = min(max(0, callback_data.id), pages - 1)
    rows = (
        await session.execute(select(IssuedBotLicense).order_by(IssuedBotLicense.id.desc()).offset(page * PAGE).limit(PAGE))
    ).scalars().all()
    text = t.ISSUED_LIST.format(count=total, page=page + 1, pages=pages) if total else t.ISSUED_EMPTY
    await render(call, app, text, kb.issued_list(list(rows), page, pages))


@router.callback_query(kb.VdCB.filter(F.action == "card"))
async def cb_card(call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    item = await session.get(IssuedBotLicense, callback_data.id)
    if item is None:
        await call.answer()
        return
    buyer = t.NONE
    if item.buyer_id:
        user = await session.get(User, item.buyer_id)
        buyer = f"{esc(user.full_name if user else '—')} (<code>{item.buyer_id}</code>)"
    tz = app.config.tz
    text = t.ISSUED_CARD.format(
        id=item.id, bot_id=item.bot_id, kind=kb.kind(item.days), created=jdatetime_str(item.created_at, tz),
        deadline=jdatetime_str(item.activate_before, tz),
        deadline_state=t.DEADLINE_OPEN if item.activate_before > bl.now() else t.DEADLINE_PASSED,
        buyer=buyer, note=esc(item.note or t.NONE), code=item.code,
    )
    await render(call, app, text, kb.issued_card())


# ---------------------------------------------------------------------------- creator login token


@router.callback_query(kb.VdCB.filter(F.action == "token"))
async def cb_token(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await state.clear()
    await state.set_state(VendorForm.token_bot)
    await render(call, app, t.ASK_TOKEN_BOT.format(minutes=bl.CREATOR_TOKEN_MINUTES), kb.vd_step(all_bots=True))


async def _send_token(event: Event, app: App, state: FSMContext, bot_id: int) -> None:
    await state.clear()
    user_id = event.from_user.id if event.from_user else 0
    token, info = bl.creator_token(app, user_id=user_id, bot_id=bot_id)
    scope = t.TOKEN_SCOPE_ALL if bot_id == 0 else t.TOKEN_SCOPE_BOT.format(bot_id=bot_id)
    text = t.TOKEN_READY.format(scope=scope, token=token, expires=jdatetime_str(info.expires_at, app.config.tz))
    await render(event, app, text, kb.vd_back())


@router.message(VendorForm.token_bot, F.text, NOT_COMMAND)
async def msg_token_bot(message: Message, app: App, state: FSMContext) -> None:
    if not _allowed(app, message):
        await state.clear()
        return
    bot_id = parse_bot_id(message.text)
    if bot_id is None:
        text = _with_note(t.ERR_BOT_ID, t.ASK_TOKEN_BOT.format(minutes=bl.CREATOR_TOKEN_MINUTES))
        await render(message, app, text, kb.vd_step(all_bots=True))
        return
    await _send_token(message, app, state, bot_id)


@router.callback_query(VendorForm.token_bot, kb.VdCB.filter(F.action == "token_all"))
async def cb_token_all(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await _send_token(call, app, state, 0)


@router.message(VendorForm.bot_id, NOT_COMMAND)
@router.message(VendorForm.days, NOT_COMMAND)
@router.message(VendorForm.deadline, NOT_COMMAND)
@router.message(VendorForm.note, NOT_COMMAND)
@router.message(VendorForm.token_bot, NOT_COMMAND)
@router.message(VendorForm.plan_title, NOT_COMMAND)
@router.message(VendorForm.plan_days, NOT_COMMAND)
@router.message(VendorForm.plan_price, NOT_COMMAND)
async def msg_not_text(message: Message, app: App) -> None:
    await render(message, app, t.TEXT_ONLY, kb.vd_step())
