"""Card verification (KYC) for large card-to-card top-ups: status screen and the 3-step form.

Entry points: KycCB(action="home") from the wallet, and the "verification required" screen shown by
the wallet when a card-to-card top-up above K.KYC_THRESHOLD is started without a verified card.
"""

from __future__ import annotations

import contextlib
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import CardVerification, User
from app.filters import IsPrivate
from app.keyboards import kyc as kb
from app.services import kyc
from app.services.notify import notify_admins
from app.states.wallet import KycForm
from app.texts import kyc as texts
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import card_format, esc, money

logger = logging.getLogger(__name__)

router = Router(name="user.kyc")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

NOT_COMMAND = ~F.text.startswith("/")
CANCEL_WORD = "لغو"  # the cancel button's text may get a color marker or lose its emoji
Event = Message | CallbackQuery


def _mention(user: User | None, user_id: int) -> str:
    if user is not None and user.username:
        return f"@{user.username}"
    return f'<a href="tg://user?id={user_id}">{user_id}</a>'


async def status_text(app: App, session: AsyncSession, user_id: int) -> tuple[str, bool, bool]:
    """(text, can start a request, it would replace an approved card) of the verification screen."""
    limit = await kyc.threshold(app)
    waiting = await kyc.pending(session, user_id)
    if waiting is not None:
        return texts.HOME_PENDING.format(card=kyc.masked(waiting.card_last4)), False, False
    done = await kyc.approved(session, user_id)
    if done is not None:
        return texts.HOME_APPROVED.format(card=kyc.masked(done.card_last4)), True, True
    if limit is None:
        return texts.HOME_OFF, False, False
    last = await kyc.latest(session, user_id)
    if last is not None and last.status == kyc.REVOKED:
        # An admin asked for a re-verification: say so rather than claiming the card was rejected.
        reason_line = texts.HOME_REVOKED_REASON.format(reason=esc(last.reject_reason)) if last.reject_reason else ""
        return texts.HOME_REVOKED.format(reason_line=reason_line), True, False
    if last is not None and last.status == kyc.REJECTED:
        return texts.HOME_REJECTED.format(reason=esc(last.reject_reason or texts.NO_REASON)), True, False
    return texts.HOME_NONE.format(threshold=money(limit)), True, False


@router.callback_query(kb.KycCB.filter(F.action == "home"))
async def kyc_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    await state.clear()
    text, can_start, restart = await status_text(app, session, user.id)
    await render(call, app, text, kb.user_home(can_start, restart))


async def crypto_possible(app: App, amount: int) -> bool:
    """The same amount can be paid with crypto instead (NowPayments on and the amount within its limits)."""
    from app.db.enums import PaymentMethod
    from app.services.payments import topup

    if not await topup.nowpayments_ready(app):
        return False
    low, high = await topup.limits(app, PaymentMethod.NOWPAYMENTS.value)
    return low <= amount <= high


async def show_required(event: Event, app: App, session: AsyncSession, user: User, amount: int) -> None:
    """Shown instead of a card invoice above the threshold when the user has no verified card: verify the
    card, pay the same amount with crypto, or cancel."""
    limit = await kyc.threshold(app) or 0
    crypto = await crypto_possible(app, amount)
    crypto_line = texts.REQUIRED_CRYPTO_LINE if crypto else ""
    user_id = user.id
    try:
        async with session.begin_nested():  # a failed lookup only rolls back this savepoint
            waiting = await kyc.pending(session, user_id) is not None
    except Exception:  # never fall through to a card invoice because this lookup broke
        logger.exception("Card verification lookup failed for user %s", user_id)
        waiting = False
    if waiting:
        text = texts.REQUIRED_PENDING.format(amount=money(amount), threshold=money(limit), crypto_line=crypto_line)
        await render(event, app, text, kb.required(False, amount, crypto))
        return
    text = texts.REQUIRED.format(amount=money(amount), threshold=money(limit), crypto_line=crypto_line)
    await render(event, app, text, kb.required(True, amount, crypto))


async def account_line(app: App, session: AsyncSession, user_id: int) -> str:
    """The «احراز هویت» line of the user's account screen ('' when verification is switched off and never used)."""
    limit = await kyc.threshold(app)
    last = await kyc.latest(session, user_id)
    done = await kyc.approved(session, user_id)
    if done is not None and (last is None or last.status != kyc.PENDING):
        status = texts.ACCOUNT_APPROVED.format(card=kyc.masked(done.card_last4))
    elif last is not None and last.status == kyc.PENDING:
        status = texts.ACCOUNT_PENDING.format(card=kyc.masked(last.card_last4))
    elif last is not None and last.status == kyc.REVOKED:
        status = texts.ACCOUNT_REVOKED
    elif last is not None and last.status == kyc.REJECTED:
        status = texts.ACCOUNT_REJECTED.format(reason=esc(last.reject_reason or texts.NO_REASON))
    elif limit is None:
        return ""
    else:
        status = texts.ACCOUNT_NONE.format(threshold=money(limit))
    return texts.ACCOUNT_LINE.format(status=status)


