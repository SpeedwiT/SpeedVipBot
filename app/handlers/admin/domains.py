"""Domains admin (section='domains'): TLD prices CRUD, approve/reject orders, review nameservers.

Owner: feature C2.

Notifications about new orders / nameserver requests carry the same buttons as the admin detail
screen, so admins can act from their PM or the support group. Every action re-locks the rows and
checks the current state, so two admins clicking at once (or a double click) act only once.
Handlers never require `user`: in the support group there is no registered user row.
"""

from __future__ import annotations

import contextlib
from decimal import Decimal

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import DomainStatus, ServiceStatus
from app.db.models import DomainOrder, DomainTld, Service
from app.filters import IsAdmin
from app.keyboards import domain as kb
from app.keyboards.common import AdminCB
from app.keyboards.domain import AdDomCB, AdTldCB
from app.services import domains, rates
from app.services.domains import DomainInputError, DomainStateError
from app.services.notify import safe_send
from app.services.settings import K
from app.states.domain import AdminDomainOrder, AdminDomainTld
from app.texts import common
from app.texts import domain as texts
from app.ui.screen import render
from app.utils.jalali import jdate
from app.utils.text import esc, money, parse_int

router = Router(name="admin.domains")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

TEXT_INPUT = F.text & ~F.text.startswith("/")
MAX_TLD_BUTTONS = 80
SEARCH_LIMIT = 20


async def _alert(call: CallbackQuery, text: str) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(text, show_alert=True)


def _admin_name(event: Message | CallbackQuery) -> str:
    return esc(event.from_user.full_name or event.from_user.id) if event.from_user else "ادمین"


# ============================================================================================ home


async def _render_home(event: Message | CallbackQuery, app: App, session: AsyncSession, notice: str = "") -> None:
    counts = await domains.admin_counts(session)
    enabled = bool(await app.settings.get(K.DOMAIN_ENABLED))
    text = notice + texts.ADMIN_HOME.format(sales=texts.SALES_ON if enabled else texts.SALES_OFF, **counts)
    await render(event, app, text, kb.admin_home(counts, enabled))


