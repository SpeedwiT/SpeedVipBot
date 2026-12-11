"""Force-join membership checks, temporary suspension when leaving sponsor channels, and automatic restoration.

* `missing_channels()` checks active `ForceJoinChannel`s (with optional 5-minute Redis cache for interactive
  updates; live checks for the "I joined" button and the hourly audit).
* `suspend_user_for_force_join()` marks the user's bot account as temporarily disabled (`is_joined=False`,
  `force_join_suspended=True`), clears join caches, and disables any ACTIVE VPN services on their panels
  (`status=SUSPENDED`, `force_join_suspended=True`).
* `restore_user_from_force_join()` restores the user's bot account and re-enables any VPN services that were
  disabled by force-join (marking expired ones EXPIRED if their expiry passed while suspended).
* `run_force_join_audit()` runs every 1 hour in the worker (and on demand from the admin panel): checks joined
  users / users with active services, suspends and notifies leavers once, and auto-restores users who rejoined.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections import Counter
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from aiogram import Bot
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup
from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ProductKind, ServiceStatus
from app.db.models import ForceJoinChannel, Panel, Service, User, VpnAccount
from app.keyboards.common import ForceJoinCB, MenuCB
from app.services import vpn as vpn_service
from app.services.notify import safe_send
from app.services.panels.base import NotSupported, PanelError, UserNotFound
from app.services.settings import K
from app.texts import common
from app.ui.buttons import Kb, blue, green

logger = logging.getLogger(__name__)

JOIN_CACHE_SECONDS = 300
AUDIT_BATCH = 200
AUDIT_CONCURRENCY = 8
AUDIT_LOCK_KEY = "vipbot:force_join:audit_lock"
AUDIT_LOCK_TTL = 300
FORCE_JOIN_MODE_BOT_ONLY = "bot_only"
FORCE_JOIN_MODE_BOT_AND_VPN = "bot_and_vpn"
_JOINED_STATUSES = {
    ChatMemberStatus.CREATOR,
    ChatMemberStatus.ADMINISTRATOR,
    ChatMemberStatus.MEMBER,
    ChatMemberStatus.RESTRICTED,
}

_CHANNEL_ERROR_MARKERS = (
    "chat not found",
    "bot is not a member",
    "bot was kicked",
    "member list is inaccessible",
    "chat_admin_required",
    "need administrator rights",
)
_USER_UNVERIFIABLE_MARKERS = (
    "user not found",
    "user_id_invalid",
    "participant_id_invalid",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _join_key(chat_id: int, user_id: int) -> str:
    return f"vipbot:joined:{chat_id}:{user_id}"


def force_join_keyboard(channels: list[ForceJoinChannel]) -> InlineKeyboardMarkup:
    kb = Kb()
    for channel in channels:
        kb.row(blue(f"{channel.title} 📢", url=channel.invite_link))
    kb.row(green(common.BTN_JOINED, ForceJoinCB(action="check")))
    return kb.markup()


def reactivated_keyboard() -> InlineKeyboardMarkup:
    return Kb().row(blue(common.BTN_HOME, MenuCB(action="home"))).markup()


async def clear_join_cache(app: App, user_id: int, chat_ids: Iterable[int]) -> None:
    keys = [_join_key(chat_id, user_id) for chat_id in chat_ids]
    if not keys:
        return
    with contextlib.suppress(Exception):
        await app.redis.delete(*keys)


async def _get_member_status(
    bot: Any,
    chat_id: int,
    user_id: int,
) -> tuple[bool | None, str | None]:
    """Check one channel membership.

    Returns `(joined, error_kind)`:
      * `(True, None)` — member (or cannot safely deny)
      * `(False, None)` — confirmed not in the channel
      * `(None, "channel")` — channel itself is unreachable / bot is not admin
      * `(None, "user")` — Telegram cannot resolve this user id (deleted / invalid)
    """
    for attempt in range(2):
        try:
            member = await bot.get_chat_member(chat_id, user_id)
            return member.status in _JOINED_STATUSES, None
        except TelegramRetryAfter as exc:
            if attempt == 0:
                await asyncio.sleep(min(float(exc.retry_after) + 0.5, 10.0))
                continue
            logger.warning("Force-join check rate-limited on channel %s for user %s", chat_id, user_id)
            return None, "rate_limit"
        except TelegramForbiddenError as exc:
            logger.warning("Force-join check forbidden for channel %s: %s", chat_id, exc)
            return None, "channel"
        except TelegramBadRequest as exc:
            msg = str(exc).lower()
            if any(marker in msg for marker in _USER_UNVERIFIABLE_MARKERS):
                return None, "user"
            if any(marker in msg for marker in _CHANNEL_ERROR_MARKERS):
                logger.warning("Force-join check unavailable for channel %s: %s", chat_id, exc)
                return None, "channel"
            logger.warning("Force-join bad request for channel %s user %s: %s", chat_id, user_id, exc)
            return None, "channel"
        except TelegramAPIError as exc:
            logger.warning("Force-join check failed for channel %s: %s", chat_id, exc)
            return None, "channel"
    return None, "rate_limit"


async def missing_channels(
    app: App,
    bot: Any,
    session: AsyncSession,
    user_id: int,
    *,
    use_cache: bool = True,
    channels: list[ForceJoinChannel] | None = None,
) -> list[ForceJoinChannel]:
    """Active force-join channels the user has not joined."""
    if channels is None:
        channels = list(
            (await session.execute(select(ForceJoinChannel).where(ForceJoinChannel.is_active.is_(True)))).scalars().all()
        )
    missing: list[ForceJoinChannel] = []
    for channel in channels:
        key = _join_key(channel.chat_id, user_id)
        if use_cache:
            try:
                if await app.redis.get(key):
                    continue
            except Exception:
                pass
        joined, err = await _get_member_status(bot, channel.chat_id, user_id)
        if err is not None:
            # Never lock a user out because a channel lost bot admin rights or Telegram errored.
            continue
        if joined:
            with contextlib.suppress(Exception):
                await app.redis.set(key, 1, ex=JOIN_CACHE_SECONDS)
        else:
            with contextlib.suppress(Exception):
                await app.redis.delete(key)
            missing.append(channel)
    return missing


async def _set_vpn_panel_enabled(app: App, session: AsyncSession, service: Service, enabled: bool) -> bool:
    """Toggle a VPN service on its panel. Returns True if DB status may transition (or no panel)."""
    account = await session.get(VpnAccount, service.id)
    if account is None or not account.panel_id:
        return True
    panel = await session.get(Panel, account.panel_id)
    if panel is None or not panel.is_active:
        return True
    try:
        client = vpn_service.get_client(panel, app)
        await asyncio.wait_for(
            client.set_user_enabled(account.username, enabled, panel_ref=account.panel_ref),
            timeout=vpn_service.PANEL_TIMEOUT,
        )
        return True
    except (UserNotFound, NotSupported):
        return True
    except (PanelError, TimeoutError, Exception) as exc:
        logger.warning(
            "Force-join could not %s VPN service #%s (%s) on panel #%s: %s",
            "enable" if enabled else "disable",
            service.id,
            account.username,
            panel.id,
            exc,
        )
        return False


async def leave_mode(app: App) -> str:
    value = str(await app.settings.get(K.FORCE_JOIN_LEAVE_MODE) or FORCE_JOIN_MODE_BOT_AND_VPN).strip().lower()
    return FORCE_JOIN_MODE_BOT_ONLY if value == FORCE_JOIN_MODE_BOT_ONLY else FORCE_JOIN_MODE_BOT_AND_VPN


async def disable_user_active_vpns(app: App, session: AsyncSession, user: User) -> int:
    """Disable all ACTIVE VPN services of `user` on their panels and mark them force-join suspended."""
    services = (
        await session.execute(
            select(Service).where(
                Service.user_id == user.id,
                Service.kind == ProductKind.VPN.value,
                Service.status == ServiceStatus.ACTIVE.value,
            )
        )
    ).scalars().all()
    disabled = 0
    for service in services:
        if await _set_vpn_panel_enabled(app, session, service, False):
            service.status = ServiceStatus.SUSPENDED.value
            service.force_join_suspended = True
            disabled += 1
    await session.flush()
    return disabled


async def restore_user_suspended_vpns(app: App, session: AsyncSession, user: User) -> int:
    """Re-enable VPN services of `user` that were previously suspended by force-join."""
    services = (
        await session.execute(
            select(Service).where(
                Service.user_id == user.id,
                Service.force_join_suspended.is_(True),
            )
        )
    ).scalars().all()
    now = _utcnow()
    restored = 0
    for service in services:
        if service.expires_at is not None and service.expires_at <= now:
            service.status = ServiceStatus.EXPIRED.value
            service.force_join_suspended = False
            continue
        if service.kind == ProductKind.VPN.value:
            if await _set_vpn_panel_enabled(app, session, service, True):
                service.status = ServiceStatus.ACTIVE.value
                service.force_join_suspended = False
                restored += 1
        else:
            service.status = ServiceStatus.ACTIVE.value
            service.force_join_suspended = False
            restored += 1
    await session.flush()
    return restored


async def restore_all_suspended_vpns(app: App) -> int:
    """Re-enable all VPN services suspended by force-join (used when switching to bot_only mode)."""
    restored = 0
    async with app.session_factory() as session:
        services = (
            await session.execute(select(Service).where(Service.force_join_suspended.is_(True)))
        ).scalars().all()
        now = _utcnow()
        for service in services:
            if service.expires_at is not None and service.expires_at <= now:
                service.status = ServiceStatus.EXPIRED.value
                service.force_join_suspended = False
                continue
            if service.kind == ProductKind.VPN.value:
                if await _set_vpn_panel_enabled(app, session, service, True):
                    service.status = ServiceStatus.ACTIVE.value
                    service.force_join_suspended = False
                    restored += 1
            else:
                service.status = ServiceStatus.ACTIVE.value
                service.force_join_suspended = False
                restored += 1
        await session.commit()
    return restored


async def suspend_user_for_force_join(
    app: App,
    session: AsyncSession,
    user: User,
    *,
    channel_ids: Iterable[int] = (),
    disable_vpn: bool = True,
) -> int:
    """Temporarily deactivate a user's bot account (and active VPN services when `disable_vpn` is True)."""
    user.is_joined = False
    user.force_join_suspended = True
    await clear_join_cache(app, user.id, channel_ids)
    disabled = await disable_user_active_vpns(app, session, user) if disable_vpn else 0
    await session.flush()
    return disabled


