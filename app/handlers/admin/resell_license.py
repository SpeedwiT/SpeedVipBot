"""Downstream admin bot-license reselling panel (`section='resell_license'`).

Allows any admin bot (without `LICENSE_SIGNING_KEY`) to create, toggle, and delete `BotLicensePlan`
resale plans, edit the shop description, and manage customer orders with «📤 ارسال به سازنده» and
«🔄 بررسی و تحویل خودکار» (reusing `BlRelayCB` in `app.handlers.user.botshop`).
"""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import BotLicensePlan
from app.filters import IsAdmin
from app.keyboards import botlicense as bl_kb
from app.keyboards.common import AdminCB
from app.services import botlicense as bl
from app.services import relay
from app.services.settings import K
from app.texts import botlicense as t
from app.texts import common
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.text import esc, fit, money, parse_int

router = Router(name="admin.resell_license")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
MIN_PRICE, MAX_PRICE = 1_000, 10_000_000_000
Event = Message | CallbackQuery


class RlCB(CallbackData, prefix="rl"):
    """action: home | plans | add | perm | ok | plan | toggle | del | del_ok | orders | info | cancel."""

    action: str
    id: int = 0


class ResellPlanForm(StatesGroup):
    title = State()
    days = State()
    price = State()
    confirm = State()
    info = State()


def _with_note(note: str, text: str) -> str:
    return f"{note}\n\n{text}" if note else text


def _home_kb(pending: int) -> object:
    orders_label = f"سفارش‌های مشتریان ({pending}) 📥" if pending else "سفارش‌های مشتریان 📥"
    return (
        Kb()
        .row(green("پلن‌های فروش 📦", RlCB(action="plans")), (green if pending else blue)(orders_label, RlCB(action="orders")))
        .row(blue("متن صفحه خرید 📝", RlCB(action="info")))
        .back(AdminCB(section="home"))
        .markup()
    )


