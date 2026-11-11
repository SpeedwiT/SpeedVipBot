"""Admin: managed hosting (AdminCB section='managed'). Host customers' bots on the seller's server.

Lists every hosted bot, folds in the host agent's live status, and lets the seller start / stop /
restart / inspect logs / remove each one and toggle selling hosting + capacity. Vendor-only.
"""

from __future__ import annotations

import contextlib
import logging

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import ManagedBot, User
from app.db.models import managed as M
from app.filters import IsAdmin, IsPrivate
from app.keyboards.common import AdminCB
from app.keyboards.managed import MgCB, back_only, bot_view, confirm_remove, dot, section
from app.services import managed
from app.services.settings import K
from app.states.admin import ManagedForm
from app.texts import managed as t
from app.ui.screen import render
from app.utils.jalali import jdate
from app.utils.text import esc

logger = logging.getLogger(__name__)

router = Router(name="admin.managed")
router.callback_query.filter(IsAdmin(), IsPrivate())
router.message.filter(IsAdmin(), IsPrivate())


async def _bots(session: AsyncSession) -> list[ManagedBot]:
    rows = list((await session.execute(
        select(ManagedBot).where(ManagedBot.status != M.STATUS_REMOVED).order_by(ManagedBot.id.desc())
    )).scalars().all())
    return rows


async def _get(session: AsyncSession, bot_id: int) -> ManagedBot | None:
    m = await session.get(ManagedBot, bot_id)
    return m if m and m.status != M.STATUS_REMOVED else None


async def _fold_status(app: App, bots: list[ManagedBot]) -> None:
    """Read the agent's latest per-bot status files and update the rows in place."""
    for b in bots:
        st = managed.read_status(app, b.slug)
        if st is not None:
            managed.apply_status(b, st)


def _cap_text(cap: int) -> str:
    return t.CAP_UNLIMITED if cap <= 0 else str(cap)


async def show_section(event, app: App, session: AsyncSession) -> None:
    bots = await _bots(session)
    await _fold_status(app, bots)
    enabled = bool(await app.settings.get(K.MANAGED_HOSTING_ENABLED))
    cap = await managed.capacity(app)
    live = sum(1 for b in bots if b.status == M.STATUS_RUNNING)
    text = t.SECTION.format(
        state="روشن" if enabled else "خاموش",
        cap=_cap_text(cap), live=live,
        agent=t.AGENT_OK if managed.agent_ready(app) else t.AGENT_MISSING,
    )
    if not bots:
        text += "\n\n" + t.SECTION_EMPTY
    await render(event, app, text, section(bots, enabled=enabled, cap=_cap_text(cap)))