async def restore_user_from_force_join(
    app: App,
    session: AsyncSession,
    user: User,
) -> int:
    """Re-activate a user's bot account and any VPN services previously suspended by force-join."""
    user.is_joined = True
    user.force_join_suspended = False
    restored = await restore_user_suspended_vpns(app, session, user)
    await session.flush()
    return restored


async def _restore_all_suspended(app: App, bot: Bot, *, notify: bool) -> dict[str, int]:
    """When force-join is disabled or has no active channels, release any temporarily suspended users."""
    stats: Counter[str] = Counter()
    last_id = 0
    while True:
        notifications: list[int] = []
        async with app.session_factory() as session:
            users = (
                await session.execute(
                    select(User)
                    .where(User.force_join_suspended.is_(True), User.id > last_id)
                    .order_by(User.id)
                    .limit(AUDIT_BATCH)
                )
            ).scalars().all()
            if not users:
                break
            last_id = users[-1].id
            for user in users:
                stats["checked"] += 1
                restored_svcs = await restore_user_from_force_join(app, session, user)
                stats["restored"] += 1
                stats["services_restored"] += restored_svcs
                notifications.append(user.id)
            await session.commit()
        if notify:
            for user_id in notifications:
                if await safe_send(bot, user_id, common.FORCE_JOIN_REACTIVATED, reactivated_keyboard()):
                    stats["notified"] += 1
        if len(users) < AUDIT_BATCH:
            break
    return dict(stats)


