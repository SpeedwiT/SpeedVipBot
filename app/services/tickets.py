"""Tickets: create, add messages, deliver to the admins / the user, thread links, close and reopen.

Threading: every Telegram message that belongs to a ticket (the notifications the bot posts in the
support group or the admins' PMs, the answers it delivers to the user, and the messages people sent
into the thread) is recorded in `TicketLink(chat_id, message_id, ticket_id)`. A Telegram "Reply" to
any linked message continues that ticket:

* in an admin chat -> the reply is delivered to the user and the ticket becomes ANSWERED;
* in the ticket owner's chat -> the message is appended, the ticket becomes OPEN again and it is
  forwarded to the admins as a reply to the latest admin-side message of the ticket.

Screens rendered with `render()` are never linked (they are edited in place later).

Used by the ticket handlers (user + admin) and by the AI escalation (`app.services.ai.assistant`).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import InlineKeyboardMarkup, Message, ReplyParameters
from sqlalchemy import case, func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import Sender, TicketPriority, TicketStatus
from app.db.models import BotLicensePlan, Ticket, TicketLink, TicketMessage, User
from app.keyboards import support as kb
from app.services.notify import admin_targets
from app.services.settings import K
from app.texts import support as texts
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, fit

logger = logging.getLogger(__name__)

MAX_OPEN_TICKETS = 3
SUBJECT_MAX = 100
USER_MEDIA = ("photo", "video", "document")
ADMIN_MEDIA = ("photo", "video", "animation", "document", "voice", "audio")
PRIORITIES = tuple(p.value for p in TicketPriority)
PRIORITY_RANK = {
    TicketPriority.URGENT.value: 0,
    TicketPriority.HIGH.value: 1,
    TicketPriority.MEDIUM.value: 2,
    TicketPriority.LOW.value: 3,
}

TEXT_LIMIT = 4000  # Telegram: 4096 characters per message
CAPTION_LIMIT = 1000  # Telegram: 1024 characters per caption
CHUNK = 3000
TRANSCRIPT_ITEM_CHARS = 350


# =====================================================================================================
# errors / content
# =====================================================================================================


class TicketError(Exception):
    pass


class TicketLimitReached(TicketError):
    def __init__(self, open_ids: Sequence[int]) -> None:
        super().__init__(f"{len(open_ids)} open tickets")
        self.open_ids = list(open_ids)


class TicketClosed(TicketError):
    pass


@dataclass(frozen=True)
class Content:
    """One message of a ticket thread: plain text (stored) + HTML (delivered) + optional media."""

    text: str = ""
    html: str = ""
    media_type: str | None = None
    file_id: str | None = None
    chat_id: int | None = None  # source message, copied with copy_message when available
    message_id: int | None = None

    @property
    def is_media(self) -> bool:
        return self.media_type is not None and self.file_id is not None


def content_from_text(text: str) -> Content:
    return Content(text=text, html=esc(text))


def content_from_message(
    message: Message, allowed: Sequence[str] = USER_MEDIA, *, formatted: bool = False
) -> Content | None:
    """Ticket content of a Telegram message, or None if its type is not accepted.

    `formatted=True` keeps the sender's formatting (bold, links, ...) via aiogram's entity-to-HTML
    conversion (always valid, escaped HTML); otherwise the text is simply escaped.
    """
    media_type: str | None = None
    file_id: str | None = None
    if message.text is not None:
        text = message.text
    else:
        if message.photo and "photo" in allowed:
            media_type, file_id = "photo", message.photo[-1].file_id
        elif message.video and "video" in allowed:
            media_type, file_id = "video", message.video.file_id
        elif message.animation and "animation" in allowed:
            media_type, file_id = "animation", message.animation.file_id
        elif message.document and "document" in allowed:
            media_type, file_id = "document", message.document.file_id
        elif message.voice and "voice" in allowed:
            media_type, file_id = "voice", message.voice.file_id
        elif message.audio and "audio" in allowed:
            media_type, file_id = "audio", message.audio.file_id
        else:
            return None
        text = message.caption or ""
    html = (message.html_text if formatted else esc(text)) if text else ""
    return Content(
        text=text,
        html=html,
        media_type=media_type,
        file_id=file_id,
        chat_id=message.chat.id,
        message_id=message.message_id,
    )


def normalize_priority(value: Any) -> str:
    value = str(value or "").strip().lower()
    return value if value in PRIORITIES else TicketPriority.MEDIUM.value


def normalize_department(value: Any) -> str:
    value = str(value or "").strip().lower()
    return value if value in texts.DEPARTMENT_LABELS else "general"


def department_label(value: Any) -> str:
    key = normalize_department(value)
    return texts.DEPARTMENT_LABELS.get(key, texts.BTN_DEPT_GENERAL)


@dataclass(frozen=True)
class Department:
    key: str
    label: str


async def active_departments(app: App, session: AsyncSession) -> list[Department]:
    """Ticket departments derived dynamically from the sections currently active in the bot."""
    from app.services import botlicense, menu_items
    from app.services import virtual as virtual_shop
    from app.services import vps as vps_shop

    off = await menu_items.disabled(app)
    test_enabled = bool(await app.settings.get(K.TEST_ENABLED))
    domain_enabled = bool(await app.settings.get(K.DOMAIN_ENABLED))
    referral_enabled = bool(await app.settings.get(K.REFERRAL_ENABLED))
    virtual_enabled = bool(await virtual_shop.shop_categories(session))
    host_available = await vps_shop.has_host_plans(session)
    botlic_enabled = bool(
        botlicense.is_vendor(app)
        and await session.scalar(select(BotLicensePlan.id).where(BotLicensePlan.is_active.is_(True)).limit(1))
    )
    site_url = str(await app.settings.get(K.SITE_URL) or "").strip()
    site_on = botlicense.is_vendor(app) or bool(await app.settings.get(K.BOT_SITE_ENABLED))

    candidates = (
        ("vpn", texts.BTN_DEPT_VPN, ("vpn" not in off) or ("test" not in off and test_enabled)),
        ("vps", texts.BTN_DEPT_VPS, "vps" not in off),
        ("host", texts.BTN_DEPT_HOST, ("host" not in off) and host_available),
        ("domain", texts.BTN_DEPT_DOMAIN, ("domain" not in off) and domain_enabled),
        ("reseller", texts.BTN_DEPT_RESELLER, "reseller" not in off),
        ("virtual", texts.BTN_DEPT_VIRTUAL, ("virtual" not in off) and virtual_enabled),
        ("botlic", texts.BTN_DEPT_BOTLIC, botlic_enabled),
        ("wallet", texts.BTN_DEPT_WALLET, "wallet" not in off),
        ("referral", texts.BTN_DEPT_REFERRAL, ("referral" not in off) and referral_enabled),
        ("site", texts.BTN_DEPT_SITE, bool(site_url and site_on)),
        ("multimedia", texts.BTN_DEPT_MULTIMEDIA, True),
        ("general", texts.BTN_DEPT_GENERAL, True),
    )
    return [Department(key, label) for key, label, enabled in candidates if enabled]


def clean_subject(value: str) -> str:
    return fit(" ".join((value or "").split()), SUBJECT_MAX)


# =====================================================================================================
# database
# =====================================================================================================


def priority_rank():  # SQL expression: urgent first
    return case(PRIORITY_RANK, value=Ticket.priority, else_=9)


async def open_ticket_ids(session: AsyncSession, user_id: int) -> list[int]:
    rows = await session.execute(
        select(Ticket.id)
        .where(Ticket.user_id == user_id, Ticket.status != TicketStatus.CLOSED.value)
        .order_by(Ticket.id)
    )
    return list(rows.scalars().all())


async def create_ticket(
    session: AsyncSession,
    *,
    user_id: int,
    subject: str,
    priority: str,
    content: Content,
    department: str = "general",
    sender: Sender = Sender.USER,
    sender_id: int | None = None,
    limit: int | None = MAX_OPEN_TICKETS,
) -> tuple[Ticket, TicketMessage]:
    """Open a ticket with its first message. Raises TicketLimitReached (the user row is locked so two
    concurrent requests cannot both pass the open-ticket limit)."""
    await session.execute(select(User.id).where(User.id == user_id).with_for_update())
    open_ids = await open_ticket_ids(session, user_id)
    if limit and len(open_ids) >= limit:
        raise TicketLimitReached(open_ids)
    ticket = Ticket(
        user_id=user_id,
        department=normalize_department(department),
        subject=clean_subject(subject) or "—",
        priority=normalize_priority(priority),
        status=TicketStatus.OPEN.value,
    )
    session.add(ticket)
    await session.flush()
    message = TicketMessage(
        ticket_id=ticket.id,
        sender=sender.value,
        sender_id=sender_id if sender_id is not None else user_id,
        text=content.text,
        media_type=content.media_type,
        file_id=content.file_id,
    )
    session.add(message)
    await session.flush()
    await session.refresh(ticket)
    return ticket, message


async def add_message(
    session: AsyncSession, ticket_id: int, *, sender: Sender, sender_id: int | None, content: Content
) -> tuple[Ticket, TicketMessage]:
    """Append a message (user -> OPEN, admin -> ANSWERED). Raises TicketClosed if the ticket is closed
    (checked atomically, so a reply racing with a close cannot reopen it)."""
    values: dict[str, Any] = {"updated_at": func.now()}
    if sender == Sender.USER:
        values["status"] = TicketStatus.OPEN.value
    elif sender == Sender.ADMIN:
        values["status"] = TicketStatus.ANSWERED.value
    stmt = (
        update(Ticket)
        .where(Ticket.id == ticket_id, Ticket.status != TicketStatus.CLOSED.value)
        .values(**values)
        .returning(Ticket.id)
        .execution_options(synchronize_session=False)
    )
    if (await session.execute(stmt)).scalar_one_or_none() is None:
        raise TicketClosed(ticket_id)
    message = TicketMessage(
        ticket_id=ticket_id,
        sender=sender.value,
        sender_id=sender_id,
        text=content.text,
        media_type=content.media_type,
        file_id=content.file_id,
    )
    session.add(message)
    await session.flush()
    ticket = await session.get(Ticket, ticket_id, populate_existing=True)
    assert ticket is not None
    return ticket, message


async def _set_status(session: AsyncSession, ticket_id: int, *, close: bool, note: str, by: int | None) -> Ticket | None:
    if close:
        where = Ticket.status != TicketStatus.CLOSED.value
        values: dict[str, Any] = {"status": TicketStatus.CLOSED.value, "closed_at": func.now()}
    else:
        where = Ticket.status == TicketStatus.CLOSED.value
        values = {"status": TicketStatus.OPEN.value, "closed_at": None}
    stmt = (
        update(Ticket)
        .where(Ticket.id == ticket_id, where)
        .values(updated_at=func.now(), **values)
        .returning(Ticket.id)
        .execution_options(synchronize_session=False)
    )
    if (await session.execute(stmt)).scalar_one_or_none() is None:
        return None
    session.add(TicketMessage(ticket_id=ticket_id, sender=Sender.SYSTEM.value, sender_id=by, text=note))
    await session.flush()
    return await session.get(Ticket, ticket_id, populate_existing=True)


CLOSED_BY_USER_NOTE = "🔒 تیکت توسط کاربر بسته شد."
CLOSED_BY_ADMIN_NOTE = "🔒 تیکت توسط پشتیبانی بسته شد."
REOPENED_NOTE = "🔓 تیکت توسط پشتیبانی بازگشایی شد."


async def close_ticket(session: AsyncSession, ticket_id: int, *, by_user: bool, by: int | None = None) -> Ticket | None:
    """Close an open/answered ticket; None if it was already closed (double click, two admins)."""
    note = CLOSED_BY_USER_NOTE if by_user else CLOSED_BY_ADMIN_NOTE
    return await _set_status(session, ticket_id, close=True, note=note, by=by)


async def reopen_ticket(session: AsyncSession, ticket_id: int, *, by: int | None = None) -> Ticket | None:
    """Reopen a closed ticket (status OPEN); None if it was not closed."""
    return await _set_status(session, ticket_id, close=False, note=REOPENED_NOTE, by=by)


async def link(session: AsyncSession, ticket_id: int, chat_id: int, message_id: int) -> None:
    stmt = pg_insert(TicketLink).values(chat_id=chat_id, message_id=message_id, ticket_id=ticket_id)
    stmt = stmt.on_conflict_do_update(
        index_elements=[TicketLink.chat_id, TicketLink.message_id], set_={"ticket_id": stmt.excluded.ticket_id}
    )
    await session.execute(stmt)


async def linked_ticket(session: AsyncSession, chat_id: int, message_id: int) -> Ticket | None:
    return (
        await session.execute(
            select(Ticket)
            .join(TicketLink, TicketLink.ticket_id == Ticket.id)
            .where(TicketLink.chat_id == chat_id, TicketLink.message_id == message_id)
        )
    ).scalar_one_or_none()


async def last_link(session: AsyncSession, ticket_id: int, chat_id: int) -> int | None:
    return (
        await session.execute(
            select(func.max(TicketLink.message_id)).where(
                TicketLink.ticket_id == ticket_id, TicketLink.chat_id == chat_id
            )
        )
    ).scalar_one_or_none()


async def recent_messages(session: AsyncSession, ticket_id: int, limit: int = 8) -> tuple[list[TicketMessage], int]:
    """The last `limit` messages (oldest first) and the total number of messages."""
    rows = (
        await session.execute(
            select(TicketMessage)
            .where(TicketMessage.ticket_id == ticket_id)
            .order_by(TicketMessage.id.desc())
            .limit(limit)
        )
    ).scalars().all()
    total = (
        await session.execute(select(func.count()).where(TicketMessage.ticket_id == ticket_id))
    ).scalar_one()
    return list(reversed(rows)), int(total)


async def status_counts(session: AsyncSession) -> dict[str, int]:
    rows = await session.execute(select(Ticket.status, func.count()).group_by(Ticket.status))
    counts = {status.value: 0 for status in TicketStatus}
    counts.update({status: int(count) for status, count in rows.all()})
    return counts


# =====================================================================================================
# presentation helpers
# =====================================================================================================


def user_link(user: User | None, user_id: int) -> str:
    name = esc(fit((user.full_name if user else "") or str(user_id), 48))
    text = f'<a href="tg://user?id={user_id}">{name}</a>'
    if user is not None and user.username:
        text += f" (@{esc(user.username)})"
    return text


def sender_label(sender: str, viewer: str) -> str:
    if sender == Sender.USER.value:
        return texts.SENDER_USER_SELF if viewer == "user" else texts.SENDER_USER
    if sender == Sender.ADMIN.value:
        return texts.SENDER_ADMIN
    if sender == Sender.AI.value:
        return texts.SENDER_AI
    return texts.SENDER_SYSTEM


def message_body(message: TicketMessage, limit: int = TRANSCRIPT_ITEM_CHARS) -> str:
    body = esc(fit(message.text, limit)) if message.text else ""
    if message.media_type:
        label = texts.MEDIA_LABELS.get(message.media_type, "📎")
        body = f"[{label}]" + (f" {body}" if body else "")
    return body or texts.EMPTY_MESSAGE


def transcript(
    messages: Sequence[TicketMessage], total: int, tz: ZoneInfo, *, viewer: str, budget: int = 2600
) -> str:
    items = [
        texts.TRANSCRIPT_ITEM.format(
            icon=texts.SENDER_ICONS.get(m.sender, "•"),
            sender=sender_label(m.sender, viewer),
            time=jdatetime_str(m.created_at, tz),
            body=message_body(m),
        )
        for m in messages
    ]
    while len(items) > 1 and sum(len(i) for i in items) > budget:
        items.pop(0)
    if not items:
        return texts.NO_MESSAGES
    older = total - len(items)
    return (texts.TRANSCRIPT_OLDER.format(count=older) if older > 0 else "") + "".join(items).rstrip()


def priority_text(priority: str) -> tuple[str, str]:
    return kb.priority_badge(priority), texts.PRIORITY_LABELS.get(priority, priority)


def admin_header(ticket: Ticket, user: User | None, kind: str, tz: ZoneInfo) -> str:
    badge, label = priority_text(ticket.priority)
    header = texts.ADMIN_TICKET_HEADER.format(
        department=esc(department_label(ticket.department)),
        badge=badge,
        priority=label,
        name=user_link(user, ticket.user_id),
        user_id=ticket.user_id,
        subject=esc(ticket.subject),
        time=jdatetime_str(datetime.now(timezone.utc), tz),
    )
    template = {
        "new": texts.ADMIN_TICKET_NEW,
        "ai": texts.ADMIN_TICKET_AI,
    }.get(kind, texts.ADMIN_TICKET_FOLLOWUP)
    return template.format(id=ticket.id, header=header)


# =====================================================================================================
# sending
# =====================================================================================================


class _Rejected(Exception):
    """Telegram refused the request (bad HTML, unknown file, ...)."""


async def _call(factory: Callable[[], Awaitable[Any]]) -> Any | None:
    """Run a Telegram call; None when the chat is unreachable (blocked bot, deleted chat)."""
    for _ in range(3):
        try:
            return await factory()
        except TelegramRetryAfter as exc:
            await asyncio.sleep(min(exc.retry_after, 30) + 0.5)
        except TelegramForbiddenError:
            return None
        except TelegramBadRequest as exc:
            raise _Rejected(str(exc)) from exc
    return None


def _reply(reply_to: int | None) -> dict[str, Any]:
    if not reply_to:
        return {}
    return {"reply_parameters": ReplyParameters(message_id=reply_to, allow_sending_without_reply=True)}


async def _send_text(
    bot: Bot, chat_id: int, text: str, markup: InlineKeyboardMarkup | None, reply_to: int | None
) -> int | None:
    result = await _call(lambda: bot.send_message(chat_id, text, reply_markup=markup, **_reply(reply_to)))
    return result.message_id if result is not None else None


async def _send_media(
    bot: Bot, chat_id: int, content: Content, caption: str, markup: InlineKeyboardMarkup | None, reply_to: int | None
) -> int | None:
    extra = _reply(reply_to)
    if content.chat_id is not None and content.message_id is not None:
        result = await _call(
            lambda: bot.copy_message(
                chat_id, content.chat_id, content.message_id, caption=caption, reply_markup=markup, **extra
            )
        )
        return result.message_id if result is not None else None
    senders = {
        "photo": bot.send_photo,
        "video": bot.send_video,
        "animation": bot.send_animation,
        "document": bot.send_document,
        "voice": bot.send_voice,
        "audio": bot.send_audio,
    }
    send = senders.get(content.media_type or "", bot.send_document)
    result = await _call(lambda: send(chat_id, content.file_id, caption=caption, reply_markup=markup, **extra))
    return result.message_id if result is not None else None


def _chunks(text: str, size: int = CHUNK) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


async def deliver(
    bot: Bot,
    chat_id: int,
    *,
    header: str,
    content: Content,
    body_template: str,
    footer: str = "",
    markup: InlineKeyboardMarkup | None = None,
    reply_to: int | None = None,
) -> list[int]:
    """Send one thread message (header + body, or the copied media with the header as caption).

    Long bodies are sent as extra messages (replies to the first one). If Telegram rejects the
    formatted body, it is sent again as escaped plain text. Returns the ids of the sent messages.
    """
    plain = content.text.strip()
    formatted = content.html.strip()
    escaped = esc(plain)

    def compose(body: str) -> str:
        return header + (body_template.format(body=body) if body else "") + footer

    try:
        if content.is_media:
            fits = len(header) + len(footer) + len(plain) + 40 <= CAPTION_LIMIT
            first_caption = compose(formatted) if fits else header + footer
            try:
                first = await _send_media(bot, chat_id, content, first_caption, markup, reply_to)
            except _Rejected:
                if not fits or formatted == escaped:
                    raise
                first = await _send_media(bot, chat_id, content, compose(escaped), markup, reply_to)
            if first is None:
                return []
            ids = [first]
            if not fits and plain:
                for chunk in _chunks(plain):
                    extra = await _send_text(bot, chat_id, esc(chunk), None, first)
                    if extra is not None:
                        ids.append(extra)
            return ids

        if len(header) + len(footer) + len(plain) + 60 <= TEXT_LIMIT:
            try:
                first = await _send_text(bot, chat_id, compose(formatted), markup, reply_to)
            except _Rejected:
                if formatted == escaped:
                    raise
                first = await _send_text(bot, chat_id, compose(escaped), markup, reply_to)
            return [first] if first is not None else []

        first = await _send_text(bot, chat_id, header + footer, markup, reply_to)
        if first is None:
            return []
        ids = [first]
        for chunk in _chunks(plain):
            extra = await _send_text(bot, chat_id, esc(chunk), None, first)
            if extra is not None:
                ids.append(extra)
        return ids
    except _Rejected as exc:
        logger.warning("Could not deliver a ticket message to %s: %s", chat_id, exc)
        return []


async def send_linked(
    bot: Bot,
    session: AsyncSession,
    ticket_id: int,
    chat_id: int,
    text: str,
    markup: InlineKeyboardMarkup | None = None,
    reply_to: int | None = None,
) -> int | None:
    """Send a short text that belongs to the ticket thread and link it."""
    try:
        message_id = await _send_text(bot, chat_id, text, markup, reply_to)
    except _Rejected as exc:
        logger.warning("Could not send to %s: %s", chat_id, exc)
        return None
    if message_id is not None:
        await link(session, ticket_id, chat_id, message_id)
    return message_id


async def deliver_to_admins(
    bot: Bot,
    app: App,
    session: AsyncSession,
    ticket: Ticket,
    user: User | None,
    content: Content,
    *,
    kind: str = "message",
) -> int:
    """Post a ticket message to the support group (or every admin's PM) and link what was sent.

    kind: "new" (first message of a ticket), "ai" (escalated from the AI chat) or "message" (follow-up,
    sent as a reply to the latest admin-side message of the ticket in that chat). Returns the number of
    chats reached.
    """
    header = admin_header(ticket, user, kind, app.config.tz)
    footer = texts.ADMIN_TICKET_HINT if kind in ("new", "ai") else ""
    reached = 0
    for chat_id in await admin_targets(app):
        reply_to = None if kind in ("new", "ai") else await last_link(session, ticket.id, chat_id)
        ids = await deliver(
            bot,
            chat_id,
            header=header,
            content=content,
            body_template=texts.ADMIN_TICKET_BODY,
            footer=footer,
            markup=kb.admin_notification(ticket.id),
            reply_to=reply_to,
        )
        for message_id in ids:
            await link(session, ticket.id, chat_id, message_id)
        if ids:
            reached += 1
    return reached


async def deliver_to_user(bot: Bot, session: AsyncSession, ticket: Ticket, content: Content) -> bool:
    """Deliver a support answer to the ticket owner (linked, so the user can reply to it)."""
    header = texts.SUPPORT_REPLY.format(id=ticket.id, subject=esc(ticket.subject))
    ids = await deliver(
        bot,
        ticket.user_id,
        header=header,
        content=content,
        body_template="\n\n{body}",
        footer=texts.SUPPORT_REPLY_HINT,
        markup=kb.delivered_reply(ticket.id),
    )
    for message_id in ids:
        await link(session, ticket.id, ticket.user_id, message_id)
    return bool(ids)


async def notify_user_closed(bot: Bot, session: AsyncSession, ticket: Ticket) -> None:
    await send_linked(
        bot,
        session,
        ticket.id,
        ticket.user_id,
        texts.TICKET_CLOSED_BY_ADMIN.format(id=ticket.id, subject=esc(ticket.subject)),
        kb.new_ticket_shortcut(),
    )


async def notify_user_reopened(bot: Bot, session: AsyncSession, ticket: Ticket) -> None:
    await send_linked(
        bot,
        session,
        ticket.id,
        ticket.user_id,
        texts.TICKET_REOPENED_USER.format(id=ticket.id, subject=esc(ticket.subject)),
        kb.delivered_reply(ticket.id),
    )


async def notify_admins_user_closed(bot: Bot, app: App, session: AsyncSession, ticket: Ticket) -> None:
    text = texts.ADMIN_USER_CLOSED.format(id=ticket.id, subject=esc(ticket.subject))
    for chat_id in await admin_targets(app):
        reply_to = await last_link(session, ticket.id, chat_id)
        await send_linked(bot, session, ticket.id, chat_id, text, kb.admin_notification(ticket.id, closed=True), reply_to)


__all__ = [
    "ADMIN_MEDIA",
    "MAX_OPEN_TICKETS",
    "PRIORITIES",
    "SUBJECT_MAX",
    "USER_MEDIA",
    "Content",
    "TicketClosed",
    "TicketError",
    "TicketLimitReached",
    "add_message",
    "admin_header",
    "clean_subject",
    "close_ticket",
    "content_from_message",
    "content_from_text",
    "create_ticket",
    "deliver",
    "deliver_to_admins",
    "deliver_to_user",
    "last_link",
    "link",
    "linked_ticket",
    "normalize_priority",
    "notify_admins_user_closed",
    "notify_user_closed",
    "notify_user_reopened",
    "open_ticket_ids",
    "priority_rank",
    "priority_text",
    "recent_messages",
    "reopen_ticket",
    "send_linked",
    "status_counts",
    "transcript",
    "user_link",
]
