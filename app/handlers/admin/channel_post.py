"""Channel-post composer: build a post (text or photo + caption) with inline "glass" buttons and
send it to a channel the bot administers.

Each button is either a deep link into a bot section (``t.me/<bot>?start=go-<target>`` — a reader who
taps it in the channel is taken straight into that section) or a custom URL. The draft lives in the
FSM state; nothing is persisted until it is sent.
"""

from __future__ import annotations

import contextlib
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from app.core.context import App
from app.filters import IsAdmin, IsPrivate
from app.keyboards.admin import ChannelPostCB
from app.keyboards.common import AdminCB
from app.services import deeplink
from app.services.settings import K
from app.states.admin import AdminShell
from app.texts import channel_post as t
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.text import esc

logger = logging.getLogger(__name__)

router = Router(name="admin.channel_post")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

MAX_BUTTONS = 8
NOT_COMMAND = ~F.text.startswith("/")

# Channel glass-button colours. Each maps to a Telegram button style (via the matching button helper)
# and the emoji shown in the builder list. Telegram renders the button itself in that colour.
COLORS: dict[str, tuple[str, object]] = {
    "blue": ("🔵", blue),
    "green": ("🟢", green),
    "red": ("🔴", red),
}
DEFAULT_COLOR = "blue"


def _color_of(button: dict) -> str:
    color = str(button.get("color") or DEFAULT_COLOR)
    return color if color in COLORS else DEFAULT_COLOR


# ---------------------------------------------------------------- draft helpers


def _buttons(data: dict) -> list[dict]:
    return list(data.get("cp_buttons") or [])


async def _bot_username(app: App, bot: Bot) -> str:
    name = str(await app.settings.get(K.BOT_USERNAME) or "").lstrip("@")
    if not name:
        with contextlib.suppress(Exception):
            name = (await bot.me()).username or ""
    return name


def _button_url(username: str, button: dict) -> str:
    """The URL a glass button carries: a deep link into a section, or a custom URL."""
    if button.get("url"):
        return str(button["url"])
    return f"https://t.me/{username}?start={deeplink.payload_for(button['target'])}"


async def _markup(app: App, bot: Bot, data: dict) -> InlineKeyboardMarkup | None:
    buttons = _buttons(data)
    if not buttons:
        return None
    username = await _bot_username(app, bot)
    kb = Kb()
    for b in buttons:
        helper = COLORS[_color_of(b)][1]
        kb.row(helper(b["label"], url=_button_url(username, b)))
    return kb.markup()


def _target_label(button: dict) -> str:
    if button.get("url"):
        return button["url"]
    return deeplink.TARGETS.get(button["target"], button["target"])


def _content_label(data: dict) -> str:
    """Human-readable summary of the captured post for the builder screen."""
    kind = str(data.get("cp_kind") or ("photo" if data.get("cp_photo") else "text"))
    labels = {
        "text": t.CONTENT_TEXT,
        "photo": t.CONTENT_PHOTO,
        "video": t.CONTENT_VIDEO,
        "animation": t.CONTENT_ANIMATION,
        "document": t.CONTENT_DOCUMENT,
        "audio": t.CONTENT_AUDIO,
        "voice": t.CONTENT_VOICE,
        "video_note": t.CONTENT_VIDEO_NOTE,
        "sticker": t.CONTENT_STICKER,
    }
    label = labels.get(kind, t.CONTENT_OTHER)
    if kind not in ("text", "video_note", "sticker") and data.get("cp_text"):
        label += t.CONTENT_WITH_CAPTION
    if data.get("cp_forwarded"):
        label += t.CONTENT_FORWARDED
    return label


def _has_content(data: dict) -> bool:
    return bool(
        data.get("cp_text")
        or data.get("cp_file_id")
        or data.get("cp_photo")
        or (data.get("cp_src_chat_id") and data.get("cp_src_message_id"))
    )


async def show_builder(event: Message | CallbackQuery, app: App, state) -> None:
    data = await state.get_data()
    channel = esc(str(data.get("cp_channel_title") or data.get("cp_channel") or "—"))
    content = _content_label(data)
    buttons = _buttons(data)
    if buttons:
        lines = "\n".join(
            t.BUTTON_LINE.format(
                i=i, color=COLORS[_color_of(b)][0], label=esc(b["label"]), target=esc(_target_label(b))
            )
            for i, b in enumerate(buttons, 1)
        )
    else:
        lines = t.NO_BUTTONS
    text = t.BUILDER.format(channel=channel, content=content, buttons=f"\n{lines}" if buttons else lines)
    kb = Kb()
    if len(buttons) < MAX_BUTTONS:
        kb.row(green(t.BTN_ADD, ChannelPostCB(action="add")))
    if buttons:
        kb.row(red(t.BTN_CLEAR, ChannelPostCB(action="clear")))
    kb.row(blue(t.BTN_PREVIEW, ChannelPostCB(action="preview")), green(t.BTN_SEND, ChannelPostCB(action="send")))
    kb.row(blue(t.BTN_EDIT_CONTENT, ChannelPostCB(action="editcontent")))
    kb.back(AdminCB(section="home"))
    await render(event, app, text, kb.markup())


