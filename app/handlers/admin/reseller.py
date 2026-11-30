"""Reseller admin (AdminCB section='reseller'): products CRUD (step-by-step FSM, automatic or manual
delivery), pending deliveries (manual delivery FSM, retry automatic delivery, reject + refund), all
accounts (edit credentials, suspend) and the "توضیحات" text (K.RESELLER_INFO).

Admin notifications may be clicked in the support group, so handlers never rely on the `user`
argument (only injected in private chats) and use `call.from_user.id` for the acting admin.

Owner: feature D.
"""

from __future__ import annotations

from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ProductKind, ServiceStatus
from app.db.models import Panel, Product, ResellerAccount, Service
from app.filters import IsAdmin
from app.handlers.user.reseller import (
    AUTO_PANEL_TYPES,
    DELIVERY_LOCK,
    account_label,
    acquire_lock,
    credentials_text,
    decrypt_password,
    deliver_automatically,
    describe_user,
    fmt_days,
    fmt_expiry,
    fmt_traffic,
    fmt_users,
    load_order,
    lock_held,
    product_specs,
    purchase_invoice,
    release_lock,
    start_period,
    usable_panel,
    utcnow,
    valid_url,
)
from app.keyboards import reseller as kb
from app.keyboards.common import AdminCB
from app.services import rates
from app.services import purchase
from app.services.notify import safe_send
from app.services.settings import K
from app.states.reseller import (
    NovaTestConfig,
    ResellerDeliver,
    ResellerInfo,
    ResellerProductEdit,
    ResellerProductForm,
    ResellerReject,
)
from app.texts import common
from app.texts import reseller as texts
from app.ui.screen import render
from app.utils.codes import random_password
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, fit, money, num, parse_int

router = Router(name="admin.reseller")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

A = kb.AdminResellerCB
KIND = ProductKind.RESELLER
PAGE = 10

FIELDS = ("title", "traffic", "users", "delivery", "panel_type", "days", "price", "description")
ADD_STATES = {field: getattr(ResellerProductForm, field) for field in FIELDS}
FIELD_BY_STATE = {state.state: field for field, state in ADD_STATES.items()}
NUMBER_RANGES = {"traffic": (0, 1_000_000), "users": (0, 1_000_000), "days": (0, 3650)}
PRICE_RANGE = (1_000, 1_000_000_000)
SPEC_KEYS = {"traffic": "traffic_gb", "users": "users", "panel_type": "panel_type"}
DELIVER_STEPS = ("url", "username", "password", "notes")
DELIVER_NEXT = {"url": "username", "username": "password", "password": "notes", "notes": "confirm"}


def _with_notice(notice: str | None, text: str) -> str:
    return f"{notice}\n\n{text}" if notice else text


# ======================================================================= home


async def _render_home(event: CallbackQuery | Message, app: App, session: AsyncSession, notice: str | None = None) -> None:
    total, active = (
        await session.execute(
            select(func.count(Product.id), func.count(Product.id).filter(Product.is_active.is_(True))).where(
                Product.kind == KIND.value
            )
        )
    ).one()
    pending, accounts = (
        await session.execute(
            select(
                func.count(Service.id).filter(Service.status == ServiceStatus.PENDING.value),
                func.count(Service.id).filter(Service.status == ServiceStatus.ACTIVE.value),
            ).where(Service.kind == KIND.value)
        )
    ).one()
    text = texts.ADMIN_HOME.format(active=active, total=total, pending=pending, accounts=accounts)
    has_nova = bool(await _nova_panels(session))
    await render(event, app, _with_notice(notice, text), kb.admin_home_kb(has_nova=has_nova))


@router.callback_query(AdminCB.filter(F.section == "reseller"))
@router.callback_query(A.filter(F.action == "home"))
async def reseller_admin_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _render_home(call, app, session)


# ======================================================================= products


def _admin_product_label(product: Product) -> str:
    icon = "✅" if product.is_active else "⛔️"
    price = f" | {num(product.price)} {icon}"
    return fit(product.title, max(8, 32 - len(price))) + price


async def _render_products(
    event: CallbackQuery | Message, app: App, session: AsyncSession, page: int = 0, notice: str | None = None
) -> None:
    query = select(Product).where(Product.kind == KIND.value).order_by(Product.sort_order, Product.price, Product.id)
    products = (await session.execute(query.offset(page * PAGE).limit(PAGE + 1))).scalars().all()
    if not products and page > 0:
        page = 0
        products = (await session.execute(query.limit(PAGE + 1))).scalars().all()
    text = texts.ADMIN_PRODUCTS if products else texts.ADMIN_PRODUCTS_EMPTY
    items = [(p.id, _admin_product_label(p)) for p in products[:PAGE]]
    await render(event, app, _with_notice(notice, text), kb.admin_products_kb(items, page, len(products) > PAGE))


