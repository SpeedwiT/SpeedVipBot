"""Payments (section='payments'): cards (FSM), min/max/presets, gateways, USD rate, pending receipts review, invoice search by TXN code.

Owner: feature A.

Receipt review buttons also live on the admin notifications (support group or admins' PMs), so these
handlers never rely on the `user` row (it is not injected in groups) and use `call.from_user` instead.
"""

from __future__ import annotations

import contextlib
import math
import re

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from app.ui.buttons import Kb, blue, red
from aiogram.types import CallbackQuery, Message
from aiogram.types import User as TgUser
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod
from app.db.models import DiscountCode, Invoice, PaymentCard, Setting, User, WalletTransaction
from app.filters import IsAdmin
from app.keyboards import wallet as kb
from app.keyboards.common import AdminCB, AdminListCB
from app.services import rates
from app.services import wallet as wallet_service
from app.services.payments import topup
from app.services.payments.nowpayments import NowPaymentsClient, NowPaymentsError
from app.services.settings import K
from app.states.wallet import CardForm, InvoiceAdminForm, PaymentSettingsForm
from app.texts import common
from app.texts import wallet as texts
from app.ui.screen import render
from app.utils.codes import normalize_txn
from app.utils.jalali import jdatetime_str, to_jalali
from app.utils.text import card_format, esc, fit, mask, money, parse_int, to_en_digits

router = Router(name="admin.payments")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
OTHER_FORMS = {"discounts", "referral"}  # FormCB cancel targets handled by the other wallet admin routers
RECEIPTS_PAGE = 10
BROWSER_PAGE = 10
MAX_PRESETS = 8
LIMIT_FLOOR = 1_000
LIMIT_CEILING = 1_000_000_000
TTL_RANGE = (5, 1440)
USD_RATE_RANGE = (1_000, 100_000_000)
REASON_MAX = 500
MERCHANT_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
API_KEY_RE = re.compile(r"^\S{16,128}$")
COIN_RE = re.compile(r"^[a-z0-9]{2,20}$")

Event = Message | CallbackQuery


def _with_note(note: str, text: str) -> str:
    return f"{note}\n\n{text}" if note else text


async def _alert(call: CallbackQuery, text: str, show_alert: bool = True) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(text, show_alert=show_alert)


def luhn_ok(number: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(number)):
        digit = int(char)
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    return total % 10 == 0


def clean_sheba(text: str) -> str:
    tr = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")
    raw = re.sub(r"[^A-Za-z0-9]", "", str(text or "").translate(tr)).upper()
    if not raw:
        return ""
    if raw.isdigit() and len(raw) == 24:
        raw = "IR" + raw
    if len(raw) == 26 and raw.startswith("IR") and raw[2:].isdigit():
        return raw
    return ""


async def get_card_sheba(session: AsyncSession, card_id: int) -> str:
    row = await session.get(Setting, "card_sheba_map")
    data = row.value if (row is not None and isinstance(row.value, dict)) else {}
    return str(data.get(str(card_id)) or "").strip()


async def set_card_sheba(session: AsyncSession, card_id: int, sheba: str) -> None:
    row = await session.get(Setting, "card_sheba_map")
    data = dict(row.value) if (row is not None and isinstance(row.value, dict)) else {}
    if sheba:
        data[str(card_id)] = sheba
    else:
        data.pop(str(card_id), None)
    if row is None:
        session.add(Setting(key="card_sheba_map", value=data))
    else:
        row.value = data
    await session.commit()


def clean_card_number(text: str) -> str:
    return re.sub(r"[\s\-_.]", "", to_en_digits(text.strip()))


# =====================================================================================
# Payments home
# =====================================================================================


async def _gateway_status(app: App, enabled_key: str, ready: bool) -> str:
    if not await app.settings.get(enabled_key):
        return texts.OFF
    return texts.ON if ready else texts.GATEWAY_NOT_READY


async def show_home(event: Event, app: App, session: AsyncSession, note: str = "", *, delete_user_message: bool = False) -> None:
    low, high = await topup.limits(app)
    cards = len(await topup.active_cards(session))
    receipts, gateway_pending = (
        await session.execute(
            select(
                func.count(Invoice.id).filter(Invoice.status == InvoiceStatus.REVIEW.value),
                func.count(Invoice.id).filter(
                    Invoice.status == InvoiceStatus.PENDING.value, Invoice.method.in_(kb.GATEWAY_METHODS)
                ),
            ).where(Invoice.kind == InvoiceKind.TOPUP.value)
        )
    ).one()
    text = texts.PAYMENTS_HOME.format(
        card=texts.ON if await app.settings.get(K.CARD_ENABLED) else texts.OFF,
        cards=cards,
        cubepay=await _gateway_status(app, K.CUBEPAY_ENABLED, bool(await app.settings.get(K.CUBEPAY_TOKEN))),
        zarinpal=await _gateway_status(app, K.ZARINPAL_ENABLED, bool(await app.settings.get(K.ZARINPAL_MERCHANT))),
        nowpayments=await _gateway_status(app, K.NOWPAYMENTS_ENABLED, await _np_configured(app)),
        min=money(low),
        max=money(high),
        ttl=int(await app.settings.get(K.INVOICE_TTL_MINUTES) or 0),
        receipts=receipts,
        gateway_pending=gateway_pending,
    )
    await render(event, app, _with_note(note, text), kb.payments_home(), delete_user_message=delete_user_message)


async def _np_configured(app: App) -> bool:
    return (
        bool(await app.settings.get(K.NOWPAYMENTS_API_KEY))
        and bool(await topup.coins(app))
        and int(await app.settings.get(K.USD_RATE) or 0) > 0
    )


@router.callback_query(AdminCB.filter(F.section == "payments"))
async def cb_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_home(call, app, session)


