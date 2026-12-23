"""User-facing handler for custom main-menu buttons, paid subscriptions, nested categories,
multi-item sequential media/file gallery (⏮ ⏭), and inline glass buttons."""

from __future__ import annotations

from html import escape as esc
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import User
from app.keyboards.common import MenuCB, insufficient_balance
from app.services import custom_buttons as cb_svc
from app.services.wallet import InsufficientBalance, change_balance
from app.texts import common
from app.ui.buttons import Kb, blue, green
from app.ui.screen import render
from app.utils.text import money

router = Router(name="user.custom_buttons")


class UcmbCB(CallbackData, prefix="ucmb"):
    action: str  # open | buy | alert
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


def _node_markup(
    node: dict[str, Any], children: list[dict[str, Any]], *, content_idx: int = 0, content_total: int = 0
) -> InlineKeyboardMarkup:
    kb = Kb()
    node_id = int(node["id"])
    if content_total > 1:
        prev_idx = (content_idx - 1) % content_total
        next_idx = (content_idx + 1) % content_total
        kb.row(
            blue("⏮", UcmbCB(action="open", id=node_id, sub=prev_idx)),
            blue(f"{content_idx + 1}/{content_total}", UcmbCB(action="open", id=node_id, sub=content_idx)),
            blue("⏭", UcmbCB(action="open", id=node_id, sub=next_idx)),
        )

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


async def _render_node(call: CallbackQuery, app: App, bot: Bot, node: dict[str, Any], idx: int = 0) -> None:
    children = await cb_svc.list_nodes(app, parent_id=int(node["id"]), active_only=True)
    contents = cb_svc.node_contents(node)
    total = len(contents)
    cur_idx = max(0, min(idx, total - 1)) if total else 0
    markup = _node_markup(node, children, content_idx=cur_idx, content_total=total)

    if total:
        cur = contents[cur_idx]
        mtype = str(cur.get("media_type") or "")
        file_id = str(cur.get("file_id") or "")
        text = str(cur.get("text") or "").strip()
        display_text = text if text else f"✨ <b>{esc(node['title'])}</b>"
        if total > 1:
            display_text += f"\n\n📄 بخش <b>{cur_idx + 1}</b> از <b>{total}</b>"
        if mtype == "photo" and file_id:
            await render(call, app, display_text, markup, photo=file_id)
            return
        if mtype and file_id:
            await call.answer()
            await _send_media(call, bot, mtype, file_id, display_text, markup)
            return
        await render(call, app, display_text, markup)
        return

    await render(call, app, f"✨ <b>{esc(node['title'])}</b>", markup)


@router.callback_query(UcmbCB.filter(F.action == "open"))
async def cb_open(call: CallbackQuery, callback_data: UcmbCB, app: App, bot: Bot, user: User) -> None:
    node_id = int(callback_data.id or 0)
    node = await cb_svc.get_node(app, node_id)
    if node is None or not bool(node.get("is_active", True)):
        await call.answer("❗️ این بخش در حال حاضر غیرفعال است.", show_alert=True)
        return

    price = await cb_svc.resolve_node_price(app, node)
    monthly = str(node.get("sub_type") or "once") == "monthly"
    if price > 0 and not await cb_svc.is_unlocked(app, user.id, node_id, monthly=monthly):
        parent_id = int(node.get("parent_id") or 0)
        back = UcmbCB(action="open", id=parent_id) if parent_id else MenuCB(action="home")
        price_usd = node.get("price_usd")
        price_line = f"<b>${esc(str(price_usd))}</b> (معادل <b>{money(price)}</b>)" if price_usd not in (None, "", 0, "0") else f"<b>{money(price)}</b>"
        sub_label = "📅 ماهانه (۳۰ روزه)" if monthly else "🔓 دائمی (یکبار پرداخت)"
        text = (
            f"🔐 <b>{esc(node['title'])}</b>\n\n"
            f"برای مشاهده محتوا و دسترسی به این بخش، تهیه اشتراک الزامی است:\n"
            f"• ⏱ نوع اشتراک: <b>{sub_label}</b>\n"
            f"• 💰 هزینه اشتراک: {price_line}\n"
            f"• 👛 موجودی کیف پول شما: <b>{money(user.balance)}</b>"
        )
        kb = Kb().row(green(f"💳 پرداخت از کیف پول ({money(price)})", UcmbCB(action="buy", id=node_id))).back(back)
        await render(call, app, text, kb.markup())
        return

    await _render_node(call, app, bot, node, int(callback_data.sub or 0))


@router.callback_query(UcmbCB.filter(F.action == "buy"))
async def cb_buy(
    call: CallbackQuery, callback_data: UcmbCB, app: App, session: AsyncSession, bot: Bot, user: User
) -> None:
    node_id = int(callback_data.id or 0)
    node = await cb_svc.get_node(app, node_id)
    if node is None or not bool(node.get("is_active", True)):
        await call.answer("❗️ این بخش در حال حاضر غیرفعال است.", show_alert=True)
        return

    price = await cb_svc.resolve_node_price(app, node)
    monthly = str(node.get("sub_type") or "once") == "monthly"
    if price > 0 and not await cb_svc.is_unlocked(app, user.id, node_id, monthly=monthly):
        try:
            await change_balance(
                session,
                user.id,
                -price,
                reason="custom_button",
                description=f"اشتراک {'ماهانه ' if monthly else ''}بخش {node['title']}",
            )
            await session.commit()
        except InsufficientBalance as exc:
            text = common.INSUFFICIENT_BALANCE.format(
                balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
            )
            await render(call, app, text, insufficient_balance(exc.missing, UcmbCB(action="open", id=node_id)))
            return
        await cb_svc.unlock_node(app, user.id, node_id, monthly=monthly)
        await call.answer("✅ اشتراک ماهانه با موفقیت فعال شد!" if monthly else "✅ اشتراک با موفقیت فعال شد!", show_alert=True)

    await _render_node(call, app, bot, node, 0)


@router.callback_query(UcmbCB.filter(F.action == "alert"))
async def cb_alert(call: CallbackQuery, callback_data: UcmbCB, app: App) -> None:
    node = await cb_svc.get_node(app, int(callback_data.id or 0))
    if node is None:
        await call.answer()
        return
    btn = next((b for b in (node.get("glass_buttons") or []) if int(b.get("id") or 0) == int(callback_data.sub or 0)), None)
    msg = str(btn.get("value") or "")[:180] if btn else ""
    await call.answer(msg or "ℹ️", show_alert=True)
