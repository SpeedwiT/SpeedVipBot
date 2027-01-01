"""VPN products (section='vpn'): categories & plans CRUD (step-by-step FSM forms), custom plan pricing,
test account settings and test-account resets.

Forms are described declaratively (`Field`): every question validates the typed answer (re-ask with a
Persian error), offers its buttons (choices / ♾ unlimited / skip) and a red cancel; a summary screen
confirms before saving. Editing a single field reuses the same `Field` (same validation) and ends with
an "old -> new" confirmation.

Owner: feature B3.
"""

from __future__ import annotations

import contextlib
import logging
import secrets
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import StateFilter
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, MessageOriginHiddenUser, MessageOriginUser
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ProductKind, ServiceStatus
from app.db.models import Category, Panel, Product, Service, User, VpnAccount
from app.filters import IsAdmin
from app.keyboards.admin_vpn import (
    AvCatCB,
    AvDeliverCB,
    AvFormCB,
    AvPlanCB,
    AvVpnCB,
    admin_home,
    form_confirm,
    form_step,
    label_with,
    toggle_button,
)
from app.keyboards.common import AdminCB
from app.services import rates
from app.services.notify import safe_send
from app.services import vpn
from app.services.settings import K
from app.states.admin_vpn import CategoryForm, FieldEdit, ManualDeliver, PlanForm, TestReset
from app.texts import admin_vpn as t
from app.texts import common
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.text import esc, fit, gb, money, parse_int

logger = logging.getLogger(__name__)

router = Router(name="admin.vpn")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

VPN = ProductKind.VPN.value
NOT_COMMAND = ~F.text.startswith("/")  # typed commands (/start) are never taken as form answers
SAMPLE_GB, SAMPLE_DAYS = 50, 30
CUSTOM_KEYS = (
    K.VPN_PRICE_PER_GB,
    K.VPN_PRICE_PER_DAY,
    K.VPN_CUSTOM_MIN_GB,
    K.VPN_CUSTOM_MAX_GB,
    K.VPN_CUSTOM_MIN_DAYS,
    K.VPN_CUSTOM_MAX_DAYS,
    K.VPN_CUSTOM_PANEL_ID,
)
TEST_KEYS = (K.TEST_DATA_GB, K.TEST_DAYS)


# ================================================================= small helpers


class Invalid(Exception):
    """A typed/clicked answer was rejected; the message is shown to the admin."""

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


@dataclass
class Ctx:
    app: App
    session: AsyncSession
    data: dict[str, Any]


async def _toast(call: CallbackQuery, text: str, *, alert: bool = False) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(text, show_alert=alert)


async def _leave_form(call: CallbackQuery, state: FSMContext) -> None:
    if await state.get_state() is not None:
        await state.clear()
        await _toast(call, common.CANCELLED)


async def _once(app: App, key: str) -> bool:
    try:
        return bool(await app.redis.set(f"vipbot:av:once:{key}", 1, nx=True, ex=900))
    except Exception:
        return True


def _single_line(text: str | None, limit: int) -> str | None:
    value = (text or "").strip()
    if not value or len(value) > limit or "\n" in value:
        return None
    return value


def is_emoji(text: str | None) -> bool:
    """One emoji (incl. flags, keycaps and ZWJ sequences); no letters, digits-only or spaces."""
    value = (text or "").strip()
    if not value or len(value) > 16 or any(ch.isspace() for ch in value):
        return False
    keycap = "⃣" in value
    symbol = False
    for ch in value:
        category = unicodedata.category(ch)
        if category[0] in "LZ" or (category[0] == "N" and not keycap) or category[0] == "P":
            return False
        if category in ("So", "Sk") or ch == "⃣":
            symbol = True
    return symbol


def _int_in(text: str | None, low: int, high: int, error: str) -> int:
    number = parse_int(text)
    if number is None or not low <= number <= high:
        raise Invalid(error)
    return number


def _days(value: int) -> str:
    return t.UNLIMITED if not value else t.DAYS_FMT.format(days=f"{value:,}")


def _users(value: int) -> str:
    return t.UNLIMITED if not value else t.USERS_FMT.format(users=f"{value:,}")


def _stock(value: int | None) -> str:
    return t.UNLIMITED if value is None else t.STOCK_FMT.format(stock=f"{value:,}")


def _yes_no(value: Any) -> str:
    return t.YES if value else t.NO


async def _panel_name(session: AsyncSession, panel_id: int | None) -> str:
    if not panel_id:
        return t.NO_PANEL
    panel = await session.get(Panel, int(panel_id))
    if panel is None:
        return t.PANEL_MISSING
    return esc(panel.name) + ("" if panel.is_active else " (⛔️ غیرفعال)")


async def _active_panels(session: AsyncSession) -> list[Panel]:
    return list(
        (await session.execute(select(Panel).where(Panel.is_active.is_(True)).order_by(Panel.id))).scalars().all()
    )


def _panel_label(panel: Panel) -> str:
    return label_with(f"{panel.name} — {t.PANEL_TYPE_SHORT.get(panel.type, panel.type)}", "🖧")


async def _vpn_category(session: AsyncSession, category_id: int | None, *, lock: bool = False) -> Category | None:
    if not category_id:
        return None
    stmt = select(Category).where(Category.id == int(category_id), Category.kind == VPN)
    if lock:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def _vpn_plan(session: AsyncSession, product_id: int | None, *, lock: bool = False) -> Product | None:
    if not product_id:
        return None
    stmt = select(Product).where(Product.id == int(product_id), Product.kind == VPN)
    if lock:
        stmt = stmt.with_for_update()
    return (await session.execute(stmt)).scalar_one_or_none()


async def _categories(session: AsyncSession, *, lock: bool = False) -> list[Category]:
    stmt = select(Category).where(Category.kind == VPN).order_by(Category.sort_order, Category.id)
    if lock:
        stmt = stmt.with_for_update()
    return list((await session.execute(stmt)).scalars().all())


async def _plans(session: AsyncSession, category_id: int, *, lock: bool = False) -> list[Product]:
    stmt = (
        select(Product)
        .where(Product.kind == VPN, Product.category_id == category_id)
        .order_by(Product.sort_order, Product.id)
    )
    if lock:
        stmt = stmt.with_for_update()
    return [p for p in (await session.execute(stmt)).scalars().all() if not (p.specs or {}).get("is_quota")]


async def _quota_plans(session: AsyncSession) -> list[Product]:
    stmt = select(Product).where(Product.kind == VPN).order_by(Product.sort_order, Product.id)
    return [p for p in (await session.execute(stmt)).scalars().all() if (p.specs or {}).get("is_quota")]


def _move(rows: list[Any], target_id: int, direction: str) -> bool:
    """Swap the row with its neighbour and renumber sort_order 0..n-1. False at the edge."""
    ids = [row.id for row in rows]
    if target_id not in ids:
        return False
    index = ids.index(target_id)
    other = index - 1 if direction == "up" else index + 1
    if direction not in ("up", "down") or not 0 <= other < len(rows):
        return False
    rows[index], rows[other] = rows[other], rows[index]
    for position, row in enumerate(rows):
        row.sort_order = position
    return True


# ================================================================= field definitions


Parser = Callable[[str, Ctx], Awaitable[Any]]
Choices = Callable[[Ctx], Awaitable[list[tuple[str, str]]]]
Converter = Callable[[str, Ctx], Awaitable[Any]]
Shower = Callable[[Any, Ctx], Awaitable[str]]
Prompt = Callable[[Ctx], Awaitable[str]]


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    prompt: str | Prompt
    show: Shower
    parse: Parser | None = None  # typed answers
    choices: Choices | None = None  # button answers (label, value)
    convert: Converter | None = None  # button value -> stored value
    skip: bool = False  # optional: "skip" (add) / "clear" (edit) stores skip_value
    skip_value: Any = None
    unlimited: bool = False  # "♾ unlimited" stores unlimited_value
    unlimited_value: Any = 0


async def _show_text(value: Any, ctx: Ctx) -> str:
    return esc(value) if value else t.NONE


async def _show_desc(value: Any, ctx: Ctx) -> str:
    return esc(fit(str(value), 300)) if value else t.NONE


async def _show_bool(value: Any, ctx: Ctx) -> str:
    return _yes_no(value)


async def _show_cat_panel(value: Any, ctx: Ctx) -> str:
    return await _panel_name(ctx.session, value)


async def _show_plan_panel(value: Any, ctx: Ctx) -> str:
    if value:
        return await _panel_name(ctx.session, value)
    category = await _vpn_category(ctx.session, ctx.data.get("category_id"))
    return t.CATEGORY_PANEL_DEFAULT.format(panel=await _panel_name(ctx.session, category.panel_id if category else None))


async def _show_gb(value: Any, ctx: Ctx) -> str:
    return gb(int(value or 0))


async def _show_days(value: Any, ctx: Ctx) -> str:
    return _days(int(value or 0))


async def _show_users(value: Any, ctx: Ctx) -> str:
    return _users(int(value or 0))


async def _show_money(value: Any, ctx: Ctx) -> str:
    return money(int(value or 0))


async def _show_price(value: Any, ctx: Ctx) -> str:
    if isinstance(value, Product):
        value = value.price
    return rates.show_price_input(value)


async def _parse_price(text: str, ctx: Ctx) -> int | str:
    value = rates.price_input(text, 0, 1_000_000_000)
    if value is None:
        raise Invalid(t.ERR_PRICE)
    return value


async def _show_stock(value: Any, ctx: Ctx) -> str:
    return _stock(value)


async def _show_category(value: Any, ctx: Ctx) -> str:
    category = await _vpn_category(ctx.session, value)
    return esc(category.title) if category else t.NONE


async def _show_setting_gb(value: Any, ctx: Ctx) -> str:
    return vpn.fmt_volume(float(value or 0))


async def _show_setting_days(value: Any, ctx: Ctx) -> str:
    return vpn.fmt_duration(float(value or 0))


def _norm_num_text(text: str) -> str:
    return (
        text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫،", "01234567890123456789.."))
        .strip()
        .lower()
    )


async def _parse_test_gb(text: str, ctx: Ctx) -> float:
    import re
    raw = _norm_num_text(text)
    m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(mb|m|مگ|مگابایت|gb|g|گیگ|گیگابایت)?", raw)
    if not m:
        raise ValueError(t.ERR_TEST_GB)
    num = float(m.group(1))
    unit = m.group(2) or ""
    if unit in ("mb", "m", "مگ", "مگابایت"):
        if num < 50 or num > 100 * 1024:
            raise ValueError(t.ERR_TEST_GB)
        return num / 1024.0
    if abs(num - 0.05) < 1e-6:
        return 50.0 / 1024.0
    if num < (50.0 / 1024.0) - 1e-6 or num > 100.0:
        raise ValueError(t.ERR_TEST_GB)
    return num


