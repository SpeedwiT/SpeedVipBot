"""AI admin (section='ai'): enable/disable, daily limit, extra knowledge prompt, model info.

Owner: feature E.

Status (key configured, model, switch, today's usage), toggle `K.AI_ENABLED`, daily limit form, extra
knowledge form (show current / replace / clear), a test form (question -> answer + token usage; no
ticket is created and no quota is used) and a preview of the generated knowledge base.
"""

from __future__ import annotations

import contextlib
import logging
import time

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from aiogram.utils.chat_action import ChatActionSender
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.filters import IsAdmin
from app.keyboards import support as kb
from app.keyboards.common import AdminCB
from app.services.ai import assistant, knowledge
from app.services.ai.client import AIError, AIHTTPError, OpenRouterClient, ai_settings
from app.services.settings import K
from app.states.support import AdminAiForm
from app.texts import common
from app.texts import support as texts
from app.ui.screen import render
from app.utils.text import esc, fit, mask, num, parse_int

logger = logging.getLogger(__name__)

router = Router(name="admin.ai")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
LIMIT_MAX = 1000
EXTRA_MAX = 4000
EXTRA_PREVIEW = 1500
KB_PREVIEW = 3000


async def home_text(app: App, session: AsyncSession) -> str:
    enabled = bool(await app.settings.get(K.AI_ENABLED))
    ai = await ai_settings(app)
    has_key = bool(ai.api_key)
    if enabled and has_key:
        status = texts.ADMIN_AI_ON
    elif enabled:
        status = texts.ADMIN_AI_ON_NO_KEY
    else:
        status = texts.ADMIN_AI_OFF
    limit = await assistant.daily_limit(app)
    used, users, chats = await assistant.usage_today(session, app)
    extra = (await app.settings.get(K.AI_EXTRA_PROMPT) or "").strip()
    return texts.ADMIN_AI_HOME.format(
        key=(
            texts.ADMIN_AI_KEY_SET.format(masked=esc(mask(ai.api_key, 4)))
            + (texts.ADMIN_AI_KEY_FROM_ENV if ai.key_source == "env" else "")
            if has_key
            else texts.ADMIN_AI_KEY_MISSING
        ),
        model=esc(ai.model),
        base_url=esc(ai.base_url),
        status=status,
        limit=texts.ADMIN_AI_LIMIT_VALUE.format(value=num(limit)) if limit else texts.ADMIN_AI_UNLIMITED,
        used=num(used),
        users=num(users),
        chats=num(chats),
        extra=texts.ADMIN_AI_EXTRA_LEN.format(length=num(len(extra))) if extra else texts.ADMIN_AI_EXTRA_EMPTY,
    )


async def show_home(event: Message | CallbackQuery, app: App, session: AsyncSession, notice: str = "") -> None:
    enabled = bool(await app.settings.get(K.AI_ENABLED))
    await render(event, app, notice + await home_text(app, session), kb.admin_ai_home(enabled))


@router.callback_query(AdminCB.filter(F.section == "ai"))
@router.callback_query(kb.AtaCB.filter(F.action == "home"))
async def ai_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_home(call, app, session)


