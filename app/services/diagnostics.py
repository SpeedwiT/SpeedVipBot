"""Smart troubleshooting: error journal, health checks with one-tap fixes, per-user diagnosis and tracing.

* Every unhandled handler error is recorded (Redis, last 50) with where it happened, the user and a short
  traceback; super admins get one alert per distinct error and hour.
* `run_checks()` inspects the database and its migrations, Redis, the Telegram API, the worker,
  settings, payment methods, premium emojis, panels and gateway invoices. A check that can be repaired
  carries a fix key; `apply_fix()` repairs it (run the migrations, disable a payment method that is
  switched on but not configured, reset broken settings, delete premium emojis Telegram does not know,
  verify / expire stuck gateway invoices, unblock emojis, clear caches).
* `user_report()` shows one user's form state, open invoices and card verification; the user's form
  state can be reset.
* Tracing a user records which handler answered each of their taps/messages (and the form state
  before/after), to find out why something unexpected happens for that user.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime, timezone
UTC = timezone.utc
from typing import Any

from sqlalchemy import func, select, text

from app.core.context import App
from app.services.settings import DEFAULTS, K

logger = logging.getLogger(__name__)

ERRORS_KEY = "vipbot:diag:errors"
ERRORS_KEEP = 50
ALERT_KEY = "vipbot:diag:alert:{sig}"
ALERT_EVERY = 3600
TRACE_USERS_KEY = "vipbot:diag:trace:users"
TRACE_KEY = "vipbot:diag:trace:{uid}"
TRACE_KEEP = 40
TRACE_TTL = 24 * 3600
CHECK_TIMEOUT = 15

OK, WARN, FAIL = "ok", "warn", "fail"


# ============================================================================= error journal


def signature(exc: BaseException, where: str) -> str:
    """Same error at the same place -> same signature (for de-duplicated alerts)."""
    frames = traceback.extract_tb(exc.__traceback__)
    last = f"{frames[-1].filename}:{frames[-1].lineno}" if frames else ""
    raw = f"{type(exc).__name__}|{last}|{where.split(':')[0]}"
    return hashlib.sha1(raw.encode()).hexdigest()[:12]  # noqa: S324 - not security relevant


def _short_traceback(exc: BaseException, frames: int = 4) -> str:
    items = traceback.extract_tb(exc.__traceback__)[-frames:]
    return "\n".join(f"{f.filename.split('/app/')[-1]}:{f.lineno} {f.name}" for f in items)


async def record_error(app: App, exc: BaseException, *, where: str, user_id: int | None) -> tuple[dict[str, Any], bool]:
    """Store the error; returns (entry, should_alert) - should_alert once per signature and hour."""
    sig = signature(exc, where)
    entry = {
        "at": int(time.time()),
        "sig": sig,
        "where": where[:120],
        "user": user_id,
        "type": type(exc).__name__,
        "message": str(exc)[:400],
        "trace": _short_traceback(exc),
        "hint": hint_for(exc),
    }
    alert = False
    try:
        await app.redis.lpush(ERRORS_KEY, json.dumps(entry, ensure_ascii=False))
        await app.redis.ltrim(ERRORS_KEY, 0, ERRORS_KEEP - 1)
        alert = bool(await app.redis.set(ALERT_KEY.format(sig=sig), 1, nx=True, ex=ALERT_EVERY))
    except Exception:
        logger.warning("Could not record the error", exc_info=True)
    return entry, alert


async def recent_errors(app: App, limit: int = ERRORS_KEEP) -> list[dict[str, Any]]:
    try:
        raw = await app.redis.lrange(ERRORS_KEY, 0, limit - 1)
    except Exception:
        return []
    out = []
    for item in raw:
        try:
            out.append(json.loads(item))
        except (TypeError, ValueError):
            continue
    return out


async def clear_errors(app: App) -> None:
    await app.redis.delete(ERRORS_KEY)


def hint_for(exc: BaseException) -> str:
    """A Persian hint for well-known failure kinds (empty when nothing specific is known)."""
    from app.texts import diagnostics as t

    name, message = type(exc).__name__, str(exc).lower()
    if "undefinedtable" in name.lower() or "does not exist" in message and ("relation" in message or "column" in message):
        return t.HINT_MIGRATION
    if "connection" in message and ("refused" in message or "closed" in message) or "OperationalError" in name:
        return t.HINT_DATABASE
    if "redis" in name.lower() or "redis" in message:
        return t.HINT_REDIS
    if "TelegramBadRequest" in name and ("emoji" in message or "document_invalid" in message or "entity" in message):
        return t.HINT_EMOJI
    if "TelegramBadRequest" in name and "message is not modified" in message:
        return ""
    if "Timeout" in name or "timed out" in message:
        return t.HINT_TIMEOUT
    if "PanelError" in name:
        return t.HINT_PANEL
    if "decrypt" in message or "InvalidToken" in name:
        return t.HINT_SECRET_KEY
    # transient network / Telegram blips (the "error then works on retry" kind)
    transient = ("TelegramNetworkError", "TelegramServerError", "TelegramRetryAfter", "RestartingTelegram",
                 "ClientConnector", "ServerDisconnected", "ConnectionReset", "CancelledError", "ClientOSError")
    if any(h in name for h in transient) or "bad gateway" in message or "connection reset" in message \
            or "server disconnected" in message or "temporarily unavailable" in message:
        return t.HINT_TRANSIENT
    return ""


# ============================================================================= health checks


@dataclass
class Check:
    key: str
    status: str  # ok | warn | fail
    title: str
    detail: str = ""
    fix: str | None = None  # fix key for apply_fix()


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)
    at: datetime = field(default_factory=lambda: datetime.now(UTC))

    @property
    def problems(self) -> list[Check]:
        return [c for c in self.checks if c.status != OK]

    @property
    def fixable(self) -> list[Check]:
        return [c for c in self.checks if c.fix]


async def _guard(coro: Any, key: str, title: str) -> Check:
    try:
        return await asyncio.wait_for(coro, CHECK_TIMEOUT)
    except TimeoutError:
        from app.texts import diagnostics as t

        return Check(key, FAIL, title, t.TIMEOUT)
    except Exception as exc:  # a check must never break the report
        logger.warning("Check %s failed", key, exc_info=True)
        return Check(key, FAIL, title, f"{type(exc).__name__}: {str(exc)[:160]}")


async def check_database(app: App) -> Check:
    from app.texts import diagnostics as t

    async with app.session_factory() as session:
        await session.execute(text("SELECT 1"))
    return Check("db", OK, t.CHECK_DB)


async def check_migrations(app: App) -> Check:
    import sqlalchemy as sa

    from app.db.base import Base
    from app.db.compat import dialect_name
    from app.services.backup import head_revision
    from app.texts import diagnostics as t

    head = await asyncio.to_thread(head_revision)
    async with app.session_factory() as session:
        if dialect_name(session) == "sqlite":
            existing = await session.run_sync(lambda sync_s: set(sa.inspect(sync_s.bind).get_table_names()))
            expected = {tbl.name for tbl in Base.metadata.sorted_tables}
            if expected <= existing:
                return Check("migrations", OK, t.CHECK_MIGRATIONS, t.MIGRATIONS_OK.format(rev=head or "sqlite"))
            return Check("migrations", FAIL, t.CHECK_MIGRATIONS, t.MIGRATIONS_BEHIND.format(current="incomplete", head=head))
        exists = (await session.execute(text("SELECT to_regclass('public.alembic_version')"))).scalar()
        current = (await session.execute(text("SELECT version_num FROM alembic_version LIMIT 1"))).scalar() if exists else None
    if current == head:
        return Check("migrations", OK, t.CHECK_MIGRATIONS, t.MIGRATIONS_OK.format(rev=head))
    return Check("migrations", FAIL, t.CHECK_MIGRATIONS, t.MIGRATIONS_BEHIND.format(current=current or "—", head=head),
                 fix="migrate")


async def check_redis(app: App) -> Check:
    from app.texts import diagnostics as t

    await app.redis.ping()
    return Check("redis", OK, t.CHECK_REDIS)


async def check_telegram(app: App, bot: Any) -> Check:
    from app.texts import diagnostics as t

    me = await bot.me()
    return Check("telegram", OK, t.CHECK_TELEGRAM, f"@{me.username}")


async def worker_heartbeat(app: App) -> int | None:
    """Unix time of the worker's last heartbeat. The worker writes it into the job-queue database
    (REDIS_QUEUE_DB), not the bot's main one."""
    from app.worker import HEARTBEAT_KEY

    getter = getattr(app.queue, "get", None)
    if getter is not None:
        beat = await getter(HEARTBEAT_KEY)
    else:
        from redis.asyncio import Redis

        client = Redis.from_url(app.config.redis_url(app.config.redis_queue_db))
        try:
            beat = await client.get(HEARTBEAT_KEY)
        finally:
            await client.aclose()
    try:
        return int(beat) if beat else None
    except (TypeError, ValueError):
        return None