async def _parse_test_days(text: str, ctx: Ctx) -> float:
    import re
    raw = _norm_num_text(text)
    m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(h|hr|hrs|hour|hours|ساعت|d|day|days|روز)?", raw)
    if not m:
        raise ValueError(t.ERR_TEST_DAYS)
    num = float(m.group(1))
    unit = m.group(2) or ""
    if unit in ("h", "hr", "hrs", "hour", "hours", "ساعت"):
        if num < 1 or num > 30 * 24:
            raise ValueError(t.ERR_TEST_DAYS)
        return num / 24.0
    if num < (1.0 / 24.0) - 1e-6 or num > 30.0:
        raise ValueError(t.ERR_TEST_DAYS)
    return num


# ---- parsers ----


async def _parse_cat_title(text: str, ctx: Ctx) -> str:
    value = _single_line(text, 32)
    if value is None:
        raise Invalid(t.ERR_CAT_TITLE, "title")
    stmt = select(func.count()).select_from(Category).where(
        Category.kind == VPN, func.lower(Category.title) == value.lower()
    )
    if ctx.data.get("edit") == "cat" and ctx.data.get("id"):
        stmt = stmt.where(Category.id != int(ctx.data["id"]))
    if (await ctx.session.execute(stmt)).scalar_one():
        raise Invalid(t.ERR_CAT_TITLE_TAKEN, "title")
    return value


async def _parse_icon(text: str, ctx: Ctx) -> str:
    if not is_emoji(text):
        raise Invalid(t.ERR_ICON)
    return text.strip()


async def _parse_desc(text: str, ctx: Ctx) -> str:
    value = (text or "").strip()
    if not value or len(value) > 1000:
        raise Invalid(t.ERR_DESC)
    return value


async def _parse_plan_title(text: str, ctx: Ctx) -> str:
    value = _single_line(text, 32)
    if value is None:
        raise Invalid(t.ERR_PLAN_TITLE, "title")
    stmt = select(func.count()).select_from(Product).where(
        Product.kind == VPN,
        Product.category_id == int(ctx.data.get("category_id") or 0),
        func.lower(Product.title) == value.lower(),
    )
    if ctx.data.get("edit") == "plan" and ctx.data.get("id"):
        stmt = stmt.where(Product.id != int(ctx.data["id"]))
    if (await ctx.session.execute(stmt)).scalar_one():
        raise Invalid(t.ERR_PLAN_TITLE_TAKEN, "title")
    return value


def _int_parser(low: int, high: int, error: str) -> Parser:
    async def parse(text: str, ctx: Ctx) -> int:
        return _int_in(text, low, high, error)

    return parse


# ---- choices / converters ----


async def _cat_panel_choices(ctx: Ctx) -> list[tuple[str, str]]:
    choices = [(_panel_label(p), str(p.id)) for p in await _active_panels(ctx.session)]
    return choices + [(t.BTN_NO_PANEL, "none")]


async def _plan_panel_choices(ctx: Ctx) -> list[tuple[str, str]]:
    return [(t.BTN_CATEGORY_PANEL, "cat")] + [(_panel_label(p), str(p.id)) for p in await _active_panels(ctx.session)]


async def _setting_panel_choices(ctx: Ctx) -> list[tuple[str, str]]:
    return await _cat_panel_choices(ctx)


async def _to_panel(value: str, ctx: Ctx) -> int | None:
    if value in ("none", "cat"):
        return None
    panel = await ctx.session.get(Panel, int(value))
    if panel is None or not panel.is_active:
        raise Invalid(t.ERR_PANEL_GONE)
    return panel.id


async def _yes_no_choices(ctx: Ctx) -> list[tuple[str, str]]:
    return [(common.BTN_YES, "1"), (common.BTN_NO, "0")]


async def _to_bool(value: str, ctx: Ctx) -> bool:
    return value == "1"


async def _category_choices(ctx: Ctx) -> list[tuple[str, str]]:
    return [(label_with(c.title, c.icon or "📂"), str(c.id)) for c in await _categories(ctx.session)]


async def _to_category(value: str, ctx: Ctx) -> int:
    category = await _vpn_category(ctx.session, int(value))
    if category is None:
        raise Invalid(t.ERR_CATEGORY_GONE)
    return category.id


async def _cat_panel_prompt(ctx: Ctx) -> str:
    panels = await _active_panels(ctx.session)
    return t.CAT_ASK_PANEL + ("" if panels else t.CAT_ASK_PANEL_NONE)


async def _plan_panel_prompt(ctx: Ctx) -> str:
    category = await _vpn_category(ctx.session, ctx.data.get("category_id"))
    name = await _panel_name(ctx.session, category.panel_id if category else None)
    return t.PLAN_ASK_PANEL.format(category_panel=name)


# ---- settings (custom plan / test account) ----


async def _get(ctx: Ctx, key: str) -> int:
    return int(await ctx.app.settings.get(key) or 0)


def _unit_price(key: str, other: str) -> Parser:
    async def parse(text: str, ctx: Ctx) -> int:
        value = _int_in(text, 0, 100_000_000, t.ERR_UNIT_PRICE)
        if value == 0 and await _get(ctx, other) == 0:
            raise Invalid(t.ERR_BOTH_ZERO)
        return value

    return parse


def _range_bound(low: int, high: int, error: str, *, pair: str, is_min: bool) -> Parser:
    async def parse(text: str, ctx: Ctx) -> int:
        value = _int_in(text, low, high, error)
        other = await _get(ctx, pair)
        if is_min and value >= other:
            raise Invalid(t.ERR_MIN_LT_MAX.format(max=f"{other:,}"))
        if not is_min and value <= other:
            raise Invalid(t.ERR_MAX_GT_MIN.format(min=f"{other:,}"))
        return value

    return parse


CATEGORY_FIELDS: tuple[Field, ...] = (
    Field("title", t.CAT_LABELS["title"], t.CAT_ASK_TITLE, _show_text, parse=_parse_cat_title),
    Field("icon", t.CAT_LABELS["icon"], t.CAT_ASK_ICON, _show_text, parse=_parse_icon, skip=True, skip_value=None),
    Field(
        "description", t.CAT_LABELS["description"], t.CAT_ASK_DESC, _show_desc, parse=_parse_desc, skip=True, skip_value=""
    ),
    Field(
        "panel_id", t.CAT_LABELS["panel_id"], _cat_panel_prompt, _show_cat_panel, choices=_cat_panel_choices, convert=_to_panel
    ),
    Field("test_enabled", t.CAT_LABELS["test_enabled"], t.CAT_ASK_TEST, _show_bool, choices=_yes_no_choices, convert=_to_bool),
    Field("is_featured", t.CAT_LABELS["is_featured"], t.CAT_ASK_FEATURED, _show_bool, choices=_yes_no_choices, convert=_to_bool),
)

PLAN_FIELDS: tuple[Field, ...] = (
    Field("title", t.PLAN_LABELS["title"], t.PLAN_ASK_TITLE, _show_text, parse=_parse_plan_title),
    Field("data_gb", t.PLAN_LABELS["data_gb"], t.PLAN_ASK_GB, _show_gb, parse=_int_parser(1, 100_000, t.ERR_GB), unlimited=True),
    Field("days", t.PLAN_LABELS["days"], t.PLAN_ASK_DAYS, _show_days, parse=_int_parser(1, 3650, t.ERR_DAYS), unlimited=True),
    Field(
        "user_limit", t.PLAN_LABELS["user_limit"], t.PLAN_ASK_USERS, _show_users, parse=_int_parser(1, 1000, t.ERR_USERS), unlimited=True
    ),
    Field("price", t.PLAN_LABELS["price"], t.PLAN_ASK_PRICE, _show_price, parse=_parse_price),
    Field(
        "panel_id", t.PLAN_LABELS["panel_id"], _plan_panel_prompt, _show_plan_panel, choices=_plan_panel_choices, convert=_to_panel
    ),
    Field(
        "description", t.PLAN_LABELS["description"], t.PLAN_ASK_DESC, _show_desc, parse=_parse_desc, skip=True, skip_value=""
    ),
    Field(
        "stock",
        t.PLAN_LABELS["stock"],
        t.PLAN_ASK_STOCK,
        _show_stock,
        parse=_int_parser(0, 1_000_000, t.ERR_STOCK),
        unlimited=True,
        unlimited_value=None,
    ),
)
PLAN_CATEGORY_FIELD = Field(
    "category_id", t.PLAN_LABELS["category_id"], t.CHOOSE_CATEGORY, _show_category, choices=_category_choices, convert=_to_category
)

SETTING_FIELDS: dict[str, Field] = {
    K.VPN_PRICE_PER_GB: Field(
        K.VPN_PRICE_PER_GB, t.SETTING_LABELS[K.VPN_PRICE_PER_GB], t.ASK_PRICE_PER_GB, _show_money,
        parse=_unit_price(K.VPN_PRICE_PER_GB, K.VPN_PRICE_PER_DAY),
    ),
    K.VPN_PRICE_PER_DAY: Field(
        K.VPN_PRICE_PER_DAY, t.SETTING_LABELS[K.VPN_PRICE_PER_DAY], t.ASK_PRICE_PER_DAY, _show_money,
        parse=_unit_price(K.VPN_PRICE_PER_DAY, K.VPN_PRICE_PER_GB),
    ),
    K.VPN_CUSTOM_MIN_GB: Field(
        K.VPN_CUSTOM_MIN_GB, t.SETTING_LABELS[K.VPN_CUSTOM_MIN_GB], t.ASK_MIN_GB, _show_setting_gb,
        parse=_range_bound(1, 100_000, t.ERR_RANGE_GB, pair=K.VPN_CUSTOM_MAX_GB, is_min=True),
    ),
    K.VPN_CUSTOM_MAX_GB: Field(
        K.VPN_CUSTOM_MAX_GB, t.SETTING_LABELS[K.VPN_CUSTOM_MAX_GB], t.ASK_MAX_GB, _show_setting_gb,
        parse=_range_bound(1, 100_000, t.ERR_RANGE_GB, pair=K.VPN_CUSTOM_MIN_GB, is_min=False),
    ),
    K.VPN_CUSTOM_MIN_DAYS: Field(
        K.VPN_CUSTOM_MIN_DAYS, t.SETTING_LABELS[K.VPN_CUSTOM_MIN_DAYS], t.ASK_MIN_DAYS, _show_setting_days,
        parse=_range_bound(1, 3650, t.ERR_RANGE_DAYS, pair=K.VPN_CUSTOM_MAX_DAYS, is_min=True),
    ),
    K.VPN_CUSTOM_MAX_DAYS: Field(
        K.VPN_CUSTOM_MAX_DAYS, t.SETTING_LABELS[K.VPN_CUSTOM_MAX_DAYS], t.ASK_MAX_DAYS, _show_setting_days,
        parse=_range_bound(1, 3650, t.ERR_RANGE_DAYS, pair=K.VPN_CUSTOM_MIN_DAYS, is_min=False),
    ),
    K.VPN_CUSTOM_PANEL_ID: Field(
        K.VPN_CUSTOM_PANEL_ID, t.SETTING_LABELS[K.VPN_CUSTOM_PANEL_ID], t.ASK_CUSTOM_PANEL, _show_cat_panel,
        choices=_setting_panel_choices, convert=_to_panel,
    ),
    K.TEST_DATA_GB: Field(
        K.TEST_DATA_GB, t.SETTING_LABELS[K.TEST_DATA_GB], t.ASK_TEST_GB, _show_setting_gb,
        parse=_parse_test_gb,
    ),
    K.TEST_DAYS: Field(
        K.TEST_DAYS, t.SETTING_LABELS[K.TEST_DAYS], t.ASK_TEST_DAYS, _show_setting_days,
        parse=_parse_test_days,
    ),
}

