"""Custom main-menu buttons, nested categories/subcategories, multimedia content (any file type),
and inline glass buttons (URL / copy / alert / WebApp) managed from Admin -> Menu Management."""

from __future__ import annotations

import time
from decimal import Decimal, InvalidOperation
from typing import Any

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, Message

from app.core.context import App
from app.services.rates import toman_from_usd
from app.services.settings import K
from app.ui.buttons import Style, button

COLORS: dict[str, tuple[str, Style]] = {
    "blue": ("🔵 آبی", Style.BLUE),
    "green": ("🟢 سبز", Style.GREEN),
    "red": ("🔴 قرمز", Style.RED),
}
COLOR_ORDER: tuple[str, ...] = ("blue", "green", "red")

LAYOUTS: dict[str, str] = {
    "half": "کنار هم (۲ ستونه)",
    "full": "تکی (تمام عرض)",
}

GLASS_KINDS: dict[str, str] = {
    "url": "🔗 لینک (URL)",
    "copy": "📋 کپی متن",
    "alert": "💬 پیام پاپ‌آپ",
    "webapp": "🌐 مینی‌اپ (WebApp)",
}

MEDIA_LABELS: dict[str, str] = {
    "": "متن ساده",
    "photo": "🖼 تصویر",
    "video": "🎬 ویدیو",
    "document": "📎 فایل / سند",
    "audio": "🎵 صوت / موزیک",
    "voice": "🎤 ویس",
    "animation": "🎞 گیف / انیمیشن",
}


async def load_all(app: App) -> list[dict[str, Any]]:
    raw = await app.settings.get(K.CUSTOM_MENU_BUTTONS)
    return [dict(x) for x in raw] if isinstance(raw, list) else []


async def save_all(app: App, items: list[dict[str, Any]]) -> None:
    await app.settings.set(K.CUSTOM_MENU_BUTTONS, items)


async def list_nodes(
    app: App, *, parent_id: int | None = None, active_only: bool = False
) -> list[dict[str, Any]]:
    items = await load_all(app)
    out = [
        x for x in items
        if (x.get("parent_id") or None) == (parent_id or None)
        and (not active_only or bool(x.get("is_active", True)))
    ]
    out.sort(key=lambda x: (int(x.get("sort_order") or 0), int(x.get("id") or 0)))
    return out


async def get_node(app: App, node_id: int) -> dict[str, Any] | None:
    for item in await load_all(app):
        if int(item.get("id") or 0) == int(node_id):
            return item
    return None


async def children_count(app: App, node_id: int) -> int:
    return sum(1 for x in await load_all(app) if int(x.get("parent_id") or 0) == int(node_id))


async def descendant_ids(app: App, node_id: int) -> set[int]:
    """Return `node_id` and all its recursive descendant IDs (to prevent move cycles)."""
    items = await load_all(app)
    seen: set[int] = {int(node_id)}
    queue = [int(node_id)]
    while queue:
        cur = queue.pop(0)
        for x in items:
            xid = int(x.get("id") or 0)
            if int(x.get("parent_id") or 0) == cur and xid not in seen:
                seen.add(xid)
                queue.append(xid)
    return seen


async def create_node(
    app: App,
    *,
    title: str,
    parent_id: int | None = None,
    emoji: str = "",
    custom_emoji_id: str = "",
    color: str = "blue",
    layout: str = "half",
) -> dict[str, Any]:
    items = await load_all(app)
    next_id = max((int(x.get("id") or 0) for x in items), default=0) + 1
    next_order = max(
        (int(x.get("sort_order") or 0) for x in items if (x.get("parent_id") or None) == (parent_id or None)),
        default=0,
    ) + 1
    node: dict[str, Any] = {
        "id": next_id,
        "parent_id": int(parent_id) if parent_id else None,
        "title": str(title).strip()[:40],
        "emoji": str(emoji or "").strip()[:16],
        "custom_emoji_id": str(custom_emoji_id or "").strip()[:64],
        "color": color if color in COLORS else "blue",
        "layout": layout if layout in LAYOUTS else "half",
        "is_active": True,
        "sort_order": next_order,
        "price": 0,
        "price_usd": None,
        "sub_type": "once",
        "content": {},
        "contents": [],
        "glass_buttons": [],
        "created_at": int(time.time()),
    }
    items.append(node)
    await save_all(app, items)
    return node


async def update_node(app: App, node_id: int, **fields: Any) -> dict[str, Any] | None:
    items = await load_all(app)
    updated: dict[str, Any] | None = None
    for item in items:
        if int(item.get("id") or 0) == int(node_id):
            item.update(fields)
            updated = dict(item)
            break
    if updated is not None:
        await save_all(app, items)
    return updated


