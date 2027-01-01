"""Broadcast (section='broadcast'): FSM to collect the message, preview, confirm, queue the worker job;
progress screen with refresh/stop and the history of recent broadcasts.

Owner: feature F.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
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
from app.jobs.broadcast import SEND_INTERVAL, run_broadcast
from app.keyboards import admin as kb
from app.keyboards.admin import BroadcastCB
from app.keyboards.common import AdminCB
from app.services import deeplink
from app.states.admin import AdminShell
from app.texts import admin as t
from app.texts import common
from app.ui import glass_buttons as gb
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc

logger = logging.getLogger(__name__)
_INPROCESS_TASKS: set[asyncio.Task[object]] = set()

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
        chat_id=message.chat.id,
        message_id=message.message_id,
        preview_id=preview_id,
        token=new_token(),
        bc_buttons=_bc_buttons(await state.get_data()),  # keep any buttons across a content re-edit
    )
    await _show_confirm(message, state, app, session)


def _bc_buttons(data: dict) -> list[dict]:
    return list(data.get("bc_buttons") or [])


async def _show_confirm(event: Message | CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    """The final confirm screen: recipient count, ETA, attached-button count, and the actions
    (send / open the glass-button builder / cancel)."""
    await state.set_state(AdminShell.Broadcast.confirm)
    data = await state.get_data()
    count = await recipients_count(session)
    text = t.BROADCAST_CONFIRM.format(count=f"{count:,}", eta=eta_text(count))
    nbtn = len(_bc_buttons(data))
    if nbtn:
        text += t.BC_CONFIRM_BUTTONS.format(count=nbtn)
    markup = (
        Kb()
        .row(green(t.BTN_SEND, BroadcastCB(action="send")), red(common.BTN_CANCEL, BroadcastCB(action="cancel")))
        .row(blue(t.BC_BTN_OPEN_BUILDER, BroadcastCB(action="builder")))
        .markup()
    )
    await render(event, app, text, markup)


# ================================================================ inline-button builder


async def show_builder(event: Message | CallbackQuery, state: FSMContext, app: App) -> None:
    """The composer screen between capturing the message and confirming: lists the attached glass
    buttons and offers add / clear / preview / continue."""
    await state.set_state(None)
    data = await state.get_data()
    buttons = _bc_buttons(data)
    if buttons:
        lines = "\n".join(
            t.BC_BUTTON_LINE.format(
                i=i, color=gb.COLORS[gb.color_of(b)][0], label=esc(b["label"]), target=esc(gb.target_label(b))
            )
            for i, b in enumerate(buttons, 1)
        )
    else:
        lines = t.BC_NO_BUTTONS
    text = t.BC_BUILDER.format(buttons=lines)
    builder = Kb()
    if len(buttons) < gb.MAX_BUTTONS:
        builder.row(green(t.BC_BTN_ADD, BroadcastCB(action="add")))
    if buttons:
        builder.row(red(t.BC_BTN_CLEAR, BroadcastCB(action="clear")))
    builder.row(blue(t.BC_BTN_PREVIEW, BroadcastCB(action="preview")))
    builder.row(green(t.BC_BTN_CONTINUE, BroadcastCB(action="review")))
    builder.row(blue(t.BC_BTN_EDIT_CONTENT, BroadcastCB(action="editcontent")))
    builder.back(BroadcastCB(action="review"))
    await render(event, app, text, builder.markup())


@router.callback_query(BroadcastCB.filter(F.action == "builder"))
async def cb_builder(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await show_builder(call, state, app)


@router.callback_query(BroadcastCB.filter(F.action == "editcontent"))
async def cb_edit_content(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.Broadcast.content)
    await render(call, app, t.BROADCAST_ASK, kb.cancel_kb(BroadcastCB(action="cancel")))


@router.callback_query(BroadcastCB.filter(F.action == "add"))
async def cb_add(call: CallbackQuery, state: FSMContext, app: App) -> None:
    if len(_bc_buttons(await state.get_data())) >= gb.MAX_BUTTONS:
        await call.answer(t.BC_MAX_BUTTONS, show_alert=True)
        return
    await state.set_state(AdminShell.Broadcast.button_label)
    await render(call, app, t.BC_ASK_LABEL, Kb().back(BroadcastCB(action="builder")).markup())


@router.message(AdminShell.Broadcast.button_label, F.text, ~F.text.startswith("/"))
async def msg_label(message: Message, state: FSMContext, app: App) -> None:
    label = (message.text or "").strip()
    if not label or len(label) > 64:
        await message.answer(t.BC_LABEL_BAD)
        return
    await state.update_data(bc_label=label)
    await state.set_state(None)
    picker = Kb().row(
        blue(t.BC_COLOR_BLUE, BroadcastCB(action="color", arg="blue")),
        green(t.BC_COLOR_GREEN, BroadcastCB(action="color", arg="green")),
        red(t.BC_COLOR_RED, BroadcastCB(action="color", arg="red")),
    )
    picker.back(BroadcastCB(action="builder"))
    await render(message, app, t.BC_ASK_COLOR.format(label=esc(label)), picker.markup())


async def _show_target(event: Message | CallbackQuery, app: App, state: FSMContext, label: str) -> None:
    await state.set_state(AdminShell.Broadcast.button_target)
    picker = Kb()
    for key, lbl in deeplink.TARGETS.items():
        picker.row(blue(lbl, BroadcastCB(action="target", arg=key)))
    picker.row(green(t.BC_TARGET_CUSTOM, BroadcastCB(action="target", arg="_url")))
    picker.back(BroadcastCB(action="builder"))
    await render(event, app, t.BC_ASK_TARGET.format(label=esc(label)), picker.markup())


@router.callback_query(BroadcastCB.filter(F.action == "color"))
async def cb_color(call: CallbackQuery, callback_data: BroadcastCB, state: FSMContext, app: App) -> None:
    color = callback_data.arg if callback_data.arg in gb.COLORS else gb.DEFAULT_COLOR
    await state.update_data(bc_color=color)
    data = await state.get_data()
    await _show_target(call, app, state, str(data.get("bc_label") or ""))


@router.callback_query(BroadcastCB.filter(F.action == "target"))
async def cb_target(call: CallbackQuery, callback_data: BroadcastCB, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    label = str(data.get("bc_label") or "")
    color = str(data.get("bc_color") or gb.DEFAULT_COLOR)
    if callback_data.arg == "_url":
        await state.set_state(AdminShell.Broadcast.button_url)
        await render(call, app, t.BC_ASK_URL, Kb().back(BroadcastCB(action="builder")).markup())
        return
    if not deeplink.is_target(callback_data.arg):
        await call.answer()
        return
    buttons = _bc_buttons(data)
    buttons.append({"label": label, "target": callback_data.arg, "color": color})
    await state.update_data(bc_buttons=buttons, bc_label=None, bc_color=None)
    await call.answer(t.BC_BUTTON_ADDED.format(label=label))
    await show_builder(call, state, app)


@router.message(AdminShell.Broadcast.button_url, F.text, ~F.text.startswith("/"))
async def msg_url(message: Message, state: FSMContext, app: App) -> None:
    url = (message.text or "").strip()
    if not (url.startswith("http://") or url.startswith("https://")) or " " in url or len(url) > 256:
        await message.answer(t.BC_BAD_URL)
        return
    data = await state.get_data()
    buttons = _bc_buttons(data)
    buttons.append({"label": str(data.get("bc_label") or ""), "url": url, "color": str(data.get("bc_color") or gb.DEFAULT_COLOR)})
    await state.update_data(bc_buttons=buttons, bc_label=None, bc_color=None)
    await show_builder(message, state, app)


@router.callback_query(BroadcastCB.filter(F.action == "clear"))
async def cb_clear(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.update_data(bc_buttons=[])
    await call.answer(t.BC_BUTTONS_CLEARED)
    await show_builder(call, state, app)


@router.callback_query(BroadcastCB.filter(F.action == "preview"))
async def cb_preview(call: CallbackQuery, state: FSMContext, app: App, bot: Bot) -> None:
    data = await state.get_data()
    if not data.get("message_id"):
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    markup = await gb.markup_for(app, bot, _bc_buttons(data))
    with contextlib.suppress(Exception):
        await call.answer()
    try:
        await bot.copy_message(call.from_user.id, int(data["chat_id"]), int(data["message_id"]), reply_markup=markup)
        await bot.send_message(call.from_user.id, t.BC_PREVIEW_NOTE)
    except TelegramAPIError as exc:
        await call.answer(esc(str(exc))[:180], show_alert=True)
    await show_builder(call, state, app)


@router.callback_query(BroadcastCB.filter(F.action == "review"))
async def cb_review(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    if not data.get("message_id"):
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    await _show_confirm(call, state, app, session)


# ================================================================ send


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
    buttons = _bc_buttons(data)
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
        buttons=buttons,
    )
    session.add(broadcast)
    await session.commit()
    if not await app.enqueue("broadcast_job", broadcast.id):
        # Shared hosting / REDIS_MODE=db: run directly on the persistent asyncio loop
        # with an executor-free DNS resolver (avoids Passenger ThreadPoolExecutor shutdown errors).
        bc_id = broadcast.id

        async def _run_inprocess() -> None:
            import socket
            from aiogram.client.session.aiohttp import AiohttpSession
            from aiohttp.abc import AbstractResolver

            class _DirectResolver(AbstractResolver):
                async def resolve(
                    self,
                    host: str,
                    port: int = 0,
                    family: socket.AddressFamily = socket.AF_UNSPEC,
                ) -> list[dict[str, object]]:
                    infos = socket.getaddrinfo(host, port, family=family, type=socket.SOCK_STREAM)
                    return [
                        {
                            "hostname": host,
                            "host": sockaddr[0],
                            "port": sockaddr[1],
                            "family": fam,
                            "proto": proto,
                            "flags": socket.AI_NUMERICHOST,
                        }
                        for fam, _typ, proto, _canon, sockaddr in infos
                    ]

                async def close(self) -> None:
                    return None

            bc_session = AiohttpSession(limit=20)
            bc_session._connector_init["resolver"] = _DirectResolver()
            bc_bot = Bot(token=bot.token, session=bc_session, default=bot.default)
            try:
                await run_broadcast(app, bc_bot, bc_id)
            except Exception:
                logger.exception("In-process broadcast %s failed", bc_id)
                async with app.session_factory() as err_session:
                    row = await err_session.get(Broadcast, bc_id)
                    if row is not None and row.status in ACTIVE:
                        row.status = BroadcastStatus.CANCELLED.value
                        row.finished_at = datetime.now(timezone.utc)
                        await err_session.commit()
            finally:
                with contextlib.suppress(Exception):
                    await bc_session.close()

        task = asyncio.create_task(_run_inprocess(), name=f"broadcast-{bc_id}")
        _INPROCESS_TASKS.add(task)
        task.add_done_callback(_INPROCESS_TASKS.discard)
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
