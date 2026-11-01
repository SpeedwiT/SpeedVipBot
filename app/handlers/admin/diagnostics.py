"""Admin: smart troubleshooting (AdminCB section="diag"). Super admins and creators only.

Full system check with one-tap fixes, the error journal, and per-user diagnosis (form state, open
invoices, card verification, reset, trace). The logic lives in app.services.diagnostics.
"""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceStatus
from app.db.models import Invoice, User
from app.filters import IsAdmin
from app.keyboards import diagnostics as kb
from app.keyboards.common import AdminCB
from app.services import botlicense as bl
from app.services import diagnostics as diag
from app.services import kyc
from app.states.admin import DiagForm
from app.services.settings import K
from app.texts import diagnostics as t
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, fit, money

router = Router(name="admin.diagnostics")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
LAST_REPORT_KEY = "vipbot:diag:last"
Event = Message | CallbackQuery


async def _allowed(event: Event, app: App) -> bool:
    user_id = event.from_user.id if event.from_user else None
    if app.config.is_super_admin(user_id) or await bl.is_creator(app, user_id):
        return True
    if isinstance(event, CallbackQuery):
        await event.answer(t.NOT_ALLOWED, show_alert=True)
    else:
        await event.answer(t.NOT_ALLOWED)
    return False


def _time(app: App, at: datetime | int | float | None) -> str:
    if at is None:
        return "—"
    value = datetime.fromtimestamp(at, UTC) if isinstance(at, (int, float)) else at
    return jdatetime_str(value, app.config.tz)


async def show_home(event: Event, app: App, note: str = "") -> None:
    last = None
    with contextlib.suppress(Exception):
        last = await app.redis.get(LAST_REPORT_KEY)
    if last:
        at, count = (str(last.decode() if isinstance(last, bytes) else last).split("|") + ["0"])[:2]
        summary = (t.SUMMARY_OK if count == "0" else t.SUMMARY_PROBLEMS).format(time=_time(app, int(at)), count=count)
    else:
        summary = t.SUMMARY_NONE
    day_ago = datetime.now(UTC).timestamp() - 24 * 3600
    errors = sum(1 for e in await diag.recent_errors(app) if e.get("at", 0) >= day_ago)
    text = t.HOME.format(summary=summary, errors=errors)
    auto_heal = bool(await app.settings.get(K.DIAG_AUTO_HEAL))
    await render(event, app, (note + "\n\n" if note else "") + text, kb.home(auto_heal))


