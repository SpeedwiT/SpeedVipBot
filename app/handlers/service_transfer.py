"""Transfer a reseller panel to another user. The owner taps «انتقال پنل», gets a one-time code; the
new user sends it and confirms, then the panel moves into their services. Registered early so the claim
code is caught before the normal user handlers. Logic: app/services/service_transfer.py.
"""

from __future__ import annotations

import contextlib
import logging

from aiogram import Bot, F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ProductKind
from app.db.models import Service, User
from app.filters import IsPrivate
from app.keyboards.common import ServiceCB
from app.services import service_transfer as svc
from app.services.notify import safe_send
from app.texts import reseller as t
from app.texts import common
from app.ui.buttons import Kb, green, red
from app.ui.screen import render
from app.utils.text import esc

logger = logging.getLogger(__name__)

router = Router(name="service_transfer")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

KIND = ProductKind.RESELLER.value


class XferCB(CallbackData, prefix="sxfer"):
    action: str  # accept | decline
    code: str = ""


# -------------------------------------------------------------- owner: start / cancel (reseller button)


@router.callback_query(ServiceCB.filter((F.kind == "reseller") & (F.action == "xfer")))
async def start(call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User) -> None:
    service = await session.get(Service, callback_data.id)
    if service is None or service.user_id != user.id or service.kind != KIND:
        await call.answer(t.TRANSFER_NOT_OWNER, show_alert=True)
        return
    code = await svc.start(app, service_id=service.id, kind=KIND, owner=user.id)
    markup = (
        Kb()
        .row(red(t.BTN_TRANSFER_CANCEL, ServiceCB(kind="reseller", id=service.id, action="xfer_cancel")))
        .back(ServiceCB(kind="reseller", id=service.id, action="view"))
        .markup()
    )
    await render(call, app, t.TRANSFER_START.format(title=esc(service.title), code=code), markup)


@router.callback_query(ServiceCB.filter((F.kind == "reseller") & (F.action == "xfer_cancel")))
async def cancel(call: CallbackQuery, callback_data: ServiceCB, app: App) -> None:
    await svc.cancel_service(app, callback_data.id)
    markup = Kb().back(ServiceCB(kind="reseller", id=callback_data.id, action="view")).markup()
    await render(call, app, t.TRANSFER_CANCELLED, markup)


# -------------------------------------------------------------- new owner: claim the code


async def _is_claim(message: Message, app: App) -> dict | bool:
    if message.from_user is None:
        return False
    entry = await svc.match(app, message.text, message.from_user.id)
    return {"entry": entry} if entry else False


@router.message(_is_claim)
async def claim(message: Message, app: App, entry: dict) -> None:
    markup = (
        Kb()
        .row(green(t.BTN_TRANSFER_ACCEPT, XferCB(action="accept", code=entry["code"])))
        .row(red(t.BTN_TRANSFER_DECLINE, XferCB(action="decline")))
        .markup()
    )
    await render(message, app, t.TRANSFER_CLAIM_CONFIRM, markup)


@router.callback_query(XferCB.filter(F.action == "accept"))
async def accept(call: CallbackQuery, callback_data: XferCB, app: App, session: AsyncSession, bot: Bot) -> None:
    entry = await svc.match(app, callback_data.code, call.from_user.id)
    if not entry:
        await call.answer(t.TRANSFER_EXPIRED, show_alert=True)
        return
    old_owner = int(entry.get("from") or 0)
    service = await svc.finalize(app, session, code=entry["code"], new_owner=call.from_user.id)
    if service is None:
        await call.answer(t.TRANSFER_EXPIRED, show_alert=True)
        return
    view = Kb().row(green(t.BTN_TRANSFER_VIEW, ServiceCB(kind="reseller", id=service.id, action="view"))).markup()
    await render(call, app, t.TRANSFER_DONE_NEW, view)
    with contextlib.suppress(Exception):
        await safe_send(bot, old_owner, t.TRANSFER_DONE_OLD)
    logger.info("Reseller service %s transferred from %s to %s", service.id, old_owner, call.from_user.id)


@router.callback_query(XferCB.filter(F.action == "decline"))
async def decline(call: CallbackQuery) -> None:
    await call.answer(common.CANCELLED)
    with contextlib.suppress(Exception):
        await call.message.delete()
