"""Broadcast job and the daily admin report.

* `broadcast_job(ctx, broadcast_id)` copies the admin's message to every non-banned user (keyset
  pagination over user ids), ~22 messages/second to stay under Telegram's limits, handles
  RetryAfter / blocked users, persists counters every 50 sends, honours "stop" (status CANCELLED)
  and reports to the admin when done. It resumes where it stopped if the worker restarts.
* `daily_report(ctx)` runs every 5 minutes and sends the admins a summary of the day once, at about
  23:50 local time (config TIMEZONE, Tehran by default).

Owner: feature F. Job signature: `async def job(ctx: dict, ...)`; `ctx["app"]` is the App and
`ctx["bot"]` the VipBot.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from arq import cron
from sqlalchemy import func, select, update

from app.core.context import App
from app.db.enums import BroadcastStatus, InvoiceKind, InvoiceStatus, ServiceStatus, TicketStatus
from app.db.models import Broadcast, Invoice, Service, Ticket, User
from app.services.notify import notify_admins, safe_send
from app.services.settings import K
from app.texts import admin as t
from app.utils.jalali import jdate_long
from app.utils.text import esc, money

logger = logging.getLogger(__name__)

SEND_INTERVAL = 0.045  # seconds between two messages (~22/s, below Telegram's ~30/s global limit)
BATCH_SIZE = 500  # user ids loaded per query
PERSIST_EVERY = 50  # save counters / check for "stop" every N sends
MAX_ATTEMPTS = 5
RETRY_MARGIN = 0.5
REPORT_HOUR = 23
REPORT_MINUTE = 45  # the report goes out in the first run at/after 23:45 local time


async def _sleep(seconds: float) -> None:
    await asyncio.sleep(seconds)


class SourceMissing(Exception):
    """The admin's original message no longer exists (it was deleted)."""


def _progress_key(broadcast_id: int) -> str:
    return f"vipbot:broadcast:{broadcast_id}:last_id"


async def _deliver(bot: Bot, chat_id: int, from_chat_id: int, message_id: int, reply_markup: Any = None) -> bool:
    """Copy the message to one user. True = delivered, False = failed (blocked, deactivated, ...)."""
    for _ in range(MAX_ATTEMPTS):
        try:
            await bot.copy_message(chat_id, from_chat_id, message_id, reply_markup=reply_markup)
            return True
        except TelegramRetryAfter as exc:
            await _sleep(exc.retry_after + RETRY_MARGIN)
        except TelegramForbiddenError:
            return False
        except TelegramBadRequest as exc:
            text = str(exc).lower()
            if "message to copy not found" in text or "message_id_invalid" in text:
                raise SourceMissing(str(exc)) from exc
            return False
        except (TelegramNetworkError, TelegramServerError):
            await _sleep(1)
        except TelegramAPIError as exc:
            logger.warning("Broadcast copy to %s failed: %s", chat_id, exc)
            return False
    return False


async def _persist(app: App, broadcast_id: int, sent: int, failed: int, last_id: int) -> bool:
    """Save counters; returns True if the broadcast was stopped meanwhile."""
    async with app.session_factory() as session:
        status = (
            await session.execute(
                update(Broadcast)
                .where(Broadcast.id == broadcast_id)
                .values(sent=sent, failed=failed)
                .returning(Broadcast.status)
            )
        ).scalar_one_or_none()
        await session.commit()
    try:
        await app.redis.set(_progress_key(broadcast_id), last_id, ex=7 * 24 * 3600)
    except Exception:
        pass
    return status != BroadcastStatus.RUNNING.value


def _duration(start: datetime, end: datetime) -> str:
    seconds = max(0, int((end - start).total_seconds()))
    if seconds < 60:
        return f"{seconds} ثانیه"
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes} دقیقه و {seconds} ثانیه"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} ساعت و {minutes} دقیقه"


