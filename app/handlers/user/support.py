"""Support menu (tickets + AI), tickets with priority, threaded replies. Entry point: MenuCB(action='support').

Owner: feature E.

Ticket flow: priority (buttons) -> subject (text) -> message (text / photo / video / document) -> the
ticket is opened and posted to the admins. A Telegram "Reply" to any support message of a ticket in
the user's chat appends to that ticket (threaded); the "ارسال پیام" button does the same with a form.
"""

from __future__ import annotations

import contextlib

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Filter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import Sender, TicketStatus
from app.db.models import Ticket, User
from app.filters import IsPrivate
from app.keyboards import support as kb
from app.keyboards.common import MenuCB
from app.services import tickets
from app.services.settings import K
from app.states.support import TicketForm
from app.texts import common
from app.texts import support as texts
from app.ui import rich as rich_ui
from app.ui.buttons import Kb
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, fit

router = Router(name="user.support")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

NOT_COMMAND = ~F.text.startswith("/")
LIST_LIMIT = 10
VIEW_MESSAGES = 8


class UserThreadReply(Filter):
    """A Telegram reply, in the ticket owner's chat, to a message linked to one of their tickets."""

    async def __call__(self, message: Message, session: AsyncSession) -> bool | dict:
        reply = message.reply_to_message
        if reply is None or message.from_user is None:
            return False
        ticket = await tickets.linked_ticket(session, message.chat.id, reply.message_id)
        if ticket is None or ticket.user_id != message.from_user.id or message.chat.id != ticket.user_id:
            return False
        return {"thread_ticket": ticket}


async def screen(
    call: CallbackQuery, app: App, text: str, markup: InlineKeyboardMarkup | None, thread_message: int = 0
) -> None:
    """Render a screen. Buttons under thread messages (`m=1`) keep that message (it belongs to the ticket)
    and show the screen as a new message instead of editing it."""
    if thread_message and isinstance(call.message, Message):
        with contextlib.suppress(TelegramBadRequest):
            await call.answer()
        await render(call.message, app, text, markup)
        return
    await render(call, app, text, markup)


async def _owned_ticket(session: AsyncSession, ticket_id: int, user: User) -> Ticket | None:
    ticket = await session.get(Ticket, ticket_id, populate_existing=True)
    if ticket is None or ticket.user_id != user.id:
        return None
    return ticket


def _priority(value: str) -> tuple[str, str]:
    return kb.priority_badge(value), texts.PRIORITY_LABELS.get(value, value)


async def ticket_view_text(app: App, session: AsyncSession, ticket: Ticket) -> str:
    messages, total = await tickets.recent_messages(session, ticket.id, VIEW_MESSAGES)
    badge, priority = _priority(ticket.priority)
    text = texts.TICKET_VIEW.format(
        id=ticket.id,
        department=esc(tickets.department_label(ticket.department)),
        subject=esc(ticket.subject),
        badge=badge,
        priority=priority,
        status_icon=kb.status_icon(ticket.status),
        status=texts.STATUS_LABELS.get(ticket.status, ticket.status),
        created=jdatetime_str(ticket.created_at, app.config.tz),
        updated=jdatetime_str(ticket.updated_at, app.config.tz),
        transcript=tickets.transcript(messages, total, app.config.tz, viewer="user"),
    )
    if ticket.status == TicketStatus.CLOSED.value:
        text += texts.TICKET_VIEW_CLOSED
    return text


# --------------------------------------------------------------------------------------------- menus


