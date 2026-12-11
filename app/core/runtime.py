"""Runtime infrastructure resolver with automatic detection for shared hosting vs VPS/Docker."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from dataclasses import dataclass
from typing import Any

from aiogram.fsm.storage.base import BaseStorage
from aiogram.fsm.storage.redis import DefaultKeyBuilder, RedisStorage
from arq import create_pool
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.config import Settings
from app.core.db_redis import DbFSMStorage, DbRedis
from app.db.session import create_engine, create_session_factory, ensure_kv_schema, ensure_sqlite_schema
from app.worker import redis_settings

logger = logging.getLogger(__name__)


@dataclass
class RuntimeInfo:
    db_backend: str  # "postgresql" | "sqlite"
    redis_backend: str  # "redis" | "db"
    run_mode: str  # "polling" | "webhook"
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    redis: Any
    storage: BaseStorage
    queue: Any = None
    kv_engine: AsyncEngine | None = None


async def probe_postgres(config: Settings, timeout: float = 2.5) -> tuple[bool, str | None]:
    if not config.has_postgres_credentials:
        return False, "POSTGRES_PASSWORD is not set"
    engine = create_engine(config, url=config.postgres_url)
    try:
        async def _ping() -> None:
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))

        await asyncio.wait_for(_ping(), timeout=timeout)
        return True, None
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    finally:
        await engine.dispose()


async def probe_redis(config: Settings, timeout: float = 1.5) -> tuple[bool, str | None]:
    if not (config.redis_host or "").strip():
        return False, "REDIS_HOST is empty"
    client = Redis.from_url(config.redis_url(), socket_connect_timeout=timeout, socket_timeout=timeout)
    try:
        await asyncio.wait_for(client.ping(), timeout=timeout)
        return True, None
    except Exception as exc:
        return False, f"{type(exc).__name__}: {exc}"
    finally:
        with contextlib.suppress(Exception):
            await client.aclose()


def resolve_run_mode(config: Settings, *, for_http_host: bool = False) -> str:
    if config.run_mode in ("polling", "webhook"):
        return config.run_mode
    if for_http_host or config.webhook_base_url:
        return "webhook"
    return "polling"


async def resolve_runtime(config: Settings, *, for_http_host: bool = False) -> RuntimeInfo:
    """Connect to the best available DB/Redis backend according to config and environment."""
    strict_server = config.infra_mode == "server"

    # 1) Database resolution
    use_postgres = False
    if config.db_backend == "postgres" or (strict_server and config.db_backend != "sqlite"):
        use_postgres = True
    elif config.db_backend == "sqlite":
        use_postgres = False
    elif config.has_postgres_credentials:
        ok, err = await probe_postgres(config)
        if ok:
            use_postgres = True
        else:
            logger.warning("PostgreSQL unreachable (%s); auto-falling back to SQLite at %s", err, config.sqlite_file)

    if use_postgres:
        engine = create_engine(config, url=config.postgres_url)
        db_backend = "postgresql"
    else:
        engine = create_engine(config, url=config.sqlite_url)
        db_backend = "sqlite"
        await ensure_sqlite_schema(engine)

    session_factory = create_session_factory(engine)

    # 2) Redis / Queue resolution
    use_redis = False
    if config.redis_mode == "redis" or (strict_server and config.redis_mode != "db"):
        use_redis = True
    elif config.redis_mode == "db":
        use_redis = False
    else:
        ok, err = await probe_redis(config)
        if ok:
            use_redis = True
        else:
            logger.warning("Redis unreachable (%s); auto-falling back to persistent DbRedis + DbFSMStorage", err)

    kv_engine: AsyncEngine | None = None
    if use_redis:
        redis_client: Any = Redis.from_url(config.redis_url(), **config.redis_kwargs())
        storage: BaseStorage = RedisStorage(redis=redis_client, key_builder=DefaultKeyBuilder(with_destiny=True))
        queue = await create_pool(redis_settings(config))
        redis_backend = "redis"
    else:
        if db_backend == "sqlite":
            # Keep KV/FSM writes on a separate SQLite file so they never contend with DbSessionMiddleware transactions.
            kv_engine = create_engine(config, url=config.sqlite_kv_url)
            await ensure_kv_schema(kv_engine)
            kv_sf = create_session_factory(kv_engine)
        else:
            kv_sf = session_factory
        redis_client = DbRedis(kv_sf)
        storage = DbFSMStorage(redis_client)
        queue = None
        redis_backend = "db"

    run_mode = resolve_run_mode(config, for_http_host=for_http_host)
    return RuntimeInfo(
        db_backend=db_backend,
        redis_backend=redis_backend,
        run_mode=run_mode,
        engine=engine,
        session_factory=session_factory,
        redis=redis_client,
        storage=storage,
        queue=queue,
        kv_engine=kv_engine,
    )


async def close_runtime(info: RuntimeInfo) -> None:
    if info.queue is not None:
        with contextlib.suppress(Exception):
            await info.queue.aclose()
    with contextlib.suppress(Exception):
        await info.storage.close()
    with contextlib.suppress(Exception):
        await info.redis.aclose()
    if info.kv_engine is not None:
        with contextlib.suppress(Exception):
            await info.kv_engine.dispose()
    with contextlib.suppress(Exception):
        await info.engine.dispose()