async def run_broadcast(app: App, bot: Bot, broadcast_id: int, *, max_seconds: float | None = None) -> dict[str, int] | None:
    """Send a queued broadcast. Returns the final counters (None if there was nothing to do)."""
    async with app.session_factory() as session:
        broadcast = (
            await session.execute(select(Broadcast).where(Broadcast.id == broadcast_id).with_for_update())
        ).scalar_one_or_none()
        if broadcast is None or broadcast.status not in (BroadcastStatus.QUEUED.value, BroadcastStatus.RUNNING.value):
            return None
        broadcast.status = BroadcastStatus.RUNNING.value
        from_chat_id, message_id, admin_id = broadcast.from_chat_id, broadcast.message_id, broadcast.admin_id
        sent, failed, total, created_at = broadcast.sent, broadcast.failed, broadcast.total, broadcast.created_at
        buttons = list(broadcast.buttons or [])
        await session.commit()

    # Inline "glass" buttons attached to every copied message (built once; same for all users).
    from app.ui import glass_buttons as gb

    reply_markup = await gb.markup_for(app, bot, buttons)

    last_id = 0
    if sent or failed:  # resuming after a worker restart
        try:
            last_id = int(await app.redis.get(_progress_key(broadcast_id)) or 0)
        except Exception:
            last_id = 0
    started = datetime.now(timezone.utc)
    stopped = source_missing = timed_out = False
    pending = 0
    while not stopped:
        if max_seconds is not None and (datetime.now(timezone.utc) - started).total_seconds() >= max_seconds:
            timed_out = True
            break
        async with app.session_factory() as session:
            ids = (
                await session.execute(
                    select(User.id)
                    .where(User.is_banned.is_(False), User.id > last_id, User.created_at <= created_at)
                    .order_by(User.id)
                    .limit(BATCH_SIZE)
                )
            ).scalars().all()
        if not ids:
            break
        for user_id in ids:
            if max_seconds is not None and (datetime.now(timezone.utc) - started).total_seconds() >= max_seconds:
                timed_out = True
                break
            try:
                delivered = await _deliver(bot, user_id, from_chat_id, message_id, reply_markup)
            except SourceMissing:
                source_missing = stopped = True
                break
            if delivered:
                sent += 1
            else:
                failed += 1
            last_id = user_id
            pending += 1
            if pending >= PERSIST_EVERY:
                pending = 0
                if await _persist(app, broadcast_id, sent, failed, last_id):
                    stopped = True
                    break
            await _sleep(SEND_INTERVAL)

    if timed_out:
        await _persist(app, broadcast_id, sent, failed, last_id)
        return {"total": total, "sent": sent, "failed": failed}

    finished = datetime.now(timezone.utc)
    async with app.session_factory() as session:
        await session.execute(update(Broadcast).where(Broadcast.id == broadcast_id).values(sent=sent, failed=failed))
        if source_missing:
            await session.execute(
                update(Broadcast)
                .where(Broadcast.id == broadcast_id)
                .values(status=BroadcastStatus.CANCELLED.value, finished_at=finished)
            )
        else:
            # Keep CANCELLED (and its stop time) when an admin stopped it; otherwise it is DONE.
            await session.execute(
                update(Broadcast)
                .where(Broadcast.id == broadcast_id, Broadcast.status == BroadcastStatus.RUNNING.value)
                .values(status=BroadcastStatus.DONE.value, finished_at=finished)
            )
        await session.commit()
        status = (await session.execute(select(Broadcast.status).where(Broadcast.id == broadcast_id))).scalar_one()
    try:
        await app.redis.delete(_progress_key(broadcast_id))
    except Exception:
        pass

    from app.keyboards.admin import BroadcastCB
    from app.ui.buttons import Kb, blue

    report = t.BROADCAST_REPORT.format(
        id=broadcast_id,
        status=t.BROADCAST_STATUS.get(status, status),
        sent=f"{sent:,}",
        failed=f"{failed:,}",
        total=f"{total:,}",
        duration=_duration(started, finished),
    )
    if source_missing:
        report += t.BROADCAST_SOURCE_MISSING
    markup = Kb().row(blue(t.BTN_BROADCAST_VIEW, BroadcastCB(action="view", id=broadcast_id))).markup()
    await safe_send(bot, admin_id, report, markup)
    logger.info("Broadcast %s finished: %s sent, %s failed, status %s", broadcast_id, sent, failed, status)
    return {"sent": sent, "failed": failed, "total": total}


