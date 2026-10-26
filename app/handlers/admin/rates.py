"""Dollar rate (section='rates'): live/manual rate, markup, rounding and dollar prices of products."""

from __future__ import annotations

import math
from datetime import datetime
from decimal import Decimal, InvalidOperation

from aiogram import F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import BotLicensePlan, Product
from app.filters import IsAdmin
from app.keyboards.common import AdminCB
from app.services import rates
from app.services.settings import K
from app.texts import common
from app.texts import rates as t
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, fit, money, parse_int, to_en_digits

router = Router(name="admin.rates")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

NOT_COMMAND = ~F.text.startswith("/")
PAGE = 10
STEPS = (1, 100, 1000, 10000)
Event = Message | CallbackQuery


class RtCB(CallbackData, prefix="rt"):
    """action: home | refresh | mode | manual | markup | step | kinds | list | item | usd | clear | cancel."""

    action: str
    kind: str = ""
    id: int = 0
    page: int = 0


class RateForm(StatesGroup):
    manual = State()
    markup = State()
    step = State()
    usd = State()


def _with_note(note: str, text: str) -> str:
    return f"{note}\n\n{text}" if note else text


def _cancel(back: RtCB | None = None) -> InlineKeyboardMarkup:
    return Kb().cancel(back or RtCB(action="home")).markup()


# ---------------------------------------------------------------------------- section


async def show_section(event: Event, app: App, session: AsyncSession, note: str = "") -> None:
    s = await app.settings.get_many(
        K.USD_RATE, K.USD_RATE_MODE, K.USD_RATE_MARKUP, K.USD_RATE_MARKET, K.USD_RATE_SOURCES, K.USD_RATE_AT,
        K.USD_PRICE_STEP,
    )
    auto = s[K.USD_RATE_MODE] == "auto"
    sources = "".join(
        t.SOURCE_LINE.format(name=rates.SOURCE_NAMES.get(name, esc(name)), price=f"{int(value):,}")
        for name, value in (s[K.USD_RATE_SOURCES] or {}).items()
    ) if auto else ""
    count = (await session.scalar(select(func.count()).select_from(Product).where(Product.price_usd.is_not(None))) or 0) + (
        await session.scalar(select(func.count()).select_from(BotLicensePlan).where(BotLicensePlan.price_usd.is_not(None))) or 0
    )
    at = s[K.USD_RATE_AT]
    try:
        at_text = jdatetime_str(datetime.fromisoformat(at), app.config.tz) if at else t.NONE
    except ValueError:
        at_text = t.NONE
    text = t.SECTION.format(
        mode=t.MODE_AUTO if auto else t.MODE_MANUAL,
        market=money(int(Decimal(str(s[K.USD_RATE_MARKET])))) if s[K.USD_RATE_MARKET] else t.NONE,
        sources=sources, markup=s[K.USD_RATE_MARKUP], rate=f"{int(s[K.USD_RATE] or 0):,}", at=at_text,
        step=f"{int(s[K.USD_PRICE_STEP] or 1):,}", count=count,
    )
    kb = (
        Kb()
        .row(green(t.BTN_RT_REFRESH, RtCB(action="refresh")) if auto else None)
        .row(blue(t.BTN_RT_AUTO if auto else t.BTN_RT_MANUAL, RtCB(action="mode")))
        .row(blue(t.BTN_RT_SET_MANUAL, RtCB(action="manual")), blue(t.BTN_RT_MARKUP, RtCB(action="markup")))
        .row(blue(t.BTN_RT_STEP, RtCB(action="step")), green(t.BTN_RT_PRODUCTS, RtCB(action="kinds")))
        .back(AdminCB(section="home"))
    )
    await render(event, app, _with_note(note, text), kb.markup())


@router.callback_query(AdminCB.filter(F.section == "rates"))
@router.callback_query(RtCB.filter(F.action.in_({"home", "cancel"})))
async def cb_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await show_section(call, app, session)


