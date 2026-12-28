"""Admin: create, edit, and organize custom main-menu buttons, nested categories/subcategories,
multimedia content (any file type/extension), and inline glass buttons (URL / copy / alert / WebApp)."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from html import escape as esc
from typing import Any

from aiogram import F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.core.context import App
from app.filters import IsAdmin
from app.keyboards.common import AdminCB

NOT_COMMAND = ~F.text.startswith("/")
from app.services import custom_buttons as cb_svc
from app.services.rates import toman_from_usd
from app.services.settings import K
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.text import fit, money, parse_int

router = Router(name="admin.custom_buttons")
router.callback_query.filter(IsAdmin())
router.message.filter(IsAdmin())


class CmbCB(CallbackData, prefix="cmb"):
    """action: list | view | add | toggle | del | del_ok | edit | color | layout | content | content_clear |
    glass | g_add | g_kind | g_view | g_edit | g_color | g_layout | g_del | skip_emoji"""

    action: str
    id: int = 0
    arg: str = ""
    sub: int = 0


class CmbStates(StatesGroup):
    add_title = State()
    add_emoji = State()
    edit_title = State()
    edit_emoji = State()
    edit_price = State()
    edit_price_usd = State()
    edit_content = State()
    g_label = State()
    g_value = State()
    g_emoji = State()
    g_edit_label = State()
    g_edit_value = State()
    g_edit_emoji = State()


async def show_list(event: CallbackQuery | Message, app: App, parent_id: int = 0, note: str = "") -> None:
    nodes = await cb_svc.list_nodes(app, parent_id=parent_id or None)
    kb = Kb()
    for node in nodes:
        mark = "✅" if node.get("is_active", True) else "⏸"
        cc = await cb_svc.children_count(app, int(node["id"]))
        gc = len(node.get("glass_buttons") or [])
        extra = f" ({cc} دسته · {gc} کلید)" if (cc or gc) else ""
        label = fit(f"{mark} {cb_svc.node_label(node)}{extra}", 38)
        kb.row(blue(label, CmbCB(action="view", id=int(node["id"]))))
    add_label = "➕ افزودن زیردسته جدید" if parent_id else "➕ ایجاد دکمه جدید"
    kb.row(green(add_label, CmbCB(action="add", id=parent_id)))
    back = CmbCB(action="view", id=parent_id) if parent_id else AdminCB(section="menu")
    kb.back(back)

    if parent_id:
        parent = await cb_svc.get_node(app, parent_id)
        p_title = esc(parent["title"]) if parent else ""
        header = f"📁 <b>زیردسته‌های «{p_title}»</b>"
    else:
        header = "🧩 <b>مدیریت دکمه‌های سفارشی منو</b>"
    body = f"{header}\n\n{note}" if note else f"{header}\n\nدکمه یا دسته مورد نظر را انتخاب کنید:"
    await render(event, app, body, kb.markup())


async def show_card(event: CallbackQuery | Message, app: App, node_id: int, note: str = "") -> None:
    node = await cb_svc.get_node(app, node_id)
    if node is None:
        await show_list(event, app, 0, "❗️ دکمه پیدا نشد.")
        return
    parent_id = int(node.get("parent_id") or 0)
    cc = await cb_svc.children_count(app, node_id)
    gc = len(node.get("glass_buttons") or [])
    contents = cb_svc.node_contents(node)
    if contents:
        last = contents[-1]
        mtype = str(last.get("media_type") or "")
        m_label = f"<b>{len(contents)} مورد</b> (آخرین: {cb_svc.MEDIA_LABELS.get(mtype, mtype)})"
    else:
        m_label = "خالی (ثبت نشده)"

    price = await cb_svc.resolve_node_price(app, node)
    price_usd = node.get("price_usd")
    if price_usd not in (None, "", 0, "0"):
        price_txt = f"<b>${esc(str(price_usd))}</b> (≈ <b>{money(price)}</b>)"
    elif price > 0:
        price_txt = f"<b>{money(price)}</b>"
    else:
        price_txt = "رایگان (بدون اشتراک)"
    sub_type = "monthly" if str(node.get("sub_type") or "once") == "monthly" else "once"
    sub_txt = "📅 ماهانه (۳۰ روزه)" if sub_type == "monthly" else "🔓 یکبار پرداخت (دائمی)"
    color_name = cb_svc.COLORS.get(str(node.get("color") or "blue"), ("🔵 آبی",))[0]
    layout_name = cb_svc.LAYOUTS.get(str(node.get("layout") or "half"), "کنار هم (۲ ستونه)")
    emoji_info = "✨ پریمیوم (فعال)" if node.get("custom_emoji_id") else (esc(node.get("emoji") or "ندارد"))
    state_txt = "✅ فعال" if node.get("is_active", True) else "⏸ غیرفعال"

    text = (
        f"🧩 <b>{esc(node['title'])}</b>\n\n"
        f"• وضعیت: {state_txt}\n"
        f"• مبلغ اشتراک: {price_txt}\n"
        f"• نوع اشتراک: {sub_txt}\n"
        f"• ایموجی: {emoji_info}\n"
        f"• رنگ دکمه: {color_name}\n"
        f"• نوع چیدمان: {layout_name}\n"
        f"• محتوای صفحه: {m_label}\n"
        f"• زیردسته‌ها: <b>{cc}</b> مورد\n"
        f"• کلیدهای شیشه‌ای: <b>{gc}</b> مورد"
    )
    if note:
        text = f"{note}\n\n{text}"

    kb = (
        Kb()
        .row(
            blue("✏️ ویرایش نام", CmbCB(action="edit", id=node_id, arg="title")),
            blue("✨ ایموجی / پریمیوم", CmbCB(action="edit", id=node_id, arg="emoji")),
        )
        .row(
            blue("💰 مبلغ اشتراک", CmbCB(action="edit", id=node_id, arg="price")),
            blue(f"⏱ نوع: {'ماهانه' if sub_type == 'monthly' else 'یکبار پرداخت'}", CmbCB(action="sub_type", id=node_id)),
        )
        .row(
            blue(f"🎨 رنگ: {color_name}", CmbCB(action="color", id=node_id)),
            blue(f"📐 {layout_name.split()[0]}", CmbCB(action="layout", id=node_id)),
        )
        .row(
            blue(f"📄 محتوا ({len(contents)})", CmbCB(action="content", id=node_id)),
            blue(f"🔘 کلید شیشه‌ای ({gc})", CmbCB(action="glass", id=node_id)),
        )
        .row(
            blue(f"📁 زیردسته‌ها ({cc})", CmbCB(action="list", id=node_id)),
            green("➕ افزودن زیردسته", CmbCB(action="add", id=node_id)),
        )
        .row(
            blue("🔀 تغییر دسته", CmbCB(action="move", id=node_id)),
        )
        .row(
            blue("⏸ غیرفعال" if node.get("is_active", True) else "✅ فعال کردن", CmbCB(action="toggle", id=node_id)),
            red("🗑 حذف", CmbCB(action="del", id=node_id)),
        )
        .back(CmbCB(action="list", id=parent_id))
    )
    await render(event, app, text, kb.markup())


@router.callback_query(CmbCB.filter(F.action == "list"))
async def cb_list(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_list(call, app, int(callback_data.id or 0))


@router.callback_query(CmbCB.filter(F.action == "view"))
async def cb_view(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_card(call, app, int(callback_data.id or 0))


@router.callback_query(CmbCB.filter(F.action == "move"))
async def cb_move(call: CallbackQuery, callback_data: CmbCB, app: App) -> None:
    node_id = int(callback_data.id or 0)
    node = await cb_svc.get_node(app, node_id)
    if node is None:
        await show_list(call, app, 0)
        return
    blocked = await cb_svc.descendant_ids(app, node_id)
    cur_pid = int(node.get("parent_id") or 0)
    kb = Kb()
    kb.row(green("✅ منوی اصلی (ریشه)" if cur_pid == 0 else "🏠 منوی اصلی (ریشه)", CmbCB(action="move_set", id=node_id, sub=0)))
    for other in await cb_svc.load_all(app):
        oid = int(other.get("id") or 0)
        if oid in blocked:
            continue
        mark = "✅ " if oid == cur_pid else ""
        kb.row(blue(fit(f"{mark}📁 {other['title']}", 36), CmbCB(action="move_set", id=node_id, sub=oid)))
    kb.back(CmbCB(action="view", id=node_id))
    await render(call, app, f"🔀 <b>انتقال / تغییر دسته «{esc(node['title'])}»</b>\n\nمقصد جدید را انتخاب کنید:", kb.markup())


@router.callback_query(CmbCB.filter(F.action == "move_set"))
async def cb_move_set(call: CallbackQuery, callback_data: CmbCB, app: App) -> None:
    node_id = int(callback_data.id or 0)
    target_pid = int(callback_data.sub or 0)
    blocked = await cb_svc.descendant_ids(app, node_id)
    if target_pid and target_pid in blocked:
        await call.answer("❗️ نمی‌توانید یک دسته را به خودش یا زیرمجموعه‌اش منتقل کنید.", show_alert=True)
        return
    await cb_svc.update_node(app, node_id, parent_id=(target_pid or None))
    await show_card(call, app, node_id, "✅ دسته‌بندی با موفقیت تغییر یافت.")


@router.callback_query(CmbCB.filter(F.action == "toggle"))
async def cb_toggle(call: CallbackQuery, callback_data: CmbCB, app: App) -> None:
    node = await cb_svc.get_node(app, callback_data.id)
    if node is None:
        await show_list(call, app, 0)
        return
    await cb_svc.update_node(app, callback_data.id, is_active=not bool(node.get("is_active", True)))
    await show_card(call, app, callback_data.id)


@router.callback_query(CmbCB.filter(F.action == "color"))
async def cb_color(call: CallbackQuery, callback_data: CmbCB, app: App) -> None:
    node = await cb_svc.get_node(app, callback_data.id)
    if node is None:
        await show_list(call, app, 0)
        return
    cur = str(node.get("color") or "blue")
    idx = cb_svc.COLOR_ORDER.index(cur) if cur in cb_svc.COLOR_ORDER else 0
    nxt = cb_svc.COLOR_ORDER[(idx + 1) % len(cb_svc.COLOR_ORDER)]
    await cb_svc.update_node(app, callback_data.id, color=nxt)
    await show_card(call, app, callback_data.id, f"✅ رنگ به {cb_svc.COLORS[nxt][0]} تغییر یافت.")


@router.callback_query(CmbCB.filter(F.action == "layout"))
async def cb_layout(call: CallbackQuery, callback_data: CmbCB, app: App) -> None:
    node = await cb_svc.get_node(app, callback_data.id)
    if node is None:
        await show_list(call, app, 0)
        return
    nxt = "full" if str(node.get("layout") or "half") == "half" else "half"
    await cb_svc.update_node(app, callback_data.id, layout=nxt)
    await show_card(call, app, callback_data.id, f"✅ چیدمان به «{cb_svc.LAYOUTS[nxt]}» تغییر یافت.")


@router.callback_query(CmbCB.filter(F.action == "del"))
async def cb_del(call: CallbackQuery, callback_data: CmbCB, app: App) -> None:
    node = await cb_svc.get_node(app, callback_data.id)
    if node is None:
        await show_list(call, app, 0)
        return
    if await cb_svc.children_count(app, callback_data.id) > 0:
        await call.answer("⚠️ این دکمه دارای زیردسته است؛ ابتدا زیردسته‌ها را حذف کنید.", show_alert=True)
        return
    kb = Kb().row(red("بله، حذف شود 🗑", CmbCB(action="del_ok", id=callback_data.id))).back(CmbCB(action="view", id=callback_data.id))
    await render(call, app, f"❓ آیا از حذف «<b>{esc(node['title'])}</b>» مطمئن هستید؟", kb.markup())


@router.callback_query(CmbCB.filter(F.action == "del_ok"))
async def cb_del_ok(call: CallbackQuery, callback_data: CmbCB, app: App) -> None:
    node = await cb_svc.get_node(app, callback_data.id)
    parent_id = int(node.get("parent_id") or 0) if node else 0
    res = await cb_svc.delete_node(app, callback_data.id)
    if res == "has_children":
        await call.answer("⚠️ ابتدا زیردسته‌ها را حذف کنید.", show_alert=True)
        await show_card(call, app, callback_data.id)
        return
    await show_list(call, app, parent_id, "✅ دکمه با موفقیت حذف شد.")


# ---- Add Button / Subcategory ----


@router.callback_query(CmbCB.filter(F.action == "add"))
async def cb_add(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    parent_id = int(callback_data.id or 0)
    await state.clear()
    await state.update_data(cmb_parent_id=parent_id)
    await state.set_state(CmbStates.add_title)
    prompt = "📁 نام زیردسته جدید را ارسال کنید:" if parent_id else "🧩 نام دکمه جدید را ارسال کنید (حداکثر ۳۰ کاراکتر):"
    await render(call, app, prompt, Kb().cancel(CmbCB(action="list", id=parent_id)).markup())


@router.message(CmbStates.add_title, F.text, NOT_COMMAND)
async def msg_add_title(message: Message, app: App, state: FSMContext) -> None:
    title = (message.text or "").strip().replace("\n", " ")
    data = await state.get_data()
    parent_id = int(data.get("cmb_parent_id") or 0)
    if not title or len(title) > 40:
        await render(message, app, "❗️ نام نامعتبر است (۱ تا ۴۰ کاراکتر).", Kb().cancel(CmbCB(action="list", id=parent_id)).markup())
        return
    await state.update_data(cmb_title=title)
    await state.set_state(CmbStates.add_emoji)
    kb = Kb().row(blue("⏭ بدون ایموجی", CmbCB(action="skip_emoji"))).cancel(CmbCB(action="list", id=parent_id))
    await render(
        message,
        app,
        "✨ ایموجی معمولی یا <b>ایموجی پریمیوم تلگرام</b> را ارسال کنید (یا دکمه رد کردن را بزنید):",
        kb.markup(),
    )


@router.callback_query(CmbStates.add_emoji, CmbCB.filter(F.action == "skip_emoji"))
async def cb_skip_emoji(call: CallbackQuery, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    node = await cb_svc.create_node(
        app,
        title=str(data.get("cmb_title") or "دکمه جدید"),
        parent_id=int(data.get("cmb_parent_id") or 0) or None,
    )
    await show_card(call, app, int(node["id"]), "✅ دکمه ایجاد شد! از گزینه‌های زیر رنگ، چیدمان، محتوا و کلیدهای شیشه‌ای را تنظیم کنید.")


@router.message(CmbStates.add_emoji, F.text, NOT_COMMAND)
async def msg_add_emoji(message: Message, app: App, state: FSMContext) -> None:
    emoji, ceid = cb_svc.extract_emoji_from_message(message)
    data = await state.get_data()
    await state.clear()
    node = await cb_svc.create_node(
        app,
        title=str(data.get("cmb_title") or "دکمه جدید"),
        parent_id=int(data.get("cmb_parent_id") or 0) or None,
        emoji=emoji,
        custom_emoji_id=ceid,
    )
    await show_card(message, app, int(node["id"]), "✅ دکمه ایجاد شد! رنگ، چیدمان، محتوا و کلیدهای شیشه‌ای را تنظیم کنید.")


# ---- Edit Title / Emoji / Content ----


@router.callback_query(CmbCB.filter(F.action == "edit"))
async def cb_edit(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    node_id = int(callback_data.id or 0)
    await state.clear()
    await state.update_data(cmb_edit_id=node_id)
    if callback_data.arg == "title":
        await state.set_state(CmbStates.edit_title)
        await render(call, app, "✏️ نام جدید دکمه را ارسال کنید:", Kb().cancel(CmbCB(action="view", id=node_id)).markup())
        return
    if callback_data.arg == "emoji":
        await state.set_state(CmbStates.edit_emoji)
        kb = Kb().row(blue("🧹 حذف ایموجی", CmbCB(action="skip_emoji", id=node_id))).cancel(CmbCB(action="view", id=node_id))
        await render(call, app, "✨ ایموجی معمولی یا <b>ایموجی پریمیوم تلگرام</b> جدید را ارسال کنید:", kb.markup())
        return
    if callback_data.arg == "price":
        await state.set_state(CmbStates.edit_price)
        kb = (
            Kb()
            .row(blue("💵 ثبت قیمت به دلار ($)", CmbCB(action="edit", id=node_id, arg="price_usd")))
            .row(green("🆓 رایگان کردن (۰ تومان)", CmbCB(action="free_price", id=node_id)))
            .cancel(CmbCB(action="view", id=node_id))
        )
        await render(
            call,
            app,
            "💰 <b>مبلغ اشتراک ورود به این بخش/فایل</b>\n\nمبلغ را به <b>تومان</b> (مثلاً <code>50000</code>) یا به <b>دلار</b> (مثلاً <code>5$</code>) ارسال کنید، یا از دکمه‌های زیر استفاده کنید:",
            kb.markup(),
        )
        return
    if callback_data.arg == "price_usd":
        await state.set_state(CmbStates.edit_price_usd)
        kb = Kb().row(green("🆓 رایگان کردن", CmbCB(action="free_price", id=node_id))).cancel(CmbCB(action="view", id=node_id))
        await render(
            call,
            app,
            "💵 <b>مبلغ اشتراک دلاری</b>\n\nمبلغ را به دلار وارد کنید (مثلاً <code>5</code> یا <code>2.5</code>):\n<i>(مبلغ تومانی بر اساس نرخ لحظه‌ای دلار به صورت خودکار محاسبه می‌شود.)</i>",
            kb.markup(),
        )


@router.callback_query(CmbCB.filter(F.action == "sub_type"))
async def cb_sub_type(call: CallbackQuery, callback_data: CmbCB, app: App) -> None:
    node_id = int(callback_data.id or 0)
    node = await cb_svc.get_node(app, node_id)
    if node is None:
        await show_list(call, app, 0)
        return
    cur = "monthly" if str(node.get("sub_type") or "once") == "monthly" else "once"
    nxt = "once" if cur == "monthly" else "monthly"
    await cb_svc.update_node(app, node_id, sub_type=nxt)
    label = "📅 ماهانه (۳۰ روزه)" if nxt == "monthly" else "🔓 یکبار پرداخت (دائمی)"
    await show_card(call, app, node_id, f"✅ نوع اشتراک به <b>{label}</b> تغییر یافت.")


@router.callback_query(CmbCB.filter(F.action == "free_price"))
async def cb_free_price(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    await state.clear()
    node_id = int(callback_data.id or 0)
    await cb_svc.update_node(app, node_id, price=0, price_usd=None)
    await show_card(call, app, node_id, "✅ این بخش رایگان شد.")


async def _apply_usd_price(event: Message, app: App, state: FSMContext, node_id: int, raw: str) -> None:
    cleaned = raw.strip().lower().replace("$", "").replace("usd", "").replace(",", "").strip()
    try:
        usd = Decimal(cleaned)
    except (InvalidOperation, ValueError):
        await render(event, app, "❗️ لطفاً یک مبلغ دلاری معتبر وارد کنید (مثلاً <code>5</code> یا <code>2.5</code>).", Kb().cancel(CmbCB(action="view", id=node_id)).markup())
        return
    if usd < 0 or usd > 10000:
        await render(event, app, "❗️ مبلغ دلاری باید بین ۰ تا ۱۰,۰۰۰ دلار باشد.", Kb().cancel(CmbCB(action="view", id=node_id)).markup())
        return
    await state.clear()
    if usd == 0:
        await cb_svc.update_node(app, node_id, price=0, price_usd=None)
        await show_card(event, app, node_id, "✅ این بخش رایگان شد.")
        return
    rate = int(await app.settings.get(K.USD_RATE) or 0)
    step = int(await app.settings.get(K.USD_PRICE_STEP) or 1000)
    toman = toman_from_usd(usd, rate, step) if rate > 0 else 0
    await cb_svc.update_node(app, node_id, price=toman, price_usd=str(usd.normalize()))
    await show_card(event, app, node_id, f"✅ مبلغ اشتراک روی <b>${usd.normalize()}</b> (≈ <b>{money(toman)}</b>) تنظیم شد.")


@router.message(CmbStates.edit_price_usd, F.text, NOT_COMMAND)
async def msg_edit_price_usd(message: Message, app: App, state: FSMContext) -> None:
    node_id = int((await state.get_data()).get("cmb_edit_id") or 0)
    await _apply_usd_price(message, app, state, node_id, message.text or "")


@router.message(CmbStates.edit_price, F.text, NOT_COMMAND)
async def msg_edit_price(message: Message, app: App, state: FSMContext) -> None:
    node_id = int((await state.get_data()).get("cmb_edit_id") or 0)
    raw = (message.text or "").strip()
    if "$" in raw or "usd" in raw.lower():
        await _apply_usd_price(message, app, state, node_id, raw)
        return
    val = parse_int(raw)
    if val is None or val < 0 or val > 500_000_000:
        await render(message, app, "❗️ لطفاً یک مبلغ معتبر به تومان (یا با علامت <code>$</code> به دلار) وارد کنید.", Kb().cancel(CmbCB(action="view", id=node_id)).markup())
        return
    await state.clear()
    await cb_svc.update_node(app, node_id, price=val, price_usd=None)
    msg = "✅ این بخش رایگان شد." if val == 0 else f"✅ مبلغ اشتراک روی <b>{money(val)}</b> تنظیم شد."
    await show_card(message, app, node_id, msg)


@router.callback_query(CmbStates.edit_emoji, CmbCB.filter(F.action == "skip_emoji"))
async def cb_clear_emoji(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    node_id = int(callback_data.id or (await state.get_data()).get("cmb_edit_id") or 0)
    await state.clear()
    await cb_svc.update_node(app, node_id, emoji="", custom_emoji_id="")
    await show_card(call, app, node_id, "✅ ایموجی حذف شد.")


@router.message(CmbStates.edit_title, F.text, NOT_COMMAND)
async def msg_edit_title(message: Message, app: App, state: FSMContext) -> None:
    node_id = int((await state.get_data()).get("cmb_edit_id") or 0)
    title = (message.text or "").strip().replace("\n", " ")
    if not title or len(title) > 40:
        await render(message, app, "❗️ نام نامعتبر است (۱ تا ۴۰ کاراکتر).", Kb().cancel(CmbCB(action="view", id=node_id)).markup())
        return
    await state.clear()
    await cb_svc.update_node(app, node_id, title=title)
    await show_card(message, app, node_id, "✅ نام دکمه بروزرسانی شد.")


@router.message(CmbStates.edit_emoji, F.text, NOT_COMMAND)
async def msg_edit_emoji(message: Message, app: App, state: FSMContext) -> None:
    node_id = int((await state.get_data()).get("cmb_edit_id") or 0)
    emoji, ceid = cb_svc.extract_emoji_from_message(message)
    await state.clear()
    await cb_svc.update_node(app, node_id, emoji=emoji, custom_emoji_id=ceid)
    await show_card(message, app, node_id, "✅ ایموجی بروزرسانی شد.")


async def _render_content_menu(
    event: CallbackQuery | Message,
    app: App,
    node_id: int,
    note: str = "",
    selected_idx: int = 0,
) -> None:
    node = await cb_svc.get_node(app, node_id)
    if node is None:
        await show_list(event, app, 0)
        return
    contents = cb_svc.node_contents(node)
    total = len(contents)
    sel = max(0, min(selected_idx, total - 1)) if total else 0

    lines = [f"📄 <b>محتواهای «{esc(node['title'])}»</b> — <b>{total} مورد</b>\n"]
    if not contents:
        lines.append("هنوز محتوایی ثبت نشده است.")
    else:
        # Show a sliding window of up to 10 items centered around the selected item.
        win = 10
        start = max(0, sel - win // 2)
        end = min(total, start + win)
        if end - start < win:
            start = max(0, end - win)
        if start > 0:
            lines.append("<i>... موارد قبلی ...</i>")
        for i in range(start, end):
            c = contents[i]
            mt = cb_svc.MEDIA_LABELS.get(str(c.get("media_type") or ""), "متن" if c.get("text") else "فایل")
            fn = f" ({esc(fit(c['file_name'], 20))})" if c.get("file_name") else ""
            txt_prev = ""
            if c.get("text"):
                txt_prev = f" — «{esc(fit(str(c['text']).replace(chr(10), ' '), 24))}»"
            marker = "👉 <b>" if i == sel else "• "
            end_tag = "</b> ◀️" if i == sel else ""
            lines.append(f"{marker}{i + 1}. {mt}{fn}{txt_prev}{end_tag}")
        if end < total:
            lines.append("<i>... موارد بعدی ...</i>")

        cur = contents[sel]
        cur_mt = cb_svc.MEDIA_LABELS.get(str(cur.get("media_type") or ""), "متن" if cur.get("text") else "فایل")
        cur_fn = f" ({esc(fit(cur['file_name'], 28))})" if cur.get("file_name") else ""
        lines.append(f"\n🎯 مورد انتخاب‌شده: <b>#{sel + 1} — {cur_mt}{cur_fn}</b>")

    if note:
        lines.insert(0, note + "\n")

    kb = Kb()
    if total:
        prev_idx = (sel - 1) % total
        next_idx = (sel + 1) % total
        kb.row(
            blue("⏮", CmbCB(action="content_nav", id=node_id, sub=prev_idx)),
            blue(f"{sel + 1} / {total}", CmbCB(action="content_nav", id=node_id, sub=sel)),
            blue("⏭", CmbCB(action="content_nav", id=node_id, sub=next_idx)),
        )
        kb.row(
            red(f"🗑 حذف مورد #{sel + 1}", CmbCB(action="content_del", id=node_id, sub=sel)),
            red("🧹 پاک کردن همه", CmbCB(action="content_clear", id=node_id)),
        )
    kb.row(green("➕ افزودن محتوا (به ادامه لیست)", CmbCB(action="content_add", id=node_id)))
    kb.back(CmbCB(action="view", id=node_id))
    await render(event, app, "\n".join(lines), kb.markup())


@router.callback_query(CmbCB.filter(F.action == "content"))
async def cb_content(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    await state.clear()
    await _render_content_menu(call, app, int(callback_data.id or 0), selected_idx=int(callback_data.sub or 0))


@router.callback_query(CmbCB.filter(F.action == "content_nav"))
async def cb_content_nav(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    await state.clear()
    await _render_content_menu(call, app, int(callback_data.id or 0), selected_idx=int(callback_data.sub or 0))


@router.callback_query(CmbCB.filter(F.action == "content_del"))
async def cb_content_del(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    await state.clear()
    node_id = int(callback_data.id or 0)
    idx = int(callback_data.sub or 0)
    deleted, new_len = await cb_svc.delete_content_at(app, node_id, idx)
    next_sel = max(0, min(idx, new_len - 1)) if new_len else 0
    note = f"🗑 محتوای شماره <b>{idx + 1}</b> حذف شد." if deleted else "❗️ این مورد پیدا نشد."
    await _render_content_menu(call, app, node_id, note, selected_idx=next_sel)


@router.callback_query(CmbCB.filter(F.action == "content_add"))
async def cb_content_add(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    node_id = int(callback_data.id or 0)
    await state.clear()
    await state.update_data(cmb_edit_id=node_id)
    await state.set_state(CmbStates.edit_content)
    kb = Kb().row(green("✅ اتمام و بازگشت", CmbCB(action="content", id=node_id)))
    await render(
        call,
        app,
        "➕ <b>افزودن محتوا به ادامه لیست</b>\n\n"
        "فایل‌ها (با هر پسوندی مثل .apk, .zip, .pdf, .mp4)، ویدیو، عکس، صوت، ویس، گیف یا متن را پشت‌سرهم ارسال کنید.\n"
        "هر مورد به ادامه محتواهای قبلی اضافه می‌شود. پس از پایان «✅ اتمام و بازگشت» را بزنید:",
        kb.markup(),
    )


@router.callback_query(CmbCB.filter(F.action == "content_pop"))
async def cb_content_pop(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    await state.clear()
    node_id = int(callback_data.id or 0)
    new_len = await cb_svc.pop_content(app, node_id)
    await _render_content_menu(call, app, node_id, "🗑 آخرین محتوا حذف شد.", selected_idx=max(0, new_len - 1))


@router.callback_query(CmbCB.filter(F.action == "content_clear"))
async def cb_content_clear(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    await state.clear()
    node_id = int(callback_data.id or 0)
    await cb_svc.clear_contents(app, node_id)
    await _render_content_menu(call, app, node_id, "🧹 تمام محتواهای این بخش پاک شدند.", selected_idx=0)


@router.message(CmbStates.edit_content, NOT_COMMAND)
async def msg_edit_content(message: Message, app: App, state: FSMContext) -> None:
    node_id = int((await state.get_data()).get("cmb_edit_id") or 0)
    content = cb_svc.extract_media_from_message(message)
    kb = Kb().row(green("✅ اتمام و بازگشت", CmbCB(action="content", id=node_id)))
    if not content.get("file_id") and not content.get("text"):
        await render(message, app, "❗️ لطفاً متن یا یک فایل/رسانه معتبر ارسال کنید.", kb.markup())
        return
    total = await cb_svc.append_content(app, node_id, content)
    await render(
        message,
        app,
        f"✅ محتوای شماره <b>{total}</b> به ادامه لیست اضافه شد.\n\nمحتوای بعدی را ارسال کنید یا «✅ اتمام و بازگشت» را بزنید:",
        kb.markup(),
    )


# ---- Glass Buttons (Inline Keys) ----


async def show_glass_list(event: CallbackQuery | Message, app: App, node_id: int, note: str = "") -> None:
    node = await cb_svc.get_node(app, node_id)
    if node is None:
        await show_list(event, app, 0)
        return
    btns = list(node.get("glass_buttons") or [])
    kb = Kb()
    for b in btns:
        k_txt = cb_svc.GLASS_KINDS.get(str(b.get("kind") or "url"), "لینک").split()[0]
        c_txt = cb_svc.COLORS.get(str(b.get("color") or "blue"), ("🔵",))[0].split()[0]
        kb.row(blue(fit(f"{c_txt} {k_txt} {b['label']}", 36), CmbCB(action="g_view", id=node_id, sub=int(b["id"]))))
    kb.row(green("➕ افزودن کلید شیشه‌ای", CmbCB(action="g_add", id=node_id)))
    kb.back(CmbCB(action="view", id=node_id))
    body = f"🔘 <b>کلیدهای شیشه‌ای «{esc(node['title'])}»</b>" + (f"\n\n{note}" if note else "\n\nکلید مورد نظر را برای ویرایش یا حذف انتخاب کنید:")
    await render(event, app, body, kb.markup())


async def show_glass_card(event: CallbackQuery | Message, app: App, node_id: int, btn_id: int, note: str = "") -> None:
    node = await cb_svc.get_node(app, node_id)
    if node is None:
        await show_list(event, app, 0)
        return
    btn = next((b for b in (node.get("glass_buttons") or []) if int(b.get("id") or 0) == int(btn_id)), None)
    if btn is None:
        await show_glass_list(event, app, node_id, "❗️ کلید پیدا نشد.")
        return
    k_name = cb_svc.GLASS_KINDS.get(str(btn.get("kind") or "url"), "لینک")
    c_name = cb_svc.COLORS.get(str(btn.get("color") or "blue"), ("🔵 آبی",))[0]
    l_name = cb_svc.LAYOUTS.get(str(btn.get("layout") or "half"), "کنار هم")
    text = (
        f"🔘 <b>کلید شیشه‌ای: {esc(btn['label'])}</b>\n\n"
        f"• نوع: {k_name}\n"
        f"• مقدار: <code>{esc(fit(str(btn.get('value') or ''), 120))}</code>\n"
        f"• رنگ: {c_name}\n"
        f"• چیدمان: {l_name}"
    )
    if note:
        text = f"{note}\n\n{text}"
    kb = (
        Kb()
        .row(
            blue("✏️ ویرایش متن", CmbCB(action="g_edit", id=node_id, sub=btn_id, arg="label")),
            blue("🔗 ویرایش مقدار", CmbCB(action="g_edit", id=node_id, sub=btn_id, arg="value")),
        )
        .row(
            blue(f"🎨 {c_name}", CmbCB(action="g_color", id=node_id, sub=btn_id)),
            blue(f"📐 {l_name.split()[0]}", CmbCB(action="g_layout", id=node_id, sub=btn_id)),
        )
        .row(
            blue("✨ ایموجی پریمیوم", CmbCB(action="g_edit", id=node_id, sub=btn_id, arg="emoji")),
            red("🗑 حذف کلید", CmbCB(action="g_del", id=node_id, sub=btn_id)),
        )
        .back(CmbCB(action="glass", id=node_id))
    )
    await render(event, app, text, kb.markup())


@router.callback_query(CmbCB.filter(F.action == "glass"))
async def cb_glass(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_glass_list(call, app, int(callback_data.id or 0))


@router.callback_query(CmbCB.filter(F.action == "g_view"))
async def cb_g_view(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_glass_card(call, app, int(callback_data.id or 0), int(callback_data.sub or 0))


@router.callback_query(CmbCB.filter(F.action == "g_add"))
async def cb_g_add(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    node_id = int(callback_data.id or 0)
    await state.clear()
    kb = Kb()
    for k, label in cb_svc.GLASS_KINDS.items():
        kb.row(blue(label, CmbCB(action="g_kind", id=node_id, arg=k)))
    kb.back(CmbCB(action="glass", id=node_id))
    await render(call, app, "🔘 <b>نوع کلید شیشه‌ای را انتخاب کنید:</b>", kb.markup())


@router.callback_query(CmbCB.filter(F.action == "g_kind"))
async def cb_g_kind(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    node_id = int(callback_data.id or 0)
    kind = callback_data.arg if callback_data.arg in cb_svc.GLASS_KINDS else "url"
    await state.update_data(g_node_id=node_id, g_kind=kind)
    await state.set_state(CmbStates.g_label)
    await render(call, app, "✏️ متن روی کلید شیشه‌ای را ارسال کنید (حداکثر ۳۲ کاراکتر):", Kb().cancel(CmbCB(action="glass", id=node_id)).markup())


@router.message(CmbStates.g_label, F.text, NOT_COMMAND)
async def msg_g_label(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    node_id = int(data.get("g_node_id") or 0)
    label = (message.text or "").strip().replace("\n", " ")
    if not label or len(label) > 32:
        await render(message, app, "❗️ متن کلید باید بین ۱ تا ۳۲ کاراکتر باشد.", Kb().cancel(CmbCB(action="glass", id=node_id)).markup())
        return
    await state.update_data(g_label=label)
    await state.set_state(CmbStates.g_value)
    kind = str(data.get("g_kind") or "url")
    prompts = {
        "url": "🔗 لینک مقصد (شروع با https:// یا t.me) را ارسال کنید:",
        "copy": "📋 متنی که با کلیک کاربر کپی شود را ارسال کنید:",
        "alert": "💬 متن پیام پاپ‌آپ (حداکثر ۱۸۰ کاراکتر) را ارسال کنید:",
        "webapp": "🌐 لینک مینی‌اپ (شروع با https://) را ارسال کنید:",
    }
    await render(message, app, prompts.get(kind, prompts["url"]), Kb().cancel(CmbCB(action="glass", id=node_id)).markup())


@router.message(CmbStates.g_value, F.text, NOT_COMMAND)
async def msg_g_value(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    node_id = int(data.get("g_node_id") or 0)
    kind = str(data.get("g_kind") or "url")
    val = (message.text or "").strip()
    if not val:
        await render(message, app, "❗️ مقدار نمی‌تواند خالی باشد.", Kb().cancel(CmbCB(action="glass", id=node_id)).markup())
        return
    if kind in ("url", "webapp") and not val.lower().startswith(("http://", "https://", "tg://")):
        await render(message, app, "❗️ لینک باید با https:// یا http:// یا tg:// شروع شود.", Kb().cancel(CmbCB(action="glass", id=node_id)).markup())
        return
    await state.clear()
    btn = await cb_svc.add_glass_button(
        app, node_id, label=str(data.get("g_label") or "کلید"), kind=kind, value=val
    )
    if btn:
        await show_glass_card(message, app, node_id, int(btn["id"]), "✅ کلید شیشه‌ای اضافه شد!")
    else:
        await show_glass_list(message, app, node_id)


@router.callback_query(CmbCB.filter(F.action == "g_color"))
async def cb_g_color(call: CallbackQuery, callback_data: CmbCB, app: App) -> None:
    node_id, btn_id = int(callback_data.id or 0), int(callback_data.sub or 0)
    node = await cb_svc.get_node(app, node_id)
    btn = next((b for b in ((node or {}).get("glass_buttons") or []) if int(b.get("id") or 0) == btn_id), None)
    if btn is None:
        await show_glass_list(call, app, node_id)
        return
    cur = str(btn.get("color") or "blue")
    nxt = cb_svc.COLOR_ORDER[(cb_svc.COLOR_ORDER.index(cur) + 1) % len(cb_svc.COLOR_ORDER)] if cur in cb_svc.COLOR_ORDER else "blue"
    await cb_svc.update_glass_button(app, node_id, btn_id, color=nxt)
    await show_glass_card(call, app, node_id, btn_id, f"✅ رنگ کلید به {cb_svc.COLORS[nxt][0]} تغییر یافت.")


@router.callback_query(CmbCB.filter(F.action == "g_layout"))
async def cb_g_layout(call: CallbackQuery, callback_data: CmbCB, app: App) -> None:
    node_id, btn_id = int(callback_data.id or 0), int(callback_data.sub or 0)
    node = await cb_svc.get_node(app, node_id)
    btn = next((b for b in ((node or {}).get("glass_buttons") or []) if int(b.get("id") or 0) == btn_id), None)
    if btn is None:
        await show_glass_list(call, app, node_id)
        return
    nxt = "full" if str(btn.get("layout") or "half") == "half" else "half"
    await cb_svc.update_glass_button(app, node_id, btn_id, layout=nxt)
    await show_glass_card(call, app, node_id, btn_id, f"✅ چیدمان کلید به «{cb_svc.LAYOUTS[nxt]}» تغییر یافت.")


@router.callback_query(CmbCB.filter(F.action == "g_del"))
async def cb_g_del(call: CallbackQuery, callback_data: CmbCB, app: App) -> None:
    node_id, btn_id = int(callback_data.id or 0), int(callback_data.sub or 0)
    await cb_svc.delete_glass_button(app, node_id, btn_id)
    await show_glass_list(call, app, node_id, "✅ کلید شیشه‌ای حذف شد.")


@router.callback_query(CmbCB.filter(F.action == "g_edit"))
async def cb_g_edit(call: CallbackQuery, callback_data: CmbCB, app: App, state: FSMContext) -> None:
    node_id, btn_id = int(callback_data.id or 0), int(callback_data.sub or 0)
    await state.clear()
    await state.update_data(g_node_id=node_id, g_btn_id=btn_id)
    if callback_data.arg == "label":
        await state.set_state(CmbStates.g_edit_label)
        await render(call, app, "✏️ متن جدید کلید شیشه‌ای را ارسال کنید:", Kb().cancel(CmbCB(action="g_view", id=node_id, sub=btn_id)).markup())
    elif callback_data.arg == "value":
        await state.set_state(CmbStates.g_edit_value)
        await render(call, app, "🔗 مقدار جدید (لینک یا متن) را ارسال کنید:", Kb().cancel(CmbCB(action="g_view", id=node_id, sub=btn_id)).markup())
    elif callback_data.arg == "emoji":
        await state.set_state(CmbStates.g_edit_emoji)
        await render(call, app, "✨ ایموجی پریمیوم تلگرام برای این کلید را ارسال کنید:", Kb().cancel(CmbCB(action="g_view", id=node_id, sub=btn_id)).markup())


@router.message(CmbStates.g_edit_label, F.text, NOT_COMMAND)
async def msg_g_edit_label(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    node_id, btn_id = int(data.get("g_node_id") or 0), int(data.get("g_btn_id") or 0)
    label = (message.text or "").strip().replace("\n", " ")
    if not label or len(label) > 32:
        await render(message, app, "❗️ متن باید ۱ تا ۳۲ کاراکتر باشد.", Kb().cancel(CmbCB(action="g_view", id=node_id, sub=btn_id)).markup())
        return
    await state.clear()
    await cb_svc.update_glass_button(app, node_id, btn_id, label=label)
    await show_glass_card(message, app, node_id, btn_id, "✅ متن کلید بروزرسانی شد.")


@router.message(CmbStates.g_edit_value, F.text, NOT_COMMAND)
async def msg_g_edit_value(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    node_id, btn_id = int(data.get("g_node_id") or 0), int(data.get("g_btn_id") or 0)
    val = (message.text or "").strip()
    if not val:
        await render(message, app, "❗️ مقدار نمی‌تواند خالی باشد.", Kb().cancel(CmbCB(action="g_view", id=node_id, sub=btn_id)).markup())
        return
    await state.clear()
    await cb_svc.update_glass_button(app, node_id, btn_id, value=val)
    await show_glass_card(message, app, node_id, btn_id, "✅ مقدار کلید بروزرسانی شد.")


@router.message(CmbStates.g_edit_emoji, F.text, NOT_COMMAND)
async def msg_g_edit_emoji(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    node_id, btn_id = int(data.get("g_node_id") or 0), int(data.get("g_btn_id") or 0)
    _, ceid = cb_svc.extract_emoji_from_message(message)
    await state.clear()
    await cb_svc.update_glass_button(app, node_id, btn_id, custom_emoji_id=ceid)
    await show_glass_card(message, app, node_id, btn_id, "✅ ایموجی پریمیوم کلید بروزرسانی شد.")
