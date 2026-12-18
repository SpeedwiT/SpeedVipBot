"""VPS admin (AdminCB section='vps'): locations & plans CRUD, delivering pending orders, the request
queue (in progress / done / reject / reply), and the server list with search and a full server card
(edit login info, status, manual extension, refund of undelivered orders, delete).

Every form is a step-by-step FSM driven by one small engine (`Field` descriptors): one question per
screen, validation with re-ask, quick-choice buttons, 🔵 skip for optional steps, 🔴 cancel on every
step and a final summary with 🟢 confirm. Single-field edits apply immediately.

Owner: feature C1.
"""

from __future__ import annotations

import contextlib
import math
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import RequestStatus, ServiceStatus, VpsAction
from app.db.models import Category, Product, Service, User, VpsRequest
from app.filters import IsAdmin
from app.keyboards import vps as kb
from app.keyboards.common import AdminCB
from app.services import rates
from app.services import vps as svc
from app.services.notify import safe_send
from app.states.vps import AdminVpsForm, AdminVpsOs, AdminVpsSearch
from app.texts import common
from app.texts import vps as T
from app.ui.buttons import Kb, blue, green
from app.ui.screen import render
from app.utils.jalali import jdate, jdatetime_str, remaining_days
from app.utils.text import esc, fit, money, parse_int, to_en_digits

router = Router(name="admin.vps")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

Event = Message | CallbackQuery
PLANS_PAGE = 15
SERVERS_PAGE = 10
REQUESTS_PAGE = 10
FORM_KEY = "vf"
FORM_LOCK = "vipbot:vps:form:{admin_id}"


def _not_command(message: Message) -> bool:
    return not (message.text or "").startswith("/")


async def _alert(call: CallbackQuery, text: str) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(text[:200], show_alert=True)


def _with_notice(notice: str | None, text: str) -> str:
    return f"{notice}\n\n{text}" if notice else text


def _dash(value: Any) -> str:
    return esc(value) if value not in (None, "") else T.EMPTY_VALUE


# =====================================================================================  form engine


class FormError(Exception):
    pass


Parser = Callable[[str], Any]


def p_text(min_len: int, max_len: int) -> Parser:
    def parse(raw: str) -> str:
        if not min_len <= len(raw) <= max_len:
            raise FormError(T.E_LENGTH.format(min=min_len, max=max_len))
        return raw

    return parse


def p_int(low: int, high: int) -> Parser:
    def parse(raw: str) -> int:
        value = parse_int(raw)
        if value is None or not low <= value <= high:
            raise FormError(T.E_INT_RANGE.format(min=f"{low:,}", max=f"{high:,}"))
        return value

    return parse


def p_number(low: float, high: float) -> Parser:
    def parse(raw: str) -> int | float:
        text = to_en_digits(raw).lower().replace("٫", ".").replace("/", ".").replace(",", ".")
        for unit in ("gb", "گیگابایت", "گیگ", "g"):
            text = text.replace(unit, "")
        try:
            value = float(text.strip())
        except ValueError:
            raise FormError(T.E_NUMBER_RANGE.format(min=svc.fmt_num(low), max=svc.fmt_num(high))) from None
        if not math.isfinite(value) or not low <= value <= high:
            raise FormError(T.E_NUMBER_RANGE.format(min=svc.fmt_num(low), max=svc.fmt_num(high)))
        return int(value) if value.is_integer() else round(value, 2)

    return parse


def p_emoji(raw: str) -> str:
    if len(raw) > 16 or any(unicodedata.category(ch)[0] in "LN" for ch in raw):
        raise FormError(T.E_EMOJI)
    return raw


def p_ip(raw: str) -> str:
    value = svc.valid_ip(to_en_digits(raw))
    if value is None:
        raise FormError(T.E_IP)
    return value


def p_username(raw: str) -> str:
    if not svc.USERNAME_RE.match(raw):
        raise FormError(T.E_USERNAME)
    return raw


def p_password(raw: str) -> str:
    if not svc.PASSWORD_MIN <= len(raw) <= svc.PASSWORD_MAX or any(ch.isspace() for ch in raw):
        raise FormError(T.E_PASSWORD.format(min=svc.PASSWORD_MIN, max=svc.PASSWORD_MAX))
    return raw


def p_yes_no(raw: str) -> bool:
    value = raw.strip().lower()
    if value in {"بله", "آره", "اره", "yes", "y", "1", "true", "دارد"}:
        return True
    if value in {"خیر", "نه", "no", "n", "0", "false", "ندارد"}:
        return False
    raise FormError(T.E_YES_NO)


def p_choice(raw: str) -> Any:
    raise FormError(T.E_CHOICE)


def d_money(value: Any) -> str:
    return money(int(value))


def p_price(low: int, high: int) -> Parser:
    def parse(raw: str) -> int | str:
        value = rates.price_input(raw, low, high)
        if value is None:
            raise FormError(T.E_INT_RANGE.format(min=f"{low:,}", max=f"{high:,}"))
        return value

    return parse


def d_price(value: Any) -> str:
    return rates.show_price_input(value)


def d_days(value: Any) -> str:
    return f"{value} روز"


def d_bool(value: Any) -> str:
    return T.YES if value else T.NO


@dataclass(frozen=True)
class Field:
    key: str
    label: str  # shown in the summary
    prompt: str
    parse: Parser = p_choice
    choices: tuple[tuple[str, Any], ...] = ()  # quick buttons: (BTN label, value)
    dynamic: str | None = None  # "locations" | "os": choices loaded at render time
    strict: bool = False  # only offered choices are accepted (typed text must match one)
    optional: bool = False
    skip_label: str = common.BTN_SKIP
    secret: bool = False  # admin message is deleted, value kept encrypted in the FSM
    generate: bool = False  # offer "🎲 random password"
    display: Callable[[Any], str] | None = None
    empty: str = T.EMPTY_VALUE
    button: str | None = None  # edit button on the detail screen
    width: int = 2


LOC_FIELDS: dict[str, Field] = {
    "title": Field("title", T.F_LOC_TITLE, T.P_LOC_TITLE, p_text(2, 64), button=T.BTN_EDIT_NAME),
    "icon": Field("icon", T.F_LOC_ICON, T.P_LOC_ICON, p_emoji, optional=True, button=T.BTN_EDIT_FLAG),
    "description": Field(
        "description", T.F_LOC_DESC, T.P_LOC_DESC, p_text(1, 1000), optional=True, button=T.BTN_EDIT_DESC
    ),
}