async def check_worker(app: App) -> Check:
    from app.core.db_redis import DbRedis
    from app.services import host_cron, updater
    from app.texts import diagnostics as t

    if isinstance(app.redis, DbRedis) or app.config.run_mode == "webhook":
        status = await host_cron.last_cron_status(app)
        if status and status.get("at"):
            age = max(0, int(time.time()) - int(status["at"]))
            return Check("worker", OK if age <= 180 else WARN, t.CHECK_WORKER, t.WORKER_OK.format(age=age))
        return Check("worker", WARN, t.CHECK_WORKER, t.WORKER_DOWN)

    beat = await worker_heartbeat(app)
    fix = "worker" if updater.agent_installed(app) else None
    if beat is None:
        return Check("worker", FAIL, t.CHECK_WORKER, t.WORKER_DOWN, fix=fix)
    age = int(time.time()) - beat
    if age > 150:
        return Check("worker", WARN, t.CHECK_WORKER, t.WORKER_STALE.format(age=age), fix=fix)
    return Check("worker", OK, t.CHECK_WORKER, t.WORKER_OK.format(age=age))


def _broken_settings(values: dict[str, Any]) -> list[str]:
    """Settings whose values cannot work (min above max, negative or zero where a positive value is needed)."""
    broken = []

    def num(key: str) -> int | None:
        try:
            return int(values.get(key))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None

    for low_key, high_key in ((K.TOPUP_MIN, K.TOPUP_MAX), (K.CRYPTO_MIN, K.CRYPTO_MAX)):
        low, high = num(low_key), num(high_key)
        if low is None or high is None or low <= 0 or high < low:
            broken += [low_key, high_key]
    ttl = num(K.INVOICE_TTL_MINUTES)
    if ttl is None or not 1 <= ttl <= 1440:
        broken.append(K.INVOICE_TTL_MINUTES)
    threshold = num(K.KYC_THRESHOLD)
    if threshold is None or threshold < 0:
        broken.append(K.KYC_THRESHOLD)
    rate = num(K.USD_RATE)
    if rate is None or rate <= 0:
        broken.append(K.USD_RATE)
    return broken


