"""Database dialect compatibility helpers (PostgreSQL and SQLite)."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any

from sqlalchemy import event, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession
from sqlalchemy.orm import Session

_LOCAL_LOCKS: dict[tuple[str, str], asyncio.Lock] = defaultdict(asyncio.Lock)
_LOCKS_INFO_KEY = "_compat_locks"


@event.listens_for(Session, "after_transaction_end")
def _release_compat_locks(session: Session, _transaction: Any) -> None:
    held: dict[tuple[str, str], asyncio.Lock] | None = session.info.get(_LOCKS_INFO_KEY)
    if not held:
        return
    # Only release once the outermost transaction ends (not nested SAVEPOINT ends).
    if session.in_transaction():
        return
    for lock in held.values():
        if lock.locked():
            lock.release()
    held.clear()


def dialect_name(target: AsyncSession | AsyncConnection | AsyncEngine | str) -> str:
    """Return the lowercase SQLAlchemy dialect name ('postgresql', 'sqlite', ...)."""
    if isinstance(target, str):
        return target.lower()
    if isinstance(target, AsyncSession):
        bind = target.get_bind()
        return bind.dialect.name.lower() if bind is not None else "postgresql"
    return target.dialect.name.lower()


def upsert_insert(target: AsyncSession | AsyncConnection | AsyncEngine | str, model: type[Any]) -> Any:
    """Return a dialect-specific INSERT supporting ON CONFLICT ... DO UPDATE/NOTHING."""
    if dialect_name(target) == "sqlite":
        return sqlite_insert(model)
    return pg_insert(model)


async def advisory_lock(session: AsyncSession, namespace: str, key: str) -> None:
    """Serialize concurrent transactions on a logical key (PG advisory lock or SQLite lock)."""
    if dialect_name(session) == "postgresql":
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": f"vipbot:{namespace}:{key}"},
        )
        return
    lock_key = (namespace, key)
    held: dict[tuple[str, str], asyncio.Lock] = session.info.setdefault(_LOCKS_INFO_KEY, {})
    if lock_key in held:
        return
    lock = _LOCAL_LOCKS[lock_key]
    await lock.acquire()
    held[lock_key] = lock
