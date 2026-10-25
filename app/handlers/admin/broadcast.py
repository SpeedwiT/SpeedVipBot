"""Broadcast (section='broadcast'): FSM to collect the message, preview, confirm, queue the worker job;
progress screen with refresh/stop and the history of recent broadcasts.

Owner: feature F.
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import BroadcastStatus
from app.db.models import Broadcast, User
from app.filters import IsAdmin, IsPrivate
from app.handlers.admin.home import claim_once, new_token
from app.jobs.broadcast import SEND_INTERVAL
from app.keyboards import admin as kb
from app.keyboards.admin import BroadcastCB
from app.keyboards.common import AdminCB
from app.states.admin import AdminShell
from app.texts import admin as t
from app.texts import common
from app.ui.buttons import Kb, blue
from app.ui.screen import render
from app.utils.jalali import jdatetime_str

router = Router(name="admin.broadcast")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

ACTIVE = (BroadcastStatus.QUEUED.value, BroadcastStatus.RUNNING.value)
HISTORY_SIZE = 10


async def recipients_count(session: AsyncSession) -> int:
    return int((await session.execute(select(func.count(User.id)).where(User.is_banned.is_(False)))).scalar_one())


async def active_broadcast(session: AsyncSession) -> Broadcast | None:
    return (
        await session.execute(
            select(Broadcast).where(Broadcast.status.in_(ACTIVE)).order_by(Broadcast.id.desc()).limit(1)
        )
    ).scalar_one_or_none()


def eta_text(count: int) -> str:
    seconds = int(count * SEND_INTERVAL) + 1
    if seconds < 60:
        return "کمتر از یک دقیقه"
    minutes = seconds // 60 + (1 if seconds % 60 else 0)
    if minutes < 60:
        return f"حدود {minutes} دقیقه"
    return f"حدود {minutes // 60} ساعت و {minutes % 60} دقیقه"


def progress_bar(done: int, total: int, width: int = 10) -> tuple[str, int]:
    percent = 100 if total <= 0 else min(100, done * 100 // total)
    filled = percent * width // 100
    return "▰" * filled + "▱" * (width - filled), percent


def progress_text(app: App, broadcast: Broadcast) -> str:
    bar, percent = progress_bar(broadcast.sent + broadcast.failed, broadcast.total)
    return t.BROADCAST_PROGRESS.format(
        id=broadcast.id,
        status=t.BROADCAST_STATUS.get(broadcast.status, broadcast.status),
        sent=f"{broadcast.sent:,}",
        failed=f"{broadcast.failed:,}",
        total=f"{broadcast.total:,}",
        bar=bar,
        percent=percent,
        created=jdatetime_str(broadcast.created_at, app.config.tz),
        finished=jdatetime_str(broadcast.finished_at, app.config.tz),
    )


async def _delete_preview(bot: Bot, chat_id: int, data: dict) -> None:
    preview = data.get("preview_id")
    if preview:
        with contextlib.suppress(TelegramAPIError):
            await bot.delete_message(chat_id, preview)


# ================================================================ home / new


@router.callback_query(AdminCB.filter(F.section == "broadcast"))
async def broadcast_home(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, bot: Bot) -> None:
    if await state.get_state() is not None:
        await _delete_preview(bot, call.from_user.id, await state.get_data())
    await state.clear()
    active = await active_broadcast(session)
    text = t.BROADCAST_HOME.format(count=f"{await recipients_count(session):,}")
    await render(call, app, text, kb.broadcast_home(active.id if active else None))


@router.callback_query(BroadcastCB.filter(F.action == "new"))
async def broadcast_new(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    active = await active_broadcast(session)
    if active is not None:
        await call.answer(t.BROADCAST_BUSY, show_alert=True)
        await render(call, app, progress_text(app, active), kb.broadcast_progress(active.id, True))
        return
    await state.set_state(AdminShell.Broadcast.content)
    await render(call, app, t.BROADCAST_ASK, kb.cancel_kb(BroadcastCB(action="cancel")))


@router.callback_query(BroadcastCB.filter(F.action == "cancel"))
async def broadcast_cancel(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, bot: Bot) -> None:
    await call.answer(common.CANCELLED)
    await broadcast_home(call, state, app, session, bot)


@router.message(AdminShell.Broadcast.content)
async def broadcast_content(message: Message, state: FSMContext, app: App, session: AsyncSession, bot: Bot) -> None:
    count = await recipients_count(session)
    if count == 0:
        await state.clear()
        await render(message, app, t.BROADCAST_NO_RECIPIENTS, kb.back_only(AdminCB(section="broadcast")))
        return
    await _delete_preview(bot, message.chat.id, await state.get_data())
    preview_id = None
    try:
        preview = await bot.copy_message(message.chat.id, message.chat.id, message.message_id)
        preview_id = preview.message_id
    except TelegramAPIError:
        # Some service messages cannot be copied; the admin's own message is the preview then.
        preview_id = None
    await state.update_data(
        chat_id=message.chat.id, message_id=message.message_id, preview_id=preview_id, token=new_token()
    )
    await state.set_state(AdminShell.Broadcast.confirm)
    text = t.BROADCAST_CONFIRM.format(count=f"{count:,}", eta=eta_text(count))
    await render(
        message, app, text, kb.confirm_cancel(BroadcastCB(action="send"), BroadcastCB(action="cancel"), t.BTN_SEND)
    )


@router.callback_query(BroadcastCB.filter(F.action == "send"))
async def broadcast_send(
    call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, user: User, bot: Bot
) -> None:
    data = await state.get_data()
    if await state.get_state() != AdminShell.Broadcast.confirm.state or not data.get("message_id"):
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    await _delete_preview(bot, call.from_user.id, data)
    active = await active_broadcast(session)
    if active is not None:
        await call.answer(t.BROADCAST_BUSY, show_alert=True)
        await render(call, app, progress_text(app, active), kb.broadcast_progress(active.id, True))
        return
    count = await recipients_count(session)
    broadcast = Broadcast(
        admin_id=user.id,
        from_chat_id=int(data["chat_id"]),
        message_id=int(data["message_id"]),
        status=BroadcastStatus.QUEUED.value,
        total=count,
    )
    session.add(broadcast)
    await session.commit()
    if not await app.enqueue("broadcast_job", broadcast.id):
        broadcast.status = BroadcastStatus.CANCELLED.value
        broadcast.finished_at = datetime.now(timezone.utc)
        await session.commit()
        await render(call, app, t.BROADCAST_QUEUE_DOWN, kb.back_only(AdminCB(section="broadcast")))
        return
    await session.refresh(broadcast)
    await render(call, app, progress_text(app, broadcast), kb.broadcast_progress(broadcast.id, True))


# ================================================================ progress / stop / history


async def _load(call: CallbackQuery, session: AsyncSession, broadcast_id: int) -> Broadcast | None:
    broadcast = await session.get(Broadcast, broadcast_id)
    if broadcast is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
    return broadcast


@router.callback_query(BroadcastCB.filter(F.action == "view"))
async def broadcast_view(call: CallbackQuery, callback_data: BroadcastCB, app: App, session: AsyncSession) -> None:
    broadcast = await _load(call, session, callback_data.id)
    if broadcast is None:
        return
    await render(call, app, progress_text(app, broadcast), kb.broadcast_progress(broadcast.id, broadcast.status in ACTIVE))


@router.callback_query(BroadcastCB.filter(F.action == "stop"))
async def broadcast_stop_ask(call: CallbackQuery, callback_data: BroadcastCB, app: App, session: AsyncSession) -> None:
    broadcast = await _load(call, session, callback_data.id)
    if broadcast is None:
        return
    if broadcast.status not in ACTIVE:
        await call.answer(t.BROADCAST_NOT_RUNNING, show_alert=True)
        await render(call, app, progress_text(app, broadcast), kb.broadcast_progress(broadcast.id, False))
        return
    await render(
        call,
        app,
        t.BROADCAST_STOP_CONFIRM.format(id=broadcast.id),
        kb.danger_confirm(BroadcastCB(action="stop_ok", id=broadcast.id), BroadcastCB(action="view", id=broadcast.id), t.BTN_STOP_CONFIRM),
    )


@router.callback_query(BroadcastCB.filter(F.action == "stop_ok"))
async def broadcast_stop(call: CallbackQuery, callback_data: BroadcastCB, app: App, session: AsyncSession) -> None:
    result = await session.execute(
        update(Broadcast)
        .where(Broadcast.id == callback_data.id, Broadcast.status.in_(ACTIVE))
        .values(status=BroadcastStatus.CANCELLED.value, finished_at=datetime.now(timezone.utc))
    )
    await session.commit()
    await call.answer(t.BROADCAST_STOPPED if result.rowcount else t.BROADCAST_NOT_RUNNING, show_alert=True)
    broadcast = await session.get(Broadcast, callback_data.id, populate_existing=True)
    if broadcast is None:
        return
    await render(call, app, progress_text(app, broadcast), kb.broadcast_progress(broadcast.id, broadcast.status in ACTIVE))


@router.callback_query(BroadcastCB.filter(F.action == "history"))
async def broadcast_history(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    items = (
        await session.execute(select(Broadcast).order_by(Broadcast.id.desc()).limit(HISTORY_SIZE))
    ).scalars().all()
    markup = Kb()
    for item in items:
        icon = t.BROADCAST_STATUS.get(item.status, "•").split(" ")[0]
        label = t.BROADCAST_ITEM.format(
            icon=icon,
            id=item.id,
            date=jdatetime_str(item.created_at, app.config.tz),
            sent=item.sent,
            total=item.total,
        )
        markup.row(blue(label, BroadcastCB(action="view", id=item.id)))
    markup.back(AdminCB(section="broadcast"))
    await render(call, app, t.BROADCAST_HISTORY if items else t.BROADCAST_HISTORY_EMPTY, markup.markup())
