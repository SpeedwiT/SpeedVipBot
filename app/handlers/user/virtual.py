"""Virtual services shop (user side): categories -> products -> optional buyer info -> wallet payment.
Orders are delivered by an admin (`app.handlers.admin.virtual`); the user sees them under "my services"."""

from __future__ import annotations

import contextlib
import logging
from datetime import datetime

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ServiceStatus
from app.db.models import Category, Product, Service, User
from app.filters import IsPrivate
from app.keyboards import virtual as kb
from app.keyboards.common import MenuCB, ServiceCB, insufficient_balance
from app.services import filehost, rates
from app.services import virtual as vs
from app.services.notify import notify_admins, safe_send
from app.services.purchase import DiscountError, InsufficientBalance, Quote, quote_price
from app.services.settings import K
from app.states.virtual import VirtualBuy
from app.texts import common
from app.texts import reseller as reseller_texts
from app.texts import virtual as t
from app.ui import rich as rich_ui
from app.ui.screen import render
from app.utils.jalali import jdate, jdatetime_str
from app.utils.text import esc, fit, money

logger = logging.getLogger(__name__)

router = Router(name="user.virtual")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

BUY_LOCK = "vipbot:virtual:buy:{id}"
Event = Message | CallbackQuery


async def _lock(app: App, key: str) -> bool:
    try:
        return bool(await app.redis.set(key, "1", nx=True, ex=60))
    except Exception:  # fail open: row locks and the FSM token still protect the purchase
        logger.warning("Redis lock %s unavailable", key, exc_info=True)
        return True


async def _unlock(app: App, key: str) -> None:
    try:
        await app.redis.delete(key)
    except Exception:
        logger.warning("Could not release %s", key, exc_info=True)


# ---------------------------------------------------------------------------- browse


async def show_home(event: Event, app: App, session: AsyncSession) -> None:
    categories = await vs.shop_categories(session)
    if not categories:
        await render(event, app, t.HOME_EMPTY, kb.home(categories))
        return
    if await app.settings.get(K.RICH_UI_ENABLED):
        rows = [[f"{c.icon or '✨'} {esc(fit(c.title, 26))}", "✅ فعال"] for c in categories[:10]]
        text = "\n\n".join([
            rich_ui.heading("✨ خدمات مجازی"),
            rich_ui.grid_table(["🛍 دسته‌بندی", "📊 وضعیت"], rows),
            rich_ui.quote("دسته‌بندی مورد نظر را انتخاب کنید 👇"),
        ])
    else:
        text = t.HOME
    await render(event, app, text, kb.home(categories))


