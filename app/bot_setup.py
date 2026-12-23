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
from app.middlewares.loading import ButtonLoadingMiddleware
from app.middlewares.phone_verify import PhoneVerifyMiddleware
from app.middlewares.rules import RulesMiddleware
from app.middlewares.trace import TraceMiddleware


def create_bot(app: App, session: BaseSession | None = None) -> VipBot:
    from aiogram.client.session.aiohttp import AiohttpSession
    from aiogram.client.telegram import TelegramAPIServer

    from app.core.retry_middleware import RetryRequestMiddleware

    kwargs = {}
    if session is None:
        if app.config.telegram_api_url:
            session = AiohttpSession(api=TelegramAPIServer.from_base(app.config.telegram_api_url))
        else:
            session = AiohttpSession()
    # Retry transient Telegram HTTP errors transparently so a brief network blip never surfaces
    # to a handler as a hard failure (and never trains the admin to ignore diagnostics alerts).
    session.middleware(RetryRequestMiddleware())
    kwargs["session"] = session
    return VipBot(
        app.config.bot_token.get_secret_value(),
        emoji_service=app.emoji,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
        **kwargs,
    )


def create_dispatcher(
    app: App, storage: BaseStorage, *, throttle: bool = True, button_loading: bool = True
) -> Dispatcher:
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
        observer.middleware(PhoneVerifyMiddleware())
        observer.middleware(RulesMiddleware())
        if button_loading:
            observer.middleware(ButtonLoadingMiddleware())
    dp.chat_member.outer_middleware(DbSessionMiddleware())
    dp.include_routers(*get_routers())
    dp.errors.register(on_error)
    return dp


logger = logging.getLogger(__name__)


async def on_error(event: ErrorEvent, **data: object) -> bool:
    """A handler failed: log it with the update (for `SpeediT logs bot`) and tell the user instead of
    leaving the button spinning.

    For transient network errors we skip the user-facing 'try again' message too — the follow-up
    sendMessage would hit the same broken network, and when it recovers aiogram redelivers the
    original update anyway. Spamming 'something failed' on every blip trains users to ignore it.
    """
    from app.texts import common

    update = event.update
    call, message = update.callback_query, update.message
    where = f"callback {call.data!r}" if call else f"message {(message.text or '')[:40]!r}" if message else update.event_type
    user_id = (call.from_user.id if call else message.from_user.id if message and message.from_user else None)
    transient = _is_transient_network_error(event.exception)
    benign = _is_benign_telegram_error(event.exception)
    if benign:
        logger.debug("Ignored benign Telegram error for %s from %s: %r", where, user_id, event.exception)
        return True
    if transient:
        logger.warning("Transient network blip for %s from %s: %r", where, user_id, event.exception)
    else:
        logger.error("Handler failed for %s from %s", where, user_id, exc_info=event.exception)
        with contextlib.suppress(TelegramAPIError):
            if call is not None:
                await call.answer(common.ERROR, show_alert=True)
            elif message is not None:
                await message.answer(common.ERROR)
    await _journal(event, data.get("app"), data.get("bot"), where, user_id)
    return True


_TRANSIENT_NETWORK_EXCEPTIONS = (
    "TelegramNetworkError", "TelegramServerError", "TelegramRetryAfter", "RestartingTelegram",
    "ClientConnectorError", "ServerDisconnectedError", "ClientOSError", "ConnectionResetError",
    "TimeoutError", "ServerTimeoutError", "ClientHttpProxyError",
)


_BENIGN_TELEGRAM_MARKERS = (
    "bot was blocked by the user",
    "user is deactivated",
    "chat not found",
    "bot was kicked",
    "message is not modified",
    "query is too old",
    "message to delete not found",
    "message to edit not found",
)


def _is_benign_telegram_error(exc: BaseException) -> bool:
    """User-side blocks or harmless Telegram race conditions that are not bot bugs."""
    if type(exc).__name__ == "TelegramForbiddenError":
        return True
    msg = str(exc).lower()
    return any(m in msg for m in _BENIGN_TELEGRAM_MARKERS)


def _is_transient_network_error(exc: BaseException) -> bool:
    """A real network blip Telegram or the HTTP stack recovers from by itself.

    These errors are noise for the admin diagnostics journal — they don't reflect a bug in the
    bot and the user's next tap already works. We log them and skip the admin alert."""
    name = type(exc).__name__
    if any(h in name for h in _TRANSIENT_NETWORK_EXCEPTIONS):
        return True
    message = str(exc).lower()
    return any(
        s in message for s in (
            "timeout", "timed out", "bad gateway", "connection reset",
            "server disconnected", "temporarily unavailable", "cannot connect to host",
        )
    )


async def _journal(event: ErrorEvent, app: object, bot: object, where: str, user_id: int | None) -> None:
    """Record the error for «عیب‌یابی هوشمند» and alert the super admins (once per error and hour).

    Transient network/Telegram blips (``TelegramNetworkError``, server disconnects, bad gateways)
    are kept out of the admin alert path entirely — they aren't bugs, aiogram will retry on the
    next getUpdates / user tap, and alerting on them trains admins to ignore real errors."""
    if _is_transient_network_error(event.exception):
        return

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
