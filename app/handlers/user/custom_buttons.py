"""User-facing handler for custom main-menu buttons, nested categories, media/file content, and glass keys."""

from __future__ import annotations

from html import escape as esc
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.core.context import App
from app.keyboards.common import MenuCB
from app.services import custom_buttons as cb_svc
from app.ui.buttons import Kb
from app.ui.screen import render

router = Router(name="user.custom_buttons")


class UcmbCB(CallbackData, prefix="ucmb"):
    action: str  # open | alert
    id: int = 0
    sub: int = 0


def _pack_items(kb: Kb, items: list[tuple[Any, str]]) -> None:
    """Pack `(InlineKeyboardButton, layout)` pairs cleanly: 'half' 2-per-row, 'full' 1-per-row."""
    buf: list[Any] = []
    for btn, layout in items:
        if layout == "full":
            if buf:
                kb.rows(buf, width=2)
                buf.clear()
            kb.row(btn)
        else:
            buf.append(btn)
    if buf:
        kb.rows(buf, width=2)


def _node_markup(node: dict[str, Any], children: list[dict[str, Any]]) -> InlineKeyboardMarkup:
    kb = Kb()
    node_id = int(node["id"])
    child_pairs = [
        (cb_svc.build_node_button(c, UcmbCB(action="open", id=int(c["id"]))), str(c.get("layout") or "half"))
        for c in children
    ]
    _pack_items(kb, child_pairs)

    glass_pairs = [
        (
            cb_svc.build_glass_button(
                b, node_id=node_id, alert_cb_factory=lambda nid, bid: UcmbCB(action="alert", id=nid, sub=bid)
            ),
            str(b.get("layout") or "half"),
        )
        for b in (node.get("glass_buttons") or [])
    ]
    _pack_items(kb, glass_pairs)

    parent_id = int(node.get("parent_id") or 0)
    back = UcmbCB(action="open", id=parent_id) if parent_id else MenuCB(action="home")
    return kb.back(back).markup()


async def _send_media(
    call: CallbackQuery, bot: Bot, mtype: str, file_id: str, caption: str, markup: InlineKeyboardMarkup
) -> None:
    chat_id = call.message.chat.id if isinstance(call.message, Message) else call.from_user.id
    if isinstance(call.message, Message):
        try:
            await call.message.delete()
        except Exception:
            pass
    senders = {
        "photo": bot.send_photo,
        "video": bot.send_video,
        "document": bot.send_document,
        "audio": bot.send_audio,
        "voice": bot.send_voice,
        "animation": bot.send_animation,
    }
    sender = senders.get(mtype, bot.send_document)
    await sender(chat_id, file_id, caption=caption[:1024] if caption else None, reply_markup=markup)


@router.callback_query(UcmbCB.filter(F.action == "open"))
async def cb_open(call: CallbackQuery, callback_data: UcmbCB, app: App, bot: Bot) -> None:
    node = await cb_svc.get_node(app, int(callback_data.id or 0))
    if node is None or not bool(node.get("is_active", True)):
        await call.answer("❗️ این بخش در حال حاضر غیرفعال است.", show_alert=True)
        return
    children = await cb_svc.list_nodes(app, parent_id=int(node["id"]), active_only=True)
    markup = _node_markup(node, children)
    content = node.get("content") or {}
    mtype = str(content.get("media_type") or "")
    file_id = str(content.get("file_id") or "")
    text = str(content.get("text") or "").strip()
    display_text = text if text else f"✨ <b>{esc(node['title'])}</b>"

    if mtype == "photo" and file_id:
        await render(call, app, display_text, markup, photo=file_id)
        return
    if mtype and file_id:
        await call.answer()
        await _send_media(call, bot, mtype, file_id, display_text, markup)
        return
    await render(call, app, display_text, markup)


@router.callback_query(UcmbCB.filter(F.action == "alert"))
async def cb_alert(call: CallbackQuery, callback_data: UcmbCB, app: App) -> None:
    node = await cb_svc.get_node(app, int(callback_data.id or 0))
    if node is None:
        await call.answer()
        return
    btn = next((b for b in (node.get("glass_buttons") or []) if int(b.get("id") or 0) == int(callback_data.sub or 0)), None)
    msg = str(btn.get("value") or "")[:180] if btn else ""
    await call.answer(msg or "ℹ️", show_alert=True)
