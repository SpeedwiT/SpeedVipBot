"""PostgreSQL/SQLite-backed Redis replacement (`DbRedis`) and aiogram FSM storage (`DbFSMStorage`).

Used automatically when Redis is not available (e.g. cPanel / DirectAdmin shared hosting).
Every value method matches `redis.asyncio.Redis(decode_responses=False)` behavior: inputs may be
bytes/str/int/float and `get`/`lrange`/`keys` return `bytes` so callers behave identically.
"""

from __future__ import annotations

import asyncio
import fnmatch
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StorageKey
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.compat import upsert_insert
from app.db.models.system import KvEntry


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _to_str(value: Any) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    if isinstance(value, (bool, int, float)):
        return str(value)
    return str(value)


def _is_expired(expires_at: datetime | None, now: datetime) -> bool:
    if expires_at is None:
        return False
    exp = expires_at.replace(tzinfo=timezone.utc) if expires_at.tzinfo is None else expires_at
    return exp <= now


def _slice_bounds(length: int, start: int, stop: int) -> tuple[int, int]:
    if start < 0:
        start = max(0, length + start)
    if stop < 0:
        stop = length + stop
    if stop >= length:
        stop = length - 1
    return start, stop


class DbRedis:
    """Async Redis-compatible KV & list client backed by the `kv_cache` database table."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory
        self._lock = asyncio.Lock()
        self._l1: dict[str, tuple[float, bytes | None]] = {}

    def _l1_get(self, key: str) -> tuple[bool, bytes | None]:
        entry = self._l1.get(key)
        if entry is not None and (time.monotonic() - entry[0]) < 2.0:
            return True, entry[1]
        return False, None

    def _l1_set(self, key: str, val: bytes | None) -> None:
        if len(self._l1) > 2048:
            self._l1.clear()
        self._l1[key] = (time.monotonic(), val)

    async def ping(self) -> bool:
        async with self._session_factory() as session:
            await session.execute(select(1))
        return True

    async def _purge_if_expired(self, session: AsyncSession, key: str, now: datetime) -> KvEntry | None:
        row = await session.get(KvEntry, key)
        if row is not None and _is_expired(row.expires_at, now):
            await session.delete(row)
            await session.flush()
            return None
        return row

    async def get(self, key: str | bytes) -> bytes | None:
        k = _to_str(key)
        hit, cached = self._l1_get(k)
        if hit:
            return cached
        now = _utcnow()
        async with self._session_factory() as session:
            row = await session.get(KvEntry, k)
            if row is None:
                self._l1_set(k, None)
                return None
            if _is_expired(row.expires_at, now):
                await session.delete(row)
                await session.commit()
                self._l1_set(k, None)
                return None
            val = row.value.encode("utf-8")
            self._l1_set(k, val)
            return val

    async def set(
        self,
        key: str | bytes,
        value: Any,
        *,
        ex: int | float | None = None,
        px: int | float | None = None,
        nx: bool = False,
        xx: bool = False,
    ) -> bool | None:
        k = _to_str(key)
        raw = _to_str(value)
        now = _utcnow()
        exp: datetime | None = None
        if px is not None:
            exp = now + timedelta(milliseconds=max(1, int(px)))
        elif ex is not None:
            exp = now + timedelta(seconds=max(1, int(ex)))

        async with self._lock:
            async with self._session_factory() as session:
                existing = await self._purge_if_expired(session, k, now)
                if nx and existing is not None:
                    await session.commit()
                    return None
                if xx and existing is None:
                    await session.commit()
                    return None
                stmt = upsert_insert(session, KvEntry).values(key=k, value=raw, expires_at=exp)
                if nx:
                    stmt = stmt.on_conflict_do_nothing(index_elements=[KvEntry.key])
                else:
                    stmt = stmt.on_conflict_do_update(
                        index_elements=[KvEntry.key],
                        set_={"value": stmt.excluded.value, "expires_at": stmt.excluded.expires_at},
                    )
                res = await session.execute(stmt)
                await session.commit()
                if nx and getattr(res, "rowcount", 1) == 0:
                    return None
                self._l1_set(k, raw.encode("utf-8"))
                return True

    async def delete(self, *keys: str | bytes) -> int:
        if not keys:
            return 0
        str_keys = [_to_str(k) for k in keys]
        for k in str_keys:
            self._l1.pop(k, None)
        async with self._lock:
            async with self._session_factory() as session:
                res = await session.execute(delete(KvEntry).where(KvEntry.key.in_(str_keys)))
                await session.commit()
                return int(res.rowcount or 0)

    async def exists(self, *keys: str | bytes) -> int:
        if not keys:
            return 0
        str_keys = [_to_str(k) for k in keys]
        now = _utcnow()
        count = 0
        async with self._session_factory() as session:
            rows = (await session.execute(select(KvEntry).where(KvEntry.key.in_(str_keys)))).scalars().all()
            dirty = False
            for row in rows:
                if _is_expired(row.expires_at, now):
                    await session.delete(row)
                    dirty = True
                else:
                    count += 1
            if dirty:
                await session.commit()
        return count

    async def incr(self, key: str | bytes, amount: int = 1) -> int:
        k = _to_str(key)
        now = _utcnow()
        async with self._lock:
            async with self._session_factory() as session:
                row = await self._purge_if_expired(session, k, now)
                current = int(row.value) if row is not None and row.value.lstrip("-").isdigit() else 0
                new_val = current + int(amount)
                exp = row.expires_at if row is not None else None
                stmt = upsert_insert(session, KvEntry).values(key=k, value=str(new_val), expires_at=exp)
                stmt = stmt.on_conflict_do_update(
                    index_elements=[KvEntry.key],
                    set_={"value": stmt.excluded.value, "expires_at": stmt.excluded.expires_at},
                )
                await session.execute(stmt)
                await session.commit()
                return new_val

    async def expire(self, key: str | bytes, seconds: int | float) -> bool:
        k = _to_str(key)
        now = _utcnow()
        exp = now + timedelta(seconds=max(1, int(seconds)))
        async with self._lock:
            async with self._session_factory() as session:
                row = await self._purge_if_expired(session, k, now)
                if row is None:
                    await session.commit()
                    return False
                row.expires_at = exp
                await session.commit()
                return True

    async def ttl(self, key: str | bytes) -> int:
        k = _to_str(key)
        now = _utcnow()
        async with self._session_factory() as session:
            row = await session.get(KvEntry, k)
            if row is None:
                return -2
            if row.expires_at is None:
                return -1
            if _is_expired(row.expires_at, now):
                await session.delete(row)
                await session.commit()
                return -2
            exp = row.expires_at.replace(tzinfo=timezone.utc) if row.expires_at.tzinfo is None else row.expires_at
            return max(0, int((exp - now).total_seconds()))

    async def _load_list(self, session: AsyncSession, k: str, now: datetime) -> tuple[list[str], datetime | None]:
        row = await self._purge_if_expired(session, k, now)
        if row is None or not row.value:
            return [], None
        try:
            data = json.loads(row.value)
            items = [str(x) for x in data] if isinstance(data, list) else []
        except Exception:
            items = []
        return items, row.expires_at

    async def _save_list(self, session: AsyncSession, k: str, items: list[str], exp: datetime | None) -> None:
        if not items:
            await session.execute(delete(KvEntry).where(KvEntry.key == k))
            return
        stmt = upsert_insert(session, KvEntry).values(key=k, value=json.dumps(items, ensure_ascii=False), expires_at=exp)
        stmt = stmt.on_conflict_do_update(
            index_elements=[KvEntry.key],
            set_={"value": stmt.excluded.value, "expires_at": stmt.excluded.expires_at},
        )
        await session.execute(stmt)

    async def rpush(self, key: str | bytes, *values: Any) -> int:
        k = _to_str(key)
        now = _utcnow()
        async with self._lock:
            async with self._session_factory() as session:
                items, exp = await self._load_list(session, k, now)
                items.extend(_to_str(v) for v in values)
                await self._save_list(session, k, items, exp)
                await session.commit()
                return len(items)

    async def lpush(self, key: str | bytes, *values: Any) -> int:
        k = _to_str(key)
        now = _utcnow()
        async with self._lock:
            async with self._session_factory() as session:
                items, exp = await self._load_list(session, k, now)
                for v in values:
                    items.insert(0, _to_str(v))
                await self._save_list(session, k, items, exp)
                await session.commit()
                return len(items)

    async def ltrim(self, key: str | bytes, start: int, stop: int) -> bool:
        k = _to_str(key)
        now = _utcnow()
        async with self._lock:
            async with self._session_factory() as session:
                items, exp = await self._load_list(session, k, now)
                if not items:
                    await session.commit()
                    return True
                s, e = _slice_bounds(len(items), start, stop)
                trimmed = items[s : e + 1] if s <= e else []
                await self._save_list(session, k, trimmed, exp)
                await session.commit()
                return True

    async def lrange(self, key: str | bytes, start: int, stop: int) -> list[bytes]:
        k = _to_str(key)
        now = _utcnow()
        async with self._session_factory() as session:
            items, _ = await self._load_list(session, k, now)
        if not items:
            return []
        s, e = _slice_bounds(len(items), start, stop)
        if s > e:
            return []
        return [item.encode("utf-8") for item in items[s : e + 1]]

    async def sadd(self, key: str | bytes, *values: Any) -> int:
        k = _to_str(key)
        now = _utcnow()
        async with self._lock:
            async with self._session_factory() as session:
                items, exp = await self._load_list(session, k, now)
                seen = set(items)
                added = 0
                for v in values:
                    sv = _to_str(v)
                    if sv not in seen:
                        items.append(sv)
                        seen.add(sv)
                        added += 1
                await self._save_list(session, k, items, exp)
                await session.commit()
                return added

    async def srem(self, key: str | bytes, *values: Any) -> int:
        k = _to_str(key)
        now = _utcnow()
        targets = {_to_str(v) for v in values}
        async with self._lock:
            async with self._session_factory() as session:
                items, exp = await self._load_list(session, k, now)
                kept = [x for x in items if x not in targets]
                removed = len(items) - len(kept)
                if removed:
                    await self._save_list(session, k, kept, exp)
                await session.commit()
                return removed

    async def sismember(self, key: str | bytes, value: Any) -> bool:
        k = _to_str(key)
        sv = _to_str(value)
        now = _utcnow()
        async with self._session_factory() as session:
            items, _ = await self._load_list(session, k, now)
        return sv in items

    async def smembers(self, key: str | bytes) -> set[bytes]:
        k = _to_str(key)
        now = _utcnow()
        async with self._session_factory() as session:
            items, _ = await self._load_list(session, k, now)
        return {item.encode("utf-8") for item in items}

    async def keys(self, pattern: str | bytes = "*") -> list[bytes]:
        pat = _to_str(pattern)
        now = _utcnow()
        async with self._session_factory() as session:
            rows = (await session.execute(select(KvEntry))).scalars().all()
            out: list[bytes] = []
            for row in rows:
                if _is_expired(row.expires_at, now):
                    continue
                if pat == "*" or fnmatch.fnmatchcase(row.key, pat):
                    out.append(row.key.encode("utf-8"))
            return out

    async def flushdb(self) -> bool:
        async with self._lock:
            async with self._session_factory() as session:
                await session.execute(delete(KvEntry))
                await session.commit()
                return True

    async def aclose(self) -> None:
        return None


class DbFSMStorage(BaseStorage):
    """Persistent aiogram FSM storage layered on top of `DbRedis` (used when Redis is absent)."""

    def __init__(self, redis: DbRedis, *, ttl_seconds: int = 7 * 86400) -> None:
        self._redis = redis
        self._ttl = ttl_seconds

    @staticmethod
    def _key(key: StorageKey, field: str) -> str:
        thread = f":{key.thread_id}" if key.thread_id is not None else ""
        biz = f":{key.business_connection_id}" if key.business_connection_id else ""
        return f"vipbot:fsm:{key.bot_id}:{key.chat_id}:{key.user_id}{thread}{biz}:{key.destiny}:{field}"

    async def set_state(self, key: StorageKey, state: State | str | None = None) -> None:
        k = self._key(key, "state")
        if state is None:
            await self._redis.delete(k)
            return
        value = state.state if isinstance(state, State) else str(state)
        await self._redis.set(k, value, ex=self._ttl)

    async def get_state(self, key: StorageKey) -> str | None:
        raw = await self._redis.get(self._key(key, "state"))
        return raw.decode("utf-8") if raw is not None else None

    async def set_data(self, key: StorageKey, data: dict[str, Any]) -> None:
        k = self._key(key, "data")
        if not data:
            await self._redis.delete(k)
            return
        await self._redis.set(k, json.dumps(data, ensure_ascii=False, default=str), ex=self._ttl)

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        raw = await self._redis.get(self._key(key, "data"))
        if raw is None:
            return {}
        try:
            loaded = json.loads(raw.decode("utf-8"))
            return loaded if isinstance(loaded, dict) else {}
        except Exception:
            return {}

    async def close(self) -> None:
        return None
