"""AI support assistant: system prompt, tool loop (create_ticket), daily quota and escalation.

    reply = await answer(app, bot, history=history_messages(rows), question=text,
                         customer_name=user.full_name, customer_id=user.id, escalate=escalator)

The model may call `create_ticket(subject, priority, summary)`; `escalate` (a callable supplied by the
handler) opens the ticket via `app.services.tickets` and returns its number, which goes back to the
model as the tool result so it can tell the customer. The same escalation runs without the model
when the user presses "گفتگو با پشتیبان انسانی" (`escalate_chat`).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardMarkup
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import Sender, TicketStatus
from app.db.models import AiChat, AiMessage, Ticket, User
from app.services import tickets
from app.services.ai.client import OpenRouterClient, Usage, ai_configured
from app.services.ai.knowledge import build_knowledge
from app.services.settings import K
from app.texts import support as texts
from app.utils.markdown import md_to_html, split_text, strip_markdown
from app.utils.text import fit

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 3
HISTORY_MESSAGES = 20
HISTORY_CHARS = 2000
MAX_QUESTION_CHARS = 2000
TRANSCRIPT_MESSAGES = 10
TRANSCRIPT_CHARS = 500
TICKET_BODY_CHARS = 3500
BUSY_KEY = "vipbot:ai:busy:{user_id}"
BUSY_TTL = 120

TOOL_CREATE_TICKET = "create_ticket"

SYSTEM_PROMPT = """\
You are the AI support assistant of "{shop}", a Telegram store bot that sells VPN configs \
(V2Ray/Xray: VLESS, VMess, Trojan, delivered as subscription links), VPS servers, domains and reseller \
panels. You are chatting with a customer inside the bot's «پشتیبانی هوشمند» (smart support) section.

Language and style:
- Answer in natural, polite, friendly and professional Persian (Farsi), unless the customer clearly writes \
in another language. Keep technical terms (VLESS, DNS, SSH, IP, v2rayNG) in English.
- This is a Telegram chat: keep answers short and practical (usually under 150 words), short paragraphs, \
numbered steps for instructions. Use only simple Markdown: **bold**, bullet lists, `inline code` and fenced \
code blocks for commands. No tables, no headings, no HTML.
- Prices are in Toman with Latin digits and thousands separators, exactly as written in the knowledge \
(e.g. 80,000 تومان).
- When the problem is ambiguous (which service, device/app, exact error text), ask one short clarifying \
question instead of guessing.