@router.callback_query(AdminCB.filter(F.section == "domains"))
async def admin_home(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await _render_home(call, app, session)


@router.callback_query(AdDomCB.filter(F.action == "sales"))
async def toggle_sales(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    enabled = not bool(await app.settings.get(K.DOMAIN_ENABLED))
    await app.settings.set(K.DOMAIN_ENABLED, enabled)
    notice = (texts.SALES_TOGGLED_ON if enabled else texts.SALES_TOGGLED_OFF) + "\n\n"
    await _render_home(call, app, session, notice)


# ============================================================================================ TLDs


async def _render_tlds(event: Message | CallbackQuery, app: App, session: AsyncSession, notice: str = "") -> None:
    tlds = (
        await session.execute(
            select(DomainTld)
            .order_by(DomainTld.is_active.desc(), DomainTld.register_price, DomainTld.tld)
            .limit(MAX_TLD_BUTTONS)
        )
    ).scalars().all()
    items = [(t.id, kb.tld_label(domains.to_unicode(t.tld), t.register_price, t.is_active)) for t in tlds]
    await render(event, app, notice + (texts.ADMIN_TLDS if tlds else texts.ADMIN_TLDS_EMPTY), kb.admin_tlds(items))


async def _tld_domain_count(session: AsyncSession, tld: DomainTld) -> int:
    return (
        await session.execute(
            select(func.count())
            .select_from(DomainOrder)
            .join(Service, Service.id == DomainOrder.service_id)
            .where(
                DomainOrder.domain.endswith("." + tld.tld, autoescape=True),
                Service.status.in_([ServiceStatus.ACTIVE.value, ServiceStatus.PENDING.value]),
            )
        )
    ).scalar_one()


async def _render_tld(
    event: Message | CallbackQuery, app: App, session: AsyncSession, tld: DomainTld, notice: str = ""
) -> None:
    text = notice + texts.ADMIN_TLD.format(
        tld=esc(domains.to_unicode(tld.tld)),
        register=_price_label(tld.register_price, tld.register_price_usd),
        renew=_price_label(tld.renew_price, tld.renew_price_usd),
        status=texts.TLD_ACTIVE if tld.is_active else texts.TLD_INACTIVE,
        count=await _tld_domain_count(session, tld),
    )
    await render(event, app, text, kb.admin_tld(tld.id, tld.is_active))


async def _get_tld(call: CallbackQuery, app: App, session: AsyncSession, tld_id: int) -> DomainTld | None:
    tld = await session.get(DomainTld, tld_id)
    if tld is None:
        await _alert(call, common.NOT_FOUND)
        await _render_tlds(call, app, session)
    return tld


async def _tld_exists(session: AsyncSession, name: str, exclude_id: int | None = None) -> bool:
    query = select(DomainTld.id).where(DomainTld.tld == name)
    if exclude_id is not None:
        query = query.where(DomainTld.id != exclude_id)
    return (await session.execute(query.limit(1))).scalar_one_or_none() is not None


def _parse_price(text: str | None) -> int | None:
    value = parse_int(text)
    return value if value is not None and 0 < value <= domains.MAX_PRICE else None


def _price_input(text: str | None) -> int | str | None:
    """A typed domain price: a plain number -> Toman (int), or a dollar amount ('12.5$', '$12.5',
    '12.5 دلار') -> '$12.5' (dollar price, converted to Toman by the live rate). None if invalid."""
    return rates.price_input(text, 1, domains.MAX_PRICE)


async def _resolve_price(app: App, value: int | str) -> tuple[int, Decimal | None] | None:
    """Turn a `_price_input` result into (toman, usd). Returns None when a dollar price is given but
    no USD rate is configured yet (the caller then asks the admin to set the rate first)."""
    if isinstance(value, str) and value.startswith("$"):
        rate = int(await app.settings.get(K.USD_RATE) or 0)
        if rate <= 0:
            return None
        step = int(await app.settings.get(K.USD_PRICE_STEP) or 1000)
        usd = Decimal(value[1:])
        return rates.toman_from_usd(usd, rate, step), usd
    return int(value), None


def _price_label(toman: int, usd: Decimal | None) -> str:
    """'450,000 تومان' or '450,000 تومان (💵 12.5$ دلاری)'."""
    text = money(toman)
    return f"{text} (💵 {rates.format_usd(usd)} دلاری)" if usd is not None else text


def _tld_error(exc: DomainInputError) -> str:
    return texts.TLD_ERRORS.get(exc.reason, texts.TLD_ERRORS["invalid"])


@router.callback_query(AdTldCB.filter(F.action == "list"))
async def tld_list(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await _render_tlds(call, app, session)


@router.callback_query(AdTldCB.filter(F.action == "view"))
async def tld_view(call: CallbackQuery, callback_data: AdTldCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    tld = await _get_tld(call, app, session, callback_data.id)
    if tld is not None:
        await _render_tld(call, app, session, tld)


@router.callback_query(AdTldCB.filter(F.action == "add"))
async def tld_add(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await state.set_state(AdminDomainTld.name)
    await render(call, app, texts.TLD_ASK_NAME, kb.cancel_to(AdTldCB(action="list")))


@router.message(AdminDomainTld.name, TEXT_INPUT)
async def tld_add_name(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    cancel = kb.cancel_to(AdTldCB(action="list"))
    try:
        name = domains.normalize_tld(message.text)
    except DomainInputError as exc:
        await render(message, app, f"{_tld_error(exc)}\n\n{texts.TLD_ASK_NAME}", cancel)
        return
    if await _tld_exists(session, name):
        error = texts.TLD_ERRORS["exists"].format(tld=esc(domains.to_unicode(name)))
        await render(message, app, f"{error}\n\n{texts.TLD_ASK_NAME}", cancel)
        return
    await state.update_data(adom_tld=name)
    await state.set_state(AdminDomainTld.register_price)
    await render(message, app, texts.TLD_ASK_REGISTER.format(tld=esc(domains.to_unicode(name))), cancel)


@router.message(AdminDomainTld.register_price, TEXT_INPUT)
async def tld_add_register(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    name = data.get("adom_tld")
    if not name:
        await state.clear()
        await _render_tlds(message, app, session)
        return
    cancel = kb.cancel_to(AdTldCB(action="list"))
    prompt = texts.TLD_ASK_REGISTER.format(tld=esc(domains.to_unicode(name)))
    price = _price_input(message.text)
    if price is None:
        await render(message, app, f"{texts.PRICE_INVALID}\n\n{prompt}", cancel)
        return
    if await _resolve_price(app, price) is None:
        await render(message, app, f"{texts.PRICE_NEED_RATE}\n\n{prompt}", cancel)
        return
    await state.update_data(adom_register=price)
    await state.set_state(AdminDomainTld.renew_price)
    await render(message, app, texts.TLD_ASK_RENEW.format(tld=esc(domains.to_unicode(name))), cancel)


@router.message(AdminDomainTld.renew_price, TEXT_INPUT)
async def tld_add_renew(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    name, register = data.get("adom_tld"), data.get("adom_register")
    if not name or not register:
        await state.clear()
        await _render_tlds(message, app, session)
        return
    cancel = kb.cancel_to(AdTldCB(action="list"))
    prompt = texts.TLD_ASK_RENEW.format(tld=esc(domains.to_unicode(name)))
    price = _price_input(message.text)
    if price is None:
        await render(message, app, f"{texts.PRICE_INVALID}\n\n{prompt}", cancel)
        return
    renew_resolved = await _resolve_price(app, price)
    if renew_resolved is None:
        await render(message, app, f"{texts.PRICE_NEED_RATE}\n\n{prompt}", cancel)
        return
    register_resolved = await _resolve_price(app, register)
    await state.update_data(adom_renew=price)
    await state.set_state(AdminDomainTld.confirm)
    reg_toman, reg_usd = register_resolved or (int(register), None)
    text = texts.TLD_CONFIRM.format(
        tld=esc(domains.to_unicode(name)),
        register=_price_label(reg_toman, reg_usd),
        renew=_price_label(renew_resolved[0], renew_resolved[1]),
    )
    await render(message, app, text, kb.admin_tld_confirm())


@router.callback_query(AdTldCB.filter(F.action == "save"))
async def tld_save(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    name, register, renew = data.get("adom_tld"), data.get("adom_register"), data.get("adom_renew")
    if await state.get_state() != AdminDomainTld.confirm.state or not (name and register and renew):
        await state.clear()
        await _alert(call, common.EXPIRED_BUTTON)
        await _render_tlds(call, app, session)
        return
    await state.clear()
    exists_text = texts.TLD_ERRORS["exists"].format(tld=esc(domains.to_unicode(name))) + "\n\n"
    if await _tld_exists(session, name):
        await _render_tlds(call, app, session, exists_text)
        return
    reg_toman, reg_usd = (await _resolve_price(app, register)) or (int(register), None)
    renew_toman, renew_usd = (await _resolve_price(app, renew)) or (int(renew), None)
    tld = DomainTld(
        tld=name,
        register_price=reg_toman,
        renew_price=renew_toman,
        register_price_usd=reg_usd,
        renew_price_usd=renew_usd,
        is_active=True,
    )
    try:
        async with session.begin_nested():
            session.add(tld)
            await session.flush()
    except IntegrityError:  # another admin added the same TLD a moment ago
        await _render_tlds(call, app, session, exists_text)
        return
    await session.commit()
    await _render_tld(call, app, session, tld, texts.TLD_SAVED.format(tld=esc(domains.to_unicode(name))) + "\n\n")


def _edit_prompt(tld: DomainTld, field: str) -> str:
    name = esc(domains.to_unicode(tld.tld))
    if field == "tld":
        return texts.TLD_EDIT_NAME.format(tld=name)
    if field == "register":
        return texts.TLD_EDIT_REGISTER.format(tld=name, value=_price_label(tld.register_price, tld.register_price_usd))
    return texts.TLD_EDIT_RENEW.format(tld=name, value=_price_label(tld.renew_price, tld.renew_price_usd))


@router.callback_query(AdTldCB.filter(F.action == "edit"))
async def tld_edit(call: CallbackQuery, callback_data: AdTldCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    tld = await _get_tld(call, app, session, callback_data.id)
    if tld is None:
        return
    field = kb.TLD_FIELDS.get(callback_data.arg)
    if field is None:
        await _alert(call, common.NOT_FOUND)
        return
    await state.set_state(AdminDomainTld.edit_value)
    await state.update_data(adom_tld_id=tld.id, adom_field=field)
    await render(call, app, _edit_prompt(tld, field), kb.cancel_to(AdTldCB(action="view", id=tld.id)))


@router.message(AdminDomainTld.edit_value, TEXT_INPUT)
async def tld_edit_value(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    field = data.get("adom_field")
    tld = await session.get(DomainTld, data.get("adom_tld_id") or 0)
    if tld is None or field not in kb.TLD_FIELDS.values():
        await state.clear()
        await _render_tlds(message, app, session, common.NOT_FOUND + "\n\n")
        return
    cancel = kb.cancel_to(AdTldCB(action="view", id=tld.id))
    if field == "tld":
        try:
            value = domains.normalize_tld(message.text)
        except DomainInputError as exc:
            await render(message, app, f"{_tld_error(exc)}\n\n{_edit_prompt(tld, field)}", cancel)
            return
        if await _tld_exists(session, value, exclude_id=tld.id):
            error = texts.TLD_ERRORS["exists"].format(tld=esc(domains.to_unicode(value)))
            await render(message, app, f"{error}\n\n{_edit_prompt(tld, field)}", cancel)
            return
        # name change path handled above; fall through to save
        column, value = "tld", value
    else:
        parsed = _price_input(message.text)
        if parsed is None:
            await render(message, app, f"{texts.PRICE_INVALID}\n\n{_edit_prompt(tld, field)}", cancel)
            return
        resolved = await _resolve_price(app, parsed)
        if resolved is None:
            await render(message, app, f"{texts.PRICE_NEED_RATE}\n\n{_edit_prompt(tld, field)}", cancel)
            return
        toman, usd = resolved
        base = "register" if field == "register" else "renew"
        await state.clear()
        setattr(tld, f"{base}_price", toman)
        setattr(tld, f"{base}_price_usd", usd)
        await session.commit()
        await _render_tld(message, app, session, tld, texts.TLD_UPDATED + "\n\n")
        return
    await state.clear()
    try:
        async with session.begin_nested():
            setattr(tld, column, value)
            await session.flush()
    except IntegrityError:
        error = texts.TLD_ERRORS["exists"].format(tld=esc(domains.to_unicode(str(value))))
        await _render_tlds(message, app, session, error + "\n\n")
        return
    await session.commit()
    await _render_tld(message, app, session, tld, texts.TLD_UPDATED + "\n\n")


@router.callback_query(AdTldCB.filter(F.action == "toggle"))
async def tld_toggle(call: CallbackQuery, callback_data: AdTldCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    tld = await _get_tld(call, app, session, callback_data.id)
    if tld is None:
        return
    tld.is_active = not tld.is_active
    await session.commit()
    await _render_tld(call, app, session, tld, (texts.TLD_ENABLED if tld.is_active else texts.TLD_DISABLED) + "\n\n")


@router.callback_query(AdTldCB.filter(F.action == "del"))
async def tld_delete_ask(call: CallbackQuery, callback_data: AdTldCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    tld = await _get_tld(call, app, session, callback_data.id)
    if tld is None:
        return
    count = await _tld_domain_count(session, tld)
    warning = texts.TLD_DELETE_WARNING.format(count=count) if count else ""
    text = texts.TLD_DELETE_CONFIRM.format(tld=esc(domains.to_unicode(tld.tld)), warning=warning)
    await render(call, app, text, kb.admin_tld_delete(tld.id))


@router.callback_query(AdTldCB.filter(F.action == "delok"))
async def tld_delete(call: CallbackQuery, callback_data: AdTldCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    tld = await _get_tld(call, app, session, callback_data.id)
    if tld is None:
        return
    name = tld.tld
    await session.delete(tld)
    await session.commit()
    await _render_tlds(call, app, session, texts.TLD_DELETED.format(tld=esc(domains.to_unicode(name))) + "\n\n")


# ============================================================================================ lists


_LISTS = {
    "orders": (kb.ORIGIN_ORDERS, texts.ADMIN_ORDERS, texts.ADMIN_ORDERS_EMPTY),
    "nsr": (kb.ORIGIN_NS, texts.ADMIN_NS_LIST, texts.ADMIN_NS_EMPTY),
    "all": (kb.ORIGIN_ALL, texts.ADMIN_ALL, texts.ADMIN_ALL_EMPTY),
}


def _list_filter(action: str):
    if action == "orders":
        return (
            DomainOrder.status == DomainStatus.AWAITING_ADMIN.value,
            Service.status == ServiceStatus.PENDING.value,
        )
    if action == "nsr":
        return (DomainOrder.status == DomainStatus.NS_REVIEW.value, Service.status == ServiceStatus.ACTIVE.value)
    return ()


@router.callback_query(AdDomCB.filter(F.action.in_(set(_LISTS))))
async def admin_lists(
    call: CallbackQuery, callback_data: AdDomCB, state: FSMContext, app: App, session: AsyncSession
) -> None:
    await state.clear()
    action = callback_data.action
    origin, title, empty = _LISTS[action]
    page = max(0, callback_data.arg)
    conditions = _list_filter(action)
    total = (
        await session.execute(
            select(func.count())
            .select_from(DomainOrder)
            .join(Service, Service.id == DomainOrder.service_id)
            .where(*conditions)
        )
    ).scalar_one()
    if not total:
        await render(call, app, empty, kb.admin_list([], action, 0, False, origin))
        return
    order_by = Service.id.desc() if action == "all" else DomainOrder.updated_at.asc()
    rows = (
        await session.execute(
            select(Service, DomainOrder)
            .join(DomainOrder, DomainOrder.service_id == Service.id)
            .where(*conditions)
            .order_by(order_by, Service.id)
            .offset(page * kb.PAGE_SIZE)
            .limit(kb.PAGE_SIZE + 1)
        )
    ).all()
    items = []
    for service, order in rows[: kb.PAGE_SIZE]:
        if action == "orders":
            label = texts.ORDER_LABEL.format(domain=domains.to_unicode(order.domain), years=order.years)
            items.append((service.id, label))
        else:
            items.append((service.id, domains.domain_label(service, order)))
    markup = kb.admin_list(items, action, page, len(rows) > kb.PAGE_SIZE, origin)
    await render(call, app, title.format(count=total), markup)


@router.callback_query(AdDomCB.filter(F.action == "search"))
async def admin_search_start(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await state.set_state(AdminDomainOrder.search)
    await render(call, app, texts.ADMIN_SEARCH_PROMPT, kb.cancel_to(AdDomCB(action="all")))


@router.message(AdminDomainOrder.search, TEXT_INPUT)
async def admin_search_input(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    query = message.text.strip().lower()[:100]
    term = query.removeprefix("https://").removeprefix("http://").removeprefix("www.").strip("/ ")
    if term and not term.isascii():
        with contextlib.suppress(DomainInputError):
            term = domains.to_ascii(term)
    conditions = [DomainOrder.domain.contains(term, autoescape=True)]
    number = parse_int(query)
    if number is not None and number > 0:
        conditions += [Service.id == number, Service.user_id == number]
    rows = (
        await session.execute(
            select(Service, DomainOrder)
            .join(DomainOrder, DomainOrder.service_id == Service.id)
            .where(or_(*conditions))
            .order_by(Service.id.desc())
            .limit(SEARCH_LIMIT)
        )
    ).all()
    if not rows:
        text = texts.ADMIN_SEARCH_EMPTY.format(query=esc(query))
        await render(message, app, text, kb.cancel_to(AdDomCB(action="all")))
        return
    items = [(service.id, domains.domain_label(service, order)) for service, order in rows]
    text = texts.ADMIN_SEARCH_RESULTS.format(query=esc(query), count=len(rows))
    await render(message, app, text, kb.admin_search_results(items))


# ============================================================================================ detail


async def _render_domain(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    service_id: int,
    origin: int,
    notice: str = "",
) -> None:
    loaded = await domains.get_domain(session, service_id)
    if loaded is None:
        if isinstance(event, CallbackQuery):
            await _alert(event, common.NOT_FOUND)
        await _render_home(event, app, session, common.NOT_FOUND + "\n\n")
        return
    service, order = loaded
    title = texts.ADMIN_TITLE_NS_REVIEW if order.status == DomainStatus.NS_REVIEW.value else texts.ADMIN_TITLE_DETAIL
    text = notice + await domains.admin_domain_text(session, app, service, order, title)
    await render(event, app, text, kb.admin_domain(service.id, order.status, service.status, origin))


@router.callback_query(AdDomCB.filter(F.action == "view"))
async def admin_view(call: CallbackQuery, callback_data: AdDomCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await _render_domain(call, app, session, callback_data.id, callback_data.arg)


async def _handled(call: CallbackQuery, app: App, session: AsyncSession, exc: DomainStateError, cb: AdDomCB) -> None:
    await _alert(call, common.NOT_FOUND if exc.reason == "not_found" else texts.ADMIN_HANDLED)
    await _render_domain(call, app, session, cb.id, cb.arg, texts.ADMIN_HANDLED + "\n\n")


@router.callback_query(AdDomCB.filter(F.action == "ok"))
async def approve_order(
    call: CallbackQuery, callback_data: AdDomCB, state: FSMContext, app: App, session: AsyncSession, bot: Bot
) -> None:
    await state.clear()
    try:
        service, order = await domains.approve_order(session, callback_data.id)
    except DomainStateError as exc:
        await _handled(call, app, session, exc, callback_data)
        return
    await session.commit()
    await safe_send(
        bot,
        service.user_id,
        texts.USER_ORDER_APPROVED.format(
            domain_lines=domains.domain_lines(order.domain),
            years=order.years,
            expires=jdate(service.expires_at, app.config.tz),
        ),
        kb.set_ns_button(service.id),
    )
    notice = texts.ADMIN_APPROVED.format(admin=_admin_name(call)) + "\n\n"
    await _render_domain(call, app, session, service.id, callback_data.arg, notice)


@router.callback_query(AdDomCB.filter(F.action == "nsok"))
async def approve_nameservers(
    call: CallbackQuery, callback_data: AdDomCB, state: FSMContext, app: App, session: AsyncSession, bot: Bot
) -> None:
    await state.clear()
    try:
        service, order = await domains.approve_nameservers(session, callback_data.id)
    except DomainStateError as exc:
        await _handled(call, app, session, exc, callback_data)
        return
    await session.commit()
    await safe_send(
        bot,
        service.user_id,
        texts.USER_NS_APPROVED.format(
            domain_lines=domains.domain_lines(order.domain), nameservers=domains.ns_list(order.nameservers)
        ),
        kb.view_button(service.id),
    )
    notice = texts.ADMIN_NS_APPROVED.format(admin=_admin_name(call)) + "\n\n"
    await _render_domain(call, app, session, service.id, callback_data.arg, notice)


# ---------------------------------------------------------------------------- reject (reason FSM)


def _reject_valid(kind: str, service: Service, order: DomainOrder) -> bool:
    if kind == "order":
        return order.status == DomainStatus.AWAITING_ADMIN.value and service.status == ServiceStatus.PENDING.value
    return order.status == DomainStatus.NS_REVIEW.value


def _reason_prompt(kind: str, order: DomainOrder) -> str:
    template = texts.ADMIN_REJECT_ORDER_PROMPT if kind == "order" else texts.ADMIN_REJECT_NS_PROMPT
    return template.format(domain=esc(domains.to_unicode(order.domain)))


@router.callback_query(AdDomCB.filter(F.action.in_({"no", "nsno"})))
async def reject_start(call: CallbackQuery, callback_data: AdDomCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    loaded = await domains.get_domain(session, callback_data.id)
    if loaded is None:
        await _alert(call, common.NOT_FOUND)
        return
    service, order = loaded
    kind = "order" if callback_data.action == "no" else "ns"
    if not _reject_valid(kind, service, order):
        await _handled(call, app, session, DomainStateError("handled"), callback_data)
        return
    await state.set_state(AdminDomainOrder.reason)
    await state.update_data(adom_kind=kind, adom_svc=service.id, adom_origin=callback_data.arg)
    await render(call, app, _reason_prompt(kind, order), kb.admin_reason(service.id, callback_data.arg))


async def _finish_reject(
    event: Message | CallbackQuery,
    state: FSMContext,
    app: App,
    session: AsyncSession,
    bot: Bot,
    data: dict,
    reason: str | None,
) -> None:
    service_id, origin, kind = int(data["adom_svc"]), int(data.get("adom_origin") or 0), data.get("adom_kind")
    await state.clear()
    admin_id = event.from_user.id if event.from_user else None
    try:
        if kind == "order":
            service, order, refunded = await domains.reject_order(session, service_id, admin_id=admin_id, reason=reason)
        else:
            service, order = await domains.reject_nameservers(session, service_id, reason=reason)
            refunded = 0
    except DomainStateError:
        if isinstance(event, CallbackQuery):
            await _alert(event, texts.ADMIN_HANDLED)
        await _render_domain(event, app, session, service_id, origin, texts.ADMIN_HANDLED + "\n\n")
        return
    await session.commit()
    reason_line = texts.REASON_LINE.format(reason=esc(reason)) if reason else ""
    lines = domains.domain_lines(order.domain)
    if kind == "order":
        refund = texts.REFUND_LINE.format(amount=money(refunded)) if refunded else ""
        await safe_send(
            bot,
            service.user_id,
            texts.USER_ORDER_REJECTED.format(domain_lines=lines, reason=reason_line, refund=refund),
            kb.rejected_order(),
        )
        admin_refund = texts.ADMIN_REFUND_LINE.format(amount=money(refunded)) if refunded else ""
        notice = texts.ADMIN_REJECTED.format(admin=_admin_name(event), refund=admin_refund)
    else:
        await safe_send(
            bot,
            service.user_id,
            texts.USER_NS_REJECTED.format(domain_lines=lines, reason=reason_line),
            kb.set_ns_button(service.id, resubmit=True),
        )
        notice = texts.ADMIN_NS_REJECTED.format(admin=_admin_name(event))
    await _render_domain(event, app, session, service.id, origin, notice + "\n\n")


@router.message(AdminDomainOrder.reason, TEXT_INPUT)
async def reject_reason(message: Message, state: FSMContext, app: App, session: AsyncSession, bot: Bot) -> None:
    data = await state.get_data()
    if not data.get("adom_svc"):
        await state.clear()
        await _render_home(message, app, session)
        return
    reason = message.text.strip()
    if len(reason) > domains.NOTE_MAX:
        loaded = await domains.get_domain(session, int(data["adom_svc"]))
        if loaded is None:
            await state.clear()
            await _render_home(message, app, session, common.NOT_FOUND + "\n\n")
            return
        prompt = _reason_prompt(data.get("adom_kind", "order"), loaded[1])
        origin = int(data.get("adom_origin") or 0)
        await render(message, app, f"{texts.REASON_TOO_LONG}\n\n{prompt}", kb.admin_reason(loaded[0].id, origin))
        return
    await _finish_reject(message, state, app, session, bot, data, reason)


@router.callback_query(AdDomCB.filter(F.action == "rskip"))
async def reject_skip(
    call: CallbackQuery, callback_data: AdDomCB, state: FSMContext, app: App, session: AsyncSession, bot: Bot
) -> None:
    data = await state.get_data()
    if await state.get_state() != AdminDomainOrder.reason.state or data.get("adom_svc") != callback_data.id:
        await state.clear()
        await _alert(call, common.EXPIRED_BUTTON)
        await _render_domain(call, app, session, callback_data.id, callback_data.arg)
        return
    await _finish_reject(call, state, app, session, bot, data, None)


# ---------------------------------------------------------------------------- status


@router.callback_query(AdDomCB.filter(F.action == "st"))
async def status_menu(call: CallbackQuery, callback_data: AdDomCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    loaded = await domains.get_domain(session, callback_data.id)
    if loaded is None:
        await _alert(call, common.NOT_FOUND)
        return
    service, order = loaded
    options = [
        (index, texts.STATUS_BUTTONS[status.value])
        for index, status in enumerate(domains.STATUS_ORDER)
        if status.value != order.status and (status != DomainStatus.NS_REVIEW or order.requested_nameservers)
    ]
    text = texts.ADMIN_STATUS_PROMPT.format(
        domain=esc(domains.to_unicode(order.domain)), status=domains.status_text(service, order)
    )
    await render(call, app, text, kb.admin_status(service.id, callback_data.arg, options))


@router.callback_query(AdDomCB.filter(F.action == "set"))
async def set_status(
    call: CallbackQuery, callback_data: AdDomCB, state: FSMContext, app: App, session: AsyncSession, bot: Bot
) -> None:
    await state.clear()
    if not 0 <= callback_data.v < len(domains.STATUS_ORDER):
        await _alert(call, common.NOT_FOUND)
        return
    try:
        service, order = await domains.set_status(session, callback_data.id, domains.STATUS_ORDER[callback_data.v])
    except DomainStateError as exc:
        if exc.reason == "no_request":
            await _alert(call, texts.ADMIN_STATUS_NO_REQUEST)
            await _render_domain(call, app, session, callback_data.id, callback_data.arg)
        else:
            await _handled(call, app, session, exc, callback_data)
        return
    await session.commit()
    label = domains.status_text(service, order)
    await safe_send(
        bot,
        service.user_id,
        texts.USER_STATUS_CHANGED.format(domain_lines=domains.domain_lines(order.domain), status=label),
        kb.view_button(service.id),
    )
    notice = texts.ADMIN_STATUS_CHANGED.format(status=label) + "\n\n"
    await _render_domain(call, app, session, service.id, callback_data.arg, notice)


# ---------------------------------------------------------------------------- nameservers (manual edit)


_NS_EDITABLE = (DomainStatus.AWAITING_NS.value, DomainStatus.NS_REVIEW.value, DomainStatus.ACTIVE.value)


@router.callback_query(AdDomCB.filter(F.action == "ns"))
async def admin_ns_start(call: CallbackQuery, callback_data: AdDomCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    loaded = await domains.get_domain(session, callback_data.id)
    if loaded is None:
        await _alert(call, common.NOT_FOUND)
        return
    service, order = loaded
    if order.status not in _NS_EDITABLE:
        await _alert(call, texts.ADMIN_NS_NOT_ALLOWED)
        return
    await state.set_state(AdminDomainOrder.ns)
    await state.update_data(adom_svc=service.id, adom_origin=callback_data.arg, adom_ns=[])
    text = domains.ns_prompt(texts.ADMIN_NS_PROMPT, order.domain, [])
    await render(call, app, text, kb.admin_ns_step(service.id, callback_data.arg, 1))


async def _admin_ns_session(state: FSMContext, session: AsyncSession, service_id: int | None = None):
    data = await state.get_data()
    stored = data.get("adom_svc")
    if not stored or (service_id is not None and stored != service_id):
        return None
    loaded = await domains.get_domain(session, stored)
    if loaded is None:
        return None
    return loaded[0], loaded[1], list(data.get("adom_ns") or []), int(data.get("adom_origin") or 0)


async def _admin_ns_confirm(event: Message | CallbackQuery, app: App, state: FSMContext, service: Service, order: DomainOrder, hosts: list[str], origin: int) -> None:
    await state.set_state(AdminDomainOrder.ns_confirm)
    text = texts.ADMIN_NS_CONFIRM.format(domain=esc(domains.to_unicode(order.domain)), nameservers=domains.ns_list(hosts))
    await render(event, app, text, kb.admin_ns_confirm(service.id, origin))


@router.message(AdminDomainOrder.ns, TEXT_INPUT)
async def admin_ns_input(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    current = await _admin_ns_session(state, session)
    if current is None:
        await state.clear()
        await _render_home(message, app, session, common.NOT_FOUND + "\n\n")
        return
    service, order, collected, origin = current
    try:
        host = domains.normalize_hostname(message.text)
        if host in collected:
            raise DomainInputError("duplicate")
    except DomainInputError as exc:
        error = texts.NS_ERRORS.get(exc.reason, texts.NS_ERRORS["invalid"])
        text = domains.ns_prompt(texts.ADMIN_NS_PROMPT, order.domain, collected, error)
        await render(message, app, text, kb.admin_ns_step(service.id, origin, len(collected) + 1))
        return
    collected.append(host)
    await state.update_data(adom_ns=collected)
    if len(collected) >= domains.MAX_NAMESERVERS:
        await _admin_ns_confirm(message, app, state, service, order, collected, origin)
        return
    text = domains.ns_prompt(texts.ADMIN_NS_PROMPT, order.domain, collected)
    await render(message, app, text, kb.admin_ns_step(service.id, origin, len(collected) + 1))


@router.callback_query(AdDomCB.filter(F.action == "nsdone"))
async def admin_ns_done(call: CallbackQuery, callback_data: AdDomCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    current = await _admin_ns_session(state, session, callback_data.id)
    if current is None or await state.get_state() != AdminDomainOrder.ns.state:
        await state.clear()
        await _alert(call, common.EXPIRED_BUTTON)
        await _render_domain(call, app, session, callback_data.id, callback_data.arg)
        return
    service, order, collected, origin = current
    if len(collected) < domains.MIN_NAMESERVERS:
        await _alert(call, texts.NS_ERRORS["count"])
        return
    await _admin_ns_confirm(call, app, state, service, order, collected, origin)


@router.callback_query(AdDomCB.filter(F.action == "nssave"))
async def admin_ns_save(
    call: CallbackQuery, callback_data: AdDomCB, state: FSMContext, app: App, session: AsyncSession, bot: Bot
) -> None:
    current = await _admin_ns_session(state, session, callback_data.id)
    if current is None or await state.get_state() != AdminDomainOrder.ns_confirm.state:
        await state.clear()
        await _alert(call, common.EXPIRED_BUTTON)
        await _render_domain(call, app, session, callback_data.id, callback_data.arg)
        return
    _, _, collected, origin = current
    await state.clear()
    try:
        service, order = await domains.set_nameservers(session, callback_data.id, collected)
    except (DomainStateError, DomainInputError):
        await _alert(call, texts.ADMIN_NS_NOT_ALLOWED)
        await _render_domain(call, app, session, callback_data.id, origin)
        return
    await session.commit()
    await safe_send(
        bot,
        service.user_id,
        texts.USER_NS_SET_BY_ADMIN.format(
            domain_lines=domains.domain_lines(order.domain), nameservers=domains.ns_list(order.nameservers)
        ),
        kb.view_button(service.id),
    )
    await _render_domain(call, app, session, service.id, origin, texts.ADMIN_NS_SAVED + "\n\n")


# ---------------------------------------------------------------------------- WHOIS


@router.callback_query(AdDomCB.filter(F.action == "whois"))
async def admin_whois(call: CallbackQuery, callback_data: AdDomCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    loaded = await domains.get_domain(session, callback_data.id)
    if loaded is None:
        await _alert(call, common.NOT_FOUND)
        return
    domain = loaded[1].domain
    await session.commit()
    result = await domains.whois_lookup(app, domain, ttl=domains.WHOIS_LIVE_TTL)
    await render(call, app, domains.whois_text(result, domain, app.config.tz), kb.admin_back_to_domain(callback_data.id, callback_data.arg))


__all__ = ["router"]
