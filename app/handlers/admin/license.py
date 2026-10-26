"""Bot licenses (section='license'): on/off switch, sale plans, code generation, list/search and the
license card (extend, revoke). The system is OFF by default."""

from __future__ import annotations

import math

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import License, LicensePlan, User
from app.filters import IsAdmin
from app.keyboards import license as kb
from app.keyboards.common import AdminCB
from app.services import license as lic
from app.services.notify import safe_send
from app.services.settings import K
from app.states.license import LicenseAdmin
from app.texts import license as t
from app.ui.screen import render
from app.utils.jalali import jdate, jdatetime_str
from app.utils.text import esc, money, parse_int

router = Router(name="admin.license")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
PAGE = 10
CODES_INLINE = 20  # more codes than this are sent as a text file
MIN_PRICE, MAX_PRICE = 1_000, 1_000_000_000

Event = Message | CallbackQuery


def _with_note(note: str, text: str) -> str:
    return f"{note}\n\n{text}" if note else text


async def show_section(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    enabled = await lic.enabled(app)
    counts = await lic.counts(session)
    plans = await session.scalar(select(func.count()).select_from(LicensePlan).where(LicensePlan.is_active.is_(True)))
    text = t.SECTION.format(
        state=t.STATE_ON if enabled else t.STATE_OFF, hint=t.HINT_ON if enabled else t.HINT_OFF,
        active=counts["active"], unused=counts["unused"], lapsed=counts["lapsed"], expired=counts["expired"], revoked=counts["revoked"],
        plans=plans or 0,
    )
    await render(event, app, _with_note(note, text), kb.section(enabled))


@router.callback_query(AdminCB.filter(F.section == "license"))
@router.callback_query(kb.AlicCB.filter(F.action.in_({"home", "cancel"})))
async def cb_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_section(call, app, session)


@router.callback_query(kb.AlicCB.filter(F.action == "toggle"))
async def cb_toggle(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    enabled = not await lic.enabled(app)
    await app.settings.set(K.LICENSE_ENABLED, enabled)
    await show_section(call, app, session, t.TURNED_ON if enabled else t.TURNED_OFF)


# ---------------------------------------------------------------------------- plans


async def show_plans(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    items = (await session.execute(select(LicensePlan).order_by(LicensePlan.sort_order, LicensePlan.days))).scalars().all()
    await render(event, app, _with_note(note, t.ADM_PLANS if items else t.ADM_PLANS_EMPTY), kb.admin_plans(list(items)))


async def show_plan(event: Event, app: App, session: AsyncSession, plan: LicensePlan, note: str = "") -> None:
    sold = await session.scalar(select(func.count()).select_from(License).where(License.plan_id == plan.id))
    text = t.ADM_PLAN.format(
        title=esc(plan.title), days=plan.days, price=money(plan.price),
        state=t.PLAN_ACTIVE if plan.is_active else t.PLAN_INACTIVE, sold=sold or 0,
    )
    await render(event, app, _with_note(note, text), kb.admin_plan(plan))


@router.callback_query(kb.AlicCB.filter(F.action == "plans"))
async def cb_plans(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_plans(call, app, session)


@router.callback_query(kb.AlicCB.filter(F.action == "plan"))
async def cb_plan(call: CallbackQuery, callback_data: kb.AlicCB, app: App, session: AsyncSession) -> None:
    plan = await session.get(LicensePlan, callback_data.id)
    if plan is None:
        await show_plans(call, app, session)
        return
    await show_plan(call, app, session, plan)


@router.callback_query(kb.AlicCB.filter(F.action == "plan_toggle"))
async def cb_plan_toggle(call: CallbackQuery, callback_data: kb.AlicCB, app: App, session: AsyncSession) -> None:
    plan = await session.get(LicensePlan, callback_data.id)
    if plan is None:
        await show_plans(call, app, session)
        return
    plan.is_active = not plan.is_active
    await session.flush()
    await show_plan(call, app, session, plan)


@router.callback_query(kb.AlicCB.filter(F.action == "plan_del"))
async def cb_plan_del(call: CallbackQuery, callback_data: kb.AlicCB, app: App, session: AsyncSession) -> None:
    plan = await session.get(LicensePlan, callback_data.id)
    if plan is None:
        await show_plans(call, app, session)
        return
    await render(call, app, t.PLAN_DELETE_ASK.format(title=esc(plan.title)), kb.confirm_delete_plan(plan.id))


@router.callback_query(kb.AlicCB.filter(F.action == "plan_del_ok"))
async def cb_plan_del_ok(call: CallbackQuery, callback_data: kb.AlicCB, app: App, session: AsyncSession) -> None:
    plan = await session.get(LicensePlan, callback_data.id)
    if plan is not None:
        await session.delete(plan)  # licenses keep their row (plan_id is SET NULL)
        await session.flush()
    await show_plans(call, app, session, t.PLAN_DELETED)


@router.callback_query(kb.AlicCB.filter(F.action == "plan_add"))
async def cb_plan_add(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(LicenseAdmin.plan_title)
    await render(call, app, t.ASK_PLAN_TITLE, kb.form_step())


@router.message(LicenseAdmin.plan_title, F.text, NOT_COMMAND)
async def msg_plan_title(message: Message, app: App, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if not title or len(title) > 40 or "\n" in title:
        await render(message, app, _with_note(t.ERR_TITLE, t.ASK_PLAN_TITLE), kb.form_step())
        return
    await state.update_data(plan_title=title)
    await state.set_state(LicenseAdmin.plan_days)
    await render(message, app, t.ASK_PLAN_DAYS, kb.form_step())


@router.message(LicenseAdmin.plan_days, F.text, NOT_COMMAND)
async def msg_plan_days(message: Message, app: App, state: FSMContext) -> None:
    days = parse_int(message.text)
    if days is None or not 1 <= days <= lic.MAX_DAYS:
        await render(message, app, _with_note(t.ERR_DAYS, t.ASK_PLAN_DAYS), kb.form_step())
        return
    await state.update_data(plan_days=days)
    await state.set_state(LicenseAdmin.plan_price)
    await render(message, app, t.ASK_PLAN_PRICE, kb.form_step())


@router.message(LicenseAdmin.plan_price, F.text, NOT_COMMAND)
async def msg_plan_price(message: Message, app: App, state: FSMContext) -> None:
    price = parse_int(message.text)
    if price is None or not MIN_PRICE <= price <= MAX_PRICE:
        await render(message, app, _with_note(t.ERR_PRICE, t.ASK_PLAN_PRICE), kb.form_step())
        return
    data = await state.update_data(plan_price=price)
    await state.set_state(LicenseAdmin.plan_confirm)
    text = t.PLAN_SUMMARY.format(title=esc(data["plan_title"]), days=data["plan_days"], price=money(price))
    await render(message, app, text, kb.form_confirm())


# ---------------------------------------------------------------------------- generate codes


@router.callback_query(kb.AlicCB.filter(F.action == "gen"))
async def cb_gen(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(LicenseAdmin.gen_days)
    await render(call, app, t.ASK_GEN_DAYS, kb.form_step())


@router.message(LicenseAdmin.gen_days, F.text, NOT_COMMAND)
async def msg_gen_days(message: Message, app: App, state: FSMContext) -> None:
    days = parse_int(message.text)
    if days is None or not 1 <= days <= lic.MAX_DAYS:
        await render(message, app, _with_note(t.ERR_DAYS, t.ASK_GEN_DAYS), kb.form_step())
        return
    await state.update_data(gen_days=days)
    await state.set_state(LicenseAdmin.gen_count)
    await render(message, app, t.ASK_GEN_COUNT, kb.form_step())


@router.message(LicenseAdmin.gen_count, F.text, NOT_COMMAND)
async def msg_gen_count(message: Message, app: App, state: FSMContext) -> None:
    count = parse_int(message.text)
    if count is None or not 1 <= count <= lic.MAX_BATCH:
        await render(message, app, _with_note(t.ERR_COUNT, t.ASK_GEN_COUNT), kb.form_step())
        return
    await state.update_data(gen_count=count)
    await state.set_state(LicenseAdmin.gen_deadline)
    await render(message, app, t.ASK_GEN_DEADLINE, kb.form_step())


@router.message(LicenseAdmin.gen_deadline, F.text, NOT_COMMAND)
async def msg_gen_deadline(message: Message, app: App, state: FSMContext) -> None:
    deadline = parse_int(message.text)
    if deadline is None or not 1 <= deadline <= lic.MAX_DEADLINE_DAYS:
        await render(message, app, _with_note(t.ERR_DEADLINE, t.ASK_GEN_DEADLINE), kb.form_step())
        return
    await state.update_data(gen_deadline=deadline)
    await state.set_state(LicenseAdmin.gen_note)
    await render(message, app, t.ASK_GEN_NOTE, kb.form_step(skip=True))


async def _gen_summary(event: Event, app: App, state: FSMContext, note: str | None) -> None:
    data = await state.update_data(gen_note=note)
    await state.set_state(LicenseAdmin.gen_confirm)
    text = t.GEN_SUMMARY.format(
        days=data["gen_days"], count=data["gen_count"], deadline=data["gen_deadline"], note=esc(note or "—")
    )
    await render(event, app, text, kb.form_confirm())


@router.message(LicenseAdmin.gen_note, F.text, NOT_COMMAND)
async def msg_gen_note(message: Message, app: App, state: FSMContext) -> None:
    note = (message.text or "").strip()
    if len(note) > 200:
        await render(message, app, _with_note(t.ERR_NOTE, t.ASK_GEN_NOTE), kb.form_step(skip=True))
        return
    await _gen_summary(message, app, state, note or None)


@router.callback_query(LicenseAdmin.gen_note, kb.AlicCB.filter(F.action == "skip"))
async def cb_gen_skip(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await _gen_summary(call, app, state, None)


@router.callback_query(kb.AlicCB.filter(F.action == "ok"))
async def cb_ok(
    call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, bot: Bot
) -> None:
    current = await state.get_state()
    data = await state.get_data()
    await state.clear()
    if current == LicenseAdmin.plan_confirm.state and data.get("plan_title"):
        last = await session.scalar(select(func.coalesce(func.max(LicensePlan.sort_order), 0)))
        session.add(LicensePlan(
            title=data["plan_title"], days=data["plan_days"], price=data["plan_price"], sort_order=(last or 0) + 1
        ))
        await session.flush()
        await show_plans(call, app, session, t.PLAN_SAVED)
        return
    if current == LicenseAdmin.gen_confirm.state and data.get("gen_days"):
        days, count = data["gen_days"], data["gen_count"]
        items = await lic.generate(
            session, days=days, count=count, admin_id=call.from_user.id, note=data.get("gen_note"),
            deadline_days=data.get("gen_deadline") or 30,
        )
        codes = [item.code for item in items]
        deadline = jdatetime_str(items[0].activate_before, app.config.tz)
        await session.commit()
        if count <= CODES_INLINE:
            text = t.GEN_DONE.format(count=count, days=days, deadline=deadline, codes="\n".join(f"<code>{code}</code>" for code in codes))
            await render(call, app, text, kb.back_to_section())
        else:
            await render(call, app, t.GEN_DONE_FILE.format(count=count, days=days, deadline=deadline), kb.back_to_section())
            await bot.send_document(
                call.from_user.id,
                BufferedInputFile(("\n".join(codes) + "\n").encode(), filename=f"licenses-{days}d-{count}.txt"),
            )
        return
    await show_section(call, app, session)  # stale confirm button


# ---------------------------------------------------------------------------- list / search / card


def _filter_clause(filt: str):  # noqa: ANN202 - SQLAlchemy expression
    moment = lic.now()
    if filt == "unused":
        return (
            License.user_id.is_(None), License.revoked.is_(False),
            or_(License.activate_before.is_(None), License.activate_before > moment),
        )
    if filt == "lapsed":
        return (License.user_id.is_(None), License.revoked.is_(False), License.activate_before <= moment)
    if filt == "active":
        return (License.user_id.is_not(None), License.revoked.is_(False), License.expires_at > moment)
    if filt == "expired":
        return (License.user_id.is_not(None), License.revoked.is_(False), License.expires_at <= moment)
    if filt == "revoked":
        return (License.revoked.is_(True),)
    return ()


@router.callback_query(kb.AlicCB.filter(F.action == "list"))
async def cb_list(
    call: CallbackQuery, callback_data: kb.AlicCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    filt = callback_data.arg if callback_data.arg in kb.FILTERS else "all"
    clause = _filter_clause(filt)
    total = await session.scalar(select(func.count()).select_from(License).where(*clause)) or 0
    pages = max(1, math.ceil(total / PAGE))
    page = min(max(0, callback_data.id), pages - 1)
    rows = (
        await session.execute(select(License).where(*clause).order_by(License.id.desc()).offset(page * PAGE).limit(PAGE))
    ).scalars().all()
    items = [
        (t.LIST_BUTTON.format(icon=t.STATUS[lic.status_of(item)].split(" ")[0], code=item.code), item.id)
        for item in rows
    ]
    template = t.LIST if total else t.LIST_EMPTY
    text = template.format(filter=t.FILTER_NAMES[filt], count=total, page=page + 1, pages=pages)
    await render(call, app, text, kb.admin_list(items, filt, page, pages))


async def show_card(event: Event, app: App, session: AsyncSession, item: License, back: str, note: str = "") -> None:
    if item.user_id:
        owner = await session.get(User, item.user_id)
        user = f"{esc(owner.full_name if owner and owner.full_name else '—')} (<code>{item.user_id}</code>)"
    else:
        user = t.NOT_ACTIVATED
    tz = app.config.tz
    text = t.CARD.format(
        code=esc(item.code), status=t.STATUS[lic.status_of(item)], days=item.days, user=user,
        activated=jdatetime_str(item.activated_at, tz) if item.activated_at else "—",
        expires=jdatetime_str(item.expires_at, tz) if item.expires_at else "—",
        deadline=jdatetime_str(item.activate_before, tz) if item.activate_before else t.NO_DEADLINE,
        source=t.SOURCE.get(item.source, item.source), note=esc(item.note or "—"),
        created=jdatetime_str(item.created_at, tz),
    )
    await render(event, app, _with_note(note, text), kb.admin_card(item, back))


@router.callback_query(kb.AlicCB.filter(F.action == "card"))
async def cb_card(
    call: CallbackQuery, callback_data: kb.AlicCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    item = await session.get(License, callback_data.id)
    if item is None:
        await show_section(call, app, session)
        return
    await show_card(call, app, session, item, callback_data.arg or "all.0")


@router.callback_query(kb.AlicCB.filter(F.action == "search"))
async def cb_search(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(LicenseAdmin.search)
    await render(call, app, t.ASK_SEARCH, kb.form_step())


@router.message(LicenseAdmin.search, F.text, NOT_COMMAND)
async def msg_search(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    query = (message.text or "").strip()
    user_id = parse_int(query)
    conditions = [License.code == lic.normalize_code(query)]
    if user_id is not None:
        conditions.append(License.user_id == user_id)
    rows = (
        await session.execute(select(License).where(or_(*conditions)).order_by(License.id.desc()).limit(PAGE))
    ).scalars().all()
    if not rows:
        await render(message, app, t.SEARCH_NONE, kb.form_step())
        return
    await state.clear()
    if len(rows) == 1:
        await show_card(message, app, session, rows[0], "all.0")
        return
    items = [
        (t.LIST_BUTTON.format(icon=t.STATUS[lic.status_of(item)].split(" ")[0], code=item.code), item.id)
        for item in rows
    ]
    text = t.LIST.format(filter=esc(query), count=len(rows), page=1, pages=1)
    await render(message, app, text, kb.admin_list(items, "all", 0, 1))


@router.callback_query(kb.AlicCB.filter(F.action == "extend"))
async def cb_extend(call: CallbackQuery, callback_data: kb.AlicCB, app: App, state: FSMContext) -> None:
    await state.set_state(LicenseAdmin.extend)
    await state.update_data(lic_id=callback_data.id)
    await render(call, app, t.ASK_EXTEND, kb.form_step())


@router.message(LicenseAdmin.extend, F.text, NOT_COMMAND)
async def msg_extend(message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    days = parse_int(message.text)
    if days is None or not 1 <= days <= lic.MAX_DAYS:
        await render(message, app, _with_note(t.ERR_DAYS, t.ASK_EXTEND), kb.form_step())
        return
    data = await state.get_data()
    await state.clear()
    item = await lic.extend(session, int(data.get("lic_id") or 0), days)
    if item is None:
        await show_section(message, app, session)
        return
    await session.commit()
    if item.user_id and item.expires_at:
        await safe_send(
            bot, item.user_id, t.LICENSE_EXTENDED_USER.format(days=days, expires=jdate(item.expires_at, app.config.tz))
        )
    await show_card(message, app, session, item, "all.0", t.EXTENDED)


@router.callback_query(kb.AlicCB.filter(F.action == "revoke"))
async def cb_revoke(
    call: CallbackQuery, callback_data: kb.AlicCB, app: App, session: AsyncSession, bot: Bot
) -> None:
    revoke = callback_data.arg == "1"
    item = await lic.set_revoked(session, callback_data.id, revoke)
    if item is None:
        await show_section(call, app, session)
        return
    await session.commit()
    if revoke and item.user_id:
        await safe_send(bot, item.user_id, t.LICENSE_REVOKED_USER.format(code=esc(item.code)))
    await show_card(call, app, session, item, "all.0", t.REVOKED if revoke else t.UNREVOKED)


# ---------------------------------------------------------------------------- info text


@router.callback_query(kb.AlicCB.filter(F.action == "info"))
async def cb_info(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(LicenseAdmin.info)
    current = str(await app.settings.get(K.LICENSE_INFO) or "")
    await render(call, app, f"{t.ASK_INFO}\n\n<blockquote>{esc(current)}</blockquote>", kb.form_step())


@router.message(LicenseAdmin.info, F.text, NOT_COMMAND)
async def msg_info(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    text = (message.html_text or "").strip()
    if not text or len(text) > 800:
        await render(message, app, _with_note(t.ERR_INFO, t.ASK_INFO), kb.form_step())
        return
    await app.settings.set(K.LICENSE_INFO, text)
    await state.clear()
    await show_section(message, app, session, t.INFO_SAVED)


@router.message(LicenseAdmin.plan_title, NOT_COMMAND)
@router.message(LicenseAdmin.plan_days, NOT_COMMAND)
@router.message(LicenseAdmin.plan_price, NOT_COMMAND)
@router.message(LicenseAdmin.gen_days, NOT_COMMAND)
@router.message(LicenseAdmin.gen_count, NOT_COMMAND)
@router.message(LicenseAdmin.gen_deadline, NOT_COMMAND)
@router.message(LicenseAdmin.gen_note, NOT_COMMAND)
@router.message(LicenseAdmin.search, NOT_COMMAND)
@router.message(LicenseAdmin.extend, NOT_COMMAND)
@router.message(LicenseAdmin.info, NOT_COMMAND)
async def msg_not_text(message: Message, app: App) -> None:
    await render(message, app, t.ERR_TEXT, kb.form_step())