@router.callback_query(A.filter(F.action == "prods"))
async def reseller_products(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    await _render_products(call, app, session, max(0, callback_data.id))


async def _get_product(session: AsyncSession, product_id: int | None) -> Product | None:
    if not product_id:
        return None
    product = await session.get(Product, product_id)
    return product if product is not None and product.kind == KIND.value else None


async def _delivery_label(session: AsyncSession, panel_id: int | None) -> str:
    if panel_id is None:
        return texts.ADMIN_DELIVERY_MANUAL
    panel = await usable_panel(session, panel_id)
    return texts.ADMIN_DELIVERY_AUTO.format(panel=esc(panel.name)) if panel else texts.ADMIN_DELIVERY_AUTO_BROKEN


async def _render_product(
    event: CallbackQuery | Message, app: App, session: AsyncSession, product: Product, notice: str | None = None
) -> None:
    traffic, users, panel_type = product_specs(product)
    sold = (
        await session.execute(select(func.count(Service.id)).where(Service.product_id == product.id))
    ).scalar_one()
    text = texts.ADMIN_PRODUCT.format(
        id=product.id,
        title=esc(product.title),
        traffic=fmt_traffic(traffic),
        users=fmt_users(users),
        delivery=await _delivery_label(session, product.panel_id),
        panel_type=esc(panel_type) if panel_type else texts.NO_VALUE,
        days=fmt_days(product.days),
        price=rates.item_price(product),
        status=texts.PRODUCT_ACTIVE if product.is_active else texts.PRODUCT_INACTIVE,
        sold=num(sold),
        description=product.description or texts.NO_VALUE,
    )
    await render(event, app, _with_notice(notice, text), kb.admin_product_kb(product.id, product.is_active))


async def _product_or_list(
    call: CallbackQuery, app: App, session: AsyncSession, product_id: int
) -> Product | None:
    product = await _get_product(session, product_id)
    if product is None:
        await call.answer(texts.PRODUCT_NOT_FOUND, show_alert=True)
        await _render_products(call, app, session)
    return product


@router.callback_query(A.filter(F.action == "prod"))
async def reseller_product(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    product = await _product_or_list(call, app, session, callback_data.id)
    if product is not None:
        await _render_product(call, app, session, product)


@router.callback_query(A.filter(F.action == "ptoggle"))
async def reseller_product_toggle(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    product = await _product_or_list(call, app, session, callback_data.id)
    if product is None:
        return
    product.is_active = not product.is_active
    await session.commit()
    await _render_product(call, app, session, product, texts.PRODUCT_UPDATED)


@router.callback_query(A.filter(F.action == "pdel"))
async def reseller_product_delete(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    product = await _product_or_list(call, app, session, callback_data.id)
    if product is not None:
        text = texts.PRODUCT_DELETE_CONFIRM.format(title=esc(product.title))
        await render(call, app, text, kb.delete_confirm_kb(product.id))


@router.callback_query(A.filter(F.action == "pdelok"))
async def reseller_product_delete_confirm(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    product = await _product_or_list(call, app, session, callback_data.id)
    if product is None:
        return
    pending = (
        await session.execute(
            select(func.count(Service.id)).where(
                Service.product_id == product.id, Service.status == ServiceStatus.PENDING.value
            )
        )
    ).scalar_one()
    if pending:
        await call.answer(texts.PRODUCT_HAS_PENDING, show_alert=True)
        await _render_product(call, app, session, product)
        return
    await session.delete(product)
    await session.commit()
    await _render_products(call, app, session, notice=texts.PRODUCT_DELETED)


# ---------------------------------------------------------------- product form (add + edit)


async def _field_prompt(
    session: AsyncSession, field: str, suggestion: str | None, cancel: kb.AdminResellerCB, *, editing: bool
) -> tuple[str, Any]:
    if field == "title":
        return texts.FORM_TITLE, kb.form_step_kb(cancel)
    if field == "traffic":
        return texts.FORM_TRAFFIC, kb.form_step_kb(cancel, unlimited=True)
    if field == "users":
        return texts.FORM_USERS, kb.form_step_kb(cancel, unlimited=True)
    if field == "delivery":
        panels = (
            await session.execute(
                select(Panel)
                .where(Panel.is_active.is_(True), Panel.type.in_(sorted(AUTO_PANEL_TYPES)))
                .order_by(Panel.id)
                .limit(20)
            )
        ).scalars().all()
        body = texts.FORM_DELIVERY + ("" if panels else texts.FORM_DELIVERY_NO_PANELS)
        return body, kb.delivery_choice_kb([(p.id, p.name) for p in panels], cancel)
    if field == "panel_type":
        body = texts.FORM_PANEL_TYPE
        if suggestion:
            body += texts.SUGGESTED_VALUE.format(value=esc(suggestion))
        return body, kb.form_step_kb(cancel, suggested=bool(suggestion))
    if field == "days":
        return texts.FORM_DAYS, kb.form_step_kb(cancel, unlimited=True)
    if field == "price":
        return texts.FORM_PRICE, kb.form_step_kb(cancel)
    return texts.FORM_DESCRIPTION, kb.form_step_kb(cancel, skip=not editing, clear=editing)


def _parse_field(field: str, message: Message) -> tuple[Any, str | None]:
    """Validate one typed answer -> (value, None) or (None, Persian error)."""
    if field == "delivery":
        return None, texts.ERR_CHOOSE_BUTTON
    if message.text is None:
        return None, common.SEND_TEXT
    raw = message.text.strip()
    if field == "title":
        return (raw, None) if 2 <= len(raw) <= 64 else (None, texts.ERR_TITLE)
    if field in NUMBER_RANGES:
        low, high = NUMBER_RANGES[field]
        value = parse_int(raw)
        if value is None or not low <= value <= high:
            return None, texts.ERR_NUMBER.format(min=num(low), max=num(high))
        return value, None
    if field == "price":
        value = rates.price_input(raw, PRICE_RANGE[0], PRICE_RANGE[1])  # int Toman or "$12.5"
        if value is None:
            return None, texts.ERR_PRICE
        return value, None
    if field == "panel_type":
        return (raw, None) if 2 <= len(raw) <= 32 else (None, texts.ERR_PANEL_TYPE)
    html = message.html_text.strip()
    if not raw or len(html) > 1000:
        return None, texts.ERR_DESCRIPTION
    return html, None


async def _form_context(state: FSMContext) -> tuple[str | None, bool]:
    """(field being asked, editing?) for the product add/edit forms."""
    current = await state.get_state()
    if current in FIELD_BY_STATE:
        return FIELD_BY_STATE[current], False
    if current == ResellerProductEdit.value.state:
        edit = (await state.get_data()).get("pe") or {}
        return edit.get("field"), True
    return None, False


async def _ask_add(
    event: CallbackQuery | Message, app: App, session: AsyncSession, state: FSMContext, field: str, error: str | None = None
) -> None:
    values = (await state.get_data()).get("pf") or {}
    body, markup = await _field_prompt(session, field, values.get("suggested"), A(action="prods"), editing=False)
    text = texts.FORM_HEADER.format(step=FIELDS.index(field) + 1) + body
    await state.set_state(ADD_STATES[field])
    await render(event, app, _with_notice(error, text), markup)


async def _show_add_confirm(
    event: CallbackQuery | Message, app: App, session: AsyncSession, state: FSMContext, error: str | None = None
) -> None:
    values = (await state.get_data()).get("pf") or {}
    if not all(key in values for key in FIELDS):
        await state.clear()
        await _render_products(event, app, session, notice=texts.FORM_EXPIRED)
        return
    text = texts.FORM_CONFIRM.format(
        title=esc(values["title"]),
        traffic=fmt_traffic(values["traffic"]),
        users=fmt_users(values["users"]),
        delivery=await _delivery_label(session, values["delivery"]),
        panel_type=esc(values["panel_type"]),
        days=fmt_days(values["days"]),
        price=rates.show_price_input(values["price"]),
        description=values["description"] or texts.NO_VALUE,
    )
    await state.set_state(ResellerProductForm.confirm)
    await render(event, app, _with_notice(error, text), kb.form_confirm_kb())


async def _store_add(
    event: CallbackQuery | Message, app: App, session: AsyncSession, state: FSMContext, field: str, value: Any
) -> None:
    values = dict((await state.get_data()).get("pf") or {})
    values[field] = value
    await state.update_data(pf=values)
    position = FIELDS.index(field)
    if position + 1 < len(FIELDS):
        await _ask_add(event, app, session, state, FIELDS[position + 1])
    else:
        await _show_add_confirm(event, app, session, state)


def _current_value(product: Product, field: str, delivery_label: str) -> str:
    traffic, users, panel_type = product_specs(product)
    return {
        "title": esc(product.title),
        "traffic": fmt_traffic(traffic),
        "users": fmt_users(users),
        "delivery": delivery_label,
        "panel_type": esc(panel_type) if panel_type else texts.NO_VALUE,
        "days": fmt_days(product.days),
        "price": rates.item_price(product),
        "description": product.description or texts.NO_VALUE,
    }[field]


async def _ask_edit(
    event: CallbackQuery | Message, app: App, session: AsyncSession, state: FSMContext, error: str | None = None
) -> None:
    edit = (await state.get_data()).get("pe") or {}
    product = await _get_product(session, edit.get("id"))
    if product is None or edit.get("field") not in FIELDS:
        await state.clear()
        await _render_products(event, app, session, notice=texts.PRODUCT_NOT_FOUND)
        return
    field = edit["field"]
    body, markup = await _field_prompt(
        session, field, edit.get("suggested"), A(action="prod", id=product.id), editing=True
    )
    current = _current_value(product, field, await _delivery_label(session, product.panel_id))
    text = texts.EDIT_HEADER.format(title=esc(product.title)) + body + texts.PRODUCT_CURRENT_VALUE.format(value=current)
    await state.set_state(ResellerProductEdit.value)
    await render(event, app, _with_notice(error, text), markup)


async def _apply_edit(
    event: CallbackQuery | Message, app: App, session: AsyncSession, state: FSMContext, value: Any
) -> None:
    edit = (await state.get_data()).get("pe") or {}
    product = await _get_product(session, edit.get("id"))
    field = edit.get("field")
    await state.clear()
    if product is None or field not in FIELDS:
        await _render_products(event, app, session, notice=texts.PRODUCT_NOT_FOUND)
        return
    if field in SPEC_KEYS:
        specs = dict(product.specs or {})
        specs[SPEC_KEYS[field]] = value
        product.specs = specs
    elif field == "delivery":
        product.panel_id = value
    else:
        setattr(product, field, value)
    await session.commit()
    await _render_product(event, app, session, product, texts.PRODUCT_UPDATED)


async def _accept(
    event: CallbackQuery | Message, app: App, session: AsyncSession, state: FSMContext, field: str, value: Any, editing: bool
) -> None:
    if editing:
        await _apply_edit(event, app, session, state, value)
    else:
        await _store_add(event, app, session, state, field, value)


@router.callback_query(A.filter(F.action == "padd"))
async def reseller_product_add(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await state.update_data(pf={})
    await _ask_add(call, app, session, state, "title")


@router.message(StateFilter(*ADD_STATES.values()))
async def reseller_product_add_input(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    field = FIELD_BY_STATE[await state.get_state()]
    value, error = _parse_field(field, message)
    if error:
        await _ask_add(message, app, session, state, field, error)
        return
    await _store_add(message, app, session, state, field, value)


@router.message(ResellerProductForm.confirm)
async def reseller_product_confirm_input(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _show_add_confirm(message, app, session, state, texts.ERR_CHOOSE_BUTTON)


@router.callback_query(A.filter(F.action == "pedit"))
async def reseller_product_edit(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    product = await _product_or_list(call, app, session, callback_data.id)
    if product is None:
        return
    if callback_data.arg not in FIELDS:
        await call.answer(common.ERROR, show_alert=True)
        return
    panel = await usable_panel(session, product.panel_id)
    suggestion = texts.PANEL_TYPE_LABELS.get(panel.type) if panel is not None else None
    await state.update_data(pe={"id": product.id, "field": callback_data.arg, "suggested": suggestion})
    await _ask_edit(call, app, session, state)


@router.message(ResellerProductEdit.value)
async def reseller_product_edit_input(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    field, _ = await _form_context(state)
    if field not in FIELDS:
        await state.clear()
        await _render_products(message, app, session, notice=texts.FORM_EXPIRED)
        return
    value, error = _parse_field(field, message)
    if error:
        await _ask_edit(message, app, session, state, error)
        return
    await _apply_edit(message, app, session, state, value)


async def _form_expired(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await call.answer(texts.FORM_EXPIRED, show_alert=True)
    await _render_products(call, app, session)


@router.callback_query(A.filter(F.action == "f_unl"))
async def reseller_form_unlimited(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    field, editing = await _form_context(state)
    if field not in NUMBER_RANGES:
        await _form_expired(call, app, session, state)
        return
    await _accept(call, app, session, state, field, 0, editing)


@router.callback_query(A.filter(F.action == "f_skip"))
async def reseller_form_skip(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    field, editing = await _form_context(state)
    if field != "description":
        await _form_expired(call, app, session, state)
        return
    await _accept(call, app, session, state, field, "", editing)


@router.callback_query(A.filter(F.action == "f_sugg"))
async def reseller_form_suggested(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    field, editing = await _form_context(state)
    data = await state.get_data()
    suggestion = ((data.get("pe") if editing else data.get("pf")) or {}).get("suggested")
    if field != "panel_type" or not suggestion:
        await _form_expired(call, app, session, state)
        return
    await _accept(call, app, session, state, field, suggestion, editing)


@router.callback_query(A.filter(F.action == "f_mode"))
async def reseller_form_delivery(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    field, editing = await _form_context(state)
    if field != "delivery":
        await _form_expired(call, app, session, state)
        return
    panel = None
    if callback_data.id:
        panel = await usable_panel(session, callback_data.id)
        if panel is None:
            if editing:
                await _ask_edit(call, app, session, state, texts.ERR_PANEL_GONE)
            else:
                await _ask_add(call, app, session, state, "delivery", texts.ERR_PANEL_GONE)
            return
    if not editing:
        values = dict((await state.get_data()).get("pf") or {})
        values["suggested"] = texts.PANEL_TYPE_LABELS.get(panel.type) if panel is not None else None
        await state.update_data(pf=values)
    await _accept(call, app, session, state, field, panel.id if panel is not None else None, editing)


@router.callback_query(A.filter(F.action == "f_save"))
async def reseller_form_save(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    values = (await state.get_data()).get("pf") or {}
    if await state.get_state() != ResellerProductForm.confirm.state or not all(key in values for key in FIELDS):
        await _form_expired(call, app, session, state)
        return
    if not await acquire_lock(app, f"vipbot:reseller:psave:{call.from_user.id}", 5):
        await call.answer(texts.PROCESSING, show_alert=True)
        return
    await state.clear()
    product = Product(
        kind=KIND.value,
        title=values["title"],
        description=values["description"] or "",
        price=values["price"],
        days=values["days"],
        panel_id=values["delivery"],
        specs={"traffic_gb": values["traffic"], "users": values["users"], "panel_type": values["panel_type"]},
        is_active=True,
    )
    session.add(product)
    await session.commit()
    await _render_product(call, app, session, product, texts.PRODUCT_SAVED)


# ======================================================================= orders / accounts lists


async def _render_services(
    event: CallbackQuery | Message, app: App, session: AsyncSession, *, pending: bool, page: int = 0
) -> None:
    conditions = [Service.kind == KIND.value]
    if pending:
        conditions.append(Service.status == ServiceStatus.PENDING.value)
    order = Service.id.asc() if pending else Service.id.desc()
    total = (await session.execute(select(func.count(Service.id)).where(*conditions))).scalar_one()
    if page * PAGE >= total:
        page = 0
    services = (
        await session.execute(select(Service).where(*conditions).order_by(order).offset(page * PAGE).limit(PAGE + 1))
    ).scalars().all()
    if pending:
        text = texts.ADMIN_PENDING.format(count=num(total)) if total else texts.ADMIN_PENDING_EMPTY
    else:
        text = texts.ADMIN_ACCOUNTS.format(count=num(total)) if total else texts.ADMIN_ACCOUNTS_EMPTY
    items = [(s.id, account_label(s)) for s in services[:PAGE]]
    action = "pending" if pending else "accounts"
    await render(event, app, text, kb.admin_services_kb(items, action, page, len(services) > PAGE))


@router.callback_query(A.filter(F.action == "pending"))
async def reseller_pending(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    await _render_services(call, app, session, pending=True, page=max(0, callback_data.id))


@router.callback_query(A.filter(F.action == "accounts"))
async def reseller_accounts(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    await _render_services(call, app, session, pending=False, page=max(0, callback_data.id))


def _status_text(service: Service) -> str:
    if service.status == ServiceStatus.PENDING:
        return texts.STATUS_PENDING
    return common.SERVICE_STATUS.get(service.status, service.status)


async def _render_account(
    event: CallbackQuery | Message, app: App, session: AsyncSession, service_id: int, notice: str | None = None
) -> None:
    service, account = await load_order(session, service_id)
    if service is None or account is None:
        await render(event, app, _with_notice(notice, common.NOT_FOUND), kb.admin_back_kb(A(action="accounts")))
        return
    product = await session.get(Product, service.product_id) if service.product_id else None
    delivered = account.delivered_at is not None
    retry_panel_id = account.panel_id or (product.panel_id if product is not None else None)
    lines: list[str] = []
    if delivered:
        when = jdatetime_str(account.delivered_at, app.config.tz)
        if account.auto:
            panel = await session.get(Panel, account.panel_id) if account.panel_id else None
            delivery = texts.ADMIN_DELIVERED_AUTO.format(panel=esc(panel.name if panel else texts.NO_VALUE), date=when)
        else:
            delivery = texts.ADMIN_DELIVERED_MANUAL.format(admin=account.delivered_by or texts.NO_VALUE, date=when)
        lines.append(texts.VIEW_URL.format(url=esc(account.panel_url or texts.NO_VALUE)))
        lines.append(texts.VIEW_USERNAME.format(username=esc(account.username or texts.NO_VALUE)))
        password = decrypt_password(app, account)
        lines.append(texts.VIEW_PASSWORD.format(password=esc(password)) if password else texts.VIEW_PASSWORD_UNREADABLE)
        if account.notes:
            lines.append(texts.VIEW_NOTES.format(notes=esc(account.notes)))
    else:
        panel = await session.get(Panel, retry_panel_id) if retry_panel_id else None
        delivery = (
            texts.ADMIN_WAITING_AUTO.format(panel=esc(panel.name)) if panel is not None else texts.ADMIN_WAITING_MANUAL
        )
        if account.username:
            lines.append(texts.VIEW_REQUESTED_USERNAME.format(username=esc(account.username)))
    if service.admin_note:
        lines.append(texts.ADMIN_REASON_LINE.format(note=esc(service.admin_note)))
    text = texts.ADMIN_ACCOUNT.format(
        id=service.id,
        user=await describe_user(session, service.user_id),
        title=esc(service.title),
        status=_status_text(service),
        delivery=delivery,
        credentials="".join(lines),
        price=money(service.price),
        created=jdatetime_str(service.created_at, app.config.tz),
        expires=fmt_expiry(app, service.expires_at),
    )
    markup = kb.admin_account_kb(
        service.id,
        pending=service.status == ServiceStatus.PENDING,
        delivered=delivered,
        can_retry=bool(retry_panel_id),
        status=service.status,
        url=valid_url(account.panel_url) if delivered else None,
    )
    await render(event, app, _with_notice(notice, text), markup)


@router.callback_query(A.filter(F.action == "acc"))
async def reseller_account(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    await _render_account(call, app, session, callback_data.id)


async def _pending_order(
    call: CallbackQuery, app: App, session: AsyncSession, service_id: int
) -> tuple[Service, ResellerAccount] | None:
    """The order if it still waits for delivery and nobody is delivering it right now; else alert."""
    service, account = await load_order(session, service_id)
    if service is None or account is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
        return None
    problem = None
    if account.delivered_at is not None:
        problem = texts.ALREADY_DELIVERED
    elif service.status != ServiceStatus.PENDING:
        problem = texts.NOT_PENDING
    elif await lock_held(app, DELIVERY_LOCK.format(id=service.id)):
        problem = texts.DELIVERY_BUSY
    if problem is not None:
        await call.answer(problem, show_alert=True)
        await _render_account(call, app, session, service.id)
        return None
    return service, account


# ======================================================================= manual delivery / credential edit FSM


async def _ask_deliver(
    event: CallbackQuery | Message,
    app: App,
    state: FSMContext,
    step: str,
    error: str | None = None,
    *,
    delete_user_message: bool = False,
) -> None:
    data = (await state.get_data()).get("rd") or {}
    service_id, editing = data["sid"], data.get("mode") == "edit"
    header = (texts.EDIT_CRED_HEADER if editing else texts.DELIVER_HEADER).format(
        id=service_id, step=DELIVER_STEPS.index(step) + 1
    )
    options: dict[str, bool] = {"keep": editing}
    if step == "url":
        body = texts.DELIVER_URL
        if editing:
            body += texts.CURRENT_VALUE.format(value=esc(data.get("url") or texts.NO_VALUE))
        elif data.get("suggested_url"):
            body += texts.SUGGESTED_VALUE.format(value=esc(data["suggested_url"]))
            options["suggested"] = True
    elif step == "username":
        body = texts.DELIVER_USERNAME
        if editing:
            body += texts.CURRENT_VALUE.format(value=esc(data.get("username") or texts.NO_VALUE))
        elif data.get("requested"):
            body += texts.REQUESTED_USERNAME.format(value=esc(data["requested"]))
            options["requested"] = True
    elif step == "password":
        body = texts.DELIVER_PASSWORD + (texts.KEEP_HINT if editing else "")
        options["random_password"] = True
    else:
        body = texts.DELIVER_NOTES
        if editing and data.get("notes"):
            body += texts.CURRENT_VALUE.format(value=esc(data["notes"]))
            options["clear"] = True
        options["skip"] = not editing
    await state.set_state(getattr(ResellerDeliver, step))
    markup = kb.deliver_step_kb(service_id, **options)
    await render(event, app, _with_notice(error, header + body), markup, delete_user_message=delete_user_message)


async def _deliver_confirm_screen(
    event: CallbackQuery | Message,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    error: str | None = None,
    *,
    delete_user_message: bool = False,
) -> None:
    data = (await state.get_data()).get("rd") or {}
    service, _ = await load_order(session, data["sid"])
    if service is None:
        await state.clear()
        await render(event, app, common.NOT_FOUND, kb.admin_back_kb(A(action="accounts")), delete_user_message=delete_user_message)
        return
    editing = data.get("mode") == "edit"
    try:
        password = app.cipher.decrypt(data.get("password_enc"))
    except ValueError:
        password = texts.NO_VALUE
    text = texts.DELIVER_CONFIRM.format(
        title=texts.EDIT_CONFIRM_TITLE if editing else texts.DELIVER_CONFIRM_TITLE,
        id=service.id,
        user=await describe_user(session, service.user_id),
        product=esc(service.title),
        url=esc(data.get("url") or texts.NO_VALUE),
        username=esc(data.get("username") or texts.NO_VALUE),
        password=esc(password or texts.NO_VALUE),
        notes=esc(data.get("notes") or texts.NO_VALUE),
        footer=texts.EDIT_CONFIRM_FOOTER if editing else texts.DELIVER_CONFIRM_FOOTER,
    )
    await state.set_state(ResellerDeliver.confirm)
    markup = kb.deliver_confirm_kb(service.id, editing)
    await render(event, app, _with_notice(error, text), markup, delete_user_message=delete_user_message)


async def _deliver_next(
    event: CallbackQuery | Message,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    step: str,
    value: Any,
    *,
    delete_user_message: bool = False,
) -> None:
    data = dict((await state.get_data()).get("rd") or {})
    data["password_enc" if step == "password" else step] = value
    await state.update_data(rd=data)
    following = DELIVER_NEXT[step]
    if following == "confirm":
        await _deliver_confirm_screen(event, app, session, state, delete_user_message=delete_user_message)
    else:
        await _ask_deliver(event, app, state, following, delete_user_message=delete_user_message)


@router.callback_query(A.filter(F.action == "deliver"))
async def reseller_deliver(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    found = await _pending_order(call, app, session, callback_data.id)
    if found is None:
        return
    service, account = found
    product = await session.get(Product, service.product_id) if service.product_id else None
    panel_id = account.panel_id or (product.panel_id if product is not None else None)
    panel = await session.get(Panel, panel_id) if panel_id else None
    await state.clear()
    await state.update_data(
        rd={
            "sid": service.id,
            "mode": "deliver",
            "suggested_url": valid_url(panel.base_url) if panel is not None else None,
            "requested": account.username,
        }
    )
    await _ask_deliver(call, app, state, "url")


@router.callback_query(A.filter(F.action == "cred"))
async def reseller_edit_credentials(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    service, account = await load_order(session, callback_data.id)
    if service is None or account is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
        return
    if account.delivered_at is None or service.status == ServiceStatus.CANCELLED:
        await call.answer(texts.ACCOUNT_STATE_CHANGED, show_alert=True)
        await _render_account(call, app, session, service.id)
        return
    await state.clear()
    await state.update_data(
        rd={
            "sid": service.id,
            "mode": "edit",
            "url": account.panel_url,
            "username": account.username,
            "password_enc": account.password_enc,
            "notes": account.notes,
        }
    )
    await _ask_deliver(call, app, state, "url")


def _deliver_step_of(current: str | None) -> str | None:
    if not current or not current.startswith(f"{ResellerDeliver.__full_group_name__}:"):
        return None
    return current.split(":", 1)[1]


@router.message(StateFilter(ResellerDeliver.url, ResellerDeliver.username, ResellerDeliver.password, ResellerDeliver.notes))
async def reseller_deliver_input(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    step = _deliver_step_of(await state.get_state())
    if step is None or not (await state.get_data()).get("rd"):
        await state.clear()
        return
    secret = step == "password"
    if message.text is None:
        await _ask_deliver(message, app, state, step, common.SEND_TEXT, delete_user_message=secret)
        return
    raw = message.text.strip()
    value: Any
    error: str | None = None
    if step == "url":
        value = valid_url(raw)
        error = None if value else texts.ERR_URL
    elif step == "username":
        value = raw
        if not 2 <= len(raw) <= 64 or any(ch.isspace() for ch in raw):
            error = texts.ERR_ADMIN_USERNAME
    elif step == "password":
        value = None
        if not 4 <= len(raw) <= 128 or any(ch.isspace() for ch in raw):
            error = texts.ERR_PASSWORD
        else:
            value = app.cipher.encrypt(raw)
    else:
        value = raw
        if not raw or len(raw) > 1000:
            error = texts.ERR_NOTES
    if error:
        await _ask_deliver(message, app, state, step, error, delete_user_message=secret)
        return
    await _deliver_next(message, app, session, state, step, value, delete_user_message=secret)


@router.message(ResellerDeliver.confirm)
async def reseller_deliver_confirm_input(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    if not (await state.get_data()).get("rd"):
        await state.clear()
        return
    await _deliver_confirm_screen(message, app, session, state, texts.ERR_CHOOSE_BUTTON)


async def _deliver_button_context(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> tuple[dict, str] | None:
    data = (await state.get_data()).get("rd")
    step = _deliver_step_of(await state.get_state())
    if not data or step is None or step == "confirm" or data.get("sid") != callback_data.id:
        await state.clear()
        await call.answer(texts.FORM_EXPIRED, show_alert=True)
        await _render_account(call, app, session, callback_data.id)
        return None
    return data, step


@router.callback_query(A.filter(F.action.in_({"d_sugg", "d_req", "d_rand", "d_skip", "d_clear"})))
async def reseller_deliver_button(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    found = await _deliver_button_context(call, callback_data, app, session, state)
    if found is None:
        return
    data, step = found
    editing = data.get("mode") == "edit"
    action = callback_data.action
    value: Any
    if action == "d_sugg" and step == "url" and data.get("suggested_url") and not editing:
        value = data["suggested_url"]
    elif action == "d_req" and step == "username" and data.get("requested") and not editing:
        value = data["requested"]
    elif action == "d_rand" and step == "password":
        value = app.cipher.encrypt(random_password())
    elif action == "d_skip" and editing:  # keep the current value
        value = data.get("password_enc" if step == "password" else step)
    elif step == "notes" and (action == "d_skip" or (action == "d_clear" and editing)):
        value = None  # skip (new delivery) or clear (edit) the optional notes
    else:
        await call.answer(texts.FORM_EXPIRED, show_alert=True)
        return
    await _deliver_next(call, app, session, state, step, value)


@router.callback_query(A.filter(F.action == "d_ok"))
async def reseller_deliver_save(
    call: CallbackQuery,
    callback_data: kb.AdminResellerCB,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    bot: Bot,
) -> None:
    data = (await state.get_data()).get("rd") or {}
    service_id = callback_data.id
    if await state.get_state() != ResellerDeliver.confirm.state or data.get("sid") != service_id:
        await state.clear()
        await call.answer(texts.FORM_EXPIRED, show_alert=True)
        await _render_account(call, app, session, service_id)
        return
    editing = data.get("mode") == "edit"
    key = DELIVERY_LOCK.format(id=service_id)
    if not await acquire_lock(app, key, 30):
        await call.answer(texts.DELIVERY_BUSY, show_alert=True)
        return
    try:
        service, account = await load_order(session, service_id, lock=True)
        problem = None
        if service is None or account is None:
            problem = common.NOT_FOUND
        elif editing and (account.delivered_at is None or service.status == ServiceStatus.CANCELLED):
            problem = texts.ACCOUNT_STATE_CHANGED
        elif not editing and account.delivered_at is not None:
            problem = texts.ALREADY_DELIVERED
        elif not editing and service.status != ServiceStatus.PENDING:
            problem = texts.NOT_PENDING
        if problem is not None:
            await session.commit()
            await state.clear()
            await call.answer(problem, show_alert=True)
            await _render_account(call, app, session, service_id)
            return
        account.panel_url = data.get("url")
        account.username = data.get("username")
        account.password_enc = data.get("password_enc")
        account.notes = data.get("notes")
        if not editing:
            now = utcnow()
            account.delivered_at = now
            account.delivered_by = call.from_user.id
            account.auto = False
            start_period(service, now)
            service.status = ServiceStatus.ACTIVE.value
        await session.commit()
    finally:
        await release_lock(app, key)
    await state.clear()
    title_line = texts.TITLE_UPDATED if editing else texts.TITLE_DELIVERED
    text = await credentials_text(app, session, service, account, title_line=title_line)
    sent = await safe_send(
        bot, service.user_id, text, kb.credentials_notification_kb(service.id, valid_url(account.panel_url))
    )
    result = (texts.CREDENTIALS_SAVED if editing else texts.DELIVERED_OK).format(id=service.id)
    if sent is None:
        result += texts.USER_NOT_NOTIFIED
    await render(call, app, result, kb.admin_result_kb(service.id))


# ======================================================================= retry automatic delivery


@router.callback_query(A.filter(F.action == "retry"))
async def reseller_retry(
    call: CallbackQuery,
    callback_data: kb.AdminResellerCB,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    bot: Bot,
) -> None:
    await state.clear()
    found = await _pending_order(call, app, session, callback_data.id)
    if found is None:
        return
    service, account = found
    product = await session.get(Product, service.product_id) if service.product_id else None
    if not (account.panel_id or (product is not None and product.panel_id)):
        await call.answer(texts.NO_AUTO_PANEL, show_alert=True)
        return
    service_id = service.id
    await render(call, app, texts.RETRYING)
    outcome = await deliver_automatically(app, session, service_id, admin_id=call.from_user.id)
    if not outcome.ok:
        if outcome.busy:
            notice = texts.DELIVERY_BUSY
        elif outcome.closed:
            notice = texts.NOT_PENDING
        else:
            notice = texts.RETRY_FAILED.format(reason=outcome.reason).rstrip()
        await _render_account(call, app, session, service_id, notice)
        return
    service, account = await load_order(session, service_id)
    assert service is not None and account is not None
    invoice = await purchase_invoice(session, service_id)
    text = await credentials_text(
        app,
        session,
        service,
        account,
        title_line=texts.TITLE_DELIVERED,
        password=outcome.password,
        code=invoice.code if invoice else None,
    )
    sent = await safe_send(
        bot, service.user_id, text, kb.credentials_notification_kb(service.id, valid_url(account.panel_url))
    )
    result = texts.RETRY_OK.format(id=service_id) + ("" if sent else texts.USER_NOT_NOTIFIED)
    await render(call, app, result, kb.admin_result_kb(service_id))


# ======================================================================= reject + refund


async def _reject_prompt(
    event: CallbackQuery | Message, app: App, session: AsyncSession, service: Service, error: str | None = None
) -> None:
    invoice = await purchase_invoice(session, service.id)
    text = texts.REJECT_REASON.format(
        id=service.id, title=esc(service.title), amount=money(invoice.amount if invoice else 0)
    )
    await render(event, app, _with_notice(error, text), kb.cancel_kb(A(action="acc", id=service.id)))


async def _reject_confirm_screen(
    event: CallbackQuery | Message, app: App, session: AsyncSession, state: FSMContext, error: str | None = None
) -> None:
    data = (await state.get_data()).get("rj") or {}
    service, _ = await load_order(session, data.get("sid") or 0)
    if service is None or not data.get("reason"):
        await state.clear()
        await render(event, app, common.NOT_FOUND, kb.admin_back_kb(A(action="pending")))
        return
    invoice = await purchase_invoice(session, service.id)
    text = texts.REJECT_CONFIRM.format(
        id=service.id,
        user=await describe_user(session, service.user_id),
        title=esc(service.title),
        amount=money(invoice.amount if invoice else 0),
        reason=esc(data["reason"]),
    )
    await state.set_state(ResellerReject.confirm)
    await render(event, app, _with_notice(error, text), kb.reject_confirm_kb(service.id))


@router.callback_query(A.filter(F.action == "reject"))
async def reseller_reject(
    call: CallbackQuery, callback_data: kb.AdminResellerCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    found = await _pending_order(call, app, session, callback_data.id)
    if found is None:
        return
    service, _ = found
    await state.clear()
    await state.set_state(ResellerReject.reason)
    await state.update_data(rj={"sid": service.id})
    await _reject_prompt(call, app, session, service)


@router.message(ResellerReject.reason)
async def reseller_reject_reason(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = (await state.get_data()).get("rj") or {}
    service, _ = await load_order(session, data.get("sid") or 0)
    if service is None:
        await state.clear()
        await render(message, app, common.NOT_FOUND, kb.admin_back_kb(A(action="pending")))
        return
    reason = (message.text or "").strip()
    if message.text is None or not 3 <= len(reason) <= 500:
        await _reject_prompt(message, app, session, service, common.SEND_TEXT if message.text is None else texts.ERR_REASON)
        return
    await state.update_data(rj={"sid": service.id, "reason": reason})
    await _reject_confirm_screen(message, app, session, state)


@router.message(ResellerReject.confirm)
async def reseller_reject_confirm_input(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _reject_confirm_screen(message, app, session, state, texts.ERR_CHOOSE_BUTTON)


@router.callback_query(A.filter(F.action == "rj_ok"))
async def reseller_reject_save(
    call: CallbackQuery,
    callback_data: kb.AdminResellerCB,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    bot: Bot,
) -> None:
    data = (await state.get_data()).get("rj") or {}
    service_id = callback_data.id
    if await state.get_state() != ResellerReject.confirm.state or data.get("sid") != service_id or not data.get("reason"):
        await state.clear()
        await call.answer(texts.FORM_EXPIRED, show_alert=True)
        await _render_account(call, app, session, service_id)
        return
    reason = data["reason"]
    key = DELIVERY_LOCK.format(id=service_id)
    if not await acquire_lock(app, key, 30):
        await call.answer(texts.DELIVERY_BUSY, show_alert=True)
        return
    try:
        service, account = await load_order(session, service_id, lock=True)
        problem = None
        if service is None or account is None:
            problem = common.NOT_FOUND
        elif account.delivered_at is not None:
            problem = texts.ALREADY_DELIVERED
        elif service.status != ServiceStatus.PENDING:
            problem = texts.NOT_PENDING
        if problem is not None:
            await session.commit()
            await state.clear()
            await call.answer(problem, show_alert=True)
            await _render_account(call, app, session, service_id)
            return
        invoice = await purchase_invoice(session, service_id)
        refund_invoice = (
            await purchase.refund(session, invoice, reason=reason, admin_id=call.from_user.id) if invoice else None
        )
        amount = refund_invoice.amount if refund_invoice is not None else 0
        code = refund_invoice.code if refund_invoice is not None else (invoice.code if invoice else texts.NO_VALUE)
        service.status = ServiceStatus.CANCELLED.value
        service.admin_note = reason
        await session.commit()
    finally:
        await release_lock(app, key)
    await state.clear()
    sent = await safe_send(
        bot,
        service.user_id,
        texts.USER_REFUNDED.format(title=esc(service.title), amount=money(amount), code=esc(code), reason=esc(reason)),
    )
    result = texts.REJECTED_OK.format(id=service_id, amount=money(amount)) + ("" if sent else texts.USER_NOT_NOTIFIED)
    await render(call, app, result, kb.admin_result_kb(service_id))


# ======================================================================= suspend / unsuspend


@router.callback_query(A.filter(F.action.in_({"susp", "unsusp"})))
async def reseller_suspend(
    call: CallbackQuery,
    callback_data: kb.AdminResellerCB,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    bot: Bot,
) -> None:
    await state.clear()
    service, account = await load_order(session, callback_data.id, lock=True)
    if service is None or account is None:
        await call.answer(common.NOT_FOUND, show_alert=True)
        return
    suspend = callback_data.action == "susp"
    expected = ServiceStatus.ACTIVE if suspend else ServiceStatus.SUSPENDED
    if service.status != expected or account.delivered_at is None:
        await session.commit()
        await call.answer(texts.ACCOUNT_STATE_CHANGED, show_alert=True)
        await _render_account(call, app, session, service.id)
        return
    if suspend:
        service.status = ServiceStatus.SUSPENDED.value
        user_text, notice = texts.USER_SUSPENDED, texts.ACCOUNT_SUSPENDED
    else:
        expired = service.expires_at is not None and service.expires_at <= utcnow()
        service.status = (ServiceStatus.EXPIRED if expired else ServiceStatus.ACTIVE).value
        user_text, notice = texts.USER_UNSUSPENDED, texts.ACCOUNT_UNSUSPENDED
    await session.commit()
    await safe_send(bot, service.user_id, user_text.format(title=esc(service.title)), kb.view_service_kb(service.id))
    await _render_account(call, app, session, service.id, notice + texts.ADMIN_SUSPEND_NOTE)


# ======================================================================= description text (K.RESELLER_INFO)


async def _info_prompt(event: CallbackQuery | Message, app: App, error: str | None = None) -> None:
    current = await app.settings.get(K.RESELLER_INFO)
    await render(event, app, _with_notice(error, texts.ADMIN_INFO.format(text=current)), kb.info_edit_kb())


@router.callback_query(A.filter(F.action == "info"))
async def reseller_info_edit(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(ResellerInfo.text)
    await _info_prompt(call, app)


@router.message(ResellerInfo.text)
async def reseller_info_input(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    if message.text is None:
        await _info_prompt(message, app, common.SEND_TEXT)
        return
    html = message.html_text.strip()
    if not 10 <= len(message.text.strip()) or len(html) > 3500:
        await _info_prompt(message, app, texts.ERR_INFO)
        return
    await app.settings.set(K.RESELLER_INFO, html)
    await state.clear()
    await _render_home(message, app, session, notice=texts.INFO_SAVED)


# ======================================================================= Nova test panel config


async def _nova_panels(session: AsyncSession) -> list[Panel]:
    return list(
        (
            await session.execute(
                select(Panel).where(Panel.type == "nova", Panel.is_active.is_(True)).order_by(Panel.id)
            )
        ).scalars().all()
    )


async def _render_nova_test(
    event: CallbackQuery | Message, app: App, session: AsyncSession, notice: str | None = None
) -> None:
    enabled = bool(await app.settings.get(K.NOVA_TEST_PANEL_ENABLED))
    panel_id = int(await app.settings.get(K.NOVA_TEST_PANEL_ID) or 0)
    gb = int(await app.settings.get(K.NOVA_TEST_PANEL_GB) or 0)
    days = int(await app.settings.get(K.NOVA_TEST_PANEL_DAYS) or 1)
    panel = await session.get(Panel, panel_id) if panel_id else None
    if panel is not None and (panel.type != "nova" or not panel.is_active):
        panel = None
    panel_name = esc(panel.name) if panel is not None else texts.BTN_NT_PANEL_AUTO
    text = texts.NOVA_TEST_ADMIN_SCREEN.format(
        status=texts.PRODUCT_ACTIVE if enabled else texts.PRODUCT_INACTIVE,
        panel=panel_name,
        gb=f"{gb} گیگابایت" if gb > 0 else "نامحدود",
        days=days,
    )
    await render(event, app, _with_notice(notice, text), kb.nova_test_admin_kb(enabled))


@router.callback_query(A.filter(F.action == "novatest"))
async def nova_test_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    if not await _nova_panels(session):
        await call.answer(texts.NOVA_TEST_NO_PANEL, show_alert=True)
        await _render_home(call, app, session)
        return
    await _render_nova_test(call, app, session)


@router.callback_query(A.filter(F.action == "nttog"))
async def nova_test_toggle(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    enabled = bool(await app.settings.get(K.NOVA_TEST_PANEL_ENABLED))
    if not enabled and not await _nova_panels(session):
        await call.answer(texts.NOVA_TEST_NO_PANEL, show_alert=True)
        return
    await app.settings.set(K.NOVA_TEST_PANEL_ENABLED, not enabled)
    await _render_nova_test(call, app, session, notice=texts.NOVA_TEST_SAVED)


@router.callback_query(A.filter(F.action == "ntgb"))
async def nova_test_gb(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(NovaTestConfig.value)
    await state.update_data(nt_field="gb")
    await render(call, app, texts.NOVA_TEST_ASK_GB, kb.admin_back_kb(A(action="novatest")))


@router.callback_query(A.filter(F.action == "ntdays"))
async def nova_test_days(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(NovaTestConfig.value)
    await state.update_data(nt_field="days")
    await render(call, app, texts.NOVA_TEST_ASK_DAYS, kb.admin_back_kb(A(action="novatest")))


@router.message(NovaTestConfig.value)
async def nova_test_value_input(
    message: Message, app: App, session: AsyncSession, state: FSMContext
) -> None:
    field = (await state.get_data()).get("nt_field")
    val = parse_int(message.text or "") if message.text else None
    if field == "gb":
        if val is None or val < 0 or val > 10000:
            await render(message, app, f"{texts.NOVA_TEST_BAD_NUMBER}\n\n{texts.NOVA_TEST_ASK_GB}", kb.admin_back_kb(A(action="novatest")))
            return
        await app.settings.set(K.NOVA_TEST_PANEL_GB, val)
    elif field == "days":
        if val is None or val < 1 or val > 365:
            await render(message, app, f"{texts.NOVA_TEST_BAD_NUMBER}\n\n{texts.NOVA_TEST_ASK_DAYS}", kb.admin_back_kb(A(action="novatest")))
            return
        await app.settings.set(K.NOVA_TEST_PANEL_DAYS, val)
    await state.clear()
    await _render_nova_test(message, app, session, notice=texts.NOVA_TEST_SAVED)


@router.callback_query(A.filter(F.action == "ntpanel"))
async def nova_test_panel_pick(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    panels = await _nova_panels(session)
    if not panels:
        await call.answer(texts.NOVA_TEST_NO_PANEL, show_alert=True)
        return
    selected_id = int(await app.settings.get(K.NOVA_TEST_PANEL_ID) or 0)
    await render(
        call,
        app,
        texts.NOVA_TEST_PICK_PANEL,
        kb.nova_test_panels_kb([(p.id, p.name) for p in panels], selected_id),
    )


@router.callback_query(A.filter(F.action == "ntsetpanel"))
async def nova_test_panel_set(
    call: CallbackQuery, callback_data: A, app: App, session: AsyncSession
) -> None:
    await app.settings.set(K.NOVA_TEST_PANEL_ID, callback_data.id)
    await _render_nova_test(call, app, session, notice=texts.NOVA_TEST_SAVED)


__all__ = ["router"]