async def _probe_user_channels(
    app: App,
    bot: Any,
    channels: list[ForceJoinChannel],
    user_id: int,
    broken_channels: set[int],
) -> tuple[list[ForceJoinChannel], bool]:
    """Check all verifiable active channels for one user without cache.

    Returns `(missing, skipped_user)`.
    """
    missing: list[ForceJoinChannel] = []
    for channel in channels:
        if channel.chat_id in broken_channels:
            continue
        joined, err = await _get_member_status(bot, channel.chat_id, user_id)
        if err == "channel":
            broken_channels.add(channel.chat_id)
            continue
        if err == "user":
            return [], True
        if err is not None:
            return [], True
        key = _join_key(channel.chat_id, user_id)
        if joined:
            with contextlib.suppress(Exception):
                await app.redis.set(key, 1, ex=JOIN_CACHE_SECONDS)
        else:
            with contextlib.suppress(Exception):
                await app.redis.delete(key)
            missing.append(channel)
    return missing, False


async def run_force_join_audit(app: App, bot: Bot, *, notify: bool = True) -> dict[str, int]:
    """Check active force-join channels for all joined / active-service users.

    Users who left any active sponsor channel are temporarily deactivated (bot account + active VPN
    configs) and notified once; users who rejoined are automatically reactivated and notified.
    """
    locked = True
    try:
        locked = bool(await app.redis.set(AUDIT_LOCK_KEY, "1", nx=True, ex=AUDIT_LOCK_TTL))
    except Exception:
        locked = True
    if not locked:
        return {"skipped_locked": 1}

    try:
        return await _run_force_join_audit_inner(app, bot, notify=notify)
    finally:
        with contextlib.suppress(Exception):
            await app.redis.delete(AUDIT_LOCK_KEY)


