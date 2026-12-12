"""Force-join channels (section='force_join'): list, detail (toggle / bot admin check / delete with
confirm), global on/off and the add FSM (forward/@username/id -> title -> invite link -> confirm).

/start is never blocked by force join (foundation middleware); this section only manages the list.

Owner: feature F.
"""

from __future__ import annotations

import contextlib
import re

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, MessageOriginChannel, MessageOriginChat
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import ForceJoinChannel, User
from app.filters import IsAdmin, IsPrivate
from app.handlers.admin.home import claim_once, new_token
from app.keyboards import admin as kb
from app.keyboards.admin import ForceJoinAdminCB
from app.keyboards.common import AdminCB
from app.services.force_join import (
    FORCE_JOIN_MODE_BOT_AND_VPN,
    FORCE_JOIN_MODE_BOT_ONLY,
    leave_mode,
    restore_all_suspended_vpns,
    run_force_join_audit,
)
from app.services.settings import DEFAULT_CHANNEL_WELCOME, K
from app.states.admin import AdminShell
from app.texts import admin as t
from app.texts import common
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, fit, to_en_digits

router = Router(name="admin.force_join")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

TITLE_MAX = 40
LINK_RE = re.compile(r"^(?:https?://)?(?:t\.me|telegram\.me)/(\S+)$", re.IGNORECASE)
USERNAME_RE = re.compile(r"^@?([A-Za-z][A-Za-z0-9_]{3,31})$")
_ADMIN_STATUSES = {ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.CREATOR}
_CHAT_TYPES = {ChatType.CHANNEL, ChatType.SUPERGROUP, ChatType.GROUP}


def _cb(action: str, channel_id: int = 0) -> ForceJoinAdminCB:
    return ForceJoinAdminCB(action=action, id=channel_id)


def normalize_link(text: str) -> str | None:
    match = LINK_RE.match(text.strip())
    if not match:
        return None
    return f"https://t.me/{match.group(1)}"


async def bot_is_admin(bot: Bot, chat_id: int) -> bool | None:
    """True/False, or None when the chat cannot be reached at all."""
    try:
        member = await bot.get_chat_member(chat_id, bot.id)
    except TelegramAPIError:
        return None
    return member.status in _ADMIN_STATUSES


# ================================================================ list / detail


async def show_list(event: Message | CallbackQuery, app: App, session: AsyncSession, note: str = "") -> None:
    channels = (await session.execute(select(ForceJoinChannel).order_by(ForceJoinChannel.id))).scalars().all()
    enabled = bool(await app.settings.get(K.FORCE_JOIN_ENABLED))
    cw_enabled = bool(await app.settings.get(K.CHANNEL_WELCOME_ENABLED))
    mode = await leave_mode(app)
    mode_label = t.FJ_MODE_BOT_ONLY if mode == FORCE_JOIN_MODE_BOT_ONLY else t.FJ_MODE_BOT_AND_VPN
    suspended = int(
        await session.scalar(select(func.count()).select_from(User).where(User.force_join_suspended.is_(True))) or 0
    )
    text = t.FJ_HOME.format(
        status=t.ON if enabled else t.OFF,
        mode=mode_label,
        ch_welcome=t.ON if cw_enabled else t.OFF,
        count=len(channels),
        active=sum(1 for c in channels if c.is_active),
        suspended=f"{suspended:,}",
    )
    if not channels:
        text += t.FJ_EMPTY_NOTE
    if note:
        text = f"{note}\n\n{text}"
    markup = Kb()
    for channel in channels:
        label = t.FJ_CHANNEL_ITEM.format(title=fit(channel.title, 28), mark="✅" if channel.is_active else "⛔️")
        markup.row(blue(label, _cb("view", channel.id)))
    markup.row(green(t.BTN_FJ_ADD, _cb("add")))
    markup.row(green(t.BTN_FJ_ON if enabled else t.BTN_FJ_OFF, _cb("toggle_all")))
    markup.row(blue(t.BTN_FJ_LEAVE_MODE, _cb("mode")))
    markup.row(green(t.BTN_FJ_CW_ON, _cb("cw_toggle")) if cw_enabled else blue(t.BTN_FJ_CW_OFF, _cb("cw_toggle")))
    markup.row(blue(t.BTN_FJ_CW_EDIT, _cb("cw_edit")))
    if channels:
        markup.row(blue(t.BTN_FJ_AUDIT_NOW, _cb("audit")))
    markup.back(AdminCB(section="home"))
    await render(event, app, text, markup.markup())


