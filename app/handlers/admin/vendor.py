"""Seller panel (section='vendor'), only on the seller's own bot (LICENSE_SIGNING_KEY) and only for the super
admins of .env: issue bot license codes (with the install command for the customer), see every code with
its activation/online status, revoke or move it, plans sold in «خرید ربات», its text and creator tokens."""

from __future__ import annotations

import asyncio
import contextlib
import math
from decimal import Decimal
from urllib.parse import quote

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import BotLicensePlan, IssuedBotLicense, User
from app.filters import IsAdmin
from app.keyboards import botlicense as kb
from app.keyboards.common import AdminCB
from app.services import botlicense as bl
from app.services import licserver
from app.services import rates
from app.services.settings import K
from app.states.botlicense import VendorForm
from app.texts import botlicense as t
from app.ui.buttons import Kb, blue, green
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, money, parse_int

router = Router(name="admin.vendor")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
PAGE = 10
MIN_PRICE, MAX_PRICE = 1_000, 10_000_000_000
MAX_BOT_ID = 2**63 - 1

Event = Message | CallbackQuery


def _with_note(note: str, text: str) -> str:
    return f"{note}\n\n{text}" if note else text


def _allowed(app: App, event: Event) -> bool:
    user = event.from_user
    return bl.is_vendor(app) and user is not None and app.config.is_super_admin(user.id)


async def _deny(event: Event, app: App) -> None:
    if isinstance(event, CallbackQuery):
        await event.answer(t.VD_NOT_VENDOR, show_alert=True)
    else:
        await render(event, app, t.VD_NOT_VENDOR)


def delivery_text(app: App, item: IssuedBotLicense) -> str:
    """What the customer gets: the code, the one-line install command and the install steps."""
    command = licserver.install_command(app)
    return t.DELIVERY.format(
        code=item.code, kind=kb.kind(item.days), deadline=jdatetime_str(item.activate_before, app.config.tz),
        command=t.DELIVERY_COMMAND.format(command=esc(command)) if command else t.DELIVERY_NO_COMMAND,
    )


def host_delivery_text(app: App, item: IssuedBotLicense) -> str:
    """Shared-hosting (cPanel/DirectAdmin) installation guide + direct ZIP download URL."""
    base = licserver.public_url(app)
    zip_url = f"{base}/host-package.zip?code={quote(item.code, safe='')}" if base else ""
    return t.HOST_DELIVERY.format(
        code=item.code,
        kind=kb.kind(item.days),
        deadline=jdatetime_str(item.activate_before, app.config.tz),
        zip_line=t.HOST_ZIP_LINK.format(url=esc(zip_url)) if zip_url else t.DELIVERY_NO_COMMAND,
    )


async def send_host_package(app: App, bot, chat_id: int, item: IssuedBotLicense, session: AsyncSession) -> bool:
    """Build and send `SpeediT-Host.zip` pre-configured with `bootstrap.json` directly in Telegram."""
    from app.services.host_package import HOST_ZIP_NAME, build_host_zip

    await licserver.load_public_url(app)
    vendor_bot = str(await app.settings.get(K.BOT_USERNAME) or "")
    bootstrap = {
        "license_server": licserver.public_url(app),
        "license_code": item.code,
        "vendor_bot": vendor_bot,
    }
    try:
        zip_bytes = await asyncio.to_thread(build_host_zip, licserver._source(app), bootstrap=bootstrap)
    except Exception:
        return False
    await bot.send_document(
        chat_id,
        BufferedInputFile(zip_bytes, filename=HOST_ZIP_NAME),
        caption=t.HOST_ZIP_CAPTION.format(code=item.code),
    )
    row = await session.get(IssuedBotLicense, item.id)
    if row is not None:
        row.downloads += 1
        await session.flush()
    return True