async def show_support(event, app: App) -> None:
    username = (await app.settings.get(K.SUPPORT_USERNAME) or "").strip()
    if username and not username.startswith("@") and not username.startswith("http"):
        username = "@" + username
    if await app.settings.get(K.RICH_UI_ENABLED):
        rows: list[tuple[str, str]] = [
            ("🎟 سیستم تیکت", "ثبت و پیگیری با انتخاب دپارتمان ✅"),
            ("🤖 پشتیبان هوشمند", "پاسخگویی آنی ۲۴ ساعته ✅"),
        ]
        if username:
            rows.append(("👤 پشتیبانی مستقیم", esc(username)))
        text = "\n\n".join([
            rich_ui.heading("☎️ پشتیبانی و ارتباط با ما"),
            rich_ui.kv_table(rows),
            rich_ui.quote("یکی از روش‌های پشتیبانی زیر را انتخاب کنید 👇"),
        ])
    else:
        text = texts.SUPPORT_MENU
        if username:
            text += texts.SUPPORT_USERNAME_LINE.format(username=esc(username))
    await render(event, app, text, kb.support_menu())


@router.callback_query(MenuCB.filter(F.action == "support"))
async def support_home(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_support(call, app)


@router.callback_query(kb.TkCB.filter(F.action.in_({"home", "cancel"})))
async def tickets_home(call: CallbackQuery, callback_data: kb.TkCB, app: App, state: FSMContext) -> None:
    await state.clear()
    if await app.settings.get(K.RICH_UI_ENABLED):
        text = "\n\n".join([
            rich_ui.heading("🎟 سیستم تیکت"),
            "برای ایجاد تیکت جدید یا مشاهده تیکت‌های خود از گزینه‌های زیر استفاده کنید:",
            rich_ui.kv_table([
                ("🆕 ثبت تیکت جدید", "انتخاب دپارتمان و اولویت"),
                ("📋 تیکت‌های من", "پیگیری وضعیت و پاسخ ادمین"),
            ]),
            rich_ui.quote("برای ارسال پیام جدید یا پیگیری درخواست‌ها از دکمه‌های زیر استفاده کنید 👇"),
        ])
    else:
        text = texts.TICKETS_MENU
    await screen(call, app, text, kb.tickets_menu(), callback_data.m)


# --------------------------------------------------------------------------------------------- threaded replies
# Registered before the form handlers: an explicit Telegram reply always goes to the replied ticket.


@router.message(F.reply_to_message, NOT_COMMAND, UserThreadReply())
async def thread_reply(
    message: Message,
    thread_ticket: Ticket,
    bot: Bot,
    app: App,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    content = tickets.content_from_message(message, tickets.USER_MEDIA)
    if content is None:
        await message.reply(texts.TICKET_MESSAGE_INVALID)
        return
    if thread_ticket.status == TicketStatus.CLOSED.value:
        await message.reply(texts.TICKET_IS_CLOSED.format(id=thread_ticket.id), reply_markup=kb.new_ticket_shortcut())
        return
    try:
        ticket, _ = await tickets.add_message(session, thread_ticket.id, sender=Sender.USER, sender_id=user.id, content=content)
    except tickets.TicketClosed:
        await message.reply(texts.TICKET_IS_CLOSED.format(id=thread_ticket.id), reply_markup=kb.new_ticket_shortcut())
        return
    if await state.get_state() == TicketForm.reply.state and (await state.get_data()).get("ticket_id") == ticket.id:
        await state.clear()
    await tickets.link(session, ticket.id, message.chat.id, message.message_id)
    await session.commit()
    confirmation = await message.reply(texts.TICKET_THREAD_SENT.format(id=ticket.id))
    await tickets.link(session, ticket.id, confirmation.chat.id, confirmation.message_id)
    await tickets.deliver_to_admins(bot, app, session, ticket, user, content, kind="message")


# --------------------------------------------------------------------------------------------- new ticket


async def _limit_screen(call: CallbackQuery, app: App, count: int, thread_message: int) -> None:
    await screen(
        call,
        app,
        texts.TICKET_LIMIT.format(count=count, max=tickets.MAX_OPEN_TICKETS),
        kb.limit_reached(),
        thread_message,
    )


@router.callback_query(kb.TkCB.filter(F.action == "new"))
async def ticket_new(
    call: CallbackQuery, callback_data: kb.TkCB, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    await state.clear()
    open_ids = await tickets.open_ticket_ids(session, user.id)
    if len(open_ids) >= tickets.MAX_OPEN_TICKETS:
        await _limit_screen(call, app, len(open_ids), callback_data.m)
        return
    depts = await tickets.active_departments(app, session)
    await state.set_state(TicketForm.department)
    await screen(call, app, texts.TICKET_DEPT_ASK, kb.department_choice(depts), callback_data.m)


@router.callback_query(TicketForm.department, kb.TkCB.filter(F.action == "dept"))
async def ticket_department(
    call: CallbackQuery, callback_data: kb.TkCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    depts = await tickets.active_departments(app, session)
    if callback_data.arg not in {d.key for d in depts}:
        await render(call, app, texts.TICKET_DEPT_INVALID + "\n\n" + texts.TICKET_DEPT_ASK, kb.department_choice(depts))
        return
    await state.update_data(department=callback_data.arg)
    await state.set_state(TicketForm.priority)
    dept_label = esc(tickets.department_label(callback_data.arg))
    await render(call, app, texts.TICKET_PRIORITY_ASK.format(department=dept_label), kb.priority_choice())


@router.callback_query(kb.TkCB.filter(F.action == "dept"))
async def ticket_department_expired(call: CallbackQuery, app: App, state: FSMContext) -> None:
    """A department button of a form that is no longer active: start again from the tickets menu."""
    await state.clear()
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(common.EXPIRED_BUTTON)
    await render(call, app, texts.TICKETS_MENU, kb.tickets_menu())


@router.message(TicketForm.department, NOT_COMMAND)
async def ticket_department_typed(message: Message, app: App, session: AsyncSession) -> None:
    depts = await tickets.active_departments(app, session)
    await render(message, app, texts.TICKET_DEPT_INVALID + "\n\n" + texts.TICKET_DEPT_ASK, kb.department_choice(depts))


@router.callback_query(TicketForm.priority, kb.TkCB.filter(F.action == "prio"))
async def ticket_priority(call: CallbackQuery, callback_data: kb.TkCB, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    dept_label = esc(tickets.department_label(data.get("department")))
    if callback_data.arg not in tickets.PRIORITIES:
        await render(
            call,
            app,
            texts.TICKET_PRIORITY_INVALID + "\n\n" + texts.TICKET_PRIORITY_ASK.format(department=dept_label),
            kb.priority_choice(),
        )
        return
    await state.update_data(priority=callback_data.arg)
    await state.set_state(TicketForm.subject)
    badge, priority = _priority(callback_data.arg)
    await render(
        call,
        app,
        texts.TICKET_SUBJECT_ASK.format(department=dept_label, badge=badge, priority=priority, max=tickets.SUBJECT_MAX),
        kb.form_cancel(kb.TkCB(action="cancel")),
    )


@router.callback_query(kb.TkCB.filter(F.action == "prio"))
async def ticket_priority_expired(call: CallbackQuery, app: App, state: FSMContext) -> None:
    """A priority button of a form that is no longer active: start again from the tickets menu."""
    await state.clear()
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(common.EXPIRED_BUTTON)
    await render(call, app, texts.TICKETS_MENU, kb.tickets_menu())


@router.message(TicketForm.priority, NOT_COMMAND)
async def ticket_priority_typed(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    dept_label = esc(tickets.department_label(data.get("department")))
    await render(
        message,
        app,
        texts.TICKET_PRIORITY_INVALID + "\n\n" + texts.TICKET_PRIORITY_ASK.format(department=dept_label),
        kb.priority_choice(),
    )


@router.message(TicketForm.subject, NOT_COMMAND)
async def ticket_subject(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    dept_label = esc(tickets.department_label(data.get("department")))
    priority_value = data.get("priority") or "medium"
    badge, priority = _priority(priority_value)
    ask = texts.TICKET_SUBJECT_ASK.format(department=dept_label, badge=badge, priority=priority, max=tickets.SUBJECT_MAX)
    cancel = kb.form_cancel(kb.TkCB(action="cancel"))
    if message.text is None:
        await render(message, app, common.SEND_TEXT + "\n\n" + ask, cancel)
        return
    subject = " ".join(message.text.split())
    if not subject:
        await render(message, app, texts.TICKET_SUBJECT_EMPTY + "\n\n" + ask, cancel)
        return
    if len(subject) > tickets.SUBJECT_MAX:
        error = texts.TICKET_SUBJECT_TOO_LONG.format(max=tickets.SUBJECT_MAX, length=len(subject))
        await render(message, app, error + "\n\n" + ask, cancel)
        return
    await state.update_data(subject=subject)
    await state.set_state(TicketForm.message)
    await render(
        message,
        app,
        texts.TICKET_MESSAGE_ASK.format(department=dept_label, badge=badge, priority=priority, subject=esc(subject)),
        cancel,
    )


@router.message(TicketForm.message, NOT_COMMAND)
async def ticket_message(
    message: Message, bot: Bot, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    data = await state.get_data()
    dept_value = tickets.normalize_department(data.get("department"))
    priority_value, subject = data.get("priority"), data.get("subject")
    if not priority_value or not subject:  # form data lost (e.g. storage reset)
        await state.clear()
        await render(message, app, texts.TICKETS_MENU, kb.tickets_menu())
        return
    dept_label = esc(tickets.department_label(dept_value))
    content = tickets.content_from_message(message, tickets.USER_MEDIA)
    if content is None:
        badge, priority = _priority(priority_value)
        ask = texts.TICKET_MESSAGE_ASK.format(
            department=dept_label, badge=badge, priority=priority, subject=esc(subject)
        )
        await render(message, app, texts.TICKET_MESSAGE_INVALID + "\n\n" + ask, kb.form_cancel(kb.TkCB(action="cancel")))
        return
    try:
        ticket, _ = await tickets.create_ticket(
            session, user_id=user.id, department=dept_value, subject=subject, priority=priority_value, content=content
        )
    except tickets.TicketLimitReached as exc:
        await state.clear()
        await render(
            message,
            app,
            texts.TICKET_LIMIT.format(count=len(exc.open_ids), max=tickets.MAX_OPEN_TICKETS),
            kb.limit_reached(),
        )
        return
    await tickets.link(session, ticket.id, message.chat.id, message.message_id)
    await state.clear()
    await session.commit()
    badge, priority = _priority(ticket.priority)
    await render(
        message,
        app,
        texts.TICKET_CREATED.format(
            id=ticket.id,
            department=esc(tickets.department_label(ticket.department)),
            badge=badge,
            priority=priority,
            subject=esc(ticket.subject),
        ),
        kb.ticket_created(ticket.id),
    )
    await tickets.deliver_to_admins(bot, app, session, ticket, user, content, kind="new")


# --------------------------------------------------------------------------------------------- list / view


@router.callback_query(kb.TkCB.filter(F.action == "list"))
async def tickets_list(
    call: CallbackQuery, callback_data: kb.TkCB, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    await state.clear()
    rows = (
        await session.execute(
            select(Ticket).where(Ticket.user_id == user.id).order_by(Ticket.id.desc()).limit(LIST_LIMIT)
        )
    ).scalars().all()
    text = texts.TICKETS_LIST if rows else texts.TICKETS_EMPTY
    await screen(call, app, text, kb.tickets_list(rows), callback_data.m)


@router.callback_query(kb.TkCB.filter(F.action == "view"))
async def ticket_view(
    call: CallbackQuery, callback_data: kb.TkCB, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    ticket = await _owned_ticket(session, callback_data.id, user)
    if ticket is None:
        await call.answer(texts.TICKET_NOT_FOUND, show_alert=True)
        return
    await state.clear()
    await screen(call, app, await ticket_view_text(app, session, ticket), kb.ticket_view(ticket), callback_data.m)


# --------------------------------------------------------------------------------------------- follow-up message (form)


@router.callback_query(kb.TkCB.filter(F.action == "msg"))
async def ticket_message_start(
    call: CallbackQuery, callback_data: kb.TkCB, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    ticket = await _owned_ticket(session, callback_data.id, user)
    if ticket is None:
        await call.answer(texts.TICKET_NOT_FOUND, show_alert=True)
        return
    if ticket.status == TicketStatus.CLOSED.value:
        await call.answer(texts.TICKET_ALREADY_CLOSED, show_alert=True)
        await screen(call, app, await ticket_view_text(app, session, ticket), kb.ticket_view(ticket), callback_data.m)
        return
    await state.set_state(TicketForm.reply)
    await state.set_data({"ticket_id": ticket.id})
    await screen(
        call,
        app,
        texts.TICKET_REPLY_ASK.format(id=ticket.id, subject=esc(ticket.subject)),
        kb.form_cancel(kb.TkCB(action="view", id=ticket.id)),
        callback_data.m,
    )


@router.message(TicketForm.reply, NOT_COMMAND)
async def ticket_message_send(
    message: Message, bot: Bot, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    ticket_id = (await state.get_data()).get("ticket_id")
    ticket = await _owned_ticket(session, int(ticket_id or 0), user)
    if ticket is None:
        await state.clear()
        await render(message, app, texts.TICKET_NOT_FOUND, kb.tickets_menu())
        return
    content = tickets.content_from_message(message, tickets.USER_MEDIA)
    if content is None:
        ask = texts.TICKET_REPLY_ASK.format(id=ticket.id, subject=esc(ticket.subject))
        await render(message, app, texts.TICKET_MESSAGE_INVALID + "\n\n" + ask, kb.form_cancel(kb.TkCB(action="view", id=ticket.id)))
        return
    try:
        ticket, _ = await tickets.add_message(session, ticket.id, sender=Sender.USER, sender_id=user.id, content=content)
    except tickets.TicketClosed:
        await state.clear()
        await render(message, app, texts.TICKET_IS_CLOSED.format(id=ticket.id), kb.ticket_view(ticket))
        return
    await tickets.link(session, ticket.id, message.chat.id, message.message_id)
    await state.clear()
    await session.commit()
    await render(message, app, texts.TICKET_REPLY_SENT.format(id=ticket.id), kb.after_user_message(ticket.id))
    await tickets.deliver_to_admins(bot, app, session, ticket, user, content, kind="message")


# --------------------------------------------------------------------------------------------- close


@router.callback_query(kb.TkCB.filter(F.action == "close"))
async def ticket_close_ask(
    call: CallbackQuery, callback_data: kb.TkCB, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    ticket = await _owned_ticket(session, callback_data.id, user)
    if ticket is None:
        await call.answer(texts.TICKET_NOT_FOUND, show_alert=True)
        return
    await state.clear()
    if ticket.status == TicketStatus.CLOSED.value:
        await call.answer(texts.TICKET_ALREADY_CLOSED, show_alert=True)
        await screen(call, app, await ticket_view_text(app, session, ticket), kb.ticket_view(ticket), callback_data.m)
        return
    await screen(call, app, texts.TICKET_CLOSE_CONFIRM.format(id=ticket.id), kb.close_confirm(ticket.id), callback_data.m)


@router.callback_query(kb.TkCB.filter(F.action == "close_ok"))
async def ticket_close(
    call: CallbackQuery, callback_data: kb.TkCB, bot: Bot, app: App, session: AsyncSession, user: User
) -> None:
    ticket = await _owned_ticket(session, callback_data.id, user)
    if ticket is None:
        await call.answer(texts.TICKET_NOT_FOUND, show_alert=True)
        return
    closed = await tickets.close_ticket(session, ticket.id, by_user=True, by=user.id)
    if closed is None:  # double click / closed by support meanwhile
        await call.answer(texts.TICKET_ALREADY_CLOSED, show_alert=True)
        ticket = await _owned_ticket(session, ticket.id, user)
        if ticket is not None:
            await render(call, app, await ticket_view_text(app, session, ticket), kb.ticket_view(ticket))
        return
    await session.commit()
    await render(call, app, texts.TICKET_CLOSED_BY_USER.format(id=closed.id), kb.after_user_message(closed.id))
    await tickets.notify_admins_user_closed(bot, app, session, closed)


class FeedbackForm(StatesGroup):
    text = State()


async def _show_feedback_home(event, app: App) -> None:
    text = "\n\n".join([
        rich_ui.heading("💡 پیشنهاد و انتقاد"),
        rich_ui.kv_table([
            ("💡 ثبت پیشنهاد", "ارسال ایده برای بهبود خدمات ربات"),
            ("📝 ثبت انتقاد", "گزارش مشکل یا نارضایتی از بخش‌ها"),
            ("🔎 پیگیری وضعیت", "مشاهده وضعیت تایید یا انجام‌شده‌ها"),
        ]),
        rich_ui.quote("یکی از گزینه‌های زیر را انتخاب کنید 👇"),
    ])
    await render(event, app, text, kb.feedback_home())


@router.callback_query(kb.FbCB.filter(F.action.in_({"home", "cancel"})))
async def fb_home(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await _show_feedback_home(call, app)


@router.callback_query(kb.FbCB.filter(F.action == "new"))
async def fb_new(call: CallbackQuery, callback_data: kb.FbCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    from app.services import feedback

    kind = callback_data.arg if callback_data.arg in feedback.KIND_LABELS else "suggestion"
    depts = await tickets.active_departments(app, session)
    await state.clear()
    await state.update_data(fb_kind=kind)
    title = feedback.KIND_LABELS[kind]
    await render(
        call,
        app,
        f"{title}\n\n📌 <b>مرحله ۱ از ۲:</b> دسته‌بندی محصول یا بخش مرتبط را انتخاب کنید (یا گزینه «سایر»):",
        kb.feedback_departments(depts),
    )


@router.callback_query(kb.FbCB.filter(F.action == "dept"))
async def fb_dept(call: CallbackQuery, callback_data: kb.FbCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    from app.services import feedback

    data = await state.get_data()
    kind = str(data.get("fb_kind") or "suggestion")
    depts = await tickets.active_departments(app, session)
    dept = next((d for d in depts if d.key == callback_data.arg), None)
    dept_key = dept.key if dept else callback_data.arg
    dept_label = dept.label if dept else tickets.department_label(dept_key)
    await state.set_state(FeedbackForm.text)
    await state.update_data(fb_kind=kind, fb_dept_key=dept_key, fb_dept_label=dept_label)
    await render(
        call,
        app,
        f"{feedback.KIND_LABELS.get(kind, '💡 پیشنهاد')} — <b>{esc(dept_label)}</b>\n\n"
        "✍️ <b>مرحله ۲ از ۲:</b> لطفاً متن پیشنهاد یا انتقاد خود را ارسال کنید:",
        Kb().cancel(kb.FbCB(action="cancel")).markup(),
    )


@router.message(FeedbackForm.text, F.text, NOT_COMMAND)
async def fb_submit(message: Message, bot: Bot, app: App, state: FSMContext, user: User) -> None:
    from app.services import feedback
    from app.services.notify import safe_send

    txt = (message.text or "").strip()
    if len(txt) < 3:
        await render(message, app, "❗️ لطفاً متن کامل‌تری (حداقل ۳ کاراکتر) ارسال کنید.", Kb().cancel(kb.FbCB(action="cancel")).markup())
        return
    data = await state.get_data()
    await state.clear()
    kind = str(data.get("fb_kind") or "suggestion")
    dept_key = str(data.get("fb_dept_key") or "general")
    dept_label = str(data.get("fb_dept_label") or "سایر 💬")
    item = await feedback.create_item(
        app,
        user_id=user.id,
        full_name=user.full_name or "کاربر",
        username=user.username,
        kind=kind,
        dept_key=dept_key,
        dept_label=dept_label,
        text=txt,
    )
    await render(
        message,
        app,
        f"✅ <b>{feedback.KIND_LABELS[item['kind']]} شما با موفقیت ثبت شد!</b>\n\n"
        f"• کد پیگیری: <code>{feedback.code(item)}</code>\n"
        f"• بخش مرتبط: <b>{esc(dept_label)}</b>\n"
        f"• وضعیت فعلی: <b>{feedback.STATUS_LABELS['pending']}</b>\n\n"
        "از بخش «🔎 پیگیری پیشنهاد و انتقاد» می‌توانید نتیجه و تغییر وضعیت را دنبال کنید.",
        kb.feedback_home(),
    )
    uname = f"@{user.username}" if user.username else f"<code>{user.id}</code>"
    admin_msg = (
        f"📬 <b>ثبت {feedback.KIND_LABELS[item['kind']]} جدید ({feedback.code(item)})</b>\n\n"
        f"👤 کاربر: <b>{esc(user.full_name or 'کاربر')}</b> ({uname})\n"
        f"📂 بخش: <b>{esc(dept_label)}</b>\n"
        f"📝 متن:\n<blockquote>{esc(txt[:1000])}</blockquote>"
    )
    admin_kb = kb.admin_feedback_view(int(item["id"]), back_status="pending")
    for aid in app.config.admin_ids:
        await safe_send(bot, aid, admin_msg, reply_markup=admin_kb)


@router.callback_query(kb.FbCB.filter(F.action == "track"))
async def fb_track(call: CallbackQuery, app: App, user: User) -> None:
    from app.services import feedback

    items = await feedback.list_items(app, user_id=user.id)
    if not items:
        await render(
            call,
            app,
            "🔎 <b>پیگیری پیشنهاد و انتقاد</b>\n\nشما هنوز هیچ پیشنهاد یا انتقادی ثبت نکرده‌اید.",
            kb.feedback_home(),
        )
        return
    rows = [
        [
            f"{feedback.code(it)} · {esc(fit(it.get('dept_label', ''), 18))}",
            feedback.STATUS_LABELS.get(str(it.get("status") or "pending"), "⏳ در انتظار بررسی"),
        ]
        for it in items[:10]
    ]
    text = "\n\n".join([
        rich_ui.heading("🔎 پیگیری پیشنهاد و انتقادهای شما"),
        rich_ui.grid_table(["📌 شناسه و بخش", "📊 وضعیت"], rows),
        rich_ui.quote("برای مشاهده جزئیات هر مورد روی آن بزنید 👇"),
    ])
    await render(call, app, text, kb.feedback_track_list(items, status_labels=feedback.STATUS_LABELS))


@router.callback_query(kb.FbCB.filter(F.action == "view"))
async def fb_view(call: CallbackQuery, callback_data: kb.FbCB, app: App, user: User) -> None:
    from datetime import datetime, timezone

    from app.services import feedback

    item = await feedback.get_item(app, callback_data.id)
    if item is None or int(item.get("user_id") or 0) != user.id:
        await call.answer("❗️ مورد یافت نشد.", show_alert=True)
        return
    st_txt = feedback.STATUS_LABELS.get(str(item.get("status") or "pending"), "⏳ در انتظار بررسی")
    dt = jdatetime_str(datetime.fromtimestamp(int(item.get("created_at") or 0), tz=timezone.utc), app.config.tz)
    text = (
        f"{feedback.KIND_LABELS.get(item.get('kind', 'suggestion'), '💡 پیشنهاد')} <b>{feedback.code(item)}</b>\n\n"
        f"• بخش مرتبط: <b>{esc(item.get('dept_label', ''))}</b>\n"
        f"• وضعیت فعلی: <b>{st_txt}</b>\n"
        f"• تاریخ ثبت: <code>{dt}</code>\n\n"
        f"📝 متن ارسالی:\n<blockquote>{esc(item.get('text', ''))}</blockquote>"
    )
    await render(call, app, text, Kb().back(kb.FbCB(action="track")).markup())


__all__ = ["router", "screen", "ticket_view_text"]
