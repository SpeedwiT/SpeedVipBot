"""Virtual services (section='virtual'): categories and products (create, edit, enable, delete) and the
order queue (deliver with a text that is sent to the buyer, or reject with a refund)."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ServiceStatus
from app.db.models import Category, Product, Service, User
from app.filters import IsAdmin
from app.keyboards import virtual as kb
from app.keyboards.common import AdminCB
from app.services import filehost, rates
from app.services import virtual as vs
from app.services.settings import K
from app.services.notify import safe_send
from app.states.virtual import VirtualAdmin
from app.texts import common
from app.texts import virtual as t
from app.ui.screen import render
from app.utils.jalali import jdate, jdatetime_str
from app.utils.text import esc, fit, money, parse_int

router = Router(name="admin.virtual")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
PAGE = 10
MIN_PRICE, MAX_PRICE = 0, 1_000_000_000
MAX_DAYS, MAX_STOCK = 3650, 1_000_000
CAT_TITLE_MAX, PROD_TITLE_MAX = 40, 60
CAT_DESC_MAX, PROD_DESC_MAX, PROMPT_MAX = 500, 1000, 300

Event = Message | CallbackQuery


def _with_note(note: str, text: str) -> str:
    return f"{note}\n\n{text}" if note else text


def _price_text(price: int, usd: object) -> str:
    if usd:
        return t.PRICE_USD.format(usd=rates.format_usd(Decimal(str(usd))), price=money(price))
    return money(price)


def _days(days: int) -> str:
    return t.DAYS_VALUE.format(days=days) if days > 0 else t.DAYS_NONE


# ---------------------------------------------------------------------------- section home


async def show_section(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    categories = await session.scalar(select(func.count()).select_from(Category).where(Category.kind == vs.KIND.value))
    products = await session.scalar(
        select(func.count()).select_from(Product).where(Product.kind == vs.KIND.value, Product.is_active.is_(True))
    )
    pending = await vs.pending_count(session)
    delivered = await session.scalar(
        select(func.count()).select_from(Service).where(
            Service.kind == vs.KIND.value,
            Service.status.in_((ServiceStatus.ACTIVE.value, ServiceStatus.EXPIRED.value)),
        )
    )
    text = t.SECTION.format(categories=categories or 0, products=products or 0, pending=pending, delivered=delivered or 0)
    await render(event, app, _with_note(note, text), kb.section(pending))


@router.callback_query(AdminCB.filter(F.section == "virtual"))
@router.callback_query(kb.AgsCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_section(call, app, session)


# ---------------------------------------------------------------------------- categories


async def show_categories(
    event: Event, app: App, session: AsyncSession, note: str = "", *, parent_id: int = 0
) -> None:
    parent_filter = Category.parent_id == parent_id if parent_id else Category.parent_id.is_(None)
    rows = (
        await session.execute(
            select(Category, func.count(Product.id))
            .outerjoin(Product, Product.category_id == Category.id)
            .where(Category.kind == vs.KIND.value, parent_filter)
            .group_by(Category.id)
            .order_by(Category.sort_order, Category.id)
        )
    ).all()
    items = [(cat, count) for cat, count in rows]
    if parent_id:
        parent = await _category(session, parent_id)
        p_title = esc(parent.title) if parent else ""
        body = (f"📁 <b>زیردسته‌های {p_title}</b>\n\nزیردسته مورد نظر را انتخاب کنید یا زیردسته جدید بسازید:"
                if items else f"📁 <b>زیردسته‌های {p_title}</b>\n\nهنوز زیردسته‌ای ثبت نشده است.")
    else:
        body = t.CATEGORIES if items else t.CATEGORIES_EMPTY
    await render(event, app, _with_note(note, body), kb.categories(items, parent_id=parent_id))


async def _category(session: AsyncSession, category_id: int) -> Category | None:
    cat = await session.get(Category, category_id)
    return cat if cat is not None and cat.kind == vs.KIND.value else None


async def show_category(event: Event, app: App, session: AsyncSession, cat: Category, note: str = "") -> None:
    count = await session.scalar(select(func.count()).select_from(Product).where(Product.category_id == cat.id))
    sub_count = await session.scalar(
        select(func.count()).select_from(Category).where(Category.kind == vs.KIND.value, Category.parent_id == cat.id)
    )
    text = t.CATEGORY_CARD.format(
        icon=esc(cat.icon or "✨"), title=esc(cat.title), state=t.STATE_ACTIVE if cat.is_active else t.STATE_INACTIVE,
        count=count or 0, description=esc(cat.description) if cat.description else t.NONE,
    )
    await render(event, app, _with_note(note, text), kb.category_card(cat, sub_count=sub_count or 0))


@router.callback_query(kb.AgsCB.filter(F.action == "cats"))
async def cb_categories(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_categories(call, app, session)


@router.callback_query(kb.AgsCB.filter(F.action == "subcats"))
async def cb_subcategories(
    call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    await show_categories(call, app, session, parent_id=int(callback_data.id or 0))


@router.callback_query(kb.AgsCB.filter(F.action == "cat"))
async def cb_category(
    call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    cat = await _category(session, callback_data.id)
    if cat is None:
        await show_categories(call, app, session)
        return
    await show_category(call, app, session, cat)


@router.callback_query(kb.AgsCB.filter(F.action == "cat_toggle"))
async def cb_category_toggle(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession) -> None:
    cat = await _category(session, callback_data.id)
    if cat is None:
        await show_categories(call, app, session)
        return
    cat.is_active = not cat.is_active
    await session.flush()
    await show_category(call, app, session, cat)


@router.callback_query(kb.AgsCB.filter(F.action == "cat_del"))
async def cb_category_delete(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession) -> None:
    cat = await _category(session, callback_data.id)
    if cat is None:
        await show_categories(call, app, session)
        return
    if await session.scalar(select(func.count()).select_from(Product).where(Product.category_id == cat.id)):
        await call.answer(t.CAT_HAS_PRODUCTS, show_alert=True)
        return
    if await session.scalar(select(func.count()).select_from(Category).where(Category.parent_id == cat.id)):
        await call.answer("⚠️ این دسته دارای زیردسته است؛ ابتدا زیردسته‌ها را حذف کنید.", show_alert=True)
        return
    text = t.CAT_DELETE_ASK.format(title=esc(cat.title))
    await render(call, app, text, kb.confirm_delete("cat_del_ok", cat.id, kb.AgsCB(action="cat", id=cat.id)))


@router.callback_query(kb.AgsCB.filter(F.action == "cat_del_ok"))
async def cb_category_delete_ok(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession) -> None:
    cat = await _category(session, callback_data.id)
    parent_id = 0
    if cat is not None:
        if await session.scalar(select(func.count()).select_from(Product).where(Product.category_id == cat.id)):
            await call.answer(t.CAT_HAS_PRODUCTS, show_alert=True)
            await show_category(call, app, session, cat)
            return
        if await session.scalar(select(func.count()).select_from(Category).where(Category.parent_id == cat.id)):
            await call.answer("⚠️ این دسته دارای زیردسته است؛ ابتدا زیردسته‌ها را حذف کنید.", show_alert=True)
            await show_category(call, app, session, cat)
            return
        parent_id = int(cat.parent_id or 0)
        await session.delete(cat)
        await session.flush()
    await show_categories(call, app, session, t.CAT_DELETED, parent_id=parent_id)


CATS_BACK = kb.AgsCB(action="cats")


def _cat_back(data: dict[str, Any]) -> kb.AgsCB:
    pid = int(data.get("cat_parent_id") or 0)
    return kb.AgsCB(action="subcats", id=pid) if pid else CATS_BACK


@router.callback_query(kb.AgsCB.filter(F.action == "cat_add"))
async def cb_category_add(call: CallbackQuery, callback_data: kb.AgsCB, app: App, state: FSMContext) -> None:
    parent_id = int(callback_data.id or 0)
    await state.clear()
    await state.update_data(cat_parent_id=parent_id)
    await state.set_state(VirtualAdmin.cat_title)
    prompt = "📁 نام زیردسته جدید را وارد کنید:" if parent_id else t.ASK_CAT_TITLE
    await render(call, app, prompt, kb.form_step(kb.AgsCB(action="subcats", id=parent_id) if parent_id else CATS_BACK))


def _single_line(text: str, limit: int) -> str | None:
    value = text.strip()
    return value if value and len(value) <= limit and "\n" not in value else None


@router.message(VirtualAdmin.cat_title, F.text, NOT_COMMAND)
async def msg_category_title(message: Message, app: App, state: FSMContext) -> None:
    back = _cat_back(await state.get_data())
    title = _single_line(message.text or "", CAT_TITLE_MAX)
    if title is None:
        error = t.ERR_TITLE.format(max=CAT_TITLE_MAX)
        await render(message, app, _with_note(error, t.ASK_CAT_TITLE), kb.form_step(back))
        return
    await state.update_data(cat_title=title)
    await state.set_state(VirtualAdmin.cat_icon)
    await render(message, app, t.ASK_CAT_ICON, kb.form_step(back, skip=True))


async def _ask_cat_desc(event: Event, app: App, state: FSMContext, icon: str | None) -> None:
    back = _cat_back(await state.get_data())
    await state.update_data(cat_icon=icon)
    await state.set_state(VirtualAdmin.cat_desc)
    await render(event, app, t.ASK_CAT_DESC, kb.form_step(back, skip=True))


@router.message(VirtualAdmin.cat_icon, F.text, NOT_COMMAND)
async def msg_category_icon(message: Message, app: App, state: FSMContext) -> None:
    icon = (message.text or "").strip()
    if not icon or len(icon) > 8:
        back = _cat_back(await state.get_data())
        await render(message, app, _with_note(t.ERR_ICON, t.ASK_CAT_ICON), kb.form_step(back, skip=True))
        return
    await _ask_cat_desc(message, app, state, icon)


async def _cat_summary(event: Event, app: App, state: FSMContext, description: str) -> None:
    data = await state.update_data(cat_desc=description)
    await state.set_state(VirtualAdmin.cat_confirm)
    text = t.CAT_SUMMARY.format(
        icon=esc(data.get("cat_icon") or "✨"), title=esc(data["cat_title"]), description=esc(description) or t.NONE
    )
    await render(event, app, text, kb.form_confirm(_cat_back(data)))


@router.message(VirtualAdmin.cat_desc, F.text, NOT_COMMAND)
async def msg_category_desc(message: Message, app: App, state: FSMContext) -> None:
    description = (message.text or "").strip()
    if len(description) > CAT_DESC_MAX:
        back = _cat_back(await state.get_data())
        error = t.ERR_LONG.format(max=CAT_DESC_MAX)
        await render(message, app, _with_note(error, t.ASK_CAT_DESC), kb.form_step(back, skip=True))
        return
    await _cat_summary(message, app, state, description)


# ---------------------------------------------------------------------------- products


async def _product(session: AsyncSession, product_id: int) -> Product | None:
    product = await session.get(Product, product_id)
    return product if product is not None and product.kind == vs.KIND.value else None


async def show_products(event: Event, app: App, session: AsyncSession, cat: Category, note: str = "") -> None:
    items = (
        await session.execute(
            select(Product).where(Product.category_id == cat.id).order_by(Product.sort_order, Product.price, Product.id)
        )
    ).scalars().all()
    template = t.PRODUCTS if items else t.PRODUCTS_EMPTY
    await render(event, app, _with_note(note, template.format(title=esc(cat.title))), kb.products(cat.id, list(items)))


async def show_product(event: Event, app: App, session: AsyncSession, product: Product, note: str = "") -> None:
    cat = await session.get(Category, product.category_id) if product.category_id else None
    sold = await session.scalar(
        select(func.count()).select_from(Service).where(
            Service.product_id == product.id, Service.status != ServiceStatus.CANCELLED.value
        )
    )
    stock = t.STOCK_UNLIMITED if product.stock is None else t.STOCK_VALUE.format(stock=product.stock)
    mode = vs.delivery_mode(product)
    if mode == "instant":
        files = vs.delivery_files(product)
        url = vs.delivery_url(product)
        note_txt = vs.delivery_note(product)
        info_lines = [f"⚡ حالت تحویل: آنی و خودکار {'✅' if vs.instant_ready(product) else '(ناقص — فایل یا لینک تنظیم کنید)'}"]
        if len(files) > 1:
            names = ", ".join(esc(fit(fn or filehost.FILE_KIND_LABELS.get(fk, fk), 20)) for _, fk, fn in files[:4])
            more = f" (+{len(files) - 4})" if len(files) > 4 else ""
            info_lines.append(f"📎 فایل‌ها ({len(files)} مورد): {names}{more}")
        elif files:
            _, f_kind, f_name = files[0]
            f_label = filehost.FILE_KIND_LABELS.get(f_kind, f_kind)
            info_lines.append(f"📎 فایل: {f_label}{f' ({esc(fit(f_name, 30))})' if f_name else ''}")
        if url:
            info_lines.append(f"🌐 لینک دانلود: {esc(fit(url, 60))}")
        if note_txt:
            info_lines.append(f"📝 متن تحویل: {esc(fit(note_txt, 60))}")
        delivery_info = "\n".join(info_lines) + "\n"
    else:
        delivery_info = "👤 حالت تحویل: دستی (تایید ادمین)\n"
    text = t.PRODUCT_CARD.format(
        title=esc(product.title), category=esc(cat.title) if cat else t.NONE,
        state=t.STATE_ACTIVE if product.is_active else t.STATE_INACTIVE,
        price=_price_text(product.price, product.price_usd),
        days=_days(product.days), stock=stock, prompt=esc(vs.input_prompt(product)) or t.NONE,
        delivery_info=delivery_info,
        number_type=t.NUMBER_TYPE.format(app=vs.NUMBER_APPS[app_key]) if (app_key := vs.number_app(product)) else "",
        description=esc(fit(product.description, 600)) if product.description else t.NONE, sold=sold or 0,
    )
    await render(event, app, _with_note(note, text), kb.product_card(product), photo=vs.product_photo(product))


@router.callback_query(kb.AgsCB.filter(F.action == "prods"))
async def cb_products(
    call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    cat = await _category(session, callback_data.id)
    if cat is None:
        await show_categories(call, app, session)
        return
    await show_products(call, app, session, cat)


@router.callback_query(kb.AgsCB.filter(F.action == "prod"))
async def cb_product(
    call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    product = await _product(session, callback_data.id)
    if product is None:
        await show_categories(call, app, session)
        return
    await show_product(call, app, session, product)


@router.callback_query(kb.AgsCB.filter(F.action == "prod_cat"))
async def cb_prod_cat(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession) -> None:
    product = await _product(session, callback_data.id)
    if product is None:
        await show_categories(call, app, session)
        return
    cats = (
        await session.execute(
            select(Category).where(Category.kind == vs.KIND.value).order_by(Category.sort_order, Category.id)
        )
    ).scalars().all()
    from app.ui.buttons import Kb, blue

    builder = Kb()
    for c in cats:
        mark = "✅ " if c.id == product.category_id else ""
        builder.row(blue(fit(f"{mark}{c.icon or '✨'} {c.title}", 36), kb.AgsCB(action="prod_cat_set", id=product.id, arg=str(c.id))))
    builder.back(kb.AgsCB(action="prod", id=product.id))
    await render(call, app, f"📁 <b>تغییر دسته‌بندی «{esc(product.title)}»</b>\n\nدسته‌بندی مقصد را انتخاب کنید:", builder.markup())


@router.callback_query(kb.AgsCB.filter(F.action == "prod_cat_set"))
async def cb_prod_cat_set(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession) -> None:
    product = await _product(session, callback_data.id)
    if product is None:
        await show_categories(call, app, session)
        return
    try:
        target_cid = int(callback_data.arg or 0)
    except ValueError:
        await call.answer()
        return
    cat = await _category(session, target_cid)
    if cat is None:
        await call.answer("❗️ دسته‌بندی پیدا نشد.", show_alert=True)
        return
    product.category_id = cat.id
    await session.flush()
    await show_product(call, app, session, product, f"✅ محصول به دسته‌بندی «{esc(cat.title)}» منتقل شد.")


@router.callback_query(kb.AgsCB.filter(F.action == "prod_toggle"))
async def cb_product_toggle(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession) -> None:
    product = await _product(session, callback_data.id)
    if product is None:
        await show_categories(call, app, session)
        return
    product.is_active = not product.is_active
    await session.flush()
    await show_product(call, app, session, product)


@router.callback_query(kb.AgsCB.filter(F.action == "prod_number"))
async def cb_product_number(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession) -> None:
    """Switch a product between a normal virtual service and a Telegram virtual number."""
    product = await _product(session, callback_data.id)
    if product is None:
        await show_categories(call, app, session)
        return
    specs = dict(product.specs or {})
    if specs.get("number_app"):
        specs.pop("number_app")
    else:
        specs["number_app"] = "telegram"
    product.specs = specs
    await session.flush()
    await show_product(call, app, session, product)


@router.callback_query(kb.AgsCB.filter(F.action == "prod_mode"))
async def cb_product_mode(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession) -> None:
    """Toggle product delivery mode between manual and instant (auto file/link delivery)."""
    product = await _product(session, callback_data.id)
    if product is None:
        await show_categories(call, app, session)
        return
    specs = dict(product.specs or {})
    specs["delivery_mode"] = "manual" if specs.get("delivery_mode") == "instant" else "instant"
    product.specs = specs
    await session.flush()
    await show_product(call, app, session, product, t.SAVED)


def _dfile_prompt_and_kb(product: Product, note: str = "") -> tuple[str, Any]:
    files = vs.delivery_files(product)
    lines = [t.ASK_DFILE]
    if files:
        lines.append(f"\n📂 <b>فایل‌های ثبت‌شده ({len(files)} مورد):</b>")
        for idx, (_, fk, fn) in enumerate(files[-8:], max(1, len(files) - 7)):
            lbl = fn or filehost.FILE_KIND_LABELS.get(fk, fk)
            lines.append(f"  {idx}. <code>{esc(fit(lbl, 35))}</code>")
        lines.append("\n➕ می‌توانید فایل بعدی را ارسال کنید یا «✅ اتمام و بازگشت» را بزنید.")
    body = _with_note(note, "\n".join(lines)) if note else "\n".join(lines)
    builder = kb.Kb()
    if files:
        builder.row(
            kb.blue("↩️ حذف آخرین فایل", kb.AgsCB(action="dfile_pop", id=product.id)),
            kb.red("🗑 پاک کردن همه", kb.AgsCB(action="clear", id=product.id)),
        )
    builder.row(kb.green("✅ اتمام و بازگشت", kb.AgsCB(action="prod", id=product.id)))
    return body, builder.markup()


@router.callback_query(kb.AgsCB.filter(F.action == "dfile"))
async def cb_dfile(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    product = await _product(session, callback_data.id)
    if product is None:
        await show_categories(call, app, session)
        return
    await state.clear()
    await state.set_state(VirtualAdmin.delivery_file)
    await state.update_data(edit_id=product.id)
    text, markup = _dfile_prompt_and_kb(product)
    await render(call, app, text, markup)


@router.callback_query(kb.AgsCB.filter(F.action == "dfile_pop"))
async def cb_dfile_pop(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    product = await _product(session, callback_data.id)
    if product is None:
        await state.clear()
        await show_categories(call, app, session)
        return
    files = vs.delivery_files(product)
    if files:
        files.pop()
    specs = dict(product.specs or {})
    if files:
        specs["delivery_files"] = [
            {"file_id": fid, "file_kind": fk, "file_name": fn[:120]} for fid, fk, fn in files
        ]
        specs["delivery_file_id"] = files[0][0]
        specs["delivery_file_kind"] = files[0][1]
        specs["delivery_file_name"] = files[0][2][:120]
    else:
        for k in ("delivery_files", "delivery_file_id", "delivery_file_kind", "delivery_file_name"):
            specs.pop(k, None)
    product.specs = specs
    await session.flush()
    await state.set_state(VirtualAdmin.delivery_file)
    await state.update_data(edit_id=product.id)
    text, markup = _dfile_prompt_and_kb(product, "✅ آخرین فایل حذف شد.")
    await render(call, app, text, markup)


@router.callback_query(VirtualAdmin.delivery_file, kb.AgsCB.filter(F.action == "clear"))
async def cb_dfile_clear(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    prod_id = int((await state.get_data()).get("edit_id") or 0)
    await state.clear()
    product = await _product(session, prod_id)
    if product is None:
        await show_categories(call, app, session)
        return
    specs = dict(product.specs or {})
    for k in ("delivery_files", "delivery_file_id", "delivery_file_kind", "delivery_file_name"):
        specs.pop(k, None)
    product.specs = specs
    await session.flush()
    await show_product(call, app, session, product, t.SAVED)


@router.message(VirtualAdmin.delivery_file, F.document | F.photo | F.video | F.audio | F.voice | F.animation)
async def msg_dfile(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    prod_id = int((await state.get_data()).get("edit_id") or 0)
    media = filehost.extract_media(message)
    product = await _product(session, prod_id)
    if product is None:
        await state.clear()
        await show_categories(message, app, session)
        return
    if media is None:
        text, markup = _dfile_prompt_and_kb(product, t.ERR_DFILE)
        await render(message, app, text, markup)
        return
    file_id, file_kind, file_name = media
    existing = vs.delivery_files(product)
    existing.append((file_id, file_kind, file_name[:120]))
    specs = dict(product.specs or {})
    specs["delivery_mode"] = "instant"
    specs["delivery_files"] = [
        {"file_id": fid, "file_kind": fk, "file_name": fn[:120]} for fid, fk, fn in existing
    ]
    specs["delivery_file_id"] = existing[0][0]
    specs["delivery_file_kind"] = existing[0][1]
    specs["delivery_file_name"] = existing[0][2][:120]
    product.specs = specs
    await session.flush()
    text, markup = _dfile_prompt_and_kb(product, f"✅ فایل شماره <b>{len(existing)}</b> اضافه شد.")
    await render(message, app, text, markup)


@router.message(VirtualAdmin.delivery_file, NOT_COMMAND)
async def msg_dfile_invalid(message: Message, app: App, state: FSMContext) -> None:
    prod_id = int((await state.get_data()).get("edit_id") or 0)
    await render(message, app, _with_note(t.ERR_DFILE, t.ASK_DFILE), kb.form_step(kb.AgsCB(action="prod", id=prod_id), clear=True))


@router.callback_query(kb.AgsCB.filter(F.action == "prod_to_link"))
async def cb_product_to_link(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, bot: Bot) -> None:
    """Automatically upload the attached Telegram file to a public host and store its download URL."""
    product = await _product(session, callback_data.id)
    if product is None:
        await show_categories(call, app, session)
        return
    file_id, _, file_name = vs.delivery_file(product)
    if not file_id:
        await call.answer(t.LINK_NO_FILE, show_alert=True)
        return
    await call.answer(t.LINK_UPLOADING)
    url, provider, err = await filehost.telegram_file_to_link(bot, app.http, file_id, file_name or "file.bin")
    if err == "too_large":
        await show_product(call, app, session, product, t.LINK_ERR_TOO_LARGE)
        return
    if not url:
        await show_product(call, app, session, product, t.LINK_ERR_FAILED)
        return
    specs = dict(product.specs or {})
    specs["delivery_url"] = url
    product.specs = specs
    await session.flush()
    await show_product(call, app, session, product, t.LINK_CREATED.format(provider=provider or "cloud", url=esc(url)))


@router.callback_query(kb.AgsCB.filter(F.action == "prod_del"))
async def cb_product_delete(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession) -> None:
    product = await _product(session, callback_data.id)
    if product is None:
        await show_categories(call, app, session)
        return
    text = t.PROD_DELETE_ASK.format(title=esc(product.title))
    await render(call, app, text, kb.confirm_delete("prod_del_ok", product.id, kb.AgsCB(action="prod", id=product.id)))


@router.callback_query(kb.AgsCB.filter(F.action == "prod_del_ok"))
async def cb_product_delete_ok(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession) -> None:
    product = await _product(session, callback_data.id)
    if product is None:
        await show_categories(call, app, session)
        return
    cat = await _category(session, product.category_id) if product.category_id else None
    await session.delete(product)  # orders keep their row (product_id is SET NULL)
    await session.flush()
    if cat is not None:
        await show_products(call, app, session, cat, t.PROD_DELETED)
    else:
        await show_categories(call, app, session, t.PROD_DELETED)


@router.callback_query(kb.AgsCB.filter(F.action == "prod_add"))
async def cb_product_add(
    call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    cat = await _category(session, callback_data.id)
    if cat is None:
        await show_categories(call, app, session)
        return
    await state.clear()
    await state.set_state(VirtualAdmin.prod_title)
    await state.update_data(prod_cat=cat.id)
    await render(call, app, t.ASK_PROD_TITLE, kb.form_step(kb.AgsCB(action="prods", id=cat.id)))


async def _prod_back(state: FSMContext) -> kb.AgsCB:
    return kb.AgsCB(action="prods", id=int((await state.get_data()).get("prod_cat") or 0))


@router.message(VirtualAdmin.prod_title, F.text, NOT_COMMAND)
async def msg_product_title(message: Message, app: App, state: FSMContext) -> None:
    back = await _prod_back(state)
    title = _single_line(message.text or "", PROD_TITLE_MAX)
    if title is None:
        await render(message, app, _with_note(t.ERR_TITLE.format(max=PROD_TITLE_MAX), t.ASK_PROD_TITLE), kb.form_step(back))
        return
    await state.update_data(prod_title=title)
    await state.set_state(VirtualAdmin.prod_price)
    await render(message, app, t.ASK_PROD_PRICE, kb.form_step(back))


@router.message(VirtualAdmin.prod_price, F.text, NOT_COMMAND)
async def msg_product_price(message: Message, app: App, state: FSMContext) -> None:
    back = await _prod_back(state)
    usd = rates.parse_usd(message.text)
    if usd is not None:
        rate = int(await app.settings.get(K.USD_RATE) or 0)
        price = rates.toman_from_usd(usd, rate, int(await app.settings.get(K.USD_PRICE_STEP) or 1000))
    else:
        price = parse_int(message.text)
    if price is None or not MIN_PRICE <= price <= MAX_PRICE:
        await render(message, app, _with_note(t.ERR_PRICE, t.ASK_PROD_PRICE), kb.form_step(back))
        return
    await state.update_data(prod_price=price, prod_usd=str(usd) if usd is not None else None)
    await state.set_state(VirtualAdmin.prod_days)
    await render(message, app, t.ASK_PROD_DAYS, kb.form_step(back))


@router.message(VirtualAdmin.prod_days, F.text, NOT_COMMAND)
async def msg_product_days(message: Message, app: App, state: FSMContext) -> None:
    back = await _prod_back(state)
    days = parse_int(message.text)
    if days is None or not 0 <= days <= MAX_DAYS:
        await render(message, app, _with_note(t.ERR_DAYS, t.ASK_PROD_DAYS), kb.form_step(back))
        return
    await state.update_data(prod_days=days)
    await state.set_state(VirtualAdmin.prod_prompt)
    await render(message, app, t.ASK_PROD_PROMPT, kb.form_step(back, skip=True))


async def _ask_prod_desc(event: Event, app: App, state: FSMContext, prompt: str) -> None:
    await state.update_data(prod_prompt=prompt)
    await state.set_state(VirtualAdmin.prod_desc)
    await render(event, app, t.ASK_PROD_DESC, kb.form_step(await _prod_back(state), skip=True))


@router.message(VirtualAdmin.prod_prompt, F.text, NOT_COMMAND)
async def msg_product_prompt(message: Message, app: App, state: FSMContext) -> None:
    prompt = (message.text or "").strip()
    if not prompt or len(prompt) > PROMPT_MAX:
        error = t.ERR_LONG.format(max=PROMPT_MAX)
        await render(message, app, _with_note(error, t.ASK_PROD_PROMPT), kb.form_step(await _prod_back(state), skip=True))
        return
    await _ask_prod_desc(message, app, state, prompt)


async def _ask_prod_photo(event: Event, app: App, state: FSMContext, description: str) -> None:
    data = await state.update_data(prod_desc=description, prod_photos=[])
    await state.set_state(VirtualAdmin.prod_photo)
    photos: list[str] = list(data.get("prod_photos") or [])
    await render(
        event,
        app,
        t.ASK_PROD_PHOTO + "\n\n🖼 می‌توانید <b>حداقل ۱۰ تا ۲۰ عکس</b> به‌صورت پشت‌سرهم ارسال کنید و سپس «✅ ثبت و ادامه» را بزنید.",
        kb.photo_gallery_step(await _prod_back(state), len(photos)),
    )


async def _prod_summary(event: Event, app: App, state: FSMContext, photos: list[str] | str | None) -> None:
    plist = [photos] if isinstance(photos, str) else list(photos or [])
    first_photo = plist[0] if plist else None
    data = await state.update_data(prod_photo=first_photo, prod_photos=plist)
    await state.set_state(VirtualAdmin.prod_confirm)
    description = str(data.get("prod_desc") or "")
    text = t.PROD_SUMMARY.format(
        title=esc(data["prod_title"]), price=_price_text(data["prod_price"], data.get("prod_usd")), days=_days(data["prod_days"]),
        prompt=esc(data.get("prod_prompt") or "") or t.NONE, description=esc(fit(description, 600)) or t.NONE,
    )
    if len(plist) > 1:
        text += f"\n🖼 تعداد تصاویر: <b>{len(plist)} عکس</b>"
    await render(event, app, text, kb.form_confirm(await _prod_back(state)), photo=first_photo)


@router.message(VirtualAdmin.prod_desc, F.text, NOT_COMMAND)
async def msg_product_desc(message: Message, app: App, state: FSMContext) -> None:
    description = (message.text or "").strip()
    if len(description) > PROD_DESC_MAX:
        error = t.ERR_LONG.format(max=PROD_DESC_MAX)
        await render(message, app, _with_note(error, t.ASK_PROD_DESC), kb.form_step(await _prod_back(state), skip=True))
        return
    await _ask_prod_photo(message, app, state, description)


@router.message(VirtualAdmin.prod_photo, F.photo)
async def msg_product_photo(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    photos: list[str] = list(data.get("prod_photos") or [])
    fid = message.photo[-1].file_id
    if len(photos) >= 20:
        await render(
            message,
            app,
            f"⚠️ حداکثر ۲۰ عکس مجاز است ({len(photos)} عکس ثبت شده). «✅ ثبت و ادامه» را بزنید.",
            kb.photo_gallery_step(await _prod_back(state), len(photos)),
            photo=photos[-1],
        )
        return
    photos.append(fid)
    await state.update_data(prod_photos=photos)
    await render(
        message,
        app,
        f"✅ عکس شماره <b>{len(photos)}</b> اضافه شد (تا ۲۰ عکس می‌توانید بفرستید).\n\nعکس بعدی را بفرستید یا «✅ ثبت و ادامه» را بزنید:",
        kb.photo_gallery_step(await _prod_back(state), len(photos)),
        photo=fid,
    )


@router.message(VirtualAdmin.prod_photo, NOT_COMMAND)
async def msg_product_photo_invalid(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    photos: list[str] = list(data.get("prod_photos") or [])
    await render(message, app, _with_note(t.ERR_PHOTO, t.ASK_PROD_PHOTO), kb.photo_gallery_step(await _prod_back(state), len(photos)))


@router.callback_query(kb.AgsCB.filter(F.action == "photo_pop"))
async def cb_photo_pop(call: CallbackQuery, callback_data: kb.AgsCB, app: App, state: FSMContext) -> None:
    current = await state.get_state()
    data = await state.get_data()
    if current == VirtualAdmin.prod_photo.state:
        photos = list(data.get("prod_photos") or [])
        if photos:
            photos.pop()
            await state.update_data(prod_photos=photos)
        await render(
            call,
            app,
            f"🗑 آخرین عکس حذف شد. تعداد فعلی: <b>{len(photos)} عکس</b>\n\nعکس بعدی را بفرستید یا ثبت کنید:",
            kb.photo_gallery_step(await _prod_back(state), len(photos)),
        )
        return
    if current == VirtualAdmin.edit.state and data.get("edit_field") == "photo":
        photos = list(data.get("edit_photos") or [])
        if photos:
            photos.pop()
            await state.update_data(edit_photos=photos)
        pid = int(data.get("edit_id") or callback_data.id or 0)
        await render(
            call,
            app,
            f"🗑 آخرین عکس حذف شد. تعداد فعلی: <b>{len(photos)} عکس</b>\n\nعکس جدید بفرستید یا «✅ ثبت و ادامه» را بزنید:",
            kb.photo_gallery_step(_edit_back("photo", pid), len(photos), is_edit=True, item_id=pid),
        )


@router.callback_query(kb.AgsCB.filter(F.action == "photos_done"))
async def cb_photos_done(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    current = await state.get_state()
    data = await state.get_data()
    if current == VirtualAdmin.prod_photo.state:
        photos = list(data.get("prod_photos") or [])
        await _prod_summary(call, app, state, photos)
        return
    if current == VirtualAdmin.edit.state and data.get("edit_field") == "photo":
        photos = list(data.get("edit_photos") or [])
        await _apply_edit(call, app, session, state, photos)


@router.callback_query(kb.AgsCB.filter(F.action == "skip"))
async def cb_skip(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    current = await state.get_state()
    if current == VirtualAdmin.cat_icon.state:
        await _ask_cat_desc(call, app, state, None)
    elif current == VirtualAdmin.cat_desc.state:
        await _cat_summary(call, app, state, "")
    elif current == VirtualAdmin.prod_prompt.state:
        await _ask_prod_desc(call, app, state, "")
    elif current == VirtualAdmin.prod_desc.state:
        await _ask_prod_photo(call, app, state, "")
    elif current == VirtualAdmin.prod_photo.state:
        await _prod_summary(call, app, state, None)
    else:
        await state.clear()
        await show_section(call, app, session)


@router.callback_query(kb.AgsCB.filter(F.action == "ok"))
async def cb_ok(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    current = await state.get_state()
    data = await state.get_data()
    await state.clear()
    if current == VirtualAdmin.cat_confirm.state and data.get("cat_title"):
        pid = int(data.get("cat_parent_id") or 0) or None
        last = await session.scalar(
            select(func.coalesce(func.max(Category.sort_order), 0)).where(Category.kind == vs.KIND.value)
        )
        cat = Category(
            kind=vs.KIND.value, parent_id=pid, title=data["cat_title"], icon=data.get("cat_icon"),
            description=data.get("cat_desc") or "", sort_order=(last or 0) + 1,
        )
        session.add(cat)
        await session.flush()
        await show_category(call, app, session, cat, t.CAT_SAVED)
        return
    if current == VirtualAdmin.prod_confirm.state and data.get("prod_title"):
        cat = await _category(session, int(data.get("prod_cat") or 0))
        if cat is None:
            await show_categories(call, app, session)
            return
        last = await session.scalar(
            select(func.coalesce(func.max(Product.sort_order), 0)).where(Product.category_id == cat.id)
        )
        specs: dict[str, Any] = {"input_prompt": data["prod_prompt"]} if data.get("prod_prompt") else {}
        plist = [str(x) for x in (data.get("prod_photos") or []) if x]
        if not plist and data.get("prod_photo"):
            plist = [str(data["prod_photo"])]
        if plist:
            specs["photo_file_ids"] = plist[:20]
            specs["photo_file_id"] = plist[0]
        product = Product(
            kind=vs.KIND.value, category_id=cat.id, title=data["prod_title"], price=data["prod_price"],
            days=data["prod_days"], description=data.get("prod_desc") or "", specs=specs,
            sort_order=(last or 0) + 1, price_usd=Decimal(data["prod_usd"]) if data.get("prod_usd") else None,
        )
        session.add(product)
        await session.flush()
        await show_product(call, app, session, product, t.PROD_SAVED)
        return
    await show_section(call, app, session)  # stale confirm button


# ---------------------------------------------------------------------------- edit one field

CAT_FIELDS = {"ctitle", "cicon", "cdesc"}
PROD_FIELDS = {"title", "price", "days", "prompt", "photo", "desc", "stock", "durl", "dnote"}
CLEARABLE = {"prompt", "photo", "desc", "stock", "cicon", "cdesc", "durl", "dnote"}


def _edit_back(field: str, item_id: int) -> kb.AgsCB:
    return kb.AgsCB(action="cat" if field in CAT_FIELDS else "prod", id=item_id)


@router.callback_query(kb.AgsCB.filter(F.action == "edit"))
async def cb_edit(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    field = callback_data.arg
    if field not in CAT_FIELDS | PROD_FIELDS:
        await call.answer()
        return
    await state.clear()
    await state.set_state(VirtualAdmin.edit)
    back = _edit_back(field, callback_data.id)
    if field == "photo":
        prod = await _product(session, callback_data.id)
        existing = vs.product_photos(prod) if prod is not None else []
        await state.update_data(edit_field=field, edit_id=callback_data.id, edit_photos=existing)
        await render(
            call,
            app,
            f"🖼 <b>مدیریت گالری تصاویر محصول</b>\n\nتعداد عکس فعلی: <b>{len(existing)} عکس</b> (حداکثر ۲۰ عکس)\n"
            "• عکس‌های جدید را پشت‌سرهم ارسال کنید تا به گالری اضافه شوند، سپس «✅ ثبت و ادامه» را بزنید.",
            kb.photo_gallery_step(back, len(existing), is_edit=True, item_id=callback_data.id),
        )
        return
    await state.update_data(edit_field=field, edit_id=callback_data.id)
    await render(call, app, t.ASK_EDIT[field], kb.form_step(back, clear=field in CLEARABLE))


def _parse_field(field: str, text: str) -> tuple[Any, str | None]:
    """-> (value, error)"""
    value = text.strip()
    if field in ("title", "ctitle"):
        limit = PROD_TITLE_MAX if field == "title" else CAT_TITLE_MAX
        parsed = _single_line(value, limit)
        return (parsed, None) if parsed else (None, t.ERR_TITLE.format(max=limit))
    if field == "price":
        usd = rates.parse_usd(value)
        if usd is not None:
            return usd, None  # a dollar price (Toman follows the rate)
        price = parse_int(value)
        return (price, None) if price is not None and MIN_PRICE <= price <= MAX_PRICE else (None, t.ERR_PRICE)
    if field == "days":
        days = parse_int(value)
        return (days, None) if days is not None and 0 <= days <= MAX_DAYS else (None, t.ERR_DAYS)
    if field == "stock":
        stock = parse_int(value)
        return (stock, None) if stock is not None and 0 <= stock <= MAX_STOCK else (None, t.ERR_STOCK)
    if field == "cicon":
        return (value, None) if value and len(value) <= 8 else (None, t.ERR_ICON)
    if field == "durl":
        if value.startswith(("http://", "https://")) and " " not in value and len(value) <= 500:
            return value, None
        return None, t.ERR_DURL
    limit = {"prompt": PROMPT_MAX, "desc": PROD_DESC_MAX, "cdesc": CAT_DESC_MAX, "dnote": 1500}[field]
    return (value, None) if value and len(value) <= limit else (None, t.ERR_LONG.format(max=limit))


async def _apply_edit(event: Event, app: App, session: AsyncSession, state: FSMContext, value: Any) -> None:
    data = await state.get_data()
    field, item_id = data.get("edit_field"), int(data.get("edit_id") or 0)
    await state.clear()
    if field in CAT_FIELDS:
        cat = await _category(session, item_id)
        if cat is None:
            await show_categories(event, app, session)
            return
        if field == "ctitle":
            cat.title = value
        elif field == "cicon":
            cat.icon = value or None
        else:
            cat.description = value or ""
        await session.flush()
        await show_category(event, app, session, cat, t.SAVED)
        return
    product = await _product(session, item_id)
    if product is None:
        await show_categories(event, app, session)
        return
    if field == "title":
        product.title = value
    elif field == "price":
        if isinstance(value, Decimal):
            await rates.set_usd_price(app, session, product, value)
        else:
            product.price = value  # a Toman price switches the dollar price off (app.db.pricing)
    elif field == "days":
        product.days = value
    elif field == "stock":
        product.stock = value
    elif field == "desc":
        product.description = value or ""
    elif field == "prompt":
        specs = dict(product.specs or {})
        if value:
            specs["input_prompt"] = value
        else:
            specs.pop("input_prompt", None)
        product.specs = specs  # new dict: JSON column change is detected
    elif field == "photo":
        specs = dict(product.specs or {})
        if isinstance(value, list):
            plist = [str(x) for x in value if x][:20]
        elif value:
            plist = [str(value)]
        else:
            plist = []
        if plist:
            specs["photo_file_ids"] = plist
            specs["photo_file_id"] = plist[0]
        else:
            specs.pop("photo_file_ids", None)
            specs.pop("photo_file_id", None)
        product.specs = specs
    elif field == "durl":
        specs = dict(product.specs or {})
        if value:
            specs["delivery_url"] = value
        else:
            specs.pop("delivery_url", None)
        product.specs = specs
    elif field == "dnote":
        specs = dict(product.specs or {})
        if value:
            specs["delivery_note"] = value
        else:
            specs.pop("delivery_note", None)
        product.specs = specs
    await session.flush()
    await show_product(event, app, session, product, t.SAVED)


@router.message(VirtualAdmin.edit, F.photo)
async def msg_edit_photo(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    field, item_id = str(data.get("edit_field") or ""), int(data.get("edit_id") or 0)
    if field != "photo":
        back = _edit_back(field, item_id)
        await render(message, app, _with_note(common.SEND_TEXT, t.ASK_EDIT.get(field, "")), kb.form_step(back, clear=field in CLEARABLE))
        return
    photos: list[str] = list(data.get("edit_photos") or [])
    fid = message.photo[-1].file_id
    if len(photos) < 20:
        photos.append(fid)
        await state.update_data(edit_photos=photos)
    await render(
        message,
        app,
        f"✅ عکس شماره <b>{len(photos)}</b> به گالری اضافه شد (تا ۲۰ عکس مجاز است).\n\nعکس بعدی را بفرستید یا «✅ ثبت و ادامه» را بزنید:",
        kb.photo_gallery_step(_edit_back("photo", item_id), len(photos), is_edit=True, item_id=item_id),
        photo=fid,
    )


@router.message(VirtualAdmin.edit, F.text, NOT_COMMAND)
async def msg_edit(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    field, item_id = str(data.get("edit_field") or ""), int(data.get("edit_id") or 0)
    if field not in CAT_FIELDS | PROD_FIELDS:
        await state.clear()
        await show_section(message, app, session)
        return
    if field == "photo":
        back = _edit_back(field, item_id)
        photos = list(data.get("edit_photos") or [])
        await render(message, app, _with_note(t.ERR_PHOTO, t.ASK_EDIT[field]), kb.photo_gallery_step(back, len(photos), is_edit=True, item_id=item_id))
        return
    value, error = _parse_field(field, message.text or "")
    if error:
        back = _edit_back(field, item_id)
        await render(message, app, _with_note(error, t.ASK_EDIT[field]), kb.form_step(back, clear=field in CLEARABLE))
        return
    await _apply_edit(message, app, session, state, value)


@router.callback_query(VirtualAdmin.edit, kb.AgsCB.filter(F.action == "clear"))
async def cb_clear(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    field = (await state.get_data()).get("edit_field")
    if field not in CLEARABLE:
        await call.answer()
        return
    await _apply_edit(call, app, session, state, None)


# ---------------------------------------------------------------------------- orders


async def _user_line(session: AsyncSession, user_id: int) -> str:
    user = await session.get(User, user_id)
    if user is None:
        return f"<code>{user_id}</code>"
    handle = f" @{esc(user.username)}" if user.username else ""
    return f"{esc(user.full_name or '—')}{handle} (<code>{user.id}</code>)"


@router.callback_query(kb.AgsCB.filter(F.action == "pending"))
async def cb_pending(
    call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    total = await vs.pending_count(session)
    pages = max(1, math.ceil(total / PAGE))
    page = min(max(0, callback_data.id), pages - 1)
    rows = (
        await session.execute(
            select(Service)
            .where(Service.kind == vs.KIND.value, Service.status == ServiceStatus.PENDING.value)
            .order_by(Service.id)
            .offset(page * PAGE)
            .limit(PAGE)
        )
    ).scalars().all()
    items = [(t.ORDER_BUTTON.format(id=s.id, title=s.title), s.id) for s in rows]
    text = t.PENDING.format(count=total) if total else t.PENDING_EMPTY
    await render(call, app, text, kb.pending(items, page, pages))


async def show_order(event: Event, app: App, session: AsyncSession, service: Service, note: str = "") -> None:
    order = service.virtual
    invoice = await vs.purchase_invoice(session, service.id)
    tz = app.config.tz
    delivery = ""
    if order is not None and order.reject_reason and service.status == ServiceStatus.CANCELLED.value:
        delivery = t.ADMIN_REJECTED.format(reason=esc(order.reject_reason))
    elif order is not None and (order.delivery_text or order.delivery_file_id):
        shown_text = order.delivery_text or t.DELIVERY_FILE_ONLY
        delivery = t.ADMIN_DELIVERY.format(text=esc(fit(shown_text, 1500)), date=jdatetime_str(order.delivered_at, tz))
        if order.delivery_file_id:
            kind = t.DELIVERY_FILE_KIND_PHOTO if order.delivery_file_type == "photo" else t.DELIVERY_FILE_KIND_DOCUMENT
            delivery += t.ADMIN_DELIVERY_FILE.format(kind=kind)
    text = t.ORDER_CARD.format(
        id=service.id, user=await _user_line(session, service.user_id), title=esc(service.title),
        status=common.SERVICE_STATUS.get(service.status, service.status), price=money(service.price),
        invoice=f"<code>{esc(invoice.code)}</code>" if invoice else t.NONE,
        created=jdatetime_str(service.created_at, tz),
        input_line=t.ORDER_INPUT_LINE.format(value=esc(order.customer_input))
        if order is not None and order.customer_input else "",
        expires_line=t.ORDER_EXPIRES_LINE.format(date=jdate(service.expires_at, tz)) if service.expires_at else "",
        delivery=delivery,
    )
    product = await session.get(Product, service.product_id) if service.product_id else None
    number = vs.number_app(product) is not None
    if number and order is not None:
        if order.login_codes:
            lines = "".join(
                t.ADMIN_CODE_LINE.format(code=esc(c.get("code", "")), time=_iso_time(app, c.get("at")))
                for c in order.login_codes[-5:]
            )
            text += t.ADMIN_CODES.format(lines=lines)
        if order.code_requested_at is not None:
            text += t.ADMIN_CODE_PENDING.format(time=jdatetime_str(order.code_requested_at, tz))
    await render(event, app, _with_note(note, text), kb.order_card(service.id, service.user_id, service.status, number=number))


def _iso_time(app: App, value: object) -> str:
    from datetime import datetime

    try:
        return jdatetime_str(datetime.fromisoformat(str(value)), app.config.tz)
    except (TypeError, ValueError):
        return "—"


@router.callback_query(kb.AgsCB.filter(F.action == "code"))
async def cb_send_code(call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    service = await _order(session, callback_data.id)
    if service is None:
        await call.answer(t.ORDER_NOT_FOUND, show_alert=True)
        return
    product = await session.get(Product, service.product_id) if service.product_id else None
    app_key = vs.number_app(product)
    if app_key is None or service.status not in (ServiceStatus.ACTIVE.value, ServiceStatus.EXPIRED.value):
        await call.answer(t.CODE_NOT_READY, show_alert=True)
        return
    await state.clear()
    await state.set_state(VirtualAdmin.code)
    await state.update_data(order_id=service.id)
    number = (service.virtual.delivery_text if service.virtual else "") or ""
    text = t.ASK_CODE.format(id=service.id, number=esc(number.split("\n")[0]), app=vs.NUMBER_APPS[app_key])
    await render(call, app, text, kb.form_step(kb.AgsCB(action="order", id=service.id)))


@router.message(VirtualAdmin.code, F.text, NOT_COMMAND)
async def msg_code(message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    service_id = int((await state.get_data()).get("order_id") or 0)
    code = (message.text or "").strip()
    if not code or len(code) > vs.CODE_MAX:
        await render(message, app, t.ERR_LONG.format(max=vs.CODE_MAX), kb.form_step(kb.AgsCB(action="order", id=service_id)))
        return
    await state.clear()
    try:
        service, order = await vs.add_code(session, service_id, code, message.from_user.id if message.from_user else None)
    except vs.VirtualError:
        await render(message, app, t.ALREADY_HANDLED, kb.back_to_section())
        return
    product = await session.get(Product, service.product_id) if service.product_id else None
    app_name = vs.NUMBER_APPS.get(vs.number_app(product) or "telegram", "")
    user_id, number = service.user_id, (order.delivery_text or "").split("\n")[0]
    await session.commit()
    await safe_send(bot, user_id, t.LOGIN_CODE_USER.format(app=app_name, number=esc(number), code=esc(code)),
                    kb.order_registered(service_id))
    service = await _order(session, service_id)
    if service is not None:
        await show_order(message, app, session, service, t.CODE_SENT)


async def _order(session: AsyncSession, service_id: int) -> Service | None:
    service = await session.get(Service, service_id, populate_existing=True)
    return service if service is not None and service.kind == vs.KIND.value else None


@router.callback_query(kb.AgsCB.filter(F.action == "order"))
async def cb_order(
    call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    service = await _order(session, callback_data.id)
    if service is None:
        await call.answer(t.ORDER_NOT_FOUND, show_alert=True)
        return
    await show_order(call, app, session, service)


@router.callback_query(kb.AgsCB.filter(F.action.in_({"deliver", "reject"})))
async def cb_order_action(
    call: CallbackQuery, callback_data: kb.AgsCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    service = await _order(session, callback_data.id)
    if service is None:
        await call.answer(t.ORDER_NOT_FOUND, show_alert=True)
        return
    deliver = callback_data.action == "deliver"
    allowed = (
        (ServiceStatus.PENDING.value, ServiceStatus.ACTIVE.value, ServiceStatus.EXPIRED.value)
        if deliver else (ServiceStatus.PENDING.value,)
    )
    if service.status not in allowed:
        await call.answer(t.ALREADY_HANDLED, show_alert=True)
        await show_order(call, app, session, service)
        return
    await state.clear()
    await state.set_state(VirtualAdmin.deliver if deliver else VirtualAdmin.reject)
    await state.update_data(order_id=service.id)
    product = await session.get(Product, service.product_id) if service.product_id else None
    ask = t.ASK_DELIVERY_NUMBER if deliver and vs.number_app(product) else t.ASK_DELIVERY
    text = (ask if deliver else t.ASK_REJECT).format(id=service.id)
    await render(call, app, text, kb.form_step(kb.AgsCB(action="order", id=service.id)))


def _attachment_of(message: Message) -> tuple[str | None, str | None]:
    """Extract an optional Telegram attachment the admin included with the delivery message.

    Returns ``(file_id, file_type)`` with ``file_type`` ∈ ``"photo"`` / ``"document"`` (or
    ``(None, None)`` for a plain text delivery)."""
    if message.photo:
        return message.photo[-1].file_id, "photo"
    if message.document:
        return message.document.file_id, "document"
    return None, None


async def _do_deliver(
    message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot,
    *, text: str, file_id: str | None, file_type: str | None,
) -> None:
    service_id = int((await state.get_data()).get("order_id") or 0)
    if not text and not file_id:
        prompt = t.ASK_DELIVERY.format(id=service_id)
        await render(message, app, _with_note(t.ERR_TEXT, prompt), kb.form_step(kb.AgsCB(action="order", id=service_id)))
        return
    if len(text) > vs.DELIVERY_MAX:
        error = t.ERR_LONG.format(max=vs.DELIVERY_MAX)
        prompt = t.ASK_DELIVERY.format(id=service_id)
        await render(message, app, _with_note(error, prompt), kb.form_step(kb.AgsCB(action="order", id=service_id)))
        return
    await state.clear()
    try:
        service, first = await vs.deliver(
            session, service_id, text or "", message.from_user.id if message.from_user else None,
            file_id=file_id, file_type=file_type,
        )
    except vs.VirtualError:
        await render(message, app, t.ALREADY_HANDLED, kb.back_to_section())
        return
    user_id, title, expires = service.user_id, service.title, service.expires_at
    product = await session.get(Product, service.product_id) if service.product_id else None
    number_app = vs.number_app(product)
    await session.commit()
    body_text = text or t.DELIVERY_FILE_ONLY
    if first:
        expires_line = t.ORDER_EXPIRES_LINE.format(date=jdate(expires, app.config.tz)) if expires else ""
        note = t.DELIVERED_USER.format(title=esc(title), expires_line=expires_line, text=esc(body_text))
    else:
        note = t.DELIVERY_UPDATED_USER.format(title=esc(title), text=esc(body_text))
    markup = kb.order_registered(service_id)
    if number_app:  # virtual number: the login guide and the "get login code" button right away
        note += t.NUMBER_GUIDE.format(app=vs.NUMBER_APPS[number_app])
        markup = kb.order_view(service_id, get_code=True)
    if file_id:
        sender = bot.send_photo if file_type == "photo" else bot.send_document
        try:
            await sender(user_id, file_id, caption=note, reply_markup=markup, parse_mode="HTML")
        except Exception:
            # Telegram rejected the caption (too long, media gone, ...) → send the file and the
            # note separately so the buyer still ends up with both halves of the delivery.
            try:
                await sender(user_id, file_id)
            except Exception:
                pass
            await safe_send(bot, user_id, note, markup)
    else:
        await safe_send(bot, user_id, note, markup)
    service = await _order(session, service_id)
    if service is not None:
        await show_order(message, app, session, service, t.DELIVERED if first else t.DELIVERY_UPDATED)


@router.message(VirtualAdmin.deliver, F.photo)
@router.message(VirtualAdmin.deliver, F.document)
async def msg_deliver_media(message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    """The admin sent a photo/document (possibly with a caption) as the delivery."""
    file_id, file_type = _attachment_of(message)
    text = (message.caption or "").strip()
    await _do_deliver(message, app, session, state, bot, text=text, file_id=file_id, file_type=file_type)


@router.message(VirtualAdmin.deliver, F.text, NOT_COMMAND)
async def msg_deliver(message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    """Plain-text delivery (no attachment)."""
    text = (message.text or "").strip()
    await _do_deliver(message, app, session, state, bot, text=text, file_id=None, file_type=None)


@router.message(VirtualAdmin.reject, F.text, NOT_COMMAND)
async def msg_reject(message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    service_id = int((await state.get_data()).get("order_id") or 0)
    reason = (message.text or "").strip()
    if not reason or len(reason) > vs.REASON_MAX:
        error = t.ERR_LONG.format(max=vs.REASON_MAX)
        prompt = t.ASK_REJECT.format(id=service_id)
        await render(message, app, _with_note(error, prompt), kb.form_step(kb.AgsCB(action="order", id=service_id)))
        return
    await state.clear()
    try:
        service, refunded = await vs.reject(session, service_id, reason, message.from_user.id if message.from_user else None)
    except vs.VirtualError:
        await render(message, app, t.ALREADY_HANDLED, kb.back_to_section())
        return
    user_id, title = service.user_id, service.title
    await session.commit()
    await safe_send(
        bot, user_id, t.REJECTED_USER.format(title=esc(title), reason=esc(reason), amount=money(refunded)),
        kb.order_registered(service_id),
    )
    service = await _order(session, service_id)
    if service is not None:
        await show_order(message, app, session, service, t.REJECTED)


@router.message(VirtualAdmin.cat_title, NOT_COMMAND)
@router.message(VirtualAdmin.cat_icon, NOT_COMMAND)
@router.message(VirtualAdmin.cat_desc, NOT_COMMAND)
@router.message(VirtualAdmin.prod_title, NOT_COMMAND)
@router.message(VirtualAdmin.prod_price, NOT_COMMAND)
@router.message(VirtualAdmin.prod_days, NOT_COMMAND)
@router.message(VirtualAdmin.prod_prompt, NOT_COMMAND)
@router.message(VirtualAdmin.prod_desc, NOT_COMMAND)
@router.message(VirtualAdmin.edit, NOT_COMMAND)
@router.message(VirtualAdmin.deliver, NOT_COMMAND)
@router.message(VirtualAdmin.reject, NOT_COMMAND)
@router.message(VirtualAdmin.code, NOT_COMMAND)
async def msg_not_text(message: Message, app: App) -> None:
    await render(message, app, t.ERR_TEXT, kb.back_to_section())