@router.callback_query(AdminCB.filter(F.section == "force_join"))
async def fj_home(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await show_list(call, app, session)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "list"))
async def fj_list(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await show_list(call, app, session)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "cancel"))
async def fj_cancel(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await call.answer(common.CANCELLED)
    await show_list(call, app, session)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "toggle_all"))
async def fj_toggle_all(call: CallbackQuery, app: App, session: AsyncSession, bot: Bot) -> None:
    value = not bool(await app.settings.get(K.FORCE_JOIN_ENABLED))
    await app.settings.set(K.FORCE_JOIN_ENABLED, value)
    await session.commit()
    if not value:
        await run_force_join_audit(app, bot)
    await call.answer(t.FJ_ON_TOAST if value else t.FJ_OFF_TOAST)
    await show_list(call, app, session)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "mode"))
async def fj_toggle_mode(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    current = await leave_mode(app)
    new_mode = FORCE_JOIN_MODE_BOT_ONLY if current == FORCE_JOIN_MODE_BOT_AND_VPN else FORCE_JOIN_MODE_BOT_AND_VPN
    await app.settings.set(K.FORCE_JOIN_LEAVE_MODE, new_mode)
    await session.commit()
    if new_mode == FORCE_JOIN_MODE_BOT_ONLY:
        await restore_all_suspended_vpns(app)
    else:
        await app.enqueue("check_force_join")
    await call.answer(t.FJ_MODE_BOT_ONLY_TOAST if new_mode == FORCE_JOIN_MODE_BOT_ONLY else t.FJ_MODE_BOT_AND_VPN_TOAST)
    await show_list(call, app, session)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "audit"))
async def fj_audit(call: CallbackQuery, app: App, session: AsyncSession, bot: Bot) -> None:
    with contextlib.suppress(TelegramAPIError):
        await call.answer()
    await session.commit()
    stats = await run_force_join_audit(app, bot)
    note = t.FJ_AUDIT_DONE.format(
        checked=f"{stats.get('checked', 0):,}",
        suspended=f"{stats.get('suspended', 0):,}",
        restored=f"{stats.get('restored', 0):,}",
    )
    await show_list(call, app, session, note=note)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "cw_toggle"))
async def fj_cw_toggle(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    value = not bool(await app.settings.get(K.CHANNEL_WELCOME_ENABLED))
    await app.settings.set(K.CHANNEL_WELCOME_ENABLED, value)
    await call.answer(t.FJ_CW_ON_TOAST if value else t.FJ_CW_OFF_TOAST)
    await show_list(call, app, session)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "cw_edit"))
async def fj_cw_edit(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.ChannelWelcome.text)
    current = str(await app.settings.get(K.CHANNEL_WELCOME_TEXT) or DEFAULT_CHANNEL_WELCOME)
    markup = (
        Kb()
        .row(blue(t.BTN_FJ_CW_RESET, _cb("cw_reset")))
        .back(_cb("cancel"))
        .markup()
    )
    await render(call, app, t.FJ_CW_PROMPT.format(current=current), markup)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "cw_reset"))
async def fj_cw_reset(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await app.settings.set(K.CHANNEL_WELCOME_TEXT, DEFAULT_CHANNEL_WELCOME)
    await call.answer(t.FJ_CW_RESET_DONE)
    await show_list(call, app, session)


@router.message(AdminShell.ChannelWelcome.text)
async def fj_cw_text_input(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    content = (message.html_text or message.text or "").strip()
    if not content:
        await message.answer(t.TEXT_ONLY)
        return
    await state.clear()
    await app.settings.set(K.CHANNEL_WELCOME_TEXT, content[:1500])
    await show_list(message, app, session, note=t.FJ_CW_SAVED)


async def show_detail(call: CallbackQuery, app: App, channel: ForceJoinChannel, check: str = "") -> None:
    text = t.FJ_DETAIL.format(
        title=esc(channel.title),
        chat_id=channel.chat_id,
        link=esc(channel.invite_link),
        status=t.ON if channel.is_active else t.OFF,
        created=jdatetime_str(channel.created_at, app.config.tz),
        check=check,
    )
    markup = Kb()
    markup.row(
        red(t.BTN_FJ_DISABLE, _cb("toggle", channel.id)) if channel.is_active else green(t.BTN_FJ_ENABLE, _cb("toggle", channel.id)),
        blue(t.BTN_FJ_CHECK, _cb("check", channel.id)),
    )
    markup.row(red(t.BTN_FJ_DELETE, _cb("del", channel.id)))
    markup.back(_cb("list"))
    await render(call, app, text, markup.markup())


async def _channel(call: CallbackQuery, session: AsyncSession, channel_id: int) -> ForceJoinChannel | None:
    channel = await session.get(ForceJoinChannel, channel_id) if channel_id else None
    if channel is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
    return channel


@router.callback_query(ForceJoinAdminCB.filter(F.action == "view"))
async def fj_view(call: CallbackQuery, callback_data: ForceJoinAdminCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    channel = await _channel(call, session, callback_data.id)
    if channel is None:
        await show_list(call, app, session)
        return
    await show_detail(call, app, channel)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "toggle"))
async def fj_toggle(call: CallbackQuery, callback_data: ForceJoinAdminCB, app: App, session: AsyncSession) -> None:
    channel = await _channel(call, session, callback_data.id)
    if channel is None:
        await show_list(call, app, session)
        return
    channel.is_active = not channel.is_active
    await session.commit()
    await call.answer(t.FJ_ENABLED_TOAST if channel.is_active else t.FJ_DISABLED_TOAST)
    await show_detail(call, app, channel)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "check"))