@router.callback_query(MenuCB.filter(F.action == "virtual"))
@router.callback_query(kb.GsCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.set_state(None)
    await show_home(call, app, session)


async def _show_category(
    event: Event, app: App, session: AsyncSession, state: FSMContext, category: Category, *,
    sort: str = "c", page: int = 0, query: str = "",
) -> None:
    subcats = [] if query else await vs.shop_subcategories(session, category.id)
    products = await vs.shop_products(session, category.id)
    if query:
        needle = query.casefold()
        products = [p for p in products if needle in (p.title or "").casefold()]
    products.sort(key=lambda p: (p.price, p.id), reverse=(sort == "e"))
    icon = esc(category.icon or "✨")
    total = len(products)
    pages = max(1, (total + kb.PAGE - 1) // kb.PAGE)
    page = max(0, min(page, pages - 1))
    window = products[page * kb.PAGE:(page + 1) * kb.PAGE]
    if not window and not subcats:
        text = t.VS_SEARCH_EMPTY if query else t.CATEGORY_EMPTY.format(icon=icon, title=esc(category.title))
        await render(event, app, text, kb.category([], category.id, searching=bool(query), parent_id=category.parent_id))
        return
    description = f"{esc(category.description)}\n\n" if category.description else ""
    # A "number shop" (country/price/stock table) only when the products are virtual numbers;
    # every other virtual category uses the normal product list.
    number_shop = any(vs.number_app(p) for p in products)
    available = sum(1 for p in products if vs.in_stock(p))
    if await app.settings.get(K.RICH_UI_ENABLED) and not query:
        parts = [rich_ui.heading(f"{icon} {esc(category.title)}".strip())]
        if category.description:
            parts.append(esc(category.description))
        if subcats:
            sub_rows = [[f"{s.icon or '📁'} {esc(fit(s.title, 26))}", "✅ فعال"] for s in subcats[:12]]
            parts.append(rich_ui.grid_table(["📁 زیردسته", "📊 وضعیت"], sub_rows))
        if number_shop:
            parts.append(rich_ui.kv_table([
                ("🌍 تعداد سرویس‌ها", f"{total} مورد"),
                ("✅ موجودی فعلی", f"{available} مورد"),
            ]))
        elif window:
            rows = [
                [
                    esc(fit(p.title, 28)),
                    money(p.price) if (p.stock is None or p.stock > 0) else "ناموجود",
                ]
                for p in window[:10]
            ]
            parts.append(rich_ui.grid_table(["✨ اشتراک / سرویس", "💰 قیمت"], rows))
        parts.append(rich_ui.quote("یکی از گزینه‌های زیر را انتخاب کنید 👇"))
        header = "\n\n".join(parts)
    else:
        summary = t.VS_SUMMARY.format(total=total, available=available) if number_shop else ""
        header = t.VS_SEARCH_RESULT.format(query=esc(query)) if query else t.CATEGORY.format(
            icon=icon, title=esc(category.title), summary=summary, description=description)
    await render(event, app, header,
                kb.category(window, category.id, sort=sort, page=page, pages=pages,
                            searching=bool(query), number_shop=number_shop,
                            subcategories=subcats, parent_id=category.parent_id))


async def _category_or_home(call: CallbackQuery, app: App, session: AsyncSession, category_id: int) -> Category | None:
    category = await session.get(Category, category_id)
    if category is None or category.kind != vs.KIND.value or not category.is_active:
        await call.answer(t.UNAVAILABLE, show_alert=True)
        await show_home(call, app, session)
        return None
    return category


@router.callback_query(kb.GsCB.filter(F.action == "cat"))
async def cb_category(
    call: CallbackQuery, callback_data: kb.GsCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.set_state(None)
    category = await _category_or_home(call, app, session, callback_data.id)
    if category is None:
        return
    data = await state.get_data()
    query = data.get("vs_query", "") if data.get("vs_query_cat") == category.id else ""
    sort = callback_data.arg if callback_data.arg in ("c", "e") else "c"
    await _show_category(call, app, session, state, category, sort=sort, page=callback_data.page, query=query)


@router.callback_query(kb.GsCB.filter(F.action == "search"))
async def cb_search(call: CallbackQuery, callback_data: kb.GsCB, app: App, session: AsyncSession,
                    state: FSMContext) -> None:
    category = await _category_or_home(call, app, session, callback_data.id)
    if category is None:
        return
    await state.set_state(VirtualBuy.search)
    await state.update_data(vs_search_cat=category.id)
    await render(call, app, t.VS_ASK_SEARCH, kb.cancel_to(kb.GsCB(action="cat", id=category.id)))


@router.message(VirtualBuy.search)
async def msg_search(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    category = await session.get(Category, int(data.get("vs_search_cat") or 0))
    query = (message.text or "").strip()[:40]
    await state.set_state(None)
    if category is None or category.kind != vs.KIND.value or not category.is_active:
        await show_home(message, app, session)
        return
    if not query:
        await _show_category(message, app, session, state, category)
        return
    await state.update_data(vs_query=query, vs_query_cat=category.id)
    await _show_category(message, app, session, state, category, query=query)


def _code_for(data: dict, product_id: int) -> str | None:
    entry = data.get("vs_code") or {}
    return entry.get("code") if entry.get("id") == product_id else None


async def _quote(session: AsyncSession, state: FSMContext, user: User, product: Product, app: App | None = None) -> Quote:
    code = _code_for(await state.get_data(), product.id)
    if code:
        try:
            return await quote_price(session, user_id=user.id, kind=vs.KIND, base_price=product.price, code=code, app=app)
        except DiscountError:
            await state.update_data(vs_code=None)
    return await quote_price(session, user_id=user.id, kind=vs.KIND, base_price=product.price, code=None, app=app)


def _days(days: int) -> str:
    return t.DAYS_VALUE.format(days=days) if days > 0 else t.DAYS_NONE


def _stock(product: Product) -> str:
    if product.stock is None:
        return t.STOCK_UNLIMITED
    return t.STOCK_VALUE.format(stock=product.stock) if product.stock > 0 else t.STOCK_EMPTY


async def _show_product(
    event: Event, app: App, session: AsyncSession, state: FSMContext, user: User, product: Product, note: str = "", *, photo_index: int = 0
) -> None:
    quote = await _quote(session, state, user, product, app)
    discount = ""
    if quote.discount_amount:
        applied = common.DISCOUNT_APPLIED.format(code=esc(quote.code), amount=money(quote.discount_amount))
        discount = t.PRICE_AFTER_DISCOUNT.format(applied=applied, final=money(quote.final_price))
    photos = vs.product_photos(product)
    idx = (photo_index % len(photos)) if photos else 0
    photo_id = photos[idx] if photos else None
    text = t.PRODUCT.format(
        title=esc(product.title), price=money(product.price), days=_days(product.days), stock=_stock(product),
        usd_line=t.USD_LINE.format(usd=rates.format_usd(product.price_usd)) if product.price_usd is not None else "",
        description=t.DESCRIPTION_BLOCK.format(description=esc(product.description)) if product.description else "",
        discount=discount,
        delivery=t.DELIVERY_INSTANT_BADGE if vs.instant_ready(product)
        else (t.NUMBER_DELIVERY.format(app=vs.NUMBER_APPS[app_key]) if (app_key := vs.number_app(product))
              else t.DELIVERY_DEFAULT),
    )
    if len(photos) > 1:
        text = text.replace(
            f"<b>{esc(product.title)}</b>",
            f"<b>{esc(product.title)}</b>\n🖼 تصویر <b>{idx + 1}</b> از <b>{len(photos)}</b> (از دکمه‌های ⏮ ⏭ زیر استفاده کنید)",
            1,
        )
    if note:
        text = f"{note}\n\n{text}"
    await render(
        event,
        app,
        text,
        kb.product(product, vs.in_stock(product), photo_index=idx, photo_count=len(photos)),
        photo=photo_id,
    )


async def _product_or_home(call: CallbackQuery, app: App, session: AsyncSession, product_id: int) -> Product | None:
    product = await vs.sellable(session, product_id)
    if product is None:
        await call.answer(t.UNAVAILABLE, show_alert=True)
        await show_home(call, app, session)
    return product


@router.callback_query(kb.GsCB.filter(F.action == "prod"))
async def cb_product(
    call: CallbackQuery, callback_data: kb.GsCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    await state.set_state(None)
    product = await _product_or_home(call, app, session, callback_data.id)
    if product is not None:
        await _show_product(call, app, session, state, user, product, photo_index=int(callback_data.page or 0))


# ---------------------------------------------------------------------------- discount code


@router.callback_query(kb.GsCB.filter(F.action == "disc"))
async def cb_discount(
    call: CallbackQuery, callback_data: kb.GsCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    product = await _product_or_home(call, app, session, callback_data.id)
    if product is None:
        return
    await state.set_state(VirtualBuy.discount)
    await state.update_data(vs_disc=product.id)
    await render(call, app, common.ENTER_DISCOUNT, kb.cancel_to(kb.GsCB(action="prod", id=product.id)))


@router.message(VirtualBuy.discount)
async def msg_discount(message: Message, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    product = await vs.sellable(session, (await state.get_data()).get("vs_disc"))
    if product is None:
        await state.set_state(None)
        await show_home(message, app, session)
        return
    cancel = kb.cancel_to(kb.GsCB(action="prod", id=product.id))
    if not message.text:
        await render(message, app, f"{common.SEND_TEXT}\n\n{common.ENTER_DISCOUNT}", cancel)
        return
    try:
        quote = await quote_price(session, user_id=user.id, kind=vs.KIND, base_price=product.price, code=message.text[:64], app=app)
    except DiscountError as exc:
        error = common.DISCOUNT_ERRORS.get(exc.reason, common.DISCOUNT_ERRORS["not_found"])
        await render(message, app, f"{error}\n\n{common.ENTER_DISCOUNT}", cancel)
        return
    await state.set_state(None)
    await state.update_data(vs_code={"id": product.id, "code": quote.code})
    await _show_product(message, app, session, state, user, product)


# ---------------------------------------------------------------------------- buy


async def _show_confirm(
    event: Event, app: App, session: AsyncSession, state: FSMContext, user: User, product: Product, value: str | None
) -> None:
    quote = await _quote(session, state, user, product, app)
    text = t.CONFIRM.format(
        title=esc(product.title),
        input_line=t.CONFIRM_INPUT_LINE.format(value=esc(value)) if value else "",
        price=money(product.price),
        discount_line=t.CONFIRM_DISCOUNT_LINE.format(code=esc(quote.code), amount=money(quote.discount_amount))
        if quote.discount_amount else "",
        final=money(quote.final_price),
        balance=money(user.balance),
    )
    await state.update_data(vs_pay={"product": product.id, "input": value})
    await render(event, app, text, kb.confirm(product.id))


def _ask_input(product: Product, error: str = "") -> str:
    text = t.ASK_INPUT.format(title=esc(product.title), prompt=esc(vs.input_prompt(product)))
    return f"{error}\n\n{text}" if error else text


@router.callback_query(kb.GsCB.filter(F.action == "buy"))
async def cb_buy(
    call: CallbackQuery, callback_data: kb.GsCB, app: App, session: AsyncSession, state: FSMContext, user: User
) -> None:
    product = await _product_or_home(call, app, session, callback_data.id)
    if product is None:
        return
    if not vs.in_stock(product):
        await call.answer(t.SOLD_OUT, show_alert=True)
        return
    if vs.input_prompt(product):
        await state.set_state(VirtualBuy.customer_input)
        await state.update_data(vs_buy=product.id)
        await render(call, app, _ask_input(product), kb.cancel_to(kb.GsCB(action="prod", id=product.id)))
        return
    await state.set_state(None)
    await _show_confirm(call, app, session, state, user, product, None)


@router.message(VirtualBuy.customer_input)
async def msg_input(message: Message, app: App, session: AsyncSession, state: FSMContext, user: User) -> None:
    product = await vs.sellable(session, (await state.get_data()).get("vs_buy"))
    if product is None:
        await state.set_state(None)
        await show_home(message, app, session)
        return
    value = (message.text or "").strip()
    if not value or len(value) > vs.INPUT_MAX:
        await render(message, app, _ask_input(product, t.ERR_INPUT), kb.cancel_to(kb.GsCB(action="prod", id=product.id)))
        return
    await state.set_state(None)
    await _show_confirm(message, app, session, state, user, product, value)


@router.callback_query(kb.GsCB.filter(F.action == "pay"))
async def cb_pay(
    call: CallbackQuery, callback_data: kb.GsCB, app: App, session: AsyncSession, state: FSMContext, user: User, bot: Bot
) -> None:
    key = BUY_LOCK.format(id=user.id)
    if not await _lock(app, key):
        await call.answer(t.PROCESSING, show_alert=True)
        return
    try:
        await _pay(call, callback_data.id, app, session, state, user, bot)
    finally:
        await _unlock(app, key)


async def _pay(
    call: CallbackQuery, product_id: int, app: App, session: AsyncSession, state: FSMContext, user: User, bot: Bot
) -> None:
    pending = (await state.get_data()).get("vs_pay") or {}
    product = await _product_or_home(call, app, session, product_id)
    if product is None:
        return
    if pending.get("product") != product_id or (vs.input_prompt(product) and not pending.get("input")):
        await call.answer(t.ORDER_EXPIRED, show_alert=True)
        await _show_product(call, app, session, state, user, product)
        return
    await state.update_data(vs_pay=None)  # one click = one purchase
    value = pending.get("input") if vs.input_prompt(product) else None
    code = _code_for(await state.get_data(), product.id)
    try:
        quote = await quote_price(session, user_id=user.id, kind=vs.KIND, base_price=product.price, code=code, app=app)
        service, result = await vs.place_order(
            session, app, user_id=user.id, product_id=product.id, quote=quote, customer_input=value
        )
    except DiscountError as exc:
        await state.update_data(vs_code=None)
        await call.answer(common.DISCOUNT_ERRORS.get(exc.reason, common.ERROR), show_alert=True)
        await _show_product(call, app, session, state, user, product)
        return
    except vs.VirtualError as exc:
        await call.answer(t.SOLD_OUT if exc.reason == "sold_out" else t.UNAVAILABLE, show_alert=True)
        await show_home(call, app, session)
        return
    except InsufficientBalance as exc:
        text = common.INSUFFICIENT_BALANCE.format(
            balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
        )
        await render(call, app, text, insufficient_balance(exc.missing, kb.GsCB(action="prod", id=product.id)))
        return
    service_id, invoice_code, title, amount = service.id, result.invoice.code, product.title, quote.final_price
    auto_delivered = service.status == ServiceStatus.ACTIVE.value
    dl_url = vs.delivery_url(product) if auto_delivered else ""
    d_files = vs.delivery_files(product) if auto_delivered else []
    d_body = ""
    if auto_delivered:
        parts = []
        if note_txt := vs.delivery_note(product):
            parts.append(esc(note_txt))
        if dl_url:
            parts.append(f"🔗 لینک دانلود:\n{esc(dl_url)}")
        if parts:
            d_body = "\n\n" + "\n\n".join(parts)
    await session.commit()
    await state.update_data(vs_code=None)
    if result.referrer_id:
        await safe_send(bot, result.referrer_id, reseller_texts.REFERRAL_REWARD.format(amount=money(result.referral_amount)))
    if auto_delivered:
        text = t.ORDER_INSTANT_DELIVERED.format(
            title=esc(title), amount=money(amount), code=esc(invoice_code), delivery_body=d_body
        )
        await render(call, app, text, kb.order_registered(service_id, download_url=dl_url))
        if d_files:
            for idx_f, (d_fid, d_fkind, d_fname) in enumerate(d_files, 1):
                cap = f"📎 {title}" + (f" ({idx_f}/{len(d_files)})" if len(d_files) > 1 else "")
                await filehost.send_delivery_media(
                    bot, user.id, d_fid, d_fkind,
                    caption=cap[:1024],
                )
    else:
        text = t.ORDER_REGISTERED.format(title=esc(title), amount=money(amount), code=esc(invoice_code))
        await render(call, app, text, kb.order_registered(service_id))
    handle = f" @{esc(user.username)}" if user.username else ""
    if auto_delivered:
        note = t.NEW_INSTANT_ORDER.format(
            id=service_id,
            user=f"{esc(user.full_name or '—')}{handle} (<code>{user.id}</code>)",
            title=esc(title),
            input_line=t.ORDER_INPUT_LINE.format(value=esc(value)) if value else "",
            amount=money(amount),
            code=esc(invoice_code),
            time=jdatetime_str(datetime.now(app.config.tz), app.config.tz),
        )
        await notify_admins(bot, app, note)
    else:
        note = t.NEW_ORDER.format(
            id=service_id,
            user=f"{esc(user.full_name or '—')}{handle} (<code>{user.id}</code>)",
            title=esc(title),
            input_line=t.ORDER_INPUT_LINE.format(value=esc(value)) if value else "",
            amount=money(amount),
            code=esc(invoice_code),
            time=jdatetime_str(datetime.now(app.config.tz), app.config.tz),
        )
        await notify_admins(bot, app, note, kb.notify_order(service_id))


# ---------------------------------------------------------------------------- my order


def order_text(app: App, service: Service, number_app: str | None = None) -> str:
    """`number_app`: the order is a virtual number for this app (adds the login guide and the last code)."""
    order = service.virtual
    status = common.SERVICE_STATUS.get(service.status, service.status)
    delivery = ""
    if order is not None and order.delivery_text and service.status != ServiceStatus.CANCELLED.value:
        delivery = t.ORDER_DELIVERY.format(text=esc(order.delivery_text))
    elif service.status == ServiceStatus.CANCELLED.value and order is not None and order.reject_reason:
        delivery = t.ORDER_REJECTED.format(reason=esc(order.reject_reason))
    elif service.status == ServiceStatus.PENDING.value:
        delivery = t.ORDER_WAITING
    if number_app and order is not None and service.status == ServiceStatus.ACTIVE.value:
        delivery += t.NUMBER_GUIDE.format(app=vs.NUMBER_APPS[number_app])
        if order.login_codes:
            last = order.login_codes[-1]
            delivery += t.NUMBER_CODES_LINE.format(code=esc(last.get("code", "")), time=_when(app, last.get("at")))
        if order.code_requested_at is not None:
            delivery += t.NUMBER_CODE_WAITING
    return t.ORDER.format(
        title=esc(service.title),
        status=status,
        price=money(service.price),
        created=jdatetime_str(service.created_at, app.config.tz),
        input_line=t.ORDER_INPUT_LINE.format(value=esc(fit(order.customer_input, 300)))
        if order is not None and order.customer_input else "",
        expires_line=t.ORDER_EXPIRES_LINE.format(date=jdate(service.expires_at, app.config.tz))
        if service.expires_at else "",
        delivery=delivery,
    )


@router.callback_query(ServiceCB.filter(F.kind == "virtual"))
async def cb_view(call: CallbackQuery, callback_data: ServiceCB, app: App, session: AsyncSession, user: User) -> None:
    service = await session.get(Service, callback_data.id)
    if service is None or service.user_id != user.id or service.kind != vs.KIND.value:
        await call.answer(t.NOT_YOURS, show_alert=True)
        return
    await _show_order(call, app, session, service)


async def _show_order(event: Event, app: App, session: AsyncSession, service: Service) -> None:
    product = await session.get(Product, service.product_id) if service.product_id else None
    number = vs.number_app(product)
    get_code = number is not None and service.status == ServiceStatus.ACTIVE.value
    order = service.virtual
    has_file = (
        order is not None and bool(order.delivery_file_id)
        and service.status != ServiceStatus.CANCELLED.value
    )
    dl_url = vs.delivery_url(product) if service.status != ServiceStatus.CANCELLED.value else ""
    await render(
        event, app, order_text(app, service, number),
        kb.order_view(service.id, get_code=get_code, has_file=has_file, download_url=dl_url),
    )


@router.callback_query(kb.GsCB.filter(F.action == "file"))
async def cb_get_file(
    call: CallbackQuery, callback_data: kb.GsCB, app: App, session: AsyncSession, user: User, bot: Bot
) -> None:
    """Re-send the file the admin delivered with this order (a .conf / .ovpn / any document or photo)."""
    service = await session.get(Service, callback_data.id)
    if service is None or service.user_id != user.id or service.kind != vs.KIND.value:
        await call.answer(t.NOT_YOURS, show_alert=True)
        return
    order = service.virtual
    if order is None or not order.delivery_file_id or service.status == ServiceStatus.CANCELLED.value:
        await call.answer(t.FILE_NONE, show_alert=True)
        return
    product = await session.get(Product, service.product_id) if service.product_id else None
    prod_files = vs.delivery_files(product)
    if product is not None and prod_files and order.delivery_file_id == prod_files[0][0]:
        sent_any = False
        for idx_f, (d_fid, d_fkind, _) in enumerate(prod_files, 1):
            cap = f"📎 {product.title}" + (f" ({idx_f}/{len(prod_files)})" if len(prod_files) > 1 else "")
            if await filehost.send_delivery_media(bot, user.id, d_fid, d_fkind, caption=cap[:1024]):
                sent_any = True
        sent = sent_any
    else:
        _, prod_kind, _ = vs.delivery_file(product)
        kind = prod_kind if product is not None and order.delivery_file_id == (product.specs or {}).get("delivery_file_id") else (order.delivery_file_type or "document")
        sent = await filehost.send_delivery_media(bot, user.id, order.delivery_file_id, kind)
    if not sent:
        await call.answer(t.FILE_NONE, show_alert=True)
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(t.FILE_RESENT)


def _when(app: App, value: object) -> str:
    try:
        return jdatetime_str(datetime.fromisoformat(str(value)), app.config.tz)
    except (TypeError, ValueError):
        return "—"


@router.callback_query(kb.GsCB.filter(F.action == "code"))
async def cb_request_code(
    call: CallbackQuery, callback_data: kb.GsCB, app: App, session: AsyncSession, user: User, bot: Bot
) -> None:
    """The buyer of a delivered virtual number asks for its login code: the admins are notified."""
    try:
        service, order = await vs.request_code(session, callback_data.id, user.id)
    except vs.VirtualError as exc:
        message = {"cooldown": t.CODE_COOLDOWN, "not_found": t.NOT_YOURS}.get(exc.reason, t.CODE_NOT_READY)
        await call.answer(message, show_alert=True)
        return
    product = await session.get(Product, service.product_id) if service.product_id else None
    app_name = vs.NUMBER_APPS.get(vs.number_app(product) or "telegram", "")
    service_id, title, number = service.id, service.title, (order.delivery_text or "").split("\n")[0]
    await session.commit()
    handle = f" @{esc(user.username)}" if user.username else ""
    note = t.ADMIN_CODE_REQUEST.format(
        app=app_name, id=service_id, title=esc(title), user=f"{esc(user.full_name or '—')}{handle} (<code>{user.id}</code>)",
        number=esc(number), time=jdatetime_str(datetime.now(app.config.tz), app.config.tz),
    )
    await notify_admins(bot, app, note, kb.code_request(service_id))
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(t.CODE_REQUESTED, show_alert=True)
    service = await session.get(Service, service_id, populate_existing=True)
    if service is not None:
        await _show_order(call, app, session, service)
