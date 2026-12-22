"""Tickets admin (section='tickets'): open tickets by priority, reply (threaded), close.

Owner: feature E.

* Threaded replies: an admin's Telegram "Reply" to any message linked to a ticket (in the support group
  or an admin PM) is delivered to the user (text or copied media) and the ticket becomes ANSWERED.
* Notification buttons (🟢 پاسخ / 🔴 بستن) work in the support group and in PMs; the reply button opens a
  one-step form whose prompt is posted under the notification (the notification itself is never edited
  into a screen, it belongs to the thread).
* Panel: counts per status, lists (open: urgent first, then oldest first), ticket view with transcript,
  reply form, close / reopen (the user is notified).
"""

from __future__ import annotations

import contextlib

from aiogram import Bot, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Filter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyParameters
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import Sender, TicketStatus
from app.db.models import Ticket, User
from app.filters import IsAdmin
from app.keyboards import support as kb
from app.keyboards.common import AdminCB
from app.services import tickets
from app.states.support import AdminTicketForm
from app.texts import common
from app.texts import support as texts
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc

router = Router(name="admin.tickets")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
PAGE = 8
VIEW_MESSAGES = 10
STATUSES = tuple(s.value for s in TicketStatus)


class AdminThreadReply(Filter):
    """A Telegram reply to a message linked to a ticket, in an admin chat (not the ticket owner's chat)."""

    async def __call__(self, message: Message, session: AsyncSession) -> bool | dict:
        reply = message.reply_to_message
        if reply is None:
            return False
        ticket = await tickets.linked_ticket(session, message.chat.id, reply.message_id)
        if ticket is None or message.chat.id == ticket.user_id:
            return False
        return {"thread_ticket": ticket}


def _admin_name(call_or_message: CallbackQuery | Message) -> str:
    user = call_or_message.from_user
    return esc(user.full_name if user else "—")


# --------------------------------------------------------------------------------------------- sending a reply


async def send_admin_reply(message: Message, bot: Bot, session: AsyncSession, ticket: Ticket) -> str:
    """Store the admin's message in the ticket and deliver it to the user.

    Returns "sent" | "failed" (stored, but the user could not be reached) | "closed" | "unsupported".
    """
    content = tickets.content_from_message(message, tickets.ADMIN_MEDIA, formatted=True)
    if content is None:
        return "unsupported"
    if ticket.status == TicketStatus.CLOSED.value:
        return "closed"
    sender_id = message.from_user.id if message.from_user else None
    try:
        ticket, _ = await tickets.add_message(session, ticket.id, sender=Sender.ADMIN, sender_id=sender_id, content=content)
    except tickets.TicketClosed:
        return "closed"
    await tickets.link(session, ticket.id, message.chat.id, message.message_id)
    await session.commit()
    delivered = await tickets.deliver_to_user(bot, session, ticket, content)
    return "sent" if delivered else "failed"


async def _reply_note(message: Message, bot: Bot, session: AsyncSession, ticket: Ticket, result: str) -> None:
    """Short confirmation in the admin chat, as a reply to the admin's message (linked to the ticket)."""
    if result == "unsupported":
        await message.reply(texts.ADMIN_UNSUPPORTED)
        return
    if result == "closed":
        text, markup = texts.ADMIN_TICKET_IS_CLOSED.format(id=ticket.id), kb.admin_notification(ticket.id, closed=True)
    elif result == "failed":
        text, markup = texts.ADMIN_REPLY_FAILED.format(id=ticket.id), None
    else:
        text, markup = texts.ADMIN_REPLY_SENT.format(id=ticket.id), None
    await tickets.send_linked(bot, session, ticket.id, message.chat.id, text, markup, reply_to=message.message_id)


async def _delete_prompt(bot: Bot, data: dict) -> None:
    if data.get("prompt_chat") and data.get("prompt_id"):
        with contextlib.suppress(TelegramBadRequest):
            await bot.delete_message(data["prompt_chat"], data["prompt_id"])