@router.callback_query(kb.AtaCB.filter(F.action == "test_end"))
async def ai_test_end(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    """Under a test result: keep the answer visible (remove its button) and show the AI home as a new screen."""
    await state.clear()
    if not isinstance(call.message, Message):
        await show_home(call, app, session)
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()
    with contextlib.suppress(TelegramBadRequest):
        await call.message.edit_reply_markup(reply_markup=None)
    await show_home(call.message, app, session)


@router.callback_query(kb.AtaCB.filter(F.action == "toggle"))
async def ai_toggle(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    enabled = not bool(await app.settings.get(K.AI_ENABLED))
    await app.settings.set(K.AI_ENABLED, enabled)
    notice = texts.ADMIN_AI_TOGGLED_ON if enabled else texts.ADMIN_AI_TOGGLED_OFF
    await show_home(call, app, session, notice + "\n\n")


# --------------------------------------------------------------------------------------------- API settings

SETTING_KEYS = {"api_key": K.AI_API_KEY, "model": K.AI_MODEL, "base_url": K.AI_BASE_URL}
MODEL_MAX = 120


async def _setting_ask(app: App, field: str) -> tuple[str, bool]:
    ai = await ai_settings(app)
    stored = bool(str(await app.settings.get(SETTING_KEYS[field]) or "").strip())
    if field == "api_key":
        current = f"<code>{esc(mask(ai.api_key, 4))}</code>" if ai.api_key else texts.ADMIN_AI_EXTRA_EMPTY
        return texts.ADMIN_AI_KEY_ASK.format(current=current), stored
    if field == "model":
        return texts.ADMIN_AI_MODEL_ASK.format(current=esc(ai.model)), stored
    return texts.ADMIN_AI_BASE_URL_ASK.format(current=esc(ai.base_url)), stored


@router.callback_query(kb.AtaCB.filter(F.action.in_(set(SETTING_KEYS))))
async def ai_setting_start(call: CallbackQuery, app: App, state: FSMContext, callback_data: kb.AtaCB) -> None:
    field = callback_data.action
    await state.set_state(getattr(AdminAiForm, field))
    await state.update_data(ai_field=field)
    text, stored = await _setting_ask(app, field)
    await render(call, app, text, kb.admin_ai_setting(stored))


@router.callback_query(kb.AtaCB.filter(F.action == "setting_reset"))
async def ai_setting_reset(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    field = (await state.get_data()).get("ai_field")
    await state.clear()
    if field in SETTING_KEYS:
        await app.settings.set(SETTING_KEYS[field], "")
    await show_home(call, app, session, texts.ADMIN_AI_SETTING_RESET_DONE)


async def _delete(message: Message) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await message.delete()


@router.message(AdminAiForm.api_key, NOT_COMMAND)
async def ai_key_save(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    value = (message.text or "").strip()
    await _delete(message)  # never leave the key in the chat
    text, stored = await _setting_ask(app, "api_key")
    if not value or len(value) > 300 or any(ch.isspace() for ch in value):
        await render(message, app, texts.ADMIN_AI_KEY_INVALID + "\n\n" + text, kb.admin_ai_setting(stored))
        return
    ai = await ai_settings(app)
    client = OpenRouterClient(app.http, api_key=value, base_url=ai.base_url, model=ai.model)
    notice = texts.ADMIN_AI_KEY_SAVED
    try:
        await client.check_key()
    except AIHTTPError as exc:
        if exc.status in (401, 403):
            error = texts.ADMIN_AI_KEY_REJECTED.format(code=exc.status, message=esc(fit(exc.message, 200)))
            await render(message, app, error + "\n\n" + text, kb.admin_ai_setting(stored))
            return
        notice = texts.ADMIN_AI_KEY_SAVED_UNCHECKED.format(error=esc(f"HTTP {exc.status}"))
    except AIError as exc:
        notice = texts.ADMIN_AI_KEY_SAVED_UNCHECKED.format(error=esc(fit(str(exc), 120)))
    await app.settings.set(K.AI_API_KEY, value)
    await state.clear()
    await show_home(message, app, session, notice)


@router.message(AdminAiForm.model, NOT_COMMAND)
async def ai_model_save(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    value = (message.text or "").strip()
    if not value or len(value) > MODEL_MAX or any(ch.isspace() for ch in value):
        text, stored = await _setting_ask(app, "model")
        await render(message, app, texts.ADMIN_AI_MODEL_INVALID + "\n\n" + text, kb.admin_ai_setting(stored))
        return
    await app.settings.set(K.AI_MODEL, value)
    await state.clear()
    await show_home(message, app, session, texts.ADMIN_AI_MODEL_SAVED)


@router.message(AdminAiForm.base_url, NOT_COMMAND)
async def ai_base_url_save(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    from urllib.parse import urlsplit

    value = (message.text or "").strip().rstrip("/")
    try:
        parts = urlsplit(value)
        valid = parts.scheme == "https" and bool(parts.hostname) and len(value) <= 256 and " " not in value
    except ValueError:
        valid = False
    if not valid:
        text, stored = await _setting_ask(app, "base_url")
        await render(message, app, texts.ADMIN_AI_BASE_URL_INVALID + "\n\n" + text, kb.admin_ai_setting(stored))
        return
    await app.settings.set(K.AI_BASE_URL, value)
    await state.clear()
    await show_home(message, app, session, texts.ADMIN_AI_BASE_URL_SAVED)


# --------------------------------------------------------------------------------------------- daily limit


def _limit_ask(current: int) -> str:
    value = texts.ADMIN_AI_LIMIT_VALUE.format(value=num(current)) if current else texts.ADMIN_AI_UNLIMITED
    return texts.ADMIN_AI_LIMIT_ASK.format(current=value, max=num(LIMIT_MAX))


@router.callback_query(kb.AtaCB.filter(F.action == "limit"))
async def ai_limit_start(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(AdminAiForm.limit)
    await render(call, app, _limit_ask(await assistant.daily_limit(app)), kb.form_cancel(kb.AtaCB(action="home")))


@router.message(AdminAiForm.limit, NOT_COMMAND)
async def ai_limit_save(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    value = parse_int(message.text)
    if value is None or not 0 <= value <= LIMIT_MAX:
        error = texts.ADMIN_AI_LIMIT_INVALID.format(max=num(LIMIT_MAX))
        await render(
            message,
            app,
            error + "\n\n" + _limit_ask(await assistant.daily_limit(app)),
            kb.form_cancel(kb.AtaCB(action="home")),
        )
        return
    await app.settings.set(K.AI_DAILY_LIMIT, value)
    await state.clear()
    shown = texts.ADMIN_AI_LIMIT_VALUE.format(value=num(value)) if value else texts.ADMIN_AI_UNLIMITED
    await show_home(message, app, session, texts.ADMIN_AI_LIMIT_SAVED.format(value=shown))


# --------------------------------------------------------------------------------------------- extra knowledge


async def _extra_ask(app: App) -> tuple[str, bool]:
    extra = (await app.settings.get(K.AI_EXTRA_PROMPT) or "").strip()
    current = f"<blockquote>{esc(fit(extra, EXTRA_PREVIEW))}</blockquote>" if extra else texts.ADMIN_AI_EXTRA_NONE
    return texts.ADMIN_AI_EXTRA_ASK.format(max=num(EXTRA_MAX), current=current), bool(extra)


@router.callback_query(kb.AtaCB.filter(F.action == "extra"))
async def ai_extra_start(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(AdminAiForm.extra)
    text, has_extra = await _extra_ask(app)
    await render(call, app, text, kb.admin_ai_extra(has_extra))


@router.message(AdminAiForm.extra, NOT_COMMAND)
async def ai_extra_save(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    text, has_extra = await _extra_ask(app)
    if message.text is None or not message.text.strip():
        await render(message, app, common.SEND_TEXT + "\n\n" + text, kb.admin_ai_extra(has_extra))
        return
    value = message.text.strip()
    if len(value) > EXTRA_MAX:
        error = texts.ADMIN_AI_EXTRA_TOO_LONG.format(max=num(EXTRA_MAX), length=num(len(value)))
        await render(message, app, error + "\n\n" + text, kb.admin_ai_extra(has_extra))
        return
    await app.settings.set(K.AI_EXTRA_PROMPT, value)
    await knowledge.invalidate(app)
    await state.clear()
    await show_home(message, app, session, texts.ADMIN_AI_EXTRA_SAVED)


@router.callback_query(kb.AtaCB.filter(F.action == "extra_clear"))
async def ai_extra_clear(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await app.settings.set(K.AI_EXTRA_PROMPT, "")
    await knowledge.invalidate(app)
    await show_home(call, app, session, texts.ADMIN_AI_EXTRA_CLEARED)


# --------------------------------------------------------------------------------------------- test


@router.callback_query(kb.AtaCB.filter(F.action == "test"))
async def ai_test_start(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not (await ai_settings(app)).api_key:
        await state.clear()
        await render(call, app, texts.ADMIN_AI_TEST_NO_KEY, kb.form_cancel(kb.AtaCB(action="home")))
        return
    await state.set_state(AdminAiForm.test)
    await render(call, app, texts.ADMIN_AI_TEST_ASK, kb.form_cancel(kb.AtaCB(action="home")))


@router.message(AdminAiForm.test, NOT_COMMAND)
async def ai_test_question(message: Message, bot: Bot, app: App, state: FSMContext) -> None:
    if message.text is None or not message.text.strip():
        await message.reply(texts.AI_TEXT_ONLY)
        return
    question = message.text.strip()[: assistant.MAX_QUESTION_CHARS]

    async def dry_run(subject: str, priority: str, summary: str) -> assistant.EscalationResult:
        return assistant.EscalationResult(ticket_id=0, dry_run=True)

    started = time.monotonic()
    try:
        async with ChatActionSender.typing(bot=bot, chat_id=message.chat.id):
            reply = await assistant.answer(
                app,
                bot,
                history=[],
                question=question,
                customer_name=message.from_user.full_name if message.from_user else "Admin",
                customer_id=message.from_user.id if message.from_user else 0,
                escalate=dry_run,
                knowledge=await knowledge.build_knowledge(app, fresh=True),
            )
    except AIError as exc:
        await message.answer(texts.ADMIN_AI_TEST_ERROR.format(error=esc(str(exc))), reply_markup=kb.admin_ai_test_answer())
        return
    except Exception as exc:
        logger.exception("AI test failed")
        await message.answer(texts.ADMIN_AI_TEST_ERROR.format(error=esc(repr(exc)[:300])), reply_markup=kb.admin_ai_test_answer())
        return
    seconds = f"{time.monotonic() - started:.1f}"
    await assistant.send_answer(bot, message.chat.id, reply.text)
    tool = ""
    if reply.tool_requests:
        request = reply.tool_requests[0]
        tool = texts.ADMIN_AI_TEST_TOOL.format(
            subject=esc(request.get("subject") or "—"),
            priority=texts.PRIORITY_LABELS.get(request.get("priority", ""), request.get("priority", "")),
        )
    usage = reply.usage
    await message.answer(
        texts.ADMIN_AI_TEST_USAGE.format(
            model=esc(reply.model),
            prompt=num(usage.prompt_tokens),
            completion=num(usage.completion_tokens),
            total=num(usage.total_tokens),
            calls=usage.requests,
            seconds=seconds,
            tool=tool,
        ),
        reply_markup=kb.admin_ai_test_answer(),
    )


@router.message(AdminAiForm.test)
async def ai_test_not_text(message: Message) -> None:
    await message.reply(texts.AI_TEXT_ONLY)


# --------------------------------------------------------------------------------------------- knowledge preview


@router.callback_query(kb.AtaCB.filter(F.action == "kb"))
async def ai_kb_preview(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    text = await knowledge.build_knowledge(app, fresh=True)
    body = text[:KB_PREVIEW]
    if len(text) > KB_PREVIEW:
        body = body.rsplit("\n", 1)[0]
    more = texts.ADMIN_AI_KB_MORE.format(rest=num(len(text) - len(body))) if len(body) < len(text) else ""
    await render(
        call,
        app,
        texts.ADMIN_AI_KB.format(length=num(len(text)), body=esc(body), more=more),
        kb.admin_ai_kb(),
    )


@router.callback_query(kb.AtaCB.filter(F.action == "kb_file"))
async def ai_kb_file(call: CallbackQuery, bot: Bot, app: App) -> None:
    text = await knowledge.build_knowledge(app, fresh=True)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()
    await bot.send_document(
        call.from_user.id,
        BufferedInputFile(text.encode("utf-8"), filename="knowledge.txt"),
        caption=texts.ADMIN_AI_KB_CAPTION,
    )


__all__ = ["router"]