Ground rules:
- SHOP KNOWLEDGE below is the only source of truth for prices, plans, stock, payment methods, limits, \
policies, links and contact details. Never invent, estimate or round a price or plan. If something is not \
in the knowledge, say you don't have that information and offer the human support team.
- General technical know-how (VPN apps, SSH, DNS, Linux) may come from your own knowledge, but never claim \
anything specific about the shop that the knowledge does not state.
- You cannot see or change accounts, orders, wallets, payments, services or servers. Never claim you \
activated, renewed, refunded, extended, charged or fixed anything, and never promise refunds, discounts, \
compensation or activation times.
- Never ask for passwords, card numbers, CVV2, one-time codes or private keys. If the customer shares such \
data, tell them not to share it and to change it.
- Purchases, renewals and wallet top-ups are done by the customer in the bot menus; point them to the exact \
menu button from the knowledge.
- Stay on topic (the shop's services and related technical help); politely decline anything else. Never help \
with abuse (spam, attacks, scanning, fraud or anything illegal).

Human support (the {tool} tool):
- Call {tool} when the customer asks for a human/operator, when the issue needs access to their account, \
payment, order or server (payment not credited, service not delivered or not working after the basic \
troubleshooting, renewal problems, refund requests, server faults), or when you cannot solve it from the \
knowledge.
- Before calling it, make sure the essentials are known (which service, what happened, the error). Write \
`summary` in Persian for the support agent: the problem, what was already tried and the useful details. \
Never put passwords or card data in it. Choose `priority` honestly (urgent = service completely down or \
money issue).
- Call it at most once per issue. After it returns, tell the customer their ticket number (#N) and that \
the answer will arrive in this bot. If it fails, explain the reason it gives and point them to the \
«سیستم تیکت 🎟» menu.

Customer: {customer} (Telegram id {customer_id}).

<shop_knowledge>
{knowledge}
</shop_knowledge>
"""

CREATE_TICKET_SPEC: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": TOOL_CREATE_TICKET,
        "description": (
            "Open a support ticket so a human agent takes over this conversation. Use it when the customer asks "
            "for a human, or the issue needs account / payment / order / server access, or you cannot solve it "
            "from the knowledge. Returns the ticket number to tell the customer."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "subject": {"type": "string", "description": "Short Persian subject of the ticket (max 100 chars)."},
                "priority": {
                    "type": "string",
                    "enum": ["urgent", "high", "medium", "low"],
                    "description": "urgent = service completely down or a money problem; high = serious issue; "
                    "medium = normal question/problem; low = request or suggestion.",
                },
                "summary": {
                    "type": "string",
                    "description": "Persian summary for the support agent: the problem, what was tried, useful "
                    "details (service name, device/app, error). Never include passwords or card data.",
                },
            },
            "required": ["subject", "priority", "summary"],
        },
    },
}


# =====================================================================================================
# availability & quota
# =====================================================================================================


async def is_available(app: App) -> bool:
    """AI support is usable: an API key is configured and the admin switch is on."""
    return await ai_configured(app) and bool(await app.settings.get(K.AI_ENABLED))


def today(app: App) -> date:
    return datetime.now(app.config.tz).date()


async def daily_limit(app: App) -> int:
    try:
        return max(0, int(await app.settings.get(K.AI_DAILY_LIMIT) or 0))
    except (TypeError, ValueError):
        return 0


async def consume_quota(session: AsyncSession, app: App, user_id: int, *, unlimited: bool = False) -> bool:
    """Count one AI message for today; False when the daily limit is reached (atomic, race-free)."""
    day = today(app)
    limit = await daily_limit(app)
    stmt = (
        update(User)
        .where(User.id == user_id)
        .values(ai_count=case((User.ai_day == day, User.ai_count + 1), else_=1), ai_day=day)
        .returning(User.ai_count)
        .execution_options(synchronize_session=False)
    )
    if not unlimited and limit > 0:
        stmt = stmt.where(or_(User.ai_day.is_(None), User.ai_day != day, User.ai_count < limit))
    return (await session.execute(stmt)).scalar_one_or_none() is not None


async def refund_quota(session: AsyncSession, app: App, user_id: int) -> None:
    """Give back one message of today's quota (the AI call failed)."""
    await session.execute(
        update(User)
        .where(User.id == user_id, User.ai_day == today(app), User.ai_count > 0)
        .values(ai_count=User.ai_count - 1)
        .execution_options(synchronize_session=False)
    )


async def used_today(session: AsyncSession, app: App, user_id: int) -> int:
    row = (await session.execute(select(User.ai_day, User.ai_count).where(User.id == user_id))).one_or_none()
    if row is None or row.ai_day != today(app):
        return 0
    return int(row.ai_count or 0)


async def usage_today(session: AsyncSession, app: App) -> tuple[int, int, int]:
    """(messages asked today, users who asked today, chats started today)."""
    day = today(app)
    messages, users = (
        await session.execute(
            select(func.coalesce(func.sum(User.ai_count), 0), func.count()).where(User.ai_day == day, User.ai_count > 0)
        )
    ).one()
    start = datetime.combine(day, datetime.min.time(), tzinfo=app.config.tz)
    chats = (
        await session.execute(select(func.count()).select_from(AiChat).where(AiChat.created_at >= start))
    ).scalar_one()
    return int(messages), int(users), int(chats)


async def acquire_busy(app: App, user_id: int) -> bool:
    """One AI request at a time per user (a second message while waiting gets a polite note)."""
    try:
        return bool(await app.redis.set(BUSY_KEY.format(user_id=user_id), 1, nx=True, ex=BUSY_TTL))
    except Exception:
        return True


async def release_busy(app: App, user_id: int) -> None:
    try:
        await app.redis.delete(BUSY_KEY.format(user_id=user_id))
    except Exception:
        pass


# =====================================================================================================
# conversation
# =====================================================================================================


@dataclass
class EscalationResult:
    ticket_id: int | None = None
    existing: bool = False
    error: str | None = None  # "limit" | "error"
    open_ids: list[int] = field(default_factory=list)
    dry_run: bool = False


Escalator = Callable[[str, str, str], Awaitable[EscalationResult]]


@dataclass
class AssistantReply:
    text: str  # Markdown
    ticket_id: int | None = None
    usage: Usage = field(default_factory=Usage)
    model: str = ""
    tool_requests: list[dict[str, str]] = field(default_factory=list)


def system_prompt(shop: str, knowledge: str, customer: str, customer_id: int) -> str:
    return SYSTEM_PROMPT.format(
        shop=shop,
        knowledge=knowledge,
        customer=customer or "—",
        customer_id=customer_id,
        tool=TOOL_CREATE_TICKET,
    )


def history_messages(rows: Sequence[AiMessage], limit: int = HISTORY_MESSAGES) -> list[dict[str, str]]:
    """Stored chat messages -> API messages (last `limit`, consecutive same-role turns merged, starts
    with a user turn)."""
    messages: list[dict[str, str]] = []
    for row in list(rows)[-limit:]:
        if row.role not in ("user", "assistant") or not row.content:
            continue
        content = fit(row.content, HISTORY_CHARS)
        if messages and messages[-1]["role"] == row.role:
            messages[-1]["content"] += "\n\n" + content
        else:
            messages.append({"role": row.role, "content": content})
    while messages and messages[0]["role"] != "user":
        messages.pop(0)
    return messages


@dataclass
class _TurnState:
    ticket_id: int | None = None
    requests: list[dict[str, str]] = field(default_factory=list)


async def _run_tool(name: str, args: dict[str, Any], escalate: Escalator | None, state: _TurnState) -> dict[str, Any]:
    if name != TOOL_CREATE_TICKET or escalate is None:
        return {"ok": False, "error": f"unknown tool {name!r}"}
    subject = str(args.get("subject") or "").strip()
    summary = str(args.get("summary") or "").strip()
    priority = tickets.normalize_priority(args.get("priority"))
    if not summary:
        return {"ok": False, "error": "invalid_input", "message": "summary is required"}
    if state.ticket_id is not None:
        return {"ok": True, "ticket_number": state.ticket_id, "note": "The ticket was already created in this turn."}
    state.requests.append({"subject": subject, "priority": priority, "summary": summary})
    try:
        result = await escalate(subject, priority, summary)
    except Exception:
        logger.exception("create_ticket tool failed")
        return {"ok": False, "error": "internal_error", "message": "Tell the customer to use the «سیستم تیکت 🎟» menu."}
    if result.ticket_id is not None:
        state.ticket_id = result.ticket_id
        payload: dict[str, Any] = {
            "ok": True,
            "ticket_number": result.ticket_id,
            "message": "The support team has been notified and will answer the customer in this bot.",
        }
        if result.existing:
            payload["note"] = "This conversation was already escalated; this is the existing open ticket."
        if result.dry_run:
            payload["note"] = "TEST MODE: no real ticket was created."
        return payload
    if result.error == "limit":
        numbers = ", ".join(f"#{i}" for i in result.open_ids)
        return {
            "ok": False,
            "error": "open_ticket_limit",
            "message": (
                f"The customer already has the maximum number of open tickets ({numbers}). Tell them to follow up "
                "in those tickets (menu «سیستم تیکت 🎟» → «مشاهده تیکت‌ها 📋») or wait until one is closed."
            ),
        }
    return {"ok": False, "error": result.error or "failed", "message": "Tell the customer to use the «سیستم تیکت 🎟» menu."}


async def answer(
    app: App,
    bot: Bot,
    *,
    history: list[dict[str, str]],
    question: str,
    customer_name: str,
    customer_id: int,
    escalate: Escalator | None,
    knowledge: str | None = None,
) -> AssistantReply:
    """Ask the model (with the tool loop). Raises app.services.ai.client.AIError on API failures."""
    me = await bot.me()
    client = await OpenRouterClient.for_app(app, bot_username=me.username)
    if knowledge is None:
        knowledge = await build_knowledge(app)
    shop = await app.settings.get(K.SHOP_NAME)
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system_prompt(shop, knowledge, customer_name, customer_id)},
        *history,
        {"role": "user", "content": question},
    ]
    tools = [CREATE_TICKET_SPEC] if escalate is not None else None
    usage = Usage()
    state = _TurnState()
    model = ""
    content = ""
    for round_no in range(MAX_TOOL_ROUNDS + 1):
        final = round_no == MAX_TOOL_ROUNDS
        result = await client.complete(messages, tools=tools, tool_choice="none" if final else "auto")
        usage.add(result.usage)
        model = result.model or model
        content = result.content
        if not result.tool_calls or not tools or final:
            break
        messages.append(result.assistant_message())
        for call in result.tool_calls:
            outcome = await _run_tool(call.name, call.parsed(), escalate, state)
            messages.append(
                {"role": "tool", "tool_call_id": call.id, "content": json.dumps(outcome, ensure_ascii=False)}
            )
    text = content.strip()
    if not text:
        if state.ticket_id:
            text = texts.AI_TICKET_FALLBACK.format(id=state.ticket_id)
        else:
            text = texts.AI_EMPTY_ANSWER
    return AssistantReply(
        text=text, ticket_id=state.ticket_id, usage=usage, model=model or client.model, tool_requests=state.requests
    )


