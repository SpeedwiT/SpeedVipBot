"""Domains: WHOIS availability check, purchase, nameserver submission, domain service view (ServiceCB kind='domain'). Entry point: MenuCB(action='domain').

Owner: feature C2.

Flow: search (FSM) -> WHOIS -> years -> details (buy / discount / back) -> checkout -> PENDING service +
AWAITING_ADMIN order -> admins approve (AWAITING_NS) or reject (refund) -> user submits nameservers
(NS1..NS4, FSM) -> NS_REVIEW -> admins apply them (ACTIVE). Renewal: years x renew price -> checkout.
"""

from __future__ import annotations

import contextlib
from datetime import datetime, timezone

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import DomainStatus, ProductKind, ServiceStatus
from app.db.models import DomainOrder, DomainTld, Service, User
from app.filters import IsPrivate
from app.keyboards import domain as kb
from app.keyboards.common import MenuCB, ServiceCB, insufficient_balance
from app.keyboards.domain import DomCB, DomSvcCB
from app.services import domains
from app.services.domains import DomainInputError, DomainStateError
from app.services.notify import notify_admins, safe_send
from app.services.purchase import CheckoutResult, DiscountError, InsufficientBalance, Quote, quote_price
from app.services.settings import K
from app.states.domain import DomainNs, DomainRenew, DomainSearch
from app.texts import common
from app.texts import domain as texts
from app.ui import rich as rich_ui
from app.ui.screen import render
from app.utils.jalali import jdate, remaining_days
from app.utils.text import esc, money

router = Router(name="user.domain")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

# Typed answers inside a form; commands such as /start fall through to their own handlers.
TEXT_INPUT = F.text & ~F.text.startswith("/")
DOMAIN = ProductKind.DOMAIN.value


async def _alert(call: CallbackQuery, text: str) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(text, show_alert=True)


async def _sales_enabled(app: App) -> bool:
    return bool(await app.settings.get(K.DOMAIN_ENABLED))


async def _notify_referrer(bot: Bot, result: CheckoutResult) -> None:
    if result.referrer_id and result.referral_amount:
        await safe_send(bot, result.referrer_id, texts.REFERRAL_REWARD.format(amount=money(result.referral_amount)))


def _discount_error(reason: str) -> str:
    return common.DISCOUNT_ERRORS.get(reason, common.DISCOUNT_ERRORS["not_found"])


# ============================================================================================ home


async def _show_home(event: Message | CallbackQuery, app: App, session: AsyncSession, notice: str = "") -> None:
    if not await _sales_enabled(app):
        await render(event, app, notice + texts.SALES_DISABLED, kb.home(False))
        return
    tlds = await domains.active_tlds(session)
    if not tlds:
        await render(event, app, notice + texts.HOME_NO_TLDS, kb.home(False))
        return
    if await app.settings.get(K.RICH_UI_ENABLED):
        text = "\n\n".join([
            rich_ui.heading("🌐 خرید دامنه"),
            rich_ui.kv_table([
                ("🌍 پسوندهای فعال", f"<code>{esc(domains.tlds_text(tlds))}</code>"),
                ("📊 تعداد پسوندها", f"{len(tlds)} پسوند"),
                ("🔎 وضعیت ثبت", "بررسی آنی WHOIS ✅"),
            ]),
            rich_ui.quote("برای جستجوی دامنه یا مشاهده تعرفه پسوندها از دکمه‌های زیر استفاده کنید 👇"),
        ])
    else:
        text = texts.HOME.format(tlds=domains.tlds_text(tlds))
    await render(event, app, notice + text, kb.home(True))