async def delete_node(app: App, node_id: int) -> str:
    """Returns 'ok', 'has_children', or 'not_found'."""
    items = await load_all(app)
    if any(int(x.get("parent_id") or 0) == int(node_id) for x in items):
        return "has_children"
    new_items = [x for x in items if int(x.get("id") or 0) != int(node_id)]
    if len(new_items) == len(items):
        return "not_found"
    await save_all(app, new_items)
    return "ok"


def node_contents(node: dict[str, Any]) -> list[dict[str, str]]:
    """Normalized list of content items (supports legacy single `content` and multi `contents`)."""
    raw = node.get("contents")
    if isinstance(raw, list) and raw:
        return [dict(x) for x in raw if isinstance(x, dict) and (x.get("file_id") or x.get("text"))]
    legacy = node.get("content")
    if isinstance(legacy, dict) and (legacy.get("file_id") or legacy.get("text")):
        return [dict(legacy)]
    return []


async def append_content(app: App, node_id: int, entry: dict[str, str]) -> int:
    items = await load_all(app)
    for item in items:
        if int(item.get("id") or 0) == int(node_id):
            lst = node_contents(item)
            lst.append(dict(entry))
            item["contents"] = lst
            item["content"] = lst[0] if lst else {}
            await save_all(app, items)
            return len(lst)
    return 0


async def pop_content(app: App, node_id: int) -> int:
    items = await load_all(app)
    for item in items:
        if int(item.get("id") or 0) == int(node_id):
            lst = node_contents(item)
            if lst:
                lst.pop()
            item["contents"] = lst
            item["content"] = lst[0] if lst else {}
            await save_all(app, items)
            return len(lst)
    return 0


async def delete_content_at(app: App, node_id: int, index: int) -> tuple[bool, int]:
    """Delete a single content item at 0-based `index`. Returns `(deleted, new_len)`."""
    items = await load_all(app)
    for item in items:
        if int(item.get("id") or 0) == int(node_id):
            lst = node_contents(item)
            if not (0 <= int(index) < len(lst)):
                return False, len(lst)
            lst.pop(int(index))
            item["contents"] = lst
            item["content"] = lst[0] if lst else {}
            await save_all(app, items)
            return True, len(lst)
    return False, 0


async def clear_contents(app: App, node_id: int) -> None:
    await update_node(app, node_id, contents=[], content={})


async def resolve_node_price(app: App, node: dict[str, Any]) -> int:
    """Return live Toman price for a custom button node, converting `price_usd` if set."""
    raw_usd = node.get("price_usd")
    if raw_usd not in (None, "", 0, "0"):
        try:
            usd = Decimal(str(raw_usd))
            if usd > 0:
                rate = int(await app.settings.get(K.USD_RATE) or 0)
                step = int(await app.settings.get(K.USD_PRICE_STEP) or 1000)
                if rate > 0:
                    return toman_from_usd(usd, rate, step)
        except (InvalidOperation, ValueError, TypeError):
            pass
    return int(node.get("price") or 0)


async def is_unlocked(app: App, user_id: int, node_id: int, *, monthly: bool = False) -> bool:
    raw = await app.settings.get(K.CUSTOM_BUTTON_UNLOCKS)
    if not isinstance(raw, dict):
        return False
    entries = raw.get(str(user_id))
    if not isinstance(entries, list):
        return False
    now = int(time.time())
    target = int(node_id)
    for item in entries:
        if isinstance(item, dict):
            if int(item.get("id") or 0) != target:
                continue
            exp = item.get("expires_at")
            if monthly:
                return exp is not None and int(exp) > now
            return exp is None or int(exp) > now
        elif int(item) == target:
            return not monthly
    return False


async def unlock_node(app: App, user_id: int, node_id: int, *, monthly: bool = False) -> None:
    raw = await app.settings.get(K.CUSTOM_BUTTON_UNLOCKS)
    data: dict[str, list[Any]] = dict(raw) if isinstance(raw, dict) else {}
    key = str(user_id)
    target = int(node_id)
    cur = [
        item for item in (data.get(key) or [])
        if (int(item.get("id") or 0) if isinstance(item, dict) else int(item)) != target
    ]
    expires_at = int(time.time()) + 30 * 86400 if monthly else None
    cur.append({"id": target, "expires_at": expires_at})
    data[key] = cur
    await app.settings.set(K.CUSTOM_BUTTON_UNLOCKS, data)


