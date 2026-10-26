"""Premium emoji (section='emoji'): list mappings (normal -> premium), delete with confirm, add via
FSM: normal emoji -> premium emoji (custom_emoji entity) -> confirm.

Owner: feature F.
"""

from __future__ import annotations

import math
import unicodedata

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message, MessageEntity
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import EmojiReplacement
from app.filters import IsAdmin, IsPrivate
from app.handlers.admin.home import claim_once, new_token
from app.keyboards import admin as kb
from app.keyboards.admin import EmojiCB
from app.keyboards.common import AdminCB
from app.states.admin import AdminShell
from app.texts import admin as t
from app.texts import common
from app.ui.buttons import Kb, blue, green, red
from app.ui.emoji import normalize_emoji
from app.ui.screen import render
from app.utils.text import esc

router = Router(name="admin.emoji")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

PAGE_SIZE = 10
MAX_EMOJI_LEN = 32
_MODIFIERS = {0xFE0E, 0xFE0F, 0x20E3, *range(0x1F3FB, 0x1F400), *range(0xE0020, 0xE0080)}
_ZWJ = "‍"


def is_single_emoji(text: str | None) -> bool:
    """One emoji (incl. ZWJ sequences, skin tones and flags); no letters, digits or spaces."""
    if not text:
        return False
    text = text.strip()
    if not text or len(text) > MAX_EMOJI_LEN:
        return False
    for ch in text:
        if ch == _ZWJ or ord(ch) in _MODIFIERS:
            continue
        category = unicodedata.category(ch)
        if category[0] in "LNZC" or ch.isspace():
            return False
        if category != "So" and ord(ch) < 0x2000:
            return False
    parts = text.split(_ZWJ)
    for part in parts:
        bases = [ch for ch in part if ord(ch) not in _MODIFIERS]
        if not bases:
            return False
        if len(parts) == 1 and len(bases) == 2 and all(0x1F1E6 <= ord(c) <= 0x1F1FF for c in bases):
            continue  # a flag: two regional indicators
        if len(bases) != 1:
            return False
    return True


def premium_entity(message: Message) -> tuple[str, str] | None:
    """(fallback emoji text, custom_emoji_id) of the first premium emoji in the message."""
    text = message.text or message.caption or ""
    entities: list[MessageEntity] = list(message.entities or message.caption_entities or [])
    for entity in entities:
        if entity.type == "custom_emoji" and entity.custom_emoji_id:
            try:
                fallback = entity.extract_from(text).strip() or "⭐️"
            except (UnicodeDecodeError, ValueError):
                fallback = "⭐️"
            return fallback[:MAX_EMOJI_LEN], entity.custom_emoji_id[:64]
    return None


def premium_html(custom_emoji_id: str, fallback: str) -> str:
    return f'<tg-emoji emoji-id="{esc(custom_emoji_id)}">{esc(fallback)}</tg-emoji>'


async def render_premium(
    event: Message | CallbackQuery, app: App, text: str, plain: str, markup: InlineKeyboardMarkup
) -> None:
    """Render a text with explicit <tg-emoji> tags; if Telegram rejects custom emojis use `plain`."""
    try:
        await render(event, app, text, markup)
    except TelegramBadRequest:
        await render(event, app, plain, markup)


# ================================================================ list / delete


