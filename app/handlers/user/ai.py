"""AI support chat (OpenRouter): new chat, previous chats, escalation to a ticket.

Owner: feature E.

The chat itself is conversational: questions and answers stay visible as normal messages (answers are
NOT rendered as screens). Only the menus (home, previous chats, chat view) use render().
"""

from __future__ import annotations

import contextlib
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from aiogram.utils.chat_action import ChatActionSender
from sqlalchemy import exists, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import AiChat, AiMessage, User
from app.filters import IsPrivate
from app.keyboards import support as kb
from app.services import tickets
from app.services.ai import assistant
from app.services.ai.client import AIError
from app.states.support import AiStates
from app.texts import common
from app.texts import support as texts
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.markdown import strip_markdown
from app.utils.text import esc, fit

logger = logging.getLogger(__name__)

router = Router(name="user.ai")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

NOT_COMMAND = ~F.text.startswith("/")
CHATS_LIMIT = 10
VIEW_MESSAGES = 10
VIEW_ITEM_CHARS = 400
VIEW_BUDGET = 3200
TITLE_CHARS = 40


async def home_screen(app: App, session: AsyncSession, user: User, is_admin: bool) -> tuple[str, InlineKeyboardMarkup]:
    if not await assistant.is_available(app):
        return texts.AI_DISABLED, kb.ai_disabled()
    limit = await assistant.daily_limit(app)
    if is_admin or limit <= 0:
        quota = texts.AI_QUOTA_UNLIMITED
    else:
        used = await assistant.used_today(session, app, user.id)
        quota = texts.AI_QUOTA.format(left=max(0, limit - used), limit=limit)
    return texts.AI_HOME.format(quota=quota), kb.ai_home()


async def _strip_keyboard(bot: Bot, chat_id: int, message_id: int | None) -> None:
    if not message_id:
        return
    with contextlib.suppress(TelegramBadRequest):
        await bot.edit_message_reply_markup(chat_id=chat_id, message_id=message_id, reply_markup=None)


async def _owned_chat(session: AsyncSession, chat_id: int, user: User) -> AiChat | None:
    chat = await session.get(AiChat, chat_id, populate_existing=True)
    if chat is None or chat.user_id != user.id:
        return None
    return chat


async def _new_screen_from(call: CallbackQuery, app: App, text: str, markup: InlineKeyboardMarkup) -> None:
    """Keep the clicked conversation message (remove its buttons) and show `text` as a new screen."""
    if not isinstance(call.message, Message):
        await render(call, app, text, markup)
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()
    with contextlib.suppress(TelegramBadRequest):
        await call.message.edit_reply_markup(reply_markup=None)
    await render(call.message, app, text, markup)


# --------------------------------------------------------------------------------------------- home


@router.callback_query(kb.QCB.filter(F.action == "home"))
async def ai_home(call: CallbackQuery, app: App, session: AsyncSession, user: User, is_admin: bool, state: FSMContext) -> None:
    await state.clear()
    text, markup = await home_screen(app, session, user, is_admin)
    await render(call, app, text, markup)