async def show_home(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    plans_count = int(await session.scalar(select(func.count()).select_from(BotLicensePlan)) or 0)
    active_count = int(
        await session.scalar(
            select(func.count()).select_from(BotLicensePlan).where(BotLicensePlan.is_active.is_(True))
        )
        or 0
    )
    orders = await relay.list_relay_orders(app)
    pending = sum(1 for o in orders if o.get("status") in ("pending", "sent"))
    text = (
        "🤖 <b>فروش لایسنس ربات (نمایندگی)</b>\n\n"
        f"📦 پلن‌های فعال: <b>{active_count}</b> از {plans_count}\n"
        f"📥 سفارش‌های در انتظار: <b>{pending}</b>\n\n"
        "وقتی مشتری یکی از پلن‌ها را خریداری و پرداخت کند، سفارش با دکمه "
        "<b>«📤 ارسال به سازنده»</b> برای شما نمایش داده می‌شود. پس از پرداخت هزینه به سازنده "
        "و تایید او، لایسنس به‌صورت خودکار صادر و تحویل مشتری می‌گردد."
    )
    await render(event, app, _with_note(note, text), _home_kb(pending))


@router.callback_query(AdminCB.filter(F.section == "resell_license"))
@router.callback_query(RlCB.filter(F.action.in_({"home", "cancel"})))
async def cb_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_home(call, app, session)


# ---------------------------------------------------------------------------- plans


async def show_plans(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    items = list(
        (await session.execute(select(BotLicensePlan).order_by(BotLicensePlan.sort_order, BotLicensePlan.id)))
        .scalars()
        .all()
    )
    kb = Kb()
    for p in items:
        mark = "✅ " if p.is_active else "⏸ "
        label = fit(f"{mark}{fit(p.title, 12)} · {p.price:,} ت", 32)
        kb.row(blue(label, RlCB(action="plan", id=p.id)))
    kb.row(green("➕ افزودن پلن جدید", RlCB(action="add")))
    kb.back(RlCB(action="home"))
    body = (
        "📦 <b>پلن‌های فروش لایسنس ربات</b>\n\n"
        + ("برای مدیریت یا حذف هر پلن روی آن بزنید 👇" if items else "هنوز پلنی ثبت نشده است. اولین پلن را اضافه کنید 👇")
    )
    await render(event, app, _with_note(note, body), kb.markup())


@router.callback_query(RlCB.filter(F.action == "plans"))
async def cb_plans(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_plans(call, app, session)


@router.callback_query(RlCB.filter(F.action == "add"))
async def cb_add_plan(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(ResellPlanForm.title)
    await render(
        call, app,
        "📦 <b>افزودن پلن فروش لایسنس</b> · مرحله 1 از 3\n\nنام پلن را بنویسید (مثلاً «لایسنس یک ماهه»):",
        Kb().cancel(RlCB(action="plans")).markup(),
    )


@router.message(ResellPlanForm.title, F.text, NOT_COMMAND)
async def msg_plan_title(message: Message, app: App, state: FSMContext) -> None:
    title = " ".join((message.text or "").split())
    if not title or len(title) > 64:
        await render(
            message, app,
            "❗️ نام پلن باید بین ۱ تا ۶۴ کاراکتر باشد. دوباره بنویسید:",
            Kb().cancel(RlCB(action="plans")).markup(),
        )
        return
    await state.update_data(rl_title=title)
    await state.set_state(ResellPlanForm.days)
    await render(
        message, app,
        "⏳ <b>مدت اعتبار پلن</b> · مرحله 2 از 3\n\nمدت را به روز وارد کنید (مثلاً 30، 90، 365) یا روی دکمه «دائمی» بزنید:",
        Kb().row(blue("دائمی ♾", RlCB(action="perm"))).cancel(RlCB(action="plans")).markup(),
    )


async def _ask_price(event: Event, app: App, state: FSMContext, days: int) -> None:
    await state.update_data(rl_days=days)
    await state.set_state(ResellPlanForm.price)
    await render(
        event, app,
        "💰 <b>قیمت فروش به مشتری</b> · مرحله 3 از 3\n\nقیمت را به تومان وارد کنید (مثلاً <code>450000</code>):",
        Kb().cancel(RlCB(action="plans")).markup(),
    )


@router.message(ResellPlanForm.days, F.text, NOT_COMMAND)
async def msg_plan_days(message: Message, app: App, state: FSMContext) -> None:
    days = parse_int(message.text)
    if days is None or not 0 <= days <= bl.MAX_DAYS:
        await render(
            message, app,
            f"❗️ عدد روز نامعتبر است (0 تا {bl.MAX_DAYS}). دوباره وارد کنید:",
            Kb().row(blue("دائمی ♾", RlCB(action="perm"))).cancel(RlCB(action="plans")).markup(),
        )
        return
    await _ask_price(message, app, state, days)


@router.callback_query(ResellPlanForm.days, RlCB.filter(F.action == "perm"))
async def cb_plan_perm(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await _ask_price(call, app, state, 0)


@router.message(ResellPlanForm.price, F.text, NOT_COMMAND)
async def msg_plan_price(message: Message, app: App, state: FSMContext) -> None:
    price = parse_int(message.text)
    if price is None or not MIN_PRICE <= price <= MAX_PRICE:
        await render(
            message, app,
            f"❗️ قیمت نامعتبر است (بین {money(MIN_PRICE)} تا {money(MAX_PRICE)}). دوباره وارد کنید:",
            Kb().cancel(RlCB(action="plans")).markup(),
        )
        return
    data = await state.update_data(rl_price=price)
    await state.set_state(ResellPlanForm.confirm)
    text = (
        "🧾 <b>تایید پلن فروش لایسنس</b>\n\n"
        f"📦 نام: <b>{esc(data['rl_title'])}</b>\n"
        f"⏳ مدت: {bl_kb.kind(int(data['rl_days']))}\n"
        f"💰 قیمت: <b>{money(price)}</b>"
    )
    await render(
        message, app, text,
        Kb().row(green("✅ تایید و ذخیره", RlCB(action="ok"))).cancel(RlCB(action="plans")).markup(),
    )


@router.callback_query(ResellPlanForm.confirm, RlCB.filter(F.action == "ok"))
async def cb_plan_save(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    if not data.get("rl_title"):
        await show_plans(call, app, session)
        return
    last = int(await session.scalar(select(func.coalesce(func.max(BotLicensePlan.sort_order), 0))) or 0)
    session.add(
        BotLicensePlan(
            title=str(data["rl_title"]),
            days=int(data.get("rl_days") or 0),
            price=int(data["rl_price"]),
            sort_order=last + 1,
            is_active=True,
        )
    )
    await session.flush()
    await show_plans(call, app, session, "✅ پلن جدید با موفقیت ثبت شد و در «خرید ربات» نمایش داده می‌شود.")


async def _show_plan_card(event: Event, app: App, plan: BotLicensePlan, note: str = "") -> None:
    text = (
        f"📦 <b>{esc(plan.title)}</b>\n\n"
        f"📌 وضعیت: {'✅ فعال' if plan.is_active else '⏸ غیرفعال'}\n"
        f"⏳ مدت اعتبار: {bl_kb.kind(plan.days)}\n"
        f"💰 قیمت فروش: <b>{money(plan.price)}</b>"
    )
    markup = (
        Kb()
        .row(
            blue("✏️ ویرایش نام", RlCB(action="edit_title", id=plan.id)),
            blue("📅 ویرایش روز", RlCB(action="edit_days", id=plan.id)),
        )
        .row(
            blue("💰 ویرایش قیمت", RlCB(action="edit_price", id=plan.id)),
            blue("⏸ غیرفعال کردن" if plan.is_active else "✅ فعال کردن", RlCB(action="toggle", id=plan.id)),
        )
        .row(red("🗑 حذف پلن", RlCB(action="del", id=plan.id)))
        .back(RlCB(action="plans"))
        .markup()
    )
    await render(event, app, _with_note(note, text), markup)


from aiogram.fsm.state import State, StatesGroup


class ResellPlanEditForm(StatesGroup):
    value = State()


@router.callback_query(RlCB.filter(F.action.in_({"edit_title", "edit_days", "edit_price"})))
async def cb_rl_plan_edit(
    call: CallbackQuery, callback_data: RlCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    plan = await session.get(BotLicensePlan, callback_data.id)
    if plan is None:
        await show_plans(call, app, session)
        return
    field = callback_data.action.removeprefix("edit_")
    prompts = {
        "title": f"✏️ نام جدید پلن را بنویسید (فعلی: <b>{esc(plan.title)}</b>):",
        "days": f"📅 مدت جدید به روز را وارد کنید (۰ = دائمی، فعلی: <b>{plan.days}</b>):",
        "price": f"💰 قیمت جدید به تومان را وارد کنید (فعلی: <b>{plan.price:,}</b>):",
    }
    await state.set_state(ResellPlanEditForm.value)
    await state.update_data(rl_edit_pid=plan.id, rl_edit_field=field)
    await render(call, app, prompts[field], Kb().cancel(RlCB(action="plan", id=plan.id)).markup())


@router.message(ResellPlanEditForm.value, F.text, NOT_COMMAND)
async def msg_rl_plan_edit(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    pid = int(data.get("rl_edit_pid") or 0)
    field = str(data.get("rl_edit_field") or "")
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
        if price is None or not MIN_PRICE <= price <= MAX_PRICE:
            await render(message, app, f"❗️ قیمت نامعتبر است (بین {money(MIN_PRICE)} تا {money(MAX_PRICE)}).")
            return
        plan.price = price
    await state.clear()
    await session.flush()
    await _show_plan_card(message, app, plan, "✅ پلن با موفقیت ویرایش شد.")


@router.callback_query(RlCB.filter(F.action == "plan"))
async def cb_plan_card(call: CallbackQuery, callback_data: RlCB, app: App, session: AsyncSession) -> None:
    plan = await session.get(BotLicensePlan, callback_data.id)
    if plan is None:
        await show_plans(call, app, session)
        return
    await _show_plan_card(call, app, plan)


@router.callback_query(RlCB.filter(F.action == "toggle"))
async def cb_plan_toggle(call: CallbackQuery, callback_data: RlCB, app: App, session: AsyncSession) -> None:
    plan = await session.get(BotLicensePlan, callback_data.id)
    if plan is None:
        await show_plans(call, app, session)
        return
    plan.is_active = not plan.is_active
    await session.flush()
    await _show_plan_card(call, app, plan, "✅ وضعیت پلن تغییر کرد.")


@router.callback_query(RlCB.filter(F.action == "del"))
async def cb_plan_del(call: CallbackQuery, callback_data: RlCB, app: App, session: AsyncSession) -> None:
    plan = await session.get(BotLicensePlan, callback_data.id)
    if plan is None:
        await show_plans(call, app, session)
        return
    await render(
        call, app,
        f"🗑 پلن «<b>{esc(plan.title)}</b>» حذف شود؟",
        Kb().row(red("بله، حذف شود 🗑", RlCB(action="del_ok", id=plan.id))).cancel(RlCB(action="plan", id=plan.id)).markup(),
    )


@router.callback_query(RlCB.filter(F.action == "del_ok"))
async def cb_plan_del_ok(call: CallbackQuery, callback_data: RlCB, app: App, session: AsyncSession) -> None:
    plan = await session.get(BotLicensePlan, callback_data.id)
    if plan is not None:
        await session.delete(plan)
        await session.flush()
    await show_plans(call, app, session, "🗑 پلن حذف شد.")


# ---------------------------------------------------------------------------- customer orders


@router.callback_query(RlCB.filter(F.action == "orders"))
async def cb_orders(call: CallbackQuery, app: App) -> None:
    orders = await relay.list_relay_orders(app)
    if not orders:
        await render(
            call, app,
            "📥 <b>سفارش‌های لایسنس مشتریان</b>\n\nهنوز سفارشی ثبت نشده است.",
            Kb().back(RlCB(action="home")).markup(),
        )
        return
    builder = Kb()
    lines = ["📥 <b>سفارش‌های لایسنس مشتریان</b>\n"]
    for o in orders[:10]:
        sid = int(o.get("service_id") or 0)
        st = str(o.get("status") or "pending")
        icon = {"pending": "🟡", "sent": "⏳", "delivered": "✅", "rejected": "❌"}.get(st, "•")
        lines.append(
            f"{icon} سفارش #{sid} · {esc(str(o.get('customer_name') or o.get('customer_id')))} · "
            f"{bl_kb.kind(int(o.get('days') or 0))} · {money(int(o.get('customer_paid') or 0))}"
        )
        if st == "pending":
            builder.row(green(f"📤 ارسال #{sid} به سازنده", bl_kb.BlRelayCB(action="send", id=sid)))
        elif st == "sent":
            builder.row(blue(f"🔄 بررسی و تحویل خودکار #{sid}", bl_kb.BlRelayCB(action="poll", id=sid)))
    builder.back(RlCB(action="home"))
    await render(call, app, "\n".join(lines), builder.markup())


# ---------------------------------------------------------------------------- shop text


@router.callback_query(RlCB.filter(F.action == "info"))
async def cb_shop_info(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(ResellPlanForm.info)
    current = str(await app.settings.get(K.BOT_SHOP_INFO) or "")
    await render(
        call, app,
        f"📝 متن توضیح صفحه «خرید ربات» را ارسال کنید:\n\n<blockquote>{esc(current)}</blockquote>",
        Kb().cancel(RlCB(action="home")).markup(),
    )


@router.message(ResellPlanForm.info, F.text, NOT_COMMAND)
async def msg_shop_info(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    text = (message.html_text or "").strip()
    if not text or len(text) > 1500:
        await render(message, app, common.SEND_TEXT, Kb().cancel(RlCB(action="home")).markup())
        return
    await state.clear()
    await app.settings.set(K.BOT_SHOP_INFO, text)
    await show_home(message, app, session, "✅ متن صفحه خرید ذخیره شد.")