@router.callback_query(AdminCB.filter(F.section == "diag"))
@router.callback_query(kb.DiagCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    if await _allowed(call, app):
        await show_home(call, app)


def _report_text(app: App, report: diag.Report) -> str:
    lines = []
    for check in report.checks:
        detail = t.REPORT_DETAIL.format(detail=esc(check.detail)) if check.detail else ""
        lines.append(t.REPORT_LINE.format(icon=t.ICONS.get(check.status, "•"), title=esc(check.title), detail=detail))
    if not report.problems:
        footer = t.REPORT_ALL_OK
    elif report.fixable:
        footer = t.REPORT_FIXABLE.format(count=len(report.fixable))
    else:
        footer = t.REPORT_MANUAL
    return t.REPORT.format(time=_time(app, report.at), lines="\n".join(lines), footer=footer)


async def _run(event: Event, app: App, bot: Bot, note: str = "") -> diag.Report:
    report = await diag.run_checks(app, bot)
    with contextlib.suppress(Exception):
        await app.redis.set(LAST_REPORT_KEY, f"{int(report.at.timestamp())}|{len(report.problems)}")
    fixes = [(c.fix, c.title) for c in report.fixable if c.fix]
    await render(event, app, (note + "\n\n" if note else "") + _report_text(app, report), kb.report(fixes))
    return report


@router.callback_query(kb.DiagCB.filter(F.action == "autoheal"))
async def cb_autoheal(call: CallbackQuery, app: App) -> None:
    if not await _allowed(call, app):
        return
    new = not await app.settings.get(K.DIAG_AUTO_HEAL)
    await app.settings.set(K.DIAG_AUTO_HEAL, new)
    await show_home(call, app, t.AUTOHEAL_ON if new else t.AUTOHEAL_OFF)


@router.callback_query(kb.DiagCB.filter(F.action == "run"))
async def cb_run(call: CallbackQuery, app: App, bot: Bot) -> None:
    if not await _allowed(call, app):
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(t.RUNNING)
    await _run(call, app, bot)


@router.callback_query(kb.DiagCB.filter(F.action == "fix"))
async def cb_fix(call: CallbackQuery, callback_data: kb.DiagCB, app: App, bot: Bot) -> None:
    if not await _allowed(call, app):
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(t.RUNNING)
    _, message = await diag.apply_fix(app, bot, callback_data.key)
    if callback_data.key == "caches":
        await show_home(call, app, message)
        return
    await _run(call, app, bot, message)


@router.callback_query(kb.DiagCB.filter(F.action == "fixall"))
async def cb_fix_all(call: CallbackQuery, app: App, bot: Bot) -> None:
    if not await _allowed(call, app):
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(t.RUNNING)
    report = await diag.run_checks(app, bot)
    results = await diag.fix_all(app, bot, report)
    if not results:
        await render(call, app, t.NOTHING_TO_FIX, kb.back())
        return
    await render(call, app, t.FIX_RESULTS.format(lines="\n".join(results)), kb.back())


# ----------------------------------------------------------------------------- errors


@router.callback_query(kb.DiagCB.filter(F.action == "errors"))
async def cb_errors(call: CallbackQuery, app: App) -> None:
    if not await _allowed(call, app):
        return
    items = await diag.recent_errors(app, 8)
    if not items:
        await render(call, app, t.ERRORS_EMPTY, kb.errors(False))
        return
    blocks = []
    for item in items:
        blocks.append(t.ERROR_ITEM.format(
            type=esc(item.get("type", "?")),
            time=_time(app, item.get("at")),
            where=esc(item.get("where", "")),
            user=t.ERROR_USER.format(user=item["user"]) if item.get("user") else "",
            message=esc(fit(item.get("message", ""), 200)),
            trace=esc(item.get("trace", "")),
            hint=t.ERROR_HINT.format(hint=esc(item["hint"])) if item.get("hint") else "",
        ))
    text = t.ERRORS.format(items="\n".join(blocks))
    if len(text) > 3900:
        text = text[:3890] + "…"
    await render(call, app, text, kb.errors(True))


@router.callback_query(kb.DiagCB.filter(F.action == "errclear"))
async def cb_errors_clear(call: CallbackQuery, app: App) -> None:
    if not await _allowed(call, app):
        return
    await diag.clear_errors(app)
    await show_home(call, app, t.ERRORS_CLEARED)


# ----------------------------------------------------------------------------- users


@router.callback_query(kb.DiagCB.filter(F.action == "user"))
async def cb_user(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not await _allowed(call, app):
        return
    await state.set_state(DiagForm.user)
    await render(call, app, t.ASK_USER, kb.cancel())


async def _find_user(session: AsyncSession, text: str) -> User | None:
    value = text.strip().lstrip("@")
    if value.isdigit():
        return await session.get(User, int(value))
    query = select(User).where(func.lower(User.username) == value.lower()).limit(1)
    return (await session.execute(query)).scalar_one_or_none()


async def show_user(event: Event, app: App, session: AsyncSession, bot: Bot, user_id: int, note: str = "") -> None:
    target = await session.get(User, user_id)
    if target is None:
        await render(event, app, t.USER_NOT_FOUND, kb.cancel())
        return
    state, data = await diag.user_state(app, bot, user_id)
    open_invoices = list(
        (
            await session.execute(
                select(Invoice).where(
                    Invoice.user_id == user_id,
                    or_(Invoice.status == InvoiceStatus.PENDING.value, Invoice.status == InvoiceStatus.REVIEW.value),
                )
            )
        ).scalars()
    )
    invoices = "، ".join(f"{i.code} ({i.method} · {money(i.amount)})" for i in open_invoices[:5]) or "—"
    from app.handlers.user.kyc import account_line

    kyc_line = (await account_line(app, session, user_id)).replace(t_kyc_prefix(), "").strip() or "—"
    traced = await diag.is_traced(app, user_id)
    user_errors = sum(1 for e in await diag.recent_errors(app) if e.get("user") == user_id)
    advice = (t.ADVICE_STATE if state else "") + t.ADVICE_TRACE
    text = t.USER.format(
        id=user_id,
        name=esc(target.full_name or "—"),
        status=t.USER_BANNED if target.is_banned else t.USER_ACTIVE,
        state=f"<code>{esc(state)}</code>" if state else t.STATE_NONE,
        invoices=esc(invoices),
        kyc=kyc_line,
        trace=t.TRACE_ON if traced else t.TRACE_OFF,
        errors=user_errors,
        advice=advice,
    )
    await render(event, app, (note + "\n\n" if note else "") + text, kb.user(user_id, traced))


def t_kyc_prefix() -> str:
    from app.texts import kyc as kyc_texts

    return kyc_texts.ACCOUNT_LINE.split("{")[0]


@router.message(DiagForm.user, NOT_COMMAND)
async def msg_user(message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    if not await _allowed(message, app):
        return
    target = await _find_user(session, message.text or "")
    if target is None:
        await render(message, app, f"{t.USER_NOT_FOUND}\n\n{t.ASK_USER}", kb.cancel())
        return
    await state.clear()
    await show_user(message, app, session, bot, target.id)


@router.callback_query(kb.DiagCB.filter(F.action == "uview"))
async def cb_user_view(call: CallbackQuery, callback_data: kb.DiagCB, app: App, session: AsyncSession, bot: Bot) -> None:
    if await _allowed(call, app):
        await show_user(call, app, session, bot, callback_data.id)


@router.callback_query(kb.DiagCB.filter(F.action == "ureset"))
async def cb_user_reset(call: CallbackQuery, callback_data: kb.DiagCB, app: App, session: AsyncSession, bot: Bot) -> None:
    if not await _allowed(call, app):
        return
    await diag.reset_user_state(app, bot, callback_data.id)
    await show_user(call, app, session, bot, callback_data.id, t.USER_RESET_DONE)


@router.callback_query(kb.DiagCB.filter(F.action == "utrace"))
async def cb_user_trace(call: CallbackQuery, callback_data: kb.DiagCB, app: App, session: AsyncSession, bot: Bot) -> None:
    if not await _allowed(call, app):
        return
    await diag.set_trace(app, callback_data.id, not await diag.is_traced(app, callback_data.id))
    await show_user(call, app, session, bot, callback_data.id)


@router.callback_query(kb.DiagCB.filter(F.action == "ushow"))
async def cb_user_trace_show(call: CallbackQuery, callback_data: kb.DiagCB, app: App) -> None:
    if not await _allowed(call, app):
        return
    items = await diag.traces(app, callback_data.id)
    if not items:
        await render(call, app, t.TRACE_EMPTY, kb.trace(callback_data.id))
        return
    blocks = []
    for item in items:
        handler = str(item.get("handler") or "?")
        blocks.append(t.TRACE_ITEM.format(
            time=_time(app, item.get("at")),
            kind=t.KIND_CALLBACK if item.get("kind") == "callback" else t.KIND_MESSAGE,
            what=esc(item.get("what") or ""),
            handler=t.TRACE_FALLBACK if handler.startswith("fallback.") else f"<code>{esc(handler)}</code>",
            before=esc(item.get("before") or "—"),
            after=esc(item.get("after") or "—"),
            error=t.TRACE_ERROR.format(error=esc(item["error"])) if item.get("error") else "",
        ))
    text = t.TRACE.format(id=callback_data.id, items="\n".join(blocks))
    await render(call, app, text[:3990], kb.trace(callback_data.id))