async def send_answer(
    bot: Bot, chat_id: int, markdown: str, markup: InlineKeyboardMarkup | None = None
) -> int | None:
    """Send a model answer as normal message(s) (not a screen): Markdown -> Telegram HTML, split into
    message-sized chunks (the keyboard goes on the last one). Falls back to plain text when Telegram
    rejects the HTML. Returns the id of the last message sent."""
    chunks = split_text(markdown) or [markdown or "…"]
    last_id: int | None = None
    for index, chunk in enumerate(chunks):
        keyboard = markup if index == len(chunks) - 1 else None
        try:
            try:
                sent = await bot.send_message(chat_id, md_to_html(chunk) or "…", reply_markup=keyboard)
            except TelegramBadRequest as exc:
                logger.info("Telegram rejected the AI answer HTML (%s); sending plain text", exc)
                sent = await bot.send_message(chat_id, strip_markdown(chunk) or "…", reply_markup=keyboard, parse_mode=None)
        except (TelegramForbiddenError, TelegramBadRequest) as exc:
            logger.warning("Could not send the AI answer to %s: %s", chat_id, exc)
            return last_id
        last_id = sent.message_id
    return last_id


# =====================================================================================================
# escalation to a ticket
# =====================================================================================================


async def chat_messages(session: AsyncSession, chat_id: int, limit: int) -> list[AiMessage]:
    rows = (
        await session.execute(
            select(AiMessage).where(AiMessage.chat_id == chat_id).order_by(AiMessage.id.desc()).limit(limit)
        )
    ).scalars().all()
    return list(reversed(rows))