async def _run_force_join_audit_inner(app: App, bot: Bot, *, notify: bool = True) -> dict[str, int]:
    if not await app.settings.get(K.FORCE_JOIN_ENABLED):
        return await _restore_all_suspended(app, bot, notify=notify)

    async with app.session_factory() as session:
        channels = list(
            (
                await session.execute(
                    select(ForceJoinChannel)
                    .where(ForceJoinChannel.is_active.is_(True))
                    .order_by(ForceJoinChannel.id)
                )
            )
            .scalars()
            .all()
        )
    if not channels:
        return await _restore_all_suspended(app, bot, notify=notify)

    mode = await leave_mode(app)
    disable_vpn = mode == FORCE_JOIN_MODE_BOT_AND_VPN
    admin_ids = await app.admin_ids()
    stats: Counter[str] = Counter()
    broken_channels: set[int] = set()
    semaphore = asyncio.Semaphore(AUDIT_CONCURRENCY)
    last_id = 0
    channel_ids = [c.chat_id for c in channels]

    while True:
        async with app.session_factory() as session:
            has_active_service = exists().where(
                Service.user_id == User.id,
                Service.status == ServiceStatus.ACTIVE.value,
            )
            conds = [
                User.is_banned.is_(False),
                User.id > last_id,
                or_(User.is_joined.is_(True), User.force_join_suspended.is_(True), has_active_service),
            ]
            if admin_ids:
                conds.append(User.id.notin_(admin_ids))
            users = (
                await session.execute(select(User).where(*conds).order_by(User.id).limit(AUDIT_BATCH))
            ).scalars().all()
            if not users:
                break
            last_id = users[-1].id
            user_ids = [u.id for u in users]

        async def check_one(uid: int) -> tuple[int, list[ForceJoinChannel], bool]:
            async with semaphore:
                if len(broken_channels) >= len(channels):
                    return uid, [], True
                missing, skipped = await _probe_user_channels(app, bot, channels, uid, broken_channels)
                return uid, missing, skipped

        results = await asyncio.gather(*(check_one(uid) for uid in user_ids))
        if len(broken_channels) >= len(channels):
            logger.warning("Force-join audit aborted: all active channels are unreachable")
            break

        to_send: list[tuple[int, str, InlineKeyboardMarkup]] = []
        async with app.session_factory() as session:
            users_by_id = {
                u.id: u
                for u in (await session.execute(select(User).where(User.id.in_(user_ids)))).scalars().all()
            }
            for uid, missing, skipped in results:
                user = users_by_id.get(uid)
                if user is None or skipped:
                    stats["skipped"] += 1
                    continue
                stats["checked"] += 1
                if missing:
                    if not user.force_join_suspended:
                        disabled = await suspend_user_for_force_join(
                            app, session, user, channel_ids=channel_ids, disable_vpn=disable_vpn
                        )
                        stats["suspended"] += 1
                        stats["services_disabled"] += disabled
                        msg_text = (
                            common.FORCE_JOIN_LEFT_SUSPENDED_VPN.format(count=disabled)
                            if disable_vpn and disabled > 0
                            else common.FORCE_JOIN_LEFT_SUSPENDED
                        )
                        to_send.append((user.id, msg_text, force_join_keyboard(missing)))
                    else:
                        stats["still_missing"] += 1
                        if disable_vpn:
                            newly_disabled = await disable_user_active_vpns(app, session, user)
                            if newly_disabled > 0:
                                stats["services_disabled"] += newly_disabled
                                to_send.append(
                                    (
                                        user.id,
                                        common.FORCE_JOIN_LEFT_SUSPENDED_VPN.format(count=newly_disabled),
                                        force_join_keyboard(missing),
                                    )
                                )
                        else:
                            restored_vpns = await restore_user_suspended_vpns(app, session, user)
                            stats["services_restored"] += restored_vpns
                else:
                    if user.force_join_suspended:
                        restored = await restore_user_from_force_join(app, session, user)
                        stats["restored"] += 1
                        stats["services_restored"] += restored
                        to_send.append((user.id, common.FORCE_JOIN_REACTIVATED, reactivated_keyboard()))
                    elif not user.is_joined:
                        user.is_joined = True
            await session.commit()

        if notify:
            for uid, text, markup in to_send:
                if await safe_send(bot, uid, text, markup):
                    stats["notified"] += 1

        if len(user_ids) < AUDIT_BATCH:
            break

    if stats:
        logger.info("Force-join audit: %s", dict(stats))
    return dict(stats)