@router.callback_query(kb.FormCB.filter((F.action == "cancel") & ~F.value.in_(OTHER_FORMS)))
async def cb_form_cancel(call: CallbackQuery, callback_data: kb.FormCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    target = callback_data.value
    if target == "cards":
        await show_cards(call, app, session)
    elif target.startswith("card-") and target[5:].isdigit():
        await show_card(call, app, session, int(target[5:]))
    elif target == "cardm":
        await show_card_method(call, app, session)
    elif target == "presets":
        await show_presets(call, app)
    elif target == "zp":
        await show_zarinpal(call, app)
    elif target == "cp":
        await show_cubepay(call, app)
    elif target == "np":
        await show_nowpayments(call, app)
    elif target == "tgw":
        await show_tg_wallet(call, app)
    elif target == "coins":
        await show_coins(call, app)
    else:
        await show_home(call, app, session)


# =====================================================================================
# Cards
# =====================================================================================


async def show_cards(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    cards = (await session.execute(select(PaymentCard).order_by(PaymentCard.sort_order, PaymentCard.id))).scalars().all()
    if not cards:
        text = texts.CARDS_EMPTY
    else:
        text = texts.CARDS.format(total=len(cards), active=sum(1 for c in cards if c.is_active))
    await render(event, app, _with_note(note, text), kb.cards_list(cards))


async def show_card(event: Event, app: App, session: AsyncSession, card_id: int, note: str = "") -> None:
    card = await session.get(PaymentCard, card_id, populate_existing=True)
    if card is None:
        if isinstance(event, CallbackQuery):
            await _alert(event, common.NOT_FOUND)
        await show_cards(event, app, session)
        return
    paid_count, paid_sum = (
        await session.execute(
            select(func.count(Invoice.id), func.coalesce(func.sum(Invoice.amount), 0)).where(
                Invoice.card_id == card.id, Invoice.status == InvoiceStatus.PAID.value
            )
        )
    ).one()
    sheba = await get_card_sheba(session, card.id)
    text = texts.CARD_DETAILS.format(
        number=card_format(card.card_number),
        holder=esc(card.holder_name),
        bank=esc(card.bank_name or "—"),
        sheba=sheba or "تنظیم نشده",
        status=texts.ON if card.is_active else texts.OFF,
        paid_count=paid_count,
        paid_sum=money(int(paid_sum)),
        created=jdatetime_str(card.created_at, app.config.tz),
    )
    await render(event, app, _with_note(note, text), kb.card_details(card))


@router.callback_query(kb.PayAdminCB.filter(F.action == "cards"))
async def cb_cards(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_cards(call, app, session)


@router.callback_query(kb.PayAdminCB.filter(F.action == "card"))
async def cb_card(call: CallbackQuery, callback_data: kb.PayAdminCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_card(call, app, session, callback_data.id)


@router.callback_query(kb.PayAdminCB.filter(F.action == "card_shb"))
async def cb_card_sheba(call: CallbackQuery, callback_data: kb.PayAdminCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    card = await session.get(PaymentCard, callback_data.id)
    if card is None:
        await _alert(call, common.NOT_FOUND)
        await show_cards(call, app, session)
        return
    sheba = await get_card_sheba(session, card.id)
    await state.set_state(CardForm.edit_sheba)
    await state.update_data(card_id=card.id)
    text = texts.CARD_SHEBA_ASK.format(number=card_format(card.card_number), holder=esc(card.holder_name), sheba=sheba or "تنظیم نشده")
    markup = Kb().row(red(common.BTN_CANCEL, kb.PayAdminCB(action="card", id=card.id))).markup()
    await render(call, app, text, markup)


@router.message(CardForm.edit_sheba, F.text)
async def msg_card_sheba(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    card_id = int(data.get("card_id") or 0)
    card = await session.get(PaymentCard, card_id)
    if card is None:
        await state.clear()
        await show_cards(message, app, session)
        return
    raw = (message.text or "").strip()
    if raw in ("-", "حذف", "پاک"):
        await set_card_sheba(session, card.id, "")
        await state.clear()
        await show_card(message, app, session, card.id, note=texts.CARD_SHEBA_CLEARED)
        return
    sheba = clean_sheba(raw)
    if not sheba:
        markup = Kb().row(red(common.BTN_CANCEL, kb.PayAdminCB(action="card", id=card.id))).markup()
        await render(message, app, texts.CARD_SHEBA_INVALID, markup)
        return
    await set_card_sheba(session, card.id, sheba)
    await state.clear()
    await show_card(message, app, session, card.id, note=texts.CARD_SHEBA_SAVED)


@router.callback_query(kb.PayAdminCB.filter(F.action == "card_tg"))
async def cb_card_toggle(call: CallbackQuery, callback_data: kb.PayAdminCB, app: App, session: AsyncSession) -> None:
    card = (
        await session.execute(select(PaymentCard).where(PaymentCard.id == callback_data.id).with_for_update())
    ).scalar_one_or_none()
    if card is None:
        await _alert(call, common.NOT_FOUND)
        await show_cards(call, app, session)
        return
    card.is_active = not card.is_active
    await session.commit()
    await _alert(call, texts.CARD_TOGGLED_ON if card.is_active else texts.CARD_TOGGLED_OFF, show_alert=False)
    await show_card(call, app, session, card.id)


@router.callback_query(kb.PayAdminCB.filter(F.action == "card_del"))
async def cb_card_delete(call: CallbackQuery, callback_data: kb.PayAdminCB, app: App, session: AsyncSession) -> None:
    card = await session.get(PaymentCard, callback_data.id)
    if card is None:
        await _alert(call, common.NOT_FOUND)
        await show_cards(call, app, session)
        return
    text = texts.CARD_DELETE_CONFIRM.format(number=card_format(card.card_number), holder=esc(card.holder_name))
    await render(call, app, text, kb.card_delete_confirm(card))


@router.callback_query(kb.PayAdminCB.filter(F.action == "card_del_ok"))
async def cb_card_delete_ok(call: CallbackQuery, callback_data: kb.PayAdminCB, app: App, session: AsyncSession) -> None:
    card = await session.get(PaymentCard, callback_data.id)
    if card is None:  # deleted meanwhile (double click / another admin)
        await show_cards(call, app, session)
        return
    await session.delete(card)
    await session.commit()
    await show_cards(call, app, session, texts.CARD_DELETED)


# ---- add card form ----


@router.callback_query(kb.PayAdminCB.filter(F.action == "card_add"))
async def cb_card_add(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(CardForm.number)
    await render(call, app, texts.CARD_ASK_NUMBER, kb.form_cancel("cards"))


async def _ask_holder(event: Event, app: App, state: FSMContext, number: str, error: str = "") -> None:
    await state.set_state(CardForm.holder)
    await state.update_data(number=number)
    await render(event, app, _with_note(error, texts.CARD_ASK_HOLDER.format(number=card_format(number))), kb.form_cancel("cards"))


@router.message(CardForm.number, F.text, NOT_COMMAND)
@router.message(CardForm.luhn, F.text, NOT_COMMAND)
async def msg_card_number(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    number = clean_card_number(message.text or "")
    if not re.fullmatch(r"\d{16}", number):
        await state.set_state(CardForm.number)
        await render(message, app, _with_note(texts.CARD_BAD_NUMBER, texts.CARD_ASK_NUMBER), kb.form_cancel("cards"))
        return
    exists = (await session.execute(select(PaymentCard.id).where(PaymentCard.card_number == number))).first()
    if exists:
        await state.set_state(CardForm.number)
        await render(message, app, _with_note(texts.CARD_DUPLICATE, texts.CARD_ASK_NUMBER), kb.form_cancel("cards"))
        return
    if not luhn_ok(number):
        await state.set_state(CardForm.luhn)
        await state.update_data(number=number)
        await render(message, app, texts.CARD_LUHN_WARNING.format(number=card_format(number)), kb.luhn_confirm())
        return
    await _ask_holder(message, app, state, number)


@router.callback_query(CardForm.luhn, kb.FormCB.filter(F.action == "luhn_ok"))
async def cb_luhn_ok(call: CallbackQuery, app: App, state: FSMContext) -> None:
    number = (await state.get_data()).get("number")
    if not number:
        await state.clear()
        await _alert(call, texts.FORM_EXPIRED)
        return
    await _ask_holder(call, app, state, number)


def _valid_name(text: str | None, low: int, high: int) -> str | None:
    value = " ".join((text or "").split())
    return value if low <= len(value) <= high else None


async def _ask_bank(event: Event, app: App, state: FSMContext, error: str = "") -> None:
    number = (await state.get_data()).get("number", "")
    detected = texts.BANK_BINS.get(number[:6])
    await state.set_state(CardForm.bank)
    await state.update_data(detected=detected)
    hint = texts.CARD_BANK_DETECTED.format(bank=detected) if detected else ""
    await render(event, app, _with_note(error, texts.CARD_ASK_BANK.format(detected=hint)), kb.bank_step(detected))


@router.message(CardForm.holder, F.text, NOT_COMMAND)
async def msg_card_holder(message: Message, app: App, state: FSMContext) -> None:
    holder = _valid_name(message.text, 3, 64)
    if holder is None:
        number = (await state.get_data()).get("number", "")
        await render(
            message,
            app,
            _with_note(texts.CARD_BAD_HOLDER, texts.CARD_ASK_HOLDER.format(number=card_format(number))),
            kb.form_cancel("cards"),
        )
        return
    await state.update_data(holder=holder)
    await _ask_bank(message, app, state)


async def _card_confirm(event: Event, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("number") or not data.get("holder"):
        await state.clear()
        await render(event, app, texts.FORM_EXPIRED, kb.back_to_payments())
        return
    await state.set_state(CardForm.confirm)
    text = texts.CARD_CONFIRM.format(
        number=card_format(data["number"]), holder=esc(data["holder"]), bank=esc(data.get("bank") or "—")
    )
    await render(event, app, text, kb.card_confirm())


@router.message(CardForm.bank, F.text, NOT_COMMAND)
async def msg_card_bank(message: Message, app: App, state: FSMContext) -> None:
    bank = _valid_name(message.text, 2, 64)
    if bank is None:
        await _ask_bank(message, app, state, texts.CARD_BAD_BANK)
        return
    await state.update_data(bank=bank)
    await _card_confirm(message, app, state)


@router.callback_query(CardForm.bank, kb.FormCB.filter(F.action.in_({"bank_auto", "bank_skip"})))
async def cb_card_bank(call: CallbackQuery, callback_data: kb.FormCB, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    await state.update_data(bank=data.get("detected") if callback_data.action == "bank_auto" else None)
    await _card_confirm(call, app, state)


@router.callback_query(CardForm.confirm, kb.FormCB.filter(F.action == "card_save"))
async def cb_card_save(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    number, holder = data.get("number"), data.get("holder")
    if not number or not holder:
        await render(call, app, texts.FORM_EXPIRED, kb.back_to_payments())
        return
    if (await session.execute(select(PaymentCard.id).where(PaymentCard.card_number == number))).first():
        await show_cards(call, app, session, texts.CARD_DUPLICATE)
        return
    last = (await session.execute(select(func.coalesce(func.max(PaymentCard.sort_order), 0)))).scalar_one()
    session.add(PaymentCard(card_number=number, holder_name=holder, bank_name=data.get("bank"), sort_order=int(last) + 1))
    await session.commit()
    await show_cards(call, app, session, texts.CARD_SAVED)


# ---- edit holder form ----


@router.callback_query(kb.PayAdminCB.filter(F.action == "card_holder"))
async def cb_card_holder(call: CallbackQuery, callback_data: kb.PayAdminCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    card = await session.get(PaymentCard, callback_data.id)
    if card is None:
        await _alert(call, common.NOT_FOUND)
        await show_cards(call, app, session)
        return
    await state.set_state(CardForm.edit_holder)
    await state.update_data(card_id=card.id)
    text = texts.CARD_ASK_NEW_HOLDER.format(number=card_format(card.card_number), holder=esc(card.holder_name))
    await render(call, app, text, kb.form_cancel(f"card-{card.id}"))


@router.message(CardForm.edit_holder, F.text, NOT_COMMAND)
async def msg_card_new_holder(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    card_id = (await state.get_data()).get("card_id")
    card = await session.get(PaymentCard, card_id) if card_id else None
    if card is None:
        await state.clear()
        await show_cards(message, app, session, common.NOT_FOUND)
        return
    holder = _valid_name(message.text, 3, 64)
    if holder is None:
        text = texts.CARD_ASK_NEW_HOLDER.format(number=card_format(card.card_number), holder=esc(card.holder_name))
        await render(message, app, _with_note(texts.CARD_BAD_HOLDER, text), kb.form_cancel(f"card-{card.id}"))
        return
    card.holder_name = holder
    await session.commit()
    await state.clear()
    await show_card(message, app, session, card.id, texts.CARD_HOLDER_UPDATED)


# =====================================================================================
# Card-to-card method + invoice TTL
# =====================================================================================


async def show_card_method(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    enabled = bool(await app.settings.get(K.CARD_ENABLED))
    cards = len(await topup.active_cards(session))
    text = texts.CARD_METHOD.format(
        status=texts.ON if enabled else texts.OFF,
        cards=cards,
        ttl=int(await app.settings.get(K.INVOICE_TTL_MINUTES) or 0),
    )
    if not cards:
        text += texts.CARD_METHOD_NO_CARDS
    await render(event, app, _with_note(note, text), kb.card_method(enabled))


@router.callback_query(kb.PayAdminCB.filter(F.action == "cardm"))
async def cb_card_method(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_card_method(call, app, session)


@router.callback_query(kb.PayAdminCB.filter(F.action == "cardm_tg"))
async def cb_card_method_toggle(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    await app.settings.set(K.CARD_ENABLED, not bool(await app.settings.get(K.CARD_ENABLED)))
    await show_card_method(call, app, session, texts.SAVED)


@router.callback_query(kb.PayAdminCB.filter(F.action == "ttl"))
async def cb_ttl(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(PaymentSettingsForm.ttl)
    text = texts.ASK_TTL.format(
        current=int(await app.settings.get(K.INVOICE_TTL_MINUTES) or 0), min=TTL_RANGE[0], max=TTL_RANGE[1]
    )
    await render(call, app, text, kb.form_cancel("cardm"))


@router.message(PaymentSettingsForm.ttl, F.text, NOT_COMMAND)
async def msg_ttl(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    value = parse_int(message.text)
    if value is None or not TTL_RANGE[0] <= value <= TTL_RANGE[1]:
        error = common.INVALID_NUMBER if value is None else texts.TTL_OUT_OF_RANGE.format(min=TTL_RANGE[0], max=TTL_RANGE[1])
        text = texts.ASK_TTL.format(
            current=int(await app.settings.get(K.INVOICE_TTL_MINUTES) or 0), min=TTL_RANGE[0], max=TTL_RANGE[1]
        )
        await render(message, app, _with_note(error, text), kb.form_cancel("cardm"))
        return
    await app.settings.set(K.INVOICE_TTL_MINUTES, value)
    await state.clear()
    await show_card_method(message, app, session, texts.TTL_SAVED)


# =====================================================================================
# Min / max
# =====================================================================================


CRYPTO = PaymentMethod.NOWPAYMENTS.value  # scope of the crypto (NowPayments) top-up limits


def _scope_title(scope: str | None) -> str:
    return texts.LIMITS_CRYPTO_TITLE if scope == CRYPTO else ""


async def _ask_min(event: Event, app: App, error: str = "", scope: str | None = None) -> None:
    low, high = await topup.limits(app, scope)
    text = _scope_title(scope) + texts.ASK_MIN.format(min=money(low), max=money(high))
    await render(event, app, _with_note(error, text), kb.form_cancel("np" if scope == CRYPTO else "payments"))


@router.callback_query(kb.PayAdminCB.filter(F.action.in_({"limits", "np_limits"})))
async def cb_limits(call: CallbackQuery, callback_data: kb.PayAdminCB, app: App, state: FSMContext) -> None:
    await state.clear()
    scope = CRYPTO if callback_data.action == "np_limits" else None
    await state.set_state(PaymentSettingsForm.limit_min)
    await state.update_data(scope=scope)
    await _ask_min(call, app, scope=scope)


@router.message(PaymentSettingsForm.limit_min, F.text, NOT_COMMAND)
async def msg_limit_min(message: Message, app: App, state: FSMContext) -> None:
    scope = (await state.get_data()).get("scope")
    value = parse_int(message.text)
    if value is None:
        await _ask_min(message, app, common.INVALID_NUMBER, scope)
        return
    if not LIMIT_FLOOR <= value < LIMIT_CEILING:
        await _ask_min(message, app, texts.LIMIT_TOO_SMALL.format(min=money(LIMIT_FLOOR)), scope)
        return
    await state.update_data(min=value)
    await state.set_state(PaymentSettingsForm.limit_max)
    _, high = await topup.limits(app, scope)
    await render(message, app, _scope_title(scope) + texts.ASK_MAX.format(min=money(value), max=money(high)),
                 kb.form_cancel("np" if scope == CRYPTO else "payments"))


@router.message(PaymentSettingsForm.limit_max, F.text, NOT_COMMAND)
async def msg_limit_max(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    low, scope = data.get("min"), data.get("scope")
    if low is None:
        await state.clear()
        await render(message, app, texts.FORM_EXPIRED, kb.back_to_payments())
        return
    _, high = await topup.limits(app, scope)
    value = parse_int(message.text)
    error = ""
    if value is None:
        error = common.INVALID_NUMBER
    elif value <= low or value > LIMIT_CEILING:
        error = texts.MAX_NOT_ABOVE_MIN.format(min=money(low))
    if error:
        text = _scope_title(scope) + texts.ASK_MAX.format(min=money(low), max=money(high))
        await render(message, app, _with_note(error, text), kb.form_cancel("np" if scope == CRYPTO else "payments"))
        return
    await state.update_data(max=value)
    await state.set_state(PaymentSettingsForm.limit_confirm)
    await render(message, app, _scope_title(scope) + texts.LIMITS_CONFIRM.format(min=money(low), max=money(value)),
                 kb.limits_confirm())


@router.callback_query(PaymentSettingsForm.limit_confirm, kb.FormCB.filter(F.action == "limits_save"))
async def cb_limits_save(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    if data.get("min") is None or data.get("max") is None:
        await render(call, app, texts.FORM_EXPIRED, kb.back_to_payments())
        return
    if data.get("scope") == CRYPTO:
        await app.settings.set(K.CRYPTO_MIN, int(data["min"]))
        await app.settings.set(K.CRYPTO_MAX, int(data["max"]))
        await show_nowpayments(call, app, texts.LIMITS_CRYPTO_SAVED)
        return
    await app.settings.set(K.TOPUP_MIN, int(data["min"]))
    await app.settings.set(K.TOPUP_MAX, int(data["max"]))
    await show_home(call, app, session, texts.LIMITS_SAVED)


# =====================================================================================
# Presets
# =====================================================================================


async def _presets(app: App) -> list[int]:
    raw = await app.settings.get(K.TOPUP_PRESETS) or []
    return sorted({int(p) for p in raw if isinstance(p, (int, float)) and not isinstance(p, bool)})


async def show_presets(event: Event, app: App, note: str = "") -> None:
    low, high = await topup.limits(app)
    items = await _presets(app)
    lines = [
        texts.PRESET_LINE.format(amount=money(p), note="" if low <= p <= high else texts.PRESET_OUT_OF_RANGE_NOTE)
        for p in items
    ]
    text = texts.PRESETS.format(min=money(low), max=money(high), items="\n".join(lines) or texts.PRESETS_EMPTY_LINE)
    await render(event, app, _with_note(note, text), kb.presets(items))


@router.callback_query(kb.PayAdminCB.filter(F.action == "presets"))
async def cb_presets(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_presets(call, app)


@router.callback_query(kb.PayAdminCB.filter(F.action == "preset_del"))
async def cb_preset_delete(call: CallbackQuery, callback_data: kb.PayAdminCB, app: App) -> None:
    items = await _presets(app)
    if callback_data.id in items:
        items.remove(callback_data.id)
        await app.settings.set(K.TOPUP_PRESETS, items)
    await show_presets(call, app, texts.PRESET_DELETED)


@router.callback_query(kb.PayAdminCB.filter(F.action == "preset_add"))
async def cb_preset_add(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if len(await _presets(app)) >= MAX_PRESETS:
        await _alert(call, texts.PRESET_LIMIT.format(max=MAX_PRESETS))
        return
    low, high = await topup.limits(app)
    await state.set_state(PaymentSettingsForm.preset)
    await render(call, app, texts.ASK_PRESET.format(min=money(low), max=money(high)), kb.form_cancel("presets"))


@router.message(PaymentSettingsForm.preset, F.text, NOT_COMMAND)
async def msg_preset(message: Message, app: App, state: FSMContext) -> None:
    low, high = await topup.limits(app)
    items = await _presets(app)
    value = parse_int(message.text)
    error = ""
    if value is None:
        error = common.INVALID_NUMBER
    elif not low <= value <= high:
        error = texts.AMOUNT_OUT_OF_RANGE.format(min=money(low), max=money(high))
    elif value in items:
        error = texts.PRESET_DUPLICATE
    elif len(items) >= MAX_PRESETS:
        await state.clear()
        await show_presets(message, app, texts.PRESET_LIMIT.format(max=MAX_PRESETS))
        return
    if error:
        await render(message, app, _with_note(error, texts.ASK_PRESET.format(min=money(low), max=money(high))), kb.form_cancel("presets"))
        return
    await app.settings.set(K.TOPUP_PRESETS, sorted([*items, value]))  # type: ignore[list-item]
    await state.clear()
    await show_presets(message, app, texts.PRESET_ADDED.format(amount=money(value)))  # type: ignore[arg-type]


# =====================================================================================
# Zarinpal
# =====================================================================================


async def show_zarinpal(event: Event, app: App, note: str = "", *, delete_user_message: bool = False) -> None:
    enabled = bool(await app.settings.get(K.ZARINPAL_ENABLED))
    merchant = await app.settings.get(K.ZARINPAL_MERCHANT)
    sandbox = bool(await app.settings.get(K.ZARINPAL_SANDBOX))
    text = texts.ZARINPAL.format(
        status=await _gateway_status(app, K.ZARINPAL_ENABLED, bool(merchant)),
        merchant=f"<code>{esc(mask(str(merchant), 6))}</code>" if merchant else texts.NOT_SET,
        sandbox=texts.ON if sandbox else texts.OFF,
    )
    await render(event, app, _with_note(note, text), kb.zarinpal(enabled, sandbox), delete_user_message=delete_user_message)


@router.callback_query(kb.PayAdminCB.filter(F.action == "zp"))
async def cb_zarinpal(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_zarinpal(call, app)


@router.callback_query(kb.PayAdminCB.filter(F.action == "zp_tg"))
async def cb_zarinpal_toggle(call: CallbackQuery, app: App) -> None:
    enabled = bool(await app.settings.get(K.ZARINPAL_ENABLED))
    if not enabled and not await app.settings.get(K.ZARINPAL_MERCHANT):
        await _alert(call, texts.ZARINPAL_NEED_MERCHANT)
        return
    await app.settings.set(K.ZARINPAL_ENABLED, not enabled)
    await show_zarinpal(call, app, texts.SAVED)


@router.callback_query(kb.PayAdminCB.filter(F.action == "zp_sandbox"))
async def cb_zarinpal_sandbox(call: CallbackQuery, app: App) -> None:
    await app.settings.set(K.ZARINPAL_SANDBOX, not bool(await app.settings.get(K.ZARINPAL_SANDBOX)))
    await show_zarinpal(call, app, texts.SAVED)


@router.callback_query(kb.PayAdminCB.filter(F.action == "zp_merchant"))
async def cb_zarinpal_merchant(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(PaymentSettingsForm.merchant)
    await render(call, app, texts.ASK_MERCHANT, kb.form_cancel("zp"))


@router.message(PaymentSettingsForm.merchant, F.text, NOT_COMMAND)
async def msg_merchant(message: Message, app: App, state: FSMContext) -> None:
    value = (message.text or "").strip()
    if not MERCHANT_RE.fullmatch(value):
        await render(message, app, _with_note(texts.BAD_MERCHANT, texts.ASK_MERCHANT), kb.form_cancel("zp"), delete_user_message=True)
        return
    await app.settings.set(K.ZARINPAL_MERCHANT, value.lower())
    await state.clear()
    await show_zarinpal(message, app, texts.MERCHANT_SAVED, delete_user_message=True)


# =====================================================================================
# CubePay (card-to-card with automatic confirmation)
# =====================================================================================

CUBEPAY_TOKEN_RE = re.compile(r"^\S{16,256}$")


async def show_cubepay(event: Event, app: App, note: str = "", *, delete_user_message: bool = False) -> None:
    enabled = bool(await app.settings.get(K.CUBEPAY_ENABLED))
    token = await app.settings.get(K.CUBEPAY_TOKEN)
    show_card = bool(await app.settings.get(K.CUBEPAY_SHOW_CARD))
    text = texts.CUBEPAY.format(
        status=await _gateway_status(app, K.CUBEPAY_ENABLED, bool(token)),
        token=f"<code>{esc(mask(str(token), 4))}</code>" if token else texts.NOT_SET,
        show_card=texts.ON if show_card else texts.OFF,
    )
    await render(event, app, _with_note(note, text), kb.cubepay(enabled, show_card), delete_user_message=delete_user_message)


@router.callback_query(kb.PayAdminCB.filter(F.action == "cp"))
async def cb_cubepay(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_cubepay(call, app)


@router.callback_query(kb.PayAdminCB.filter(F.action == "cp_tg"))
async def cb_cubepay_toggle(call: CallbackQuery, app: App) -> None:
    enabled = bool(await app.settings.get(K.CUBEPAY_ENABLED))
    if not enabled and not await app.settings.get(K.CUBEPAY_TOKEN):
        await _alert(call, texts.CUBEPAY_NEED_TOKEN)
        return
    await app.settings.set(K.CUBEPAY_ENABLED, not enabled)
    await show_cubepay(call, app, texts.SAVED)


@router.callback_query(kb.PayAdminCB.filter(F.action == "cp_card"))
async def cb_cubepay_card(call: CallbackQuery, app: App) -> None:
    await app.settings.set(K.CUBEPAY_SHOW_CARD, not bool(await app.settings.get(K.CUBEPAY_SHOW_CARD)))
    await show_cubepay(call, app, texts.SAVED)


@router.callback_query(kb.PayAdminCB.filter(F.action == "cp_guide"))
async def cb_cubepay_guide(call: CallbackQuery, callback_data: kb.PayAdminCB, app: App) -> None:
    pages = {1: texts.CUBEPAY_GUIDE_1, 2: texts.CUBEPAY_GUIDE_2, 3: texts.CUBEPAY_GUIDE_3}
    page = callback_data.id if callback_data.id in pages else 1
    await render(call, app, pages[page], kb.cubepay_guide(page))


@router.callback_query(kb.PayAdminCB.filter(F.action == "cp_token"))
async def cb_cubepay_token(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(PaymentSettingsForm.cubepay_token)
    await render(call, app, texts.ASK_CUBEPAY_TOKEN, kb.form_cancel("cp"))


@router.message(PaymentSettingsForm.cubepay_token, F.text, NOT_COMMAND)
async def msg_cubepay_token(message: Message, app: App, state: FSMContext) -> None:
    value = (message.text or "").strip()
    if not CUBEPAY_TOKEN_RE.fullmatch(value):
        await render(message, app, _with_note(texts.BAD_CUBEPAY_TOKEN, texts.ASK_CUBEPAY_TOKEN), kb.form_cancel("cp"),
                     delete_user_message=True)
        return
    await app.settings.set(K.CUBEPAY_TOKEN, value)
    await state.clear()
    await show_cubepay(message, app, texts.CUBEPAY_TOKEN_SAVED, delete_user_message=True)


# =====================================================================================
# NowPayments
# =====================================================================================


async def show_nowpayments(event: Event, app: App, note: str = "", *, delete_user_message: bool = False) -> None:
    enabled = bool(await app.settings.get(K.NOWPAYMENTS_ENABLED))
    key = await app.settings.get(K.NOWPAYMENTS_API_KEY)
    coin_list = await topup.coins(app)
    text = texts.NOWPAYMENTS.format(
        status=await _gateway_status(app, K.NOWPAYMENTS_ENABLED, await _np_configured(app)),
        key=f"<code>{esc(mask(str(key), 4))}</code>" if key else texts.NOT_SET,
        rate=money(int(await app.settings.get(K.USD_RATE) or 0)),
        coins=esc("، ".join(kb.coin_name(c) for c in coin_list)) if coin_list else texts.NOT_SET,
        min=money((await topup.limits(app, CRYPTO))[0]), max=money((await topup.limits(app, CRYPTO))[1]),
    )
    await render(event, app, _with_note(note, text), kb.nowpayments(enabled), delete_user_message=delete_user_message)


class TgWalletForm(StatesGroup):
    address = State()
    api_key = State()


async def show_tg_wallet(event: Event, app: App, note: str = "", *, delete_user_message: bool = False) -> None:
    from app.services.payments import tg_wallet

    enabled = bool(await app.settings.get(K.TG_WALLET_ENABLED))
    address = str(await app.settings.get(K.TG_WALLET_ADDRESS) or "").strip()
    api_key = str(await app.settings.get(K.TG_WALLET_API_KEY) or "").strip()
    ton_rate_str = "—"
    with contextlib.suppress(Exception):
        p = await tg_wallet.fetch_ton_usd_price(app)
        ton_rate_str = f"${p:.3f}"
    text = (
        f"💎 <b>تنظیمات ولت تلگرام (Gram)</b>\n\n"
        f"• وضعیت: <b>{'فعال ✅' if enabled else 'خاموش ⏸'}</b>\n"
        f"• آدرس ولت (ادمین/سازنده): <code>{esc(address) if address else 'تنظیم نشده'}</code>\n"
        f"• کلید API (اختیاری TonCenter): <code>{'تنظیم شده ✅' if api_key else 'حالت عمومی'}</code>\n"
        f"• نرخ لحظه‌ای Gram: <b>{ton_rate_str}</b>\n\n"
        "<i>وقتی فعال و آدرس ثبت باشد، کاربران می‌توانند مبلغ محصولات یا شارژ کیف پول را با نرخ لحظه‌ای Gram مستقیماً به ولت شما واریز کنند و ربات تراکنش را آنی تایید می‌کند. در صورت خاموش بودن، این گزینه به کاربران نمایش داده نمی‌شود.</i>"
    )
    markup = (
        Kb()
        .row(
            kb.toggle(enabled, "✅ فعال‌سازی ولت", "⏸ غیرفعال‌سازی ولت", kb.PayAdminCB(action="tgw_tg")),
            blue("💳 ثبت آدرس ولت TON", kb.PayAdminCB(action="tgw_addr")),
        )
        .row(blue("🔑 کلید API (اختیاری)", kb.PayAdminCB(action="tgw_key")))
        .row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments")))
        .markup()
    )
    await render(event, app, _with_note(note, text), markup, delete_user_message=delete_user_message)


@router.callback_query(kb.PayAdminCB.filter(F.action == "tgw"))
async def cb_tg_wallet(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_tg_wallet(call, app)


@router.callback_query(kb.PayAdminCB.filter(F.action == "tgw_tg"))
async def cb_tg_wallet_toggle(call: CallbackQuery, app: App) -> None:
    from app.services.payments import tg_wallet

    cur = bool(await app.settings.get(K.TG_WALLET_ENABLED))
    if not cur and not tg_wallet.is_valid_ton_address(str(await app.settings.get(K.TG_WALLET_ADDRESS) or "")):
        await _alert(call, "❗️ ابتدا آدرس معتبر ولت TON خود را ثبت کنید.")
        return
    await app.settings.set(K.TG_WALLET_ENABLED, not cur)
    await show_tg_wallet(call, app, texts.SAVED)


@router.callback_query(kb.PayAdminCB.filter(F.action == "tgw_addr"))
async def cb_tg_wallet_addr(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(TgWalletForm.address)
    await render(
        call,
        app,
        "💎 <b>ثبت آدرس ولت تلگرام (Gram)</b>\n\n"
        "آدرس TON ولت خود را ارسال کنید (شروع با <code>UQ...</code> یا <code>EQ...</code>):",
        kb.form_cancel("tgw"),
    )


@router.message(TgWalletForm.address, F.text, NOT_COMMAND)
async def msg_tg_wallet_addr(message: Message, app: App, state: FSMContext) -> None:
    from app.services.payments import tg_wallet

    addr = tg_wallet.normalize_ton_address(message.text)
    if not tg_wallet.is_valid_ton_address(addr):
        await render(
            message,
            app,
            "❗️ فرمت آدرس TON معتبر نیست (باید با UQ یا EQ شروع شود و ۴۸ کاراکتر باشد). دوباره ارسال کنید:",
            kb.form_cancel("tgw"),
        )
        return
    await state.clear()
    await app.settings.set(K.TG_WALLET_ADDRESS, addr)
    await app.settings.set(K.TG_WALLET_ENABLED, True)
    await show_tg_wallet(message, app, "✅ آدرس ولت TON ذخیره و فعال شد.")


@router.callback_query(kb.PayAdminCB.filter(F.action == "tgw_key"))
async def cb_tg_wallet_key(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(TgWalletForm.api_key)
    await render(
        call,
        app,
        "🔑 کلید API سرویس TonCenter را ارسال کنید (برای افزایش سرعت و سقف استعلام) یا برای حذف <code>-</code> بفرستید:",
        kb.form_cancel("tgw"),
    )


@router.message(TgWalletForm.api_key, F.text, NOT_COMMAND)
async def msg_tg_wallet_key(message: Message, app: App, state: FSMContext) -> None:
    key = (message.text or "").strip()
    await state.clear()
    await app.settings.set(K.TG_WALLET_API_KEY, "" if key == "-" else key)
    await show_tg_wallet(message, app, "✅ کلید API ذخیره شد.", delete_user_message=True)


@router.callback_query(kb.PayAdminCB.filter(F.action == "np"))
async def cb_nowpayments(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_nowpayments(call, app)


@router.callback_query(kb.PayAdminCB.filter(F.action == "np_tg"))
async def cb_nowpayments_toggle(call: CallbackQuery, app: App) -> None:
    enabled = bool(await app.settings.get(K.NOWPAYMENTS_ENABLED))
    if not enabled:
        if not await app.settings.get(K.NOWPAYMENTS_API_KEY):
            await _alert(call, texts.NOWPAYMENTS_NEED_KEY)
            return
        if not await topup.coins(app):
            await _alert(call, texts.NOWPAYMENTS_NEED_COINS)
            return
    await app.settings.set(K.NOWPAYMENTS_ENABLED, not enabled)
    await show_nowpayments(call, app, texts.SAVED)


@router.callback_query(kb.PayAdminCB.filter(F.action == "np_key"))
async def cb_np_key(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(PaymentSettingsForm.api_key)
    await render(call, app, texts.ASK_API_KEY, kb.form_cancel("np"))


@router.message(PaymentSettingsForm.api_key, F.text, NOT_COMMAND)
async def msg_np_key(message: Message, app: App, state: FSMContext) -> None:
    value = (message.text or "").strip()
    if not API_KEY_RE.fullmatch(value):
        await render(message, app, _with_note(texts.BAD_API_KEY, texts.ASK_API_KEY), kb.form_cancel("np"), delete_user_message=True)
        return
    # Check the key with NowPayments before saving it (a wrong key = every crypto invoice fails later).
    try:
        await NowPaymentsClient(app.http, value).check_api_key()
        note = texts.API_KEY_SAVED + "\n" + texts.API_KEY_VERIFIED
    except NowPaymentsError as exc:
        if exc.code == "network" or (exc.status or 0) >= 500:
            note = texts.API_KEY_SAVED + "\n" + texts.API_KEY_UNVERIFIED
        else:
            error = texts.API_KEY_REJECTED.format(code=esc(exc.code or "?"), message=esc((exc.message or "")[:200]))
            await render(message, app, _with_note(error, texts.ASK_API_KEY), kb.form_cancel("np"), delete_user_message=True)
            return
    await app.settings.set(K.NOWPAYMENTS_API_KEY, value)
    await state.clear()
    await show_nowpayments(message, app, note, delete_user_message=True)


@router.callback_query(kb.PayAdminCB.filter(F.action == "np_rate"))
async def cb_np_rate(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(PaymentSettingsForm.usd_rate)
    rate = int(await app.settings.get(K.USD_RATE) or 0)
    await render(call, app, texts.ASK_USD_RATE.format(rate=money(rate)), kb.form_cancel("np"))


@router.message(PaymentSettingsForm.usd_rate, F.text, NOT_COMMAND)
async def msg_np_rate(message: Message, app: App, state: FSMContext) -> None:
    value = parse_int(message.text)
    if value is None or not USD_RATE_RANGE[0] <= value <= USD_RATE_RANGE[1]:
        error = (
            common.INVALID_NUMBER
            if value is None
            else texts.USD_RATE_RANGE.format(min=money(USD_RATE_RANGE[0]), max=money(USD_RATE_RANGE[1]))
        )
        rate = int(await app.settings.get(K.USD_RATE) or 0)
        await render(message, app, _with_note(error, texts.ASK_USD_RATE.format(rate=money(rate))), kb.form_cancel("np"))
        return
    await rates.set_manual(app, value)  # a typed rate switches the live rate off (see «نرخ دلار»)
    await state.clear()
    await show_nowpayments(message, app, texts.USD_RATE_SAVED)


async def show_coins(event: Event, app: App, note: str = "") -> None:
    coin_list = await topup.coins(app)
    lines = [f"• {esc(kb.coin_name(c))} — <code>{esc(c)}</code>" for c in coin_list]
    text = texts.COINS.format(items="\n".join(lines) or texts.COINS_EMPTY_LINE)
    await render(event, app, _with_note(note, text), kb.coins_admin(coin_list))


@router.callback_query(kb.PayAdminCB.filter(F.action == "coins"))
async def cb_coins(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_coins(call, app)


@router.callback_query(kb.CoinAdminCB.filter(F.action == "del"))
async def cb_coin_delete(call: CallbackQuery, callback_data: kb.CoinAdminCB, app: App) -> None:
    coin_list = await topup.coins(app)
    if callback_data.coin in coin_list:
        coin_list.remove(callback_data.coin)
        await app.settings.set(K.NOWPAYMENTS_CURRENCIES, coin_list)
    await show_coins(call, app, texts.COIN_DELETED)


@router.callback_query(kb.PayAdminCB.filter(F.action == "coin_add"))
async def cb_coin_add(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(PaymentSettingsForm.coin)
    await render(call, app, texts.ASK_COIN, kb.form_cancel("coins"))


@router.message(PaymentSettingsForm.coin, F.text, NOT_COMMAND)
async def msg_coin(message: Message, app: App, state: FSMContext) -> None:
    value = (message.text or "").strip().lower()
    coin_list = await topup.coins(app)
    error = ""
    if not COIN_RE.fullmatch(value):
        error = texts.BAD_COIN
    elif value in coin_list:
        error = texts.COIN_DUPLICATE
    if error:
        await render(message, app, _with_note(error, texts.ASK_COIN), kb.form_cancel("coins"))
        return
    await app.settings.set(K.NOWPAYMENTS_CURRENCIES, [*coin_list, value])
    await state.clear()
    await show_coins(message, app, texts.COIN_ADDED.format(name=esc(kb.coin_name(value))))


# =====================================================================================
# Receipts waiting for review + invoice details
# =====================================================================================


async def show_receipts(event: Event, app: App, session: AsyncSession, page: int = 0) -> None:
    page = max(0, page)
    base = select(Invoice, User.full_name).join(User, User.id == Invoice.user_id).where(
        Invoice.kind == InvoiceKind.TOPUP.value, Invoice.status == InvoiceStatus.REVIEW.value
    )
    total = (
        await session.execute(
            select(func.count()).select_from(Invoice).where(
                Invoice.kind == InvoiceKind.TOPUP.value, Invoice.status == InvoiceStatus.REVIEW.value
            )
        )
    ).scalar_one()
    rows = (await session.execute(base.order_by(Invoice.id).offset(page * RECEIPTS_PAGE).limit(RECEIPTS_PAGE + 1))).all()
    if not total:
        await render(event, app, texts.RECEIPTS_EMPTY, kb.back_to_payments())
        return
    items = [(invoice, name or str(invoice.user_id)) for invoice, name in rows[:RECEIPTS_PAGE]]
    await render(event, app, texts.RECEIPTS.format(count=total), kb.receipts_list(items, page, len(rows) > RECEIPTS_PAGE))


@router.callback_query(kb.PayAdminCB.filter(F.action == "receipts"))
async def cb_receipts(call: CallbackQuery, callback_data: kb.PayAdminCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_receipts(call, app, session, callback_data.id)


async def show_gateway_pending(event: Event, app: App, session: AsyncSession, page: int = 0) -> None:
    page = max(0, page)
    cond = (
        Invoice.kind == InvoiceKind.TOPUP.value,
        Invoice.status == InvoiceStatus.PENDING.value,
        Invoice.method.in_(topup.GATEWAY_METHODS),
    )
    total = (await session.execute(select(func.count()).select_from(Invoice).where(*cond))).scalar_one()
    if not total:
        await render(event, app, texts.GATEWAY_PENDING_EMPTY, kb.back_to_payments())
        return
    base = select(Invoice, User.full_name).join(User, User.id == Invoice.user_id).where(*cond)
    rows = (await session.execute(base.order_by(Invoice.id.desc()).offset(page * RECEIPTS_PAGE).limit(RECEIPTS_PAGE + 1))).all()
    items = [(invoice, name or str(invoice.user_id)) for invoice, name in rows[:RECEIPTS_PAGE]]
    await render(event, app, texts.GATEWAY_PENDING.format(count=total),
                kb.gateway_pending_list(items, page, len(rows) > RECEIPTS_PAGE))


@router.callback_query(kb.PayAdminCB.filter(F.action == "gpend"))
async def cb_gateway_pending(call: CallbackQuery, callback_data: kb.PayAdminCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_gateway_pending(call, app, session, callback_data.id)


async def admin_invoice_text(app: App, session: AsyncSession, invoice: Invoice) -> str:
    tz = app.config.tz
    user = await session.get(User, invoice.user_id)
    data = invoice.gateway_data or {}
    extra = ""
    if invoice.original_amount is not None and invoice.original_amount != invoice.amount:
        extra += texts.ADM_ORIGINAL.format(value=money(invoice.original_amount))
    if invoice.discount_code_id:
        code = await session.get(DiscountCode, invoice.discount_code_id)
        extra += texts.ADM_DISCOUNT.format(value=esc(code.code if code else invoice.discount_code_id))
    if invoice.product_id:
        extra += texts.ADM_PRODUCT.format(value=invoice.product_id)
    if invoice.service_id:
        extra += texts.ADM_SERVICE.format(value=invoice.service_id)
    if invoice.card_id:
        card = await session.get(PaymentCard, invoice.card_id)
        if card is not None:
            extra += texts.ADM_CARD.format(value=card_format(card.card_number)) + f" ({esc(card.holder_name)})"
    if invoice.gateway_ref:
        extra += texts.ADM_GATEWAY_REF.format(value=esc(invoice.gateway_ref))
    if data.get("ref_id"):
        extra += texts.ADM_REF_ID.format(value=esc(data["ref_id"]))
    if invoice.method == PaymentMethod.NOWPAYMENTS and data.get("coin"):
        extra += texts.DETAIL_COIN.format(value=esc(kb.coin_name(str(data["coin"]))))
    if data.get("purpose"):
        extra += "\n" + texts.DETAIL_PURPOSE.format(value=esc(str(data["purpose"]))).rstrip("\n")
    if data.get("user_note"):
        extra += "\n" + texts.DETAIL_USER_NOTE.format(value=esc(fit(str(data["user_note"]), 300))).rstrip("\n")
    if invoice.description:
        extra += texts.ADM_DESCRIPTION.format(value=esc(fit(invoice.description, 120)))
    if invoice.admin_note:
        extra += texts.ADM_NOTE.format(value=esc(fit(invoice.admin_note, 300)))
    if invoice.reviewed_by:
        extra += texts.ADM_REVIEWED_BY.format(value=esc(await topup.reviewer_name(session, invoice.reviewed_by)))
    dates = ""
    if invoice.paid_at:
        dates += texts.ADM_PAID_AT.format(value=jdatetime_str(invoice.paid_at, tz))
    if invoice.status == InvoiceStatus.PENDING and invoice.expires_at:
        dates += texts.ADM_EXPIRES_AT.format(value=jdatetime_str(invoice.expires_at, tz))
    return texts.ADMIN_INVOICE.format(
        code=invoice.code,
        name=esc(user.full_name if user and user.full_name else invoice.user_id),
        mention=esc(topup.mention(user)),
        user_id=invoice.user_id,
        kind=texts.INVOICE_KIND_NAMES.get(invoice.kind, invoice.kind),
        method=texts.METHOD_NAMES.get(invoice.method, invoice.method),
        status=texts.INVOICE_STATUS.get(invoice.status, invoice.status),
        amount=money(invoice.amount),
        extra=extra,
        created=jdatetime_str(invoice.created_at, tz),
        dates=dates,
    )


async def show_admin_invoice(
    event: Event,
    app: App,
    session: AsyncSession,
    invoice: Invoice,
    src: str,
    note: str = "",
    *,
    with_photo: bool | None = None,
) -> None:
    """The full invoice card. Receipt photos are shown inline for the review screens (receipts list,
    TXN search); the data browser shows a text card with a "receipt" button instead."""
    text = _with_note(note, await admin_invoice_text(app, session, invoice))
    receipt_type = (invoice.gateway_data or {}).get("receipt_type")
    has_photo = bool(invoice.receipt_file_id) and receipt_type != "document"
    if with_photo is None:
        with_photo = kb.BrowseCtx.from_src(src) is None
    photo = invoice.receipt_file_id if with_photo and has_photo else None
    markup = kb.admin_invoice(
        invoice,
        src,
        has_document=bool(invoice.receipt_file_id) and receipt_type == "document",
        photo_button=has_photo and photo is None,
    )
    await render(event, app, text, markup, photo=photo)


@router.callback_query(kb.ReceiptCB.filter(F.action == "photo"))
async def cb_receipt_photo(call: CallbackQuery, callback_data: kb.ReceiptCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    invoice = await session.get(Invoice, callback_data.id, populate_existing=True)
    if invoice is None or not invoice.receipt_file_id:
        await _alert(call, texts.INVOICE_NOT_FOUND)
        return
    await show_admin_invoice(call, app, session, invoice, callback_data.src, with_photo=True)


@router.callback_query(kb.ReceiptCB.filter(F.action == "view"))
async def cb_receipt_view(call: CallbackQuery, callback_data: kb.ReceiptCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    invoice = await session.get(Invoice, callback_data.id, populate_existing=True)
    if invoice is None:
        await _alert(call, texts.INVOICE_NOT_FOUND)
        return
    await show_admin_invoice(call, app, session, invoice, callback_data.src)


@router.callback_query(kb.ReceiptCB.filter(F.action == "file"))
async def cb_receipt_file(call: CallbackQuery, callback_data: kb.ReceiptCB, session: AsyncSession, bot: Bot) -> None:
    invoice = await session.get(Invoice, callback_data.id)
    if invoice is None or not invoice.receipt_file_id or call.message is None:
        await _alert(call, texts.INVOICE_NOT_FOUND)
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()
    with contextlib.suppress(TelegramAPIError):
        await bot.send_document(call.message.chat.id, invoice.receipt_file_id, caption=f"🧾 <code>{invoice.code}</code>")


async def _already_handled(call: CallbackQuery, app: App, session: AsyncSession, bot: Bot, invoice: Invoice, src: str) -> None:
    by = ""
    if invoice.reviewed_by:
        by = texts.ALREADY_HANDLED_BY.format(admin=await topup.reviewer_name(session, invoice.reviewed_by))
    status = texts.INVOICE_STATUS.get(invoice.status, invoice.status)
    await _alert(call, texts.ALREADY_HANDLED.format(status=status, by=by))
    if src == "n":
        await _refresh_notification(app, bot, session, invoice, call.message.chat.id if call.message else None, call.message.message_id if call.message else None)
    else:
        await show_admin_invoice(call, app, session, invoice, src)


async def _refresh_notification(
    app: App, bot: Bot, session: AsyncSession, invoice: Invoice, chat_id: int | None, message_id: int | None, admin_name: str | None = None
) -> None:
    """Show the review result on all admin notifications (and on the clicked one if it is not listed)."""
    await topup.update_receipt_messages(app, bot, session, invoice, admin_name)
    listed = {(int(c), int(m)) for c, m in (invoice.gateway_data or {}).get("notify", [])}
    if chat_id is not None and message_id is not None and (chat_id, message_id) not in listed:
        caption = await topup.receipt_caption(app, session, invoice, await topup.result_line(app, session, invoice, admin_name))
        with contextlib.suppress(TelegramAPIError):
            await bot.edit_message_caption(chat_id=chat_id, message_id=message_id, caption=caption, reply_markup=None)


@router.callback_query(kb.ReceiptCB.filter(F.action == "approve"))
async def cb_approve(call: CallbackQuery, callback_data: kb.ReceiptCB, app: App, session: AsyncSession, bot: Bot, state: FSMContext) -> None:
    await state.clear()
    invoice, handled = await topup.review_receipt(session, callback_data.id, admin_id=call.from_user.id, approve=True)
    if invoice is None:
        await _alert(call, texts.INVOICE_NOT_FOUND)
        return
    if not handled:
        await session.rollback()
        invoice = await session.get(Invoice, callback_data.id, populate_existing=True)
        await _already_handled(call, app, session, bot, invoice, callback_data.src)  # type: ignore[arg-type]
        return
    await session.commit()
    admin_name = topup.admin_display(call.from_user)
    await topup.tell_user_reviewed(bot, session, invoice)
    await _finish_review(call, app, session, bot, invoice, callback_data.src, admin_name, texts.APPROVED_ALERT)


async def _finish_review(
    event: Event, app: App, session: AsyncSession, bot: Bot, invoice: Invoice, src: str, admin_name: str, note: str,
    chat_id: int | None = None, message_id: int | None = None,
) -> None:
    if src == "n":
        if isinstance(event, CallbackQuery) and event.message is not None:
            chat_id, message_id = event.message.chat.id, event.message.message_id
            await _alert(event, note, show_alert=False)
        await _refresh_notification(app, bot, session, invoice, chat_id, message_id, admin_name)
    else:
        await topup.update_receipt_messages(app, bot, session, invoice, admin_name)
        await show_admin_invoice(event, app, session, invoice, src, note)


# ---- reject: ask the reason ----


@router.callback_query(kb.ReceiptCB.filter(F.action == "reject"))
async def cb_reject(call: CallbackQuery, callback_data: kb.ReceiptCB, app: App, session: AsyncSession, bot: Bot, state: FSMContext) -> None:
    invoice = await session.get(Invoice, callback_data.id, populate_existing=True)
    if invoice is None or invoice.kind != InvoiceKind.TOPUP:
        await _alert(call, texts.INVOICE_NOT_FOUND)
        return
    gateway_pending = invoice.status == InvoiceStatus.PENDING and invoice.method in topup.GATEWAY_METHODS
    if invoice.status != InvoiceStatus.REVIEW and not gateway_pending:
        await _already_handled(call, app, session, bot, invoice, callback_data.src)
        return
    message = call.message
    await state.set_state(InvoiceAdminForm.reject_reason)
    await state.update_data(
        invoice_id=invoice.id,
        src=callback_data.src,
        chat_id=message.chat.id if message else None,
        message_id=message.message_id if message else None,
    )
    if callback_data.src == "n" and isinstance(message, Message):
        await _ask_reason_on_notification(app, session, bot, invoice, message.chat.id, message.message_id)
        with contextlib.suppress(TelegramBadRequest):
            await call.answer()
        return
    text = texts.ASK_REJECT_REASON.format(code=invoice.code, amount=money(invoice.amount))
    await render(call, app, text, kb.reject_reason(invoice.id, callback_data.src))


async def _ask_reason_on_notification(
    app: App, session: AsyncSession, bot: Bot, invoice: Invoice, chat_id: int, message_id: int, error: str = ""
) -> None:
    extra = (f"\n\n{error}" if error else "") + texts.ADMIN_RECEIPT_ASK_REASON
    caption = await topup.receipt_caption(app, session, invoice, extra)
    with contextlib.suppress(TelegramAPIError):
        await bot.edit_message_caption(
            chat_id=chat_id, message_id=message_id, caption=caption, reply_markup=kb.reject_reason(invoice.id, "n")
        )


async def _reask_reason(message: Message, app: App, session: AsyncSession, bot: Bot, state: FSMContext, error: str) -> None:
    data = await state.get_data()
    invoice = await session.get(Invoice, data.get("invoice_id") or 0)
    if invoice is None:
        await state.clear()
        return
    if data.get("src") == "n":
        with contextlib.suppress(TelegramAPIError):
            await message.delete()
        if data.get("chat_id") is not None and data.get("message_id") is not None:
            await _ask_reason_on_notification(app, session, bot, invoice, int(data["chat_id"]), int(data["message_id"]), error)
        return
    text = _with_note(error, texts.ASK_REJECT_REASON.format(code=invoice.code, amount=money(invoice.amount)))
    await render(message, app, text, kb.reject_reason(invoice.id, str(data.get("src") or "r")))


async def _reject(
    event: Event, app: App, session: AsyncSession, bot: Bot, state: FSMContext, admin: TgUser, reason: str | None
) -> None:
    data = await state.get_data()
    await state.clear()
    invoice_id, src = data.get("invoice_id"), str(data.get("src") or "r")
    chat_id, message_id = data.get("chat_id"), data.get("message_id")
    if isinstance(event, Message) and src == "n":
        with contextlib.suppress(TelegramAPIError):
            await event.delete()
    if invoice_id is None:
        if isinstance(event, CallbackQuery):
            await _alert(event, texts.FORM_EXPIRED)
        return
    invoice, handled = await topup.review_receipt(session, int(invoice_id), admin_id=admin.id, approve=False, reason=reason)
    if invoice is None:
        if isinstance(event, CallbackQuery):
            await _alert(event, texts.INVOICE_NOT_FOUND)
        return
    admin_name = topup.admin_display(admin)
    if not handled:
        await session.rollback()
        invoice = await session.get(Invoice, int(invoice_id), populate_existing=True)
        assert invoice is not None
        if isinstance(event, CallbackQuery):
            by = texts.ALREADY_HANDLED_BY.format(admin=await topup.reviewer_name(session, invoice.reviewed_by)) if invoice.reviewed_by else ""
            await _alert(event, texts.ALREADY_HANDLED.format(status=texts.INVOICE_STATUS.get(invoice.status, invoice.status), by=by))
        if src == "n":
            await _refresh_notification(app, bot, session, invoice, chat_id, message_id)
        else:
            await show_admin_invoice(event, app, session, invoice, src)
        return
    await session.commit()
    await topup.tell_user_reviewed(bot, session, invoice)
    await _finish_review(event, app, session, bot, invoice, src, admin_name, texts.REJECTED_ALERT, chat_id, message_id)


@router.message(InvoiceAdminForm.reject_reason, F.text, NOT_COMMAND)
async def msg_reject_reason(message: Message, app: App, session: AsyncSession, bot: Bot, state: FSMContext) -> None:
    reason = (message.text or "").strip()
    if not reason:
        await _reask_reason(message, app, session, bot, state, common.SEND_TEXT)
        return
    if len(reason) > REASON_MAX:
        await _reask_reason(message, app, session, bot, state, texts.REASON_TOO_LONG.format(max=REASON_MAX))
        return
    await _reject(message, app, session, bot, state, message.from_user, reason)  # type: ignore[arg-type]


@router.message(InvoiceAdminForm.reject_reason, NOT_COMMAND)
async def msg_reject_reason_wrong(message: Message, app: App, session: AsyncSession, bot: Bot, state: FSMContext) -> None:
    await _reask_reason(message, app, session, bot, state, common.SEND_TEXT)


@router.callback_query(kb.ReceiptCB.filter(F.action == "noreason"))
async def cb_no_reason(call: CallbackQuery, callback_data: kb.ReceiptCB, app: App, session: AsyncSession, bot: Bot, state: FSMContext) -> None:
    data = await state.get_data()
    if await state.get_state() != InvoiceAdminForm.reject_reason.state or data.get("invoice_id") != callback_data.id:
        # The form was lost (e.g. restart): start over from the invoice itself.
        await state.set_state(InvoiceAdminForm.reject_reason)
        await state.update_data(
            invoice_id=callback_data.id,
            src=callback_data.src,
            chat_id=call.message.chat.id if call.message else None,
            message_id=call.message.message_id if call.message else None,
        )
    await _reject(call, app, session, bot, state, call.from_user, None)


@router.callback_query(kb.ReceiptCB.filter(F.action == "rcancel"))
async def cb_reject_cancel(call: CallbackQuery, callback_data: kb.ReceiptCB, app: App, session: AsyncSession, bot: Bot, state: FSMContext) -> None:
    await state.clear()
    invoice = await session.get(Invoice, callback_data.id, populate_existing=True)
    if invoice is None:
        await _alert(call, texts.INVOICE_NOT_FOUND)
        return
    if callback_data.src == "n" and isinstance(call.message, Message):
        if invoice.status == InvoiceStatus.REVIEW:
            caption = await topup.receipt_caption(app, session, invoice)
            with contextlib.suppress(TelegramAPIError):
                await call.message.edit_caption(caption=caption, reply_markup=kb.receipt_notification(invoice.id))
        else:
            await _refresh_notification(app, bot, session, invoice, call.message.chat.id, call.message.message_id)
        with contextlib.suppress(TelegramBadRequest):
            await call.answer(common.CANCELLED)
        return
    await show_admin_invoice(call, app, session, invoice, callback_data.src)


# =====================================================================================
# Invoice search
# =====================================================================================


@router.callback_query(kb.PayAdminCB.filter(F.action == "search"))
async def cb_search(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(InvoiceAdminForm.search)
    await render(call, app, texts.ASK_TXN, kb.form_cancel("payments"))


@router.message(InvoiceAdminForm.search, F.text, NOT_COMMAND)
async def msg_search(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    code = normalize_txn(to_en_digits(message.text or ""))
    if code is None:
        await render(message, app, _with_note(texts.BAD_TXN, texts.ASK_TXN), kb.form_cancel("payments"))
        return
    invoice = await wallet_service.find_invoice(session, code)
    if invoice is None:
        await render(message, app, _with_note(texts.TXN_NOT_FOUND.format(code=code), texts.ASK_TXN), kb.form_cancel("payments"))
        return
    await state.clear()
    await show_admin_invoice(message, app, session, invoice, "s")


# =====================================================================================
# Data browser (AdminListCB): all invoices, one invoice, wallet ledger
# =====================================================================================


async def _user_line(session: AsyncSession, user_id: int) -> str:
    if not user_id:
        return ""
    user = await session.get(User, user_id)
    return texts.LIST_USER_LINE.format(name=esc(user.full_name if user and user.full_name else "—"), user_id=user_id)


def _pages(count: int) -> int:
    return max(1, math.ceil(count / BROWSER_PAGE))


async def show_invoices_browser(event: Event, app: App, session: AsyncSession, ctx: kb.BrowseCtx) -> None:
    conditions = []
    if ctx.status:
        conditions.append(Invoice.status == ctx.status)
    if ctx.kind:
        conditions.append(Invoice.kind == ctx.kind)
    if ctx.user_id:
        conditions.append(Invoice.user_id == ctx.user_id)
    count, total = (
        await session.execute(select(func.count(Invoice.id), func.coalesce(func.sum(Invoice.amount), 0)).where(*conditions))
    ).one()
    pages = _pages(count)
    ctx = ctx.with_(page=min(ctx.page, pages - 1))
    rows = (
        await session.execute(
            select(Invoice, User.full_name)
            .outerjoin(User, User.id == Invoice.user_id)
            .where(*conditions)
            .order_by(Invoice.id.desc())
            .offset(ctx.page * BROWSER_PAGE)
            .limit(BROWSER_PAGE)
        )
    ).all()
    tz = app.config.tz
    lines = [
        texts.INVOICE_LINE.format(
            n=ctx.page * BROWSER_PAGE + index + 1,
            code=invoice.code,
            kind=texts.INVOICE_KIND_NAMES.get(invoice.kind, esc(invoice.kind)),
            method=texts.METHOD_NAMES.get(invoice.method, esc(invoice.method)),
            status=texts.INVOICE_STATUS.get(invoice.status, esc(invoice.status)),
            amount=money(invoice.amount),
            date=to_jalali(invoice.created_at, tz).strftime("%Y/%m/%d %H:%M"),
            user=esc(fit(name or str(invoice.user_id), 24)),
        )
        for index, (invoice, name) in enumerate(rows)
    ]
    status_names = dict(kb.STATUS_FILTERS)
    kind_names = dict(kb.KIND_FILTERS)
    text = texts.ALL_INVOICES.format(
        user_line=await _user_line(session, ctx.user_id),
        status=status_names.get(ctx.status) if ctx.status else texts.FILTER_ALL,
        kind=kind_names.get(ctx.kind) if ctx.kind else texts.FILTER_ALL,
        count=count,
        total=money(int(total)),
        page=ctx.page + 1,
        pages=pages,
        lines="\n".join(lines) or texts.ALL_INVOICES_EMPTY_LINE,
    )
    await render(event, app, text, kb.invoices_browser([invoice for invoice, _ in rows], ctx, pages))


@router.callback_query(AdminListCB.filter(F.what == "invoices"))
async def cb_all_invoices(call: CallbackQuery, callback_data: AdminListCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    ctx = kb.BrowseCtx.invoices(callback_data.f, callback_data.id, callback_data.page)
    await show_invoices_browser(call, app, session, ctx)


@router.callback_query(AdminListCB.filter(F.what == "invoice"))
async def cb_invoice_card(call: CallbackQuery, callback_data: AdminListCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    invoice = await session.get(Invoice, callback_data.id, populate_existing=True)
    if invoice is None:
        await _alert(call, texts.INVOICE_NOT_FOUND)
        return
    ctx = kb.BrowseCtx.parse(callback_data.f, callback_data.page)
    await show_admin_invoice(call, app, session, invoice, ctx.src())


async def show_ledger(event: Event, app: App, session: AsyncSession, ctx: kb.BrowseCtx) -> None:
    base = [WalletTransaction.user_id == ctx.user_id] if ctx.user_id else []
    conditions = list(base)
    if ctx.direction == "in":
        conditions.append(WalletTransaction.amount > 0)
    elif ctx.direction == "out":
        conditions.append(WalletTransaction.amount < 0)
    credit, credit_count, debit, debit_count = (
        await session.execute(
            select(
                func.coalesce(func.sum(WalletTransaction.amount).filter(WalletTransaction.amount > 0), 0),
                func.count(WalletTransaction.id).filter(WalletTransaction.amount > 0),
                func.coalesce(func.sum(WalletTransaction.amount).filter(WalletTransaction.amount < 0), 0),
                func.count(WalletTransaction.id).filter(WalletTransaction.amount < 0),
            ).where(*base)
        )
    ).one()
    count = (await session.execute(select(func.count(WalletTransaction.id)).where(*conditions))).scalar_one()
    pages = _pages(count)
    ctx = ctx.with_(page=min(ctx.page, pages - 1))
    rows = (
        await session.execute(
            select(WalletTransaction, Invoice.code, User.full_name)
            .outerjoin(Invoice, Invoice.id == WalletTransaction.invoice_id)
            .outerjoin(User, User.id == WalletTransaction.user_id)
            .where(*conditions)
            .order_by(WalletTransaction.id.desc())
            .offset(ctx.page * BROWSER_PAGE)
            .limit(BROWSER_PAGE)
        )
    ).all()
    tz = app.config.tz
    lines = [
        texts.LEDGER_LINE.format(
            n=ctx.page * BROWSER_PAGE + index + 1,
            amount=f"{tx.amount:+,} تومان",
            reason=texts.LEDGER_REASONS.get(tx.reason, esc(tx.reason)),
            balance=money(tx.balance_after),
            date=to_jalali(tx.created_at, tz).strftime("%Y/%m/%d %H:%M"),
            txn=texts.LEDGER_TXN.format(code=code) if code else "",
            user=esc(fit(name or str(tx.user_id), 24)),
        )
        for index, (tx, code, name) in enumerate(rows)
    ]
    text = texts.LEDGER.format(
        user_line=await _user_line(session, ctx.user_id),
        filter=texts.LEDGER_FILTERS.get(ctx.direction, texts.FILTER_ALL),
        credit=money(int(credit)),
        credit_count=credit_count,
        debit=money(abs(int(debit))),
        debit_count=debit_count,
        page=ctx.page + 1,
        pages=pages,
        lines="\n".join(lines) or texts.LEDGER_EMPTY_LINE,
    )
    await render(event, app, text, kb.ledger_browser([(tx, code) for tx, code, _ in rows], ctx, pages))


@router.callback_query(AdminListCB.filter(F.what == "tx"))
async def cb_ledger(call: CallbackQuery, callback_data: AdminListCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    ctx = kb.BrowseCtx.ledger(callback_data.f, callback_data.id, callback_data.page)
    await show_ledger(call, app, session, ctx)


# =====================================================================================
# Wrong input types inside the forms of this module
# =====================================================================================

_FORM_PROMPTS = {
    CardForm.number.state: (texts.CARD_ASK_NUMBER, "cards"),
    CardForm.luhn.state: (texts.CARD_ASK_NUMBER, "cards"),
    PaymentSettingsForm.merchant.state: (texts.ASK_MERCHANT, "zp"),
    PaymentSettingsForm.api_key.state: (texts.ASK_API_KEY, "np"),
    PaymentSettingsForm.coin.state: (texts.ASK_COIN, "coins"),
    InvoiceAdminForm.search.state: (texts.ASK_TXN, "payments"),
}


@router.message(
    CardForm.number,
    CardForm.luhn,
    CardForm.holder,
    CardForm.bank,
    CardForm.edit_holder,
    PaymentSettingsForm.limit_min,
    PaymentSettingsForm.limit_max,
    PaymentSettingsForm.preset,
    PaymentSettingsForm.ttl,
    PaymentSettingsForm.merchant,
    PaymentSettingsForm.api_key,
    PaymentSettingsForm.usd_rate,
    PaymentSettingsForm.coin,
    InvoiceAdminForm.search,
    NOT_COMMAND,
)
async def msg_form_wrong_type(message: Message, app: App, state: FSMContext) -> None:
    """A photo/sticker/... where text was expected: say so and keep the current step."""
    current = await state.get_state()
    prompt, target = _FORM_PROMPTS.get(current or "", ("", "payments"))
    data = await state.get_data()
    if current == CardForm.edit_holder.state and data.get("card_id"):
        target = f"card-{data['card_id']}"
    elif current in (CardForm.holder.state, CardForm.bank.state):
        target = "cards"
    elif current == PaymentSettingsForm.ttl.state:
        target = "cardm"
    elif current == PaymentSettingsForm.preset.state:
        target = "presets"
    elif current == PaymentSettingsForm.usd_rate.state:
        target = "np"
    await render(message, app, _with_note(common.SEND_TEXT, prompt) if prompt else common.SEND_TEXT, kb.form_cancel(target))


@router.message(CardForm.confirm, NOT_COMMAND)
async def msg_card_confirm_wrong(message: Message, app: App, state: FSMContext) -> None:
    await _card_confirm(message, app, state)


@router.message(PaymentSettingsForm.limit_confirm, NOT_COMMAND)
async def msg_limits_confirm_wrong(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("min") is None or data.get("max") is None:
        await state.clear()
        await render(message, app, texts.FORM_EXPIRED, kb.back_to_payments())
        return
    text = texts.LIMITS_CONFIRM.format(min=money(int(data["min"])), max=money(int(data["max"])))
    await render(message, app, _with_note(texts.USE_BUTTONS, text), kb.limits_confirm())


__all__ = ["luhn_ok", "router"]
