"""Builds the Bot and Dispatcher (shared by app.main and the tests)."""

from __future__ import annotations

import contextlib
import logging

from aiogram import Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.enums import ParseMode
from aiogram.fsm.storage.base import BaseStorage
from aiogram.exceptions import TelegramAPIError
from aiogram.types import BotCommand, BotCommandScopeChat, BotCommandScopeDefault, ErrorEvent

from app.core.context import App
from app.core.vipbot import VipBot
from app.handlers import get_routers
from app.middlewares.base import DbSessionMiddleware, ForceJoinMiddleware, MenuGuardMiddleware, ThrottlingMiddleware, UserMiddleware
from app.middlewares.botlicense import BotLicenseMiddleware
from app.middlewares.trace import TraceMiddleware


def create_bot(app: App, session: BaseSession | None = None) -> VipBot:
    kwargs = {}
    if session is not None:
        kwargs["session"] = session
    elif app.config.telegram_api_url:
        from aiogram.client.session.aiohttp import AiohttpSession
        from aiogram.client.telegram import TelegramAPIServer

        kwargs["session"] = AiohttpSession(api=TelegramAPIServer.from_base(app.config.telegram_api_url))
    return VipBot(
        app.config.bot_token.get_secret_value(),
        emoji_service=app.emoji,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
        **kwargs,
    )


def create_dispatcher(app: App, storage: BaseStorage, *, throttle: bool = True) -> Dispatcher:
    dp = Dispatcher(storage=storage, app=app)
    app.fsm_storage = storage
    app.dp = dp
    for observer in (dp.message, dp.callback_query):
        if throttle:
            observer.outer_middleware(ThrottlingMiddleware())
        observer.outer_middleware(DbSessionMiddleware())
        observer.outer_middleware(UserMiddleware())
        observer.outer_middleware(BotLicenseMiddleware())
        observer.middleware(TraceMiddleware())
        observer.middleware(MenuGuardMiddleware())
        observer.middleware(ForceJoinMiddleware())
    dp.include_routers(*get_routers())
    dp.errors.register(on_error)
    return dp


logger = logging.getLogger(__name__)


async def on_error(event: ErrorEvent, **data: object) -> bool:
    """A handler failed: log it with the update (for `vipbot logs bot`) and tell the user instead of
    leaving the button spinning."""
    from app.texts import common

    update = event.update
    call, message = update.callback_query, update.message
    where = f"callback {call.data!r}" if call else f"message {(message.text or '')[:40]!r}" if message else update.event_type
    user_id = (call.from_user.id if call else message.from_user.id if message and message.from_user else None)
    logger.error("Handler failed for %s from %s", where, user_id, exc_info=event.exception)
    with contextlib.suppress(TelegramAPIError):
        if call is not None:
            await call.answer(common.ERROR, show_alert=True)
        elif message is not None:
            await message.answer(common.ERROR)
    await _journal(event, data.get("app"), data.get("bot"), where, user_id)
    return True


async def _journal(event: ErrorEvent, app: object, bot: object, where: str, user_id: int | None) -> None:
    """Record the error for «عیب‌یابی هوشمند» and alert the super admins (once per error and hour)."""
    from app.keyboards.common import AdminCB
    from app.services import diagnostics
    from app.services.notify import safe_send
    from app.texts import diagnostics as t
    from app.ui.buttons import Kb, green
    from app.utils.text import esc

    if app is None:
        return
    try:
        entry, alert = await diagnostics.record_error(app, event.exception, where=where, user_id=user_id)  # type: ignore[arg-type]
        if not alert or bot is None:
            return
        text = t.ADMIN_ALERT.format(
            where=esc(entry["where"]), user=t.ERROR_USER.format(user=user_id) if user_id else "",
            type=esc(entry["type"]), message=esc(entry["message"][:200]),
            hint=t.ERROR_HINT.format(hint=esc(entry["hint"])) if entry["hint"] else "",
        )
        markup = Kb().row(green(t.BTN_DIAG, AdminCB(section="diag"))).markup()
        for admin_id in app.config.admin_ids:  # type: ignore[attr-defined]
            if admin_id != user_id:
                await safe_send(bot, admin_id, text, markup)  # type: ignore[arg-type]
    except Exception:
        logger.warning("Could not journal the error", exc_info=True)


async def set_commands(bot: VipBot, app: App) -> None:
    await bot.set_my_commands(
        [BotCommand(command="start", description="منوی اصلی"), BotCommand(command="menu", description="منوی اصلی")],
        scope=BotCommandScopeDefault(),
    )
    for admin_id in await app.admin_ids():
        try:
            await bot.set_my_commands(
                [
                    BotCommand(command="start", description="منوی اصلی"),
                    BotCommand(command="admin", description="پنل مدیریت"),
                ],
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
        except Exception:  # the admin has not started the bot yet
            continue