@router.callback_query(RtCB.filter(F.action == "refresh"))
async def cb_refresh(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    try:
        result = await rates.refresh(app)
    except rates.RateError as exc:
        note = t.REFRESH_FAILED.format(reason=t.ERRORS.get(exc.reason, esc(exc.reason)))
    else:
        note = t.REFRESHED.format(rate=f"{result.rate:,}", count=result.synced)
    await show_section(call, app, session, note)


@router.callback_query(RtCB.filter(F.action == "mode"))
async def cb_mode(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    auto = await app.settings.get(K.USD_RATE_MODE) == "auto"
    await app.settings.set(K.USD_RATE_MODE, "manual" if auto else "auto")
    note = t.MODE_SWITCHED_MANUAL if auto else t.MODE_SWITCHED_AUTO
    if not auto:
        try:
            result = await rates.refresh(app)
            note += "\n" + t.REFRESHED.format(rate=f"{result.rate:,}", count=result.synced)
        except rates.RateError as exc:
            note += "\n" + t.REFRESH_FAILED.format(reason=t.ERRORS.get(exc.reason, esc(exc.reason)))
    await show_section(call, app, session, note)


@router.callback_query(RtCB.filter(F.action.in_({"manual", "markup", "step"})))
async def cb_form(call: CallbackQuery, callback_data: RtCB, app: App, state: FSMContext) -> None:
    action = callback_data.action
    await state.set_state({"manual": RateForm.manual, "markup": RateForm.markup, "step": RateForm.step}[action])
    if action == "manual":
        text = t.ASK_MANUAL
    elif action == "markup":
        text = t.ASK_MARKUP.format(markup=await app.settings.get(K.USD_RATE_MARKUP))
    else:
        text = t.ASK_STEP.format(step=await app.settings.get(K.USD_PRICE_STEP))
    await render(call, app, text, _cancel())


@router.message(RateForm.manual, F.text, NOT_COMMAND)
async def msg_manual(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    rate = parse_int(message.text)
    if rate is None or not rates.MIN_RATE <= rate <= rates.MAX_RATE:
        await render(message, app, _with_note(t.ERR_RATE, t.ASK_MANUAL), _cancel())
        return
    await state.clear()
    synced = await rates.set_manual(app, rate)
    await show_section(message, app, session, t.REFRESHED.format(rate=f"{rate:,}", count=synced))


@router.message(RateForm.markup, F.text, NOT_COMMAND)
async def msg_markup(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    raw = to_en_digits((message.text or "").strip()).replace("٪", "").replace("%", "").replace("٫", ".")
    try:
        value = Decimal(raw)
    except InvalidOperation:
        value = None
    if value is None or not Decimal(-20) <= value <= Decimal(50):
        await render(message, app, _with_note(t.ERR_MARKUP, t.ASK_MARKUP.format(
            markup=await app.settings.get(K.USD_RATE_MARKUP))), _cancel())
        return
    await state.clear()
    await app.settings.set(K.USD_RATE_MARKUP, float(value) if value != value.to_integral() else int(value))
    note = t.SAVED
    if await app.settings.get(K.USD_RATE_MODE) == "auto":
        try:
            result = await rates.refresh(app)
            note = t.REFRESHED.format(rate=f"{result.rate:,}", count=result.synced)
        except rates.RateError as exc:
            note = t.REFRESH_FAILED.format(reason=t.ERRORS.get(exc.reason, esc(exc.reason)))
    await show_section(message, app, session, note)


@router.message(RateForm.step, F.text, NOT_COMMAND)
async def msg_step(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    step = parse_int(message.text)
    if step not in STEPS:
        await render(message, app, _with_note(t.ERR_STEP, t.ASK_STEP.format(
            step=await app.settings.get(K.USD_PRICE_STEP))), _cancel())
        return
    await state.clear()
    await app.settings.set(K.USD_PRICE_STEP, step)
    synced = await rates.sync_prices(app, session)
    await session.commit()
    await show_section(message, app, session, t.REFRESHED.format(rate=f"{int(await app.settings.get(K.USD_RATE)):,}",
                                                                 count=synced))


# ---------------------------------------------------------------------------- dollar prices


def _model(kind: str) -> type[Product] | type[BotLicensePlan] | None:
    if kind == "botplan":
        return BotLicensePlan
    return Product if kind in t.KIND_NAMES else None


async def _item(session: AsyncSession, kind: str, item_id: int) -> Product | BotLicensePlan | None:
    model = _model(kind)
    if model is None:
        return None
    item = await session.get(model, item_id)
    if item is None or (isinstance(item, Product) and item.kind != kind):
        return None
    return item


@router.callback_query(RtCB.filter(F.action == "kinds"))
async def cb_kinds(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    kb = Kb()
    kb.rows([blue(name, RtCB(action="list", kind=kind)) for kind, name in t.KIND_NAMES.items()], width=2)
    await render(call, app, t.PRODUCTS_KINDS, kb.back(RtCB(action="home"), t.BTN_RT_BACK).markup())


@router.callback_query(RtCB.filter(F.action == "list"))
async def cb_list(call: CallbackQuery, callback_data: RtCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    kind = callback_data.kind
    model = _model(kind)
    if model is None:
        await call.answer()
        return
    query = select(model)
    if model is Product:
        query = query.where(Product.kind == kind)
    total = await session.scalar(select(func.count()).select_from(query.subquery())) or 0
    pages = max(1, math.ceil(total / PAGE))
    page = min(max(0, callback_data.page), pages - 1)
    rows = (await session.execute(query.order_by(model.sort_order, model.id).offset(page * PAGE).limit(PAGE))).scalars().all()
    kb = Kb()
    for row in rows:
        label = t.PRODUCT_BUTTON.format(mark="💵 " if row.price_usd is not None else "", title=row.title,
                                        price=rates.format_usd(row.price_usd) if row.price_usd is not None else f"{row.price:,}")
        kb.row(blue(fit(label, 40), RtCB(action="item", kind=kind, id=row.id, page=page)))
    kb.row(
        blue(common.BTN_PREV, RtCB(action="list", kind=kind, page=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, RtCB(action="list", kind=kind, page=page + 1)) if page + 1 < pages else None,
    )
    kb.back(RtCB(action="kinds"))
    name = t.KIND_NAMES[kind]
    text = t.PRODUCTS.format(kind=name, page=page + 1, pages=pages) if total else t.PRODUCTS_EMPTY.format(kind=name)
    await render(call, app, text, kb.markup())


async def show_item(event: Event, app: App, kind: str, item: Product | BotLicensePlan, page: int, note: str = "") -> None:
    text = t.PRODUCT.format(
        title=esc(item.title), price=money(item.price), usd=rates.format_usd(item.price_usd),
        mode=t.PRICE_MODE_USD if item.price_usd is not None else t.PRICE_MODE_TOMAN,
        rate=f"{int(await app.settings.get(K.USD_RATE) or 0):,}",
    )
    kb = Kb().row(green(t.BTN_RT_SET_USD, RtCB(action="usd", kind=kind, id=item.id, page=page)))
    if item.price_usd is not None:
        kb.row(red(t.BTN_RT_CLEAR_USD, RtCB(action="clear", kind=kind, id=item.id, page=page)))
    kb.back(RtCB(action="list", kind=kind, page=page))
    await render(event, app, _with_note(note, text), kb.markup())


@router.callback_query(RtCB.filter(F.action == "item"))
async def cb_item(call: CallbackQuery, callback_data: RtCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    item = await _item(session, callback_data.kind, callback_data.id)
    if item is None:
        await call.answer()
        return
    await show_item(call, app, callback_data.kind, item, callback_data.page)


@router.callback_query(RtCB.filter(F.action == "usd"))
async def cb_usd(call: CallbackQuery, callback_data: RtCB, app: App, state: FSMContext) -> None:
    await state.set_state(RateForm.usd)
    await state.update_data(rt_kind=callback_data.kind, rt_id=callback_data.id, rt_page=callback_data.page)
    rate = int(await app.settings.get(K.USD_RATE) or 0)
    back = RtCB(action="item", kind=callback_data.kind, id=callback_data.id, page=callback_data.page)
    await render(call, app, t.ASK_USD.format(example=money(rate)), _cancel(back))


@router.message(RateForm.usd, F.text, NOT_COMMAND)
async def msg_usd(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    kind, item_id, page = str(data.get("rt_kind")), int(data.get("rt_id") or 0), int(data.get("rt_page") or 0)
    raw = (message.text or "").strip()
    usd = rates.parse_usd(raw if "$" in raw else f"{raw}$")
    if usd is None:
        back = RtCB(action="item", kind=kind, id=item_id, page=page)
        rate = int(await app.settings.get(K.USD_RATE) or 0)
        await render(message, app, _with_note(t.ERR_USD, t.ASK_USD.format(example=money(rate))), _cancel(back))
        return
    await state.clear()
    item = await _item(session, kind, item_id)
    if item is None:
        await show_section(message, app, session)
        return
    await rates.set_usd_price(app, session, item, usd)
    await session.commit()
    await show_item(message, app, kind, item, page, t.USD_SET.format(usd=rates.format_usd(usd), price=money(item.price)))


@router.callback_query(RtCB.filter(F.action == "clear"))
async def cb_clear(call: CallbackQuery, callback_data: RtCB, app: App, session: AsyncSession) -> None:
    item = await _item(session, callback_data.kind, callback_data.id)
    if item is None:
        await call.answer()
        return
    await rates.set_usd_price(app, session, item, None)
    await session.commit()
    await show_item(call, app, callback_data.kind, item, callback_data.page, t.USD_CLEARED.format(price=money(item.price)))


@router.message(RateForm.manual, NOT_COMMAND)
@router.message(RateForm.markup, NOT_COMMAND)
@router.message(RateForm.step, NOT_COMMAND)
@router.message(RateForm.usd, NOT_COMMAND)
async def msg_not_text(message: Message, app: App) -> None:
    await render(message, app, t.ERR_TEXT, _cancel())
