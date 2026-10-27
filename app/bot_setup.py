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
from app.middlewares.base import DbSessionMiddleware, ForceJoinMiddleware, ThrottlingMiddleware, UserMiddleware
from app.middlewares.botlicense import BotLicenseMiddleware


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
    for observer in (dp.message, dp.callback_query):
        if throttle:
            observer.outer_middleware(ThrottlingMiddleware())
        observer.outer_middleware(DbSessionMiddleware())
        observer.outer_middleware(UserMiddleware())
        observer.outer_middleware(BotLicenseMiddleware())
        observer.middleware(ForceJoinMiddleware())
    dp.include_routers(*get_routers())
    dp.errors.register(on_error)
    return dp


logger = logging.getLogger(__name__)


async def on_error(event: ErrorEvent) -> bool:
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
    return True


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