async def check_settings(app: App) -> Check:
    from app.texts import diagnostics as t

    broken = _broken_settings(await app.settings.all())
    if not broken:
        return Check("settings", OK, t.CHECK_SETTINGS)
    return Check("settings", FAIL, t.CHECK_SETTINGS, t.SETTINGS_BROKEN.format(keys="، ".join(sorted(set(broken)))),
                 fix="settings")


async def _misconfigured_methods(app: App) -> list[str]:
    from app.services.payments import topup

    out = []
    async with app.session_factory() as session:
        if await app.settings.get(K.CARD_ENABLED) and not await topup.active_cards(session):
            out.append(K.CARD_ENABLED)
    if await app.settings.get(K.ZARINPAL_ENABLED) and not await app.settings.get(K.ZARINPAL_MERCHANT):
        out.append(K.ZARINPAL_ENABLED)
    if await app.settings.get(K.CUBEPAY_ENABLED) and not await app.settings.get(K.CUBEPAY_TOKEN):
        out.append(K.CUBEPAY_ENABLED)
    if await app.settings.get(K.NOWPAYMENTS_ENABLED) and not (
        await app.settings.get(K.NOWPAYMENTS_API_KEY) and await topup.coins(app)
    ):
        out.append(K.NOWPAYMENTS_ENABLED)
    return out