async def show_list(event: Message | CallbackQuery, app: App, page: int = 0) -> None:
    rows = await app.emoji.list()
    pages = max(1, math.ceil(len(rows) / PAGE_SIZE))
    page = min(max(0, page), pages - 1)
    chunk = rows[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]
    if rows:
        items = t.EMOJI_LIST_TITLE.format(count=len(rows), page=page + 1, pages=pages) + "\n".join(
            t.EMOJI_LIST_LINE.format(emoji=esc(row.emoji), id=esc(row.custom_emoji_id))
            + (t.EMOJI_BLOCKED_MARK if normalize_emoji(row.emoji) in app.emoji.blocked else "")
            for row in chunk
        )
        blocked = [row.emoji for row in rows if normalize_emoji(row.emoji) in app.emoji.blocked]
        if blocked:
            items += t.EMOJI_BLOCKED_NOTE.format(emojis=esc(" ".join(blocked)))
    else:
        items = t.EMOJI_EMPTY
    markup = Kb()
    markup.rows([red(t.EMOJI_DELETE.format(emoji=row.emoji), EmojiCB(action="del", id=row.id, page=page)) for row in chunk], width=2)
    markup.row(
        blue(common.BTN_PREV, EmojiCB(action="list", page=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, EmojiCB(action="list", page=page + 1)) if page + 1 < pages else None,
    )
    markup.row(green(t.BTN_EMOJI_ADD, EmojiCB(action="add")))
    markup.back(AdminCB(section="home"))
    await render(event, app, t.EMOJI_HOME.format(items=items), markup.markup())


@router.callback_query(AdminCB.filter(F.section == "emoji"))
async def emoji_home(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_list(call, app)


@router.callback_query(EmojiCB.filter(F.action == "list"))
async def emoji_page(call: CallbackQuery, callback_data: EmojiCB, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_list(call, app, callback_data.page)


@router.callback_query(EmojiCB.filter(F.action == "cancel"))
async def emoji_cancel(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await call.answer(common.CANCELLED)
    await show_list(call, app)


@router.callback_query(EmojiCB.filter(F.action == "del"))
async def emoji_delete_ask(call: CallbackQuery, callback_data: EmojiCB, app: App, session: AsyncSession) -> None:
    row = await session.get(EmojiReplacement, callback_data.id)
    if row is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
        await show_list(call, app, callback_data.page)
        return
    markup = kb.danger_confirm(
        EmojiCB(action="del_ok", id=row.id, page=callback_data.page),
        EmojiCB(action="list", page=callback_data.page),
        t.BTN_DELETE_CONFIRM,
    )
    await render(call, app, t.EMOJI_DELETE_CONFIRM.format(emoji=esc(row.emoji)), markup)


@router.callback_query(EmojiCB.filter(F.action == "del_ok"))
async def emoji_delete(call: CallbackQuery, callback_data: EmojiCB, app: App, session: AsyncSession) -> None:
    row = await session.get(EmojiReplacement, callback_data.id)
    if row is None:
        await call.answer(t.ALREADY_DONE)
    else:
        await app.emoji.remove(row.id)
        await call.answer(t.EMOJI_DELETED)
    await show_list(call, app, callback_data.page)


# ================================================================ add (FSM)


def _cancel_kb() -> InlineKeyboardMarkup:
    return kb.cancel_kb(EmojiCB(action="cancel"))


@router.callback_query(EmojiCB.filter(F.action == "add"))
async def emoji_add(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdminShell.Emoji.normal)
    await render(call, app, t.EMOJI_ASK_NORMAL, _cancel_kb())


async def _confirm(message: Message, state: FSMContext, app: App, normal: str, custom_id: str, fallback: str) -> None:
    existing = {normalize_emoji(row.emoji) for row in await app.emoji.list()}
    await state.update_data(normal=normal, custom_id=custom_id, fallback=fallback, token=new_token())
    await state.set_state(AdminShell.Emoji.confirm)
    values = {
        "emoji": esc(normal),
        "id": esc(custom_id),
        "replace": t.EMOJI_REPLACE_NOTE if normalize_emoji(normal) in existing else "",
    }
    markup = kb.confirm_cancel(EmojiCB(action="ok"), EmojiCB(action="cancel"))
    await render_premium(
        message,
        app,
        t.EMOJI_CONFIRM.format(premium=premium_html(custom_id, fallback), **values),
        t.EMOJI_CONFIRM.format(premium=esc(fallback), **values),
        markup,
    )


@router.message(AdminShell.Emoji.normal)
async def emoji_normal(message: Message, state: FSMContext, app: App) -> None:
    found = premium_entity(message)
    if found is not None and is_single_emoji(message.text):
        # The admin sent the premium emoji directly: its fallback is the normal emoji.
        fallback, custom_id = found
        await _confirm(message, state, app, normalize_emoji(fallback) or fallback, custom_id, fallback)
        return
    if not is_single_emoji(message.text):
        await render(message, app, f"{t.EMOJI_INVALID}\n\n{t.EMOJI_ASK_NORMAL}", _cancel_kb())
        return
    normal = normalize_emoji(message.text or "")
    await state.update_data(normal=normal)
    await state.set_state(AdminShell.Emoji.premium)
    await render(message, app, t.EMOJI_ASK_PREMIUM.format(emoji=esc(normal)), _cancel_kb())


@router.message(AdminShell.Emoji.premium)
async def emoji_premium(message: Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    normal = data.get("normal")
    if not normal:
        await state.clear()
        await render(message, app, t.FORM_EXPIRED, kb.back_only(AdminCB(section="emoji")))
        return
    found = premium_entity(message)
    if found is None:
        await render(
            message, app, f"{t.EMOJI_NO_PREMIUM}\n\n{t.EMOJI_ASK_PREMIUM.format(emoji=esc(normal))}", _cancel_kb()
        )
        return
    fallback, custom_id = found
    await _confirm(message, state, app, normal, custom_id, fallback)


@router.callback_query(EmojiCB.filter(F.action == "ok"))
async def emoji_save(call: CallbackQuery, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    if await state.get_state() != AdminShell.Emoji.confirm.state or not data.get("custom_id"):
        await call.answer(t.FORM_EXPIRED, show_alert=True)
        return
    if not await claim_once(app, data.get("token")):
        await call.answer(t.ALREADY_DONE, show_alert=True)
        return
    await state.clear()
    normal, custom_id, fallback = data["normal"], data["custom_id"], data.get("fallback") or data["normal"]
    await app.emoji.upsert(normal, custom_id)
    markup = Kb().row(green(t.BTN_EMOJI_ADD, EmojiCB(action="add"))).back(EmojiCB(action="list")).markup()
    await render_premium(
        call,
        app,
        t.EMOJI_SAVED.format(emoji=esc(normal), premium=premium_html(custom_id, fallback)),
        t.EMOJI_SAVED.format(emoji=esc(normal), premium=esc(fallback)),
        markup,
    )
