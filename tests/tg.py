"""Offline Telegram test harness.

`MockSession` replaces the HTTP session of the bot: every API call is recorded and answered with a
plausible result, so the real dispatcher, middlewares, routers and VipBot transforms run end to end.
`TgClient` simulates a user (or admin) talking to the bot:

    await tg.send("/start")                      # user types
    await tg.click("کیف پول")                    # click a button (label substring) on the latest screen
    await tg.click_data(MenuCB(action="wallet")) # click by callback data
    await tg.send_photo()                        # send a photo (e.g. a receipt)
    tg.screen().text / tg.screen().buttons()      # what the user currently sees
    tg.sent(SendMessage)                          # every recorded SendMessage call
"""

from __future__ import annotations

import itertools
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.filters.callback_data import CallbackData
from aiogram.methods import (
    AnswerCallbackQuery,
    CopyMessage,
    DeleteMessage,
    EditMessageCaption,
    EditMessageReplyMarkup,
    EditMessageText,
    ForwardMessage,
    GetChat,
    GetChatMember,
    GetFile,
    GetMe,
    SendAnimation,
    SendDocument,
    SendMediaGroup,
    SendMessage,
    SendPhoto,
    SendRichMessage,
    SendVideo,
    TelegramMethod,
)
from aiogram.types import (
    CallbackQuery,
    Chat,
    ChatMemberAdministrator,
    ChatMemberLeft,
    ChatMemberMember,
    Document,
    File,
    InlineKeyboardMarkup,
    Message,
    MessageId,
    PhotoSize,
    RichMessage,
    Update,
    User,
)

from app.ui.rich import rich_html_to_plain_preview, rich_message_to_html

BOT_ID = 777000


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class Sent:
    """A message as the bot left it in a chat (after edits)."""

    chat_id: int
    message_id: int
    text: str | None
    markup: Any
    kind: str = "text"  # text | rich | photo | document | ...
    deleted: bool = False
    rich_html: str | None = None

    def buttons(self) -> list[Any]:
        if not isinstance(self.markup, InlineKeyboardMarkup):
            return []
        return [b for row in self.markup.inline_keyboard for b in row]

    def labels(self) -> list[str]:
        return [b.text for b in self.buttons()]

    def find(self, label: str) -> Any:
        for button in self.buttons():
            if label in button.text:
                return button
        raise AssertionError(f"button {label!r} not found; buttons: {self.labels()}")


