"""Private ("Only visible to you") welcome message inside sponsor channels upon join."""

from __future__ import annotations

import contextlib
import logging
from typing import Any

from aiogram import Bot, Router
from aiogram.enums import ChatMemberStatus, ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import ChatMemberUpdated, EphemeralMessageParameters
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import ForceJoinChannel
from app.services.force_join import clear_join_cache
from app.services.settings import K
from app.texts import common
from app.ui.buttons import Kb, green
from app.utils.text import esc

logger = logging.getLogger(__name__)

router = Router(name="channel_join")

_DEBOUNCE_SECONDS = 15


def _is_member(member: Any) -> bool:
    status = getattr(member, "status", None)
    if status in {ChatMemberStatus.CREATOR, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.MEMBER}:
        return True
    if status == ChatMemberStatus.RESTRICTED:
        return bool(getattr(member, "is_member", False))
    return False


async def _bot_username(app: App, bot: Bot) -> str | None:
    cached = getattr(app, "_cached_bot_username", None)
    if cached:
        return str(cached)
    try:
        me = await bot.get_me()
    except Exception:
        return None
    username = (me.username or "").strip().lstrip("@")
    if username:
        setattr(app, "_cached_bot_username", username)
    return username or None


def format_channel_welcome(template: str, *, channel: str, shop: str, name: str) -> str:
    """Safely render channel welcome template without failing on unexpected braces."""
    return (
        template.replace("{channel}", esc(channel))
        .replace("{shop}", esc(shop))
        .replace("{name}", esc(name))
    )


@router.chat_member()
async def on_channel_join(event: ChatMemberUpdated, app: App, session: AsyncSession, bot: Bot) -> None:
    if event.chat.type not in {ChatType.CHANNEL, ChatType.SUPERGROUP}:
        return
    if _is_member(event.old_chat_member) or not _is_member(event.new_chat_member):
        return
    user = getattr(event.new_chat_member, "user", None)
    if user is None or user.is_bot:
        return

    await clear_join_cache(app, user.id, [event.chat.id])

    if not await app.settings.get(K.CHANNEL_WELCOME_ENABLED):
        return

    channel = (
        await session.execute(
            select(ForceJoinChannel).where(
                ForceJoinChannel.chat_id == event.chat.id,
                ForceJoinChannel.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    if channel is None:
        return

    debounce_key = f"vipbot:ch_welcome:{event.chat.id}:{user.id}"
    acquired = True
    try:
        acquired = bool(await app.redis.set(debounce_key, "1", ex=_DEBOUNCE_SECONDS, nx=True))
    except Exception:
        acquired = True
    if not acquired:
        return

    shop = str(await app.settings.get(K.SHOP_NAME) or "SpeedVipBot")
    template = str(await app.settings.get(K.CHANNEL_WELCOME_TEXT) or "")
    if not template.strip():
        return
    text = format_channel_welcome(
        template,
        channel=event.chat.title or channel.title or shop,
        shop=shop,
        name=user.full_name or user.first_name or "کاربر",
    )

    username = await _bot_username(app, bot)
    markup = (
        Kb().row(green(common.BTN_ENTER_BOT, url=f"https://t.me/{username}?start=fj")).markup()
        if username
        else None
    )

    try:
        await bot.send_message(
            chat_id=event.chat.id,
            text=text,
            reply_markup=markup,
            disable_web_page_preview=True,
            ephemeral_message_parameters=EphemeralMessageParameters(receiver_user_id=user.id),
        )
    except TelegramAPIError as exc:
        # Never fall back to a public channel broadcast; ephemeral welcomes must remain private.
        logger.debug("Ephemeral channel welcome failed in %s for %s: %s", event.chat.id, user.id, exc)
    except Exception:
        logger.warning("Unexpected error sending ephemeral channel welcome", exc_info=True)