# ---------------------------------------------------------------- entry + channel


@router.callback_query(AdminCB.filter(F.section == "channelpost"))
@router.callback_query(ChannelPostCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, app: App, state) -> None:
    await state.set_state(AdminShell.ChannelPost.channel)
    await render(call, app, t.HOME, Kb().back(AdminCB(section="home")).markup())


async def _resolve_channel(bot: Bot, ref) -> tuple[int, str] | None:
    """Return (chat_id, title) when the bot can post to `ref`, else None.

    `ref` is a forwarded message's chat, a @username, or a -100… id."""
    try:
        chat = await bot.get_chat(ref)
        member = await bot.get_chat_member(chat.id, (await bot.me()).id)
    except TelegramAPIError:
        return None
    status = getattr(member, "status", "")
    can_post = getattr(member, "can_post_messages", None)
    if status not in ("administrator", "creator"):
        return None
    if status == "administrator" and can_post is False:
        return None
    return chat.id, chat.title or (chat.username and f"@{chat.username}") or str(chat.id)


def _normalize_channel_ref(raw: str) -> str:
    ref = raw.strip()
    for prefix in ("https://t.me/", "http://t.me/", "t.me/"):
        if ref.lower().startswith(prefix):
            tail = ref[len(prefix) :].split("/", 1)[0].split("?", 1)[0].strip()
            if tail and not tail.startswith("+") and tail != "c":
                return f"@{tail.lstrip('@')}"
    return ref


def _forwarded_chat_id(message: Message) -> int | None:
    if message.forward_from_chat is not None:
        return message.forward_from_chat.id
    origin = getattr(message, "forward_origin", None)
    chat = getattr(origin, "chat", None)
    return chat.id if chat is not None else None


@router.message(AdminShell.ChannelPost.channel, F.text.is_(None) | NOT_COMMAND)
async def msg_channel(message: Message, app: App, state, bot: Bot) -> None:
    fwd_chat = _forwarded_chat_id(message)
    ref: object | None = fwd_chat if fwd_chat is not None else (_normalize_channel_ref(message.text) if message.text else None)
    if ref is None:
        await message.answer(t.BAD_CHANNEL)
        return
    resolved = await _resolve_channel(bot, ref)
    if resolved is None:
        await message.answer(t.BAD_CHANNEL)
        return
    chat_id, title = resolved
    await state.update_data(cp_channel=chat_id, cp_channel_title=title)
    await state.set_state(AdminShell.ChannelPost.content)
    await message.answer(t.ASK_CONTENT.format(channel=esc(title)))


# ---------------------------------------------------------------- content


def _is_forwarded(message: Message) -> bool:
    return bool(
        getattr(message, "forward_origin", None) is not None
        or getattr(message, "forward_from_chat", None) is not None
        or getattr(message, "forward_from", None) is not None
        or getattr(message, "forward_sender_name", None) is not None
    )


def _extract_content(message: Message) -> tuple[str, str | None, str] | None:
    """Return ``(kind, file_id, html_text)`` for any postable message, else ``None``."""
    caption = message.html_text if getattr(message, "caption", None) else ""
    if message.photo:
        return "photo", message.photo[-1].file_id, caption
    for attr in ("video", "animation", "document", "audio", "voice"):
        media = getattr(message, attr, None)
        if media is not None:
            return attr, media.file_id, caption
    for attr in ("video_note", "sticker"):
        media = getattr(message, attr, None)
        if media is not None:
            return attr, media.file_id, ""
    if message.text:
        return "text", None, message.html_text
    if any(
        getattr(message, attr, None) is not None
        for attr in ("poll", "location", "venue", "contact", "dice", "paid_media", "story")
    ):
        return "other", None, ""
    return None


@router.callback_query(ChannelPostCB.filter(F.action == "editcontent"))
async def cb_edit_content(call: CallbackQuery, app: App, state) -> None:
    data = await state.get_data()
    await state.update_data(cp_media_group_id=None)
    await state.set_state(AdminShell.ChannelPost.content)
    await render(call, app, t.ASK_CONTENT.format(channel=esc(str(data.get("cp_channel_title") or "—"))),
                 Kb().back(ChannelPostCB(action="back")).markup())