async def check_payments(app: App) -> Check:
    from app.services.payments import topup
    from app.texts import diagnostics as t

    broken = await _misconfigured_methods(app)
    if broken:
        names = "، ".join(t.METHOD_KEYS.get(k, k) for k in broken)
        return Check("payments", FAIL, t.CHECK_PAYMENTS, t.PAYMENTS_BROKEN.format(methods=names), fix="payments")
    async with app.session_factory() as session:
        methods = await topup.available_methods(app, session)
    if not methods:
        return Check("payments", WARN, t.CHECK_PAYMENTS, t.PAYMENTS_NONE)
    return Check("payments", OK, t.CHECK_PAYMENTS, t.PAYMENTS_OK.format(count=len(methods)))


async def _unknown_emojis(app: App, bot: Any) -> list[tuple[int, str]]:
    from aiogram.methods import GetCustomEmojiStickers

    from app.db.models import EmojiReplacement

    async with app.session_factory() as session:
        rows = list((await session.execute(select(EmojiReplacement))).scalars())
    if not rows:
        return []
    known: set[str] = set()
    ids = sorted({r.custom_emoji_id for r in rows})
    for i in range(0, len(ids), 200):
        stickers = await bot(GetCustomEmojiStickers(custom_emoji_ids=ids[i : i + 200]))
        known |= {str(s.custom_emoji_id) for s in stickers or [] if getattr(s, "custom_emoji_id", None)}
    return [(r.id, r.emoji) for r in rows if r.custom_emoji_id not in known]


async def check_emojis(app: App, bot: Any) -> Check:
    from app.texts import diagnostics as t

    bad = await _unknown_emojis(app, bot)
    blocked = list(getattr(app.emoji, "blocked", {}) or {})
    if bad:
        return Check("emojis", FAIL, t.CHECK_EMOJIS, t.EMOJIS_INVALID.format(emojis=" ".join(e for _, e in bad)),
                     fix="emojis")
    if blocked:
        return Check("emojis", WARN, t.CHECK_EMOJIS, t.EMOJIS_BLOCKED.format(emojis=" ".join(blocked)), fix="unblock")
    return Check("emojis", OK, t.CHECK_EMOJIS)


async def check_panels(app: App) -> Check:
    from app.db.models import Panel
    from app.services.panels import base as panel_base
    from app.texts import diagnostics as t

    async with app.session_factory() as session:
        panels = list((await session.execute(select(Panel).where(Panel.is_active.is_(True)))).scalars())
    if not panels:
        return Check("panels", OK, t.CHECK_PANELS, t.PANELS_NONE)

    async def probe(panel: Panel) -> str | None:
        try:
            await asyncio.wait_for(panel_base.get_client(panel, app).test_connection(), 10)
            return None
        except Exception as exc:
            return f"{panel.name}: {str(exc)[:80] or type(exc).__name__}"

    failed = [r for r in await asyncio.gather(*(probe(p) for p in panels)) if r]
    if failed:
        return Check("panels", FAIL, t.CHECK_PANELS, t.PANELS_DOWN.format(lines="\n".join(failed)))
    return Check("panels", OK, t.CHECK_PANELS, t.PANELS_OK.format(count=len(panels)))


