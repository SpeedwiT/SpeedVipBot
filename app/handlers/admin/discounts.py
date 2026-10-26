"""Discount codes (section='discounts'): FSM create, list, toggle, delete.

Owner: feature A. Codes are used by every purchase flow through `purchase.quote_price()`.
"""

from __future__ import annotations

import contextlib
import re
import secrets
from datetime import datetime, timedelta, timezone

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import DiscountCode
from app.filters import IsAdmin
from app.keyboards import wallet as kb
from app.keyboards.common import AdminCB
from app.states.wallet import DiscountForm
from app.texts import common
from app.texts import wallet as texts
from app.ui.buttons import Kb, red
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, money, parse_int, to_en_digits

router = Router(name="admin.discounts")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
PAGE = 15
CODE_RE = re.compile(r"^[A-Z0-9_-]{3,32}$")
RANDOM_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I look-alikes
MIN_FIXED_AMOUNT = 1_000
MAX_COUNT = 1_000_000
MAX_DAYS = 3650
KINDS = {"all": None, "vpn": "vpn", "vps": "vps", "domain": "domain", "reseller": "reseller", "virtual": "virtual"}

Event = Message | CallbackQuery


def _with_note(note: str, text: str) -> str:
    return f"{note}\n\n{text}" if note else text


def _now() -> datetime:
    return datetime.now(timezone.utc)


def value_text(percent: int, amount: int) -> str:
    return texts.DISCOUNT_PERCENT_VALUE.format(value=percent) if percent else money(amount)


def _times(value: int | None) -> str:
    return texts.DISCOUNT_UNLIMITED if not value else texts.DSC_TIMES_VALUE.format(count=f"{value:,}")


# =====================================================================================
# List / details
# =====================================================================================


async def show_discounts(event: Event, app: App, session: AsyncSession, page: int = 0, note: str = "") -> None:
    page = max(0, page)
    total, active, uses = (
        await session.execute(
            select(
                func.count(DiscountCode.id),
                func.count(DiscountCode.id).filter(DiscountCode.is_active.is_(True)),
                func.coalesce(func.sum(DiscountCode.used_count), 0),
            )
        )
    ).one()
    codes = (
        await session.execute(select(DiscountCode).order_by(DiscountCode.id.desc()).offset(page * PAGE).limit(PAGE + 1))
    ).scalars().all()
    if not total:
        text = texts.DISCOUNTS_EMPTY
    else:
        text = texts.DISCOUNTS.format(total=total, active=active, uses=f"{int(uses):,}")
    await render(event, app, _with_note(note, text), kb.discounts_list(codes[:PAGE], _now(), page, len(codes) > PAGE))