async def show_home(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    issued = await session.scalar(select(func.count()).select_from(IssuedBotLicense))
    bound = await session.scalar(
        select(func.count()).select_from(IssuedBotLicense).where(IssuedBotLicense.bound_bot_id.is_not(None))
    )
    plans = await session.scalar(
        select(func.count()).select_from(BotLicensePlan).where(BotLicensePlan.is_active.is_(True))
    )
    await licserver.load_public_url(app)
    command = licserver.install_command(app)
    relays = await app.settings.get(K.VENDOR_RELAY_REQUESTS) or {}
    pending_relays = sum(1 for v in relays.values() if isinstance(v, dict) and v.get("status") == "awaiting_payment")
    text = t.VD_HOME.format(
        fingerprint=bl.fingerprint(), server=t.VD_SERVER_ON.format(port=app.config.license_server_port),
        command=t.VD_COMMAND.format(command=esc(command)) if command else t.VD_COMMAND_UNSET,
        issued=issued or 0, bound=bound or 0, plans=plans or 0,
    )
    await render(event, app, _with_note(note, text), kb.vendor_home(pending_relays=pending_relays))


@router.callback_query(AdminCB.filter(F.section == "vendor"))
@router.callback_query(kb.VdCB.filter(F.action.in_({"home", "cancel"})))
async def cb_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await show_home(call, app, session)


# ---------------------------------------------------------------------------- issue a code


def parse_bot_id(text: str | None) -> int | None:
    value = parse_int((text or "").split(":", 1)[0])  # a whole bot token is accepted too
    return value if value is not None and 0 < value <= MAX_BOT_ID else None


@router.callback_query(kb.VdCB.filter(F.action == "issue"))
async def cb_issue(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await state.clear()
    await state.set_state(VendorForm.bot_id)
    await render(call, app, t.ASK_BOT_ID, kb.vd_step(no_bot=True))


async def _ask_days(event: Event, app: App, state: FSMContext, bot_id: int) -> None:
    await state.update_data(vd_bot=bot_id)
    await state.set_state(VendorForm.days)
    await render(event, app, t.ASK_DAYS, kb.vd_step(permanent=True))


@router.message(VendorForm.bot_id, F.text, NOT_COMMAND)
async def msg_bot_id(message: Message, app: App, state: FSMContext) -> None:
    bot_id = parse_bot_id(message.text)
    if bot_id is None:
        await render(message, app, _with_note(t.ERR_BOT_ID, t.ASK_BOT_ID), kb.vd_step(no_bot=True),
                     delete_user_message=True)
        return
    await _ask_days(message, app, state, bot_id)


@router.callback_query(VendorForm.bot_id, kb.VdCB.filter(F.action == "nobot"))
async def cb_no_bot(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await _ask_days(call, app, state, 0)


async def _ask_deadline(event: Event, app: App, state: FSMContext, days: int) -> None:
    await state.update_data(vd_days=days)
    await state.set_state(VendorForm.deadline)
    await render(event, app, t.ASK_DEADLINE, kb.vd_step())


@router.message(VendorForm.days, F.text, NOT_COMMAND)
async def msg_days(message: Message, app: App, state: FSMContext) -> None:
    days = parse_int(message.text)
    if days is None or not 1 <= days <= bl.MAX_DAYS:
        await render(message, app, _with_note(t.ERR_DAYS, t.ASK_DAYS), kb.vd_step(permanent=True))
        return
    await _ask_deadline(message, app, state, days)


@router.callback_query(VendorForm.days, kb.VdCB.filter(F.action == "perm"))
async def cb_days_permanent(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await _ask_deadline(call, app, state, 0)


@router.message(VendorForm.deadline, F.text, NOT_COMMAND)
async def msg_deadline(message: Message, app: App, state: FSMContext) -> None:
    deadline = parse_int(message.text)
    if deadline is None or not 1 <= deadline <= bl.MAX_DEADLINE_DAYS:
        await render(message, app, _with_note(t.ERR_DEADLINE, t.ASK_DEADLINE), kb.vd_step())
        return
    await state.update_data(vd_deadline=deadline)
    await state.set_state(VendorForm.note)
    await render(message, app, t.ASK_NOTE, kb.vd_step(skip=True))


async def _summary(event: Event, app: App, state: FSMContext, note: str | None) -> None:
    data = await state.update_data(vd_note=note)
    await state.set_state(VendorForm.confirm)
    bot_text = f"<code>{data['vd_bot']}</code>" if data["vd_bot"] else t.ANY_BOT
    text = t.ISSUE_SUMMARY.format(
        bot_id=bot_text, kind=kb.kind(data["vd_days"]), deadline=data["vd_deadline"], note=esc(note or t.NONE)
    )
    await render(event, app, text, kb.vd_confirm())


@router.message(VendorForm.note, F.text, NOT_COMMAND)
async def msg_note(message: Message, app: App, state: FSMContext) -> None:
    note = (message.text or "").strip()
    if len(note) > 200:
        await render(message, app, _with_note(t.ERR_NOTE, t.ASK_NOTE), kb.vd_step(skip=True))
        return
    await _summary(message, app, state, note or None)


@router.callback_query(VendorForm.note, kb.VdCB.filter(F.action == "skip"))
async def cb_note_skip(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await _summary(call, app, state, None)


# ---------------------------------------------------------------------------- plans (sold in the shop)


async def show_plans(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    items = (await session.execute(select(BotLicensePlan).order_by(BotLicensePlan.sort_order, BotLicensePlan.id))).scalars().all()
    await render(event, app, _with_note(note, t.VD_PLANS if items else t.VD_PLANS_EMPTY), kb.vd_plans(list(items)))


async def show_plan(event: Event, app: App, session: AsyncSession, plan: BotLicensePlan) -> None:
    sold = await session.scalar(select(func.count()).select_from(IssuedBotLicense).where(IssuedBotLicense.plan_id == plan.id))
    text = t.VD_PLAN.format(
        title=esc(plan.title), kind=kb.kind(plan.days), price=money(plan.price),
        state=t.PLAN_ACTIVE if plan.is_active else t.PLAN_INACTIVE, sold=sold or 0,
    )
    await render(event, app, text, kb.vd_plan(plan))


@router.callback_query(kb.VdCB.filter(F.action == "plans"))
async def cb_plans(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await show_plans(call, app, session)


@router.callback_query(kb.VdCB.filter(F.action.in_({"plan", "plan_toggle", "plan_del", "plan_del_ok"})))
async def cb_plan(call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    plan = await session.get(BotLicensePlan, callback_data.id)
    if plan is None:
        await show_plans(call, app, session)
        return
    if callback_data.action == "plan_toggle":
        plan.is_active = not plan.is_active
        await session.flush()
    elif callback_data.action == "plan_del":
        await render(call, app, t.VD_PLAN.format(
            title=esc(plan.title), kind=kb.kind(plan.days), price=money(plan.price),
            state=t.PLAN_ACTIVE if plan.is_active else t.PLAN_INACTIVE, sold="—",
        ), kb.vd_plan_delete(plan.id))
        return
    elif callback_data.action == "plan_del_ok":
        await session.delete(plan)  # issued codes keep their row (plan_id is SET NULL)
        await session.flush()
        await show_plans(call, app, session, t.PLAN_DELETED)
        return
    await show_plan(call, app, session, plan)


from aiogram.fsm.state import State, StatesGroup


class VendorPlanEditForm(StatesGroup):
    value = State()


@router.callback_query(kb.VdCB.filter(F.action.in_({"plan_edit_title", "plan_edit_days", "plan_edit_price"})))
async def cb_plan_edit_start(
    call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    plan = await session.get(BotLicensePlan, callback_data.id)
    if plan is None:
        await show_plans(call, app, session)
        return
    field = callback_data.action.removeprefix("plan_edit_")
    prompts = {
        "title": f"✏️ نام جدید پلن را بفرستید (فعلی: <b>{esc(plan.title)}</b>):",
        "days": f"📅 مدت جدید به روز را بفرستید (۰ = دائمی، فعلی: <b>{plan.days}</b>):",
        "price": f"💰 قیمت جدید به تومان را بفرستید (فعلی: <b>{plan.price:,}</b>):",
    }
    await state.set_state(VendorPlanEditForm.value)
    await state.update_data(vd_edit_pid=plan.id, vd_edit_field=field)
    await render(call, app, prompts[field], Kb().cancel(kb.VdCB(action="plan", id=plan.id)).markup())


@router.message(VendorPlanEditForm.value, F.text, NOT_COMMAND)
async def msg_plan_edit_save(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    pid = int(data.get("vd_edit_pid") or 0)
    field = str(data.get("vd_edit_field") or "")
    plan = await session.get(BotLicensePlan, pid)
    if plan is None:
        await state.clear()
        await show_plans(message, app, session)
        return
    raw = (message.text or "").strip()
    if field == "title":
        title = " ".join(raw.split())
        if not title or len(title) > 64:
            await render(message, app, "❗️ نام پلن باید بین ۱ تا ۶۴ کاراکتر باشد.")
            return
        plan.title = title
    elif field == "days":
        days = parse_int(raw)
        if days is None or not 0 <= days <= bl.MAX_DAYS:
            await render(message, app, f"❗️ عدد روز نامعتبر است (۰ تا {bl.MAX_DAYS}).")
            return
        plan.days = days
    elif field == "price":
        price = parse_int(raw)
        if price is None or price < 0 or price > 1_000_000_000:
            await render(message, app, "❗️ قیمت نامعتبر است.")
            return
        plan.price = price
    await state.clear()
    await session.flush()
    await show_plan(message, app, session, plan)


@router.callback_query(kb.VdCB.filter(F.action == "plan_add"))
async def cb_plan_add(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await state.clear()
    await state.set_state(VendorForm.plan_title)
    await render(call, app, t.ASK_PLAN_TITLE, kb.vd_step())


@router.message(VendorForm.plan_title, F.text, NOT_COMMAND)
async def msg_plan_title(message: Message, app: App, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if not title or len(title) > 40 or "\n" in title:
        await render(message, app, _with_note(t.ERR_TITLE, t.ASK_PLAN_TITLE), kb.vd_step())
        return
    await state.update_data(vp_title=title)
    await state.set_state(VendorForm.plan_days)
    await render(message, app, t.ASK_PLAN_DAYS, kb.vd_step(permanent=True))


async def _ask_plan_price(event: Event, app: App, state: FSMContext, days: int) -> None:
    await state.update_data(vp_days=days)
    await state.set_state(VendorForm.plan_price)
    await render(event, app, t.ASK_PLAN_PRICE, kb.vd_step())


@router.message(VendorForm.plan_days, F.text, NOT_COMMAND)
async def msg_plan_days(message: Message, app: App, state: FSMContext) -> None:
    days = parse_int(message.text)
    if days is None or not 1 <= days <= bl.MAX_DAYS:
        await render(message, app, _with_note(t.ERR_DAYS, t.ASK_PLAN_DAYS), kb.vd_step(permanent=True))
        return
    await _ask_plan_price(message, app, state, days)


@router.callback_query(VendorForm.plan_days, kb.VdCB.filter(F.action == "perm"))
async def cb_plan_permanent(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await _ask_plan_price(call, app, state, 0)


@router.message(VendorForm.plan_price, F.text, NOT_COMMAND)
async def msg_plan_price(message: Message, app: App, state: FSMContext) -> None:
    usd = rates.parse_usd(message.text)
    if usd is not None:
        rate = int(await app.settings.get(K.USD_RATE) or 0)
        price = rates.toman_from_usd(usd, rate, int(await app.settings.get(K.USD_PRICE_STEP) or 1000))
    else:
        price = parse_int(message.text)
    if price is None or not MIN_PRICE <= price <= MAX_PRICE:
        await render(message, app, _with_note(t.ERR_PRICE, t.ASK_PLAN_PRICE), kb.vd_step())
        return
    data = await state.update_data(vp_price=price, vp_usd=str(usd) if usd is not None else None)
    await state.set_state(VendorForm.plan_confirm)
    price_text = f"{rates.format_usd(usd)} (≈ {money(price)})" if usd is not None else money(price)
    text = t.PLAN_SUMMARY.format(title=esc(data["vp_title"]), kind=kb.kind(data["vp_days"]), price=price_text)
    await render(message, app, text, kb.vd_confirm())


# ---------------------------------------------------------------------------- confirm (issue / plan)


@router.callback_query(kb.VdCB.filter(F.action == "ok"))
async def cb_ok(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    current = await state.get_state()
    data = await state.get_data()
    await state.clear()
    if current == VendorForm.confirm.state and "vd_bot" in data:
        item = await bl.issue(
            app, session, bot_id=data["vd_bot"], days=data["vd_days"], deadline_days=data["vd_deadline"],
            admin_id=call.from_user.id, note=data.get("vd_note"),
        )
        await session.commit()
        await render(call, app, t.ISSUED, kb.vd_back())
        markup = (
            Kb()
            .row(green(t.BTN_DOWNLOAD_HOST_ZIP, kb.VdCB(action="hostpkg", id=item.id)))
            .row(blue(t.BTN_VD_HOST_GUIDE, kb.VdCB(action="hostguide", id=item.id)))
            .markup()
        )
        await call.bot.send_message(call.from_user.id, delivery_text(app, item), reply_markup=markup)  # ready to forward
        return
    if current == VendorForm.plan_confirm.state and data.get("vp_title"):
        last = await session.scalar(select(func.coalesce(func.max(BotLicensePlan.sort_order), 0)))
        session.add(BotLicensePlan(
            title=data["vp_title"], days=data["vp_days"], price=data["vp_price"], sort_order=(last or 0) + 1,
            price_usd=Decimal(data["vp_usd"]) if data.get("vp_usd") else None,
        ))
        await session.flush()
        await show_plans(call, app, session, t.PLAN_SAVED)
        return
    await show_home(call, app, session)


# ---------------------------------------------------------------------------- issued list / card


@router.callback_query(kb.VdCB.filter(F.action == "issued"))
async def cb_issued(call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    if not _allowed(app, call):
        await _deny(call, app)
        return
    total = await session.scalar(select(func.count()).select_from(IssuedBotLicense)) or 0
    pages = max(1, math.ceil(total / PAGE))
    page = min(max(0, callback_data.id), pages - 1)
    rows = (
        await session.execute(select(IssuedBotLicense).order_by(IssuedBotLicense.id.desc()).offset(page * PAGE).limit(PAGE))
    ).scalars().all()
    text = t.ISSUED_LIST.format(count=total, page=page + 1, pages=pages) if total else t.ISSUED_EMPTY
    await render(call, app, text, kb.issued_list(list(rows), page, pages))


@router.callback_query(kb.VdCB.filter(F.action == "card"))
async def cb_card(call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    item = await session.get(IssuedBotLicense, callback_data.id)
    if item is None:
        await call.answer()
        return
    await show_card(call, app, session, item)


async def show_card(event: Event, app: App, session: AsyncSession, item: IssuedBotLicense, note: str = "") -> None:
    buyer = t.NONE
    if item.buyer_id:
        user = await session.get(User, item.buyer_id)
        buyer = f"{esc(user.full_name if user else '—')} (<code>{item.buyer_id}</code>)"
    tz = app.config.tz
    if item.revoked:
        state = t.ISSUED_STATE_REVOKED.format(reason=esc(item.revoke_reason or "—"))
    else:
        state = t.ISSUED_STATE_BOUND if item.bound_bot_id else t.ISSUED_STATE_NEW
    bound = t.NONE
    if item.bound_bot_id:
        name = f"@{esc(item.bound_username)} " if item.bound_username else ""
        bound = f"{name}<code>{item.bound_bot_id}</code>"
    text = t.ISSUED_CARD.format(
        id=item.id, state=state, kind=kb.kind(item.days),
        bot_id=f"<code>{item.bot_id}</code>" if item.bot_id else t.ANY_BOT, bound=bound,
        bound_at=jdatetime_str(item.bound_at, tz) if item.bound_at else t.NONE,
        last_check=jdatetime_str(item.last_check_at, tz) if item.last_check_at else t.NONE,
        ip=f"({esc(item.last_ip)})" if item.last_ip else "", downloads=item.downloads,
        created=jdatetime_str(item.created_at, tz), deadline=jdatetime_str(item.activate_before, tz),
        deadline_state=t.DEADLINE_OPEN if item.activate_before > bl.now() else t.DEADLINE_PASSED,
        buyer=buyer, note=esc(item.note or t.NONE), code=item.code,
        site=t.SITE_ON if item.site_enabled else t.SITE_OFF,
    )
    await render(event, app, _with_note(note, text), kb.issued_card(item))


@router.callback_query(kb.VdCB.filter(F.action.in_({"hostpkg", "hostguide"})))
async def cb_host_pkg_or_guide(call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    item = await session.get(IssuedBotLicense, callback_data.id)
    if item is None:
        await call.answer()
        return
    if callback_data.action == "hostguide":
        await call.bot.send_message(call.from_user.id, host_delivery_text(app, item))
        await call.answer()
        return
    await call.answer()
    ok = await send_host_package(app, call.bot, call.from_user.id, item, session)
    await session.commit()
    if not ok:
        await call.bot.send_message(call.from_user.id, t.HOST_PKG_ERROR)


@router.callback_query(kb.VdCB.filter(F.action.in_({"revoke", "unrevoke", "unbind"})))
async def cb_card_action(call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession,
                         state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    item = await session.get(IssuedBotLicense, callback_data.id)
    if item is None:
        await call.answer()
        return
    if callback_data.action == "revoke":
        await state.set_state(VendorForm.revoke_reason)
        await state.update_data(vd_card=item.id)
        await render(call, app, t.ASK_REVOKE_REASON, kb.vd_step(skip=True))
        return
    reactivated = False
    if callback_data.action == "unrevoke":
        item.revoked, item.revoke_reason, note, reactivated = False, None, t.ISSUED_UNREVOKED, True
    else:
        item.bound_bot_id, item.bound_username, item.bound_at, note = None, None, None, t.ISSUED_UNBOUND
    if item.service_id is not None:
        await bl.recompute_service(session, item.service_id)
    await session.commit()
    if reactivated and item.buyer_id:
        from app.services.notify import safe_send
        with contextlib.suppress(Exception):
            await safe_send(call.bot, item.buyer_id, t.UNREVOKED_NOTIFY)
    await show_card(call, app, session, item, note)


async def _revoke(event: Event, app: App, session: AsyncSession, state: FSMContext, reason: str | None) -> None:
    item_id = int((await state.get_data()).get("vd_card") or 0)
    await state.clear()
    item = await session.get(IssuedBotLicense, item_id)
    if item is None:
        await show_home(event, app, session)
        return
    item.revoked, item.revoke_reason = True, reason
    if item.service_id is not None:
        await bl.recompute_service(session, item.service_id)
    await session.commit()
    await _notify_buyer_revoked(event, item, reason)
    await show_card(event, app, session, item, t.ISSUED_REVOKED)


async def _notify_buyer_revoked(event: Event, item: IssuedBotLicense, reason: str | None) -> None:
    """Tell the buyer (in this seller's bot) their license was deactivated, with the reason."""
    if not item.buyer_id:
        return
    from app.services.notify import safe_send
    reason_line = t.REVOKED_REASON_LINE.format(reason=esc(reason)) if reason else ""
    with contextlib.suppress(Exception):
        await safe_send(event.bot, item.buyer_id, t.REVOKED_NOTIFY.format(reason=reason_line))


@router.message(VendorForm.revoke_reason, F.text, NOT_COMMAND)
async def msg_revoke_reason(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _revoke(message, app, session, state, (message.text or "").strip()[:300] or None)


@router.callback_query(VendorForm.revoke_reason, kb.VdCB.filter(F.action == "skip"))
async def cb_revoke_skip(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _revoke(call, app, session, state, None)


@router.callback_query(kb.VdCB.filter(F.action == "site"))
async def cb_card_site(call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession) -> None:
    """Toggle the website add-on for this license. The signed license check carries it to the bot."""
    if not _allowed(app, call):
        await _deny(call, app)
        return
    item = await session.get(IssuedBotLicense, callback_data.id)
    if item is None:
        await call.answer()
        return
    item.site_enabled = not item.site_enabled
    await session.commit()
    await show_card(call, app, session, item, t.ISSUED_SITE_ENABLED if item.site_enabled else t.ISSUED_SITE_DISABLED)


@router.callback_query(kb.VdCB.filter(F.action == "extend"))
async def cb_extend(call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession,
                    state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    item = await session.get(IssuedBotLicense, callback_data.id)
    if item is None or item.bound_bot_id is None:
        await call.answer(t.EXTEND_NOT_BOUND, show_alert=True)
        return
    await state.set_state(VendorForm.extend_days)
    await state.update_data(vd_card=item.id)
    await render(call, app, t.ASK_EXTEND_DAYS, kb.vd_step(permanent=True))


async def _extend(event: Event, app: App, session: AsyncSession, state: FSMContext, days: int) -> None:
    item_id = int((await state.get_data()).get("vd_card") or 0)
    await state.clear()
    item = await session.get(IssuedBotLicense, item_id)
    if item is None or item.bound_bot_id is None:
        await show_home(event, app, session)
        return
    admin_id = event.from_user.id if event.from_user else None
    await bl.issue(
        app, session, bot_id=item.bound_bot_id, days=days, deadline_days=30, admin_id=admin_id,
        note=f"تمدید ادمین برای #{item.id}", buyer_id=item.buyer_id, service_id=item.service_id, renewal=True,
    )
    await session.commit()
    await show_card(event, app, session, item, t.EXTENDED)


@router.message(VendorForm.extend_days, F.text, NOT_COMMAND)
async def msg_extend_days(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    days = parse_int(message.text)
    if days is None or not 1 <= days <= bl.MAX_DAYS:
        await render(message, app, _with_note(t.ERR_DAYS, t.ASK_EXTEND_DAYS), kb.vd_step(permanent=True))
        return
    await _extend(message, app, session, state, days)


@router.callback_query(VendorForm.extend_days, kb.VdCB.filter(F.action == "perm"))
async def cb_extend_permanent(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _extend(call, app, session, state, 0)


@router.callback_query(kb.VdCB.filter(F.action == "shopinfo"))
async def cb_shop_info(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await state.set_state(VendorForm.shop_info)
    current = str(await app.settings.get(K.BOT_SHOP_INFO) or "")
    await render(call, app, f"{t.ASK_SHOP_INFO}\n\n<blockquote>{esc(current)}</blockquote>", kb.vd_step())


@router.message(VendorForm.shop_info, F.text, NOT_COMMAND)
async def msg_shop_info(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    text = (message.html_text or "").strip()
    if not text or len(text) > 1500:
        await render(message, app, _with_note(t.ERR_NOTE.replace("200", "1500"), t.ASK_SHOP_INFO), kb.vd_step())
        return
    await state.clear()
    await app.settings.set(K.BOT_SHOP_INFO, text)
    await show_home(message, app, session, t.SHOP_INFO_SAVED)


# ---------------------------------------------------------------------------- creator login token


@router.callback_query(kb.VdCB.filter(F.action == "token"))
async def cb_token(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await state.clear()
    await state.set_state(VendorForm.token_bot)
    await render(call, app, t.ASK_TOKEN_BOT.format(minutes=bl.CREATOR_TOKEN_MINUTES), kb.vd_step(all_bots=True))


async def _send_token(event: Event, app: App, state: FSMContext, bot_id: int) -> None:
    await state.clear()
    user_id = event.from_user.id if event.from_user else 0
    token, info = bl.creator_token(app, user_id=user_id, bot_id=bot_id)
    scope = t.TOKEN_SCOPE_ALL if bot_id == 0 else t.TOKEN_SCOPE_BOT.format(bot_id=bot_id)
    text = t.TOKEN_READY.format(scope=scope, token=token, expires=jdatetime_str(info.expires_at, app.config.tz))
    await render(event, app, text, kb.vd_back())


@router.message(VendorForm.token_bot, F.text, NOT_COMMAND)
async def msg_token_bot(message: Message, app: App, state: FSMContext) -> None:
    if not _allowed(app, message):
        await state.clear()
        return
    bot_id = parse_bot_id(message.text)
    if bot_id is None:
        text = _with_note(t.ERR_BOT_ID, t.ASK_TOKEN_BOT.format(minutes=bl.CREATOR_TOKEN_MINUTES))
        await render(message, app, text, kb.vd_step(all_bots=True))
        return
    await _send_token(message, app, state, bot_id)


@router.callback_query(VendorForm.token_bot, kb.VdCB.filter(F.action == "token_all"))
async def cb_token_all(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await _send_token(call, app, state, 0)


@router.message(VendorForm.bot_id, NOT_COMMAND)
@router.message(VendorForm.days, NOT_COMMAND)
@router.message(VendorForm.deadline, NOT_COMMAND)
@router.message(VendorForm.note, NOT_COMMAND)
@router.message(VendorForm.token_bot, NOT_COMMAND)
@router.message(VendorForm.plan_title, NOT_COMMAND)
@router.message(VendorForm.plan_days, NOT_COMMAND)
@router.message(VendorForm.plan_price, NOT_COMMAND)
@router.message(VendorForm.revoke_reason, NOT_COMMAND)
@router.message(VendorForm.extend_days, NOT_COMMAND)
@router.message(VendorForm.shop_info, NOT_COMMAND)
async def msg_not_text(message: Message, app: App) -> None:
    await render(message, app, t.TEXT_ONLY, kb.vd_step())


# ---------------------------------------------------------------------------- delete a code


@router.callback_query(kb.VdCB.filter(F.action == "del"))
async def cb_delete(call: CallbackQuery, callback_data: kb.VdCB, app: App) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await render(call, app, t.ISSUED_DELETE_ASK.format(id=callback_data.id), kb.issued_delete(callback_data.id))


@router.callback_query(kb.VdCB.filter(F.action == "del_ok"))
async def cb_delete_ok(call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    item = await session.get(IssuedBotLicense, callback_data.id)
    if item is None:
        await show_home(call, app, session)
        return
    service_id = item.service_id
    await session.delete(item)
    await session.flush()
    if service_id is not None:
        from app.db.enums import ServiceStatus

        service = await bl.recompute_service(session, service_id)
        if service is not None and not await bl.service_codes(session, service_id):
            service.status = ServiceStatus.SUSPENDED.value
    await session.commit()
    await show_home(call, app, session, t.ISSUED_DELETED.format(id=callback_data.id))


# ---------------------------------------------------------------------------- license server address


async def show_address(event: Event, app: App, note: str = "") -> None:
    custom = str(await app.settings.get(K.LICENSE_PUBLIC_URL) or "")
    ip = str(await app.settings.get(K.LICENSE_DETECTED_IP) or "")
    await licserver.load_public_url(app)
    command = licserver.install_command(app)
    text = t.VD_ADDRESS.format(
        command=t.VD_COMMAND.format(command=esc(command)) if command else t.VD_COMMAND_UNSET,
        custom=f"<code>{esc(custom)}</code>" if custom else t.NONE,
        ip=f"<code>{esc(ip)}</code>" if ip else t.NONE,
        configured=f"<code>{esc(app.config.license_public_url)}</code>" if app.config.license_public_url else t.NONE,
    )
    await render(event, app, _with_note(note, text), kb.vd_address(bool(custom)))


@router.callback_query(kb.VdCB.filter(F.action == "addr"))
async def cb_address(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await show_address(call, app)


@router.callback_query(kb.VdCB.filter(F.action == "addr_set"))
async def cb_address_set(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await state.set_state(VendorForm.address)
    await render(call, app, t.ASK_VD_ADDRESS.format(port=app.config.license_server_port),
                 kb.vd_step())


def address_url(app: App, text: str | None) -> str | None:
    """A domain without scheme/port gets the license server port; full URLs are kept as given."""
    value = (text or "").strip()
    url = bl.normalize_server(value)
    if url is None:
        return None
    if "://" not in value and ":" not in value.split("/")[0]:
        url = f"{url}:{app.config.license_server_port}"
    return url


@router.message(VendorForm.address, F.text, NOT_COMMAND)
async def msg_address(message: Message, app: App, state: FSMContext) -> None:
    if not _allowed(app, message):
        await state.clear()
        return
    url = address_url(app, message.text)
    if url is None:
        await render(message, app, f"{t.SERVER_INVALID}\n\n{t.ASK_VD_ADDRESS.format(port=app.config.license_server_port)}",
                     kb.vd_step())
        return
    await state.clear()
    await app.settings.set(K.LICENSE_PUBLIC_URL, url)
    await show_address(message, app, t.VD_ADDRESS_SAVED)


@router.callback_query(kb.VdCB.filter(F.action == "addr_clear"))
async def cb_address_clear(call: CallbackQuery, app: App) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await app.settings.set(K.LICENSE_PUBLIC_URL, "")
    await show_address(call, app, t.VD_ADDRESS_CLEARED)


@router.callback_query(kb.VdCB.filter(F.action == "addr_detect"))
async def cb_address_detect(call: CallbackQuery, app: App) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    ip, _ = await licserver.refresh_public_ip(app)
    await show_address(call, app, t.VD_ADDRESS_DETECTED.format(ip=ip) if ip else t.VD_ADDRESS_FAILED)


# ---------------------------------------------------------------------------- downstream admin relay requests


async def _show_relays(event: Event, app: App, note: str = "") -> None:
    from app.ui.buttons import red

    reqs = await app.settings.get(K.VENDOR_RELAY_REQUESTS) or {}
    items = [dict(v) for v in reqs.values() if isinstance(v, dict)]
    items.sort(key=lambda x: int(x.get("id") or 0), reverse=True)
    if not items:
        await render(event, app, _with_note(note, "📥 <b>درخواست‌های لایسنس ادمین‌ها</b>\n\nدرخواستی ثبت نشده است."), kb.vd_back())
        return
    builder = Kb()
    lines: list[str] = ["📥 <b>درخواست‌های لایسنس ادمین‌ها</b>\n"]
    for item in items[:10]:
        rid = int(item.get("id") or 0)
        st = str(item.get("status") or "awaiting_payment")
        icon = {"awaiting_payment": "⏳", "issued": "✅", "rejected": "❌"}.get(st, "•")
        bot_tag = f"@{esc(item['bot_username'])}" if item.get("bot_username") else f"<code>{item.get('bot_id')}</code>"
        amt = int(item.get("amount") or 0)
        cost_txt = money(amt) if amt > 0 else "طبق توافق"
        lines.append(
            f"{icon} #{rid} · ادمین: {bot_tag} · {kb.kind(int(item.get('days') or 0))} · هزینه: {cost_txt}"
        )
        if st == "awaiting_payment":
            builder.row(
                green(f"✅ تایید و صدور #{rid}", kb.VdCB(action="relay_ok", id=rid)),
                red(f"❌ رد #{rid}", kb.VdCB(action="relay_no", id=rid)),
            )
    builder.back(kb.VdCB(action="home"), t.BTN_VD_BACK)
    await render(event, app, _with_note(note, "\n".join(lines)), builder.markup())


@router.callback_query(kb.VdCB.filter(F.action == "relays"))
async def cb_relays(call: CallbackQuery, app: App) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    await _show_relays(call, app)


@router.callback_query(kb.VdCB.filter(F.action == "relay_ok"))
async def cb_relay_approve(call: CallbackQuery, callback_data: kb.VdCB, app: App, session: AsyncSession) -> None:
    """One-click approve payment & issue a new signed license for a downstream admin's customer."""
    if not _allowed(app, call):
        await _deny(call, app)
        return
    reqs = dict(await app.settings.get(K.VENDOR_RELAY_REQUESTS) or {})
    entry = reqs.get(str(callback_data.id))
    if not isinstance(entry, dict):
        await call.answer("درخواست یافت نشد.", show_alert=True)
        return
    if entry.get("status") == "issued":
        await call.answer("این درخواست قبلاً صادر شده است.", show_alert=True)
        await _show_relays(call, app)
        return
    days = int(entry.get("days") or 30)
    note = f"Relay #{callback_data.id} (bot {entry.get('bot_id')})"
    item = await bl.issue(
        app, session, bot_id=0, days=days, deadline_days=7,
        admin_id=call.from_user.id if call.from_user else None,
        note=note,
    )
    await session.commit()
    await licserver.load_public_url(app)
    entry["status"] = "issued"
    entry["license_code"] = item.code
    entry["install_command"] = licserver.install_command(app)
    reqs[str(callback_data.id)] = entry
    await app.settings.set(K.VENDOR_RELAY_REQUESTS, reqs)
    bot_tag = f"@{esc(entry['bot_username'])}" if entry.get("bot_username") else f"<code>{entry.get('bot_id')}</code>"
    cust_name = esc(str(entry.get("customer_name") or entry.get("customer_id") or "—"))
    cust_id = int(entry.get("customer_id") or 0)
    amt = int(entry.get("amount") or 0)
    paid = int(entry.get("customer_paid") or 0)
    issued_when = jdatetime_str(item.created_at, app.config.tz)
    detail = (
        f"✅ <b>درخواست #{callback_data.id} تایید و لایسنس صادر شد</b>\n\n"
        f"🤖 ربات ادمین: {bot_tag} (<code>{entry.get('bot_id')}</code>)\n"
        f"👤 مشتری نهایی: {cust_name} (<code>{cust_id}</code>)\n"
        f"⏳ مدت اعتبار: <b>{kb.kind(days)}</b>\n"
        f"💰 هزینه همکار: {money(amt) if amt > 0 else 'طبق توافق'} · پرداختی مشتری: {money(paid)}\n"
        f"📅 زمان صدور: {issued_when}\n\n"
        f"🔑 کد لایسنس:\n<code>{esc(item.code)}</code>"
    )
    markup = Kb().row(green("📋 کپی کد لایسنس", copy_text=item.code)).back(kb.VdCB(action="relays"), t.BTN_VD_BACK).markup()
    await render(call, app, detail, markup)


@router.callback_query(kb.VdCB.filter(F.action == "relay_no"))
async def cb_relay_reject(call: CallbackQuery, callback_data: kb.VdCB, app: App) -> None:
    if not _allowed(app, call):
        await _deny(call, app)
        return
    reqs = dict(await app.settings.get(K.VENDOR_RELAY_REQUESTS) or {})
    entry = reqs.get(str(callback_data.id))
    if not isinstance(entry, dict):
        await call.answer("درخواست یافت نشد.", show_alert=True)
        return
    entry["status"] = "rejected"
    entry["reject_reason"] = "توسط سازنده رد شد."
    reqs[str(callback_data.id)] = entry
    await app.settings.set(K.VENDOR_RELAY_REQUESTS, reqs)
    await _show_relays(call, app, f"❌ درخواست #{callback_data.id} رد شد.")
