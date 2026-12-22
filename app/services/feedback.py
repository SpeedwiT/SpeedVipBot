"""Suggestions & Criticisms (پیشنهاد و انتقاد) storage, status transitions, and formatting."""

from __future__ import annotations

import random
import time
from typing import Any

from app.core.context import App
from app.services.settings import K

KIND_LABELS: dict[str, str] = {
    "suggestion": "💡 پیشنهاد",
    "criticism": "📝 انتقاد",
}

STATUS_LABELS: dict[str, str] = {
    "pending": "⏳ در انتظار بررسی",
    "reviewing": "🔍 در حال بررسی",
    "in_progress": "🛠 در حال انجام",
    "approved": "✅ تایید و انجام شد",
    "rejected": "❌ رد شد",
}

STATUS_ORDER: tuple[str, ...] = ("pending", "reviewing", "in_progress", "approved", "rejected")




def code(item: dict[str, Any]) -> str:
    existing = str(item.get("tracking_code") or "").strip()
    if existing:
        return existing
    iid = int(item.get("id") or 0)
    ts = int(item.get("created_at") or 0)
    num = 1000000 + ((iid * 79191 + (ts % 899999)) % 8999999)
    return f"FB-{num}"


async def _load(app: App) -> list[dict[str, Any]]:
    raw = await app.settings.get(K.FEEDBACK_ITEMS)
    return [dict(x) for x in raw] if isinstance(raw, list) else []


async def create_item(
    app: App,
    *,
    user_id: int,
    full_name: str,
    username: str | None,
    kind: str,
    dept_key: str,
    dept_label: str,
    text: str,
) -> dict[str, Any]:
    items = await _load(app)
    next_id = max((int(x.get("id") or 0) for x in items), default=0) + 1
    now = int(time.time())
    item: dict[str, Any] = {
        "id": next_id,
        "user_id": int(user_id),
        "full_name": str(full_name or "کاربر")[:80],
        "username": str(username or "")[:40],
        "kind": kind if kind in KIND_LABELS else "suggestion",
        "dept_key": str(dept_key),
        "dept_label": str(dept_label),
        "text": str(text).strip()[:2000],
        "status": "pending",
        "created_at": now,
        "updated_at": now,
    }
    items.append(item)
    if len(items) > 500:
        items = items[-500:]
    await app.settings.set(K.FEEDBACK_ITEMS, items)
    return item


async def list_items(app: App, *, user_id: int | None = None, status: str | None = None) -> list[dict[str, Any]]:
    items = await _load(app)
    if user_id is not None:
        items = [x for x in items if int(x.get("user_id") or 0) == int(user_id)]
    if status and status != "all":
        items = [x for x in items if str(x.get("status") or "pending") == status]
    return list(reversed(items))


async def get_item(app: App, item_id: int) -> dict[str, Any] | None:
    for item in await _load(app):
        if int(item.get("id") or 0) == int(item_id):
            return item
    return None


async def update_status(app: App, item_id: int, status: str) -> dict[str, Any] | None:
    if status not in STATUS_LABELS:
        return None
    items = await _load(app)
    updated: dict[str, Any] | None = None
    for item in items:
        if int(item.get("id") or 0) == int(item_id):
            item["status"] = status
            item["updated_at"] = int(time.time())
            updated = dict(item)
            break
    if updated is not None:
        await app.settings.set(K.FEEDBACK_ITEMS, items)
    return updated