class MockSession(BaseSession):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[TelegramMethod[Any]] = []
        self.messages: dict[tuple[int, int], Sent] = {}
        self.order: list[tuple[int, int]] = []
        self._ids = itertools.count(1000)
        self.files: dict[str, bytes] = {}
        self.member_status: dict[tuple[int, int], str] = {}  # (chat_id, user_id) -> left|member|administrator
        self.fail_with: dict[type, Exception] = {}  # method type -> exception to raise once
        self.reject_emoji_ids: set[str] = set()  # messages using these custom emojis are refused
        self.unknown_emoji_ids: set[str] = set()  # getCustomEmojiStickers does not know these

    async def close(self) -> None:
        return None

    async def stream_content(self, url: str, headers: Any = None, timeout: int = 30, chunk_size: int = 65536, raise_for_status: bool = True) -> AsyncGenerator[bytes, None]:  # type: ignore[override]
        file_id = url.rsplit("/", 1)[-1]
        yield self.files.get(file_id, b"fake-file-content")

    def _store(self, chat_id: int, text: str | None, markup: Any, kind: str = "text") -> Sent:
        message_id = next(self._ids)
        sent = Sent(chat_id, message_id, text, markup, kind)
        self.messages[(chat_id, message_id)] = sent
        self.order.append((chat_id, message_id))
        return sent

    def _message(self, sent: Sent) -> Message:
        chat_type = "private" if sent.chat_id > 0 else "supergroup"
        kwargs: dict[str, Any] = {
            "message_id": sent.message_id,
            "date": _now(),
            "chat": Chat(id=sent.chat_id, type=chat_type),
            "from_user": User(id=BOT_ID, is_bot=True, first_name="SpeedVipBot", username="SpeedVipBot"),
            "reply_markup": sent.markup if isinstance(sent.markup, InlineKeyboardMarkup) else None,
        }
        if sent.kind == "text":
            kwargs["text"] = sent.text or ""
        elif sent.kind == "rich":
            kwargs["rich_message"] = RichMessage(blocks=[], is_rtl=True)
        else:
            kwargs["caption"] = sent.text
            if sent.kind == "photo":
                kwargs["photo"] = [PhotoSize(file_id="photo", file_unique_id="photo", width=1, height=1)]
            else:
                kwargs["document"] = Document(file_id="doc", file_unique_id="doc")
        return Message(**kwargs)

    async def make_request(self, bot: Bot, method: TelegramMethod[Any], timeout: int | None = None) -> Any:
        self.requests.append(method)
        if type(method) in self.fail_with:
            raise self.fail_with.pop(type(method))
        if self.reject_emoji_ids:
            from aiogram.exceptions import TelegramBadRequest

            from app.core.vipbot import used_custom_ids

            if used_custom_ids(method) & self.reject_emoji_ids:
                raise TelegramBadRequest(method=method, message="Bad Request: DOCUMENT_INVALID")
        if type(method).__name__ == "GetCustomEmojiStickers":
            from aiogram.types import Sticker

            return [
                Sticker(file_id=i, file_unique_id=i, type="custom_emoji", width=100, height=100,
                        is_animated=False, is_video=False, custom_emoji_id=i)
                for i in method.custom_emoji_ids if i not in self.unknown_emoji_ids
            ]
        if isinstance(method, SendMessage):
            return self._message(self._store(int(method.chat_id), method.text, method.reply_markup))
        if isinstance(method, SendRichMessage):
            sent = self._store(
                int(method.chat_id),
                rich_html_to_plain_preview(method.rich_message),
                method.reply_markup,
                "rich",
            )
            sent.rich_html = rich_message_to_html(method.rich_message)
            return self._message(sent)
        if isinstance(method, SendPhoto):
            return self._message(self._store(int(method.chat_id), method.caption, method.reply_markup, "photo"))
        if isinstance(method, (SendDocument, SendVideo, SendAnimation)):
            return self._message(self._store(int(method.chat_id), method.caption, method.reply_markup, "document"))
        if isinstance(method, SendMediaGroup):
            return [self._message(self._store(int(method.chat_id), None, None, "photo")) for _ in method.media]
        if isinstance(method, (CopyMessage, ForwardMessage)):
            sent = self._store(int(method.chat_id), getattr(method, "caption", None), getattr(method, "reply_markup", None), "copy")
            return MessageId(message_id=sent.message_id) if isinstance(method, CopyMessage) else self._message(sent)
        if isinstance(method, (EditMessageText, EditMessageCaption, EditMessageReplyMarkup)):
            key = (int(method.chat_id), int(method.message_id))  # type: ignore[arg-type]
            sent = self.messages.get(key)
            if sent is None:
                sent = self._store(key[0], None, None)
            if isinstance(method, EditMessageText):
                if getattr(method, "rich_message", None) is not None:
                    sent.text = rich_html_to_plain_preview(method.rich_message)
                    sent.rich_html = rich_message_to_html(method.rich_message)
                    sent.kind = "rich"
                else:
                    sent.text = method.text
                    sent.rich_html = None
                    sent.kind = "text"
            elif isinstance(method, EditMessageCaption):
                sent.text = method.caption
            sent.markup = method.reply_markup
            return self._message(sent)
        if isinstance(method, DeleteMessage):
            sent = self.messages.get((int(method.chat_id), method.message_id))
            if sent:
                sent.deleted = True
            return True
        if isinstance(method, GetMe):
            return User(id=BOT_ID, is_bot=True, first_name="SpeedVipBot", username="SpeedVipBot")
        if isinstance(method, GetChatMember):
            status = self.member_status.get((int(method.chat_id), method.user_id), "member")
            user = User(id=method.user_id, is_bot=method.user_id == BOT_ID, first_name="u")
            if status == "left":
                return ChatMemberLeft(user=user)
            if status == "administrator":
                flags = {
                    name: True
                    for name, info in ChatMemberAdministrator.model_fields.items()
                    if info.is_required() and name not in ("user", "status")
                }
                flags.update(can_be_edited=False, is_anonymous=False)
                return ChatMemberAdministrator(user=user, **flags)
            return ChatMemberMember(user=user)
        if isinstance(method, GetFile):
            return File(file_id=method.file_id, file_unique_id=method.file_id, file_path=method.file_id)
        if isinstance(method, GetChat):
            from aiogram.types import ChatFullInfo

            return ChatFullInfo(id=int(method.chat_id), type="channel", title="Channel", accent_color_id=0, max_reaction_count=0, accepted_gift_types={"unlimited_gifts": False, "limited_gifts": False, "unique_gifts": False, "premium_subscription": False, "gifts_from_channels": False})
        if isinstance(method, AnswerCallbackQuery):
            return True
        return True

    # ---- inspection helpers ----

    def chat_messages(self, chat_id: int) -> list[Sent]:
        return [self.messages[k] for k in self.order if k[0] == chat_id and not self.messages[k].deleted]