# Registered first: an explicit Telegram reply always goes to the replied ticket.
@router.message(F.reply_to_message, NOT_COMMAND, AdminThreadReply())
async def thread_reply(
    message: Message, thread_ticket: Ticket, bot: Bot, session: AsyncSession, state: FSMContext
) -> None:
    if await state.get_state() == AdminTicketForm.reply.state:
        data = await state.get_data()
        if data.get("ticket_id") == thread_ticket.id:
            await state.clear()
            await _delete_prompt(bot, data)
    result = await send_admin_reply(message, bot, session, thread_ticket)
    await _reply_note(message, bot, session, thread_ticket, result)


@router.message(AdminTicketForm.reply, NOT_COMMAND)
async def form_reply(message: Message, bot: Bot, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    ticket = await session.get(Ticket, int(data.get("ticket_id") or 0), populate_existing=True)
    src = data.get("src", "p")
    if ticket is None:
        await state.clear()
        await message.reply(common.NOT_FOUND)
        return
    result = await send_admin_reply(message, bot, session, ticket)
    if result == "unsupported":
        if src == "n":
            await message.reply(texts.ADMIN_UNSUPPORTED)
        else:
            user = await session.get(User, ticket.user_id)
            ask = _reply_ask(ticket, user, in_group=False)
            await render(
                message,
                app,
                texts.ADMIN_UNSUPPORTED + "\n\n" + ask,
                kb.admin_reply_cancel(ticket.id, "p", data.get("f", "open"), int(data.get("page", 0))),
            )
        return
    await state.clear()
    if src == "n":
        await _delete_prompt(bot, data)
        await _reply_note(message, bot, session, ticket, result)
        return
    notice = {
        "sent": texts.ADMIN_NOTICE_SENT,
        "failed": texts.ADMIN_NOTICE_FAILED,
        "closed": texts.ADMIN_TICKET_IS_CLOSED.format(id=ticket.id) + "\n\n",
    }[result]
    f, page = data.get("f", "open"), int(data.get("page", 0))
    ticket = await session.get(Ticket, ticket.id, populate_existing=True)
    assert ticket is not None
    await render(message, app, notice + await ticket_view_text(app, session, ticket), kb.admin_ticket_view(ticket, f, page))


# --------------------------------------------------------------------------------------------- panel screens


async def tickets_screen(session: AsyncSession, status: str, page: int) -> tuple[str, object]:
    if status not in STATUSES:
        status = TicketStatus.OPEN.value
    counts = await tickets.status_counts(session)
    query = select(Ticket).where(Ticket.status == status)
    if status == TicketStatus.OPEN.value:
        query = query.order_by(tickets.priority_rank(), Ticket.created_at, Ticket.id)
    elif status == TicketStatus.ANSWERED.value:
        query = query.order_by(Ticket.updated_at.desc(), Ticket.id.desc())
    else:
        query = query.order_by(Ticket.closed_at.desc().nulls_last(), Ticket.id.desc())
    page = max(0, page)
    rows = (await session.execute(query.offset(page * PAGE).limit(PAGE + 1))).scalars().all()
    if not rows and page > 0:
        page = 0
        rows = (await session.execute(query.limit(PAGE + 1))).scalars().all()
    text = texts.ADMIN_TICKETS_HOME.format(
        open=counts[TicketStatus.OPEN.value],
        answered=counts[TicketStatus.ANSWERED.value],
        closed=counts[TicketStatus.CLOSED.value],
        section=texts.ADMIN_TICKETS_SECTION[status],
    )
    if not rows:
        text += texts.ADMIN_TICKETS_EMPTY
    return text, kb.admin_tickets(rows[:PAGE], status, page, len(rows) > PAGE)


async def ticket_view_text(app: App, session: AsyncSession, ticket: Ticket) -> str:
    user = await session.get(User, ticket.user_id)
    messages, total = await tickets.recent_messages(session, ticket.id, VIEW_MESSAGES)
    badge, priority = tickets.priority_text(ticket.priority)
    closed = (
        texts.ADMIN_TICKET_CLOSED_AT.format(closed=jdatetime_str(ticket.closed_at, app.config.tz))
        if ticket.closed_at
        else ""
    )
    return texts.ADMIN_TICKET_VIEW.format(
        id=ticket.id,
        department=esc(tickets.department_label(ticket.department)),
        name=tickets.user_link(user, ticket.user_id),
        user_id=ticket.user_id,
        subject=esc(ticket.subject),
        badge=badge,
        priority=priority,
        status_icon=kb.status_icon(ticket.status),
        status=texts.STATUS_LABELS.get(ticket.status, ticket.status),
        created=jdatetime_str(ticket.created_at, app.config.tz),
        updated=jdatetime_str(ticket.updated_at, app.config.tz),
        closed=closed,
        count=total,
        transcript=tickets.transcript(messages, total, app.config.tz, viewer="admin"),
    )


def _reply_ask(ticket: Ticket, user: User | None, *, in_group: bool) -> str:
    text = texts.ADMIN_REPLY_ASK.format(
        id=ticket.id, name=tickets.user_link(user, ticket.user_id), subject=esc(ticket.subject)
    )
    return text + (texts.ADMIN_REPLY_ASK_GROUP if in_group else "")


@router.callback_query(AdminCB.filter(F.section == "tickets"))
async def tickets_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    text, markup = await tickets_screen(session, TicketStatus.OPEN.value, 0)
    await render(call, app, text, markup)  # type: ignore[arg-type]


@router.callback_query(kb.AttCB.filter())
async def tickets_list(call: CallbackQuery, callback_data: kb.AttCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    text, markup = await tickets_screen(session, callback_data.status, callback_data.page)
    await render(call, app, text, markup)  # type: ignore[arg-type]


@router.callback_query(kb.AtCB.filter(F.action == "view"))
async def ticket_view(call: CallbackQuery, callback_data: kb.AtCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    ticket = await session.get(Ticket, callback_data.id, populate_existing=True)
    if ticket is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
        return
    await state.clear()
    await render(call, app, await ticket_view_text(app, session, ticket), kb.admin_ticket_view(ticket, callback_data.f, callback_data.p))


# --------------------------------------------------------------------------------------------- reply / cancel


@router.callback_query(kb.AtCB.filter(F.action == "reply"))
async def ticket_reply_start(
    call: CallbackQuery, callback_data: kb.AtCB, bot: Bot, app: App, session: AsyncSession, state: FSMContext
) -> None:
    ticket = await session.get(Ticket, callback_data.id, populate_existing=True)
    if ticket is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
        return
    if ticket.status == TicketStatus.CLOSED.value:
        await call.answer(texts.ADMIN_TICKET_IS_CLOSED.format(id=ticket.id), show_alert=True)
        if callback_data.src == "n" and isinstance(call.message, Message):
            with contextlib.suppress(TelegramBadRequest):
                await call.message.edit_reply_markup(reply_markup=kb.admin_notification(ticket.id, closed=True))
        return
    user = await session.get(User, ticket.user_id)
    if callback_data.src == "n" and call.message is not None:
        chat = call.message.chat
        in_group = chat.type != ChatType.PRIVATE
        prompt = await bot.send_message(
            chat.id,
            _reply_ask(ticket, user, in_group=in_group),
            reply_markup=kb.admin_reply_cancel(ticket.id, "n"),
            reply_parameters=ReplyParameters(message_id=call.message.message_id, allow_sending_without_reply=True),
        )
        # A reply to the prompt continues the thread too (needed in groups where the bot only sees replies).
        await tickets.link(session, ticket.id, chat.id, prompt.message_id)
        await state.set_state(AdminTicketForm.reply)
        await state.set_data({"ticket_id": ticket.id, "src": "n", "prompt_chat": chat.id, "prompt_id": prompt.message_id})
        with contextlib.suppress(TelegramBadRequest):
            await call.answer()
        return
    await state.set_state(AdminTicketForm.reply)
    await state.set_data({"ticket_id": ticket.id, "src": "p", "f": callback_data.f, "page": callback_data.p})
    await render(
        call,
        app,
        _reply_ask(ticket, user, in_group=False),
        kb.admin_reply_cancel(ticket.id, "p", callback_data.f, callback_data.p),
    )


@router.callback_query(kb.AtCB.filter(F.action == "cancel"))
async def ticket_reply_cancel(
    call: CallbackQuery, callback_data: kb.AtCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    if callback_data.src == "n":
        with contextlib.suppress(TelegramBadRequest):
            await call.answer(texts.ADMIN_REPLY_CANCELLED)
        if isinstance(call.message, Message):
            with contextlib.suppress(TelegramBadRequest):
                await call.message.delete()
        return
    ticket = await session.get(Ticket, callback_data.id, populate_existing=True)
    if ticket is None:
        text, markup = await tickets_screen(session, callback_data.f, callback_data.p)
        await render(call, app, text, markup)  # type: ignore[arg-type]
        return
    await render(call, app, await ticket_view_text(app, session, ticket), kb.admin_ticket_view(ticket, callback_data.f, callback_data.p))


# --------------------------------------------------------------------------------------------- close / reopen


@router.callback_query(kb.AtCB.filter(F.action.in_({"close", "reopen"})))
async def ticket_close_reopen(
    call: CallbackQuery, callback_data: kb.AtCB, bot: Bot, app: App, session: AsyncSession, state: FSMContext
) -> None:
    closing = callback_data.action == "close"
    admin_id = call.from_user.id
    if closing:
        changed = await tickets.close_ticket(session, callback_data.id, by_user=False, by=admin_id)
    else:
        changed = await tickets.reopen_ticket(session, callback_data.id, by=admin_id)
    ticket = changed or await session.get(Ticket, callback_data.id, populate_existing=True)
    if ticket is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
        return
    if changed is None:  # already in the requested state (double click / another admin)
        await call.answer(texts.TICKET_ALREADY_CLOSED if closing else texts.ADMIN_ALREADY_OPEN, show_alert=True)
    else:
        await session.commit()
        if closing:
            await tickets.notify_user_closed(bot, session, ticket)
        else:
            await tickets.notify_user_reopened(bot, session, ticket)

    is_closed = ticket.status == TicketStatus.CLOSED.value
    if callback_data.src == "n":
        if isinstance(call.message, Message):
            with contextlib.suppress(TelegramBadRequest):
                await call.message.edit_reply_markup(reply_markup=kb.admin_notification(ticket.id, closed=is_closed))
        if changed is not None:
            alert = texts.ADMIN_CLOSED_ALERT if closing else texts.ADMIN_REOPENED_ALERT
            with contextlib.suppress(TelegramBadRequest):
                await call.answer(alert.format(id=ticket.id))
            if call.message is not None:
                note = texts.ADMIN_CLOSED_NOTE if closing else texts.ADMIN_REOPENED_NOTE
                await tickets.send_linked(
                    bot,
                    session,
                    ticket.id,
                    call.message.chat.id,
                    note.format(id=ticket.id, admin=_admin_name(call)),
                    reply_to=call.message.message_id,
                )
        return
    notice = ""
    if changed is not None:
        notice = texts.ADMIN_NOTICE_CLOSED if closing else texts.ADMIN_NOTICE_REOPENED
    await render(
        call,
        app,
        notice + await ticket_view_text(app, session, ticket),
        kb.admin_ticket_view(ticket, callback_data.f, callback_data.p),
    )


async def show_admin_feedback_list(event: CallbackQuery | Message, app: App, *, status: str = "pending") -> None:
    from app.services import feedback

    items = await feedback.list_items(app, status=status)
    title_st = "همه موارد" if status == "all" else feedback.STATUS_LABELS.get(status, status)
    text = (
        "💡 <b>مدیریت پیشنهادات و انتقادات کاربران</b>\n\n"
        f"• فیلتر فعلی: <b>{title_st}</b>\n"
        f"• تعداد: <b>{len(items)} مورد</b>\n\n"
        "برای بررسی و تغییر وضعیت روی هر مورد بزنید 👇"
    )
    await render(event, app, text, kb.admin_feedback_list(items, active_status=status))


@router.callback_query(AdminCB.filter(F.section == "feedback"))
async def cb_admin_feedback_home(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_admin_feedback_list(call, app, status="pending")


@router.callback_query(kb.AfbCB.filter(F.action == "list"))
async def cb_admin_feedback_list(call: CallbackQuery, callback_data: kb.AfbCB, app: App) -> None:
    await show_admin_feedback_list(call, app, status=callback_data.arg or "pending")


@router.callback_query(kb.AfbCB.filter(F.action == "view"))
async def cb_admin_feedback_view(call: CallbackQuery, callback_data: kb.AfbCB, app: App) -> None:
    from datetime import datetime, timezone

    from app.services import feedback

    item = await feedback.get_item(app, callback_data.id)
    if item is None:
        await call.answer("❗️ مورد یافت نشد.", show_alert=True)
        await show_admin_feedback_list(call, app, status=callback_data.arg or "pending")
        return
    uname = f"@{item['username']}" if item.get("username") else f"<code>{item['user_id']}</code>"
    dt = jdatetime_str(datetime.fromtimestamp(int(item.get("created_at") or 0), tz=timezone.utc), app.config.tz)
    st_txt = feedback.STATUS_LABELS.get(str(item.get("status") or "pending"), "⏳ در انتظار بررسی")
    text = (
        f"{feedback.KIND_LABELS.get(item.get('kind', 'suggestion'), '💡 پیشنهاد')} <b>{feedback.code(item)}</b>\n\n"
        f"👤 کاربر: <b>{esc(item.get('full_name', 'کاربر'))}</b> ({uname})\n"
        f"📂 بخش: <b>{esc(item.get('dept_label', ''))}</b>\n"
        f"📊 وضعیت فعلی: <b>{st_txt}</b>\n"
        f"🕒 تاریخ: <code>{dt}</code>\n\n"
        f"📝 متن:\n<blockquote>{esc(item.get('text', ''))}</blockquote>"
    )
    await render(call, app, text, kb.admin_feedback_view(int(item["id"]), back_status=callback_data.arg or "pending"))


@router.callback_query(kb.AfbCB.filter(F.action == "status"))
async def cb_admin_feedback_status(call: CallbackQuery, callback_data: kb.AfbCB, bot: Bot, app: App) -> None:
    from app.services import feedback
    from app.services.notify import safe_send

    new_status = callback_data.arg
    updated = await feedback.update_status(app, callback_data.id, new_status)
    if updated is None:
        await call.answer("❗️ مورد یافت نشد.", show_alert=True)
        return
    st_txt = feedback.STATUS_LABELS.get(new_status, new_status)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(f"✅ وضعیت به «{st_txt}» تغییر یافت.")
    await safe_send(
        bot,
        int(updated["user_id"]),
        f"🔔 <b>به‌روزرسانی وضعیت {feedback.KIND_LABELS.get(updated.get('kind', 'suggestion'))} {feedback.code(updated)}</b>\n\n"
        f"• بخش مرتبط: <b>{esc(updated.get('dept_label', ''))}</b>\n"
        f"• وضعیت جدید: <b>{st_txt}</b>",
    )
    callback_data_view = kb.AfbCB(action="view", id=callback_data.id, arg=new_status)
    await cb_admin_feedback_view(call, callback_data_view, app)


__all__ = ["router", "send_admin_reply", "ticket_view_text", "tickets_screen"]