PLAN_FIELDS: dict[str, Field] = {
    "category_id": Field(
        "category_id", T.F_PLAN_LOCATION, T.P_PLAN_LOCATION, dynamic="locations", strict=True, width=1, button=T.BTN_PF_LOCATION
    ),
    "title": Field("title", T.F_PLAN_TITLE, T.P_PLAN_TITLE, p_text(2, 64), button=T.BTN_PF_TITLE),
    "cpu": Field("cpu", T.F_PLAN_CPU, T.P_PLAN_CPU, p_int(1, 512), button=T.BTN_PF_CPU),
    "ram": Field("ram", T.F_PLAN_RAM, T.P_PLAN_RAM, p_number(0.25, 4096), button=T.BTN_PF_RAM),
    "disk": Field("disk", T.F_PLAN_DISK, T.P_PLAN_DISK, p_int(1, 1_000_000), button=T.BTN_PF_DISK),
    "disk_type": Field(
        "disk_type",
        T.F_PLAN_DISK_TYPE,
        T.P_PLAN_DISK_TYPE,
        p_text(2, 16),
        choices=((T.BTN_DISK_NVME, "NVMe"), (T.BTN_DISK_SSD, "SSD"), (T.BTN_DISK_HDD, "HDD")),
        width=3,
        button=T.BTN_PF_DISK_TYPE,
    ),
    "bandwidth": Field(
        "bandwidth",
        T.F_PLAN_BANDWIDTH,
        T.P_PLAN_BANDWIDTH,
        p_text(1, 32),
        choices=((T.BTN_BW_UNLIMITED, T.UNLIMITED),),
        button=T.BTN_PF_BANDWIDTH,
    ),
    "port_speed": Field(
        "port_speed",
        T.F_PLAN_PORT,
        T.P_PLAN_PORT,
        p_text(1, 32),
        choices=((T.BTN_PORT_1G, "1 Gbps"), (T.BTN_PORT_10G, "10 Gbps")),
        button=T.BTN_PF_PORT,
    ),
    "datacenter": Field("datacenter", T.F_PLAN_DC, T.P_PLAN_DC, p_text(2, 32), button=T.BTN_PF_DC),
    "datacenter_type": Field(
        "datacenter_type",
        T.F_PLAN_DC_TYPE,
        T.P_PLAN_DC_TYPE,
        p_text(2, 32),
        choices=((T.BTN_DCT_PRIVATE, "پرایوت"), (T.BTN_DCT_SHARED, "اشتراکی"), (T.BTN_DCT_DEDICATED, "دیدیکیتد")),
        width=3,
        button=T.BTN_PF_DC_TYPE,
    ),
    "virtualization": Field(
        "virtualization",
        T.F_PLAN_VIRT,
        T.P_PLAN_VIRT,
        p_text(2, 32),
        choices=((T.BTN_VIRT_KVM, "KVM"),),
        button=T.BTN_PF_VIRT,
    ),
    "ipv4": Field(
        "ipv4", T.F_PLAN_IPV4, T.P_PLAN_IPV4, p_int(0, 256), choices=((T.BTN_IPV4_ONE, 1),), button=T.BTN_PF_IPV4
    ),
    "ipv6": Field(
        "ipv6",
        T.F_PLAN_IPV6,
        T.P_PLAN_IPV6,
        p_yes_no,
        choices=((common.BTN_YES, True), (common.BTN_NO, False)),
        display=d_bool,
        button=T.BTN_PF_IPV6,
    ),
    # --- Host (web hosting) spec fields ---
    "host_panel": Field(
        "host_panel",
        T.F_HOST_PANEL,
        T.P_HOST_PANEL,
        p_text(2, 24),
        choices=((T.BTN_PANEL_CPANEL, "cPanel"), (T.BTN_PANEL_DA, "DirectAdmin"), (T.BTN_PANEL_PLESK, "Plesk"), (T.BTN_PANEL_NONE, "بدون کنترل‌پنل")),
        width=2,
        button=T.BTN_HF_PANEL,
    ),
    "host_webserver": Field(
        "host_webserver",
        T.F_HOST_WEBSERVER,
        T.P_HOST_WEBSERVER,
        p_text(2, 24),
        choices=((T.BTN_WS_LITESPEED, "LiteSpeed"), (T.BTN_WS_APACHE, "Apache"), (T.BTN_WS_NGINX, "Nginx")),
        width=3,
        button=T.BTN_HF_WEBSERVER,
    ),
    "host_cpu": Field("host_cpu", T.F_HOST_CPU, T.P_HOST_CPU, p_text(1, 24), button=T.BTN_HF_CPU),
    "host_ram": Field("host_ram", T.F_HOST_RAM, T.P_HOST_RAM, p_text(1, 24), button=T.BTN_HF_RAM),
    "host_disk": Field("host_disk", T.F_HOST_DISK, T.P_HOST_DISK, p_int(1, 1_000_000), button=T.BTN_HF_DISK),
    "host_disk_type": Field(
        "host_disk_type",
        T.F_HOST_DISK_TYPE,
        T.P_HOST_DISK_TYPE,
        p_text(2, 16),
        choices=((T.BTN_DISK_NVME, "NVMe"), (T.BTN_DISK_SSD, "SSD"), (T.BTN_DISK_HDD, "HDD")),
        width=3,
        button=T.BTN_HF_DISK_TYPE,
    ),
    "host_bandwidth": Field(
        "host_bandwidth",
        T.F_HOST_BANDWIDTH,
        T.P_HOST_BANDWIDTH,
        p_text(1, 32),
        choices=((T.BTN_BW_UNLIMITED, T.UNLIMITED),),
        button=T.BTN_HF_BANDWIDTH,
    ),
    "host_domains": Field(
        "host_domains",
        T.F_HOST_DOMAINS,
        T.P_HOST_DOMAINS,
        p_text(1, 16),
        choices=((T.BTN_BW_UNLIMITED, T.UNLIMITED),),
        button=T.BTN_HF_DOMAINS,
    ),
    "host_subdomains": Field(
        "host_subdomains",
        T.F_HOST_SUBDOMAINS,
        T.P_HOST_SUBDOMAINS,
        p_text(1, 16),
        choices=((T.BTN_BW_UNLIMITED, T.UNLIMITED),),
        button=T.BTN_HF_SUBDOMAINS,
    ),
    "host_databases": Field(
        "host_databases",
        T.F_HOST_DATABASES,
        T.P_HOST_DATABASES,
        p_text(1, 16),
        choices=((T.BTN_BW_UNLIMITED, T.UNLIMITED),),
        button=T.BTN_HF_DATABASES,
    ),
    "host_email": Field(
        "host_email",
        T.F_HOST_EMAIL,
        T.P_HOST_EMAIL,
        p_text(1, 16),
        choices=((T.BTN_BW_UNLIMITED, T.UNLIMITED),),
        button=T.BTN_HF_EMAIL,
    ),
    "host_ssl": Field(
        "host_ssl",
        T.F_HOST_SSL,
        T.P_HOST_SSL,
        p_yes_no,
        choices=((common.BTN_YES, True), (common.BTN_NO, False)),
        display=d_bool,
        button=T.BTN_HF_SSL,
    ),
    "host_cloudflare": Field(
        "host_cloudflare",
        T.F_HOST_CLOUDFLARE,
        T.P_HOST_CLOUDFLARE,
        p_yes_no,
        choices=((common.BTN_YES, True), (common.BTN_NO, False)),
        display=d_bool,
        button=T.BTN_HF_CLOUDFLARE,
    ),
    "host_dns": Field(
        "host_dns",
        T.F_HOST_DNS,
        T.P_HOST_DNS,
        p_yes_no,
        choices=((common.BTN_YES, True), (common.BTN_NO, False)),
        display=d_bool,
        button=T.BTN_HF_DNS,
    ),
    "host_backup": Field(
        "host_backup",
        T.F_HOST_BACKUP,
        T.P_HOST_BACKUP,
        p_yes_no,
        choices=((common.BTN_YES, True), (common.BTN_NO, False)),
        display=d_bool,
        button=T.BTN_HF_BACKUP,
    ),
    "days": Field(
        "days", T.F_PLAN_DAYS, T.P_PLAN_DAYS, p_int(1, 3650), choices=((T.BTN_DAYS_30, 30),), display=d_days, button=T.BTN_PF_DAYS
    ),
    "price": Field("price", T.F_PLAN_PRICE, T.P_PLAN_PRICE, p_price(1_000, 10_000_000_000), display=d_price,
                   button=T.BTN_PF_PRICE),
    "stock": Field(
        "stock",
        T.F_PLAN_STOCK,
        T.P_PLAN_STOCK,
        p_int(0, 1_000_000),
        optional=True,
        skip_label=T.BTN_STOCK_UNLIMITED,
        empty=T.UNLIMITED,
        button=T.BTN_PF_STOCK,
    ),
    "description": Field(
        "description", T.F_PLAN_DESC, T.P_PLAN_DESC, p_text(1, 1000), optional=True, button=T.BTN_EDIT_DESC
    ),
    "location_note": Field(
        "location_note", T.F_PLAN_NOTE, T.P_PLAN_NOTE, p_text(1, 200), optional=True, button=T.BTN_PF_NOTE
    ),
}
# VPS and web-hosting are separate product lines but share the plan form, the Product row
# (kind=VPS, with specs.ptype), the plan detail card and the edit/delete handlers. VPS plans are
# created from the "سرور مجازی" section; host plans from the dedicated "محصولات هاست" section
# (which pre-seeds ptype=host). `category_id` is dropped when a location is pre-selected.
PLAN_HEAD_KEYS = ["category_id", "title"]
VPS_SPEC_KEYS = [
    "cpu", "ram", "disk", "disk_type", "bandwidth", "port_speed",
    "datacenter", "datacenter_type", "virtualization", "ipv4", "ipv6",
]
HOST_SPEC_KEYS = [
    "host_panel", "host_webserver", "host_cpu", "host_ram", "host_disk", "host_disk_type",
    "host_bandwidth", "host_domains", "host_subdomains", "host_databases", "host_email",
    "host_ssl", "host_cloudflare", "host_dns", "host_backup", "datacenter",
]
PLAN_TAIL_KEYS = ["days", "price", "stock", "description"]
VPS_PLAN_KEYS = PLAN_HEAD_KEYS + VPS_SPEC_KEYS + PLAN_TAIL_KEYS
HOST_PLAN_KEYS = PLAN_HEAD_KEYS + HOST_SPEC_KEYS + PLAN_TAIL_KEYS


def _plan_buttons(is_host: bool) -> list[tuple[str, str]]:
    keys = PLAN_HEAD_KEYS + (HOST_SPEC_KEYS if is_host else VPS_SPEC_KEYS) + PLAN_TAIL_KEYS + ["location_note"]
    return [(k, PLAN_FIELDS[k].button) for k in keys if PLAN_FIELDS[k].button]  # type: ignore[misc]

SRV_FIELDS: dict[str, Field] = {
    "ip_address": Field("ip_address", T.F_SRV_IP, T.P_SRV_IP, p_ip, button=T.BTN_SF_IP),
    "ssh_port": Field(
        "ssh_port", T.F_SRV_PORT, T.P_SRV_PORT, p_int(1, 65535), choices=((T.BTN_PORT_22, 22),), button=T.BTN_SF_PORT
    ),
    "username": Field(
        "username", T.F_SRV_USER, T.P_SRV_USER, p_username, choices=((T.BTN_USER_ROOT, "root"),), button=T.BTN_SF_USER
    ),
    "password": Field(
        "password", T.F_SRV_PASS, T.P_SRV_PASS, p_password, secret=True, generate=True, button=T.BTN_SF_PASS
    ),
    "note": Field("note", T.F_SRV_NOTE, T.P_SRV_NOTE, p_text(1, 1000), optional=True, button=T.BTN_SF_NOTE),
    "os_version": Field("os_version", T.F_SRV_OS, T.P_SRV_OS, dynamic="os", strict=True, width=1, button=T.BTN_SF_OS),
}
DELIVER_KEYS = ["ip_address", "ssh_port", "username", "password", "note"]

# Host delivery form: asks for cPanel/DirectAdmin info instead of IP/SSH
HOST_FIELDS: dict[str, Field] = {
    "panel_url": Field("panel_url", T.F_HOST_PANEL_URL, T.P_HOST_PANEL_URL, p_text(5, 256), button=T.BTN_HS_PANEL_URL),
    "username": Field("username", T.F_HOST_USERNAME, T.P_HOST_USERNAME, p_text(1, 128), button=T.BTN_HS_USER),
    "password": Field(
        "password", T.F_HOST_PASSWORD, T.P_HOST_PASSWORD, p_password, secret=True, generate=True, button=T.BTN_HS_PASS
    ),
    "domain": Field("domain", T.F_HOST_DOMAIN, T.P_HOST_DOMAIN, p_text(1, 253), optional=True, button=T.BTN_HS_DOMAIN),
    "note": Field("note", T.F_HOST_NOTE, T.P_HOST_NOTE, p_text(1, 1000), optional=True, button=T.BTN_HS_NOTE),
}
HOST_DELIVER_KEYS = ["panel_url", "username", "password", "domain", "note"]

EXTRA_FIELDS: dict[str, Field] = {
    "days": Field("days", T.F_EXTEND_DAYS, T.P_EXTEND_DAYS, p_int(1, 3650), choices=((T.BTN_DAYS_30, 30),), display=d_days),
    "password": Field("password", T.F_REQ_PASS, T.P_REQ_PASS, p_password, secret=True, generate=True),
    "note": Field("note", T.F_REQ_NOTE, T.P_REQ_NOTE, p_text(1, svc.REPLY_MAX), optional=True),
    "reason": Field("reason", T.F_REQ_REASON, T.P_REQ_REASON, p_text(1, svc.REPLY_MAX), optional=True),
    "reply": Field("reply", T.F_REQ_REPLY, T.P_REQ_REPLY, p_text(1, svc.REPLY_MAX)),
}

GROUPS: dict[str, dict[str, Field]] = {
    "loc": LOC_FIELDS,
    "plan": PLAN_FIELDS,
    "srv": SRV_FIELDS,
    "host": HOST_FIELDS,
    "x": EXTRA_FIELDS,
}
# form name -> (field group, needs a final confirmation screen)
FORMS: dict[str, tuple[str, bool]] = {
    "loc_add": ("loc", True),
    "loc_edit": ("loc", False),
    "plan_add": ("plan", True),
    "host_plan_add": ("plan", True),
    "plan_edit": ("plan", False),
    "deliver": ("srv", True),
    "deliver_host": ("host", True),
    "srv_edit": ("srv", False),
    "host_edit": ("host", False),
    "extend": ("x", True),
    "req_done": ("x", True),
    "req_reject": ("x", True),
    "req_reply": ("x", True),
}


def _fields(form: dict[str, Any]) -> dict[str, Field]:
    return GROUPS[FORMS[form["name"]][0]]


def _field(form: dict[str, Any]) -> Field:
    return _fields(form)[form["keys"][form["step"]]]


async def _get_form(state: FSMContext) -> dict[str, Any] | None:
    form = (await state.get_data()).get(FORM_KEY)
    if not isinstance(form, dict) or form.get("name") not in FORMS:
        return None
    if not 0 <= int(form.get("step", -1)) <= len(form.get("keys") or []):
        return None
    return form


async def _choices(app: App, session: AsyncSession, field: Field) -> list[tuple[str, Any]]:
    if field.dynamic == "locations":
        return [(fit(f"{c.title} {c.icon or '📍'}", 32), c.id) for c, _, _ in await svc.all_locations(session)]
    if field.dynamic == "os":
        options = await svc.os_options(app, enabled_only=True)
        return [(svc.os_button_label(o["token"], options=options), o["token"]) for o in options]
    return list(field.choices)