TEXT_METHODS = (SendMessage, SendRichMessage)


def msg_text(method: Any) -> str:
    """Extract readable HTML/plain text from a recorded SendMessage or SendRichMessage."""
    if isinstance(method, SendRichMessage):
        return rich_html_to_plain_preview(method.rich_message)
    rich = getattr(method, "rich_message", None)
    if rich is not None:
        return rich_html_to_plain_preview(rich)
    return getattr(method, "text", None) or ""


class TgClient:
    def __init__(self, dp: Dispatcher, bot: Bot, session: MockSession, user_id: int = 5001, first_name: str = "Ali", username: str | None = "ali") -> None:
        self.dp = dp
        self.bot = bot
        self.session = session
        self.user_id = user_id
        self.first_name = first_name
        self.username = username
        self._update_ids = itertools.count(1)
        self._msg_ids = itertools.count(1)

    def as_user(self, user_id: int, first_name: str = "User", username: str | None = None) -> TgClient:
        """Another participant in the same simulated Telegram (shares the bot and recorded requests)."""
        client = TgClient(self.dp, self.bot, self.session, user_id, first_name, username)
        client._update_ids = self._update_ids
        return client

    def _user(self) -> User:
        return User(id=self.user_id, is_bot=False, first_name=self.first_name, username=self.username, language_code="fa")

    async def _feed(self, **event: Any) -> list[TelegramMethod[Any]]:
        before = len(self.session.requests)
        update = Update(update_id=next(self._update_ids), **event)
        await self.dp.feed_update(self.bot, update)
        return self.session.requests[before:]

    def _message_kwargs(self, chat_id: int | None, reply_to: Sent | None) -> dict[str, Any]:
        chat_id = chat_id or self.user_id
        kwargs: dict[str, Any] = {
            "message_id": next(self._msg_ids),
            "date": _now(),
            "chat": Chat(id=chat_id, type="private" if chat_id > 0 else "supergroup"),
            "from_user": self._user(),
        }
        if reply_to is not None:
            kwargs["reply_to_message"] = self.session._message(reply_to)
        return kwargs

    async def send(self, text: str, *, chat_id: int | None = None, reply_to: Sent | None = None) -> list[TelegramMethod[Any]]:
        kwargs = self._message_kwargs(chat_id, reply_to)
        entities = None
        if text.startswith("/"):
            from aiogram.types import MessageEntity

            entities = [MessageEntity(type="bot_command", offset=0, length=len(text.split()[0]))]
        return await self._feed(message=Message(text=text, entities=entities, **kwargs))

    async def send_photo(self, file_id: str = "receipt-photo", caption: str | None = None, *, chat_id: int | None = None, reply_to: Sent | None = None) -> list[TelegramMethod[Any]]:
        kwargs = self._message_kwargs(chat_id, reply_to)
        photo = [PhotoSize(file_id=file_id, file_unique_id=file_id, width=100, height=100)]
        return await self._feed(message=Message(photo=photo, caption=caption, **kwargs))

    async def send_document(self, file_id: str = "doc-file", file_name: str = "file.txt", caption: str | None = None, mime_type: str = "text/plain") -> list[TelegramMethod[Any]]:
        kwargs = self._message_kwargs(None, None)
        document = Document(file_id=file_id, file_unique_id=file_id, file_name=file_name, mime_type=mime_type)
        return await self._feed(message=Message(document=document, caption=caption, **kwargs))

    async def send_message_object(self, **fields: Any) -> list[TelegramMethod[Any]]:
        """Send a message with arbitrary fields (e.g. custom emoji entities, forward_origin)."""
        kwargs = self._message_kwargs(fields.pop("chat_id", None), fields.pop("reply_to", None))
        kwargs.update(fields)
        return await self._feed(message=Message(**kwargs))

    def screen(self, chat_id: int | None = None) -> Sent:
        """The newest message the bot left in the chat (the current screen)."""
        messages = self.session.chat_messages(chat_id or self.user_id)
        if not messages:
            raise AssertionError("the bot has not sent anything to this chat")
        return messages[-1]

    def screen_with(self, label: str, chat_id: int | None = None) -> Sent:
        """Newest message in the chat that has a button containing `label`."""
        for sent in reversed(self.session.chat_messages(chat_id or self.user_id)):
            if any(label in b.text for b in sent.buttons()):
                return sent
        raise AssertionError(f"no message with button {label!r}")

    async def click(self, label: str, *, chat_id: int | None = None) -> list[TelegramMethod[Any]]:
        """Click the button whose label contains `label` on the newest message that has it."""
        sent = self.screen_with(label, chat_id)
        button = sent.find(label)
        if button.callback_data is None:
            raise AssertionError(f"button {label!r} is not a callback button")
        return await self.click_data(button.callback_data, message=sent)

    async def click_data(self, data: CallbackData | str, *, message: Sent | None = None, chat_id: int | None = None) -> list[TelegramMethod[Any]]:
        packed = data.pack() if isinstance(data, CallbackData) else data
        chat_id = chat_id or self.user_id
        if message is None:
            existing = self.session.chat_messages(chat_id)
            message = existing[-1] if existing else self.session._store(chat_id, "", None)
        query = CallbackQuery(
            id=str(next(self._update_ids)),
            from_user=self._user(),
            chat_instance="ci",
            data=packed,
            message=self.session._message(message),
        )
        return await self._feed(callback_query=query)

    async def chat_member_transition(
        self,
        chat_id: int,
        *,
        old_status: str = "left",
        new_status: str = "member",
        title: str = "Channel",
        is_bot: bool = False,
    ) -> list[TelegramMethod[Any]]:
        from aiogram.types import ChatMemberBanned, ChatMemberLeft, ChatMemberMember, ChatMemberUpdated

        u = User(id=BOT_ID if is_bot else self.user_id, is_bot=is_bot, first_name=self.first_name, username=self.username)

        def _cm(st: str):
            if st == "kicked":
                return ChatMemberBanned(user=u, until_date=0)
            if st == "left":
                return ChatMemberLeft(user=u)
            return ChatMemberMember(user=u)

        upd = ChatMemberUpdated(
            chat=Chat(id=chat_id, type="channel", title=title),
            from_user=u,
            date=_now(),
            old_chat_member=_cm(old_status),
            new_chat_member=_cm(new_status),
        )
        return await self._feed(chat_member=upd)

    # ---- request inspection ----

    def sent(self, method_type: type | tuple[type, ...] = SendMessage, chat_id: int | None = None) -> list[Any]:
        found = [r for r in self.session.requests if isinstance(r, method_type)]
        if chat_id is not None:
            found = [r for r in found if int(getattr(r, "chat_id", 0) or 0) == chat_id]
        return found

    def texts(self, chat_id: int | None = None) -> list[str]:
        """Text of every message currently visible in the chat (after edits/deletes)."""
        return [m.text or "" for m in self.session.chat_messages(chat_id or self.user_id)]

    def alerts(self) -> list[str]:
        return [r.text for r in self.session.requests if isinstance(r, AnswerCallbackQuery) and r.text]