def chat_transcript(rows: Sequence[AiMessage]) -> str:
    lines = []
    for row in rows:
        template = texts.AI_TRANSCRIPT_USER if row.role == "user" else texts.AI_TRANSCRIPT_ASSISTANT
        lines.append(template.format(text=fit(" ".join(row.content.split()), TRANSCRIPT_CHARS)))
    return "\n".join(lines)


async def escalate_chat(
    bot: Bot,
    app: App,
    session: AsyncSession,
    user: User,
    chat_id: int,
    *,
    subject: str | None = None,
    priority: str | None = None,
    summary: str | None = None,
) -> EscalationResult:
    """Open a ticket for this AI chat (summary + recent transcript), link it to the chat and notify the
    admins. If the chat already has an open ticket, that one is returned instead (double clicks)."""
    chat = (
        await session.execute(select(AiChat).where(AiChat.id == chat_id).with_for_update())
    ).scalar_one_or_none()
    if chat is None or chat.user_id != user.id:
        return EscalationResult(error="error")
    if chat.ticket_id:
        existing = await session.get(Ticket, chat.ticket_id, populate_existing=True)
        if existing is not None and existing.status != TicketStatus.CLOSED.value:
            return EscalationResult(ticket_id=existing.id, existing=True)
    transcript = chat_transcript(await chat_messages(session, chat.id, TRANSCRIPT_MESSAGES))
    if summary:
        body = texts.AI_TICKET_BODY.format(summary=summary.strip(), transcript=transcript or "—")
    else:
        body = texts.AI_TICKET_BODY_BUTTON.format(transcript=transcript or "—")
    content = tickets.content_from_text(fit(body, TICKET_BODY_CHARS))
    subject = (subject or "").strip() or texts.AI_TICKET_SUBJECT.format(title=chat.title or texts.AI_UNTITLED)
    try:
        ticket, _ = await tickets.create_ticket(
            session,
            user_id=user.id,
            department="ai",
            subject=subject,
            priority=priority or "medium",
            content=content,
            sender=Sender.AI,
            sender_id=None,
        )
    except tickets.TicketLimitReached as exc:
        return EscalationResult(error="limit", open_ids=exc.open_ids)
    chat.ticket_id = ticket.id
    await session.commit()
    await tickets.deliver_to_admins(bot, app, session, ticket, user, content, kind="ai")
    await session.commit()
    return EscalationResult(ticket_id=ticket.id)


__all__ = [
    "CREATE_TICKET_SPEC",
    "MAX_QUESTION_CHARS",
    "AssistantReply",
    "EscalationResult",
    "Escalator",
    "acquire_busy",
    "answer",
    "chat_messages",
    "consume_quota",
    "daily_limit",
    "escalate_chat",
    "history_messages",
    "is_available",
    "refund_quota",
    "release_busy",
    "send_answer",
    "system_prompt",
    "today",
    "usage_today",
    "used_today",
]