@router.callback_query(AdminCB.filter(F.section == "discounts"))
async def cb_discounts(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_discounts(call, app, session)


@router.callback_query(kb.DiscountAdminCB.filter(F.action == "list"))
async def cb_discounts_page(call: CallbackQuery, callback_data: kb.DiscountAdminCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_discounts(call, app, session, callback_data.id)


def _status(code: DiscountCode) -> str:
    if code.expires_at is not None and code.expires_at <= _now():
        return texts.DISCOUNT_STATUS_EXPIRED
    if code.max_uses is not None and code.used_count >= code.max_uses:
        return texts.DISCOUNT_STATUS_USED_UP
    return texts.ON if code.is_active else texts.OFF


async def show_discount(event: Event, app: App, session: AsyncSession, code_id: int, note: str = "") -> None:
    code = await session.get(DiscountCode, code_id, populate_existing=True)
    if code is None:
        if isinstance(event, CallbackQuery):
            with contextlib.suppress(TelegramBadRequest):
                await event.answer(common.NOT_FOUND, show_alert=True)
        await show_discounts(event, app, session)
        return
    text = texts.DISCOUNT_DETAILS.format(
        code=esc(code.code),
        value=value_text(code.percent, code.amount),
        kind=texts.DISCOUNT_KIND_NAMES.get(code.kind, esc(code.kind or "")),
        used=f"{code.used_count:,}",
        max=_times(code.max_uses) if code.max_uses is not None else texts.DISCOUNT_UNLIMITED,
        per_user=_times(code.per_user_limit),
        expires=jdatetime_str(code.expires_at, app.config.tz) if code.expires_at else texts.DISCOUNT_NO_EXPIRY,
        status=_status(code),
        created=jdatetime_str(code.created_at, app.config.tz),
    )
    await render(event, app, _with_note(note, text), kb.discount_details(code))


@router.callback_query(kb.DiscountAdminCB.filter(F.action == "view"))
async def cb_discount(call: CallbackQuery, callback_data: kb.DiscountAdminCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_discount(call, app, session, callback_data.id)


@router.callback_query(kb.DiscountAdminCB.filter(F.action == "toggle"))
async def cb_discount_toggle(call: CallbackQuery, callback_data: kb.DiscountAdminCB, app: App, session: AsyncSession) -> None:
    code = (
        await session.execute(select(DiscountCode).where(DiscountCode.id == callback_data.id).with_for_update())
    ).scalar_one_or_none()
    if code is None:
        await show_discount(call, app, session, callback_data.id)
        return
    code.is_active = not code.is_active
    await session.commit()
    await show_discount(call, app, session, code.id, texts.DISCOUNT_TOGGLED_ON if code.is_active else texts.DISCOUNT_TOGGLED_OFF)


@router.callback_query(kb.DiscountAdminCB.filter(F.action == "del"))
async def cb_discount_delete(call: CallbackQuery, callback_data: kb.DiscountAdminCB, app: App, session: AsyncSession) -> None:
    code = await session.get(DiscountCode, callback_data.id)
    if code is None:
        await show_discount(call, app, session, callback_data.id)
        return
    await render(call, app, texts.DISCOUNT_DELETE_CONFIRM.format(code=esc(code.code)), kb.discount_delete_confirm(code))


@router.callback_query(kb.DiscountAdminCB.filter(F.action == "del_ok"))
async def cb_discount_delete_ok(call: CallbackQuery, callback_data: kb.DiscountAdminCB, app: App, session: AsyncSession) -> None:
    code = await session.get(DiscountCode, callback_data.id)
    if code is not None:
        await session.delete(code)
        await session.commit()
    await show_discounts(call, app, session, note=texts.DISCOUNT_DELETED)


# =====================================================================================
# Create form: code -> type -> value -> max uses -> per user -> restriction -> days -> confirm
# =====================================================================================


async def _ask_code(event: Event, app: App, state: FSMContext, error: str = "") -> None:
    await state.set_state(DiscountForm.code)
    await render(event, app, _with_note(error, texts.DSC_ASK_CODE), kb.dsc_code_step())


@router.callback_query(kb.DiscountAdminCB.filter(F.action == "new"))
async def cb_discount_new(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await _ask_code(call, app, state)


async def _code_exists(session: AsyncSession, code: str) -> bool:
    return (await session.execute(select(DiscountCode.id).where(DiscountCode.code == code))).first() is not None


async def _after_code(event: Event, app: App, state: FSMContext, code: str) -> None:
    await state.update_data(code=code)
    if (await state.get_data()).get("complete"):  # coming back from a duplicate at save time
        await _confirm(event, app, state)
        return
    await state.set_state(DiscountForm.type)
    await render(event, app, texts.DSC_ASK_TYPE.format(code=esc(code)), kb.dsc_type_step())


@router.message(DiscountForm.code, F.text, NOT_COMMAND)
async def msg_code(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    code = to_en_digits((message.text or "").strip()).upper()
    if not CODE_RE.fullmatch(code):
        await _ask_code(message, app, state, texts.DSC_BAD_CODE)
        return
    if await _code_exists(session, code):
        await _ask_code(message, app, state, texts.DSC_DUPLICATE.format(code=esc(code)))
        return
    await _after_code(message, app, state, code)


@router.callback_query(DiscountForm.code, kb.FormCB.filter(F.action == "d_random"))
async def cb_code_random(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    for _ in range(10):
        code = "".join(secrets.choice(RANDOM_ALPHABET) for _ in range(8))
        if not await _code_exists(session, code):
            break
    await _after_code(call, app, state, code)


@router.callback_query(DiscountForm.type, kb.FormCB.filter(F.action == "d_type"))
async def cb_type(call: CallbackQuery, callback_data: kb.FormCB, app: App, state: FSMContext) -> None:
    if callback_data.value not in ("percent", "amount"):
        return
    await state.update_data(type=callback_data.value)
    await _ask_value(call, app, state)


async def _ask_value(event: Event, app: App, state: FSMContext, error: str = "") -> None:
    await state.set_state(DiscountForm.value)
    is_percent = (await state.get_data()).get("type") == "percent"
    prompt = texts.DSC_ASK_PERCENT if is_percent else texts.DSC_ASK_AMOUNT
    await render(event, app, _with_note(error, prompt), kb.form_cancel("discounts"))


@router.message(DiscountForm.value, F.text, NOT_COMMAND)
async def msg_value(message: Message, app: App, state: FSMContext) -> None:
    is_percent = (await state.get_data()).get("type") == "percent"
    value = parse_int(message.text)
    if value is None:
        await _ask_value(message, app, state, common.INVALID_NUMBER)
        return
    if is_percent and not 1 <= value <= 100:
        await _ask_value(message, app, state, texts.DSC_BAD_PERCENT)
        return
    if not is_percent and not MIN_FIXED_AMOUNT <= value <= 1_000_000_000:
        await _ask_value(message, app, state, texts.DSC_BAD_AMOUNT.format(min=money(MIN_FIXED_AMOUNT)))
        return
    await state.update_data(value=value)
    await _ask_max_uses(message, app, state)


async def _ask_max_uses(event: Event, app: App, state: FSMContext, error: str = "") -> None:
    await state.set_state(DiscountForm.max_uses)
    await render(event, app, _with_note(error, texts.DSC_ASK_MAX_USES), kb.dsc_max_uses_step())


def _count(text: str | None) -> int | None:
    value = parse_int(text)
    return value if value is not None and 1 <= value <= MAX_COUNT else None


@router.message(DiscountForm.max_uses, F.text, NOT_COMMAND)
async def msg_max_uses(message: Message, app: App, state: FSMContext) -> None:
    value = _count(message.text)
    if value is None:
        await _ask_max_uses(message, app, state, texts.DSC_BAD_COUNT)
        return
    await state.update_data(max_uses=value)
    await _ask_per_user(message, app, state)


@router.callback_query(DiscountForm.max_uses, kb.FormCB.filter(F.action == "d_max"))
async def cb_max_unlimited(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.update_data(max_uses=None)
    await _ask_per_user(call, app, state)


async def _ask_per_user(event: Event, app: App, state: FSMContext, error: str = "") -> None:
    await state.set_state(DiscountForm.per_user)
    await render(event, app, _with_note(error, texts.DSC_ASK_PER_USER), kb.dsc_per_user_step())


@router.message(DiscountForm.per_user, F.text, NOT_COMMAND)
async def msg_per_user(message: Message, app: App, state: FSMContext) -> None:
    value = _count(message.text)
    if value is None:
        await _ask_per_user(message, app, state, texts.DSC_BAD_COUNT)
        return
    await state.update_data(per_user=value)
    await _ask_kind(message, app, state)


@router.callback_query(DiscountForm.per_user, kb.FormCB.filter(F.action == "d_per"))
async def cb_per_user(call: CallbackQuery, callback_data: kb.FormCB, app: App, state: FSMContext) -> None:
    await state.update_data(per_user=1 if callback_data.value == "1" else 0)
    await _ask_kind(call, app, state)


async def _ask_kind(event: Event, app: App, state: FSMContext, error: str = "") -> None:
    await state.set_state(DiscountForm.kind)
    await render(event, app, _with_note(error, texts.DSC_ASK_KIND), kb.dsc_kind_step())


@router.callback_query(DiscountForm.kind, kb.FormCB.filter(F.action == "d_kind"))
async def cb_kind(call: CallbackQuery, callback_data: kb.FormCB, app: App, state: FSMContext) -> None:
    if callback_data.value not in KINDS:
        return
    await state.update_data(kind=KINDS[callback_data.value])
    await _ask_days(call, app, state)


async def _ask_days(event: Event, app: App, state: FSMContext, error: str = "") -> None:
    await state.set_state(DiscountForm.days)
    await render(event, app, _with_note(error, texts.DSC_ASK_DAYS), kb.dsc_days_step())


@router.message(DiscountForm.days, F.text, NOT_COMMAND)
async def msg_days(message: Message, app: App, state: FSMContext) -> None:
    value = parse_int(message.text)
    if value is None or not 1 <= value <= MAX_DAYS:
        await _ask_days(message, app, state, texts.DSC_BAD_DAYS)
        return
    await state.update_data(days=value)
    await _confirm(message, app, state)


@router.callback_query(DiscountForm.days, kb.FormCB.filter(F.action == "d_days"))
async def cb_days_unlimited(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.update_data(days=None)
    await _confirm(call, app, state)


def _form_complete(data: dict) -> bool:
    return all(k in data for k in ("code", "type", "value", "max_uses", "per_user", "kind", "days"))


async def _confirm(event: Event, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    if not _form_complete(data):
        await state.clear()
        await render(event, app, texts.FORM_EXPIRED, _back_to_codes())
        return
    await state.update_data(complete=True)
    await state.set_state(DiscountForm.confirm)
    is_percent = data["type"] == "percent"
    text = texts.DSC_CONFIRM.format(
        code=esc(data["code"]),
        value=value_text(data["value"] if is_percent else 0, 0 if is_percent else data["value"]),
        max=_times(data["max_uses"]),
        per_user=_times(data["per_user"]),
        kind=texts.DISCOUNT_KIND_NAMES.get(data["kind"], esc(data["kind"] or "")),
        days=texts.DSC_DAYS_VALUE.format(days=data["days"]) if data["days"] else texts.DISCOUNT_NO_EXPIRY,
    )
    await render(event, app, text, kb.dsc_confirm())


def _back_to_codes() -> InlineKeyboardMarkup:
    return Kb().row(red(texts.BTN_DSC_BACK, AdminCB(section="discounts"))).markup()


@router.callback_query(DiscountForm.confirm, kb.FormCB.filter(F.action == "d_save"))
async def cb_save(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    if not _form_complete(data):
        await state.clear()
        await render(call, app, texts.FORM_EXPIRED, _back_to_codes())
        return
    is_percent = data["type"] == "percent"
    code = DiscountCode(
        code=data["code"],
        percent=int(data["value"]) if is_percent else 0,
        amount=0 if is_percent else int(data["value"]),
        kind=data["kind"],
        max_uses=data["max_uses"],
        per_user_limit=int(data["per_user"]),
        expires_at=_now() + timedelta(days=int(data["days"])) if data["days"] else None,
        is_active=True,
    )
    try:
        async with session.begin_nested():
            session.add(code)
            await session.flush()
    except IntegrityError:
        # Another admin created the same code meanwhile: ask for a different code, keep the rest.
        await _ask_code(call, app, state, texts.DSC_DUPLICATE.format(code=esc(data["code"])))
        return
    await session.commit()
    await state.clear()
    await show_discount(call, app, session, code.id, texts.DSC_CREATED.format(code=esc(code.code)))


# ---- cancel + wrong input ----


@router.callback_query(kb.FormCB.filter((F.action == "cancel") & (F.value == "discounts")))
async def cb_cancel(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_discounts(call, app, session)


@router.message(DiscountForm.code, NOT_COMMAND)
async def msg_code_wrong(message: Message, app: App, state: FSMContext) -> None:
    await _ask_code(message, app, state, common.SEND_TEXT)


@router.message(DiscountForm.value, NOT_COMMAND)
async def msg_value_wrong(message: Message, app: App, state: FSMContext) -> None:
    await _ask_value(message, app, state, common.SEND_TEXT)


@router.message(DiscountForm.max_uses, NOT_COMMAND)
async def msg_max_uses_wrong(message: Message, app: App, state: FSMContext) -> None:
    await _ask_max_uses(message, app, state, common.SEND_TEXT)


@router.message(DiscountForm.per_user, NOT_COMMAND)
async def msg_per_user_wrong(message: Message, app: App, state: FSMContext) -> None:
    await _ask_per_user(message, app, state, common.SEND_TEXT)


@router.message(DiscountForm.days, NOT_COMMAND)
async def msg_days_wrong(message: Message, app: App, state: FSMContext) -> None:
    await _ask_days(message, app, state, common.SEND_TEXT)


@router.message(DiscountForm.type, NOT_COMMAND)
async def msg_type_wrong(message: Message, app: App, state: FSMContext) -> None:
    code = (await state.get_data()).get("code", "")
    await render(message, app, _with_note(texts.USE_BUTTONS, texts.DSC_ASK_TYPE.format(code=esc(code))), kb.dsc_type_step())


@router.message(DiscountForm.kind, NOT_COMMAND)
async def msg_kind_wrong(message: Message, app: App, state: FSMContext) -> None:
    await _ask_kind(message, app, state, texts.USE_BUTTONS)


@router.message(DiscountForm.confirm, NOT_COMMAND)
async def msg_confirm_wrong(message: Message, app: App, state: FSMContext) -> None:
    await _confirm(message, app, state)


__all__ = ["router", "show_discounts"]
