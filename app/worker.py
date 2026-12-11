"""Background worker entry point: `python -m app.worker`.

Runs queued and scheduled jobs (arq): broadcasts, payment checks, VPN usage sync and expiry
reminders. The heartbeat lets the `SpeediT` CLI report whether the worker is alive.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from arq import cron
from arq.connections import RedisSettings
from arq.worker import run_worker
from redis.asyncio import Redis

from app.config import Settings, get_settings
from app.core.logging import setup_logging

logger = logging.getLogger(__name__)

HEARTBEAT_KEY = "vipbot:worker:heartbeat"
HEARTBEAT_TTL = 180  # seconds; the heartbeat runs every minute


def redis_settings(settings: Settings) -> RedisSettings:
    return RedisSettings(
        host=settings.redis_host,
        port=settings.redis_port,
        password=settings.redis_password.get_secret_value() if settings.redis_password else None,
        database=settings.redis_queue_db,
        conn_timeout=10,
        conn_retries=5,
    )


async def heartbeat(ctx: dict[str, Any]) -> None:
    await ctx["redis"].set(HEARTBEAT_KEY, int(time.time()), ex=HEARTBEAT_TTL)


async def startup(ctx: dict[str, Any]) -> None:
    from app.bot_setup import create_bot
    from app.core.context import build_app
    from app.db.session import create_engine, create_session_factory

    config = get_settings()
    engine = create_engine(config)
    redis = Redis.from_url(config.redis_url(), **config.redis_kwargs())
    app = build_app(config, create_session_factory(engine), redis, queue=ctx["redis"])
    ctx["engine"] = engine
    ctx["app"] = app
    ctx["bot"] = create_bot(app)
    logger.info("Worker started")


async def shutdown(ctx: dict[str, Any]) -> None:
    bot = ctx.get("bot")
    if bot is not None:
        await bot.session.close()
    app = ctx.get("app")
    if app is not None:
        await app.close()
        await app.redis.aclose()
    engine = ctx.get("engine")
    if engine is not None:
        await engine.dispose()
    logger.info("Worker stopped")


def worker_settings() -> type:
    from app.jobs import collect

    functions, cron_jobs = collect()

    class WorkerSettings:
        pass

    WorkerSettings.functions = functions  # type: ignore[attr-defined]
    WorkerSettings.cron_jobs = [cron(heartbeat, second=0, run_at_startup=True), *cron_jobs]  # type: ignore[attr-defined]
    WorkerSettings.on_startup = startup  # type: ignore[attr-defined]
    WorkerSettings.on_shutdown = shutdown  # type: ignore[attr-defined]
    WorkerSettings.max_jobs = 20  # type: ignore[attr-defined]
    WorkerSettings.job_timeout = 3600  # type: ignore[attr-defined]  # broadcasts can be long
    return WorkerSettings


def main() -> None:
    settings = get_settings()
    setup_logging(settings.log_level)
    run_worker(worker_settings(), redis_settings=redis_settings(settings))  # type: ignore[arg-type]


if __name__ == "__main__":
    main()