@router.message(AdminShell.ChannelPost.content, F.text.is_(None) | NOT_COMMAND)
async def msg_content(message: Message, app: App, state) -> None:
    extracted = _extract_content(message)
    if extracted is None:
        await message.answer(t.CONTENT_EMPTY)
        return
    kind, file_id, text = extracted
    data = await state.get_data()
    mgid = getattr(message, "media_group_id", None)
    if mgid and data.get("cp_media_group_id") == mgid:
        # Telegram delivers each album item separately; keep the first item (updating only if
        # an earlier item had no caption and this item provides the album caption).
        if text and not data.get("cp_text"):
            await state.update_data(
                cp_kind=kind,
                cp_file_id=file_id,
                cp_photo=None,
                cp_text=text,
                cp_src_chat_id=message.chat.id,
                cp_src_message_id=message.message_id,
            )
            await show_builder(message, app, state)
        return
    await state.update_data(
        cp_kind=kind,
        cp_file_id=file_id,
        cp_photo=None,
        cp_text=text,
        cp_forwarded=_is_forwarded(message),
        cp_src_chat_id=message.chat.id,
        cp_src_message_id=message.message_id,
        cp_media_group_id=mgid,
    )
    await show_builder(message, app, state)


@router.callback_query(ChannelPostCB.filter(F.action == "back"))
async def cb_back(call: CallbackQuery, app: App, state) -> None:
    await state.set_state(None)
    await show_builder(call, app, state)


# ---------------------------------------------------------------- buttons


@router.callback_query(ChannelPostCB.filter(F.action == "add"))
async def cb_add(call: CallbackQuery, app: App, state) -> None:
    if len(_buttons(await state.get_data())) >= MAX_BUTTONS:
        await call.answer(t.MAX_BUTTONS, show_alert=True)
        return
    await state.set_state(AdminShell.ChannelPost.button_label)
    await render(call, app, t.ASK_LABEL, Kb().back(ChannelPostCB(action="back")).markup())


async def _show_target(event: Message | CallbackQuery, app: App, state, label: str) -> None:
    await state.set_state(AdminShell.ChannelPost.button_target)
    kb = Kb()
    for key, lbl in deeplink.TARGETS.items():
        kb.row(blue(lbl, ChannelPostCB(action="target", arg=key)))
    kb.row(green(t.BTN_TARGET_CUSTOM, ChannelPostCB(action="target", arg="_url")))
    kb.back(ChannelPostCB(action="back"))
    await render(event, app, t.ASK_TARGET.format(label=esc(label)), kb.markup())


@router.message(AdminShell.ChannelPost.button_label, F.text, NOT_COMMAND)
async def msg_label(message: Message, app: App, state) -> None:
    label = (message.text or "").strip()
    if len(label) > 64:
        await message.answer(t.LABEL_TOO_LONG)
        return
    await state.update_data(cp_label=label)
    await state.set_state(None)
    kb = Kb().row(
        blue(t.BTN_COLOR_BLUE, ChannelPostCB(action="color", arg="blue")),
        green(t.BTN_COLOR_GREEN, ChannelPostCB(action="color", arg="green")),
        red(t.BTN_COLOR_RED, ChannelPostCB(action="color", arg="red")),
    )
    kb.back(ChannelPostCB(action="back"))
    await render(message, app, t.ASK_COLOR.format(label=esc(label)), kb.markup())


@router.callback_query(ChannelPostCB.filter(F.action == "color"))
async def cb_color(call: CallbackQuery, callback_data: ChannelPostCB, app: App, state) -> None:
    color = callback_data.arg if callback_data.arg in COLORS else DEFAULT_COLOR
    await state.update_data(cp_color=color)
    data = await state.get_data()
    await _show_target(call, app, state, str(data.get("cp_label") or ""))


@router.callback_query(ChannelPostCB.filter(F.action == "target"))
async def cb_target(call: CallbackQuery, callback_data: ChannelPostCB, app: App, state) -> None:
    data = await state.get_data()
    label = str(data.get("cp_label") or "")
    color = str(data.get("cp_color") or DEFAULT_COLOR)
    if callback_data.arg == "_url":
        await state.set_state(AdminShell.ChannelPost.button_url)
        await render(call, app, t.ASK_URL, Kb().back(ChannelPostCB(action="back")).markup())
        return
    if not deeplink.is_target(callback_data.arg):
        await call.answer()
        return
    buttons = _buttons(data)
    buttons.append({"label": label, "target": callback_data.arg, "color": color})
    await state.update_data(cp_buttons=buttons, cp_label=None, cp_color=None)
    await state.set_state(None)
    await call.answer(t.BUTTON_ADDED.format(label=label))
    await show_builder(call, app, state)


