"""Referral settings (section='referral'): enable, commission percent, totals.

Owner: feature A.
"""

from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus
from app.db.models import Invoice, User
from app.filters import IsAdmin
from app.keyboards import wallet as kb
from app.keyboards.common import AdminCB
from app.services.settings import K
from app.states.wallet import ReferralForm
from app.texts import common
from app.texts import wallet as texts
from app.ui.screen import render
from app.utils.text import esc, fit, money, parse_int

router = Router(name="admin.referral")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
TOP = 5

Event = Message | CallbackQuery


def _with_note(note: str, text: str) -> str:
    return f"{note}\n\n{text}" if note else text


async def show_referral(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    enabled = bool(await app.settings.get(K.REFERRAL_ENABLED))
    percent = int(await app.settings.get(K.REFERRAL_PERCENT) or 0)
    invited, inviters = (
        await session.execute(
            select(func.count(User.id), func.count(func.distinct(User.referred_by))).where(User.referred_by.is_not(None))
        )
    ).one()
    paid = (
        await session.execute(
            select(func.coalesce(func.sum(Invoice.amount), 0)).where(
                Invoice.kind == InvoiceKind.REFERRAL.value, Invoice.status == InvoiceStatus.PAID.value
            )
        )
    ).scalar_one()
    invitee = aliased(User)
    rows = (
        await session.execute(
            select(User.id, User.full_name, User.referral_earned, func.count(invitee.id).label("n"))
            .join(invitee, invitee.referred_by == User.id)
            .group_by(User.id, User.full_name, User.referral_earned)
            .order_by(func.count(invitee.id).desc(), User.referral_earned.desc())
            .limit(TOP)
        )
    ).all()
    top = ""
    if rows:
        lines = [
            texts.ADMIN_REFERRAL_TOP_LINE.format(
                rank=i + 1, name=esc(fit(name or str(uid), 24)), count=n, earned=money(earned)
            )
            for i, (uid, name, earned, n) in enumerate(rows)
        ]
        top = texts.ADMIN_REFERRAL_TOP.format(lines="\n".join(lines))
    text = texts.ADMIN_REFERRAL.format(
        status=texts.ON if enabled else texts.OFF,
        percent=percent,
        invited=invited,
        inviters=inviters,
        paid=money(int(paid)),
        top=top,
    )
    await render(event, app, _with_note(note, text), kb.admin_referral(enabled))


@router.callback_query(AdminCB.filter(F.section == "referral"))
async def cb_referral(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_referral(call, app, session)


@router.callback_query(kb.ReferralAdminCB.filter(F.action == "toggle"))
async def cb_toggle(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    enabled = not bool(await app.settings.get(K.REFERRAL_ENABLED))
    await app.settings.set(K.REFERRAL_ENABLED, enabled)
    await show_referral(call, app, session, texts.REF_TOGGLED_ON if enabled else texts.REF_TOGGLED_OFF)


async def _ask_percent(event: Event, app: App, error: str = "") -> None:
    percent = int(await app.settings.get(K.REFERRAL_PERCENT) or 0)
    await render(event, app, _with_note(error, texts.ASK_REF_PERCENT.format(percent=percent)), kb.form_cancel("referral"))


@router.callback_query(kb.ReferralAdminCB.filter(F.action == "percent"))
async def cb_percent(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(ReferralForm.percent)
    await _ask_percent(call, app)


@router.message(ReferralForm.percent, F.text, NOT_COMMAND)
async def msg_percent(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    value = parse_int((message.text or "").replace("%", "").replace("٪", ""))
    if value is None or not 0 <= value <= 100:
        await _ask_percent(message, app, texts.BAD_REF_PERCENT)
        return
    await app.settings.set(K.REFERRAL_PERCENT, value)
    await state.clear()
    await show_referral(message, app, session, texts.REF_PERCENT_SAVED)


@router.message(ReferralForm.percent, NOT_COMMAND)
async def msg_percent_wrong(message: Message, app: App) -> None:
    await _ask_percent(message, app, common.SEND_TEXT)


@router.callback_query(kb.FormCB.filter((F.action == "cancel") & (F.value == "referral")))
async def cb_cancel(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_referral(call, app, session)


__all__ = ["router", "show_referral"]