async def check_invoices(app: App) -> Check:
    from app.db.enums import InvoiceKind, InvoiceStatus
    from app.db.models import Invoice
    from app.services.payments import topup
    from app.texts import diagnostics as t

    async with app.session_factory() as session:
        stuck = (
            await session.execute(
                select(func.count(Invoice.id)).where(
                    Invoice.kind == InvoiceKind.TOPUP.value,
                    Invoice.status == InvoiceStatus.PENDING.value,
                    Invoice.expires_at.is_not(None),
                    Invoice.expires_at < datetime.now(UTC),
                    Invoice.method.in_(topup.GATEWAY_METHODS + ("card",)),
                )
            )
        ).scalar_one()
    if stuck:
        return Check("invoices", WARN, t.CHECK_INVOICES, t.INVOICES_STUCK.format(count=stuck), fix="invoices")
    return Check("invoices", OK, t.CHECK_INVOICES)


async def check_errors(app: App) -> Check:
    from app.texts import diagnostics as t

    day_ago = time.time() - 24 * 3600
    benign = (
        "bot was blocked by the user",
        "user is deactivated",
        "message is not modified",
        "query is too old",
        "message to delete not found",
        "message to edit not found",
    )
    recent = [
        e for e in await recent_errors(app)
        if e.get("at", 0) >= day_ago
        and e.get("type") != "TelegramForbiddenError"
        and not any(b in str(e.get("message") or "").lower() for b in benign)
    ]
    if not recent:
        return Check("errors", OK, t.CHECK_ERRORS, t.ERRORS_NONE)
    kinds = len({e.get("sig") for e in recent})
    return Check("errors", WARN, t.CHECK_ERRORS, t.ERRORS_RECENT.format(count=len(recent), kinds=kinds))


async def run_checks(app: App, bot: Any) -> Report:
    from app.texts import diagnostics as t

    db = await _guard(check_database(app), "db", t.CHECK_DB)
    if db.status == FAIL:
        db.fix = "restart"
    checks = [db]
    if db.status == OK:
        checks += list(await asyncio.gather(
            _guard(check_migrations(app), "migrations", t.CHECK_MIGRATIONS),
            _guard(check_settings(app), "settings", t.CHECK_SETTINGS),
            _guard(check_payments(app), "payments", t.CHECK_PAYMENTS),
            _guard(check_invoices(app), "invoices", t.CHECK_INVOICES),
            _guard(check_panels(app), "panels", t.CHECK_PANELS),
            _guard(check_emojis(app, bot), "emojis", t.CHECK_EMOJIS),
        ))
    redis = await _guard(check_redis(app), "redis", t.CHECK_REDIS)
    if redis.status == FAIL:
        redis.fix = "restart"
    checks.append(redis)
    checks += list(await asyncio.gather(
        _guard(check_telegram(app, bot), "telegram", t.CHECK_TELEGRAM),
        _guard(check_worker(app), "worker", t.CHECK_WORKER),
        _guard(check_errors(app), "errors", t.CHECK_ERRORS),
    ))
    # If the only remaining problem is the recent-errors log and every live system is healthy now,
    # those errors were transient — offer to clear the list (an auto-fix), so nothing stays "unfixable".
    errors_check = next((c for c in checks if c.key == "errors"), None)
    if errors_check is not None and errors_check.status != OK:
        if all(c.status == OK for c in checks if c.key != "errors"):
            errors_check.fix = "clear"
    return Report(checks)


# ============================================================================= fixes