@router.callback_query(kb.KycCB.filter(F.action == "start"))
async def kyc_start(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, user: User, bot: Bot) -> None:
    if await kyc.pending(session, user.id) is not None:
        await kyc_home(call, app, session, state, user)
        return
    await state.clear()
    await state.set_state(KycForm.phone)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()
    with contextlib.suppress(TelegramBadRequest):
        await call.message.delete()  # type: ignore[union-attr]
    await bot.send_message(call.from_user.id, texts.ASK_PHONE, reply_markup=kb.phone_request())


@router.callback_query(kb.KycCB.filter(F.action == "cancel"))
async def kyc_cancel(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    await kyc_home(call, app, session, state, user)


@router.message(KycForm.phone, F.contact)
async def kyc_phone(message: Message, app: App, state: FSMContext) -> None:
    contact = message.contact
    if contact is None or message.from_user is None or contact.user_id != message.from_user.id:
        await message.answer(texts.PHONE_NOT_OWN, reply_markup=kb.phone_request())
        return
    await state.update_data(kyc_phone=kyc.normalize_phone(contact.phone_number))
    await state.set_state(KycForm.card)
    await message.answer(texts.PHONE_SAVED, reply_markup=ReplyKeyboardRemove())
    await render(message, app, texts.ASK_CARD, kb.cancel())


async def remove_phone_keyboard(message: Message) -> None:
    """Take the reply keyboard of the phone step off the screen (a reply keyboard stays until removed)."""
    with contextlib.suppress(TelegramBadRequest):
        notice = await message.answer(texts.PHONE_CANCELLED, reply_markup=ReplyKeyboardRemove())
        with contextlib.suppress(TelegramBadRequest):
            await message.bot.delete_message(notice.chat.id, notice.message_id)  # type: ignore[union-attr]


@router.message(KycForm.phone, F.text.contains(CANCEL_WORD))
async def kyc_phone_cancel(message: Message, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    await state.clear()
    with contextlib.suppress(TelegramBadRequest):
        await message.answer(texts.PHONE_CANCELLED, reply_markup=ReplyKeyboardRemove())
    text, can_start, restart = await status_text(app, session, user.id)
    await render(message, app, text, kb.user_home(can_start, restart))


@router.message(KycForm.phone, NOT_COMMAND)
async def kyc_phone_wrong(message: Message) -> None:
    await message.answer(texts.PHONE_NOT_OWN, reply_markup=kb.phone_request())


@router.message(KycForm.card, NOT_COMMAND)
async def kyc_card(message: Message, app: App, state: FSMContext) -> None:
    card = kyc.normalize_card(message.text)
    if card is None:
        await render(message, app, f"{texts.CARD_INVALID}\n\n{texts.ASK_CARD}", kb.cancel())
        return
    await state.update_data(kyc_card=app.cipher.encrypt(card))
    await state.set_state(KycForm.photo)
    await render(message, app, texts.ASK_PHOTO.format(card=card_format(card)), kb.cancel())


@router.message(KycForm.photo, F.photo)
async def kyc_photo(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("kyc_phone") or not data.get("kyc_card"):
        await state.clear()
        await render(message, app, texts.FORM_EXPIRED, kb.user_home(True))
        return
    await state.update_data(kyc_photo=message.photo[-1].file_id)  # type: ignore[index]
    await state.set_state(KycForm.confirm)
    card = app.cipher.decrypt(data["kyc_card"])
    await render(message, app, texts.CONFIRM.format(phone=esc(data["kyc_phone"]), card=card_format(card)), kb.confirm())


@router.message(KycForm.photo, NOT_COMMAND)
async def kyc_photo_wrong(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    card = app.cipher.decrypt(data["kyc_card"]) if data.get("kyc_card") else ""
    await render(message, app, f"{texts.PHOTO_NEEDED}\n\n{texts.ASK_PHOTO.format(card=card_format(card))}", kb.cancel())


@router.callback_query(KycForm.confirm, kb.KycCB.filter(F.action == "submit"))
async def kyc_submit(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, user: User, bot: Bot) -> None:
    data = await state.get_data()
    await state.clear()
    if not (data.get("kyc_phone") and data.get("kyc_card") and data.get("kyc_photo")):
        await render(call, app, texts.FORM_EXPIRED, kb.user_home(True))
        return
    card = app.cipher.decrypt(data["kyc_card"])
    item = await kyc.submit(
        app, session, user_id=user.id, phone=data["kyc_phone"], card_number=card, photo_file_id=data["kyc_photo"]
    )
    await session.commit()
    await render(call, app, texts.SUBMITTED, kb.user_home(False))
    await notify_admins(bot, app, admin_caption(app, item, user), kb.review(item.id), photo=item.photo_file_id)


def admin_caption(app: App, item: CardVerification, user: User | None) -> str:
    number = kyc.card_number(app, item)
    return texts.ADMIN_NEW.format(
        id=item.id,
        name=esc(user.full_name if user and user.full_name else item.user_id),
        mention=_mention(user, item.user_id),
        user_id=item.user_id,
        phone=esc(item.phone),
        card=card_format(number) if number else kyc.masked(item.card_last4),
        time=jdatetime_str(item.created_at, app.config.tz),
    )


@router.callback_query(kb.KycCB.filter(F.action == "submit"))
async def kyc_submit_expired(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    await kyc_home(call, app, session, state, user)