async def broadcast_job(ctx: dict[str, Any], broadcast_id: int) -> dict[str, int] | None:
    return await run_broadcast(ctx["app"], ctx["bot"], broadcast_id)


# ================================================================ daily report


async def build_daily_report(app: App, now: datetime | None = None) -> str:
    from app.handlers.admin.home import collect_stats, local_day_start

    now = now or datetime.now(timezone.utc)
    start = local_day_start(app, now)
    async with app.session_factory() as session:
        stats = await collect_stats(session, start, now + timedelta(seconds=1))
        receipts = (
            await session.execute(select(func.count(Invoice.id)).where(Invoice.status == InvoiceStatus.REVIEW.value))
        ).scalar_one()
        pending = (
            await session.execute(select(func.count(Service.id)).where(Service.status == ServiceStatus.PENDING.value))
        ).scalar_one()
        open_tickets = (
            await session.execute(select(func.count(Ticket.id)).where(Ticket.status == TicketStatus.OPEN.value))
        ).scalar_one()

    order = list(t.KIND_TITLES)
    purchase = InvoiceKind.PURCHASE.value
    lines = [
        t.DAILY_SALES_LINE.format(
            icon=t.KIND_ICONS.get(kind, "•"),
            kind=t.KIND_TITLES.get(kind, esc(kind)),
            count=values[purchase][0],
            sum=money(values[purchase][1]),
        )
        for kind, values in sorted(stats.sales.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else 99)
        if purchase in values
    ]
    renew_count, renew_sum = stats.total_for(InvoiceKind.RENEWAL.value)
    return t.DAILY_REPORT.format(
        shop=esc(await app.settings.get(K.SHOP_NAME)),
        date=jdate_long(now, app.config.tz),
        new_users=f"{stats.new_users:,}",
        total_users=f"{stats.total_users:,}",
        active_users=f"{stats.active_users:,}",
        topup_sum=money(stats.topup_sum),
        topup_count=stats.topup_count,
        sales="\n".join(lines) or t.DAILY_NO_SALES,
        renew_count=renew_count,
        renew_sum=money(renew_sum),
        sales_total=money(stats.sales_total),
        tickets=stats.tickets,
        receipts=receipts,
        pending=pending,
        open_tickets=open_tickets,
    )


async def send_daily_report(app: App, bot: Bot, now: datetime | None = None, *, force: bool = False) -> bool:
    """Send today's report to the admins once per local day (around 23:50). Returns True if sent."""
    now = now or datetime.now(timezone.utc)
    local = now.astimezone(app.config.tz)
    if not force and (local.hour, local.minute) < (REPORT_HOUR, REPORT_MINUTE):
        return False
    key = f"vipbot:daily_report:{local.date().isoformat()}"
    try:
        if not await app.redis.set(key, 1, nx=True, ex=3 * 24 * 3600):
            return False
    except Exception:
        logger.warning("Redis unavailable; sending the daily report without de-duplication")
    text = await build_daily_report(app, now)
    await notify_admins(bot, app, text)
    return True


async def daily_report(ctx: dict[str, Any]) -> bool:
    return await send_daily_report(ctx["app"], ctx["bot"])


FUNCTIONS: list[Any] = [broadcast_job]
CRON_JOBS: list[Any] = [cron(daily_report, minute=set(range(0, 60, 5)), second=0)]