async def apply_fix(app: App, bot: Any, key: str) -> tuple[bool, str]:
    """Repair one problem. Returns (done, Persian message)."""
    from app.texts import diagnostics as t

    try:
        if key == "migrate":
            from app.services.backup import run_alembic

            await run_alembic(app, "upgrade", "head")
            return True, t.FIXED_MIGRATIONS
        if key == "settings":
            broken = sorted(set(_broken_settings(await app.settings.all())))
            for setting in broken:
                await app.settings.set(setting, DEFAULTS[setting])
            return True, t.FIXED_SETTINGS.format(keys="، ".join(broken) or "—")
        if key == "payments":
            broken = await _misconfigured_methods(app)
            for setting in broken:
                await app.settings.set(setting, False)
            names = "، ".join(t.METHOD_KEYS.get(k, k) for k in broken)
            return True, t.FIXED_PAYMENTS.format(methods=names or "—")
        if key == "emojis":
            bad = await _unknown_emojis(app, bot)
            for row_id, _ in bad:
                await app.emoji.remove(row_id)
            return True, t.FIXED_EMOJIS.format(emojis=" ".join(e for _, e in bad) or "—")
        if key == "unblock":
            app.emoji.blocked.clear()
            await app.emoji.reload()
            return True, t.FIXED_UNBLOCK
        if key == "invoices":
            from app.services.payments import topup

            credited = await topup.check_pending_gateways(app, bot)
            expired = await topup.expire_stale_invoices(app, bot)
            return True, t.FIXED_INVOICES.format(credited=credited, expired=expired)
        if key == "worker":
            return await _fix_worker(app, bot)
        if key == "clear":
            await clear_errors(app)
            return True, t.FIXED_ERRORS
        if key == "restart":
            return _ask_agent(app, "all")
        if key == "caches":
            app.settings.clear_cache()
            await app.emoji.reload()
            with_knowledge = False
            try:
                from app.services.ai import knowledge

                await knowledge.invalidate(app)
                with_knowledge = True
            except Exception:
                logger.debug("knowledge cache not cleared", exc_info=True)
            return True, t.FIXED_CACHES + (t.FIXED_CACHES_AI if with_knowledge else "")
    except Exception as exc:
        logger.exception("Fix %s failed", key)
        return False, t.FIX_FAILED.format(error=f"{type(exc).__name__}: {str(exc)[:200]}")
    return False, t.FIX_UNKNOWN


WORKER_WAIT = 90  # seconds to wait for the restarted worker's first heartbeat
WORKER_POLL = 3


def _ask_agent(app: App, target: str) -> tuple[bool, str]:
    """Have the host agent (installed by `kara`) restart containers."""
    from app.services import updater
    from app.texts import diagnostics as t

    if not updater.agent_installed(app):
        return False, t.FIX_NO_AGENT
    if updater.request_pending(app):
        return False, t.FIX_AGENT_BUSY
    updater.send_restart(app, target)
    return True, t.FIX_RESTART_SENT if target == "all" else t.FIX_WORKER_SENT


async def _fix_worker(app: App, bot: Any) -> tuple[bool, str]:
    """Restart the worker through the host agent and wait for it to come back. Meanwhile the
    worker's most urgent job (confirming online payments, expiring old invoices) is run here."""
    from app.services.payments import topup
    from app.texts import diagnostics as t

    credited = expired = 0
    with contextlib.suppress(Exception):
        credited = await topup.check_pending_gateways(app, bot)
        expired = await topup.expire_stale_invoices(app, bot)
    covered = t.FIXED_WORKER_INVOICES.format(credited=credited, expired=expired)
    before = await worker_heartbeat(app)
    sent, message = _ask_agent(app, "worker")
    if not sent:
        return False, f"{message}\n{covered}"
    deadline = time.monotonic() + WORKER_WAIT
    while time.monotonic() < deadline:
        await asyncio.sleep(WORKER_POLL)
        beat = await worker_heartbeat(app)
        if beat is not None and beat != before and time.time() - beat < 60:
            return True, f"{t.FIXED_WORKER}\n{covered}"
    return False, f"{t.FIX_WORKER_SLOW}\n{covered}"


async def fix_all(app: App, bot: Any, report: Report) -> list[str]:
    """Apply every available fix of a report (migrations first: other fixes may need the new schema)."""
    order = ["restart", "migrate", "settings", "payments", "emojis", "unblock", "invoices", "worker", "clear"]
    keys = sorted({c.fix for c in report.fixable if c.fix}, key=lambda k: order.index(k) if k in order else 99)
    if "restart" in keys and "worker" in keys:
        keys.remove("worker")  # restarting everything restarts the worker too
    results = []
    for key in keys:
        _, message = await apply_fix(app, bot, key)
        results.append(message)
    return results