@router.message(AdminShell.ChannelPost.button_url, F.text, NOT_COMMAND)
async def msg_url(message: Message, app: App, state) -> None:
    url = (message.text or "").strip()
    if not (url.startswith("http://") or url.startswith("https://")) or " " in url or len(url) > 256:
        await message.answer(t.BAD_URL)
        return
    data = await state.get_data()
    buttons = _buttons(data)
    buttons.append(
        {"label": str(data.get("cp_label") or ""), "url": url, "color": str(data.get("cp_color") or DEFAULT_COLOR)}
    )
    await state.update_data(cp_buttons=buttons, cp_label=None, cp_color=None)
    await state.set_state(None)
    await show_builder(message, app, state)


@router.callback_query(ChannelPostCB.filter(F.action == "clear"))
async def cb_clear(call: CallbackQuery, app: App, state) -> None:
    await state.update_data(cp_buttons=[])
    await call.answer(t.BUTTONS_CLEARED)
    await show_builder(call, app, state)


# ---------------------------------------------------------------- preview + send


async def _send_direct(
    bot: Bot, chat_id: int, kind: str, file_id: str | None, text: str, markup: InlineKeyboardMarkup | None
) -> None:
    caption = text or None
    captioned_senders = {
        "photo": bot.send_photo,
        "video": bot.send_video,
        "animation": bot.send_animation,
        "document": bot.send_document,
        "audio": bot.send_audio,
        "voice": bot.send_voice,
    }
    plain_senders = {
        "video_note": bot.send_video_note,
        "sticker": bot.send_sticker,
    }
    if file_id and kind in captioned_senders:
        await captioned_senders[kind](chat_id, file_id, caption=caption, reply_markup=markup)
    elif file_id and kind in plain_senders:
        await plain_senders[kind](chat_id, file_id, reply_markup=markup)
    else:
        await bot.send_message(chat_id, text, reply_markup=markup, disable_web_page_preview=False)


async def _send_post(bot: Bot, app: App, chat_id: int, data: dict) -> None:
    markup = await _markup(app, bot, data)
    kind = str(data.get("cp_kind") or ("photo" if data.get("cp_photo") else "text"))
    file_id = data.get("cp_file_id") or data.get("cp_photo")
    text = str(data.get("cp_text") or "")
    src_chat_id = data.get("cp_src_chat_id")
    src_message_id = data.get("cp_src_message_id")
    if (data.get("cp_forwarded") or kind == "other") and src_chat_id and src_message_id:
        try:
            await bot.copy_message(chat_id, int(src_chat_id), int(src_message_id), reply_markup=markup)
            return
        except TelegramAPIError as exc:
            if kind == "other" or (not file_id and not text) or "message to copy not found" not in str(exc).lower():
                raise
    await _send_direct(bot, chat_id, kind, file_id, text, markup)


@router.callback_query(ChannelPostCB.filter(F.action == "preview"))
async def cb_preview(call: CallbackQuery, app: App, state, bot: Bot) -> None:
    data = await state.get_data()
    if not _has_content(data):
        await call.answer(t.CONTENT_EMPTY, show_alert=True)
        return
    with contextlib.suppress(Exception):
        await call.answer()
    await _send_post(bot, app, call.from_user.id, data)   # preview goes to the admin's own chat
    await bot.send_message(call.from_user.id, t.PREVIEW_NOTE)
    await show_builder(call, app, state)


@router.callback_query(ChannelPostCB.filter(F.action == "send"))
async def cb_send(call: CallbackQuery, app: App, state, bot: Bot) -> None:
    data = await state.get_data()
    chat_id = data.get("cp_channel")
    if not chat_id or not _has_content(data):
        await call.answer(t.CONTENT_EMPTY, show_alert=True)
        return
    with contextlib.suppress(Exception):
        await call.answer(t.SENDING)
    try:
        await _send_post(bot, app, int(chat_id), data)
    except TelegramAPIError as exc:
        await render(call, app, t.SEND_FAILED.format(error=esc(str(exc))[:300]), Kb().back(AdminCB(section="home")).markup())
        return
    title = esc(str(data.get("cp_channel_title") or chat_id))
    await state.clear()
    await render(call, app, t.SENT.format(channel=title), Kb().back(AdminCB(section="home")).markup())