EDIT_FIELDS: dict[str, dict[str, Field]] = {
    "cat": {f.key: f for f in CATEGORY_FIELDS if f.key in ("title", "icon", "description", "panel_id")},
    "plan": {f.key: f for f in (*PLAN_FIELDS, PLAN_CATEGORY_FIELD)},
    "set": SETTING_FIELDS,
}


async def _prompt(field: Field, ctx: Ctx) -> str:
    return field.prompt if isinstance(field.prompt, str) else await field.prompt(ctx)


async def _button_value(field: Field, callback_data: AvFormCB, ctx: Ctx, *, editing: bool) -> Any:
    action = callback_data.action
    if action == ("clear" if editing else "skip") and field.skip:
        return field.skip_value
    if action == "unl" and field.unlimited:
        return field.unlimited_value
    if action == "pick" and field.choices is not None and field.convert is not None:
        if callback_data.arg in {value for _, value in await field.choices(ctx)}:
            return await field.convert(callback_data.arg, ctx)
    raise Invalid(t.USE_BUTTONS)


# ================================================================= forms (add category / add plan)


@dataclass(frozen=True)
class FormDef:
    name: str
    group: type[StatesGroup]
    fields: tuple[Field, ...]
    summary: str
    save_label: str

    def state_of(self, index: int) -> State:
        return getattr(self.group, self.fields[index].key)


CATEGORY_FORM = FormDef("cat", CategoryForm, CATEGORY_FIELDS, t.CAT_SUMMARY, t.BTN_CAT_SAVE)
PLAN_FORM = FormDef("plan", PlanForm, PLAN_FIELDS, t.PLAN_SUMMARY, t.BTN_PLAN_SAVE)
FORMS = {f.name: f for f in (CATEGORY_FORM, PLAN_FORM)}
STEP_INDEX: dict[str, tuple[FormDef, int]] = {
    form.state_of(i).state: (form, i) for form in FORMS.values() for i in range(len(form.fields))
}
FORM_STEP_STATES = [form.state_of(i) for form in FORMS.values() for i in range(len(form.fields))]


def _form_cancel(data: dict[str, Any]) -> CallbackData:
    if data.get("form") == "plan":
        return AvPlanCB(action="list", id=int(data.get("category_id") or 0))
    return AvCatCB(action="list")


async def _form_title(ctx: Ctx) -> str:
    if ctx.data.get("form") == "plan":
        category = await _vpn_category(ctx.session, ctx.data.get("category_id"))
        return t.ADD_PLAN_TITLE.format(category=esc(category.title) if category else t.NONE)
    return t.ADD_CAT_TITLE


async def _ask_form(
    event: Message | CallbackQuery,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    form: FormDef,
    index: int,
    *,
    error: str | None = None,
) -> None:
    await state.set_state(form.state_of(index))
    field = form.fields[index]
    ctx = Ctx(app, session, await state.get_data())
    header = f"{await _form_title(ctx)}\n{t.STEP.format(step=index + 1, total=len(form.fields))}"
    text = "\n\n".join(part for part in (header, error, await _prompt(field, ctx)) if part)
    choices = await field.choices(ctx) if field.choices else None
    markup = form_step(_form_cancel(ctx.data), choices=choices, skip=field.skip, unlimited=field.unlimited)
    await render(event, app, text, markup)


async def _store_and_next(
    event: Message | CallbackQuery, app: App, session: AsyncSession, state: FSMContext, form: FormDef, index: int, value: Any
) -> None:
    data = await state.get_data()
    values = dict(data.get("values") or {})
    values[form.fields[index].key] = value
    await state.update_data(values=values)
    if data.get("to_summary") or index + 1 >= len(form.fields):
        await _show_summary(event, app, session, state, form)
    else:
        await _ask_form(event, app, session, state, form, index + 1)


async def _summary_lines(form: FormDef, ctx: Ctx) -> list[str]:
    values = ctx.data.get("values") or {}
    lines = []
    if form.name == "plan":
        lines.append(f"📂 {t.PLAN_LABELS['category_id']}: {await _show_category(ctx.data.get('category_id'), ctx)}")
    for field in form.fields:
        lines.append(f"▫️ {field.label}: {await field.show(values.get(field.key, field.skip_value), ctx)}")
    return lines


async def _show_summary(
    event: Message | CallbackQuery, app: App, session: AsyncSession, state: FSMContext, form: FormDef, *, error: str | None = None
) -> None:
    await state.set_state(getattr(form.group, "confirm"))
    ctx = Ctx(app, session, await state.get_data())
    text = form.summary.format(lines="\n".join(await _summary_lines(form, ctx)))
    values = ctx.data.get("values") or {}
    if form.name == "cat" and values.get("test_enabled") and not values.get("panel_id"):
        text += t.CAT_WARN_TEST_NO_PANEL
    if error:
        text = f"{error}\n\n{text}"
    await render(event, app, text, form_confirm(form.save_label, _form_cancel(ctx.data)))