# ============================================================================= users


async def user_state(app: App, bot: Any, user_id: int) -> tuple[str | None, dict[str, Any]]:
    from aiogram.fsm.storage.base import StorageKey

    storage = app.fsm_storage
    if storage is None:
        return None, {}
    key = StorageKey(bot_id=bot.id, chat_id=user_id, user_id=user_id)
    return await storage.get_state(key), await storage.get_data(key)


async def reset_user_state(app: App, bot: Any, user_id: int) -> None:
    from aiogram.fsm.storage.base import StorageKey

    storage = app.fsm_storage
    if storage is None:
        return
    key = StorageKey(bot_id=bot.id, chat_id=user_id, user_id=user_id)
    await storage.set_state(key, None)
    await storage.set_data(key, {})
    try:
        await app.redis.delete(f"vipbot:wallet:busy:{user_id}")
    except Exception:
        logger.debug("busy flag not cleared", exc_info=True)


async def is_traced(app: App, user_id: int) -> bool:
    try:
        return bool(await app.redis.sismember(TRACE_USERS_KEY, str(user_id)))
    except Exception:
        return False


async def set_trace(app: App, user_id: int, on: bool) -> None:
    if on:
        await app.redis.sadd(TRACE_USERS_KEY, str(user_id))
    else:
        await app.redis.srem(TRACE_USERS_KEY, str(user_id))


async def add_trace(app: App, user_id: int, entry: dict[str, Any]) -> None:
    key = TRACE_KEY.format(uid=user_id)
    try:
        await app.redis.lpush(key, json.dumps(entry, ensure_ascii=False))
        await app.redis.ltrim(key, 0, TRACE_KEEP - 1)
        await app.redis.expire(key, TRACE_TTL)
    except Exception:
        logger.debug("trace not stored", exc_info=True)


async def traces(app: App, user_id: int, limit: int = 15) -> list[dict[str, Any]]:
    try:
        raw = await app.redis.lrange(TRACE_KEY.format(uid=user_id), 0, limit - 1)
    except Exception:
        return []
    out = []
    for item in raw:
        try:
            out.append(json.loads(item))
        except (TypeError, ValueError):
            continue
    return out


# ============================================================================= automatic self-healing

# Fixes safe to apply on a schedule without a person watching. "restart" (recreate every container) is
# left out: it is disruptive, so the owner is told and taps it. "worker" is in: it self-heals and waits.
AUTO_FIX_KEYS = ("migrate", "settings", "payments", "emojis", "unblock", "invoices", "worker")
HEAL_THROTTLE = 3600  # at most one automatic attempt per problem kind per hour
HEAL_KEY = "vipbot:diag:heal:{key}"


async def auto_heal(app: App, bot: Any) -> tuple["Report", list[tuple[str, str]], list[Check]]:
    """Run every check, apply the safe automatic fixes, and report what was fixed and what still needs a
    person. Returns (report, [(title, message)] fixed, [checks needing attention])."""
    report = await run_checks(app, bot)
    fixed: list[tuple[str, str]] = []
    manual: list[Check] = []
    order = {key: i for i, key in enumerate(AUTO_FIX_KEYS)}
    for check in sorted(report.fixable, key=lambda c: order.get(c.fix or "", 99)):
        key = check.fix or ""
        if key not in AUTO_FIX_KEYS:
            manual.append(check)
            continue
        try:
            if not await app.redis.set(HEAL_KEY.format(key=key), 1, nx=True, ex=HEAL_THROTTLE):
                manual.append(check)  # tried recently; do not hammer it
                continue
        except Exception:
            pass
        ok, message = await apply_fix(app, bot, key)
        (fixed if ok else manual).append((check.title, message) if ok else check)
    return report, fixed, manual