@router.callback_query(MenuCB.filter(F.action == "domain"))
async def domain_home(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    await _show_home(call, app, session)


async def _sellable_tlds(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> list[DomainTld] | None:
    """Active TLDs, or None (after telling the user) when domain sales are closed."""
    if not await _sales_enabled(app):
        await state.clear()
        await _alert(call, texts.SALES_DISABLED_ALERT)
        await _show_home(call, app, session)
        return None
    tlds = await domains.active_tlds(session)
    if not tlds:
        await state.clear()
        await _alert(call, texts.NO_TLDS_ALERT)
        await _show_home(call, app, session)
        return None
    return tlds


@router.callback_query(DomCB.filter(F.action == "prices"))
async def prices(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    await state.clear()
    tlds = await domains.active_tlds(session)
    can_search = bool(tlds) and await _sales_enabled(app)
    if not tlds:
        await render(call, app, texts.PRICES_EMPTY, kb.prices(False))
        return
    split = any(t.register_price != t.renew_price for t in tlds)
    text = texts.PRICES.format(
        note=texts.PRICES_NOTE_SPLIT if split else texts.PRICES_NOTE_SAME, table=esc(price_table(tlds, split))
    )
    await render(call, app, text, kb.prices(can_search))


def price_table(tlds: list, split: bool) -> str:
    """Monospaced price list: extensions left, prices right-aligned (a renew column only when it differs)."""
    rows = [(f".{domains.to_unicode(t.tld)}", f"{t.register_price:,}", f"{t.renew_price:,}") for t in tlds]
    if split:
        rows.insert(0, texts.PRICES_HEAD)
    name_w = max(len(r[0]) for r in rows)
    reg_w = max(len(r[1]) for r in rows)
    ren_w = max(len(r[2]) for r in rows)
    lines = []
    for name, register, renew in rows:
        line = f"{name.ljust(name_w)}  {register.rjust(reg_w)}"
        if split:
            line += f"  {renew.rjust(ren_w)}"
        lines.append(line)
    return "\n".join(lines)


# ============================================================================================ search


@router.callback_query(DomCB.filter(F.action == "search"))
async def search_start(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    tlds = await _sellable_tlds(call, app, session, state)
    if tlds is None:
        return
    await state.set_state(DomainSearch.domain)
    await state.update_data(dom_domain=None, dom_years=None, dom_code=None)
    await render(call, app, texts.SEARCH_PROMPT.format(tlds=domains.tlds_text(tlds)), kb.search_prompt())


def _input_error_text(exc: DomainInputError, tlds: list[DomainTld]) -> str:
    template = texts.DOMAIN_ERRORS.get(exc.reason, texts.DOMAIN_ERRORS["invalid"])
    error = template.format(tld=esc(exc.info.get("tld", "")))
    return f"{error}\n\n{texts.SEARCH_PROMPT.format(tlds=domains.tlds_text(tlds))}"


async def _render_taken(event: Message | CallbackQuery, app: App, service: Service, user: User, domain: str) -> None:
    """The domain already has an open order in the shop (the user's own one, or someone else's)."""
    order = service.domain
    if service.user_id == user.id and order is not None:
        text = texts.ALREADY_YOURS.format(
            domain_lines=domains.domain_lines(domain), status=domains.status_text(service, order)
        )
        await render(event, app, text, kb.already_yours(service.id))
        return
    await render(event, app, texts.TAKEN_IN_SHOP.format(domain_lines=domains.domain_lines(domain)), kb.search_again())


async def _render_offer(event: Message | CallbackQuery, app: App, domain: str, tld: DomainTld, status: str) -> None:
    template = texts.AVAILABLE if status == "available" else texts.UNKNOWN
    text = template.format(
        domain_lines=domains.domain_lines(domain),
        register=money(tld.register_price),
        renew=money(tld.renew_price),
    )
    years_prices = [(years, domains.order_price(tld, years)) for years in domains.YEARS_OPTIONS]
    await render(event, app, text, kb.offer(years_prices))


@router.message(StateFilter(DomainSearch.domain, DomainSearch.offer), TEXT_INPUT)
async def search_input(message: Message, state: FSMContext, app: App, session: AsyncSession, user: User) -> None:
    if not await _sales_enabled(app):
        await state.clear()
        await _show_home(message, app, session)
        return
    tlds = await domains.active_tlds(session)
    if not tlds:
        await state.clear()
        await _show_home(message, app, session)
        return
    await state.set_state(DomainSearch.domain)
    try:
        domain = domains.normalize_domain(message.text)
        tld = domains.match_tld(tlds, domain)
    except DomainInputError as exc:
        await render(message, app, _input_error_text(exc, tlds), kb.search_prompt())
        return
    existing = await domains.active_order(session, domain)
    if existing is not None:
        await _render_taken(message, app, existing, user, domain)
        return

    await session.commit()  # nothing to keep open during the (slow) WHOIS query
    await render(message, app, texts.CHECKING.format(domain=esc(domains.to_unicode(domain))), kb.search_prompt())
    result = await domains.whois_lookup(app, domain)
    if result.available is False:
        details = domains.whois_details(result, app.config.tz)
        text = texts.REGISTERED.format(domain_lines=domains.domain_lines(domain), expiry=details)
        await render(message, app, text, kb.search_again())
        return
    await state.set_state(DomainSearch.offer)
    await state.update_data(dom_domain=domain, dom_tld_id=tld.id, dom_whois=result.status, dom_years=None, dom_code=None)
    await _render_offer(message, app, domain, tld, result.status)


async def _load_offer(session: AsyncSession, state: FSMContext) -> tuple[str, DomainTld, dict] | None:
    """The domain being ordered (from the FSM data), if it is still orderable."""
    data = await state.get_data()
    domain, tld_id = data.get("dom_domain"), data.get("dom_tld_id")
    if not domain or not tld_id:
        return None
    tld = await session.get(DomainTld, tld_id)
    if tld is None or not tld.is_active or not domain.endswith("." + tld.tld):
        return None
    return domain, tld, data


async def _offer_expired(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _alert(call, texts.SESSION_EXPIRED)
    await _show_home(call, app, session)


@router.callback_query(DomCB.filter(F.action == "result"))
async def back_to_offer(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    loaded = await _load_offer(session, state)
    if loaded is None:
        await _offer_expired(call, app, session, state)
        return
    domain, tld, data = loaded
    await state.set_state(DomainSearch.offer)
    await _render_offer(call, app, domain, tld, data.get("dom_whois") or "unknown")


async def _render_details(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    domain: str,
    tld: DomainTld,
    data: dict,
    notice: str = "",
) -> None:
    years = int(data["dom_years"])
    base = domains.order_price(tld, years)
    code = data.get("dom_code")
    if code:
        try:
            quote = await quote_price(session, user_id=user.id, kind=ProductKind.DOMAIN, base_price=base, code=code, app=app)
        except DiscountError as exc:  # the code became invalid meanwhile
            await state.update_data(dom_code=None)
            notice = f"{_discount_error(exc.reason)}\n\n"
            quote = await quote_price(session, user_id=user.id, kind=ProductKind.DOMAIN, base_price=base, code=None, app=app)
    else:
        quote = await quote_price(session, user_id=user.id, kind=ProductKind.DOMAIN, base_price=base, code=None, app=app)
    discount = (
        texts.DISCOUNT_LINE.format(code=esc(quote.code), amount=money(quote.discount_amount))
        if quote.discount_amount
        else ""
    )
    text = notice + texts.ORDER_DETAILS.format(
        domain_lines=domains.domain_lines(domain),
        years=years,
        price=money(base),
        discount=discount,
        final=money(quote.final_price),
        unknown_note=texts.UNKNOWN_NOTE if data.get("dom_whois") != "available" else "",
    )
    await render(event, app, text, kb.order_details())


@router.callback_query(DomCB.filter(F.action.in_({"years", "details"})))
async def order_details(
    call: CallbackQuery, callback_data: DomCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    if not await _sales_enabled(app):
        await state.clear()
        await _alert(call, texts.SALES_DISABLED_ALERT)
        await _show_home(call, app, session)
        return
    loaded = await _load_offer(session, state)
    if callback_data.action == "years":
        if loaded is not None and callback_data.arg in domains.YEARS_OPTIONS:
            await state.update_data(dom_years=callback_data.arg)
            loaded = await _load_offer(session, state)
        else:
            loaded = None
    if loaded is None or loaded[2].get("dom_years") not in domains.YEARS_OPTIONS:
        await _offer_expired(call, app, session, state)
        return
    await state.set_state(DomainSearch.offer)
    await _render_details(call, app, session, state, user, *loaded)


@router.callback_query(DomCB.filter(F.action == "disc"))
async def discount_start(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession) -> None:
    loaded = await _load_offer(session, state)
    if loaded is None or loaded[2].get("dom_years") not in domains.YEARS_OPTIONS:
        await _offer_expired(call, app, session, state)
        return
    await state.set_state(DomainSearch.discount)
    await render(call, app, common.ENTER_DISCOUNT, kb.cancel_to(DomCB(action="details")))


@router.message(DomainSearch.discount, TEXT_INPUT)
async def discount_input(message: Message, state: FSMContext, app: App, session: AsyncSession, user: User) -> None:
    loaded = await _load_offer(session, state)
    if loaded is None or loaded[2].get("dom_years") not in domains.YEARS_OPTIONS:
        await state.clear()
        await render(message, app, texts.SESSION_EXPIRED, kb.search_again())
        return
    domain, tld, data = loaded
    base = domains.order_price(tld, int(data["dom_years"]))
    try:
        quote = await quote_price(
            session, user_id=user.id, kind=ProductKind.DOMAIN, base_price=base, code=message.text.strip(), app=app
        )
    except DiscountError as exc:
        text = f"{_discount_error(exc.reason)}\n\n{common.ENTER_DISCOUNT}"
        await render(message, app, text, kb.cancel_to(DomCB(action="details")))
        return
    await state.update_data(dom_code=quote.code)
    await state.set_state(DomainSearch.offer)
    data["dom_code"] = quote.code
    notice = common.DISCOUNT_APPLIED.format(code=esc(quote.code), amount=money(quote.discount_amount)) + "\n\n"
    await _render_details(message, app, session, state, user, domain, tld, data, notice)


# ============================================================================================ purchase


@router.callback_query(DomCB.filter(F.action == "buy"))
async def buy(call: CallbackQuery, state: FSMContext, app: App, session: AsyncSession, user: User, bot: Bot) -> None:
    if not await _sales_enabled(app):
        await state.clear()
        await _alert(call, texts.SALES_DISABLED_ALERT)
        await _show_home(call, app, session)
        return
    loaded = await _load_offer(session, state)
    if loaded is None or loaded[2].get("dom_years") not in domains.YEARS_OPTIONS:
        await _offer_expired(call, app, session, state)
        return
    domain, tld, data = loaded
    years = int(data["dom_years"])
    try:
        placed = await domains.create_order(
            session,
            app,
            user_id=user.id,
            domain=domain,
            years=years,
            code=data.get("dom_code"),
            whois_status=data.get("dom_whois") or "unknown",
        )
    except DomainStateError as exc:
        await state.set_state(DomainSearch.domain)
        if exc.reason == "duplicate" and exc.service is not None:
            await _render_taken(call, app, exc.service, user, domain)
        else:
            await _alert(call, texts.TLD_UNAVAILABLE)
            await render(call, app, texts.TLD_UNAVAILABLE, kb.search_again())
        return
    except DiscountError as exc:
        await state.update_data(dom_code=None)
        await _alert(call, _discount_error(exc.reason))
        data["dom_code"] = None
        await _render_details(call, app, session, state, user, domain, tld, data)
        return
    except InsufficientBalance as exc:
        text = common.INSUFFICIENT_BALANCE.format(
            balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
        )
        await render(call, app, text, insufficient_balance(exc.missing, DomCB(action="details")))
        return

    await session.commit()
    await state.clear()
    invoice = placed.checkout.invoice
    text = texts.ORDER_PLACED.format(
        code=esc(invoice.code), domain_lines=domains.domain_lines(domain), years=years, amount=money(invoice.amount)
    )
    await render(call, app, text, kb.order_placed(placed.service.id))
    await _notify_referrer(bot, placed.checkout)
    admin_text = await domains.admin_domain_text(
        session, app, placed.service, placed.order, texts.ADMIN_TITLE_NEW_ORDER
    )
    await notify_admins(
        bot, app, admin_text, kb.admin_domain(placed.service.id, placed.order.status, placed.service.status, kb.ORIGIN_MENU)
    )


# ============================================================================================ my domains


@router.callback_query(DomCB.filter(F.action == "mine"))
async def my_domains(
    call: CallbackQuery, callback_data: DomCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    await state.clear()
    page = max(0, callback_data.arg)
    rows = (
        await session.execute(
            select(Service, DomainOrder)
            .join(DomainOrder, DomainOrder.service_id == Service.id)
            .where(Service.user_id == user.id, Service.status != ServiceStatus.CANCELLED.value)
            .order_by(Service.id.desc())
            .offset(page * kb.PAGE_SIZE)
            .limit(kb.PAGE_SIZE + 1)
        )
    ).all()
    if not rows:
        can_search = await _sales_enabled(app)
        await render(call, app, texts.NO_DOMAINS, kb.no_domains(can_search))
        return
    items = [(service.id, domains.domain_label(service, order)) for service, order in rows[: kb.PAGE_SIZE]]
    await render(call, app, texts.MY_DOMAINS, kb.my_domains(items, page, len(rows) > kb.PAGE_SIZE))


async def _own(call: CallbackQuery, session: AsyncSession, service_id: int, user: User) -> tuple[Service, DomainOrder] | None:
    """Load a domain of this user; forged/foreign ids get an alert and nothing else."""
    loaded = await domains.get_domain(session, service_id)
    if loaded is None:
        await _alert(call, common.NOT_FOUND)
        return None
    if loaded[0].user_id != user.id:
        await _alert(call, common.NOT_ALLOWED)
        return None
    return loaded


async def _render_view(
    event: Message | CallbackQuery, app: App, service: Service, order: DomainOrder, notice: str = ""
) -> None:
    now = datetime.now(timezone.utc)
    days = remaining_days(service.expires_at, now)
    remaining = texts.REMAINING.format(days=days) if days and service.status == ServiceStatus.ACTIVE.value else ""
    in_progress = service.status in (ServiceStatus.PENDING.value, ServiceStatus.ACTIVE.value)
    requested = (
        texts.REQUESTED_BLOCK.format(nameservers=domains.ns_list(order.requested_nameservers))
        if order.status == DomainStatus.NS_REVIEW.value and order.requested_nameservers
        else ""
    )
    text = notice + texts.DOMAIN_VIEW.format(
        domain_lines=domains.domain_lines(order.domain),
        status=domains.status_text(service, order),
        created=jdate(service.created_at, app.config.tz),
        expires=jdate(service.expires_at, app.config.tz),
        remaining=remaining,
        nameservers=domains.ns_list(order.nameservers),
        requested=requested,
        note=texts.NOTE_BLOCK.format(note=esc(order.admin_note)) if order.admin_note else "",
        hint=texts.VIEW_HINTS.get(order.status, "") if in_progress else "",
    )
    markup = kb.domain_view(
        service.id,
        can_ns=domains.can_submit_nameservers(service, order),
        can_cancel_ns=order.status == DomainStatus.NS_REVIEW.value and service.status == ServiceStatus.ACTIVE.value,
        can_renew=domains.renew_block_reason(service, order, now) is None,
    )
    await render(event, app, text, markup)


@router.callback_query(ServiceCB.filter((F.kind == DOMAIN) & (F.action == "view")))
async def view_domain(
    call: CallbackQuery, callback_data: ServiceCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    loaded = await _own(call, session, callback_data.id, user)
    if loaded is None:
        return
    await state.clear()
    await _render_view(call, app, *loaded)


@router.callback_query(ServiceCB.filter((F.kind == DOMAIN) & (F.action == "whois")))
async def whois_check(
    call: CallbackQuery, callback_data: ServiceCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    loaded = await _own(call, session, callback_data.id, user)
    if loaded is None:
        return
    await state.clear()
    service, order = loaded
    domain = order.domain
    await session.commit()  # release the connection during the WHOIS query
    result = await domains.whois_lookup(app, domain, ttl=domains.WHOIS_LIVE_TTL)
    await render(call, app, domains.whois_text(result, domain, app.config.tz), kb.whois_view(service.id))


# ============================================================================================ nameservers


@router.callback_query(ServiceCB.filter((F.kind == DOMAIN) & (F.action == "ns")))
async def ns_start(
    call: CallbackQuery, callback_data: ServiceCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    loaded = await _own(call, session, callback_data.id, user)
    if loaded is None:
        return
    service, order = loaded
    await state.clear()
    if not domains.can_submit_nameservers(service, order):
        await _alert(call, texts.NS_NOT_ALLOWED)
        await _render_view(call, app, service, order)
        return
    await state.set_state(DomainNs.ns)
    await state.update_data(dom_ns_svc=service.id, dom_ns=[])
    await render(call, app, domains.ns_prompt(texts.NS_PROMPT, order.domain, []), kb.ns_step(service.id, 1))


async def _ns_session(
    state: FSMContext, session: AsyncSession, user: User, service_id: int | None = None
) -> tuple[Service, DomainOrder, list[str]] | None:
    data = await state.get_data()
    stored = data.get("dom_ns_svc")
    if not stored or (service_id is not None and stored != service_id):
        return None
    loaded = await domains.get_domain(session, stored)
    if loaded is None or loaded[0].user_id != user.id:
        return None
    return loaded[0], loaded[1], list(data.get("dom_ns") or [])


@router.message(DomainNs.ns, TEXT_INPUT)
async def ns_input(message: Message, state: FSMContext, app: App, session: AsyncSession, user: User) -> None:
    current = await _ns_session(state, session, user)
    if current is None:
        await state.clear()
        await render(message, app, texts.SESSION_EXPIRED, kb.back_to(DomCB(action="mine")))
        return
    service, order, collected = current
    if not domains.can_submit_nameservers(service, order):
        await state.clear()
        await _render_view(message, app, service, order, texts.NS_NOT_ALLOWED + "\n\n")
        return
    try:
        host = domains.normalize_hostname(message.text)
        if host in collected:
            raise DomainInputError("duplicate")
    except DomainInputError as exc:
        error = texts.NS_ERRORS.get(exc.reason, texts.NS_ERRORS["invalid"])
        text = domains.ns_prompt(texts.NS_PROMPT, order.domain, collected, error)
        await render(message, app, text, kb.ns_step(service.id, len(collected) + 1))
        return
    collected.append(host)
    await state.update_data(dom_ns=collected)
    if len(collected) >= domains.MAX_NAMESERVERS:
        await _ns_confirm(message, app, state, service, order, collected)
        return
    text = domains.ns_prompt(texts.NS_PROMPT, order.domain, collected)
    await render(message, app, text, kb.ns_step(service.id, len(collected) + 1))


async def _ns_confirm(
    event: Message | CallbackQuery, app: App, state: FSMContext, service: Service, order: DomainOrder, hosts: list[str]
) -> None:
    await state.set_state(DomainNs.confirm)
    text = texts.NS_CONFIRM.format(
        domain=esc(domains.to_unicode(order.domain)), nameservers=domains.ns_list(hosts)
    )
    await render(event, app, text, kb.ns_confirm(service.id))


async def _ns_expired(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, user: User, service_id: int) -> None:
    await state.clear()
    loaded = await _own(call, session, service_id, user)
    if loaded is None:
        return
    await _alert(call, common.EXPIRED_BUTTON)
    await _render_view(call, app, *loaded)


@router.callback_query(DomSvcCB.filter(F.action == "nsdone"))
async def ns_done(
    call: CallbackQuery, callback_data: DomSvcCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    current = await _ns_session(state, session, user, callback_data.id)
    if current is None or await state.get_state() != DomainNs.ns.state:
        await _ns_expired(call, app, session, state, user, callback_data.id)
        return
    service, order, collected = current
    if len(collected) < domains.MIN_NAMESERVERS:
        await _alert(call, texts.NS_ERRORS["count"])
        return
    await _ns_confirm(call, app, state, service, order, collected)


@router.callback_query(DomSvcCB.filter(F.action == "nssend"))
async def ns_send(
    call: CallbackQuery,
    callback_data: DomSvcCB,
    state: FSMContext,
    app: App,
    session: AsyncSession,
    user: User,
    bot: Bot,
) -> None:
    current = await _ns_session(state, session, user, callback_data.id)
    if current is None or await state.get_state() != DomainNs.confirm.state:
        await _ns_expired(call, app, session, state, user, callback_data.id)
        return
    _, _, collected = current
    await state.clear()
    try:
        service, order = await domains.submit_nameservers(
            session, callback_data.id, user_id=user.id, nameservers=collected
        )
    except (DomainStateError, DomainInputError) as exc:
        reason = getattr(exc, "reason", "state")
        if reason in ("owner", "not_found"):
            await _alert(call, common.NOT_ALLOWED)
            return
        await _alert(call, texts.NS_SAME if reason == "same" else texts.NS_NOT_ALLOWED)
        loaded = await domains.get_domain(session, callback_data.id)
        if loaded is not None:
            await _render_view(call, app, *loaded)
        return
    await session.commit()
    await _render_view(call, app, service, order, texts.NS_SUBMITTED + "\n\n")
    admin_text = await domains.admin_domain_text(session, app, service, order, texts.ADMIN_TITLE_NS_REVIEW)
    await notify_admins(bot, app, admin_text, kb.admin_domain(service.id, order.status, service.status, kb.ORIGIN_MENU))


@router.callback_query(ServiceCB.filter((F.kind == DOMAIN) & (F.action == "nscancel")))
async def ns_cancel_request(
    call: CallbackQuery, callback_data: ServiceCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    loaded = await _own(call, session, callback_data.id, user)
    if loaded is None:
        return
    await state.clear()
    try:
        service, order = await domains.cancel_nameserver_request(session, callback_data.id, user_id=user.id)
    except DomainStateError:
        await _alert(call, texts.NS_NOTHING_TO_CANCEL)
        await _render_view(call, app, *loaded)
        return
    await session.commit()
    await _render_view(call, app, service, order, texts.NS_REQUEST_CANCELLED + "\n\n")


# ============================================================================================ renewal


def _renew_block_text(reason: str) -> str:
    if reason == "too_late":
        return texts.RENEW_TOO_LATE.format(days=domains.RENEW_GRACE_DAYS)
    if reason == "no_price":
        return texts.RENEW_NO_PRICE
    if reason == "changed":
        return texts.RENEW_CHANGED
    return texts.RENEW_NOT_ALLOWED


async def _renewable(
    call: CallbackQuery, app: App, session: AsyncSession, service: Service, order: DomainOrder
) -> DomainTld | None:
    """The TLD (renewal price) when the domain can be renewed now; otherwise explain and show the domain."""
    reason = domains.renew_block_reason(service, order)
    tld = None
    if reason is None:
        tld = await domains.find_tld(session, order.domain, active_only=False)
        if tld is None:
            reason = "no_price"
    if reason is not None:
        await _alert(call, _renew_block_text(reason))
        await _render_view(call, app, service, order)
        return None
    return tld


@router.callback_query(ServiceCB.filter((F.kind == DOMAIN) & (F.action == "renew")))
async def renew_start(
    call: CallbackQuery, callback_data: ServiceCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    loaded = await _own(call, session, callback_data.id, user)
    if loaded is None:
        return
    await state.clear()
    service, order = loaded
    tld = await _renewable(call, app, session, service, order)
    if tld is None:
        return
    text = texts.RENEW.format(
        domain_lines=domains.domain_lines(order.domain),
        expires=jdate(service.expires_at, app.config.tz),
        price=money(tld.renew_price),
    )
    years_prices = [(years, tld.renew_price * years) for years in domains.YEARS_OPTIONS]
    await render(call, app, text, kb.renew_years(service.id, years_prices))


async def _render_renew_details(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    user: User,
    service: Service,
    order: DomainOrder,
    tld: DomainTld,
    years: int,
    notice: str = "",
) -> None:
    data = await state.get_data()
    code = data.get("dom_rn_code") if data.get("dom_rn_svc") == service.id else None
    base = tld.renew_price * years
    if code:
        try:
            quote = await quote_price(session, user_id=user.id, kind=ProductKind.DOMAIN, base_price=base, code=code, app=app)
        except DiscountError as exc:
            await state.update_data(dom_rn_code=None)
            notice = f"{_discount_error(exc.reason)}\n\n"
            quote = await quote_price(session, user_id=user.id, kind=ProductKind.DOMAIN, base_price=base, code=None, app=app)
    else:
        quote = await quote_price(session, user_id=user.id, kind=ProductKind.DOMAIN, base_price=base, code=None, app=app)
    discount = (
        texts.DISCOUNT_LINE.format(code=esc(quote.code), amount=money(quote.discount_amount))
        if quote.discount_amount
        else ""
    )
    text = notice + texts.RENEW_DETAILS.format(
        domain_lines=domains.domain_lines(order.domain),
        years=years,
        price=money(base),
        discount=discount,
        final=money(quote.final_price),
        new_expiry=jdate(domains.renewed_expiry(service, years), app.config.tz),
    )
    await render(event, app, text, kb.renew_details(service.id, years, domains.expiry_token(service)))


@router.callback_query(DomSvcCB.filter(F.action == "ry"))
async def renew_years(
    call: CallbackQuery, callback_data: DomSvcCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    loaded = await _own(call, session, callback_data.id, user)
    if loaded is None:
        return
    if callback_data.arg not in domains.YEARS_OPTIONS:
        await _alert(call, common.NOT_FOUND)
        return
    if await state.get_state() is not None:
        await state.set_state(None)  # leaving the discount input; keeps an applied code
    service, order = loaded
    tld = await _renewable(call, app, session, service, order)
    if tld is None:
        return
    await _render_renew_details(call, app, session, state, user, service, order, tld, callback_data.arg)


@router.callback_query(DomSvcCB.filter(F.action == "rdisc"))
async def renew_discount_start(
    call: CallbackQuery, callback_data: DomSvcCB, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    loaded = await _own(call, session, callback_data.id, user)
    if loaded is None:
        return
    if callback_data.arg not in domains.YEARS_OPTIONS:
        await _alert(call, common.NOT_FOUND)
        return
    await state.set_state(DomainRenew.discount)
    await state.update_data(dom_rn_svc=callback_data.id, dom_rn_years=callback_data.arg)
    back = DomSvcCB(id=callback_data.id, action="ry", arg=callback_data.arg)
    await render(call, app, common.ENTER_DISCOUNT, kb.cancel_to(back))


@router.message(DomainRenew.discount, TEXT_INPUT)
async def renew_discount_input(
    message: Message, state: FSMContext, app: App, session: AsyncSession, user: User
) -> None:
    data = await state.get_data()
    service_id, years = data.get("dom_rn_svc"), data.get("dom_rn_years")
    loaded = await domains.get_domain(session, service_id) if service_id else None
    if loaded is None or loaded[0].user_id != user.id or years not in domains.YEARS_OPTIONS:
        await state.clear()
        await render(message, app, texts.SESSION_EXPIRED, kb.back_to(DomCB(action="mine")))
        return
    service, order = loaded
    tld = await domains.find_tld(session, order.domain, active_only=False)
    reason = domains.renew_block_reason(service, order) or (None if tld is not None else "no_price")
    if reason is not None:
        await state.clear()
        await _render_view(message, app, service, order, _renew_block_text(reason) + "\n\n")
        return
    try:
        quote = await quote_price(
            session,
            user_id=user.id,
            kind=ProductKind.DOMAIN,
            base_price=tld.renew_price * years,
            code=message.text.strip(),
            app=app,
        )
    except DiscountError as exc:
        back = DomSvcCB(id=service.id, action="ry", arg=years)
        await render(message, app, f"{_discount_error(exc.reason)}\n\n{common.ENTER_DISCOUNT}", kb.cancel_to(back))
        return
    await state.update_data(dom_rn_code=quote.code)
    await state.set_state(None)
    notice = common.DISCOUNT_APPLIED.format(code=esc(quote.code), amount=money(quote.discount_amount)) + "\n\n"
    await _render_renew_details(message, app, session, state, user, service, order, tld, years, notice)


@router.callback_query(DomSvcCB.filter(F.action == "rpay"))
async def renew_pay(
    call: CallbackQuery,
    callback_data: DomSvcCB,
    state: FSMContext,
    app: App,
    session: AsyncSession,
    user: User,
    bot: Bot,
) -> None:
    loaded = await _own(call, session, callback_data.id, user)
    if loaded is None:
        return
    years = callback_data.arg
    data = await state.get_data()
    code = data.get("dom_rn_code") if data.get("dom_rn_svc") == callback_data.id else None
    try:
        renewed = await domains.renew_domain(
            session,
            app,
            service_id=callback_data.id,
            user_id=user.id,
            years=years,
            token=callback_data.tok,
            code=code,
        )
    except DomainStateError as exc:
        if exc.reason in ("owner", "not_found"):
            await _alert(call, common.NOT_ALLOWED)
            return
        await _alert(call, _renew_block_text(exc.reason))
        current = await domains.get_domain(session, callback_data.id)
        if current is not None:
            await _render_view(call, app, *current)
        return
    except DiscountError as exc:
        await state.update_data(dom_rn_code=None)
        await _alert(call, _discount_error(exc.reason))
        service, order = loaded
        tld = await _renewable(call, app, session, service, order)
        if tld is not None:
            await _render_renew_details(call, app, session, state, user, service, order, tld, years)
        return
    except InsufficientBalance as exc:
        text = common.INSUFFICIENT_BALANCE.format(
            balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
        )
        back = DomSvcCB(id=callback_data.id, action="ry", arg=years)
        await render(call, app, text, insufficient_balance(exc.missing, back))
        return

    await session.commit()
    await state.clear()
    service, order, invoice = renewed.service, renewed.order, renewed.checkout.invoice
    expires = jdate(service.expires_at, app.config.tz)
    text = texts.RENEW_DONE.format(
        code=esc(invoice.code),
        domain_lines=domains.domain_lines(order.domain),
        years=years,
        amount=money(invoice.amount),
        expires=expires,
    )
    await render(call, app, text, kb.renew_done(service.id))
    await _notify_referrer(bot, renewed.checkout)
    admin_text = texts.ADMIN_RENEW_NOTICE.format(
        domain_lines=domains.domain_lines(order.domain),
        user=domains.user_text(user, user.id),
        years=years,
        amount=money(invoice.amount),
        code=esc(invoice.code),
        expires=expires,
    )
    await notify_admins(bot, app, admin_text, kb.admin_view_button(service.id))


__all__ = ["router"]