async def add_glass_button(
    app: App,
    node_id: int,
    *,
    label: str,
    kind: str,
    value: str,
    color: str = "blue",
    layout: str = "half",
    custom_emoji_id: str = "",
) -> dict[str, Any] | None:
    items = await load_all(app)
    for item in items:
        if int(item.get("id") or 0) == int(node_id):
            btns = list(item.get("glass_buttons") or [])
            next_id = max((int(b.get("id") or 0) for b in btns), default=0) + 1
            btn: dict[str, Any] = {
                "id": next_id,
                "label": str(label).strip()[:32],
                "kind": kind if kind in GLASS_KINDS else "url",
                "value": str(value).strip()[:1000],
                "color": color if color in COLORS else "blue",
                "layout": layout if layout in LAYOUTS else "half",
                "custom_emoji_id": str(custom_emoji_id or "").strip()[:64],
            }
            btns.append(btn)
            item["glass_buttons"] = btns
            await save_all(app, items)
            return btn
    return None


async def update_glass_button(app: App, node_id: int, btn_id: int, **fields: Any) -> dict[str, Any] | None:
    items = await load_all(app)
    for item in items:
        if int(item.get("id") or 0) == int(node_id):
            btns = list(item.get("glass_buttons") or [])
            for b in btns:
                if int(b.get("id") or 0) == int(btn_id):
                    b.update(fields)
                    item["glass_buttons"] = btns
                    await save_all(app, items)
                    return dict(b)
    return None


async def delete_glass_button(app: App, node_id: int, btn_id: int) -> bool:
    items = await load_all(app)
    for item in items:
        if int(item.get("id") or 0) == int(node_id):
            btns = [b for b in (item.get("glass_buttons") or []) if int(b.get("id") or 0) != int(btn_id)]
            if len(btns) == len(item.get("glass_buttons") or []):
                return False
            item["glass_buttons"] = btns
            await save_all(app, items)
            return True
    return False


def extract_emoji_from_message(message: Message) -> tuple[str, str]:
    """Return `(plain_emoji, custom_emoji_id)` from an admin's message."""
    for ent in message.entities or ():
        if ent.type == "custom_emoji" and getattr(ent, "custom_emoji_id", None):
            return "", str(ent.custom_emoji_id)
    text = (message.text or "").strip()
    return text[:8], ""


def extract_media_from_message(message: Message) -> dict[str, str]:
    """Extract text/caption + any Telegram media/file (any extension via document) from a message."""
    caption = (message.caption or message.text or "").strip()[:3500]
    if message.document:
        return {
            "media_type": "document",
            "file_id": message.document.file_id,
            "file_name": str(message.document.file_name or "file")[:120],
            "text": caption,
        }
    if message.photo:
        return {
            "media_type": "photo",
            "file_id": message.photo[-1].file_id,
            "file_name": "photo.jpg",
            "text": caption,
        }
    if message.video:
        return {
            "media_type": "video",
            "file_id": message.video.file_id,
            "file_name": str(message.video.file_name or "video.mp4")[:120],
            "text": caption,
        }
    if message.audio:
        return {
            "media_type": "audio",
            "file_id": message.audio.file_id,
            "file_name": str(message.audio.file_name or "audio.mp3")[:120],
            "text": caption,
        }
    if message.voice:
        return {
            "media_type": "voice",
            "file_id": message.voice.file_id,
            "file_name": "voice.ogg",
            "text": caption,
        }
    if message.animation:
        return {
            "media_type": "animation",
            "file_id": message.animation.file_id,
            "file_name": str(message.animation.file_name or "animation.mp4")[:120],
            "text": caption,
        }
    return {
        "media_type": "",
        "file_id": "",
        "file_name": "",
        "text": caption,
    }


def node_label(node: dict[str, Any]) -> str:
    title = str(node.get("title") or "").strip()
    emoji = str(node.get("emoji") or "").strip()
    return f"{title} {emoji}".strip() if emoji else title


def build_node_button(node: dict[str, Any], callback: CallbackData | str) -> InlineKeyboardButton:
    color_key = str(node.get("color") or "blue")
    _, style = COLORS.get(color_key, ("", Style.BLUE))
    ceid = str(node.get("custom_emoji_id") or "").strip() or None
    return button(node_label(node), callback, style=style, icon_custom_emoji_id=ceid)


def build_glass_button(
    btn: dict[str, Any], *, node_id: int, alert_cb_factory: Any
) -> InlineKeyboardButton:
    color_key = str(btn.get("color") or "blue")
    _, style = COLORS.get(color_key, ("", Style.BLUE))
    ceid = str(btn.get("custom_emoji_id") or "").strip() or None
    label = str(btn.get("label") or "دکمه")
    kind = str(btn.get("kind") or "url")
    val = str(btn.get("value") or "")
    if kind == "url":
        return button(label, url=val, style=style, icon_custom_emoji_id=ceid)
    if kind == "copy":
        return button(label, copy_text=val, style=style, icon_custom_emoji_id=ceid)
    if kind == "webapp":
        return button(label, web_app=val, style=style, icon_custom_emoji_id=ceid)
    return button(label, alert_cb_factory(node_id, int(btn.get("id") or 0)), style=style, icon_custom_emoji_id=ceid)