async def fj_check(call: CallbackQuery, callback_data: ForceJoinAdminCB, app: App, session: AsyncSession, bot: Bot) -> None:
    channel = await _channel(call, session, callback_data.id)
    if channel is None:
        await show_list(call, app, session)
        return
    status = await bot_is_admin(bot, channel.chat_id)
    check = t.FJ_BOT_CHECK_FAILED if status is None else (t.FJ_BOT_ADMIN_OK if status else t.FJ_BOT_NOT_ADMIN)
    await show_detail(call, app, channel, check)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "del"))
async def fj_delete_ask(call: CallbackQuery, callback_data: ForceJoinAdminCB, app: App, session: AsyncSession) -> None:
    channel = await _channel(call, session, callback_data.id)
    if channel is None:
        await show_list(call, app, session)
        return
    markup = kb.danger_confirm(_cb("del_ok", channel.id), _cb("view", channel.id), t.BTN_DELETE_CONFIRM)
    await render(call, app, t.FJ_DELETE_CONFIRM.format(title=esc(channel.title)), markup)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "del_ok"))
async def fj_delete(call: CallbackQuery, callback_data: ForceJoinAdminCB, app: App, session: AsyncSession) -> None:
    channel = await session.get(ForceJoinChannel, callback_data.id)
    if channel is None:
        await call.answer(t.ALREADY_DONE)
    else:
        await session.delete(channel)
        await session.commit()
        await call.answer(t.FJ_DELETED)
    await show_list(call, app, session)


# ================================================================ add (FSM)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "add"))
async def fj_add(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.ForceJoin.chat)
    await render(call, app, t.FJ_ASK_CHAT, kb.force_join_cancel())


async def _resolve(message: Message, bot: Bot) -> tuple[dict | None, str | None]:
    """(chat info, error) from a forwarded post, @username or numeric id."""
    origin = message.forward_origin
    target: int | str | None = None
    if isinstance(origin, MessageOriginChannel):
        target = origin.chat.id
    elif isinstance(origin, MessageOriginChat):
        target = origin.sender_chat.id
    elif origin is not None:
        return None, t.FJ_CHAT_INVALID
    elif message.text:
        text = to_en_digits(message.text.strip())
        if re.fullmatch(r"-?\d{5,20}", text):
            target = int(text)
        else:
            match = USERNAME_RE.match(text) or USERNAME_RE.match(text.rsplit("/", 1)[-1])
            if match:
                target = "@" + match.group(1)
    if target is None:
        return None, t.FJ_CHAT_INVALID
    try:
        chat = await bot.get_chat(target)
    except TelegramAPIError:
        return None, t.FJ_CHAT_NOT_FOUND
    if chat.type not in _CHAT_TYPES:
        return None, t.FJ_NOT_CHANNEL
    title = chat.title or (f"@{chat.username}" if chat.username else str(chat.id))
    if not await bot_is_admin(bot, chat.id):
        return None, t.FJ_BOT_NOT_ADMIN_ERROR.format(title=esc(title))
    return {"chat_id": chat.id, "chat_title": title[:128], "username": chat.username}, None


def _title_prompt(data: dict) -> str:
    return t.FJ_ASK_TITLE.format(title=esc(data["chat_title"]), max=TITLE_MAX)


def _title_kb() -> object:
    return Kb().row(blue(t.BTN_FJ_USE_TITLE, _cb("use_title"))).cancel(_cb("cancel")).markup()


