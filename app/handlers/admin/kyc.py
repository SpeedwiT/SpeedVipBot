"""Admin: card verification (KYC) settings and the review of verification requests.

Requests reach the admins as a photo with approve/reject buttons (app.handlers.user.kyc); they can also
be opened from «پرداخت‌ها ← احراز هویت کارت».
"""

from __future__ import annotations

import contextlib
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import User
from app.filters import IsAdmin
from app.handlers.user.kyc import admin_caption
from app.keyboards import kyc as kb
from app.keyboards.common import AdminCB
from app.services import kyc
from app.services.notify import safe_send
from app.services.settings import K
from app.states.wallet import AdminKycForm
from app.texts import kyc as texts
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import card_format, esc, money, parse_int

logger = logging.getLogger(__name__)

router = Router(name="admin.kyc")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
THRESHOLD_MAX = 1_000_000_000
Event = Message | CallbackQuery


async def show_home(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    enabled = bool(await app.settings.get(K.KYC_ENABLED))
    pending = await kyc.pending_count(session)
    text = texts.ADMIN_HOME.format(
        status=texts.ADMIN_ON if enabled else texts.ADMIN_OFF,
        threshold=money(int(await app.settings.get(K.KYC_THRESHOLD) or 0)),
        pending=pending,
    )
    await render(event, app, (note + "\n\n" if note else "") + text, kb.admin_home(enabled, pending))


@router.callback_query(kb.AdminKycCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_home(call, app, session)


@router.callback_query(kb.AdminKycCB.filter(F.action == "toggle"))
async def cb_toggle(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    await app.settings.set(K.KYC_ENABLED, not bool(await app.settings.get(K.KYC_ENABLED)))
    await show_home(call, app, session)


@router.callback_query(kb.AdminKycCB.filter(F.action == "list"))
async def cb_list(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    items = await kyc.pending_list(session)
    await render(call, app, texts.ADMIN_PENDING_TITLE if items else texts.ADMIN_PENDING_EMPTY, kb.admin_list(items))


@router.callback_query(kb.AdminKycCB.filter(F.action == "view"))
async def cb_view(call: CallbackQuery, callback_data: kb.AdminKycCB, app: App, session: AsyncSession, bot: Bot) -> None:
    from app.db.models import CardVerification

    item = await session.get(CardVerification, callback_data.id)
    if item is None or item.status != kyc.PENDING:
        await call.answer(texts.ADMIN_ALREADY, show_alert=True)
        return
    user = await session.get(User, item.user_id)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()
    await safe_send(bot, call.from_user.id, admin_caption(app, item, user), kb.review(item.id), photo=item.photo_file_id)


async def _mark_message(call: CallbackQuery, extra: str) -> None:
    """Append the decision to the admin's request message (photo caption) and drop its buttons."""
    message = call.message
    if not isinstance(message, Message):
        return
    with contextlib.suppress(TelegramBadRequest):
        if message.photo:
            await message.edit_caption(caption=(message.html_text or "") + extra, reply_markup=None)
        else:
            await message.edit_text((message.html_text or "") + extra, reply_markup=None)


@router.callback_query(kb.AdminKycCB.filter(F.action == "user"))
async def cb_user_cards(call: CallbackQuery, callback_data: kb.AdminKycCB, app: App, session: AsyncSession) -> None:
    """Every card the user registered (any status) plus the cards they paid with through Zarinpal."""
    user_id = callback_data.id
    items = await kyc.user_cards(session, user_id)
    lines = []
    for item in items:
        number = kyc.card_number(app, item)
        extra = ""
        if item.reviewed_by:
            extra += texts.USER_CARD_REVIEWER.format(admin=item.reviewed_by)
        if item.status == kyc.REJECTED and item.reject_reason:
            extra += texts.USER_CARD_REASON.format(reason=esc(item.reject_reason))
        lines.append(texts.USER_CARD_LINE.format(
            icon=texts.STATUS_ICONS.get(item.status, "•"),
            card=card_format(number) if number else kyc.masked(item.card_last4),
            phone=esc(item.phone),
            time=jdatetime_str(item.created_at, app.config.tz),
            extra=extra,
        ))
    paid_with = await kyc.gateway_cards(session, user_id)
    gateway = texts.USER_CARDS_GATEWAY.format(items="".join(f"• <code>{esc(p)}</code>\n" for p in paid_with)) if paid_with else ""
    text = texts.USER_CARDS.format(user_id=user_id, items="".join(lines) or texts.USER_CARDS_EMPTY, gateway=gateway)
    verified = await kyc.approved(session, user_id)
    await render(call, app, text, kb.user_cards(user_id, items, can_recheck=verified is not None))


@router.callback_query(kb.AdminKycCB.filter(F.action == "photo"))
async def cb_card_photo(call: CallbackQuery, callback_data: kb.AdminKycCB, app: App, session: AsyncSession, bot: Bot) -> None:
    from app.db.models import CardVerification

    item = await session.get(CardVerification, callback_data.id)
    if item is None:
        await call.answer(texts.ADMIN_ALREADY, show_alert=True)
        return
    user = await session.get(User, item.user_id)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()
    markup = kb.review(item.id) if item.status == kyc.PENDING else None
    await safe_send(bot, call.from_user.id, admin_caption(app, item, user), markup, photo=item.photo_file_id)


@router.callback_query(kb.AdminKycCB.filter(F.action == "ok"))
async def cb_approve(call: CallbackQuery, callback_data: kb.AdminKycCB, app: App, session: AsyncSession, bot: Bot) -> None:
    item, decided = await kyc.review(session, callback_data.id, admin_id=call.from_user.id, approve=True)
    await session.commit()
    if item is None or not decided:
        await call.answer(texts.ADMIN_ALREADY, show_alert=True)
        return
    await call.answer(texts.ADMIN_APPROVED_OK.format(id=item.id))
    await _mark_message(call, texts.ADMIN_DECIDED_APPROVED.format(admin=esc(call.from_user.full_name)))
    number = kyc.card_number(app, item)
    await safe_send(bot, item.user_id, texts.USER_APPROVED.format(card=card_format(number) if number else kyc.masked(item.card_last4)))


@router.callback_query(kb.AdminKycCB.filter(F.action == "no"))
async def cb_reject(call: CallbackQuery, callback_data: kb.AdminKycCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    from app.db.models import CardVerification

    item = await session.get(CardVerification, callback_data.id)
    if item is None or item.status != kyc.PENDING:
        await call.answer(texts.ADMIN_ALREADY, show_alert=True)
        return
    await state.set_state(AdminKycForm.reason)
    message = call.message
    await state.update_data(
        kyc_id=item.id,
        kyc_msg=[message.chat.id, message.message_id] if isinstance(message, Message) else None,
    )
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()
    await safe_send(call.bot, call.from_user.id, texts.ADMIN_ASK_REASON.format(id=item.id), kb.admin_cancel())  # type: ignore[arg-type]


@router.message(AdminKycForm.reason, NOT_COMMAND)
async def msg_reason(message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    data = await state.get_data()
    reason = (message.text or "").strip()[:500] or texts.NO_REASON
    await state.clear()
    item, decided = await kyc.review(session, int(data.get("kyc_id") or 0), admin_id=message.from_user.id,  # type: ignore[union-attr]
                                     approve=False, reason=reason)
    await session.commit()
    if item is None or not decided:
        await message.answer(texts.ADMIN_ALREADY)
        return
    if data.get("kyc_msg"):
        chat_id, message_id = data["kyc_msg"]
        extra = texts.ADMIN_DECIDED_REJECTED.format(admin=esc(message.from_user.full_name), reason=esc(reason))  # type: ignore[union-attr]
        with contextlib.suppress(TelegramBadRequest):
            await bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=None)
        await message.answer(texts.ADMIN_REJECTED_OK.format(id=item.id) + extra)
    else:
        await message.answer(texts.ADMIN_REJECTED_OK.format(id=item.id))
    await safe_send(bot, item.user_id, texts.USER_REJECTED.format(reason=esc(reason)))


# ---------------------------------------------------------------- ask for a re-verification


async def _recheck_screen(event: Event, app: App, session: AsyncSession, user_id: int) -> bool:
    """The confirm screen, or False when there is nothing to re-check."""
    verified = await kyc.approved(session, user_id)
    if verified is None:
        return False
    number = kyc.card_number(app, verified)
    text = texts.ADM_RECHECK_CONFIRM.format(
        user_id=user_id,
        card=card_format(number) if number else kyc.masked(verified.card_last4),
    )
    await render(event, app, text, kb.recheck_confirm(user_id))
    return True


@router.callback_query(kb.AdminKycCB.filter(F.action == "recheck"))
async def cb_recheck(
    call: CallbackQuery, callback_data: kb.AdminKycCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    user_id = callback_data.id
    if await kyc.pending(session, user_id) is not None:
        await call.answer(texts.ADM_RECHECK_PENDING, show_alert=True)
        return
    if not await _recheck_screen(call, app, session, user_id):
        await call.answer(texts.ADM_RECHECK_NONE, show_alert=True)
        return
    await state.set_state(AdminKycForm.recheck_reason)
    await state.update_data(kyc_recheck_user=user_id)


@router.message(AdminKycForm.recheck_reason, NOT_COMMAND)
async def msg_recheck_reason(
    message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot
) -> None:
    data = await state.get_data()
    user_id = int(data.get("kyc_recheck_user", 0))
    reason = (message.text or "").strip()
    if len(reason) > 300:
        await render(message, app, texts.ADM_RECHECK_REASON_LONG, kb.recheck_confirm(user_id))
        return
    await _send_recheck(message, app, session, bot, state, user_id, reason or None)


@router.callback_query(kb.AdminKycCB.filter(F.action == "recheckok"))
async def cb_recheck_send(
    call: CallbackQuery, callback_data: kb.AdminKycCB, app: App, session: AsyncSession, state: FSMContext, bot: Bot
) -> None:
    await _send_recheck(call, app, session, bot, state, callback_data.id, None)


async def _send_recheck(
    event: Event, app: App, session: AsyncSession, bot: Bot, state: FSMContext, user_id: int, reason: str | None
) -> None:
    item = await kyc.request_recheck(session, user_id, admin_id=event.from_user.id, reason=reason)
    await session.commit()
    if item is None:
        await state.clear()
        await render(event, app, texts.ADM_RECHECK_NONE, kb.user_cards(user_id, []))
        return
    await state.clear()
    number = kyc.card_number(app, item)
    await safe_send(
        bot,
        user_id,
        texts.USER_RECHECK.format(
            card=card_format(number) if number else kyc.masked(item.card_last4),
            reason_line=texts.USER_RECHECK_REASON.format(reason=esc(reason)) if reason else "",
        ),
        kb.recheck_notice(),
    )
    await render(event, app, texts.ADM_RECHECK_SENT.format(user_id=user_id), kb.user_cards(user_id, []))


@router.callback_query(kb.AdminKycCB.filter(F.action == "limit"))
async def cb_limit(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(AdminKycForm.threshold)
    current = money(int(await app.settings.get(K.KYC_THRESHOLD) or 0))
    await render(call, app, texts.ADMIN_ASK_THRESHOLD.format(threshold=current), kb.admin_cancel())


@router.message(AdminKycForm.threshold, NOT_COMMAND)
async def msg_limit(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    value = parse_int(message.text)
    if value is None or not 0 <= value <= THRESHOLD_MAX:
        current = money(int(await app.settings.get(K.KYC_THRESHOLD) or 0))
        await render(message, app, f"{texts.ADMIN_THRESHOLD_INVALID}\n\n{texts.ADMIN_ASK_THRESHOLD.format(threshold=current)}",
                     kb.admin_cancel())
        return
    await app.settings.set(K.KYC_THRESHOLD, value)
    await state.clear()
    await show_home(message, app, session, texts.ADMIN_THRESHOLD_SAVED)


@router.callback_query(AdminCB.filter(F.section == "kyc"))
async def cb_section(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_home(call, app, session)
