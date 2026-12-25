"""Async engine, session factory, and schema bootstrap (PostgreSQL + SQLite)."""

from __future__ import annotations

import contextlib

import logging
from pathlib import Path
from typing import Any

from sqlalchemy import URL, event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import Settings

logger = logging.getLogger(__name__)


def _configure_sqlite_engine(engine: AsyncEngine) -> None:
    wal_done = False

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragmas(dbapi_connection: Any, _connection_record: Any) -> None:
        nonlocal wal_done
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA busy_timeout=60000")
        if not wal_done:
            try:
                cursor.execute("PRAGMA journal_mode=WAL")
                wal_done = True
            except Exception:
                pass
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA temp_store=MEMORY")
        cursor.execute("PRAGMA cache_size=-16000")
        cursor.close()


def create_engine(settings: Settings, *, url: URL | str | None = None) -> AsyncEngine:
    target = url or settings.database_url
    driver = target.drivername if isinstance(target, URL) else str(target).split(":", 1)[0]
    if "sqlite" in driver:
        if isinstance(target, URL) and target.database and target.database != ":memory:":
            Path(target.database).parent.mkdir(parents=True, exist_ok=True)
        engine = create_async_engine(target, poolclass=NullPool, connect_args={"timeout": 60})
        _configure_sqlite_engine(engine)
        return engine
    return create_async_engine(
        target,
        pool_size=10,
        max_overflow=10,
        pool_pre_ping=True,
        pool_recycle=1800,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def ensure_sqlite_schema(engine: AsyncEngine) -> None:
    """Create any missing tables/columns cleanly for SQLite deployments (cached per app version)."""
    from pathlib import Path
    from app import __version__

    stamp = Path("tmp/.schema_ok")
    if stamp.is_file():
        with contextlib.suppress(Exception):
            if stamp.read_text(encoding="utf-8").strip() == __version__:
                return

    import app.db.models  # noqa: F401
    from app.db.base import Base

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_sync_missing_columns)

    with contextlib.suppress(Exception):
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.write_text(__version__, encoding="utf-8")


async def ensure_kv_schema(engine: AsyncEngine) -> None:
    """Create only the `kv_cache` table on a dedicated SQLite KV database."""
    from app.db.models.system import KvEntry

    async with engine.begin() as conn:
        await conn.run_sync(lambda c: KvEntry.__table__.create(c, checkfirst=True))


def _sync_missing_columns(conn: Any) -> None:
    """Add any newly added model columns when an existing SQLite DB starts on a newer release."""
    import sqlalchemy as sa
    from app.db.base import Base

    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())
    for table in Base.metadata.sorted_tables:
        if table.name not in existing_tables:
            continue
        existing_cols = {c["name"] for c in inspector.get_columns(table.name)}
        for col in table.columns:
            if col.name in existing_cols:
                continue
            col_type = col.type.compile(dialect=conn.dialect)
            parts = [f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {col_type}']
            if col.server_default is not None:
                default_sql = str(getattr(col.server_default, "arg", col.server_default))
                parts.append(f"DEFAULT {default_sql}")
            elif col.nullable:
                parts.append("DEFAULT NULL")
            try:
                conn.execute(text(" ".join(parts)))
            except Exception:
                logger.warning("Could not add missing SQLite column %s.%s", table.name, col.name, exc_info=True)
