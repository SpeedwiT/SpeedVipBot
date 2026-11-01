"""Bot license screens of an installation: activation (admins), license status, creator login (`/creator`)
and the creator panel. While the bot is not licensed, `app.middlewares.botlicense` lets only these through."""

from __future__ import annotations

from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import Service, User
from app.filters import IsPrivate
from app.keyboards import botlicense as kb
from app.keyboards.common import AdminCB
from app.services import botlicense as bl
from app.services.settings import K
from app.states.botlicense import BotLicenseForm
from app.texts import botlicense as t
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc

router = Router(name="botlicense")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

NOT_COMMAND = ~F.text.startswith("/")
Event = Message | CallbackQuery


async def bot_line(bot: Bot, app: App) -> str:
    try:
        me = await bot.me()
        name = f"@{esc(me.username)}" if me.username else esc(me.full_name)
    except Exception:  # never let a Telegram hiccup hide the activation screen
        name = t.NONE
    return t.BOT_LINE.format(bot=name, bot_id=app.config.bot_id)


def _date(app: App, value: datetime | None) -> str:
    return jdatetime_str(value, app.config.tz) if value else t.NONE


def _remaining(status: bl.Status) -> str:
    if status.permanent:
        return t.PERMANENT
    if status.expires_at is None:
        return t.NONE
    delta = status.expires_at - bl.now()
    if delta.total_seconds() <= 0:
        return t.NONE
    return t.REMAINING.format(days=delta.days, hours=delta.seconds // 3600)


async def activation_text(app: App, bot: Bot, status: bl.Status) -> str:
    reason = status.reason if status.reason in t.REASONS else "missing"
    head = t.REASONS[reason]
    if reason == "locked":
        head = head.format(reason=t.LOCK_REASON_LINE.format(reason=esc(status.lock_reason)) if status.lock_reason else "")
    elif reason == "revoked":
        head = head.format(reason=t.LOCK_REASON_LINE.format(reason=esc(status.void_note)) if status.void_note else "")
    elif reason == "offline":
        head = head.format(verified=_date(app, status.verified_at))
    link = await bl.vendor_link(app)
    help_text = t.ACTIVATE_HELP.format(bot_line=await bot_line(bot, app), buy_hint=t.BUY_HINT if link else "")
    return f"{head}\n\n{help_text}"


async def support_link(app: App) -> str | None:
    username = await bl.vendor_bot(app)
    return f"https://t.me/{username}" if username else None


async def show_activation(event: Event, app: App, bot: Bot, status: bl.Status | None = None, note: str = "") -> None:
    status = status or await bl.status(app, fresh=True)
    can_enter = status.reason not in ("locked", "clock")
    text = await activation_text(app, bot, status)
    markup = kb.activation(await bl.vendor_link(app), can_enter=can_enter, reason=status.reason,
                           support_link=await support_link(app))
    await render(event, app, f"{note}\n\n{text}" if note else text, markup)


async def _check_text(app: App) -> str:
    info = await app.settings.get(K.BOT_LICENSE_CHECK) or {}
    try:
        when = _date(app, datetime.fromisoformat(info["at"]))
    except (KeyError, TypeError, ValueError):
        return t.CHECK_NEVER
    return (t.CHECK_OK if info.get("ok") else t.CHECK_FAILED).format(date=when)


async def status_text(app: App, bot: Bot, status: bl.Status) -> str:
    line = await bot_line(bot, app)
    if status.vendor:
        state = t.STATE_LOCKED if status.locked else t.STATE_VENDOR
        return t.VENDOR_STATUS.format(bot_line=line, state=state, fingerprint=bl.fingerprint())
    if status.locked:
        state = t.STATE_LOCKED
    else:
        state = t.STATE_ACTIVE if status.active else t.STATE_INACTIVE
    last = status.last
    return t.STATUS.format(
        bot_line=line,
        state=state,
        kind=kb.kind(0) if status.permanent else (kb.kind(last.days) if last else t.NONE),
        activated=_date(app, status.activated_at),
        expires=t.PERMANENT if status.permanent else _date(app, status.expires_at),
        remaining=_remaining(status) if status.active else t.NONE,
        count=status.activations,
        last=esc(last.code[-8:]) if last else t.NONE,
        deadline=_date(app, last.activate_before) if last else t.NONE,
        check=await _check_text(app),
    )


async def show_status(event: Event, app: App, bot: Bot) -> None:
    status = await bl.status(app, fresh=True)
    if not status.active and not status.vendor:
        await show_activation(event, app, bot, status)
        return
    await render(event, app, await status_text(app, bot, status),
                 kb.status(await bl.vendor_link(app), vendor=status.vendor))


# ---------------------------------------------------------------------------- activation / status


@router.callback_query(AdminCB.filter(F.section == "botlicense"))
@router.callback_query(kb.BlCB.filter(F.action.in_({"home", "status", "cancel"})))
async def cb_home(call: CallbackQuery, callback_data: AdminCB | kb.BlCB, app: App, bot: Bot, state: FSMContext,
                  is_admin: bool = False) -> None:
    await state.clear()
    if not is_admin:
        await call.answer(t.USER_INACTIVE, show_alert=True)
        return
    if isinstance(callback_data, kb.BlCB) and callback_data.action == "home" and not bl.is_vendor(app):
        await bl.online_check(app)  # «بررسی دوباره»: ask the server now
    await show_status(call, app, bot)


@router.callback_query(kb.BlCB.filter(F.action == "server"))
async def cb_server(call: CallbackQuery, app: App, state: FSMContext, is_admin: bool = False) -> None:
    if not is_admin:
        await call.answer(t.USER_INACTIVE, show_alert=True)
        return
    await state.set_state(BotLicenseForm.server)
    await render(call, app, t.ASK_SERVER, kb.cancel_code())


@router.message(BotLicenseForm.server, F.text, NOT_COMMAND)
async def msg_server(message: Message, app: App, state: FSMContext, bot: Bot, is_admin: bool = False) -> None:
    if not is_admin:
        await state.clear()
        return
    url = bl.normalize_server(message.text)
    if url is None:
        await render(message, app, f"{t.SERVER_INVALID}\n\n{t.ASK_SERVER}", kb.cancel_code())
        return
    await bl.add_servers(app, [url], first=True)
    await state.clear()
    from app.services import license_watch

    await license_watch.write_known_servers(app)  # let the host updater reach the new address too
    answer = await bl.online_check(app)
    status = await bl.status(app, fresh=True)
    if answer is not None and status.active:
        await render(message, app, t.SERVER_OK, kb.after_activation())
        return
    await show_activation(message, app, bot, status, t.SERVER_OK if answer is not None else t.SERVER_SAVED_FAILED)


@router.callback_query(kb.BlCB.filter(F.action == "code"))
async def cb_code(call: CallbackQuery, app: App, state: FSMContext, is_admin: bool = False) -> None:
    if not is_admin:
        await call.answer(t.USER_INACTIVE, show_alert=True)
        return
    await state.set_state(BotLicenseForm.code)
    await render(call, app, t.ASK_CODE.format(bot_id=app.config.bot_id), kb.cancel_code())


@router.message(BotLicenseForm.code, F.text, NOT_COMMAND)
@router.message(F.text.func(bl.looks_like_license))  # a code pasted without pressing the button
async def msg_code(message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot,
                   is_admin: bool = False) -> None:
    if not is_admin:
        await state.clear()
        return
    try:
        try:
            username = (await bot.me()).username
        except Exception:
            username = None
        item = await bl.activate(app, session, message.text, user_id=message.from_user.id if message.from_user else None,
                                 bot_username=username)
    except bl.BotLicenseError as exc:
        error = t.CODE_ERRORS.get(exc.reason, t.CODE_ERRORS["invalid"])
        await render(message, app, f"{error}\n\n{t.ASK_CODE.format(bot_id=app.config.bot_id)}", kb.cancel_code())
        return
    await session.commit()
    await state.clear()
    status = await bl.status(app, fresh=True)
    text = t.ACTIVATED.format(
        kind=kb.kind(item.days), activated=_date(app, item.activated_at),
        expires=t.PERMANENT if status.permanent else _date(app, status.expires_at),
    )
    await render(message, app, text, kb.after_activation())


@router.message(BotLicenseForm.code)
@router.message(BotLicenseForm.server)
async def msg_code_not_text(message: Message, app: App) -> None:
    await render(message, app, t.TEXT_ONLY, kb.cancel_code())


# ---------------------------------------------------------------------------- creator login / panel


async def show_creator_panel(event: Event, app: App, session: AsyncSession, bot: Bot, note: str = "") -> None:
    status = await bl.status(app, fresh=True)
    users = await session.scalar(select(func.count()).select_from(User))
    services = await session.scalar(select(func.count()).select_from(Service))
    if status.vendor:
        state = t.STATE_LOCKED if status.locked else t.STATE_VENDOR
    elif status.locked:
        state = t.STATE_LOCKED
    else:
        state = t.STATE_ACTIVE if status.active else t.STATE_INACTIVE
    text = t.CREATOR_PANEL.format(
        bot_line=await bot_line(bot, app), state=state,
        expires=t.PERMANENT if status.permanent else _date(app, status.expires_at),
        users=users or 0, services=services or 0,
        admins=", ".join(str(x) for x in sorted(app.config.admin_ids)),
        creators=", ".join(str(x) for x in sorted(await bl.creator_ids(app))) or t.NONE,
    )
    await render(event, app, f"{note}\n\n{text}" if note else text, kb.creator_panel(status.locked))


@router.message(Command("creator"))
async def cmd_creator(message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    user_id = message.from_user.id if message.from_user else None
    if await bl.is_creator(app, user_id):
        await state.clear()
        await show_creator_panel(message, app, session, bot)
        return
    await state.set_state(BotLicenseForm.creator)
    await render(message, app, t.ASK_CREATOR, kb.cancel_code())


@router.message(BotLicenseForm.creator, F.text, NOT_COMMAND)
async def msg_creator(message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    if message.from_user is None:
        return
    try:
        await bl.login_creator(app, message.from_user.id, message.text)
    except bl.BotLicenseError as exc:
        error = t.CREATOR_ERRORS.get(exc.reason, t.CREATOR_ERRORS["invalid"])
        await render(message, app, f"{error}\n\n{t.ASK_CREATOR}", kb.cancel_code(), delete_user_message=True)
        if exc.reason == "too_many":
            await state.clear()
        return
    await state.clear()
    await show_creator_panel(message, app, session, bot, t.CREATOR_WELCOME)


async def _creator_only(call: CallbackQuery, app: App) -> bool:
    if await bl.is_creator(app, call.from_user.id):
        return True
    await call.answer(t.NOT_CREATOR, show_alert=True)
    return False


@router.callback_query(kb.BlCB.filter(F.action == "creator"))
async def cb_creator(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    if await _creator_only(call, app):
        await show_creator_panel(call, app, session, bot)


@router.callback_query(kb.BlCB.filter(F.action == "lock"))
async def cb_lock(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not await _creator_only(call, app):
        return
    await state.set_state(BotLicenseForm.lock_reason)
    await render(call, app, t.ASK_LOCK_REASON, kb.lock_reason())


@router.message(BotLicenseForm.lock_reason, F.text, NOT_COMMAND)
async def msg_lock_reason(message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    if message.from_user is None or not await bl.is_creator(app, message.from_user.id):
        await state.clear()
        return
    await state.clear()
    await bl.set_locked(app, True, (message.text or "").strip()[:300])
    await show_creator_panel(message, app, session, bot, t.LOCKED_DONE)


@router.callback_query(kb.BlCB.filter(F.action == "lock_skip"))
async def cb_lock_skip(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    if await _creator_only(call, app):
        await bl.set_locked(app, True)
        await show_creator_panel(call, app, session, bot, t.LOCKED_DONE)


@router.callback_query(kb.BlCB.filter(F.action == "unlock"))
async def cb_unlock(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    if await _creator_only(call, app):
        await bl.set_locked(app, False)
        await show_creator_panel(call, app, session, bot, t.UNLOCKED_DONE)


@router.callback_query(kb.BlCB.filter(F.action == "logout"))
async def cb_logout(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    if call.from_user.id in await bl.creator_ids(app):
        await bl.logout_creator(app, call.from_user.id)
    await render(call, app, t.LOGGED_OUT, kb.after_activation())


@router.message(BotLicenseForm.creator)
@router.message(BotLicenseForm.lock_reason)
async def msg_not_text(message: Message, app: App) -> None:
    await render(message, app, t.TEXT_ONLY, kb.cancel_code())