@router.callback_query(AdminCB.filter(F.section == "managed"))
@router.callback_query(MgCB.filter(F.action == "home"))
async def cb_section(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await show_section(call, app, session)


@router.callback_query(MgCB.filter(F.action == "toggle"))
async def cb_toggle(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    value = not bool(await app.settings.get(K.MANAGED_HOSTING_ENABLED))
    await app.settings.set(K.MANAGED_HOSTING_ENABLED, value)
    await call.answer("✅" if value else "❌")
    await show_section(call, app, session)


@router.callback_query(MgCB.filter(F.action == "refresh"))
async def cb_refresh(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    if managed.agent_ready(app):
        for b in await _bots(session):
            with contextlib.suppress(OSError):
                await managed.refresh(app, b)
    await call.answer(t.BTN_REFRESH)
    await show_section(call, app, session)


@router.callback_query(MgCB.filter(F.action == "update_all"))
async def cb_update_all(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    """Rebuild every hosted bot with the latest image (run after updating the seller's own bot)."""
    n = 0
    if managed.agent_ready(app):
        for b in await _bots(session):
            if b.status == M.STATUS_REMOVED:
                continue
            with contextlib.suppress(OSError):
                await managed.update(app, b, by=call.from_user.id)
                n += 1
        await session.commit()
    await call.answer(t.UPDATE_ALL_DONE.format(n=n) if n else t.UPDATE_ALL_NONE, show_alert=True)
    await show_section(call, app, session)


@router.callback_query(MgCB.filter(F.action == "capacity"))
async def cb_capacity(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(ManagedForm.capacity)
    await render(call, app, t.CAP_PROMPT, back_only())


@router.message(ManagedForm.capacity, F.text)
async def capacity_input(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    raw = (message.text or "").strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
    if not raw.isdigit() or not (0 <= int(raw) <= 500):
        await message.answer(t.CAP_BAD)
        return
    await app.settings.set(K.MANAGED_CAPACITY, int(raw))
    await state.clear()
    await message.answer(t.CAP_SAVED.format(cap=_cap_text(int(raw))))
    await show_section(message, app, session)


@router.callback_query(MgCB.filter(F.action == "new"))
async def cb_new(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    if await managed.at_capacity(app, session):
        await call.answer(t.NEW_CAP_FULL, show_alert=True)
        return
    await state.set_state(ManagedForm.token)
    await render(call, app, t.NEW_TOKEN, back_only())


@router.message(ManagedForm.token, F.text)
async def new_token(message: Message, state: FSMContext, app: App) -> None:
    try:
        bot_id, username = await managed.validate_token(app, message.text or "")
    except managed.ManagedError:
        await message.answer(t.NEW_TOKEN_BAD)
        return
    await state.update_data(token=(message.text or "").strip(), bot_id=bot_id, username=username)
    await state.set_state(ManagedForm.admin)
    await message.answer(t.NEW_ADMIN.format(username=esc(username or str(bot_id))))


@router.message(ManagedForm.admin, F.text)
async def new_admin(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    raw = (message.text or "").strip().translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
    if not raw.lstrip("-").isdigit():
        await message.answer(t.NEW_ADMIN_BAD)
        return
    data = await state.get_data()
    await state.clear()
    if await managed.at_capacity(app, session):
        await message.answer(t.NEW_CAP_FULL)
        await show_section(message, app, session)
        return
    m = await managed.create(
        app, session, token=data["token"], admin_telegram_id=int(raw),
        bot_id=int(data.get("bot_id") or 0), bot_username=str(data.get("username") or ""),
    )
    if managed.agent_ready(app):
        with contextlib.suppress(OSError):
            await managed.provision(app, m, by=message.from_user.id)
    await message.answer(t.NEW_DONE)
    await cb_bot_render(message, app, session, m)


async def cb_bot_render(event, app: App, session: AsyncSession, m: ManagedBot) -> None:
    """Render one hosted bot's view for a Message or CallbackQuery (shared by new/open)."""
    owner = ""
    if m.owner_id:
        u = await session.get(User, m.owner_id)
        owner = f"<code>{u.id}</code> {esc(u.full_name or '')}" if u else f"<code>{m.owner_id}</code>"
    seen = t.SEEN_LINE.format(seen=jdate(m.last_seen_at, app.config.tz)) if m.last_seen_at else t.NO_SEEN
    text = t.VIEW.format(
        name=esc(m.bot_username or m.slug),
        status=t.STATUS_FA.get(m.status, m.status),
        err=t.ERR_LINE.format(err=esc((m.last_error or "")[:200])) if m.last_error else "",
        username=f"@{esc(m.bot_username)}" if m.bot_username else "—",
        bot_id=m.bot_id or "—", admin=m.admin_telegram_id, db=esc(m.db_name),
        owner=owner or "—", created=jdate(m.created_at, app.config.tz), seen=seen,
    )
    await render(event, app, text, bot_view(m))


@router.callback_query(MgCB.filter(F.action == "bot"))
async def cb_bot(call: CallbackQuery, callback_data: MgCB, app: App, session: AsyncSession) -> None:
    m = await _get(session, callback_data.id)
    if m is None:
        await show_section(call, app, session)
        return
    st = managed.read_status(app, m.slug)
    if st is not None:
        managed.apply_status(m, st)
    await cb_bot_render(call, app, session, m)


async def _control(call: CallbackQuery, app: App, session: AsyncSession, bot_id: int, fn) -> None:
    m = await _get(session, bot_id)
    if m is None:
        await show_section(call, app, session)
        return
    if not managed.agent_ready(app):
        await call.answer(t.AGENT_NOT_READY, show_alert=True)
        return
    try:
        await fn(app, m)
    except OSError:
        await call.answer(t.AGENT_NOT_READY, show_alert=True)
        return
    await call.answer(t.QUEUED, show_alert=True)
    await cb_bot(call, MgCB(action="bot", id=bot_id), app, session)


@router.callback_query(MgCB.filter(F.action == "start"))
async def cb_start(call: CallbackQuery, callback_data: MgCB, app: App, session: AsyncSession) -> None:
    await _control(call, app, session, callback_data.id, lambda a, m: managed.start(a, m, by=call.from_user.id))


@router.callback_query(MgCB.filter(F.action == "stop"))
async def cb_stop(call: CallbackQuery, callback_data: MgCB, app: App, session: AsyncSession) -> None:
    await _control(call, app, session, callback_data.id, lambda a, m: managed.stop(a, m, by=call.from_user.id))


@router.callback_query(MgCB.filter(F.action == "restart"))
async def cb_restart(call: CallbackQuery, callback_data: MgCB, app: App, session: AsyncSession) -> None:
    await _control(call, app, session, callback_data.id, lambda a, m: managed.restart(a, m, by=call.from_user.id))


@router.callback_query(MgCB.filter(F.action == "reprovision"))
async def cb_reprovision(call: CallbackQuery, callback_data: MgCB, app: App, session: AsyncSession) -> None:
    """Rebuild the tenant's .env + compose and restart it — applies config/template fixes (e.g. the
    license-server address) to bots provisioned before the fix. Data (database/secrets) is kept."""
    await _control(call, app, session, callback_data.id, lambda a, m: managed.provision(a, m, by=call.from_user.id))


@router.callback_query(MgCB.filter(F.action == "logs"))
async def cb_logs(call: CallbackQuery, callback_data: MgCB, app: App, session: AsyncSession) -> None:
    m = await _get(session, callback_data.id)
    if m is None:
        await show_section(call, app, session)
        return
    if managed.agent_ready(app):
        with contextlib.suppress(OSError):
            await managed.logs(app, m, by=call.from_user.id)
    # show whatever the agent last wrote for this bot
    st = managed.read_status(app, m.slug)
    body = ""
    if m.last_job_id:
        res = managed.read_result(app, m.last_job_id)
        if res and res.get("logs"):
            body = str(res["logs"])
    if not body and st and st.error:
        body = st.error
    text = t.LOGS_TITLE.format(name=esc(m.bot_username or m.slug)) + "\n<pre>" + esc(body[-3000:] or t.LOGS_NONE) + "</pre>"
    await render(call, app, text, bot_view(m))


@router.callback_query(MgCB.filter(F.action == "remove"))
async def cb_remove(call: CallbackQuery, callback_data: MgCB, app: App, session: AsyncSession) -> None:
    m = await _get(session, callback_data.id)
    if m is None:
        await show_section(call, app, session)
        return
    await render(call, app, t.REMOVE_CONFIRM.format(name=esc(m.bot_username or m.slug)), confirm_remove(m.id))


@router.callback_query(MgCB.filter(F.action == "remove_yes"))
async def cb_remove_yes(call: CallbackQuery, callback_data: MgCB, app: App, session: AsyncSession) -> None:
    m = await _get(session, callback_data.id)
    if m is None:
        await show_section(call, app, session)
        return
    if managed.agent_ready(app):
        with contextlib.suppress(OSError):
            await managed.remove(app, m, by=call.from_user.id)
    else:
        m.status = M.STATUS_REMOVED  # no agent → just drop the record
    await call.answer(t.QUEUED, show_alert=True)
    await show_section(call, app, session)