@router.callback_query(kb.QCB.filter(F.action == "new"))
async def ai_new(call: CallbackQuery, app: App, session: AsyncSession, user: User, is_admin: bool, state: FSMContext) -> None:
    await state.clear()
    if not await assistant.is_available(app):
        await render(call, app, texts.AI_DISABLED, kb.ai_disabled())
        return
    # Reuse the user's latest empty chat instead of piling up empty rows.
    has_messages = exists().where(AiMessage.chat_id == AiChat.id)
    chat = (
        await session.execute(
            select(AiChat)
            .where(AiChat.user_id == user.id, ~has_messages, AiChat.ticket_id.is_(None))
            .order_by(AiChat.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if chat is None:
        chat = AiChat(user_id=user.id, title="")
        session.add(chat)
        await session.flush()
    await session.commit()
    await state.set_state(AiStates.chatting)
    await state.set_data({"ai_chat_id": chat.id})
    screen = await render(call, app, texts.AI_CHAT_START, kb.ai_prompt())
    await state.update_data(last_kb=screen.message_id)


@router.callback_query(kb.QCB.filter(F.action == "end"))
async def ai_end(
    call: CallbackQuery, callback_data: kb.QCB, app: App, session: AsyncSession, user: User, is_admin: bool, state: FSMContext
) -> None:
    await state.clear()
    text, markup = await home_screen(app, session, user, is_admin)
    if callback_data.id:  # clicked under an answer: keep the conversation visible
        await _new_screen_from(call, app, text, markup)
    else:  # clicked on the "write your question" prompt: just replace it
        await render(call, app, text, markup)


# --------------------------------------------------------------------------------------------- chatting


@router.message(AiStates.chatting, F.text, NOT_COMMAND)
async def ai_question(
    message: Message, bot: Bot, app: App, session: AsyncSession, user: User, is_admin: bool, state: FSMContext
) -> None:
    data = await state.get_data()
    chat = await _owned_chat(session, int(data.get("ai_chat_id") or 0), user)
    if chat is None:
        await state.clear()
        text, markup = await home_screen(app, session, user, is_admin)
        await render(message, app, text, markup)
        return
    if not await assistant.is_available(app):
        await state.clear()
        await render(message, app, texts.AI_DISABLED, kb.ai_disabled())
        return
    question = (message.text or "").strip()
    if not question:
        return
    if len(question) > assistant.MAX_QUESTION_CHARS:
        await message.reply(texts.AI_TOO_LONG.format(max=assistant.MAX_QUESTION_CHARS))
        return
    if not await assistant.acquire_busy(app, user.id):
        await message.reply(texts.AI_BUSY)
        return
    try:
        await _answer(message, bot, app, session, user, is_admin, state, chat, question, data.get("last_kb"))
    finally:
        await assistant.release_busy(app, user.id)


async def _answer(
    message: Message,
    bot: Bot,
    app: App,
    session: AsyncSession,
    user: User,
    is_admin: bool,
    state: FSMContext,
    chat: AiChat,
    question: str,
    last_kb: int | None,
) -> None:
    if not await assistant.consume_quota(session, app, user.id, unlimited=is_admin):
        await session.commit()
        limit = await assistant.daily_limit(app)
        await message.answer(texts.AI_LIMIT_REACHED.format(limit=limit), reply_markup=kb.ai_limit_reached())
        return
    chat_id = chat.id
    history = assistant.history_messages(await assistant.chat_messages(session, chat_id, assistant.HISTORY_MESSAGES))
    session.add(AiMessage(chat_id=chat_id, role="user", content=question))
    values: dict = {"updated_at": func.now()}
    if not chat.title:
        values["title"] = fit(" ".join(question.split()), TITLE_CHARS)
    await session.execute(
        update(AiChat).where(AiChat.id == chat_id).values(**values).execution_options(synchronize_session=False)
    )
    await session.commit()  # quota + question are saved before the slow AI call
    await _strip_keyboard(bot, message.chat.id, last_kb)

    async def escalate(subject: str, priority: str, summary: str) -> assistant.EscalationResult:
        return await assistant.escalate_chat(
            bot, app, session, user, chat_id, subject=subject, priority=priority, summary=summary
        )

    try:
        async with ChatActionSender.typing(bot=bot, chat_id=message.chat.id):
            reply = await assistant.answer(
                app,
                bot,
                history=history,
                question=question,
                customer_name=user.full_name or str(user.id),
                customer_id=user.id,
                escalate=escalate,
            )
    except Exception as exc:  # AIError (API down, quota, timeout) or anything unexpected
        if isinstance(exc, AIError):
            logger.warning("AI answer failed for user %s: %s", user.id, exc)
        else:
            logger.exception("AI answer crashed for user %s", user.id)
        await session.rollback()
        await assistant.refund_quota(session, app, user.id)
        await session.commit()
        sent = await message.answer(texts.AI_ERROR, reply_markup=kb.ai_answer(chat_id))
        await state.update_data(last_kb=sent.message_id)
        return
    session.add(AiMessage(chat_id=chat_id, role="assistant", content=reply.text))
    await session.commit()
    last_id = await assistant.send_answer(bot, message.chat.id, reply.text, kb.ai_answer(chat_id))
    if await state.get_state() == AiStates.chatting.state:
        await state.update_data(last_kb=last_id)


@router.message(AiStates.chatting, ~F.text)
async def ai_not_text(message: Message) -> None:
    await message.reply(texts.AI_TEXT_ONLY)


# --------------------------------------------------------------------------------------------- escalation


@router.callback_query(kb.QCB.filter(F.action == "esc"))
async def ai_escalate(
    call: CallbackQuery, callback_data: kb.QCB, bot: Bot, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    chat = await _owned_chat(session, callback_data.id, user)
    if chat is None:
        await call.answer(texts.AI_CHAT_NOT_FOUND, show_alert=True)
        return
    has_messages = (
        await session.execute(select(AiMessage.id).where(AiMessage.chat_id == chat.id).limit(1))
    ).scalar_one_or_none()
    if has_messages is None:
        await call.answer(texts.AI_ESCALATE_EMPTY, show_alert=True)
        return
    result = await assistant.escalate_chat(bot, app, session, user, chat.id)
    if result.ticket_id is None:
        if result.error == "limit":
            with contextlib.suppress(TelegramBadRequest):
                await call.answer()
            await bot.send_message(
                call.from_user.id,
                texts.TICKET_LIMIT.format(count=len(result.open_ids), max=tickets.MAX_OPEN_TICKETS),
                reply_markup=kb.limit_reached(),
            )
        else:
            await call.answer(common.ERROR, show_alert=True)
        return
    await state.clear()
    template = texts.AI_ALREADY_ESCALATED if result.existing else texts.AI_ESCALATED
    await _new_screen_from(call, app, template.format(id=result.ticket_id), kb.ai_after_escalation(result.ticket_id))


# --------------------------------------------------------------------------------------------- previous chats


@router.callback_query(kb.QCB.filter(F.action == "chats"))
async def ai_chats(call: CallbackQuery, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    await state.clear()
    has_messages = exists().where(AiMessage.chat_id == AiChat.id)
    rows = (
        await session.execute(
            select(AiChat)
            .where(AiChat.user_id == user.id, has_messages)
            .order_by(AiChat.updated_at.desc(), AiChat.id.desc())
            .limit(CHATS_LIMIT)
        )
    ).scalars().all()
    await render(call, app, texts.AI_CHATS if rows else texts.AI_CHATS_EMPTY, kb.ai_chats(rows))


def chat_view_text(app: App, chat: AiChat, rows: list[AiMessage]) -> str:
    items = []
    for row in rows:
        role = texts.AI_ROLE_USER if row.role == "user" else texts.AI_ROLE_ASSISTANT
        body = esc(fit(strip_markdown(row.content), VIEW_ITEM_CHARS)) or texts.EMPTY_MESSAGE
        items.append(f"<b>{role}</b> • <i>{jdatetime_str(row.created_at, app.config.tz)}</i>\n{body}\n")
    while len(items) > 1 and sum(len(i) for i in items) > VIEW_BUDGET:
        items.pop(0)
    return texts.AI_CHAT_VIEW.format(
        title=esc(chat.title or texts.AI_UNTITLED),
        date=jdatetime_str(chat.created_at, app.config.tz),
        ticket=texts.AI_CHAT_VIEW_TICKET.format(id=chat.ticket_id) if chat.ticket_id else "",
        transcript="\n".join(items).rstrip() or texts.NO_MESSAGES,
    )


@router.callback_query(kb.QCB.filter(F.action == "view"))
async def ai_chat_view(
    call: CallbackQuery, callback_data: kb.QCB, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    chat = await _owned_chat(session, callback_data.id, user)
    if chat is None:
        await call.answer(texts.AI_CHAT_NOT_FOUND, show_alert=True)
        return
    await state.clear()
    rows = await assistant.chat_messages(session, chat.id, VIEW_MESSAGES)
    can_continue = await assistant.is_available(app)
    await render(call, app, chat_view_text(app, chat, rows), kb.ai_chat_view(chat, can_continue))


@router.callback_query(kb.QCB.filter(F.action == "resume"))
async def ai_resume(
    call: CallbackQuery, callback_data: kb.QCB, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    chat = await _owned_chat(session, callback_data.id, user)
    if chat is None:
        await call.answer(texts.AI_CHAT_NOT_FOUND, show_alert=True)
        return
    if not await assistant.is_available(app):
        await render(call, app, texts.AI_DISABLED, kb.ai_disabled())
        return
    await state.set_state(AiStates.chatting)
    await state.set_data({"ai_chat_id": chat.id})
    screen = await render(
        call, app, texts.AI_CHAT_RESUME.format(title=esc(chat.title or texts.AI_UNTITLED)), kb.ai_prompt()
    )
    await state.update_data(last_kb=screen.message_id)


__all__ = ["home_screen", "router"]