async def _display(app: App, session: AsyncSession, field: Field, value: Any) -> str:
    if value is None or value == "":
        return field.empty
    if field.secret:
        return f"<tg-spoiler>{esc(app.cipher.decrypt(value))}</tg-spoiler>"
    if field.key == "category_id":
        category = await session.get(Category, int(value))
        return esc(f"{category.icon or ''} {category.title}".strip()) if category else T.EMPTY_VALUE
    if field.display is not None:
        return field.display(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return esc(svc.fmt_num(value))
    return esc(value)


async def _start_form(
    event: Event,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    name: str,
    keys: list[str],
    *,
    ctx: int,
    back: CallbackData,
    values: dict[str, Any] | None = None,
    current: str | None = None,
) -> None:
    form = {
        "name": name,
        "keys": keys,
        "step": 0,
        "values": values or {},
        "ctx": ctx,
        "back": back.pack(),
        "choices": [],
        "current": current,
    }
    await _render_step(event, app, session, state, form)


async def _render_step(
    event: Event,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    form: dict[str, Any],
    *,
    error: str | None = None,
    delete: bool = False,
) -> None:
    field = _field(form)
    is_edit = not FORMS[form["name"]][1]
    choices = await _choices(app, session, field)
    form["choices"] = [value for _, value in choices]
    text = T.FORM_TITLES[form["name"]].format(id=form["ctx"]) + "\n\n"
    if len(form["keys"]) > 1:
        text += T.FORM_STEP.format(step=form["step"] + 1, total=len(form["keys"]))
    text += field.prompt
    if field.optional and not is_edit:
        text += T.FORM_OPTIONAL_HINT
    if form.get("current") is not None:
        text += T.FORM_CURRENT.format(value=form["current"])
    if error:
        text = f"{error}\n\n{text}"
    markup = Kb()
    markup.rows([blue(label, kb.AxfCB(action="pick", idx=i)) for i, (label, _) in enumerate(choices)], width=field.width)
    if field.generate:
        markup.row(blue(T.BTN_GEN_PASSWORD, kb.AxfCB(action="gen")))
    if field.optional:
        skip = T.BTN_CLEAR_VALUE if is_edit and field.skip_label == common.BTN_SKIP else field.skip_label
        markup.row(blue(skip, kb.AxfCB(action="skip")))
    markup.cancel(form["back"])
    await state.set_state(AdminVpsForm.input)
    await state.update_data({FORM_KEY: form})
    await render(event, app, text, markup.markup(), delete_user_message=delete)


async def _render_summary(event: Event, app: App, session: AsyncSession, form: dict[str, Any], *, delete: bool = False) -> None:
    fields = _fields(form)
    lines = [
        T.FORM_SUMMARY_LINE.format(label=field.label, value=await _display(app, session, field, form["values"].get(key)))
        for key, field in fields.items()
        if key in form["values"]
    ]
    text = T.FORM_SUMMARY.format(title=T.FORM_TITLES[form["name"]].format(id=form["ctx"]), lines="\n".join(lines))
    markup = Kb().row(green(T.BTN_FORM_CONFIRM, kb.AxfCB(action="ok"))).cancel(form["back"]).markup()
    await render(event, app, text, markup, delete_user_message=delete)


async def _advance(
    event: Event,
    app: App,
    session: AsyncSession,
    state: FSMContext,
    bot: Bot,
    form: dict[str, Any],
    value: Any,
    *,
    delete: bool = False,
) -> None:
    field = _field(form)
    if field.secret and value is not None:
        value = app.cipher.encrypt(str(value))  # never keep secrets in plain text in the FSM storage
    form["values"][field.key] = value
    form["step"] += 1
    if form["step"] < len(form["keys"]):
        await _render_step(event, app, session, state, form, delete=delete)
        return
    if FORMS[form["name"]][1]:
        await state.set_state(AdminVpsForm.confirm)
        await state.update_data({FORM_KEY: form})
        await _render_summary(event, app, session, form, delete=delete)
        return
    if delete and isinstance(event, Message):
        with contextlib.suppress(TelegramBadRequest):
            await event.delete()
    await _finish(event, app, session, state, bot, form)


@dataclass
class Ctx:
    event: Event
    app: App
    session: AsyncSession
    bot: Bot
    form: dict[str, Any]
    values: dict[str, Any]

    @property
    def id(self) -> int:
        return int(self.form["ctx"])

    @property
    def key(self) -> str:
        return self.form["keys"][0]

    @property
    def admin_id(self) -> int:
        return self.event.from_user.id if self.event.from_user else 0


async def _finish(event: Event, app: App, session: AsyncSession, state: FSMContext, bot: Bot, form: dict[str, Any]) -> None:
    fields = _fields(form)
    values = dict(form["values"])
    for key, value in values.items():
        if key in fields and fields[key].secret and value:
            values[key] = app.cipher.decrypt(value)
    await state.clear()
    await SUBMITTERS[form["name"]](Ctx(event, app, session, bot, form, values))


@router.message(AdminVpsForm.input, _not_command)
async def form_input(message: Message, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    form = await _get_form(state)
    if form is None or form["step"] >= len(form["keys"]):
        await state.clear()
        await render(message, app, T.FORM_EXPIRED, Kb().row(kb.admin_back_home()).markup())
        return
    field = _field(form)
    if message.text is None:
        await _render_step(message, app, session, state, form, error=T.E_TEXT)
        return
    raw = message.text.strip()
    try:
        if field.strict:
            matches = [v for v in form.get("choices") or [] if str(v) == to_en_digits(raw)]
            if not matches:
                raise FormError(T.E_CHOICE)
            value = matches[0]
        else:
            value = field.parse(raw)
    except FormError as exc:
        await _render_step(message, app, session, state, form, error=str(exc), delete=field.secret)
        return
    await _advance(message, app, session, state, bot, form, value, delete=field.secret)


async def _form_for_click(call: CallbackQuery, state: FSMContext) -> dict[str, Any] | None:
    form = await _get_form(state)
    if form is None or await state.get_state() != AdminVpsForm.input.state or form["step"] >= len(form["keys"]):
        await _alert(call, T.FORM_EXPIRED)
        return None
    return form


@router.callback_query(kb.AxfCB.filter(F.action == "pick"))
async def form_pick(call: CallbackQuery, callback_data: kb.AxfCB, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    form = await _form_for_click(call, state)
    if form is None:
        return
    choices = form.get("choices") or []
    if not 0 <= callback_data.idx < len(choices):
        await _alert(call, T.E_CHOICE)
        return
    await _advance(call, app, session, state, bot, form, choices[callback_data.idx])


@router.callback_query(kb.AxfCB.filter(F.action == "skip"))
async def form_skip(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    form = await _form_for_click(call, state)
    if form is None:
        return
    if not _field(form).optional:
        await _alert(call, T.E_CHOICE)
        return
    await _advance(call, app, session, state, bot, form, None)


@router.callback_query(kb.AxfCB.filter(F.action == "gen"))
async def form_generate(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    form = await _form_for_click(call, state)
    if form is None:
        return
    if not _field(form).generate:
        await _alert(call, T.E_CHOICE)
        return
    await _advance(call, app, session, state, bot, form, svc.random_password())


@router.callback_query(kb.AxfCB.filter(F.action == "ok"))
async def form_confirm(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    form = await _get_form(state)
    if form is None or await state.get_state() != AdminVpsForm.confirm.state:
        await _alert(call, T.FORM_EXPIRED)
        return
    key = FORM_LOCK.format(admin_id=call.from_user.id)
    try:
        acquired = bool(await app.redis.set(key, 1, ex=20, nx=True))
    except Exception:
        acquired, key = True, ""
    if not acquired:  # a double click while the first one is still being processed
        with contextlib.suppress(TelegramBadRequest):
            await call.answer()
        return
    try:
        await _finish(call, app, session, state, bot, form)
    finally:
        if key:
            with contextlib.suppress(Exception):
                await app.redis.delete(key)


# =====================================================================================  home


@router.callback_query(AdminCB.filter(F.section == "vps"))
@router.callback_query(kb.AxCB.filter(F.action == "home"))
async def vps_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _show_home(call, app, session)


async def _show_home(event: Event, app: App, session: AsyncSession, notice: str | None = None) -> None:
    counts = await svc.admin_counts(session)
    await render(event, app, _with_notice(notice, T.ADMIN_HOME.format(**counts)), kb.admin_home(counts))


# =====================================================================================  locations


@router.callback_query(kb.AxCB.filter(F.action == "locs"))
async def locations(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _show_locations(call, app, session)


async def _show_locations(event: Event, app: App, session: AsyncSession, notice: str | None = None) -> None:
    rows = await svc.all_locations(session)
    if not rows:
        text = T.ADMIN_LOCATIONS_EMPTY
    else:
        lines = [
            T.ADMIN_LOCATION_LINE.format(
                state="✅" if c.is_active else "⛔️", flag=c.icon or "📍", title=esc(c.title), plans=plans
            )
            for c, plans, _ in rows
        ]
        text = T.ADMIN_LOCATIONS.format(lines="\n".join(lines))
    await render(event, app, _with_notice(notice, text), kb.admin_locations(rows))


async def _show_location(event: Event, app: App, session: AsyncSession, category_id: int, notice: str | None = None) -> None:
    category = await svc.get_location(session, category_id, active_only=False)
    if category is None:
        await _show_locations(event, app, session, notice=T.LOCATION_NOT_FOUND)
        return
    plans = await svc.admin_plans(session, category.id, only_host=False)
    text = T.ADMIN_LOCATION.format(
        flag=category.icon or "📍",
        title=esc(category.title),
        flag_value=category.icon or T.EMPTY_VALUE,
        description=_dash(category.description),
        plans=len(plans),
        active_plans=sum(1 for p in plans if p.is_active),
        sort=category.sort_order,
        state=T.STATE_ACTIVE if category.is_active else T.STATE_INACTIVE,
    )
    await render(event, app, _with_notice(notice, text), kb.admin_location(category))


@router.callback_query(kb.AxlCB.filter(F.action == "view"))
async def location_view(call: CallbackQuery, callback_data: kb.AxlCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _show_location(call, app, session, callback_data.id)


@router.callback_query(kb.AxlCB.filter(F.action == "add"))
async def location_add(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _start_form(call, app, session, state, "loc_add", list(LOC_FIELDS), ctx=0, back=kb.AxCB(action="locs"))


@router.callback_query(kb.AxlCB.filter(F.action == "edit"))
async def location_edit(call: CallbackQuery, callback_data: kb.AxlCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    category = await svc.get_location(session, callback_data.id, active_only=False)
    field = LOC_FIELDS.get(callback_data.arg)
    if category is None or field is None:
        await _alert(call, T.LOCATION_NOT_FOUND)
        return
    current = await _display(app, session, field, getattr(category, field.key))
    await _start_form(
        call, app, session, state, "loc_edit", [field.key], ctx=category.id, back=kb.AxlCB(action="view", id=category.id), current=current
    )


@router.callback_query(kb.AxlCB.filter(F.action == "toggle"))
async def location_toggle(call: CallbackQuery, callback_data: kb.AxlCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    category = await svc.get_location(session, callback_data.id, active_only=False)
    if category is None:
        await _alert(call, T.LOCATION_NOT_FOUND)
        return
    category.is_active = not category.is_active
    await session.commit()
    await _show_location(call, app, session, category.id, notice=T.SAVED)


@router.callback_query(kb.AxlCB.filter(F.action.in_({"up", "down"})))
async def location_move(call: CallbackQuery, callback_data: kb.AxlCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await svc.move_location(session, callback_data.id, -1 if callback_data.action == "up" else 1)
    await session.commit()
    await _show_location(call, app, session, callback_data.id)


@router.callback_query(kb.AxlCB.filter(F.action == "del"))
async def location_delete(call: CallbackQuery, callback_data: kb.AxlCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    category = await svc.get_location(session, callback_data.id, active_only=False)
    if category is None:
        await _alert(call, T.LOCATION_NOT_FOUND)
        return
    plans = await svc.location_plan_count(session, category.id)
    if plans:
        await _alert(call, T.LOCATION_HAS_PLANS.format(count=plans))
        return
    text = T.LOCATION_DELETE_CONFIRM.format(flag=category.icon or "📍", title=esc(category.title))
    await render(call, app, text, kb.confirm_delete(kb.AxlCB(action="delok", id=category.id), kb.AxlCB(action="view", id=category.id)))


@router.callback_query(kb.AxlCB.filter(F.action == "delok"))
async def location_delete_ok(call: CallbackQuery, callback_data: kb.AxlCB, app: App, session: AsyncSession) -> None:
    result = await svc.delete_location(session, callback_data.id)
    if result > 0:
        await _alert(call, T.LOCATION_HAS_PLANS.format(count=result))
        await _show_location(call, app, session, callback_data.id)
        return
    await session.commit()
    await _show_locations(call, app, session, notice=T.LOCATION_DELETED if result == 0 else T.LOCATION_NOT_FOUND)


async def _submit_loc_add(c: Ctx) -> None:
    category = await svc.create_location(
        c.session, title=c.values["title"], icon=c.values.get("icon"), description=c.values.get("description")
    )
    await c.session.commit()
    await _show_location(c.event, c.app, c.session, category.id, notice=T.LOCATION_CREATED)


async def _submit_loc_edit(c: Ctx) -> None:
    category = await svc.get_location(c.session, c.id, active_only=False)
    if category is None:
        await _show_locations(c.event, c.app, c.session, notice=T.LOCATION_NOT_FOUND)
        return
    value = c.values.get(c.key)
    if c.key == "description":
        category.description = value or ""
    elif c.key == "icon":
        category.icon = value or None
    else:
        category.title = value
    await c.session.commit()
    await _show_location(c.event, c.app, c.session, category.id, notice=T.SAVED)


# =====================================================================================  plans


@router.callback_query(kb.AxCB.filter(F.action == "plans"))
async def plans(call: CallbackQuery, callback_data: kb.AxCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _show_plans(call, app, session, callback_data.id, max(0, callback_data.page))


async def _show_plans(
    event: Event, app: App, session: AsyncSession, category_id: int = 0, page: int = 0, notice: str | None = None
) -> None:
    category = await svc.get_location(session, category_id, active_only=False) if category_id else None
    if category is None:
        category_id = 0
    products = await svc.admin_plans(session, category_id, only_host=False)
    locations = {c.id: c for c, _, _ in await svc.all_locations(session)}
    items = products[page * PLANS_PAGE : (page + 1) * PLANS_PAGE]
    more = len(products) > (page + 1) * PLANS_PAGE
    filter_text = (
        T.ADMIN_PLANS_FILTER.format(flag=category.icon or "📍", title=esc(category.title)) if category is not None else ""
    )
    if not items:
        text = T.ADMIN_PLANS_EMPTY.format(filter=filter_text)
    else:
        lines = [
            T.ADMIN_PLAN_LINE.format(
                state="✅" if p.is_active else "⛔️",
                title=esc(p.title),
                specs=esc(svc.spec_summary(p.specs or {})),
                price=money(p.price),
                stock=T.ADMIN_PLAN_STOCK.format(stock=p.stock) if p.stock is not None else "",
            )
            for p in items
        ]
        text = T.ADMIN_PLANS.format(filter=filter_text, lines="\n".join(lines))
    await render(event, app, _with_notice(notice, text), kb.admin_plans(items, locations, category_id, page, more))



async def _show_plan(event: Event, app: App, session: AsyncSession, product_id: int, notice: str | None = None) -> None:
    product = await svc.get_admin_plan(session, product_id)
    if product is None:
        await _show_plans(event, app, session, notice=T.PLAN_NOT_FOUND)
        return
    category = await session.get(Category, product.category_id) if product.category_id else None
    specs = product.specs or {}

    def spec(key: str) -> str:
        value = specs.get(key)
        if value in (None, ""):
            return T.EMPTY_VALUE
        return esc(svc.fmt_num(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else value)

    days = product.days or svc.DEFAULT_DAYS
    location = esc(f"{category.icon or '📍'} {category.title}") if category else T.EMPTY_VALUE
    common_kw = dict(
        title=esc(product.title),
        location=location,
        days=days,
        period=svc.period_label(days),
        price=rates.item_price(product),
        stock=product.stock if product.stock is not None else T.UNLIMITED,
        note=spec("location_note"),
        description=_dash(product.description),
        sold=await svc.plan_sales(session, product.id),
        state=T.STATE_ACTIVE if product.is_active else T.STATE_INACTIVE,
    )
    if svc.plan_type(specs) == svc.PTYPE_HOST:
        text = T.ADMIN_HOST_PLAN.format(
            panel=spec("host_panel"),
            webserver=spec("host_webserver"),
            cpu=spec("host_cpu"),
            ram=spec("host_ram"),
            disk=spec("host_disk"),
            disk_type=spec("host_disk_type"),
            bandwidth=spec("host_bandwidth"),
            domains=spec("host_domains"),
            subdomains=spec("host_subdomains"),
            databases=spec("host_databases"),
            email=spec("host_email"),
            ssl=T.YES if specs.get("host_ssl") else T.NO,
            backup=T.YES if specs.get("host_backup") else T.NO,
            cloudflare=T.YES if specs.get("host_cloudflare") else T.NO,
            dns=T.YES if specs.get("host_dns") else T.NO,
            dc=spec("datacenter"),
            **common_kw,
        )
        await render(event, app, _with_notice(notice, text), kb.admin_plan(product, _plan_buttons(True), os_pick=False))
        return
    text = T.ADMIN_PLAN.format(
        cpu=spec("cpu"),
        ram=spec("ram"),
        disk=spec("disk"),
        disk_type=spec("disk_type"),
        bandwidth=spec("bandwidth"),
        port=spec("port_speed"),
        dc=spec("datacenter"),
        dc_type=spec("datacenter_type"),
        virt=spec("virtualization"),
        ipv4=spec("ipv4"),
        ipv6=T.YES if specs.get("ipv6") else T.NO,
        **common_kw,
    )
    await render(event, app, _with_notice(notice, text), kb.admin_plan(product, _plan_buttons(False), os_pick=True))


@router.callback_query(kb.AxpCB.filter(F.action == "view"))
async def plan_view(call: CallbackQuery, callback_data: kb.AxpCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _show_plan(call, app, session, callback_data.id)


@router.callback_query(kb.AxpCB.filter(F.action == "add"))
async def plan_add(call: CallbackQuery, callback_data: kb.AxpCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    if not await svc.all_locations(session):
        await _alert(call, T.NEED_LOCATION_FIRST)
        return
    category = await svc.get_location(session, callback_data.id, active_only=False) if callback_data.id else None
    if category is not None:
        keys = [k for k in VPS_PLAN_KEYS if k != "category_id"]
        await _start_form(
            call, app, session, state, "plan_add", keys, ctx=0, back=kb.AxlCB(action="view", id=category.id), values={"category_id": category.id}
        )
        return
    await _start_form(call, app, session, state, "plan_add", list(VPS_PLAN_KEYS), ctx=0, back=kb.AxCB(action="plans"))


# =====================================================================================  host products


@router.callback_query(AdminCB.filter(F.section == "host"))
async def host_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _show_host_home(call, app, session)


async def _show_host_home(event: Event, app: App, session: AsyncSession, notice: str | None = None) -> None:
    plans = await svc.admin_host_plans(session)
    active = sum(1 for p in plans if p.is_active)
    text = T.ADMIN_HOST_HOME.format(total=len(plans), active=active)
    await render(event, app, _with_notice(notice, text), kb.admin_host_home(plans))


@router.callback_query(kb.AxCB.filter(F.action == "hostadd"))
async def host_add(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    if not await svc.all_locations(session):
        await _alert(call, T.NEED_LOCATION_FIRST)
        return
    # Same plan form, pre-seeded as a hosting product (its spec fields are injected by HOST_PLAN_KEYS).
    await _start_form(
        call, app, session, state, "host_plan_add", list(HOST_PLAN_KEYS), ctx=0,
        back=AdminCB(section="host"), values={"ptype": svc.PTYPE_HOST},
    )


@router.callback_query(kb.AxpCB.filter(F.action == "edit"))
async def plan_edit(call: CallbackQuery, callback_data: kb.AxpCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    product = await svc.get_admin_plan(session, callback_data.id)
    field = PLAN_FIELDS.get(callback_data.arg)
    if product is None or field is None:
        await _alert(call, T.PLAN_NOT_FOUND)
        return
    current = await _display(app, session, field, svc.plan_value(product, field.key))
    await _start_form(
        call, app, session, state, "plan_edit", [field.key], ctx=product.id, back=kb.AxpCB(action="view", id=product.id), current=current
    )


@router.callback_query(kb.AxpCB.filter(F.action == "toggle"))
async def plan_toggle(call: CallbackQuery, callback_data: kb.AxpCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    product = await svc.get_admin_plan(session, callback_data.id)
    if product is None:
        await _alert(call, T.PLAN_NOT_FOUND)
        return
    product.is_active = not product.is_active
    await session.commit()
    await _show_plan(call, app, session, product.id, notice=T.SAVED)


@router.callback_query(kb.AxpCB.filter(F.action == "dup"))
async def plan_duplicate(call: CallbackQuery, callback_data: kb.AxpCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    copy = await svc.duplicate_plan(session, callback_data.id)
    if copy is None:
        await _alert(call, T.PLAN_NOT_FOUND)
        return
    await session.commit()
    await _show_plan(call, app, session, copy.id, notice=T.PLAN_DUPLICATED)


@router.callback_query(kb.AxpCB.filter(F.action == "del"))
async def plan_delete(call: CallbackQuery, callback_data: kb.AxpCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    product = await svc.get_admin_plan(session, callback_data.id)
    if product is None:
        await _alert(call, T.PLAN_NOT_FOUND)
        return
    sold = await svc.plan_sales(session, product.id)
    text = T.PLAN_DELETE_CONFIRM.format(
        title=esc(product.title), warning=T.PLAN_DELETE_WARNING.format(count=sold) if sold else ""
    )
    await render(call, app, text, kb.confirm_delete(kb.AxpCB(action="delok", id=product.id), kb.AxpCB(action="view", id=product.id)))


@router.callback_query(kb.AxpCB.filter(F.action == "delok"))
async def plan_delete_ok(call: CallbackQuery, callback_data: kb.AxpCB, app: App, session: AsyncSession) -> None:
    product = await svc.get_admin_plan(session, callback_data.id)
    if product is None:
        await _show_plans(call, app, session, notice=T.PLAN_NOT_FOUND)
        return
    is_host = svc.plan_type(product) == svc.PTYPE_HOST
    category_id = product.category_id or 0
    await session.execute(delete(Product).where(Product.id == product.id).execution_options(synchronize_session=False))
    session.expunge(product)
    await session.commit()
    if is_host:
        await _show_host_home(call, app, session, notice=T.PLAN_DELETED)
    else:
        await _show_plans(call, app, session, category_id, notice=T.PLAN_DELETED)


async def _submit_plan_add(c: Ctx) -> None:
    if await svc.get_location(c.session, int(c.values.get("category_id") or 0), active_only=False) is None:
        await _show_plans(c.event, c.app, c.session, notice=T.LOCATION_NOT_FOUND)
        return
    product = await svc.create_plan(c.session, c.values)
    await c.session.commit()
    await _show_plan(c.event, c.app, c.session, product.id, notice=T.PLAN_CREATED)


async def _submit_plan_edit(c: Ctx) -> None:
    product = await svc.get_admin_plan(c.session, c.id)
    if product is None:
        await _show_plans(c.event, c.app, c.session, notice=T.PLAN_NOT_FOUND)
        return
    value = c.values.get(c.key)
    if c.key == "category_id" and await svc.get_location(c.session, int(value or 0), active_only=False) is None:
        await _show_plan(c.event, c.app, c.session, product.id, notice=T.LOCATION_NOT_FOUND)
        return
    if c.key == "description":
        value = value or ""
    svc.set_plan_value(product, c.key, value)
    await c.session.commit()
    await _show_plan(c.event, c.app, c.session, product.id, notice=T.SAVED)


# =====================================================================================  pending orders


@router.callback_query(kb.AxCB.filter(F.action == "pending"))
async def pending(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    services = await svc.pending_orders(session)
    if not services:
        await render(call, app, T.ADMIN_PENDING_EMPTY, kb.admin_pending([]))
        return
    lines = []
    for service in services:
        specs = svc.server_specs(service)
        if svc.is_host_service(service):
            lines.append(
                T.ADMIN_PENDING_HOST_LINE.format(
                    id=service.id,
                    plan=esc(specs.get("plan_title") or service.title),
                    flag=svc.flag_of(specs),
                    location=svc.location_name(specs),
                    panel=esc(specs.get("host_panel") or "هاست"),
                    date=jdatetime_str(service.created_at, app.config.tz),
                )
            )
        else:
            lines.append(
                T.ADMIN_PENDING_LINE.format(
                    id=service.id,
                    plan=esc(specs.get("plan_title") or service.title),
                    flag=svc.flag_of(specs),
                    location=svc.location_name(specs),
                    os=esc(svc.os_display(None, service.vps.os_version) if service.vps else T.EMPTY_VALUE),
                    date=jdatetime_str(service.created_at, app.config.tz),
                )
            )
    text = T.ADMIN_PENDING.format(count=len(services), lines="\n".join(lines))
    await render(call, app, text, kb.admin_pending(services))


# =====================================================================================  servers


@router.callback_query(kb.AxCB.filter(F.action == "servers"))
async def servers(call: CallbackQuery, callback_data: kb.AxCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _show_servers(call, app, session, max(0, callback_data.page))


async def _show_servers(event: Event, app: App, session: AsyncSession, page: int = 0, notice: str | None = None) -> None:
    rows, total = await svc.admin_server_list(session, offset=page * SERVERS_PAGE, limit=SERVERS_PAGE)
    text = T.ADMIN_SERVERS.format(count=total) if total else T.ADMIN_SERVERS_EMPTY
    more = total > (page + 1) * SERVERS_PAGE
    await render(event, app, _with_notice(notice, text), kb.admin_server_list(rows, page, more))


@router.callback_query(kb.AxCB.filter(F.action == "search"))
async def search(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminVpsSearch.query)
    await render(call, app, T.ADMIN_SEARCH, kb.cancel_to(kb.AxCB(action="servers")))


@router.message(AdminVpsSearch.query, _not_command)
async def search_input(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    query = (message.text or "").strip()
    if not query:
        await render(message, app, f"{T.E_TEXT}\n\n{T.ADMIN_SEARCH}", kb.cancel_to(kb.AxCB(action="servers")))
        return
    results = await svc.search_servers(session, to_en_digits(query)[:64])
    if not results:
        text = T.ADMIN_SEARCH_EMPTY.format(query=esc(fit(query, 64)))
        await render(message, app, f"{text}\n\n{T.ADMIN_SEARCH}", kb.cancel_to(kb.AxCB(action="servers")))
        return
    await state.clear()
    if len(results) == 1:
        await _show_server(message, app, session, results[0].id)
        return
    text = T.ADMIN_SEARCH_RESULTS.format(query=esc(fit(query, 64)), count=len(results))
    await render(message, app, text, kb.admin_search_results(results))


async def _server_text(app: App, session: AsyncSession, service: Service) -> str:
    tz = app.config.tz
    user = await session.get(User, service.user_id)
    specs = svc.server_specs(service)
    product = await svc.server_product(session, service)
    open_req = await svc.open_request(session, service.id)
    if service.expires_at is not None:
        expires = T.ADMIN_REMAINING.format(date=jdate(service.expires_at, tz), days=remaining_days(service.expires_at) or 0)
    else:
        expires = T.EMPTY_VALUE
    open_text = ""
    if open_req is not None:
        icon, action = svc.request_label(open_req)
        open_text = T.ADMIN_SERVER_OPEN.format(rid=open_req.id, action=f"{icon} {action}", status=T.REQ_STATUS[open_req.status])
    if svc.is_host_service(service):
        host = service.host
        password = svc.host_password(app, host)
        return T.ADMIN_HOST_SERVER.format(
            id=service.id,
            flag=svc.flag_of(specs),
            location=svc.location_name(specs),
            user=svc.user_display(user, service.user_id),
            user_id=service.user_id,
            plan=esc(specs.get("plan_title") or service.title),
            specs=esc(svc.spec_summary(specs)),
            status=T.STATUS.get(service.status, service.status),
            created=jdatetime_str(service.created_at, tz),
            expires=expires,
            price=money(service.price),
            renew=money(svc.renewal_price(product, service)),
            url=f"<code>{esc(host.panel_url)}</code>" if host and host.panel_url else T.EMPTY_VALUE,
            username=f"<code>{esc(host.username)}</code>" if host and host.username else T.EMPTY_VALUE,
            password=f"<code>{esc(password)}</code>" if password else T.EMPTY_VALUE,
            domain=f"<code>{esc(host.domain)}</code>" if host and host.domain else T.EMPTY_VALUE,
            note=_dash(host.admin_note if host else None),
            open=open_text,
        )
    server = service.vps
    password = svc.server_password(app, server)
    return T.ADMIN_SERVER.format(
        id=service.id,
        flag=svc.flag_of(specs),
        location=svc.location_name(specs),
        user=svc.user_display(user, service.user_id),
        user_id=service.user_id,
        plan=esc(specs.get("plan_title") or service.title),
        specs=esc(svc.spec_summary(specs)),
        dc=esc(svc.dc_text(specs)),
        status=T.STATUS.get(service.status, service.status),
        created=jdatetime_str(service.created_at, tz),
        expires=expires,
        price=money(service.price),
        renew=money(svc.renewal_price(product, service)),
        ip=(
            f"<code>{esc(server.ip_address)}</code>"
            if server and server.ip_address
            else (f"<code>{esc(service.host.domain)}</code>" if service and service.host and service.host.domain else T.EMPTY_VALUE)
        ),
        port=f"<code>{server.ssh_port}</code>" if server else T.EMPTY_VALUE,
        username=f"<code>{esc(server.username)}</code>" if server else T.EMPTY_VALUE,
        password=f"<code>{esc(password)}</code>" if password else T.EMPTY_VALUE,
        os=esc(svc.os_display(None, server.os_version) if server else T.EMPTY_VALUE),
        note=_dash(server.admin_note if server else None),
        open=open_text,
    )


async def _show_server(event: Event, app: App, session: AsyncSession, service_id: int, notice: str | None = None) -> None:
    service = await svc.get_server(session, service_id)
    if service is None:
        await _show_servers(event, app, session, notice=T.SERVER_ADMIN_NOT_FOUND)
        return
    if service.vps is not None:
        await session.refresh(service.vps)
    if service.host is not None:
        await session.refresh(service.host)
    back = kb.AxCB(action="pending") if service.status == ServiceStatus.PENDING.value else kb.AxCB(action="servers")
    text = await _server_text(app, session, service)
    await render(event, app, _with_notice(notice, text), kb.admin_server(service, back))


@router.callback_query(kb.AxsCB.filter(F.action == "view"))
async def server_view(call: CallbackQuery, callback_data: kb.AxsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _show_server(call, app, session, callback_data.id)


@router.callback_query(kb.AxsCB.filter(F.action == "deliver"))
async def deliver_start(call: CallbackQuery, callback_data: kb.AxsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    service = await svc.get_server(session, callback_data.id)
    if service is None:
        await _alert(call, T.SERVER_ADMIN_NOT_FOUND)
        return
    if service.status in (ServiceStatus.CANCELLED.value, ServiceStatus.FAILED.value):
        await _alert(call, T.ORDER_CANCELLED_ALERT)
        return
    if service.status != ServiceStatus.PENDING.value or svc.is_delivered(service):
        await _alert(call, T.ALREADY_DELIVERED)
        return

    # Check if this is a hosting service
    if service.host is not None:
        await _start_form(
            call, app, session, state, "deliver_host", list(HOST_DELIVER_KEYS), ctx=service.id, back=kb.AxsCB(action="view", id=service.id)
        )
    else:
        await _start_form(
            call, app, session, state, "deliver", list(DELIVER_KEYS), ctx=service.id, back=kb.AxsCB(action="view", id=service.id)
        )


async def _submit_deliver(c: Ctx) -> None:
    try:
        service = await svc.deliver_server(
            c.session,
            c.app,
            service_id=c.id,
            ip=c.values["ip_address"],
            port=int(c.values["ssh_port"]),
            username=c.values["username"],
            password=c.values["password"],
            note=c.values.get("note"),
        )
    except svc.VpsError as exc:
        notice = {"delivered": T.ALREADY_DELIVERED, "cancelled": T.ORDER_CANCELLED_ALERT}.get(exc.code, T.SERVER_ADMIN_NOT_FOUND)
        await _show_server(c.event, c.app, c.session, c.id, notice=notice)
        return
    await c.session.commit()
    await safe_send(
        c.bot, service.user_id, svc.delivered_text(c.app, service, c.values["password"]), kb.notify_server(service.id)
    )
    await _show_server(c.event, c.app, c.session, service.id, notice=T.DELIVERED_ADMIN.format(id=service.id))


async def _submit_deliver_host(c: Ctx) -> None:
    try:
        service = await svc.deliver_host(
            c.session,
            c.app,
            service_id=c.id,
            panel_url=c.values["panel_url"],
            username=c.values["username"],
            password=c.values["password"],
            domain=c.values.get("domain"),
            note=c.values.get("note"),
        )
    except svc.VpsError as exc:
        notice = {"delivered": T.ALREADY_DELIVERED, "cancelled": T.ORDER_CANCELLED_ALERT}.get(exc.code, T.SERVER_ADMIN_NOT_FOUND)
        await _show_server(c.event, c.app, c.session, c.id, notice=notice)
        return
    await c.session.commit()
    await safe_send(
        c.bot, service.user_id, svc.host_delivered_text(c.app, service, c.values["password"]), kb.notify_server(service.id, is_host=True)
    )
    await _show_server(c.event, c.app, c.session, service.id, notice=T.HOST_DELIVERED_ADMIN.format(id=service.id))


@router.callback_query(kb.AxsCB.filter(F.action == "edit"))
async def server_edit(call: CallbackQuery, callback_data: kb.AxsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    service = await svc.get_server(session, callback_data.id)
    if service is None:
        await _alert(call, T.SERVER_ADMIN_NOT_FOUND)
        return
    if not svc.is_delivered(service):
        await _alert(call, T.NOT_DELIVERED_YET)
        return
    if svc.is_host_service(service):
        field = HOST_FIELDS.get(callback_data.arg)
        host = service.host
        if field is None or host is None:
            await _alert(call, T.SERVER_ADMIN_NOT_FOUND)
            return
        current_value = {"note": host.admin_note, "password": None}.get(field.key, getattr(host, field.key, None))
        current = None if field.secret else await _display(app, session, field, current_value)
        await _start_form(
            call, app, session, state, "host_edit", [field.key], ctx=service.id, back=kb.AxsCB(action="view", id=service.id), current=current
        )
        return
    field = SRV_FIELDS.get(callback_data.arg)
    server = service.vps
    if field is None or server is None:
        await _alert(call, T.SERVER_ADMIN_NOT_FOUND)
        return
    current_value = {"note": server.admin_note, "password": None}.get(field.key, getattr(server, field.key, None))
    current = None if field.secret else await _display(app, session, field, current_value)
    await _start_form(
        call, app, session, state, "srv_edit", [field.key], ctx=service.id, back=kb.AxsCB(action="view", id=service.id), current=current
    )


async def _submit_srv_edit(c: Ctx) -> None:
    value = c.values.get(c.key)
    try:
        service = await svc.update_server_field(c.session, c.app, service_id=c.id, key=c.key, value=value)
    except svc.VpsError:
        await _show_servers(c.event, c.app, c.session, notice=T.SERVER_ADMIN_NOT_FOUND)
        return
    await c.session.commit()
    if c.key in ("ip_address", "ssh_port", "username", "password", "panel_url", "domain") and service.status in (
        ServiceStatus.ACTIVE.value,
        ServiceStatus.EXPIRED.value,
    ):
        await safe_send(
            c.bot,
            service.user_id,
            svc.login_updated_text(c.app, service),
            kb.notify_server(service.id, is_host=svc.is_host_service(service)),
        )
    await _show_server(c.event, c.app, c.session, service.id, notice=T.SAVED)


@router.callback_query(kb.AxsCB.filter(F.action == "status"))
async def server_status(call: CallbackQuery, callback_data: kb.AxsCB, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    allowed = {s.value: s for s in (ServiceStatus.ACTIVE, ServiceStatus.SUSPENDED, ServiceStatus.EXPIRED)}
    target = allowed.get(callback_data.arg)
    if target is None:
        await _alert(call, common.NOT_FOUND)
        return
    try:
        service, changed = await svc.set_server_status(session, service_id=callback_data.id, status=target)
    except svc.VpsError as exc:
        await _alert(call, {"needs_extend": T.STATUS_NEEDS_EXTEND, "not_delivered": T.NOT_DELIVERED_YET}.get(exc.code, T.SERVER_ADMIN_NOT_FOUND))
        return
    if not changed:
        await _alert(call, T.STATUS_SAME)
        return
    await session.commit()
    await safe_send(bot, service.user_id, T.USER_STATUS_CHANGED[target.value].format(id=service.id), kb.notify_server(service.id))
    await _show_server(call, app, session, service.id, notice=T.STATUS_CHANGED)


@router.callback_query(kb.AxsCB.filter(F.action == "extend"))
async def server_extend(call: CallbackQuery, callback_data: kb.AxsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    service = await svc.get_server(session, callback_data.id)
    if service is None:
        await _alert(call, T.SERVER_ADMIN_NOT_FOUND)
        return
    if service.status == ServiceStatus.PENDING.value or not svc.is_delivered(service):
        await _alert(call, T.NOT_DELIVERED_YET)
        return
    await _start_form(call, app, session, state, "extend", ["days"], ctx=service.id, back=kb.AxsCB(action="view", id=service.id))


async def _submit_extend(c: Ctx) -> None:
    days = int(c.values["days"])
    try:
        service = await svc.extend_server(c.session, service_id=c.id, days=days)
    except svc.VpsError:
        await _show_server(c.event, c.app, c.session, c.id, notice=T.NOT_DELIVERED_YET)
        return
    await c.session.commit()
    date = jdate(service.expires_at, c.app.config.tz)
    await safe_send(c.bot, service.user_id, T.EXTENDED_USER.format(id=service.id, days=days, date=date), kb.notify_server(service.id))
    await _show_server(c.event, c.app, c.session, service.id, notice=T.EXTENDED_ADMIN.format(id=service.id, days=days, date=date))


@router.callback_query(kb.AxsCB.filter(F.action == "reqs"))
async def server_requests(call: CallbackQuery, callback_data: kb.AxsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    service = await svc.get_server(session, callback_data.id)
    if service is None:
        await _alert(call, T.SERVER_ADMIN_NOT_FOUND)
        return
    requests = await svc.server_requests(session, service.id)
    if not requests:
        text = T.ADMIN_REQUESTS_SERVER_EMPTY.format(id=service.id)
    else:
        text = T.ADMIN_REQUESTS_SERVER.format(id=service.id, lines="\n".join(_request_line(app, r) for r in requests))
    await render(call, app, text, kb.admin_server_requests(service.id, requests))


@router.callback_query(kb.AxsCB.filter(F.action == "del"))
async def server_delete(call: CallbackQuery, callback_data: kb.AxsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    service = await svc.get_server(session, callback_data.id)
    if service is None:
        await _alert(call, T.SERVER_ADMIN_NOT_FOUND)
        return
    await render(
        call,
        app,
        T.SERVER_DELETE_CONFIRM.format(id=service.id),
        kb.confirm_delete(kb.AxsCB(action="delok", id=service.id), kb.AxsCB(action="view", id=service.id)),
    )


@router.callback_query(kb.AxsCB.filter(F.action == "delok"))
async def server_delete_ok(call: CallbackQuery, callback_data: kb.AxsCB, app: App, session: AsyncSession) -> None:
    service = await svc.get_server(session, callback_data.id)
    if service is None:
        await _show_servers(call, app, session, notice=T.SERVER_ADMIN_NOT_FOUND)
        return
    # Core DELETE: the database cascades to vps_servers / vps_requests and nulls invoice links.
    await session.execute(delete(Service).where(Service.id == service.id).execution_options(synchronize_session=False))
    await session.commit()
    session.expunge_all()
    await _show_servers(call, app, session, notice=T.SERVER_DELETED.format(id=callback_data.id))


@router.callback_query(kb.AxsCB.filter(F.action == "refund"))
async def server_refund(call: CallbackQuery, callback_data: kb.AxsCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    service = await svc.get_server(session, callback_data.id)
    if service is None:
        await _alert(call, T.SERVER_ADMIN_NOT_FOUND)
        return
    if service.status != ServiceStatus.PENDING.value or svc.is_delivered(service):
        await _alert(call, T.REFUND_NOT_PENDING)
        return
    amount = await svc.purchase_amount(session, service.id)
    await render(
        call,
        app,
        T.REFUND_CONFIRM.format(id=service.id, amount=money(amount)),
        kb.confirm_delete(
            kb.AxsCB(action="refundok", id=service.id), kb.AxsCB(action="view", id=service.id), label=T.BTN_REFUND_CONFIRM
        ),
    )


@router.callback_query(kb.AxsCB.filter(F.action == "refundok"))
async def server_refund_ok(call: CallbackQuery, callback_data: kb.AxsCB, app: App, session: AsyncSession, bot: Bot) -> None:
    try:
        service, refund_invoice = await svc.refund_order(session, service_id=callback_data.id, admin_id=call.from_user.id)
    except svc.VpsError:
        await _alert(call, T.REFUND_NOT_PENDING)
        await _show_server(call, app, session, callback_data.id)
        return
    await session.commit()
    amount = money(refund_invoice.amount if refund_invoice else 0)
    await safe_send(
        bot,
        service.user_id,
        T.REFUND_USER.format(id=service.id, amount=amount, code=refund_invoice.code if refund_invoice else T.EMPTY_VALUE),
    )
    await _show_server(call, app, session, service.id, notice=T.REFUND_DONE.format(id=service.id, amount=amount))


# =====================================================================================  requests


def _request_line(app: App, request: VpsRequest) -> str:
    return T.ADMIN_REQUEST_LINE.format(
        icon=T.REQ_STATUS_ICON.get(request.status, "•"),
        rid=request.id,
        action=T.ACTION.get(request.action, request.action),
        id=request.service_id,
        date=jdatetime_str(request.created_at, app.config.tz),
    )


@router.callback_query(kb.AxCB.filter(F.action == "reqs"))
async def requests_home(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _show_requests_home(call, app, session)


async def _show_requests_home(event: Event, app: App, session: AsyncSession, notice: str | None = None) -> None:
    counts = await svc.request_counts(session)
    text = T.ADMIN_REQUESTS.format(
        pending=counts[RequestStatus.PENDING.value],
        in_progress=counts[RequestStatus.IN_PROGRESS.value],
        done=counts[RequestStatus.DONE.value],
        rejected=counts[RequestStatus.REJECTED.value],
    )
    await render(event, app, _with_notice(notice, text), kb.admin_requests_home(counts))


@router.callback_query(kb.AxCB.filter(F.action == "rlist"))
async def requests_list(call: CallbackQuery, callback_data: kb.AxCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    status = callback_data.arg
    if status not in {s.value for s in RequestStatus}:
        await _show_requests_home(call, app, session)
        return
    page = max(0, callback_data.page)
    rows = await svc.admin_request_list(session, status, offset=page * REQUESTS_PAGE, limit=REQUESTS_PAGE + 1)
    items, more = rows[:REQUESTS_PAGE], len(rows) > REQUESTS_PAGE
    label = T.REQ_STATUS.get(status, status)
    if not items:
        text = T.ADMIN_REQUESTS_LIST_EMPTY.format(filter=label)
    else:
        text = T.ADMIN_REQUESTS_LIST.format(filter=label, lines="\n".join(_request_line(app, r) for r in items))
    await render(call, app, text, kb.admin_request_list(items, status, page, more))


async def _load_request(session: AsyncSession, request_id: int) -> VpsRequest | None:
    return (
        await session.execute(
            select(VpsRequest).where(VpsRequest.id == request_id).execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _show_request(event: Event, app: App, session: AsyncSession, request_id: int, notice: str | None = None) -> None:
    request = await _load_request(session, request_id)
    if request is None:
        await _show_requests_home(event, app, session, notice=T.REQUEST_NOT_FOUND)
        return
    tz = app.config.tz
    service = await svc.get_server(session, request.service_id)
    user = await session.get(User, request.user_id)
    specs = svc.server_specs(service) if service else {}
    server = service.vps if service else None
    icon, action = svc.request_label(request)
    handled = ""
    if request.handled_at:
        handled = T.ADMIN_REQUEST_HANDLED.format(admin=request.handled_by or T.EMPTY_VALUE, date=jdatetime_str(request.handled_at, tz))
    text = T.ADMIN_REQUEST.format(
        rid=request.id,
        icon=icon,
        action=action,
        os=T.ADMIN_REQUEST_OS.format(os=esc(svc.os_display(None, request.os_version)), current=esc(svc.os_display(None, server.os_version) if server else "—"))
        if request.os_version
        else "",
        status=T.REQ_STATUS.get(request.status, request.status),
        created=jdatetime_str(request.created_at, tz),
        handled=handled,
        id=request.service_id,
        flag=svc.flag_of(specs),
        location=svc.location_name(specs),
        specs=esc(svc.spec_summary(specs)),
        ip=(
            f"<code>{esc(server.ip_address)}</code>"
            if server and server.ip_address
            else (f"<code>{esc(service.host.domain)}</code>" if service and service.host and service.host.domain else T.EMPTY_VALUE)
        ),
        port=server.ssh_port if server else T.EMPTY_VALUE,
        current_os=esc(svc.os_display(None, server.os_version) if server else T.EMPTY_VALUE),
        server_status=T.STATUS.get(service.status, service.status) if service else T.EMPTY_VALUE,
        user=svc.user_display(user, request.user_id),
        user_id=request.user_id,
        photo=T.ADMIN_REQUEST_PHOTO if request.file_id else "",
        details=T.ADMIN_REQUEST_DETAILS.format(details=esc(fit(request.details, 2000))) if request.details else "",
        notes=T.ADMIN_REQUEST_NOTES.format(notes=esc(request.admin_note[-1500:])) if request.admin_note else "",
    )
    await render(event, app, _with_notice(notice, text), kb.admin_request_actions(request))


@router.callback_query(kb.AxrCB.filter(F.action == "view"))
async def request_view(call: CallbackQuery, callback_data: kb.AxrCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _show_request(call, app, session, callback_data.id)


@router.callback_query(kb.AxrCB.filter(F.action == "photo"))
async def request_photo(call: CallbackQuery, callback_data: kb.AxrCB, app: App, session: AsyncSession) -> None:
    request = await session.get(VpsRequest, callback_data.id)
    if request is None or not request.file_id:
        await _alert(call, T.REQUEST_NOT_FOUND)
        return
    await render(call, app, T.REQUEST_PHOTO_CAPTION.format(rid=request.id), kb.admin_photo_back(request.id), photo=request.file_id)


def _user_request_texts(request: VpsRequest) -> dict[str, Any]:
    icon, action = svc.request_label(request)
    return {"rid": request.id, "icon": icon, "action": action, "id": request.service_id}


@router.callback_query(kb.AxrCB.filter(F.action == "prog"))
async def request_progress(call: CallbackQuery, callback_data: kb.AxrCB, app: App, session: AsyncSession, state: FSMContext, bot: Bot) -> None:
    await state.clear()
    request = await svc.start_request(session, request_id=callback_data.id, admin_id=call.from_user.id)
    if request is None:
        await _alert(call, T.REQUEST_STATE_CHANGED)
        await _show_request(call, app, session, callback_data.id)
        return
    await session.commit()
    await safe_send(
        bot, request.user_id, T.USER_REQ_IN_PROGRESS.format(**_user_request_texts(request)), kb.notify_request(request.service_id, request.id)
    )
    await _show_request(call, app, session, request.id, notice=T.REQUEST_MARKED_PROGRESS)


async def _open_request_or_alert(call: CallbackQuery, app: App, session: AsyncSession, request_id: int, *, allow_closed: bool = False) -> VpsRequest | None:
    request = await _load_request(session, request_id)
    if request is None:
        await _alert(call, T.REQUEST_NOT_FOUND)
        return None
    if request.status == RequestStatus.CANCELLED.value or (not allow_closed and request.status not in svc.OPEN_STATUSES):
        await _alert(call, T.REQUEST_STATE_CHANGED)
        await _show_request(call, app, session, request.id)
        return None
    return request


@router.callback_query(kb.AxrCB.filter(F.action == "done"))
async def request_done(call: CallbackQuery, callback_data: kb.AxrCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    request = await _open_request_or_alert(call, app, session, callback_data.id)
    if request is None:
        await state.clear()
        return
    keys = ["password", "note"] if request.action == VpsAction.REBUILD.value else ["note"]
    await _start_form(call, app, session, state, "req_done", keys, ctx=request.id, back=kb.AxrCB(action="view", id=request.id))


@router.callback_query(kb.AxrCB.filter(F.action == "rej"))
async def request_reject(call: CallbackQuery, callback_data: kb.AxrCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    request = await _open_request_or_alert(call, app, session, callback_data.id)
    if request is None:
        await state.clear()
        return
    await _start_form(call, app, session, state, "req_reject", ["reason"], ctx=request.id, back=kb.AxrCB(action="view", id=request.id))


@router.callback_query(kb.AxrCB.filter(F.action == "reply"))
async def request_reply(call: CallbackQuery, callback_data: kb.AxrCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    request = await _open_request_or_alert(call, app, session, callback_data.id, allow_closed=True)
    if request is None:
        await state.clear()
        return
    await _start_form(call, app, session, state, "req_reply", ["reply"], ctx=request.id, back=kb.AxrCB(action="view", id=request.id))


async def _submit_req_done(c: Ctx) -> None:
    note, password = c.values.get("note"), c.values.get("password")
    request = await svc.finish_request(
        c.session, c.app, request_id=c.id, admin_id=c.admin_id, status=RequestStatus.DONE, note=note, password=password
    )
    if request is None:
        await _show_request(c.event, c.app, c.session, c.id, notice=T.REQUEST_STATE_CHANGED)
        return
    await c.session.commit()
    info = _user_request_texts(request)
    note_text = T.USER_NOTE.format(note=esc(note)) if note else ""
    service = await svc.get_server(c.session, request.service_id)
    if request.action == VpsAction.REBUILD.value and service is not None and service.vps is not None:
        server = service.vps
        text = T.USER_REQ_DONE_REBUILD.format(
            **info,
            os=esc(svc.os_display(None, server.os_version)),
            ip=esc(server.ip_address),
            user=esc(server.username),
            password=esc(password or svc.server_password(c.app, server)),
            ssh=esc(svc.ssh_command(server.username, server.ip_address or "", server.ssh_port)),
            note=note_text,
        )
    else:
        text = T.USER_REQ_DONE.format(**info, note=note_text)
    await safe_send(c.bot, request.user_id, text, kb.notify_request(request.service_id, request.id))
    await _show_request(c.event, c.app, c.session, request.id, notice=T.REQUEST_MARKED_DONE.format(rid=request.id))


async def _submit_req_reject(c: Ctx) -> None:
    reason = c.values.get("reason")
    request = await svc.finish_request(
        c.session, c.app, request_id=c.id, admin_id=c.admin_id, status=RequestStatus.REJECTED, note=reason
    )
    if request is None:
        await _show_request(c.event, c.app, c.session, c.id, notice=T.REQUEST_STATE_CHANGED)
        return
    await c.session.commit()
    note_text = T.USER_REASON.format(note=esc(reason)) if reason else ""
    await safe_send(
        c.bot,
        request.user_id,
        T.USER_REQ_REJECTED.format(**_user_request_texts(request), note=note_text),
        kb.notify_request(request.service_id, request.id),
    )
    await _show_request(c.event, c.app, c.session, request.id, notice=T.REQUEST_MARKED_REJECTED.format(rid=request.id))


async def _submit_req_reply(c: Ctx) -> None:
    text = c.values["reply"]
    request = await svc.reply_request(c.session, c.app, request_id=c.id, admin_id=c.admin_id, text=text)
    if request is None:
        await _show_request(c.event, c.app, c.session, c.id, notice=T.REQUEST_STATE_CHANGED)
        return
    await c.session.commit()
    await safe_send(
        c.bot,
        request.user_id,
        T.USER_REQ_REPLY.format(**_user_request_texts(request), text=esc(text)),
        kb.notify_request(request.service_id, request.id),
    )
    await _show_request(c.event, c.app, c.session, request.id, notice=T.REQUEST_REPLIED)


SUBMITTERS: dict[str, Callable[[Ctx], Awaitable[None]]] = {
    "loc_add": _submit_loc_add,
    "loc_edit": _submit_loc_edit,
    "plan_add": _submit_plan_add,
    "host_plan_add": _submit_plan_add,
    "plan_edit": _submit_plan_edit,
    "deliver": _submit_deliver,
    "deliver_host": _submit_deliver_host,
    "srv_edit": _submit_srv_edit,
    "host_edit": _submit_srv_edit,
    "extend": _submit_extend,
    "req_done": _submit_req_done,
    "req_reject": _submit_req_reject,
    "req_reply": _submit_req_reply,
}

# =====================================================================================  per-plan OS allow-list


async def _show_plan_os(call: CallbackQuery, app: App, session: AsyncSession, product_id: int, notice: str | None = None) -> None:
    product = await session.get(Product, product_id)
    if product is None:
        await _show_plans(call, app, session, notice=T.PLAN_NOT_FOUND) if False else await call.answer(T.PLAN_NOT_FOUND, show_alert=True)
        return
    options = await svc.os_options(app, enabled_only=True)
    selected = svc.plan_os_tokens(product)
    summary = T.ADMIN_PLAN_OS_SUMMARY_ALL if not selected else T.ADMIN_PLAN_OS_SUMMARY_PICKED.format(count=len(selected))
    text = T.ADMIN_PLAN_OS.format(title=esc(product.title), summary=summary)
    if notice:
        text = f"{notice}\n\n{text}"
    await render(call, app, text, kb.admin_plan_os_pick(product, options, selected))


@router.callback_query(kb.AxpCB.filter(F.action == "os"))
async def plan_os(call: CallbackQuery, callback_data: kb.AxpCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _show_plan_os(call, app, session, callback_data.id)


@router.callback_query(kb.AxpCB.filter(F.action == "ostog"))
async def plan_os_toggle(call: CallbackQuery, callback_data: kb.AxpCB, app: App, session: AsyncSession) -> None:
    product = await session.get(Product, callback_data.id)
    if product is None:
        await call.answer(T.PLAN_NOT_FOUND, show_alert=True)
        return
    token = callback_data.arg
    options = await svc.os_options(app, enabled_only=True)
    if token not in {o["token"] for o in options}:
        await call.answer(T.ADMIN_OS_NOT_FOUND, show_alert=True)
        return
    selected = svc.plan_os_tokens(product)
    # "all mode" (empty list) means every token is implicitly ON: toggling one off means switching to an explicit
    # list that holds every OTHER token.
    if not selected:
        selected = [o["token"] for o in options if o["token"] != token]
    elif token in selected:
        selected = [t for t in selected if t != token]
    else:
        selected = selected + [token]
    specs = dict(product.specs or {})
    specs["os_tokens"] = selected
    product.specs = specs
    await session.commit()
    await _show_plan_os(call, app, session, product.id, notice=T.ADMIN_PLAN_OS_SAVED)


@router.callback_query(kb.AxpCB.filter(F.action == "osall"))
async def plan_os_all(call: CallbackQuery, callback_data: kb.AxpCB, app: App, session: AsyncSession) -> None:
    product = await session.get(Product, callback_data.id)
    if product is None:
        await call.answer(T.PLAN_NOT_FOUND, show_alert=True)
        return
    specs = dict(product.specs or {})
    specs.pop("os_tokens", None)
    product.specs = specs
    await session.commit()
    await _show_plan_os(call, app, session, product.id, notice=T.ADMIN_PLAN_OS_RESET)


# =====================================================================================  OS options


_FAMILY_LABELS = {
    svc.OS_FAMILY_UBUNTU: "🐧 Ubuntu Linux",
    svc.OS_FAMILY_WINDOWS: "🪟 Windows Server",
    svc.OS_FAMILY_DEBIAN: "🌀 Debian",
}


def _family_label(family: str) -> str:
    return _FAMILY_LABELS.get(family, family or "—")


def _suggest_label(family: str, version: str) -> str:
    if family == svc.OS_FAMILY_UBUNTU:
        return f"Ubuntu {version}" + (" LTS" if svc.is_lts(version) else "")
    if family == svc.OS_FAMILY_WINDOWS:
        return f"Windows Server {version}"
    if family == svc.OS_FAMILY_DEBIAN:
        return f"Debian {version}"
    return version


def _valid_version(raw: str) -> bool:
    raw = (raw or "").strip()
    return bool(raw) and len(raw) <= 20 and all(c.isalnum() or c in ".-_" for c in raw)


def _render_os_list(options: list[dict]) -> str:
    if not options:
        return T.ADMIN_OS_EMPTY
    lines = [
        T.ADMIN_OS_LINE.format(
            state=T.ADMIN_OS_STATE_ON if o["enabled"] else T.ADMIN_OS_STATE_OFF,
            label=esc(o["label"]),
        )
        for o in options
    ]
    return T.ADMIN_OS_HOME.format(lines="\n".join(lines))


def _render_os_item(opt: dict) -> str:
    return T.ADMIN_OS_ITEM.format(
        label=esc(opt["label"]),
        description=esc(opt["description"]) if opt["description"] else T.ADMIN_OS_ITEM_NO_DESC,
        token=esc(opt["token"]),
        family=esc(_family_label(opt["family"])),
        version=esc(opt["version"] or "—"),
        state=T.ADMIN_OS_STATE_ACTIVE if opt["enabled"] else T.ADMIN_OS_STATE_INACTIVE,
    )


@router.callback_query(kb.AxoCB.filter(F.action == "list"))
async def os_list(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    options = await svc.os_options(app)
    await render(call, app, _render_os_list(options), kb.admin_oses(options))


@router.callback_query(kb.AxoCB.filter(F.action == "item"))
async def os_item(call: CallbackQuery, callback_data: kb.AxoCB, app: App, state: FSMContext) -> None:
    await state.clear()
    options = await svc.os_options(app)
    opt = next((o for o in options if o["token"] == callback_data.token), None)
    if opt is None:
        await call.answer(T.ADMIN_OS_NOT_FOUND, show_alert=True)
        await render(call, app, _render_os_list(options), kb.admin_oses(options))
        return
    await render(call, app, _render_os_item(opt), kb.admin_os_item(opt))


@router.callback_query(kb.AxoCB.filter(F.action == "toggle"))
async def os_toggle(call: CallbackQuery, callback_data: kb.AxoCB, app: App) -> None:
    options = await svc.os_options(app)
    opt = next((o for o in options if o["token"] == callback_data.token), None)
    if opt is None:
        await call.answer(T.ADMIN_OS_NOT_FOUND, show_alert=True)
        return
    opt["enabled"] = not opt["enabled"]
    await svc.save_os_options(app, options)
    await call.answer(T.ADMIN_OS_ENABLED if opt["enabled"] else T.ADMIN_OS_DISABLED)
    await render(call, app, _render_os_item(opt), kb.admin_os_item(opt))


@router.callback_query(kb.AxoCB.filter(F.action == "del"))
async def os_del(call: CallbackQuery, callback_data: kb.AxoCB, app: App) -> None:
    options = await svc.os_options(app)
    opt = next((o for o in options if o["token"] == callback_data.token), None)
    if opt is None:
        await call.answer(T.ADMIN_OS_NOT_FOUND, show_alert=True)
        return
    await render(call, app, T.ADMIN_OS_DEL_CONFIRM.format(label=esc(opt["label"])), kb.admin_os_del(opt["token"]))


@router.callback_query(kb.AxoCB.filter(F.action == "delok"))
async def os_delok(call: CallbackQuery, callback_data: kb.AxoCB, app: App) -> None:
    options = [o for o in await svc.os_options(app) if o["token"] != callback_data.token]
    await svc.save_os_options(app, options)
    await call.answer(T.ADMIN_OS_DELETED)
    await render(call, app, _render_os_list(options), kb.admin_oses(options))


@router.callback_query(kb.AxoCB.filter(F.action == "add"))
async def os_add(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(AdminVpsOs.version)  # reserved; keyboards drive the picker below
    await render(call, app, T.ADMIN_OS_ADD_FAMILY, kb.admin_os_family_pick())


@router.callback_query(kb.AxoCB.filter(F.action == "family"))
async def os_add_family(call: CallbackQuery, callback_data: kb.AxoCB, app: App, state: FSMContext) -> None:
    family = callback_data.arg or svc.OS_FAMILY_UBUNTU
    await state.set_state(AdminVpsOs.version)
    await state.update_data(family=family)
    await render(call, app, T.ADMIN_OS_ADD_VERSION, kb.admin_os_add_back())


@router.message(AdminVpsOs.version)
async def os_add_version(message: Message, app: App, state: FSMContext) -> None:
    raw = to_en_digits((message.text or "").strip())
    if not _valid_version(raw):
        await render(message, app, f"{T.E_OS_VERSION}\n\n{T.ADMIN_OS_ADD_VERSION}", kb.admin_os_add_back())
        return
    data = await state.get_data()
    family = data.get("family") or svc.OS_FAMILY_UBUNTU
    await state.update_data(version=raw)
    await state.set_state(AdminVpsOs.label)
    suggestion = _suggest_label(family, raw)
    await render(message, app, T.ADMIN_OS_ADD_LABEL.format(suggestion=esc(suggestion)), kb.admin_os_add_back())


@router.message(AdminVpsOs.label)
async def os_add_label(message: Message, app: App, state: FSMContext) -> None:
    label = (message.text or "").strip()
    if not (2 <= len(label) <= 80):
        await render(message, app, f"{T.E_OS_LABEL}\n\n{T.ADMIN_OS_ADD_LABEL.format(suggestion='')}", kb.admin_os_add_back())
        return
    await state.update_data(label=label)
    await state.set_state(AdminVpsOs.description)
    await render(message, app, T.ADMIN_OS_ADD_DESCRIPTION, kb.admin_os_add_back())


@router.message(AdminVpsOs.description)
async def os_add_description(message: Message, app: App, state: FSMContext) -> None:
    text = (message.text or "").strip()
    description = "" if text in ("-", "ـ", "none", "") else text
    data = await state.get_data()
    family = data.get("family") or svc.OS_FAMILY_UBUNTU
    version = data.get("version") or ""
    label = data.get("label") or _suggest_label(family, version)
    token = svc._os_token(family, version)
    options = await svc.os_options(app)
    if any(o["token"] == token for o in options):
        await render(message, app, f"{T.ADMIN_OS_DUPLICATE}\n\n{_render_os_list(options)}", kb.admin_oses(options))
        await state.clear()
        return
    options.append(
        {"token": token, "family": family, "version": version, "label": label, "description": description, "enabled": True}
    )
    await svc.save_os_options(app, options)
    await state.clear()
    await render(message, app, f"{T.ADMIN_OS_ADDED}\n\n{_render_os_list(options)}", kb.admin_oses(options))


@router.callback_query(kb.AxoCB.filter(F.action == "editl"))
async def os_edit_label(call: CallbackQuery, callback_data: kb.AxoCB, app: App, state: FSMContext) -> None:
    await state.set_state(AdminVpsOs.edit_label)
    await state.update_data(edit_token=callback_data.token)
    await render(call, app, T.ADMIN_OS_EDIT_LABEL, kb.admin_os_add_back())


@router.message(AdminVpsOs.edit_label)
async def os_edit_label_save(message: Message, app: App, state: FSMContext) -> None:
    label = (message.text or "").strip()
    if not (2 <= len(label) <= 80):
        await render(message, app, T.E_OS_LABEL, kb.admin_os_add_back())
        return
    data = await state.get_data()
    options = await svc.os_options(app)
    for opt in options:
        if opt["token"] == data.get("edit_token"):
            opt["label"] = label
            break
    await svc.save_os_options(app, options)
    await state.clear()
    opt = next((o for o in options if o["token"] == data.get("edit_token")), None)
    if opt is None:
        await render(message, app, _render_os_list(options), kb.admin_oses(options))
    else:
        await render(message, app, f"{T.ADMIN_OS_UPDATED}\n\n{_render_os_item(opt)}", kb.admin_os_item(opt))


@router.callback_query(kb.AxoCB.filter(F.action == "editd"))
async def os_edit_desc(call: CallbackQuery, callback_data: kb.AxoCB, app: App, state: FSMContext) -> None:
    await state.set_state(AdminVpsOs.edit_description)
    await state.update_data(edit_token=callback_data.token)
    await render(call, app, T.ADMIN_OS_EDIT_DESC, kb.admin_os_add_back())


@router.message(AdminVpsOs.edit_description)
async def os_edit_desc_save(message: Message, app: App, state: FSMContext) -> None:
    text = (message.text or "").strip()
    description = "" if text in ("-", "ـ", "none") else text
    data = await state.get_data()
    options = await svc.os_options(app)
    for opt in options:
        if opt["token"] == data.get("edit_token"):
            opt["description"] = description
            break
    await svc.save_os_options(app, options)
    await state.clear()
    opt = next((o for o in options if o["token"] == data.get("edit_token")), None)
    if opt is None:
        await render(message, app, _render_os_list(options), kb.admin_oses(options))
    else:
        await render(message, app, f"{T.ADMIN_OS_UPDATED}\n\n{_render_os_item(opt)}", kb.admin_os_item(opt))


__all__ = ["router"]