@router.message(AdminShell.ForceJoin.chat)
async def fj_chat_input(message: Message, state: FSMContext, app: App, session: AsyncSession, bot: Bot) -> None:
    info, error = await _resolve(message, bot)
    if info is not None:
        exists = (
            await session.execute(select(ForceJoinChannel.id).where(ForceJoinChannel.chat_id == info["chat_id"]))
        ).scalar_one_or_none()
        if exists:
            info, error = None, t.FJ_EXISTS
    if info is None:
        await render(message, app, f"{error}\n\n{t.FJ_ASK_CHAT}", kb.force_join_cancel())
        return
    await state.update_data(**info)
    await state.set_state(AdminShell.ForceJoin.title)
    await render(message, app, _title_prompt(info), _title_kb())


async def _ask_link(event: Message | CallbackQuery, state: FSMContext, app: App, error: str = "") -> None:
    data = await state.get_data()
    username = data.get("username")
    hint = t.FJ_PUBLIC_HINT.format(username=esc(username)) if username else t.FJ_PRIVATE_HINT
    markup = Kb()
    if username:
        markup.row(blue(t.BTN_FJ_USE_PUBLIC, _cb("use_public")))
    else:
        markup.row(green(t.BTN_FJ_CREATE_LINK, _cb("make_link")))
    markup.cancel(_cb("cancel"))
    text = t.FJ_ASK_LINK.format(hint=hint)
    await render(event, app, f"{error}\n\n{text}" if error else text, markup.markup())


async def _set_title(event: Message | CallbackQuery, state: FSMContext, app: App, title: str) -> None:
    await state.update_data(title=title)
    await state.set_state(AdminShell.ForceJoin.link)
    await _ask_link(event, state, app)


@router.message(AdminShell.ForceJoin.title)
async def fj_title_input(message: Message, state: FSMContext, app: App) -> None:
    title = (message.text or "").strip()
    if not title or len(title) > TITLE_MAX or "\n" in title:
        data = await state.get_data()
        await render(message, app, f"{t.FJ_TITLE_INVALID.format(max=TITLE_MAX)}\n\n{_title_prompt(data)}", _title_kb())
        return
    await _set_title(message, state, app, title)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "use_title"))
async def fj_use_title(call: CallbackQuery, state: FSMContext, app: App) -> None:
    if await state.get_state() != AdminShell.ForceJoin.title.state:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    data = await state.get_data()
    await _set_title(call, state, app, fit(data["chat_title"], TITLE_MAX))


async def _confirm(event: Message | CallbackQuery, state: FSMContext, app: App, link: str) -> None:
    await state.update_data(link=link, token=new_token())
    await state.set_state(AdminShell.ForceJoin.confirm)
    data = await state.get_data()
    text = t.FJ_CONFIRM.format(title=esc(data["title"]), chat_id=data["chat_id"], link=esc(link))
    await render(event, app, text, kb.confirm_cancel(_cb("ok"), _cb("cancel")))


@router.message(AdminShell.ForceJoin.link)
async def fj_link_input(message: Message, state: FSMContext, app: App) -> None:
    link = normalize_link(message.text or "")
    if link is None:
        await _ask_link(message, state, app, t.FJ_LINK_INVALID)
        return
    await _confirm(message, state, app, link)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "use_public"))
async def fj_use_public(call: CallbackQuery, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    if await state.get_state() != AdminShell.ForceJoin.link.state or not data.get("username"):
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    await _confirm(call, state, app, f"https://t.me/{data['username']}")


@router.callback_query(ForceJoinAdminCB.filter(F.action == "make_link"))
async def fj_make_link(call: CallbackQuery, state: FSMContext, app: App, bot: Bot) -> None:
    data = await state.get_data()
    if await state.get_state() != AdminShell.ForceJoin.link.state:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    try:
        invite = await bot.create_chat_invite_link(data["chat_id"], name=fit(data.get("title") or "VIP", 32))
        link = invite.invite_link
    except (TelegramAPIError, AttributeError):
        link = None
    if not link:
        await call.answer(t.FJ_LINK_FAILED, show_alert=True)
        return
    await _confirm(call, state, app, link)


@router.callback_query(ForceJoinAdminCB.filter(F.action == "ok"))
async def fj_save(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    if await state.get_state() != AdminShell.ForceJoin.confirm.state:
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    data = await state.get_data()
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    try:
        async with session.begin_nested():
            session.add(ForceJoinChannel(chat_id=int(data["chat_id"]), title=data["title"], invite_link=data["link"]))
    except IntegrityError:
        await call.answer(t.FJ_EXISTS, show_alert=True)
        await show_list(call, app, session)
        return
    await session.commit()
    await call.answer(t.FJ_ADDED.format(title=data["title"]), show_alert=True)
    await show_list(call, app, session)
