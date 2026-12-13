"""HTTP Cron tick runner for shared hosting (replaces the separate `arq` worker process).

cPanel / DirectAdmin Cron calls `GET/POST /cron/tick?key=<cron_secret>` every 1 minute.
Tasks execute within a bounded time budget under a mutual-exclusion lock, respect license gating,
and record per-task last-run timestamps so each job runs at its proper cadence.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from aiogram import Bot
from sqlalchemy import select

from app.core.context import App
from app.db.enums import BroadcastStatus
from app.db.models import Broadcast
from app.services import botlicense

logger = logging.getLogger(__name__)

LOCK_KEY = "vipbot:host_cron:lock"
LOCK_TTL = 55
DUE_KEY_PREFIX = "vipbot:host_cron:due:"
STATUS_KEY = "vipbot:host_cron:status"
DEFAULT_BUDGET_SECONDS = 22.0
BROADCAST_CHUNK_SECONDS = 10.0


@dataclass(frozen=True)
class CronTask:
    name: str
    interval_seconds: int
    licensed_only: bool
    fn: Callable[[dict[str, Any]], Awaitable[Any]]
    timeout_seconds: float = 12.0


async def _run_pending_broadcast(ctx: dict[str, Any]) -> int:
    from app.jobs.broadcast import run_broadcast

    app: App = ctx["app"]
    bot: Bot = ctx["bot"]
    async with app.session_factory() as session:
        bid = (
            await session.execute(
                select(Broadcast.id)
                .where(Broadcast.status.in_((BroadcastStatus.QUEUED.value, BroadcastStatus.RUNNING.value)))
                .order_by(Broadcast.id)
                .limit(1)
            )
        ).scalar_one_or_none()
    if bid is None:
        return 0
    await run_broadcast(app, bot, int(bid), max_seconds=BROADCAST_CHUNK_SECONDS)
    return 1


async def _poll_pending_relays(ctx: dict[str, Any]) -> int:
    from app.services import relay

    app: App = ctx["app"]
    bot: Bot = ctx["bot"]
    orders = await relay.list_relay_orders(app)
    sent = [o for o in orders if o.get("status") == "sent"]
    if not sent:
        return 0
    done = 0
    async with app.session_factory() as session:
        for order in sent[:5]:
            ok, status, _ = await relay.poll_creator(app, session, bot, order)
            if ok and status in ("issued", "rejected"):
                done += 1
        if done:
            await session.commit()
    return done


def _tasks() -> tuple[CronTask, ...]:
    from app.jobs import backup, botlicense as bl_job, broadcast, diagnostics, expiry, force_join, payments, rates, updater, vpn

    return (
        CronTask("force_join", 60, True, force_join.check_force_join, timeout_seconds=12.0),
        CronTask("gateway_payments", 60, True, payments.check_gateway_payments, timeout_seconds=10.0),
        CronTask("relay_poll", 60, True, _poll_pending_relays, timeout_seconds=8.0),
        CronTask("broadcast_chunk", 60, True, _run_pending_broadcast, timeout_seconds=BROADCAST_CHUNK_SECONDS + 2.0),
        CronTask("expire_invoices", 300, True, payments.expire_invoices, timeout_seconds=10.0),
        CronTask("usd_rates", 300, True, rates.refresh_usd_rate, timeout_seconds=8.0),
        CronTask("daily_report", 300, True, broadcast.daily_report, timeout_seconds=8.0),
        CronTask("license_online", 600, False, bl_job.bot_license_online_check, timeout_seconds=8.0),
        CronTask("auto_backup", 600, False, backup.auto_backup, timeout_seconds=15.0),
        CronTask("diagnostics", 900, False, diagnostics.auto_heal, timeout_seconds=10.0),
        CronTask("vpn_sync", 900, True, vpn.sync_vpn_services, timeout_seconds=12.0),
        CronTask("expiry_reminders", 900, True, expiry.expiry_reminders, timeout_seconds=10.0),
        CronTask("license_check", 3600, False, bl_job.bot_license_check, timeout_seconds=8.0),
        CronTask("update_check", 6 * 3600, False, updater.auto_check, timeout_seconds=8.0),
    )


async def _is_due(app: App, name: str, interval: int, now_ts: float) -> bool:
    try:
        raw = await app.redis.get(f"{DUE_KEY_PREFIX}{name}")
        if raw is None:
            return True
        last = float(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        return (now_ts - last) >= interval
    except Exception:
        return True


async def _mark_ran(app: App, name: str, now_ts: float) -> None:
    with contextlib.suppress(Exception):
        await app.redis.set(f"{DUE_KEY_PREFIX}{name}", str(int(now_ts)), ex=7 * 86400)


async def last_cron_status(app: App) -> dict[str, Any] | None:
    try:
        raw = await app.redis.get(STATUS_KEY)
        if not raw:
            return None
        data = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        return data if isinstance(data, dict) else None
    except Exception:
        return None


async def run_cron_tick(
    app: App,
    bot: Bot,
    *,
    force: bool = False,
    budget_seconds: float = DEFAULT_BUDGET_SECONDS,
) -> dict[str, Any]:
    """Execute due background jobs once under a Redis/DbRedis lock."""
    started = time.monotonic()
    locked = True
    try:
        locked = bool(await app.redis.set(LOCK_KEY, "1", nx=True, ex=LOCK_TTL))
    except Exception:
        locked = True
    if not locked:
        return {"ok": True, "busy": True, "ran": [], "errors": {}, "duration_ms": 0}

    ran: list[str] = []
    skipped: list[str] = []
    errors: dict[str, str] = {}
    ctx: dict[str, Any] = {"app": app, "bot": bot, "redis": app.redis}
    try:
        operational = True
        with contextlib.suppress(Exception):
            operational = await botlicense.operational(app)
        now_ts = time.time()

        for task in _tasks():
            elapsed = time.monotonic() - started
            if elapsed >= budget_seconds:
                skipped.append(f"{task.name}:budget")
                continue
            if task.licensed_only and not operational:
                skipped.append(f"{task.name}:unlicensed")
                continue
            if not force and not await _is_due(app, task.name, task.interval_seconds, now_ts):
                continue
            remaining = max(1.0, budget_seconds - elapsed)
            timeout = min(task.timeout_seconds, remaining)
            try:
                await asyncio.wait_for(task.fn(ctx), timeout=timeout)
                await _mark_ran(app, task.name, time.time())
                ran.append(task.name)
            except Exception as exc:
                logger.warning("Host cron task %s failed: %r", task.name, exc, exc_info=True)
                errors[task.name] = f"{type(exc).__name__}: {exc}"[:200]

        duration_ms = int((time.monotonic() - started) * 1000)
        summary = {
            "ok": True,
            "busy": False,
            "at": int(time.time()),
            "ran": ran,
            "skipped": skipped,
            "errors": errors,
            "duration_ms": duration_ms,
        }
        with contextlib.suppress(Exception):
            await app.redis.set(STATUS_KEY, json.dumps(summary, ensure_ascii=False), ex=7 * 86400)
        return summary
    finally:
        with contextlib.suppress(Exception):
            await app.redis.delete(LOCK_KEY)