@router.message(StateFilter(*FORM_STEP_STATES), NOT_COMMAND)
async def msg_form_step(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    form, index = STEP_INDEX[str(await state.get_state())]
    field = form.fields[index]
    if field.parse is None:
        await _ask_form(message, app, session, state, form, index, error=t.USE_BUTTONS)
        return
    if message.text is None:
        await _ask_form(message, app, session, state, form, index, error=common.SEND_TEXT)
        return
    try:
        value = await field.parse(message.text, Ctx(app, session, await state.get_data()))
    except Invalid as exc:
        await _ask_form(message, app, session, state, form, index, error=str(exc))
        return
    await _store_and_next(message, app, session, state, form, index, value)


@router.callback_query(AvFormCB.filter(F.action.in_({"pick", "skip", "unl"})), StateFilter(*FORM_STEP_STATES))
async def cb_form_step(
    call: CallbackQuery, callback_data: AvFormCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    form, index = STEP_INDEX[str(await state.get_state())]
    try:
        value = await _button_value(form.fields[index], callback_data, Ctx(app, session, await state.get_data()), editing=False)
    except Invalid as exc:
        await _ask_form(call, app, session, state, form, index, error=str(exc))
        return
    await _store_and_next(call, app, session, state, form, index, value)


@router.message(StateFilter(CategoryForm.confirm, PlanForm.confirm), NOT_COMMAND)
async def msg_form_confirm(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    await _show_summary(message, app, session, state, FORMS[data.get("form", "cat")], error=t.USE_BUTTONS)


async def _check_panel(session: AsyncSession, panel_id: int | None) -> int | None:
    if panel_id is None:
        return None
    if await session.get(Panel, int(panel_id)) is None:
        raise Invalid(t.ERR_PANEL_GONE, "panel_id")
    return int(panel_id)


async def _save_category(ctx: Ctx) -> Category:
    values = ctx.data.get("values") or {}
    title = await _parse_cat_title(values.get("title", ""), ctx)  # re-check: another admin may have added it
    panel_id = await _check_panel(ctx.session, values.get("panel_id"))
    last = (
        await ctx.session.execute(select(func.max(Category.sort_order)).where(Category.kind == VPN))
    ).scalar_one()
    category = Category(
        kind=VPN,
        title=title,
        icon=values.get("icon"),
        description=values.get("description") or "",
        panel_id=panel_id,
        test_enabled=bool(values.get("test_enabled")),
        is_featured=bool(values.get("is_featured")),
        sort_order=(last if last is not None else -1) + 1,
        is_active=True,
    )
    ctx.session.add(category)
    await ctx.session.flush()
    return category


async def _save_plan(ctx: Ctx) -> Product:
    values = ctx.data.get("values") or {}
    category = await _vpn_category(ctx.session, ctx.data.get("category_id"))
    if category is None:
        raise Invalid(t.ERR_CATEGORY_GONE)
    title = await _parse_plan_title(values.get("title", ""), ctx)
    panel_id = await _check_panel(ctx.session, values.get("panel_id"))
    last = (
        await ctx.session.execute(
            select(func.max(Product.sort_order)).where(Product.kind == VPN, Product.category_id == category.id)
        )
    ).scalar_one()
    product = Product(
        kind=VPN,
        category_id=category.id,
        title=title,
        description=values.get("description") or "",
        price=values["price"],  # int Toman or "$12.5" (dollar price, see app.db.pricing)
        data_gb=int(values.get("data_gb") or 0),
        days=int(values.get("days") or 0),
        user_limit=int(values.get("user_limit") or 0),
        panel_id=panel_id,
        stock=values.get("stock"),
        sort_order=(last if last is not None else -1) + 1,
        is_active=True,
    )
    ctx.session.add(product)
    await ctx.session.flush()
    return product


@router.callback_query(AvFormCB.filter(F.action == "save"), StateFilter(CategoryForm.confirm, PlanForm.confirm))
async def cb_form_save(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    form = FORMS[data.get("form", "cat")]
    if not await _once(app, f"{form.name}:{data.get('nonce')}"):
        await _toast(call, t.FORM_EXPIRED)
        return
    ctx = Ctx(app, session, data)
    try:
        saved = await (_save_category(ctx) if form.name == "cat" else _save_plan(ctx))
    except Invalid as exc:
        await state.update_data(nonce=secrets.token_hex(8))
        if exc.field and any(f.key == exc.field for f in form.fields):
            await state.update_data(to_summary=True)
            index = next(i for i, f in enumerate(form.fields) if f.key == exc.field)
            await _ask_form(call, app, session, state, form, index, error=str(exc))
        elif form.name == "plan" and str(exc) == t.ERR_CATEGORY_GONE:
            await state.clear()
            await _toast(call, str(exc), alert=True)
            await show_plan_categories(call, app, session)
        else:
            await _show_summary(call, app, session, state, form, error=str(exc))
        return
    await session.commit()
    await state.clear()
    if isinstance(saved, Category):
        await _toast(call, t.CAT_SAVED.format(title=saved.title))
        await show_category(call, app, session, saved)
    else:
        await _toast(call, t.PLAN_SAVED.format(title=saved.title))
        await show_plan(call, app, session, saved)


# ================================================================= single-field edits


def _edit_back(data: dict[str, Any]) -> CallbackData:
    kind = data.get("edit")
    if kind == "cat":
        return AvCatCB(action="view", id=int(data.get("id") or 0))
    if kind == "plan":
        return AvPlanCB(action="view", id=int(data.get("id") or 0))
    return AvVpnCB(action="test" if data.get("field") in TEST_KEYS else "custom")


async def _edit_entity(session: AsyncSession, data: dict[str, Any], *, lock: bool = False) -> Any:
    kind = data.get("edit")
    if kind == "cat":
        return await _vpn_category(session, data.get("id"), lock=lock)
    if kind == "plan":
        return await _vpn_plan(session, data.get("id"), lock=lock)
    return True  # settings always exist


async def _current_value(app: App, entity: Any, data: dict[str, Any]) -> Any:
    if data.get("edit") == "set":
        return await app.settings.get(str(data.get("field")))
    return getattr(entity, str(data.get("field")))


def _subject(entity: Any, data: dict[str, Any]) -> str:
    kind = data.get("edit")
    if kind == "cat":
        return t.CAT_SUBJECT.format(title=esc(entity.title))
    if kind == "plan":
        return t.PLAN_SUBJECT.format(title=esc(entity.title))
    return t.SETTING_SUBJECT["test" if data.get("field") in TEST_KEYS else "custom"]


async def start_edit(
    call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, kind: str, entity: Any, key: str
) -> None:
    await state.clear()
    data: dict[str, Any] = {"edit": kind, "field": key, "nonce": secrets.token_hex(8)}
    if kind in ("cat", "plan"):
        data["id"] = entity.id
    if kind == "plan":
        data["category_id"] = entity.category_id
    await state.set_state(FieldEdit.value)
    await state.set_data(data)
    await _ask_edit(call, app, session, state, entity)


async def _ask_edit(
    event: Message | CallbackQuery, app: App, session: AsyncSession, state: FSMContext, entity: Any, *, error: str | None = None
) -> None:
    data = await state.get_data()
    field = EDIT_FIELDS[data["edit"]][data["field"]]
    ctx = Ctx(app, session, data)
    current = await field.show(await _current_value(app, entity, data), ctx)
    text = t.FIELD_EDIT_ASK.format(
        label=field.label,
        subject="\n" + _subject(entity, data),
        current=t.CURRENT_VALUE.format(value=current),
        question=await _prompt(field, ctx),
    )
    if error:
        text = f"{error}\n\n{text}"
    choices = await field.choices(ctx) if field.choices else None
    markup = form_step(_edit_back(data), choices=choices, unlimited=field.unlimited, clear=field.skip)
    await render(event, app, text, markup)


async def _edit_context(
    event: Message | CallbackQuery, app: App, session: AsyncSession, state: FSMContext
) -> tuple[Any, Field | None, dict[str, Any]]:
    data = await state.get_data()
    field = EDIT_FIELDS.get(str(data.get("edit")), {}).get(str(data.get("field")))
    entity = await _edit_entity(session, data) if field else None
    if field is None or entity is None:
        await state.clear()
        if isinstance(event, CallbackQuery):
            await _toast(event, t.NOT_FOUND_ANYMORE, alert=True)
        await show_vpn_home(event, app, session)
        return None, None, data
    return entity, field, data


async def _show_edit_confirm(
    event: Message | CallbackQuery, app: App, session: AsyncSession, state: FSMContext, entity: Any, field: Field, value: Any
) -> None:
    await state.update_data(new=value)
    await state.set_state(FieldEdit.confirm)
    data = await state.get_data()
    ctx = Ctx(app, session, data)
    text = t.EDIT_CONFIRM.format(
        label=field.label,
        subject=_subject(entity, data) + "\n",
        old=await field.show(await _current_value(app, entity, data), ctx),
        new=await field.show(value, ctx),
    )
    await render(event, app, text, form_confirm(t.BTN_SAVE, _edit_back(data)))


@router.message(StateFilter(FieldEdit.value), NOT_COMMAND)
async def msg_edit_value(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    entity, field, data = await _edit_context(message, app, session, state)
    if field is None:
        return
    if field.parse is None or message.text is None:
        await _ask_edit(message, app, session, state, entity, error=t.USE_BUTTONS if field.parse is None else common.SEND_TEXT)
        return
    try:
        value = await field.parse(message.text, Ctx(app, session, data))
    except Invalid as exc:
        await _ask_edit(message, app, session, state, entity, error=str(exc))
        return
    await _show_edit_confirm(message, app, session, state, entity, field, value)


@router.callback_query(AvFormCB.filter(F.action.in_({"pick", "clear", "unl"})), StateFilter(FieldEdit.value))
async def cb_edit_value(
    call: CallbackQuery, callback_data: AvFormCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    entity, field, data = await _edit_context(call, app, session, state)
    if field is None:
        return
    try:
        value = await _button_value(field, callback_data, Ctx(app, session, data), editing=True)
    except Invalid as exc:
        await _ask_edit(call, app, session, state, entity, error=str(exc))
        return
    await _show_edit_confirm(call, app, session, state, entity, field, value)


@router.message(StateFilter(FieldEdit.confirm), NOT_COMMAND)
async def msg_edit_confirm(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    entity, field, data = await _edit_context(message, app, session, state)
    if field is None:
        return
    await _show_edit_confirm(message, app, session, state, entity, field, data.get("new"))


@router.callback_query(AvFormCB.filter(F.action == "save"), StateFilter(FieldEdit.confirm))
async def cb_edit_save(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    if not await _once(app, f"edit:{data.get('nonce')}"):
        await _toast(call, t.FORM_EXPIRED)
        return
    field = EDIT_FIELDS.get(str(data.get("edit")), {}).get(str(data.get("field")))
    entity = await _edit_entity(session, data, lock=True) if field else None
    if field is None or entity is None:
        await state.clear()
        await _toast(call, t.NOT_FOUND_ANYMORE, alert=True)
        await show_vpn_home(call, app, session)
        return
    value = data.get("new")
    ctx = Ctx(app, session, data)
    try:  # re-validate against the current state of the database
        if field.key == "title" and data["edit"] == "cat":
            value = await _parse_cat_title(str(value), ctx)
        elif field.key == "title" and data["edit"] == "plan":
            value = await _parse_plan_title(str(value), ctx)
        elif field.key in ("panel_id", K.VPN_CUSTOM_PANEL_ID):
            value = await _check_panel(session, value)
        elif field.key == "category_id":
            value = await _to_category(str(value), ctx)
        elif data["edit"] == "set" and field.parse is not None and field.choices is None:
            value = await field.parse(str(value), ctx)
    except Invalid as exc:
        await state.update_data(nonce=secrets.token_hex(8))
        await state.set_state(FieldEdit.value)
        await _ask_edit(call, app, session, state, entity, error=str(exc))
        return
    await state.clear()
    if data["edit"] == "set":
        await app.settings.set(field.key, value)
        await _toast(call, t.SAVED)
        if field.key in TEST_KEYS:
            await show_test(call, app, session)
        else:
            await show_custom(call, app, session)
        return
    setattr(entity, field.key, value)
    if data["edit"] == "plan" and field.key == "category_id":
        last = (
            await session.execute(
                select(func.max(Product.sort_order)).where(Product.kind == VPN, Product.category_id == value, Product.id != entity.id)
            )
        ).scalar_one()
        entity.sort_order = (last if last is not None else -1) + 1
    await session.flush()
    await _toast(call, t.SAVED)
    if data["edit"] == "cat":
        await show_category(call, app, session, entity)
    else:
        await show_plan(call, app, session, entity)


# ================================================================= VPN home


async def show_vpn_home(event: Message | CallbackQuery, app: App, session: AsyncSession) -> None:
    cats_total, cats_active = (
        await session.execute(
            select(func.count(), func.count().filter(Category.is_active.is_(True))).where(Category.kind == VPN)
        )
    ).one()
    plans_total, plans_active = (
        await session.execute(
            select(func.count(), func.count().filter(Product.is_active.is_(True))).where(Product.kind == VPN)
        )
    ).one()
    custom, test = await app.settings.get(K.VPN_CUSTOM_ENABLED), await app.settings.get(K.TEST_ENABLED)
    text = t.VPN_HOME.format(
        categories=cats_total,
        active_categories=cats_active,
        plans=plans_total,
        active_plans=plans_active,
        custom=t.ON if custom else t.OFF,
        test=t.ON if test else t.OFF,
    )
    kb = (
        Kb()
        .row(blue(t.BTN_CATEGORIES, AvCatCB(action="list")), blue(t.BTN_PLANS, AvPlanCB(action="cats")))
        .row(blue("🎯 محصولات سهمیه‌بندی", AvPlanCB(action="quota_list")))
        .row(blue(t.BTN_CUSTOM, AvVpnCB(action="custom")), blue(t.BTN_TEST_ACCOUNT, AvVpnCB(action="test")))
        .row(admin_home())
    )
    await render(event, app, text, kb.markup())


@router.callback_query(AdminCB.filter(F.section == "vpn"))
@router.callback_query(AvVpnCB.filter(F.action == "home"))
async def cb_vpn_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _leave_form(call, state)
    await show_vpn_home(call, app, session)


# ================================================================= categories


async def show_categories(event: Message | CallbackQuery, app: App, session: AsyncSession) -> None:
    categories = await _categories(session)
    kb = Kb()
    for category in categories:
        suffix = (category.icon or "📂") if category.is_active else "⛔️"
        kb.row(blue(label_with(category.title, suffix), AvCatCB(action="view", id=category.id)))
    kb.row(green(t.BTN_CAT_ADD, AvCatCB(action="add")))
    kb.back(AvVpnCB(action="home"))
    await render(event, app, t.CATS_LIST if categories else t.CATS_EMPTY, kb.markup())


NOVA_TEST_MODE_ORDER = ("xray", "openvpn", "wireguard")


def _effective_test_modes(stored: list[str] | None) -> set[str]:
    """Effective set of protocols a Nova test account may use. An empty/unset stored value
    means "all protocols" (backward-compatible)."""
    valid = {m for m in (stored or []) if m in NOVA_TEST_MODE_ORDER}
    return valid or set(NOVA_TEST_MODE_ORDER)


async def show_category(event: Message | CallbackQuery, app: App, session: AsyncSession, category: Category) -> None:
    categories = await _categories(session)
    position = next((i for i, c in enumerate(categories) if c.id == category.id), 0) + 1
    plans, active_plans = (
        await session.execute(
            select(func.count(), func.count().filter(Product.is_active.is_(True))).where(
                Product.category_id == category.id
            )
        )
    ).one()
    text = t.CAT_DETAIL.format(
        title=esc(category.title),
        icon=category.icon or t.NONE,
        description=esc(fit(category.description, 300)) if category.description else t.NONE,
        panel=await _panel_name(session, category.panel_id),
        test=t.ON if category.test_enabled else t.OFF,
        featured=_yes_no(category.is_featured),
        status=t.ON if category.is_active else t.OFF,
        plans=plans,
        active_plans=active_plans,
        position=position,
        count=len(categories),
    )
    cid = category.id
    kb = (
        Kb()
        .row(blue(t.BTN_CAT_PLANS, AvPlanCB(action="list", id=cid)))
        .row(blue(t.BTN_EDIT_TITLE, AvCatCB(action="edit", id=cid, arg="title")), blue(t.BTN_EDIT_ICON, AvCatCB(action="edit", id=cid, arg="icon")))
        .row(
            blue(t.BTN_EDIT_DESC, AvCatCB(action="edit", id=cid, arg="description")),
            blue(t.BTN_EDIT_PANEL, AvCatCB(action="edit", id=cid, arg="panel_id")),
        )
        .row(
            blue(t.BTN_CAT_TEST_ON if category.test_enabled else t.BTN_CAT_TEST_OFF, AvCatCB(action="toggle", id=cid, arg="test")),
            blue(
                t.BTN_CAT_FEATURED_ON if category.is_featured else t.BTN_CAT_FEATURED_OFF,
                AvCatCB(action="toggle", id=cid, arg="featured"),
            ),
        )
    )
    # On Nova, a test-enabled category can offer several protocols; let the admin pick which ones.
    panel_obj = await session.get(Panel, category.panel_id) if category.panel_id else None
    if category.test_enabled and panel_obj is not None and panel_obj.type == "nova":
        effective = _effective_test_modes(category.test_modes)
        for value in NOVA_TEST_MODE_ORDER:
            name = t.TMODE_LABELS[value]
            on = value in effective
            label = (t.BTN_TMODE_ON if on else t.BTN_TMODE_OFF).format(name=name)
            kb.row(blue(label, AvCatCB(action="test_mode", id=cid, arg=value)))
    kb = (
        kb
        .row(
            blue(t.BTN_MOVE_UP, AvCatCB(action="move", id=cid, arg="up")) if position > 1 else None,
            blue(t.BTN_MOVE_DOWN, AvCatCB(action="move", id=cid, arg="down")) if position < len(categories) else None,
        )
        .row(toggle_button(category.is_active, AvCatCB(action="toggle", id=cid, arg="active")), red(t.BTN_DELETE, AvCatCB(action="delete", id=cid)))
        .back(AvCatCB(action="list"))
    )
    await render(event, app, text, kb.markup())


@router.callback_query(AvCatCB.filter(F.action == "list"))
async def cb_categories(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _leave_form(call, state)
    await show_categories(call, app, session)


async def _category_or_list(call: CallbackQuery, app: App, session: AsyncSession, category_id: int, *, lock: bool = False) -> Category | None:
    category = await _vpn_category(session, category_id, lock=lock)
    if category is None:
        await _toast(call, common.NOT_FOUND, alert=True)
        await show_categories(call, app, session)
    return category


@router.callback_query(AvCatCB.filter(F.action == "view"))
async def cb_category(call: CallbackQuery, callback_data: AvCatCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _leave_form(call, state)
    category = await _category_or_list(call, app, session, callback_data.id)
    if category is not None:
        await show_category(call, app, session, category)


@router.callback_query(AvCatCB.filter(F.action == "add"))
async def cb_category_add(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await state.set_data({"form": "cat", "nonce": secrets.token_hex(8), "values": {}})
    await _ask_form(call, app, session, state, CATEGORY_FORM, 0)


@router.callback_query(AvCatCB.filter(F.action == "edit"))
async def cb_category_edit(call: CallbackQuery, callback_data: AvCatCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    category = await _category_or_list(call, app, session, callback_data.id)
    if category is None:
        return
    if callback_data.arg not in EDIT_FIELDS["cat"]:
        await _toast(call, common.NOT_FOUND)
        await show_category(call, app, session, category)
        return
    await start_edit(call, app, session, state, "cat", category, callback_data.arg)


TOGGLES = {"test": "test_enabled", "featured": "is_featured", "active": "is_active"}


@router.callback_query(AvCatCB.filter(F.action == "toggle"))
async def cb_category_toggle(call: CallbackQuery, callback_data: AvCatCB, app: App, session: AsyncSession) -> None:
    category = await _category_or_list(call, app, session, callback_data.id, lock=True)
    if category is None:
        return
    attribute = TOGGLES.get(callback_data.arg)
    if attribute is None:
        await _toast(call, common.NOT_FOUND)
    else:
        setattr(category, attribute, not getattr(category, attribute))
        await session.flush()
        await _toast(call, t.SAVED)
    await show_category(call, app, session, category)


@router.callback_query(AvCatCB.filter(F.action == "test_mode"))
async def cb_category_test_mode(call: CallbackQuery, callback_data: AvCatCB, app: App, session: AsyncSession) -> None:
    """Toggle a single Nova protocol in/out of the test-account allow-list for this category."""
    category = await _category_or_list(call, app, session, callback_data.id, lock=True)
    if category is None:
        return
    value = callback_data.arg
    if value not in NOVA_TEST_MODE_ORDER:
        await _toast(call, common.NOT_FOUND)
        await show_category(call, app, session, category)
        return
    effective = _effective_test_modes(category.test_modes)
    if value in effective:
        if len(effective) <= 1:
            await _toast(call, t.TMODE_MIN_ONE, alert=True)
            await show_category(call, app, session, category)
            return
        effective.discard(value)
    else:
        effective.add(value)
    # Canonical storage: an empty list means "all protocols allowed".
    category.test_modes = (
        [] if effective == set(NOVA_TEST_MODE_ORDER) else [m for m in NOVA_TEST_MODE_ORDER if m in effective]
    )
    await session.flush()
    await _toast(call, t.SAVED)
    await show_category(call, app, session, category)


@router.callback_query(AvCatCB.filter(F.action == "move"))
async def cb_category_move(call: CallbackQuery, callback_data: AvCatCB, app: App, session: AsyncSession) -> None:
    categories = await _categories(session, lock=True)
    category = next((c for c in categories if c.id == callback_data.id), None)
    if category is None:
        await _toast(call, common.NOT_FOUND, alert=True)
        await show_categories(call, app, session)
        return
    moved = _move(categories, category.id, callback_data.arg)
    await session.flush()
    await _toast(call, t.MOVED if moved else t.MOVE_EDGE)
    await show_category(call, app, session, category)


async def _product_count(session: AsyncSession, category_id: int) -> int:
    return int(
        (
            await session.execute(select(func.count()).select_from(Product).where(Product.category_id == category_id))
        ).scalar_one()
    )


@router.callback_query(AvCatCB.filter(F.action == "delete"))
async def cb_category_delete(call: CallbackQuery, callback_data: AvCatCB, app: App, session: AsyncSession) -> None:
    category = await _category_or_list(call, app, session, callback_data.id)
    if category is None:
        return
    count = await _product_count(session, category.id)
    if count:
        kb = (
            Kb()
            .row(blue(t.BTN_CAT_PLANS, AvPlanCB(action="list", id=category.id)))
            .back(AvCatCB(action="view", id=category.id))
        )
        await render(call, app, t.CAT_DELETE_BLOCKED.format(title=esc(category.title), count=count), kb.markup())
        return
    kb = (
        Kb()
        .row(red(t.BTN_DELETE_CONFIRM, AvCatCB(action="delete_ok", id=category.id)))
        .back(AvCatCB(action="view", id=category.id))
    )
    await render(call, app, t.CAT_DELETE_CONFIRM.format(title=esc(category.title)), kb.markup())


@router.callback_query(AvCatCB.filter(F.action == "delete_ok"))
async def cb_category_delete_ok(call: CallbackQuery, callback_data: AvCatCB, app: App, session: AsyncSession) -> None:
    category = await _category_or_list(call, app, session, callback_data.id, lock=True)
    if category is None:
        return
    if await _product_count(session, category.id):  # a plan was added meanwhile
        await cb_category_delete(call, callback_data, app, session)
        return
    title = category.title
    await session.delete(category)
    await session.flush()
    await _toast(call, t.CAT_DELETED.format(title=title))
    await show_categories(call, app, session)


# ================================================================= plans


async def show_plan_categories(event: Message | CallbackQuery, app: App, session: AsyncSession) -> None:
    categories = await _categories(session)
    if not categories:
        kb = Kb().row(green(t.BTN_CAT_ADD, AvCatCB(action="add"))).back(AvVpnCB(action="home"))
        await render(event, app, t.PLANS_NO_CATS, kb.markup())
        return
    counts = dict(
        (
            await session.execute(
                select(Product.category_id, func.count())
                .where(Product.kind == VPN, Product.category_id.in_([c.id for c in categories]))
                .group_by(Product.category_id)
            )
        ).all()
    )
    kb = Kb()
    for category in categories:
        kb.row(
            blue(
                label_with(f"{category.title} ({counts.get(category.id, 0)})", category.icon or "📂"),
                AvPlanCB(action="list", id=category.id),
            )
        )
    kb.back(AvVpnCB(action="home"))
    await render(event, app, t.PLANS_CATS, kb.markup())


async def show_plans(event: Message | CallbackQuery, app: App, session: AsyncSession, category: Category) -> None:
    plans = await _plans(session, category.id)
    kb = Kb()
    for plan in plans:
        kb.row(
            blue(
                label_with(f"{plan.title} · {plan.price:,}", "✅" if plan.is_active else "⛔️"),
                AvPlanCB(action="view", id=plan.id),
            )
        )
    kb.row(green(t.BTN_PLAN_ADD, AvPlanCB(action="add", id=category.id)))
    kb.back(AvPlanCB(action="cats"))
    if plans:
        text = t.PLANS_LIST.format(category=esc(category.title), count=len(plans))
    else:
        text = t.PLANS_EMPTY.format(category=esc(category.title))
    await render(event, app, text, kb.markup())


async def show_plan(event: Message | CallbackQuery, app: App, session: AsyncSession, plan: Product) -> None:
    category = await _vpn_category(session, plan.category_id)
    ctx = Ctx(app, session, {"category_id": plan.category_id})
    sold = (
        await session.execute(select(func.count()).select_from(Service).where(Service.product_id == plan.id))
    ).scalar_one()
    text = t.PLAN_DETAIL.format(
        title=esc(plan.title),
        category=esc(category.title) if category else t.NONE,
        gb=gb(plan.data_gb),
        days=_days(plan.days),
        users=_users(plan.user_limit),
        price=rates.item_price(plan),
        panel=await _show_plan_panel(plan.panel_id, ctx),
        stock=_stock(plan.stock),
        description=esc(fit(plan.description, 300)) if plan.description else t.NONE,
        status=t.ON if plan.is_active else t.OFF,
        sold=sold,
    )
    pid = plan.id
    siblings = await _plans(session, plan.category_id) if plan.category_id else [plan]
    position = next((i for i, p in enumerate(siblings) if p.id == pid), 0)

    def edit(label: str, key: str):
        return blue(label, AvPlanCB(action="edit", id=pid, arg=key))

    # Nova panels can deliver the same plan as Xray / OpenVPN / WireGuard — so give the admin
    # a dedicated picker that only appears when the plan's panel is Nova.
    panel = await session.get(Panel, plan.panel_id) if plan.panel_id else None
    is_nova = panel is not None and panel.type == "nova"
    from app.services import purchase as _purchase

    max_u = _purchase.product_max_per_user(plan)
    max_u_label = f"🔢 محدودیت خرید: {max_u} بار" if max_u > 0 else "🔢 محدودیت خرید: نامحدود"

    kb = (
        Kb()
        .row(edit(t.BTN_EDIT_TITLE, "title"), edit(t.BTN_EDIT_PRICE, "price"))
        .row(edit(t.BTN_EDIT_GB, "data_gb"), edit(t.BTN_EDIT_DAYS, "days"))
        .row(edit(t.BTN_EDIT_USERS, "user_limit"), edit(t.BTN_EDIT_STOCK, "stock"))
        .row(edit(t.BTN_EDIT_PANEL, "panel_id"), edit(t.BTN_EDIT_DESC, "description"))
        .row(edit(t.BTN_EDIT_CATEGORY, "category_id"), blue(max_u_label, AvPlanCB(action="max_user", id=pid)))
    )
    if is_nova:
        kb.row(blue(t.BTN_NOVA_DELIVERY, AvPlanCB(action="nova", id=pid)))
    kb = (
        kb
        .row(
            blue(t.BTN_MOVE_UP, AvPlanCB(action="move", id=pid, arg="up")) if position > 0 else None,
            blue(t.BTN_MOVE_DOWN, AvPlanCB(action="move", id=pid, arg="down")) if position < len(siblings) - 1 else None,
        )
        .row(toggle_button(plan.is_active, AvPlanCB(action="toggle", id=pid)), red(t.BTN_DELETE, AvPlanCB(action="delete", id=pid)))
    )
    is_quota = bool((plan.specs or {}).get("is_quota"))
    kb.back(
        AvPlanCB(action="quota_list")
        if is_quota
        else (AvPlanCB(action="list", id=plan.category_id) if category else AvPlanCB(action="cats"))
    )
    await render(event, app, text, kb.markup())


class QuotaPlanForm(StatesGroup):
    title = State()
    data_gb = State()
    days = State()
    price = State()
    stock = State()
    max_per_user = State()
    panel_id = State()


async def show_quota_plans(event: Message | CallbackQuery, app: App, session: AsyncSession) -> None:
    from app.services import purchase as _purchase

    plans = await _quota_plans(session)
    kb = Kb()
    for plan in plans:
        st = f"{plan.stock} کل" if plan.stock is not None else "کل:∞"
        mu = _purchase.product_max_per_user(plan)
        mu_txt = f"{mu}/کاربر" if mu > 0 else "کاربر:∞"
        kb.row(
            blue(
                label_with(f"{plan.title} · {plan.price:,} ({st}, {mu_txt})", "✅" if plan.is_active else "⛔️"),
                AvPlanCB(action="view", id=plan.id),
            )
        )
    kb.row(green("➕ افزودن محصول سهمیه‌بندی", AvPlanCB(action="quota_add")))
    kb.back(AvVpnCB(action="home"))
    text = (
        "🎯 <b>محصولات سهمیه‌بندی VPN</b>\n\n"
        f"تعداد: <b>{len(plans)}</b> محصول\n"
        "• از این بخش می‌توانید محصولات با سهمیه محدود (تعداد کل خرید یا سقف خرید هر کاربر) بسازید و حجم، زمان، قیمت و سهمیه هر کدام را ویرایش کنید."
    )
    await render(event, app, text, kb.markup())


@router.callback_query(AvPlanCB.filter(F.action == "quota_list"))
async def cb_quota_list(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _leave_form(call, state)
    await show_quota_plans(call, app, session)


@router.callback_query(AvPlanCB.filter(F.action == "quota_add"))
async def cb_quota_add(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(QuotaPlanForm.title)
    await render(
        call,
        app,
        "🎯 <b>ساخت محصول سهمیه‌بندی جدید (۱/۷)</b>\n\nنام محصول را وارد کنید (مثلاً: پلن ویژه سهمیه‌ای ۵۰ گیگ):",
        Kb().cancel(AvPlanCB(action="quota_list")).markup(),
    )


@router.message(QuotaPlanForm.title, F.text, NOT_COMMAND)
async def msg_quota_title(message: Message, state: FSMContext, app: App) -> None:
    val = _single_line(message.text, 64)
    if not val:
        await render(message, app, "❗️ یک نام معتبر (حداکثر ۶۴ کاراکتر) ارسال کنید.")
        return
    await state.update_data(q_title=val)
    await state.set_state(QuotaPlanForm.data_gb)
    await render(
        message,
        app,
        "🎯 <b>مرحله ۲/۷ — حجم (گیگابایت)</b>\n\nحجم را به گیگابایت بفرستید (مثلاً <code>50</code>، یا <code>0</code> برای نامحدود):",
        Kb().cancel(AvPlanCB(action="quota_list")).markup(),
    )


@router.message(QuotaPlanForm.data_gb, F.text, NOT_COMMAND)
async def msg_quota_gb(message: Message, state: FSMContext, app: App) -> None:
    val = parse_int(message.text)
    if val is None or not 0 <= val <= 100000:
        await render(message, app, "❗️ یک عدد معتبر بین ۰ تا ۱۰۰۰۰۰ وارد کنید.")
        return
    await state.update_data(q_gb=val)
    await state.set_state(QuotaPlanForm.days)
    await render(
        message,
        app,
        "🎯 <b>مرحله ۳/۷ — مدت زمان (روز)</b>\n\nمدت زمان را به روز بفرستید (مثلاً <code>30</code>، یا <code>0</code> برای دائمی):",
        Kb().cancel(AvPlanCB(action="quota_list")).markup(),
    )


@router.message(QuotaPlanForm.days, F.text, NOT_COMMAND)
async def msg_quota_days(message: Message, state: FSMContext, app: App) -> None:
    val = parse_int(message.text)
    if val is None or not 0 <= val <= 3650:
        await render(message, app, "❗️ یک عدد معتبر بین ۰ تا ۳۶۵۰ روز وارد کنید.")
        return
    await state.update_data(q_days=val)
    await state.set_state(QuotaPlanForm.price)
    await render(
        message,
        app,
        "🎯 <b>مرحله ۴/۷ — قیمت (تومان)</b>\n\nقیمت محصول را به تومان وارد کنید (مثلاً <code>99000</code>):",
        Kb().cancel(AvPlanCB(action="quota_list")).markup(),
    )


@router.message(QuotaPlanForm.price, F.text, NOT_COMMAND)
async def msg_quota_price(message: Message, state: FSMContext, app: App) -> None:
    val = parse_int(message.text)
    if val is None or not 0 <= val <= 100_000_000:
        await render(message, app, "❗️ یک قیمت معتبر به تومان وارد کنید.")
        return
    await state.update_data(q_price=val)
    await state.set_state(QuotaPlanForm.stock)
    await render(
        message,
        app,
        "🎯 <b>مرحله ۵/۷ — سهمیه کل (تعداد کل خرید مجاز)</b>\n\n"
        "حداکثر چند بار در کل (بین همه کاربران) قابل خرید باشد؟\n"
        "• مثلاً <code>2</code> = فقط ۲ کاربر/خرید در کل\n"
        "• <code>0</code> = نامحدود",
        Kb().cancel(AvPlanCB(action="quota_list")).markup(),
    )


@router.message(QuotaPlanForm.stock, F.text, NOT_COMMAND)
async def msg_quota_stock(message: Message, state: FSMContext, app: App) -> None:
    val = parse_int(message.text)
    if val is None or not 0 <= val <= 100_000:
        await render(message, app, "❗️ یک عدد معتبر وارد کنید (۰ برای نامحدود).")
        return
    await state.update_data(q_stock=None if val == 0 else val)
    await state.set_state(QuotaPlanForm.max_per_user)
    await render(
        message,
        app,
        "🎯 <b>مرحله ۶/۷ — سهمیه هر کاربر</b>\n\n"
        "هر کاربر حداکثر چند بار بتواند این محصول را بخرد؟\n"
        "• <code>1</code> = هر کاربر فقط ۱ بار\n"
        "• <code>2</code> = هر کاربر حداکثر ۲ بار\n"
        "• <code>0</code> = نامحدود برای هر کاربر",
        Kb().cancel(AvPlanCB(action="quota_list")).markup(),
    )


@router.message(QuotaPlanForm.max_per_user, F.text, NOT_COMMAND)
async def msg_quota_max_user(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    val = parse_int(message.text)
    if val is None or not 0 <= val <= 1000:
        await render(message, app, "❗️ یک عدد معتبر (۰ تا ۱۰۰۰) وارد کنید.")
        return
    await state.update_data(q_max_per_user=val)
    panels = await _active_panels(session)
    if not panels:
        await _finish_quota_plan(message, state, app, session, panel_id=None)
        return
    await state.set_state(QuotaPlanForm.panel_id)
    kb = Kb()
    for p in panels:
        kb.row(blue(_panel_label(p), AvPlanCB(action="quota_panel", id=p.id)))
    kb.row(blue("🔄 پنل پیش‌فرض", AvPlanCB(action="quota_panel", id=0)))
    kb.cancel(AvPlanCB(action="quota_list"))
    await render(message, app, "🎯 <b>مرحله ۷/۷ — انتخاب پنل</b>\n\nپنل ارائه‌دهنده این محصول را انتخاب کنید:", kb.markup())


@router.callback_query(QuotaPlanForm.panel_id, AvPlanCB.filter(F.action == "quota_panel"))
async def cb_quota_panel(call: CallbackQuery, callback_data: AvPlanCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    pid = int(callback_data.id) or None
    await _finish_quota_plan(call, state, app, session, panel_id=pid)


async def _finish_quota_plan(
    event: Message | CallbackQuery,
    state: FSMContext,
    app: App,
    session: AsyncSession,
    *,
    panel_id: int | None,
) -> None:
    data = await state.get_data()
    await state.clear()
    plan = Product(
        kind=VPN,
        category_id=None,
        panel_id=panel_id,
        title=str(data.get("q_title") or "محصول سهمیه‌بندی"),
        price=int(data.get("q_price") or 0),
        data_gb=int(data.get("q_gb") or 0),
        days=int(data.get("q_days") or 0),
        user_limit=1,
        stock=data.get("q_stock"),
        specs={"is_quota": True, "max_per_user": int(data.get("q_max_per_user") or 0)},
        is_active=True,
    )
    session.add(plan)
    await session.flush()
    await show_plan(event, app, session, plan)


class PlanMaxUserForm(StatesGroup):
    limit = State()


@router.callback_query(AvPlanCB.filter(F.action == "max_user"))
async def cb_plan_max_user(call: CallbackQuery, callback_data: AvPlanCB, state: FSMContext, app: App, session: AsyncSession) -> None:
    plan = await session.get(Product, callback_data.id)
    if plan is None:
        await _toast(call, common.NOT_FOUND, alert=True)
        return
    from app.services import purchase as _purchase

    cur = _purchase.product_max_per_user(plan)
    await state.set_state(PlanMaxUserForm.limit)
    await state.update_data(max_user_pid=plan.id)
    await render(
        call,
        app,
        f"🔢 <b>محدودیت خرید هر کاربر برای «{esc(plan.title)}»</b>\n\n"
        f"مقدار فعلی: <b>{'نامحدود' if cur == 0 else f'{cur} بار'}</b>\n\n"
        "عدد دلخواه را بفرستید:\n"
        "• <code>0</code> = نامحدود\n"
        "• <code>1</code> = هر کاربر فقط ۱ بار بتواند بخرد\n"
        "• <code>2</code> یا بیشتر = محدودیت به تعداد دلخواه",
        Kb().cancel(AvPlanCB(action="view", id=plan.id)).markup(),
    )


@router.message(PlanMaxUserForm.limit, F.text)
async def msg_plan_max_user(message: Message, state: FSMContext, app: App, session: AsyncSession) -> None:
    data = await state.get_data()
    pid = int(data.get("max_user_pid") or 0)
    try:
        val = int((message.text or "").strip())
        if val < 0 or val > 1000:
            raise ValueError
    except ValueError:
        await render(message, app, "❗️ یک عدد معتبر (۰ تا ۱۰۰۰) ارسال کنید.")
        return
    await state.clear()
    plan = await session.get(Product, pid)
    if plan is None:
        return
    specs = dict(plan.specs or {})
    specs["max_per_user"] = val
    plan.specs = specs
    await session.flush()
    await show_plan(message, app, session, plan)


@router.callback_query(AvPlanCB.filter(F.action == "cats"))
async def cb_plan_categories(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _leave_form(call, state)
    await show_plan_categories(call, app, session)


@router.callback_query(AvPlanCB.filter(F.action == "list"))
async def cb_plans(call: CallbackQuery, callback_data: AvPlanCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _leave_form(call, state)
    category = await _vpn_category(session, callback_data.id)
    if category is None:
        await _toast(call, common.NOT_FOUND, alert=True)
        await show_plan_categories(call, app, session)
        return
    await show_plans(call, app, session, category)


async def _plan_or_back(call: CallbackQuery, app: App, session: AsyncSession, plan_id: int, *, lock: bool = False) -> Product | None:
    plan = await _vpn_plan(session, plan_id, lock=lock)
    if plan is None:
        await _toast(call, common.NOT_FOUND, alert=True)
        await show_plan_categories(call, app, session)
    return plan


@router.callback_query(AvPlanCB.filter(F.action == "view"))
async def cb_plan(call: CallbackQuery, callback_data: AvPlanCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _leave_form(call, state)
    plan = await _plan_or_back(call, app, session, callback_data.id)
    if plan is not None:
        await show_plan(call, app, session, plan)


@router.callback_query(AvPlanCB.filter(F.action == "add"))
async def cb_plan_add(call: CallbackQuery, callback_data: AvPlanCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    category = await _vpn_category(session, callback_data.id)
    if category is None:
        await _toast(call, common.NOT_FOUND, alert=True)
        await show_plan_categories(call, app, session)
        return
    await state.clear()
    await state.set_data({"form": "plan", "nonce": secrets.token_hex(8), "values": {}, "category_id": category.id})
    await _ask_form(call, app, session, state, PLAN_FORM, 0)


@router.callback_query(AvPlanCB.filter(F.action == "edit"))
async def cb_plan_edit(call: CallbackQuery, callback_data: AvPlanCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    plan = await _plan_or_back(call, app, session, callback_data.id)
    if plan is None:
        return
    if callback_data.arg not in EDIT_FIELDS["plan"]:
        await _toast(call, common.NOT_FOUND)
        await show_plan(call, app, session, plan)
        return
    await start_edit(call, app, session, state, "plan", plan, callback_data.arg)


# =============================================================== Nova delivery mode picker


_NOVA_MODES = [
    ("xray", "📦 V2Ray / Xray (VLESS · VMess · Trojan · Shadowsocks)"),
    ("openvpn", "🔐 OpenVPN"),
    ("wireguard", "🛡 WireGuard"),
]


def _current_nova_delivery(plan: Product) -> str:
    return str((plan.specs or {}).get("nova_delivery") or "xray").lower()


@router.callback_query(AvPlanCB.filter(F.action == "nova"))
async def cb_plan_nova(call: CallbackQuery, callback_data: AvPlanCB, app: App, session: AsyncSession) -> None:
    plan = await _plan_or_back(call, app, session, callback_data.id)
    if plan is None:
        return
    current = _current_nova_delivery(plan)
    kb = Kb()
    for value, label in _NOVA_MODES:
        marker = "🟢" if value == current else "⚪️"
        kb.row(blue(f"{marker} {label}", AvPlanCB(action="novaset", id=plan.id, arg=value)))
    kb.back(AvPlanCB(action="view", id=plan.id))
    await render(call, app, t.NOVA_DELIVERY_PICK.format(title=esc(plan.title)), kb.markup())


@router.callback_query(AvPlanCB.filter(F.action == "novaset"))
async def cb_plan_nova_set(call: CallbackQuery, callback_data: AvPlanCB, app: App, session: AsyncSession) -> None:
    plan = await _plan_or_back(call, app, session, callback_data.id, lock=True)
    if plan is None:
        return
    value = (callback_data.arg or "xray").lower()
    if value not in {mode for mode, _ in _NOVA_MODES}:
        await _toast(call, common.NOT_FOUND)
        await show_plan(call, app, session, plan)
        return
    specs = dict(plan.specs or {})
    if value == "xray":
        specs.pop("nova_delivery", None)
    else:
        specs["nova_delivery"] = value
    plan.specs = specs
    await session.flush()
    await _toast(call, t.SAVED)
    await show_plan(call, app, session, plan)


@router.callback_query(AvPlanCB.filter(F.action == "toggle"))
async def cb_plan_toggle(call: CallbackQuery, callback_data: AvPlanCB, app: App, session: AsyncSession) -> None:
    plan = await _plan_or_back(call, app, session, callback_data.id, lock=True)
    if plan is None:
        return
    plan.is_active = not plan.is_active
    await session.flush()
    await _toast(call, t.SAVED)
    await show_plan(call, app, session, plan)


@router.callback_query(AvPlanCB.filter(F.action == "move"))
async def cb_plan_move(call: CallbackQuery, callback_data: AvPlanCB, app: App, session: AsyncSession) -> None:
    plan = await _plan_or_back(call, app, session, callback_data.id)
    if plan is None:
        return
    moved = False
    if plan.category_id:
        moved = _move(await _plans(session, plan.category_id, lock=True), plan.id, callback_data.arg)
        await session.flush()
    await _toast(call, t.MOVED if moved else t.MOVE_EDGE)
    await show_plan(call, app, session, plan)


async def _sold(session: AsyncSession, product_id: int) -> int:
    return int(
        (await session.execute(select(func.count()).select_from(Service).where(Service.product_id == product_id))).scalar_one()
    )


@router.callback_query(AvPlanCB.filter(F.action == "delete"))
async def cb_plan_delete(call: CallbackQuery, callback_data: AvPlanCB, app: App, session: AsyncSession) -> None:
    plan = await _plan_or_back(call, app, session, callback_data.id)
    if plan is None:
        return
    sold = await _sold(session, plan.id)
    text = t.PLAN_DELETE_CONFIRM.format(
        title=esc(plan.title), sold=t.PLAN_DELETE_SOLD.format(count=sold) if sold else ""
    )
    kb = Kb().row(red(t.BTN_DELETE_CONFIRM, AvPlanCB(action="delete_ok", id=plan.id)))
    if sold and plan.is_active:
        kb.row(red(t.BTN_DISABLE, AvPlanCB(action="toggle", id=plan.id)))
    kb.back(AvPlanCB(action="view", id=plan.id))
    await render(call, app, text, kb.markup())


@router.callback_query(AvPlanCB.filter(F.action == "delete_ok"))
async def cb_plan_delete_ok(call: CallbackQuery, callback_data: AvPlanCB, app: App, session: AsyncSession) -> None:
    plan = await _plan_or_back(call, app, session, callback_data.id, lock=True)
    if plan is None:
        return
    title, category_id = plan.title, plan.category_id
    is_quota = bool((plan.specs or {}).get("is_quota"))
    await session.delete(plan)
    await session.flush()
    await _toast(call, t.PLAN_DELETED.format(title=title))
    if is_quota:
        await show_quota_plans(call, app, session)
        return
    category = await _vpn_category(session, category_id)
    if category is not None:
        await show_plans(call, app, session, category)
    else:
        await show_plan_categories(call, app, session)


# ================================================================= custom plan settings


async def show_custom(event: Message | CallbackQuery, app: App, session: AsyncSession) -> None:
    values = await app.settings.get_many(K.VPN_CUSTOM_ENABLED, *CUSTOM_KEYS)
    per_gb, per_day = int(values[K.VPN_PRICE_PER_GB] or 0), int(values[K.VPN_PRICE_PER_DAY] or 0)
    panel_id = values[K.VPN_CUSTOM_PANEL_ID]
    panel = await session.get(Panel, int(panel_id)) if panel_id else None
    if not panel_id:
        warning = t.CUSTOM_NO_PANEL
    elif panel is None or not panel.is_active:
        warning = t.CUSTOM_PANEL_INACTIVE
    else:
        warning = ""
    text = t.CUSTOM_SCREEN.format(
        status=t.ON if values[K.VPN_CUSTOM_ENABLED] else t.OFF,
        per_gb=money(per_gb),
        per_day=money(per_day),
        min_gb=f"{int(values[K.VPN_CUSTOM_MIN_GB]):,}",
        max_gb=f"{int(values[K.VPN_CUSTOM_MAX_GB]):,}",
        min_days=f"{int(values[K.VPN_CUSTOM_MIN_DAYS]):,}",
        max_days=f"{int(values[K.VPN_CUSTOM_MAX_DAYS]):,}",
        panel=await _panel_name(session, panel_id),
        sample_gb=SAMPLE_GB,
        sample_days=SAMPLE_DAYS,
        sample=money(SAMPLE_GB * per_gb + SAMPLE_DAYS * per_day),
        warning=warning,
    )

    def edit(label: str, key: str):
        return blue(label, AvVpnCB(action="set", arg=key))

    kb = (
        Kb()
        .row(toggle_button(bool(values[K.VPN_CUSTOM_ENABLED]), AvVpnCB(action="custom_toggle")))
        .row(edit(t.BTN_PRICE_GB, K.VPN_PRICE_PER_GB), edit(t.BTN_PRICE_DAY, K.VPN_PRICE_PER_DAY))
        .row(edit(t.BTN_MIN_GB, K.VPN_CUSTOM_MIN_GB), edit(t.BTN_MAX_GB, K.VPN_CUSTOM_MAX_GB))
        .row(edit(t.BTN_MIN_DAYS, K.VPN_CUSTOM_MIN_DAYS), edit(t.BTN_MAX_DAYS, K.VPN_CUSTOM_MAX_DAYS))
        .row(edit(t.BTN_CUSTOM_PANEL, K.VPN_CUSTOM_PANEL_ID))
        .back(AvVpnCB(action="home"))
    )
    await render(event, app, text, kb.markup())


@router.callback_query(AvVpnCB.filter(F.action == "custom"))
async def cb_custom(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _leave_form(call, state)
    await show_custom(call, app, session)


@router.callback_query(AvVpnCB.filter(F.action == "custom_toggle"))
async def cb_custom_toggle(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    enabled = not await app.settings.get(K.VPN_CUSTOM_ENABLED)
    await app.settings.set(K.VPN_CUSTOM_ENABLED, enabled)
    await _toast(call, t.CUSTOM_ENABLED if enabled else t.CUSTOM_DISABLED)
    await show_custom(call, app, session)


@router.callback_query(AvVpnCB.filter(F.action == "set"))
async def cb_setting_edit(call: CallbackQuery, callback_data: AvVpnCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    if callback_data.arg not in SETTING_FIELDS:
        await _toast(call, common.NOT_FOUND)
        await show_vpn_home(call, app, session)
        return
    await start_edit(call, app, session, state, "set", True, callback_data.arg)


# ================================================================= test account settings


async def show_test(event: Message | CallbackQuery, app: App, session: AsyncSession) -> None:
    enabled, data_gb, days = (
        await app.settings.get(K.TEST_ENABLED),
        await app.settings.get(K.TEST_DATA_GB),
        await app.settings.get(K.TEST_DAYS),
    )
    used = (await session.execute(select(func.count()).select_from(User).where(User.test_used.is_(True)))).scalar_one()
    total, active = (
        await session.execute(
            select(func.count(), func.count().filter(Service.status == ServiceStatus.ACTIVE.value))
            .select_from(VpnAccount)
            .join(Service, Service.id == VpnAccount.service_id)
            .where(VpnAccount.is_test.is_(True))
        )
    ).one()
    test_categories = [
        c for c in await _categories(session) if c.test_enabled and c.is_active
    ]
    names = "، ".join(esc(c.title) for c in test_categories[:6]) + ("، …" if len(test_categories) > 6 else "")
    text = t.TEST_SCREEN.format(
        status=t.ON if enabled else t.OFF,
        gb=vpn.fmt_volume(float(data_gb or 0)),
        days=vpn.fmt_duration(float(days or 0)),
        categories=f"{len(test_categories)} ({names})" if test_categories else "0",
        used=f"{used:,}",
        total=f"{total:,}",
        active=f"{active:,}",
        warning="" if test_categories else t.TEST_NO_CATEGORY,
    )
    kb = (
        Kb()
        .row(toggle_button(bool(enabled), AvVpnCB(action="test_toggle")))
        .row(
            blue(t.BTN_TEST_GB, AvVpnCB(action="set", arg=K.TEST_DATA_GB)),
            blue(t.BTN_TEST_DAYS, AvVpnCB(action="set", arg=K.TEST_DAYS)),
        )
        .row(blue(t.BTN_RESET_USER, AvVpnCB(action="reset_user")))
        .row(red(t.BTN_RESET_ALL, AvVpnCB(action="reset_all")))
        .back(AvVpnCB(action="home"))
    )
    await render(event, app, text, kb.markup())


@router.callback_query(AvVpnCB.filter(F.action == "test"))
async def cb_test(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _leave_form(call, state)
    await show_test(call, app, session)


@router.callback_query(AvVpnCB.filter(F.action == "test_toggle"))
async def cb_test_toggle(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    enabled = not await app.settings.get(K.TEST_ENABLED)
    await app.settings.set(K.TEST_ENABLED, enabled)
    await _toast(call, t.TEST_ENABLED_MSG if enabled else t.TEST_DISABLED_MSG)
    await show_test(call, app, session)


# ---- reset one user's test account ----


async def _ask_reset(event: Message | CallbackQuery, app: App, state: FSMContext, *, error: str | None = None) -> None:
    await state.set_state(TestReset.user)
    text = f"{error}\n\n{t.RESET_ASK}" if error else t.RESET_ASK
    await render(event, app, text, Kb().cancel(AvVpnCB(action="test")).markup())


@router.callback_query(AvVpnCB.filter(F.action == "reset_user"))
async def cb_reset_user(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_data({"nonce": secrets.token_hex(8)})
    await _ask_reset(call, app, state)


def _target_user_id(message: Message) -> int | str | None:
    """User id from a typed number, a forwarded message or a shared contact; "hidden" if forwarding is private."""
    origin = message.forward_origin
    if isinstance(origin, MessageOriginUser):
        return origin.sender_user.id
    if isinstance(origin, MessageOriginHiddenUser):
        return "hidden"
    if origin is not None:
        return None
    if message.contact is not None and message.contact.user_id:
        return message.contact.user_id
    number = parse_int(message.text)
    return number if number is not None and number > 0 else None


@router.message(StateFilter(TestReset.user), NOT_COMMAND)
async def msg_reset_user(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    target = _target_user_id(message)
    if target == "hidden":
        await _ask_reset(message, app, state, error=t.ERR_RESET_HIDDEN)
        return
    if not isinstance(target, int):
        await _ask_reset(message, app, state, error=t.ERR_RESET_INPUT)
        return
    user = await session.get(User, target)
    if user is None:
        await _ask_reset(message, app, state, error=t.ERR_RESET_NOT_FOUND.format(id=target))
        return
    name = esc(user.full_name or user.mention)
    if not user.test_used:
        await _ask_reset(message, app, state, error=t.ERR_RESET_NOT_USED.format(name=name, id=user.id))
        return
    await state.update_data(target=user.id)
    await state.set_state(TestReset.confirm)
    kb = Kb().row(green(t.BTN_RESET_CONFIRM, AvFormCB(action="save"))).cancel(AvVpnCB(action="test"))
    await render(message, app, t.RESET_CONFIRM.format(name=name, id=user.id), kb.markup())


@router.message(StateFilter(TestReset.confirm), NOT_COMMAND)
async def msg_reset_confirm(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    user = await session.get(User, int(data.get("target") or 0))
    if user is None:
        await _ask_reset(message, app, state, error=t.NOT_FOUND_ANYMORE)
        return
    kb = Kb().row(green(t.BTN_RESET_CONFIRM, AvFormCB(action="save"))).cancel(AvVpnCB(action="test"))
    text = t.USE_BUTTONS + "\n\n" + t.RESET_CONFIRM.format(name=esc(user.full_name or user.mention), id=user.id)
    await render(message, app, text, kb.markup())


@router.callback_query(AvFormCB.filter(F.action == "save"), StateFilter(TestReset.confirm))
async def cb_reset_user_ok(call: CallbackQuery, bot: Bot, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    await state.clear()
    target = int(data.get("target") or 0)
    result = await session.execute(
        update(User).where(User.id == target, User.test_used.is_(True)).values(test_used=False).returning(User.id)
    )
    if result.scalar_one_or_none() is not None:
        await session.commit()
        await safe_send(bot, target, t.RESET_USER_NOTICE)
    await _toast(call, t.RESET_DONE.format(id=target))
    await show_test(call, app, session)


# ---- reset everyone ----


@router.callback_query(AvVpnCB.filter(F.action == "reset_all"))
async def cb_reset_all(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    count = (await session.execute(select(func.count()).select_from(User).where(User.test_used.is_(True)))).scalar_one()
    if not count:
        await _toast(call, t.RESET_ALL_NONE, alert=True)
        await show_test(call, app, session)
        return
    kb = Kb().row(green(t.BTN_RESET_CONFIRM, AvVpnCB(action="reset_all_ok"))).cancel(AvVpnCB(action="test"))
    await render(call, app, t.RESET_ALL_CONFIRM.format(count=f"{count:,}"), kb.markup())


@router.callback_query(AvVpnCB.filter(F.action == "reset_all_ok"))
async def cb_reset_all_ok(call: CallbackQuery, app: App, session: AsyncSession) -> None:
    result = await session.execute(update(User).where(User.test_used.is_(True)).values(test_used=False))
    await session.flush()
    await _toast(call, t.RESET_ALL_DONE.format(count=f"{result.rowcount or 0:,}"))
    await show_test(call, app, session)


# ================================================================= stale form buttons


@router.callback_query(AvFormCB.filter())
async def cb_form_expired(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _toast(call, t.FORM_EXPIRED, alert=True)
    await show_vpn_home(call, app, session)


__all__ = ["is_emoji", "router", "show_categories", "show_custom", "show_plans", "show_test", "show_vpn_home"]


# ======================================================================= manual delivery of an order


@router.callback_query(AvDeliverCB.filter(F.action == "start"))
async def cb_deliver_start(call: CallbackQuery, callback_data: AvDeliverCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    service = await session.get(Service, callback_data.id)
    if service is None or service.kind != ProductKind.VPN.value:
        await call.answer(t.DELIVER_NOT_FOUND, show_alert=True)
        return
    account = await session.get(VpnAccount, service.id)
    await state.set_state(ManualDeliver.content)
    await state.update_data(deliver_service=service.id)
    await render(call, app, t.DELIVER_ASK.format(
        username=esc(account.username if account else "—"), service_id=service.id),
        Kb().back(AdminCB(section="home")).markup())


@router.message(ManualDeliver.content)
async def deliver_content(message: Message, state: FSMContext, app: App, session: AsyncSession, bot: Bot) -> None:
    data = await state.get_data()
    service = await session.get(Service, int(data.get("deliver_service") or 0))
    if service is None:
        await state.clear()
        await message.answer(t.DELIVER_NOT_FOUND)
        return
    await state.clear()
    account = await session.get(VpnAccount, service.id)
    buyer = service.user_id
    body = (message.text or message.caption or "").strip()
    try:
        if message.photo:
            await bot.send_photo(buyer, message.photo[-1].file_id,
                                 caption=t.DELIVER_USER_CAPTION + (f"\n\n{body}" if body else ""))
        elif message.document:
            await bot.send_document(buyer, message.document.file_id,
                                    caption=t.DELIVER_USER_CAPTION + (f"\n\n{body}" if body else ""))
        else:
            await bot.send_message(buyer, t.DELIVER_USER_HEADER.format(body=esc(body) or "—"))
    except Exception:  # noqa: BLE001 - the buyer may have blocked the bot
        await message.answer(t.DELIVER_SEND_FAILED)
        return
    from app.services import vpn as vpnsvc

    if account is not None:
        await vpnsvc.deliver_manual(session, service, account, raw=body or None)
    else:
        service.status = ServiceStatus.ACTIVE.value
    await session.commit()
    await message.answer(t.DELIVER_DONE)
