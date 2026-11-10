"""Bot ownership transfer. The owner generates a one-time code; the new person sends it and confirms,
then becomes the admin while the old owner becomes a normal user. Registered early so the claim code is
caught before the normal user handlers. See app/services/transfer.py for the logic.
"""

from __future__ import annotations

import contextlib
import logging

from aiogram import Bot, F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.filters import IsPrivate
from app.keyboards.admin import AdminsCB
from app.services import transfer
from app.services.notify import safe_send
from app.texts import admin as t
from app.texts import common
from app.ui.buttons import Kb, green, red
from app.ui.screen import render

logger = logging.getLogger(__name__)

router = Router(name="transfer")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())


class TransferCB(CallbackData, prefix="trx"):
    action: str  # start | cancel | accept | decline


# ----------------------------------------------------------------- owner: initiate / cancel


@router.callback_query(TransferCB.filter(F.action == "start"))
async def cb_start(call: CallbackQuery, app: App) -> None:
    if not await transfer.is_owner(app, call.from_user.id):
        await call.answer(t.TRANSFER_NOT_OWNER, show_alert=True)
        return
    code = await transfer.start(app, call.from_user.id)
    markup = Kb().row(red(t.BTN_TRANSFER_CANCEL, TransferCB(action="cancel"))).back(AdminsCB(action="list")).markup()
    await render(call, app, t.TRANSFER_START.format(code=code), markup)


@router.callback_query(TransferCB.filter(F.action == "cancel"))
async def cb_cancel(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    await transfer.cancel(app)
    await call.answer(t.TRANSFER_CANCELLED, show_alert=True)
    # Back to the admins list.
    from app.handlers.admin.admins import show_admins

    await show_admins(call, app, session, call.from_user.id)


# ----------------------------------------------------------------- new owner: claim the code


async def _is_claim(message: Message, app: App) -> dict | bool:
    """Filter: True (with the pending transfer injected) only when the text is a valid, live code sent
    by someone other than the initiator. Otherwise the message falls through to the normal handlers."""
    if message.from_user is None:
        return False
    data = await transfer.match(app, message.text, message.from_user.id)
    return {"pending": data} if data else False


@router.message(_is_claim)
async def claim(message: Message, app: App, pending: dict) -> None:
    markup = (
        Kb()
        .row(green(t.BTN_TRANSFER_ACCEPT, TransferCB(action="accept")))
        .row(red(t.BTN_TRANSFER_DECLINE, TransferCB(action="decline")))
        .markup()
    )
    await render(message, app, t.TRANSFER_CLAIM_CONFIRM, markup)


@router.callback_query(TransferCB.filter(F.action == "accept"))
async def cb_accept(call: CallbackQuery, app: App, session: AsyncSession, bot: Bot) -> None:
    data = await transfer.pending(app)
    claimer = call.from_user.id
    if not data:
        await call.answer(t.TRANSFER_EXPIRED, show_alert=True)
        return
    old_owner = int(data.get("from") or 0)
    if old_owner == claimer:
        await call.answer(t.TRANSFER_SELF, show_alert=True)
        return
    await transfer.finalize(app, session, new_owner=claimer, old_owner=old_owner)
    await render(call, app, t.TRANSFER_DONE_NEW, Kb().markup())
    with contextlib.suppress(Exception):
        await safe_send(bot, old_owner, t.TRANSFER_DONE_OLD)
    logger.info("Bot ownership transferred from %s to %s", old_owner, claimer)


@router.callback_query(TransferCB.filter(F.action == "decline"))
async def cb_decline(call: CallbackQuery, app: App) -> None:
    await call.answer(common.CANCELLED)
    with contextlib.suppress(Exception):
        await call.message.delete()
