"""VPN panels (section='panels').

* List / detail / toggle / delete (refused while live services use the panel).
* Add-panel FSM: name -> type -> address -> username -> password -> API token (skip) -> Sub URL (skip)
  -> SSL verification -> connect & fetch inbounds -> inbound selection (toggle buttons; 3x-ui also by
  typing IDs one by one when the panel is unreachable) -> summary -> save.
  Secrets are encrypted right away (also inside the FSM data) and the admin's messages are deleted.
* Edit one field (same validation), SSL toggle, re-fetch inbounds, test connection.
* Panel status: every active panel at once (fetched concurrently with a timeout) and a detailed
  per-panel screen (CPU / RAM / disk bars, uptime, users, traffic, bot-side accounts).

Owner: feature B3.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import PanelType, ServiceStatus
from app.db.models import Category, Panel, Product, ResellerAccount, Service, VpnAccount
from app.filters import IsAdmin
from app.keyboards.admin_vpn import (
    AvPanelCB,
    AvPanelFormCB,
    admin_home,
    confirm_save,
    label_with,
    manual_more,
    panel_form_step,
    panel_ssl,
    panel_summary,
    panel_types,
    toggle_button,
)
from app.keyboards.common import AdminCB
from app.services.panels._common import strip_client_sub_id
from app.services.panels.base import InboundInfo, NotSupported, PanelError, PanelStatus, get_client
from app.services.settings import K
from app.states.admin_vpn import PanelEdit, PanelForm, PanelInbounds
from app.texts import admin_vpn as t
from app.texts import common
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.jalali import jdate, jdatetime_str
from app.utils.text import esc, fit, parse_int, to_en_digits

logger = logging.getLogger(__name__)

router = Router(name="admin.panels")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())

CONNECT_TIMEOUT = 25.0  # seconds, per call (login + read)
STATUS_TIMEOUT = 12.0  # seconds per panel on the status screens
MAX_INBOUNDS_SHOWN = 60  # keyboard size limit (Telegram allows 100 buttons)
TOTAL_STEPS = 9
TEXT_LIMIT = 3900  # Telegram message limit is 4096
LIVE_STATUSES = (ServiceStatus.ACTIVE.value, ServiceStatus.PENDING.value, ServiceStatus.SUSPENDED.value)

NOT_COMMAND = ~F.text.startswith("/")  # typed commands (/start) are never taken as form answers

STEP_OF = {
    PanelForm.name.state: 1,
    PanelForm.type.state: 2,
    PanelForm.url.state: 3,
    PanelForm.username.state: 4,
    PanelForm.password.state: 5,
    PanelForm.token.state: 6,
    PanelForm.sub_url.state: 7,
    PanelForm.ssl.state: 8,
}


# ================================================================= helpers


# Panel types whose users must be attached to chosen inbounds (no "all inbounds" default).
# Nova-X Panel is a 3x-ui v3 fork, so it wears the same clothes as XUI in this picker: inbound-ids,
# the same sub-URL shape, the same manual-id fallback, everything.
XUI_FAMILY = frozenset({PanelType.XUI.value, PanelType.NOVA.value})
NEEDS_INBOUNDS = frozenset({*XUI_FAMILY, PanelType.HMPANEL.value})
SUB_URL_HINTS = {PanelType.XUI.value: t.PANEL_ASK_SUB_URL_XUI,
                 PanelType.NOVA.value: t.PANEL_ASK_SUB_URL_XUI,
                 PanelType.HMPANEL.value: t.PANEL_ASK_SUB_URL_HM}


def data_type(data: dict[str, Any]) -> str:
    return str(data.get("type") or "")


def _type_name(panel_type: str) -> str:
    return t.PANEL_TYPE_NAMES.get(panel_type, panel_type)


def _word(panel_type: str | None) -> str:
    return "گروه" if panel_type == PanelType.PASARGUARD.value else "اینباند"


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _toast(call: CallbackQuery, text: str, *, alert: bool = False) -> None:
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(text, show_alert=alert)


async def _leave_form(call: CallbackQuery, state: FSMContext) -> None:
    """Navigation out of an unfinished form cancels it (with a short notice)."""
    if await state.get_state() is not None:
        await state.clear()
        await _toast(call, common.CANCELLED)


async def _once(app: App, key: str) -> bool:
    """True the first time `key` is seen (guards double clicks on "save")."""
    try:
        return bool(await app.redis.set(f"vipbot:av:once:{key}", 1, nx=True, ex=900))
    except Exception:  # Redis hiccup: do not block the admin
        return True


def _cut_suffix(path: str, marker: str) -> str:
    probe = path.lower() + "/"
    index = probe.rfind(marker + "/")
    return path[:index] if index >= 0 else path


def normalize_url(text: str | None, panel_type: str | None = None) -> str | None:
    """Validate an http(s) URL and return it without a trailing slash (None if invalid).

    Dashboard paths pasted from the browser are removed: Marzban/Pasarguard ".../dashboard/",
    3x-ui ".../panel/..." and ".../login" (the 3x-ui web base path itself is kept).
    """
    value = to_en_digits((text or "").strip())
    if not value or len(value) > 256 or any(ch.isspace() for ch in value):
        return None
    try:
        parts = urlsplit(value)
        _ = parts.port  # raises ValueError for an invalid port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        return None
    path = parts.path.rstrip("/")
    if panel_type in XUI_FAMILY:
        path = _cut_suffix(path, "/panel")
        if path.lower().endswith("/login"):
            path = path[: -len("/login")]
    elif panel_type in (PanelType.MARZBAN.value, PanelType.PASARGUARD.value):
        path = _cut_suffix(path, "/dashboard")
    elif panel_type == PanelType.HMPANEL.value:
        path = ""  # HMPanel is served from the domain root (its API lives under /api)
    return f"{parts.scheme.lower()}://{parts.netloc}{path.rstrip('/')}"


def _single_line(text: str | None, limit: int) -> str | None:
    value = (text or "").strip()
    if not value or len(value) > limit or "\n" in value:
        return None
    return value


def _error_text(exc: BaseException) -> str:
    if isinstance(exc, TimeoutError):
        message = t.ERR_TIMEOUT
    elif isinstance(exc, PanelError):
        message = str(exc).strip() or type(exc).__name__
    else:
        detail = str(exc).strip()
        message = f"{type(exc).__name__}: {detail}" if detail else type(exc).__name__
    return esc(fit(message, 300))


def _transient_panel(data: dict[str, Any]) -> Panel:
    """An unsaved Panel used to connect before saving (negative random id: no token-cache clash)."""
    return Panel(
        id=-(secrets.randbelow(2**31 - 1) + 1),
        name=data.get("name", ""),
        type=data["type"],
        base_url=data["base_url"],
        username=data["username"],
        password_enc=data["password_enc"],
        api_token_enc=data.get("api_token_enc"),
        sub_url=data.get("sub_url"),
        options={"verify_ssl": bool(data.get("verify_ssl", True))},
        is_active=True,
    )


async def _fetch_inbounds(panel: Panel, app: App) -> list[InboundInfo]:
    client = get_client(panel, app)
    await asyncio.wait_for(client.test_connection(), CONNECT_TIMEOUT)
    try:
        return list(await asyncio.wait_for(client.list_inbounds(), CONNECT_TIMEOUT))
    except NotSupported:
        return []


async def _fetch_status(panel: Panel, app: App) -> tuple[PanelStatus | None, str | None]:
    try:
        client = get_client(panel, app)
        return await asyncio.wait_for(client.system_status(), STATUS_TIMEOUT), None
    except Exception as exc:  # any panel/network failure is shown, never raised
        logger.warning("Panel %s status failed: %r", panel.id, exc)
        return None, _error_text(exc)


def _human_bytes(value: int | float | None) -> str:
    if value is None:
        return t.UNKNOWN
    size = float(value)
    units = ("B", "KB", "MB", "GB", "TB", "PB")
    index = 0
    while size >= 1024 and index < len(units) - 1:
        size /= 1024
        index += 1
    if index == 0:
        return f"{int(size)} B"
    return f"{size:.1f} {units[index]}" if size >= 100 else f"{size:.2f} {units[index]}"


def _percent(used: int | None, total: int | None) -> float | None:
    if used is None or not total:
        return None
    return used * 100 / total


def _bar(percent: float | None, width: int = 10) -> str:
    if percent is None:
        return t.UNKNOWN
    value = max(0.0, min(100.0, float(percent)))
    filled = round(value / 100 * width)
    return "▰" * filled + "▱" * (width - filled) + f" {value:.0f}%"


def _used_total(used: int | None, total: int | None) -> str:
    if used is None and total is None:
        return t.UNKNOWN
    return f"{_human_bytes(used)} / {_human_bytes(total)}"


def _uptime(seconds: int | None) -> str:
    if seconds is None:
        return t.UNKNOWN
    minutes, _ = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return t.UPTIME_DAYS.format(days=days, hours=hours)
    if hours:
        return t.UPTIME_HOURS.format(hours=hours, minutes=minutes)
    return t.UPTIME_MINUTES.format(minutes=minutes)


def _count(value: int | None) -> str:
    return t.UNKNOWN if value is None else f"{value:,}"


def _inbound_label(item: dict[str, Any]) -> str:
    label = str(item.get("name") or item.get("id"))
    extra = ":".join(str(x) for x in (item.get("protocol"), item.get("port")) if x)
    return f"{label} · {extra}" if extra else label


def _inbounds_of(panel: Panel) -> str:
    """Selected inbounds/groups of a saved panel, for the detail screen."""
    options = panel.options or {}
    labels = {str(k): str(v) for k, v in (options.get("inbound_labels") or {}).items()}

    def named(ids: list[Any]) -> str:
        return "، ".join(
            esc(f"{labels[str(i)]} (#{i})") if str(i) in labels else esc(f"#{i}") for i in ids
        )

    if panel.type in NEEDS_INBOUNDS:
        ids = options.get("inbound_ids") or []
        return named(ids) if ids else t.INBOUNDS_MISSING
    if panel.type == PanelType.MARZBAN.value:
        inbounds = options.get("inbounds") or {}
        tags = [tag for proto_tags in inbounds.values() for tag in (proto_tags or [])]
        return esc("، ".join(str(tag) for tag in tags)) if tags else t.ALL_INBOUNDS
    ids = options.get("group_ids") or []
    return named(ids) if ids else t.ALL_INBOUNDS


def _current_selection(panel: Panel) -> set[str]:
    options = panel.options or {}
    if panel.type in NEEDS_INBOUNDS:
        return {str(i) for i in options.get("inbound_ids") or []}
    if panel.type == PanelType.MARZBAN.value:
        return {str(tag) for tags in (options.get("inbounds") or {}).values() for tag in (tags or [])}
    return {str(i) for i in options.get("group_ids") or []}


def build_options(
    panel_type: str,
    verify_ssl: bool,
    inbounds: list[dict[str, Any]],
    selected: list[int],
    manual_ids: list[int],
    base: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Panel.options for the panel clients: `verify_ssl` plus `inbound_ids` (3x-ui ints, HMPanel strings),
    `inbounds` {protocol: [tags]} (Marzban) or `group_ids` (Pasarguard); `inbound_labels` for display."""
    options = {k: v for k, v in (base or {}).items() if k not in ("inbound_ids", "inbounds", "group_ids", "inbound_labels")}
    options["verify_ssl"] = bool(verify_ssl)
    chosen = [inbounds[i] for i in sorted(set(selected)) if 0 <= i < len(inbounds)]
    labels: dict[str, str] = {}
    if panel_type in XUI_FAMILY:
        ids: list[int] = []
        if manual_ids:
            ids = [int(i) for i in manual_ids]
        else:
            for item in chosen:
                number = parse_int(str(item["id"]))
                if number is not None and number not in ids:
                    ids.append(number)
                    labels[str(number)] = str(item.get("name") or number)
        options["inbound_ids"] = ids
    elif panel_type == PanelType.HMPANEL.value:
        hm_ids: list[str] = []
        for item in chosen:
            key = str(item["id"])
            if key not in hm_ids:
                hm_ids.append(key)
                labels[key] = str(item.get("name") or key)
        options["inbound_ids"] = hm_ids
    elif panel_type == PanelType.MARZBAN.value:
        if chosen:
            grouped: dict[str, list[str]] = {}
            for item in chosen:
                protocol = str(item.get("protocol") or "vless").lower()
                grouped.setdefault(protocol, []).append(str(item["id"]))
            options["inbounds"] = grouped
    else:
        group_ids: list[int] = []
        for item in chosen:
            number = parse_int(str(item["id"]))
            if number is not None and number not in group_ids:
                group_ids.append(number)
                labels[str(number)] = str(item.get("name") or number)
        if group_ids:
            options["group_ids"] = group_ids
    if labels:
        options["inbound_labels"] = labels
    return options


async def _name_taken(session: AsyncSession, name: str, exclude_id: int | None = None) -> bool:
    stmt = select(func.count()).select_from(Panel).where(func.lower(Panel.name) == name.lower())
    if exclude_id is not None:
        stmt = stmt.where(Panel.id != exclude_id)
    return bool((await session.execute(stmt)).scalar_one())


async def _validate(
    app: App, session: AsyncSession, field: str, text: str | None, panel_type: str, exclude_id: int | None = None
) -> tuple[Any, str | None]:
    """(value, None) or (None, error). Secrets come back encrypted."""
    if field == "name":
        value = _single_line(text, 32)
        if value is None:
            return None, t.ERR_NAME
        if await _name_taken(session, value, exclude_id):
            return None, t.ERR_NAME_TAKEN
        return value, None
    if field == "base_url":
        value = normalize_url(text, panel_type)
        return (value, None) if value else (None, t.ERR_URL)
    if field == "sub_url":
        value = normalize_url(text)
        if value and panel_type in NEEDS_INBOUNDS:
            value = strip_client_sub_id(value).rstrip("/")  # a pasted client link -> its base
        return (value, None) if value else (None, t.ERR_URL)
    if field == "username":
        value = _single_line(text, 128)
        return (value, None) if value else (None, t.ERR_USERNAME)
    if field == "password":
        value = text or ""
        if not value.strip() or len(value) > 256 or "\n" in value:
            return None, t.ERR_PASSWORD
        return app.cipher.encrypt(value), None
    if field == "api_token":
        value = (text or "").strip()
        if not value or len(value) > 4096 or any(ch.isspace() for ch in value):
            return None, t.ERR_TOKEN
        return app.cipher.encrypt(value), None
    raise ValueError(field)


def _form_text(step: int, question: str, *, error: str | None = None, note: str | None = None) -> str:
    parts = [f"{t.ADD_PANEL_TITLE}\n{t.STEP.format(step=step, total=TOTAL_STEPS)}"]
    if error:
        parts.append(error)
    if note:
        parts.append(note)
    parts.append(question)
    return "\n\n".join(parts)


def _cancel_cb(data: dict[str, Any]) -> AvPanelCB:
    if data.get("mode") == "edit" and data.get("panel_id"):
        return AvPanelCB(action="view", id=int(data["panel_id"]))
    return AvPanelCB(action="list")


async def _panel_or_alert(call: CallbackQuery, session: AsyncSession, panel_id: int) -> Panel | None:
    panel = await session.get(Panel, panel_id)
    if panel is None:
        await _toast(call, common.NOT_FOUND, alert=True)
    return panel


async def _bot_accounts(session: AsyncSession, panel_ids: list[int]) -> dict[int, tuple[int, int]]:
    """panel id -> (active VPN accounts, all VPN accounts) created by the bot on that panel."""
    if not panel_ids:
        return {}
    rows = await session.execute(
        select(
            VpnAccount.panel_id,
            func.count().filter(Service.status == ServiceStatus.ACTIVE.value),
            func.count(),
        )
        .join(Service, Service.id == VpnAccount.service_id)
        .where(VpnAccount.panel_id.in_(panel_ids))
        .group_by(VpnAccount.panel_id)
    )
    return {row[0]: (row[1], row[2]) for row in rows}


async def _live_services(session: AsyncSession, panel_id: int) -> int:
    vpn = (
        await session.execute(
            select(func.count())
            .select_from(VpnAccount)
            .join(Service, Service.id == VpnAccount.service_id)
            .where(VpnAccount.panel_id == panel_id, Service.status.in_(LIVE_STATUSES))
        )
    ).scalar_one()
    reseller = (
        await session.execute(
            select(func.count())
            .select_from(ResellerAccount)
            .join(Service, Service.id == ResellerAccount.service_id)
            .where(ResellerAccount.panel_id == panel_id, Service.status.in_(LIVE_STATUSES))
        )
    ).scalar_one()
    return int(vpn) + int(reseller)


async def _linked(session: AsyncSession, panel_id: int) -> tuple[int, int]:
    categories = (
        await session.execute(select(func.count()).select_from(Category).where(Category.panel_id == panel_id))
    ).scalar_one()
    products = (
        await session.execute(select(func.count()).select_from(Product).where(Product.panel_id == panel_id))
    ).scalar_one()
    return int(categories), int(products)


# ================================================================= list / detail


async def show_panels(event: Message | CallbackQuery, app: App, session: AsyncSession) -> None:
    panels = (await session.execute(select(Panel).order_by(Panel.id))).scalars().all()
    kb = Kb()
    for panel in panels:
        short = t.PANEL_TYPE_SHORT.get(panel.type, panel.type)
        kb.row(
            blue(
                label_with(f"{panel.name} — {short}", "✅" if panel.is_active else "⛔️"),
                AvPanelCB(action="view", id=panel.id),
            )
        )
    from app.handlers.admin.panel_install import PiCB
    from app.handlers.admin.tunnels import TnCB

    kb.row(
        green(t.BTN_PANEL_ADD, AvPanelCB(action="add")),
        green("🚀 نصب خودکار (لینوکس)", PiCB(action="start")),
    )
    kb.row(blue("🚇 تانل بک‌پک (ایران ⇄ خارج)", TnCB(action="home")))
    if panels:
        kb.row(blue(t.BTN_PANELS_STATUS, AvPanelCB(action="status_all")))
    kb.row(admin_home())
    if panels:
        active = sum(1 for p in panels if p.is_active)
        text = t.PANELS_LIST.format(total=len(panels), active=active)
    else:
        text = t.PANELS_EMPTY
    await render(event, app, text, kb.markup())


async def show_panel(event: Message | CallbackQuery, app: App, session: AsyncSession, panel: Panel) -> None:
    accounts = (await _bot_accounts(session, [panel.id])).get(panel.id, (0, 0))
    categories, products = await _linked(session, panel.id)
    custom_panel = await app.settings.get(K.VPN_CUSTOM_PANEL_ID)
    options = panel.options or {}
    text = t.PANEL_DETAIL.format(
        name=esc(panel.name),
        type=_type_name(panel.type),
        url=esc(panel.base_url),
        username=esc(panel.username),
        token=t.TOKEN_SET if panel.api_token_enc else t.TOKEN_UNSET,
        sub_url=f"<code>{esc(panel.sub_url)}</code>" if panel.sub_url else t.NONE,
        ssl=t.SSL_ON if options.get("verify_ssl", True) else t.SSL_OFF,
        word=_word(panel.type),
        inbounds=_inbounds_of(panel),
        status=t.PANEL_ACTIVE if panel.is_active else t.PANEL_INACTIVE,
        active=accounts[0],
        total=accounts[1],
        categories=categories,
        products=products,
        custom=t.PANEL_IS_CUSTOM if custom_panel and int(custom_panel) == panel.id else "",
        created=jdate(panel.created_at, app.config.tz),
    )
    from app.handlers.admin.panel_manage import PmCB

    kb = (
        Kb()
        .row(green("🎛 مدیریت کل پنل", PmCB(action="home", panel_id=panel.id)))
        .row(
            blue(t.BTN_PANEL_TEST, AvPanelCB(action="test", id=panel.id)),
            blue(t.BTN_PANEL_STATUS, AvPanelCB(action="status", id=panel.id, arg="view")),
        )
        .row(
            blue(t.BTN_PANEL_EDIT, AvPanelCB(action="edit", id=panel.id)),
            toggle_button(panel.is_active, AvPanelCB(action="toggle", id=panel.id)),
        )
        .row(red(t.BTN_DELETE, AvPanelCB(action="delete", id=panel.id)))
        .back(AvPanelCB(action="list"))
    )
    await render(event, app, text, kb.markup())


@router.callback_query(AdminCB.filter(F.section == "panels"))
@router.callback_query(AvPanelCB.filter(F.action == "list"))
async def cb_panels(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _leave_form(call, state)
    await show_panels(call, app, session)


@router.callback_query(AvPanelCB.filter(F.action == "view"))
async def cb_panel_view(
    call: CallbackQuery, callback_data: AvPanelCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await _leave_form(call, state)
    panel = await _panel_or_alert(call, session, callback_data.id)
    if panel is None:
        await show_panels(call, app, session)
        return
    await show_panel(call, app, session, panel)


@router.callback_query(AvPanelCB.filter(F.action == "toggle"))
async def cb_panel_toggle(call: CallbackQuery, callback_data: AvPanelCB, app: App, session: AsyncSession) -> None:
    panel = (
        await session.execute(select(Panel).where(Panel.id == callback_data.id).with_for_update())
    ).scalar_one_or_none()
    if panel is None:
        await _toast(call, common.NOT_FOUND, alert=True)
        await show_panels(call, app, session)
        return
    panel.is_active = not panel.is_active
    await session.flush()
    await _toast(call, t.PANEL_ENABLED if panel.is_active else t.PANEL_DISABLED)
    await show_panel(call, app, session, panel)


# ================================================================= test connection


@router.callback_query(AvPanelCB.filter(F.action == "test"))
async def cb_panel_test(call: CallbackQuery, callback_data: AvPanelCB, app: App, session: AsyncSession) -> None:
    panel = await _panel_or_alert(call, session, callback_data.id)
    if panel is None:
        await show_panels(call, app, session)
        return
    await render(call, app, t.TESTING.format(name=esc(panel.name)))
    await session.commit()
    started = time.monotonic()
    error: str | None = None
    try:
        await asyncio.wait_for(get_client(panel, app).test_connection(), CONNECT_TIMEOUT)
    except Exception as exc:  # shown to the admin
        logger.warning("Panel %s connection test failed: %r", panel.id, exc)
        error = _error_text(exc)
    elapsed = int((time.monotonic() - started) * 1000)
    checked = jdatetime_str(_now(), app.config.tz)
    if error is None:
        text = t.TEST_OK.format(name=esc(panel.name), ms=f"{elapsed:,}", time=checked)
    else:
        text = t.TEST_FAILED.format(name=esc(panel.name), error=error, time=checked)
    kb = Kb().row(blue(t.BTN_RETRY, AvPanelCB(action="test", id=panel.id)))
    if error is not None:
        kb.row(blue(t.BTN_PANEL_EDIT, AvPanelCB(action="edit", id=panel.id)))
    kb.back(AvPanelCB(action="view", id=panel.id))
    await render(call, app, text, kb.markup())


# ================================================================= status screens


def _status_row(panel: Panel, status: PanelStatus | None, error: str | None) -> str:
    type_short = t.PANEL_TYPE_SHORT.get(panel.type, panel.type)
    if status is None:
        return t.STATUS_ROW_FAIL.format(name=esc(panel.name), type=type_short, error=error or t.ERR_UNREACHABLE)
    cpu = t.UNKNOWN if status.cpu_percent is None else f"{status.cpu_percent:.0f}%"
    return t.STATUS_ROW_OK.format(
        name=esc(panel.name),
        type=type_short,
        cpu=cpu,
        ram=_used_total(status.mem_used, status.mem_total),
        active=_count(status.users_active),
        total=_count(status.users_total),
        online=_count(status.users_online),
    )


@router.callback_query(AvPanelCB.filter(F.action == "status_all"))
async def cb_status_all(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _leave_form(call, state)
    panels = (await session.execute(select(Panel).order_by(Panel.id))).scalars().all()
    active = [p for p in panels if p.is_active]
    back = Kb().back(AvPanelCB(action="list"))
    if not active:
        await render(call, app, t.STATUS_ALL_EMPTY, back.markup())
        return
    await render(call, app, t.STATUS_LOADING.format(target=t.STATUS_TARGET_ALL))
    await session.commit()
    results = await asyncio.gather(*(_fetch_status(panel, app) for panel in active))
    rows: list[str] = []
    length = len(t.STATUS_ALL_TITLE) + 200
    for panel, (status, error) in zip(active, results, strict=True):
        row = _status_row(panel, status, error)
        if length + len(row) > TEXT_LIMIT:
            rows.append(t.STATUS_TRUNCATED)
            break
        rows.append(row)
        length += len(row) + 2
    online = sum(1 for status, _ in results if status is not None)
    inactive = len(panels) - len(active)
    footer = t.STATUS_ALL_FOOTER.format(
        online=online,
        failed=len(active) - online,
        inactive=t.STATUS_INACTIVE_NOTE.format(count=inactive) if inactive else "",
        time=jdatetime_str(_now(), app.config.tz),
    )
    text = t.STATUS_ALL_TITLE + "\n\n" + "\n\n".join(rows) + "\n" + footer
    kb = Kb()
    for panel, (status, _) in zip(active, results, strict=True):
        mark = "📊" if status is not None else "⚠️"
        kb.row(blue(label_with(panel.name, mark), AvPanelCB(action="status", id=panel.id, arg="all")))
    kb.row(blue(t.BTN_REFRESH, AvPanelCB(action="status_all")))
    kb.back(AvPanelCB(action="list"))
    await render(call, app, text, kb.markup())


@router.callback_query(AvPanelCB.filter(F.action == "status"))
async def cb_status_one(call: CallbackQuery, callback_data: AvPanelCB, app: App, session: AsyncSession) -> None:
    panel = await _panel_or_alert(call, session, callback_data.id)
    if panel is None:
        await show_panels(call, app, session)
        return
    origin = "all" if callback_data.arg == "all" else "view"
    back = AvPanelCB(action="status_all") if origin == "all" else AvPanelCB(action="view", id=panel.id)
    await render(call, app, t.STATUS_LOADING.format(target=f"«{esc(panel.name)}»"))
    bot_active, bot_total = (await _bot_accounts(session, [panel.id])).get(panel.id, (0, 0))
    await session.commit()
    status, error = await _fetch_status(panel, app)
    checked = jdatetime_str(_now(), app.config.tz)
    type_name = _type_name(panel.type)
    if status is None:
        text = t.STATUS_DETAIL_FAIL.format(
            name=esc(panel.name), type=type_name, error=error, bot_active=bot_active, bot_total=bot_total, time=checked
        )
    else:
        if status.core_running is None:
            core = t.UNKNOWN
        else:
            core = t.CORE_RUNNING if status.core_running else t.CORE_STOPPED
        extra = "".join(
            f"\n• {esc(fit(str(k), 40))}: {esc(fit(str(v), 100))}" for k, v in list((status.extra or {}).items())[:10]
        )
        disk_percent = _percent(status.disk_used, status.disk_total)
        text = t.STATUS_DETAIL.format(
            name=esc(panel.name),
            type=type_name,
            version=esc(status.version) if status.version else t.UNKNOWN,
            core=core,
            uptime=_uptime(status.uptime_seconds),
            cores=t.CORES.format(count=status.cpu_cores) if status.cpu_cores else t.UNKNOWN,
            cpu_bar=_bar(status.cpu_percent),
            ram=_used_total(status.mem_used, status.mem_total),
            ram_bar=_bar(_percent(status.mem_used, status.mem_total)),
            disk=_used_total(status.disk_used, status.disk_total)
            + (f" ({disk_percent:.0f}%)" if disk_percent is not None else ""),
            users_total=_count(status.users_total),
            users_active=_count(status.users_active),
            users_online=_count(status.users_online),
            up=_human_bytes(status.traffic_up),
            down=_human_bytes(status.traffic_down),
            bot_active=bot_active,
            bot_total=bot_total,
            extra=extra,
            time=checked,
        )
    kb = Kb().row(blue(t.BTN_REFRESH, AvPanelCB(action="status", id=panel.id, arg=origin))).back(back)
    await render(call, app, text, kb.markup())


# ================================================================= delete


@router.callback_query(AvPanelCB.filter(F.action == "delete"))
async def cb_panel_delete(call: CallbackQuery, callback_data: AvPanelCB, app: App, session: AsyncSession) -> None:
    panel = await _panel_or_alert(call, session, callback_data.id)
    if panel is None:
        await show_panels(call, app, session)
        return
    await _show_delete(call, app, session, panel)


async def _show_delete(call: CallbackQuery, app: App, session: AsyncSession, panel: Panel) -> None:
    live = await _live_services(session, panel.id)
    if live:
        kb = Kb()
        if panel.is_active:
            kb.row(red(t.BTN_DISABLE, AvPanelCB(action="toggle", id=panel.id)))
        kb.back(AvPanelCB(action="view", id=panel.id))
        await render(call, app, t.PANEL_DELETE_BLOCKED.format(name=esc(panel.name), count=live), kb.markup())
        return
    categories, products = await _linked(session, panel.id)
    old = (await _bot_accounts(session, [panel.id])).get(panel.id, (0, 0))[1]
    lines = []
    if categories or products:
        lines.append(t.PANEL_DELETE_LINKED.format(categories=categories, products=products))
    if old:
        lines.append(t.PANEL_DELETE_OLD.format(count=old))
    custom_panel = await app.settings.get(K.VPN_CUSTOM_PANEL_ID)
    if custom_panel and int(custom_panel) == panel.id:
        lines.append(t.PANEL_DELETE_CUSTOM)
    text = t.PANEL_DELETE_CONFIRM.format(
        name=esc(panel.name), consequences="\n".join(lines) or t.PANEL_DELETE_NOTHING
    )
    kb = (
        Kb()
        .row(red(t.BTN_DELETE_CONFIRM, AvPanelCB(action="delete_ok", id=panel.id)))
        .back(AvPanelCB(action="view", id=panel.id))
    )
    await render(call, app, text, kb.markup())


@router.callback_query(AvPanelCB.filter(F.action == "delete_ok"))
async def cb_panel_delete_ok(call: CallbackQuery, callback_data: AvPanelCB, app: App, session: AsyncSession) -> None:
    panel = (
        await session.execute(select(Panel).where(Panel.id == callback_data.id).with_for_update())
    ).scalar_one_or_none()
    if panel is None:
        await _toast(call, common.NOT_FOUND, alert=True)
        await show_panels(call, app, session)
        return
    if await _live_services(session, panel.id):  # a sale may have happened meanwhile
        await _show_delete(call, app, session, panel)
        return
    name = panel.name
    custom_panel = await app.settings.get(K.VPN_CUSTOM_PANEL_ID)
    await session.delete(panel)
    await session.commit()
    if custom_panel and int(custom_panel) == callback_data.id:
        await app.settings.set(K.VPN_CUSTOM_PANEL_ID, None)
    await _toast(call, t.PANEL_DELETED.format(name=name))
    await show_panels(call, app, session)


# ================================================================= add panel FSM


@router.callback_query(AvPanelCB.filter(F.action == "add"))
async def cb_add_panel(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(PanelForm.name)
    await state.set_data({"mode": "add", "nonce": secrets.token_hex(8)})
    await render(call, app, _form_text(1, t.PANEL_ASK_NAME), panel_form_step(AvPanelCB(action="list")))


async def _ask(event: Message | CallbackQuery, app: App, state: FSMContext, target: Any, *, error: str | None = None,
               note: str | None = None, secret: bool = False) -> None:
    """Show the question of `target` (a PanelForm state) and switch to it."""
    await state.set_state(target)
    data = await state.get_data()
    cancel = AvPanelCB(action="list")
    step = STEP_OF[target.state]
    if target == PanelForm.name:
        text, markup = t.PANEL_ASK_NAME, panel_form_step(cancel)
    elif target == PanelForm.type:
        text, markup = t.PANEL_ASK_TYPE, panel_types(cancel)
    elif target == PanelForm.url:
        text, markup = t.PANEL_ASK_URL, panel_form_step(cancel)
    elif target == PanelForm.username:
        text, markup = t.PANEL_ASK_USERNAME, panel_form_step(cancel)
    elif target == PanelForm.password:
        text, markup = t.PANEL_ASK_PASSWORD, panel_form_step(cancel)
    elif target == PanelForm.token:
        text, markup = t.PANEL_ASK_TOKEN, panel_form_step(cancel, skip=True)
    elif target == PanelForm.sub_url:
        text = t.PANEL_ASK_SUB_URL + SUB_URL_HINTS.get(data.get("type") or "", "")
        markup = panel_form_step(cancel, skip=True)
    else:
        text, markup = t.PANEL_ASK_SSL, panel_ssl(cancel)
    body = _form_text(step, text, error=error, note=note)
    if isinstance(event, Message):
        await render(event, app, body, markup, delete_user_message=secret)
    else:
        await render(event, app, body, markup)


@router.message(StateFilter(PanelForm.name), NOT_COMMAND)
async def msg_name(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    value, error = await _validate(app, session, "name", message.text, "")
    if error:
        await _ask(message, app, state, PanelForm.name, error=error)
        return
    await state.update_data(name=value)
    await _ask(message, app, state, PanelForm.type)


@router.message(StateFilter(PanelForm.type, PanelForm.ssl), NOT_COMMAND)
async def msg_use_buttons(message: Message, app: App, state: FSMContext) -> None:
    current = await state.get_state()
    target = PanelForm.type if current == PanelForm.type.state else PanelForm.ssl
    await _ask(message, app, state, target, error=t.USE_BUTTONS)


@router.callback_query(AvPanelFormCB.filter(F.action == "type"), StateFilter(PanelForm.type))
async def cb_type(call: CallbackQuery, callback_data: AvPanelFormCB, app: App, state: FSMContext) -> None:
    if callback_data.arg not in {p.value for p in PanelType}:
        await _ask(call, app, state, PanelForm.type, error=t.USE_BUTTONS)
        return
    await state.update_data(type=callback_data.arg)
    await _ask(call, app, state, PanelForm.url)


@router.message(StateFilter(PanelForm.url), NOT_COMMAND)
async def msg_url(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    value, error = await _validate(app, session, "base_url", message.text, data.get("type", ""))
    if error:
        await _ask(message, app, state, PanelForm.url, error=error)
        return
    await state.update_data(base_url=value)
    await _ask(message, app, state, PanelForm.username, note=t.URL_ACCEPTED.format(url=esc(value)))


@router.message(StateFilter(PanelForm.username), NOT_COMMAND)
async def msg_username(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    value, error = await _validate(app, session, "username", message.text, "")
    if error:
        await _ask(message, app, state, PanelForm.username, error=error)
        return
    await state.update_data(username=value)
    await _ask(message, app, state, PanelForm.password)


@router.message(StateFilter(PanelForm.password), NOT_COMMAND)
async def msg_password(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    value, error = await _validate(app, session, "password", message.text, "")
    if error:
        await _ask(message, app, state, PanelForm.password, error=error, secret=True)
        return
    await state.update_data(password_enc=value)
    if data_type(await state.get_data()) == PanelType.HMPANEL.value:
        await state.update_data(api_token_enc=None)  # HMPanel has no API key: username/password only
        await _ask(message, app, state, PanelForm.sub_url, secret=True)
        return
    await _ask(message, app, state, PanelForm.token, secret=True)


@router.message(StateFilter(PanelForm.token), NOT_COMMAND)
async def msg_token(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    value, error = await _validate(app, session, "api_token", message.text, "")
    if error:
        await _ask(message, app, state, PanelForm.token, error=error, secret=True)
        return
    await state.update_data(api_token_enc=value)
    await _ask(message, app, state, PanelForm.sub_url, secret=True)


@router.callback_query(AvPanelFormCB.filter(F.action == "skip"), StateFilter(PanelForm.token))
async def cb_skip_token(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.update_data(api_token_enc=None)
    await _ask(call, app, state, PanelForm.sub_url)


async def _after_sub_url(event: Message | CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    if str(data.get("base_url", "")).startswith("http://"):
        await state.update_data(verify_ssl=True)  # no TLS: nothing to verify
        await connect_and_fetch(event, app, session, state)
        return
    await _ask(event, app, state, PanelForm.ssl)


@router.message(StateFilter(PanelForm.sub_url), NOT_COMMAND)
async def msg_sub_url(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    value, error = await _validate(app, session, "sub_url", message.text, (await state.get_data()).get("type", ""))
    if error:
        await _ask(message, app, state, PanelForm.sub_url, error=error)
        return
    await state.update_data(sub_url=value)
    await _after_sub_url(message, app, session, state)


@router.callback_query(AvPanelFormCB.filter(F.action == "skip"), StateFilter(PanelForm.sub_url))
async def cb_skip_sub_url(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.update_data(sub_url=None)
    await _after_sub_url(call, app, session, state)


@router.callback_query(AvPanelFormCB.filter(F.action == "ssl"), StateFilter(PanelForm.ssl))
async def cb_ssl(call: CallbackQuery, callback_data: AvPanelFormCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.update_data(verify_ssl=callback_data.arg == "1")
    await connect_and_fetch(call, app, session, state)


# ================================================================= connect & fetch, inbound selection


def _prefix(data: dict[str, Any]) -> str:
    if data.get("mode") == "edit":
        return ""
    return f"{t.ADD_PANEL_TITLE}\n{t.STEP.format(step=TOTAL_STEPS, total=TOTAL_STEPS)}\n\n"


async def connect_and_fetch(event: Message | CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    """Log in to the panel, fetch its inbounds/groups and show the selection (or the failure)."""
    ticket = secrets.token_hex(6)
    await state.set_state(PanelInbounds.pick)
    await state.update_data(fetch=ticket)
    data = await state.get_data()
    word = _word(data.get("type"))
    if data.get("mode") == "edit":
        panel = await session.get(Panel, int(data.get("panel_id") or 0))
        if panel is None:
            await state.clear()
            await render(event, app, common.NOT_FOUND, Kb().back(AvPanelCB(action="list")).markup())
            return
        current = _current_selection(panel)
    else:
        panel = _transient_panel(data)
        current = set()
    await render(event, app, _prefix(data) + t.CONNECTING.format(word=word))
    await session.commit()
    error: str | None = None
    inbounds: list[InboundInfo] = []
    try:
        inbounds = await _fetch_inbounds(panel, app)
    except Exception as exc:  # shown to the admin
        logger.warning("Connecting to panel %s failed: %r", data.get("base_url") or data.get("panel_id"), exc)
        error = _error_text(exc)
    # The admin may have cancelled (or restarted) while we were waiting for the panel.
    if await state.get_state() != PanelInbounds.pick.state or (await state.get_data()).get("fetch") != ticket:
        return
    if error is not None:
        await state.set_state(PanelInbounds.failed)
        await state.update_data(tested=False, connect_error=error)
        await _show_failed(event, app, await state.get_data())
        return
    items = [
        {"id": str(i.id), "name": str(i.name), "protocol": i.protocol, "port": i.port} for i in inbounds
    ]
    if current:
        selected = [n for n, item in enumerate(items) if item["id"] in current]
    else:
        selected = [0] if len(items) == 1 else []
    await state.update_data(inbounds=items, selected=selected, manual_ids=[], tested=True)
    await _show_pick(event, app, await state.get_data())


async def _show_failed(event: Message | CallbackQuery, app: App, data: dict[str, Any]) -> None:
    is_xui = data.get("type") in XUI_FAMILY
    is_hm = data.get("type") == PanelType.HMPANEL.value
    if data.get("mode") == "edit":
        options = t.CONNECT_FAILED_OPTIONS_EDIT
    elif is_hm:
        options = t.CONNECT_FAILED_OPTIONS_HM
    else:
        options = t.CONNECT_FAILED_OPTIONS_XUI if is_xui else t.CONNECT_FAILED_OPTIONS_ADD
    text = _prefix(data) + t.CONNECT_FAILED.format(error=data.get("connect_error") or t.ERR_UNREACHABLE, options=options)
    kb = Kb().row(blue(t.BTN_RETRY, AvPanelFormCB(action="refetch")))
    if is_xui:
        kb.row(green(t.BTN_MANUAL_INBOUND, AvPanelFormCB(action="manual")))
    elif data.get("mode") != "edit" and not is_hm:
        kb.row(green(t.BTN_SAVE_WITHOUT_TEST, AvPanelFormCB(action="nosave")))
    kb.cancel(_cancel_cb(data))
    await render(event, app, text, kb.markup())


def _selected_names(data: dict[str, Any]) -> str:
    items = data.get("inbounds") or []
    names = [esc(fit(_inbound_label(items[i]), 40)) for i in sorted(data.get("selected") or []) if 0 <= i < len(items)]
    if names:
        return "، ".join(names[:15]) + ("، …" if len(names) > 15 else "")
    return t.NONE if data.get("type") in NEEDS_INBOUNDS else t.ALL_INBOUNDS


async def _show_pick(event: Message | CallbackQuery, app: App, data: dict[str, Any]) -> None:
    items: list[dict[str, Any]] = data.get("inbounds") or []
    panel_type = data.get("type")
    word = _word(panel_type)
    cancel = _cancel_cb(data)
    if not items and panel_type in XUI_FAMILY:
        kb = (
            Kb()
            .row(blue(t.BTN_REFETCH, AvPanelFormCB(action="refetch")))
            .row(green(t.BTN_MANUAL_INBOUND, AvPanelFormCB(action="manual")))
            .cancel(cancel)
        )
        await render(event, app, _prefix(data) + t.INBOUNDS_EMPTY_XUI, kb.markup())
        return
    if not items and panel_type == PanelType.HMPANEL.value:
        kb = Kb().row(blue(t.BTN_REFETCH, AvPanelFormCB(action="refetch"))).cancel(cancel)
        await render(event, app, _prefix(data) + t.INBOUNDS_EMPTY_HM, kb.markup())
        return
    hint = t.INBOUNDS_HINT_XUI if panel_type in NEEDS_INBOUNDS else t.INBOUNDS_HINT_ALL.format(word=word)
    text = _prefix(data) + t.INBOUNDS_PICK.format(
        count=len(items), word=word, hint=hint, selected=_selected_names(data)
    )
    if len(items) > MAX_INBOUNDS_SHOWN:
        text += t.INBOUNDS_TOO_MANY.format(shown=MAX_INBOUNDS_SHOWN)
    selected = set(data.get("selected") or [])
    kb = Kb()
    for index, item in enumerate(items[:MAX_INBOUNDS_SHOWN]):
        callback = AvPanelFormCB(action="inb", arg=str(index))
        label = _inbound_label(item)
        if index in selected:
            kb.row(green(label_with(label, "✅"), callback))
        else:
            kb.row(blue(label_with(label, "⬜️"), callback))
    if len(items) > 1:
        kb.row(blue(t.BTN_SELECT_ALL, AvPanelFormCB(action="all")), blue(t.BTN_SELECT_NONE, AvPanelFormCB(action="none")))
    kb.row(green(t.BTN_INBOUNDS_DONE, AvPanelFormCB(action="done")))
    kb.row(blue(t.BTN_REFETCH, AvPanelFormCB(action="refetch")))
    kb.cancel(cancel)
    await render(event, app, text, kb.markup())


@router.callback_query(AvPanelFormCB.filter(F.action == "inb"), StateFilter(PanelInbounds.pick))
async def cb_inbound_toggle(call: CallbackQuery, callback_data: AvPanelFormCB, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    index = parse_int(callback_data.arg)
    items = data.get("inbounds") or []
    if index is None or not 0 <= index < min(len(items), MAX_INBOUNDS_SHOWN):
        await _toast(call, common.NOT_FOUND)
        return
    selected = set(data.get("selected") or [])
    selected ^= {index}
    await state.update_data(selected=sorted(selected))
    await _show_pick(call, app, await state.get_data())


@router.callback_query(AvPanelFormCB.filter(F.action.in_({"all", "none"})), StateFilter(PanelInbounds.pick))
async def cb_inbound_all(call: CallbackQuery, callback_data: AvPanelFormCB, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    count = min(len(data.get("inbounds") or []), MAX_INBOUNDS_SHOWN)
    await state.update_data(selected=list(range(count)) if callback_data.action == "all" else [])
    await _show_pick(call, app, await state.get_data())


@router.callback_query(AvPanelFormCB.filter(F.action == "refetch"), StateFilter(PanelInbounds.pick, PanelInbounds.failed))
async def cb_refetch(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await connect_and_fetch(call, app, session, state)


@router.callback_query(AvPanelFormCB.filter(F.action == "done"), StateFilter(PanelInbounds.pick))
async def cb_inbound_done(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("type") in NEEDS_INBOUNDS and not data.get("selected"):
        await _toast(call, t.ERR_SELECT_ONE, alert=True)
        return
    await state.update_data(manual_ids=[])
    await _inbounds_chosen(call, app, session, state)


@router.callback_query(AvPanelFormCB.filter(F.action == "nosave"), StateFilter(PanelInbounds.failed))
async def cb_save_without_test(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("mode") == "edit" or data.get("type") in NEEDS_INBOUNDS:
        await _show_failed(call, app, data)  # 3x-ui / HMPanel need inbound IDs (3x-ui: manual entry)
        return
    await state.update_data(inbounds=[], selected=[], manual_ids=[], tested=False)
    await _inbounds_chosen(call, app, session, state)


@router.callback_query(AvPanelFormCB.filter(F.action == "manual"), StateFilter(PanelInbounds.failed, PanelInbounds.pick))
async def cb_manual(call: CallbackQuery, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("type") not in XUI_FAMILY:
        await _toast(call, common.NOT_ALLOWED)
        return
    await state.update_data(inbounds=[], selected=[], manual_ids=[])
    await _ask_manual(call, app, state)


async def _ask_manual(event: Message | CallbackQuery, app: App, state: FSMContext, *, error: str | None = None) -> None:
    await state.set_state(PanelInbounds.manual)
    data = await state.get_data()
    ids = data.get("manual_ids") or []
    text = _prefix(data) + (f"{error}\n\n" if error else "") + t.MANUAL_ASK
    if ids:
        text += "\n\n" + t.CURRENT_VALUE.format(value="، ".join(str(i) for i in ids))
    await render(event, app, text, Kb().cancel(_cancel_cb(data)).markup())


@router.message(StateFilter(PanelInbounds.manual), NOT_COMMAND)
async def msg_manual_id(message: Message, app: App, state: FSMContext) -> None:
    number = parse_int(message.text)
    if number is None or not 0 < number < 10**9:
        await _ask_manual(message, app, state, error=t.ERR_INBOUND_ID)
        return
    data = await state.get_data()
    ids: list[int] = list(data.get("manual_ids") or [])
    if number in ids:
        await _ask_manual(message, app, state, error=t.ERR_INBOUND_DUP)
        return
    ids.append(number)
    await state.update_data(manual_ids=ids)
    await state.set_state(PanelInbounds.more)
    await _show_more(message, app, await state.get_data(), number)


async def _show_more(event: Message | CallbackQuery, app: App, data: dict[str, Any], last: int, error: str | None = None) -> None:
    ids = data.get("manual_ids") or []
    text = _prefix(data) + (f"{error}\n\n" if error else "") + t.MANUAL_ADDED.format(
        id=last, ids="، ".join(str(i) for i in ids)
    )
    await render(event, app, text, manual_more(_cancel_cb(data)))


@router.message(StateFilter(PanelInbounds.more, PanelInbounds.pick, PanelInbounds.failed), NOT_COMMAND)
async def msg_inbounds_buttons(message: Message, app: App, state: FSMContext) -> None:
    data = await state.get_data()
    current = await state.get_state()
    if current == PanelInbounds.more.state:
        ids = data.get("manual_ids") or [0]
        await _show_more(message, app, data, ids[-1], error=t.USE_BUTTONS)
    elif current == PanelInbounds.failed.state:
        await _show_failed(message, app, data)
    else:
        await _show_pick(message, app, data)


@router.callback_query(AvPanelFormCB.filter(F.action == "more"), StateFilter(PanelInbounds.more))
async def cb_manual_more(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await _ask_manual(call, app, state)


@router.callback_query(AvPanelFormCB.filter(F.action == "finish"), StateFilter(PanelInbounds.more))
async def cb_manual_finish(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    if not data.get("manual_ids"):
        await _ask_manual(call, app, state, error=t.ERR_SELECT_ONE)
        return
    await state.update_data(inbounds=[], selected=[])
    await _inbounds_chosen(call, app, session, state)


async def _inbounds_chosen(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    if data.get("mode") != "edit":
        await _show_summary(call, app, state)
        return
    panel = (
        await session.execute(select(Panel).where(Panel.id == int(data.get("panel_id") or 0)).with_for_update())
    ).scalar_one_or_none()
    await state.clear()
    if panel is None:
        await _toast(call, common.NOT_FOUND, alert=True)
        await show_panels(call, app, session)
        return
    options = dict(panel.options or {})
    panel.options = build_options(
        panel.type,
        options.get("verify_ssl", True),
        data.get("inbounds") or [],
        data.get("selected") or [],
        data.get("manual_ids") or [],
        base=options,
    )
    await session.flush()
    await _toast(call, t.INBOUNDS_SAVED.format(word=_word(panel.type)))
    await show_panel(call, app, session, panel)


# ================================================================= summary & save


def _summary_inbounds(data: dict[str, Any]) -> str:
    manual = data.get("manual_ids") or []
    if manual:
        return "، ".join(f"#{i}" for i in manual)
    return _selected_names(data)


async def _show_summary(event: Message | CallbackQuery, app: App, state: FSMContext) -> None:
    await state.set_state(PanelForm.confirm)
    data = await state.get_data()
    text = t.PANEL_SUMMARY.format(
        name=esc(data["name"]),
        type=_type_name(data["type"]),
        url=esc(data["base_url"]),
        username=esc(data["username"]),
        password=t.SECRET_HIDDEN,
        token=t.SECRET_HIDDEN if data.get("api_token_enc") else t.TOKEN_UNSET,
        sub_url=f"<code>{esc(data['sub_url'])}</code>" if data.get("sub_url") else t.NONE,
        ssl=t.SSL_ON if data.get("verify_ssl", True) else t.SSL_OFF,
        word=_word(data["type"]),
        inbounds=_summary_inbounds(data),
        tested=t.TESTED_OK if data.get("tested") else t.TESTED_NO,
    )
    await render(event, app, text, panel_summary(AvPanelCB(action="list")))


@router.message(StateFilter(PanelForm.confirm), NOT_COMMAND)
async def msg_confirm_buttons(message: Message, app: App, state: FSMContext) -> None:
    await _show_summary(message, app, state)


@router.callback_query(AvPanelFormCB.filter(F.action == "save"), StateFilter(PanelForm.confirm))
async def cb_save_panel(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    if not await _once(app, f"panel:{data.get('nonce')}"):
        await _toast(call, t.FORM_EXPIRED)
        return
    if await _name_taken(session, data["name"]):
        await state.update_data(nonce=secrets.token_hex(8))
        await _ask(call, app, state, PanelForm.name, error=t.ERR_NAME_TAKEN)
        return
    panel = Panel(
        name=data["name"],
        type=data["type"],
        base_url=data["base_url"],
        username=data["username"],
        password_enc=data["password_enc"],
        api_token_enc=data.get("api_token_enc"),
        sub_url=data.get("sub_url"),
        options=build_options(
            data["type"],
            data.get("verify_ssl", True),
            data.get("inbounds") or [],
            data.get("selected") or [],
            data.get("manual_ids") or [],
        ),
        is_active=True,
    )
    session.add(panel)
    await session.commit()
    await state.clear()
    text = t.PANEL_SAVED.format(name=esc(panel.name), hint=t.PANEL_SAVED_TEST_HINT)
    kb = (
        Kb()
        .row(
            blue(t.BTN_PANEL_TEST, AvPanelCB(action="test", id=panel.id)),
            blue(t.BTN_PANEL_VIEW, AvPanelCB(action="view", id=panel.id)),
        )
        .back(AvPanelCB(action="list"))
    )
    await render(call, app, text, kb.markup())


# ================================================================= edit


EDIT_FIELDS = (
    ("name", t.BTN_F_NAME),
    ("base_url", t.BTN_F_URL),
    ("username", t.BTN_F_USERNAME),
    ("password", t.BTN_F_PASSWORD),
    ("api_token", t.BTN_F_TOKEN),
    ("sub_url", t.BTN_F_SUB_URL),
)
SECRET_FIELDS = {"password": "password_enc", "api_token": "api_token_enc"}
QUESTIONS = {
    "name": t.PANEL_ASK_NAME,
    "base_url": t.PANEL_ASK_URL,
    "username": t.PANEL_ASK_USERNAME,
    "password": t.PANEL_ASK_PASSWORD,
    "api_token": t.PANEL_EDIT_TOKEN,
    "sub_url": t.PANEL_EDIT_SUB_URL,
}


async def show_edit_menu(event: Message | CallbackQuery, app: App, panel: Panel) -> None:
    kb = Kb()
    buttons = [
        blue(label, AvPanelCB(action="edit_field", id=panel.id, arg=field))
        for field, label in EDIT_FIELDS
        if not (field == "api_token" and panel.type == PanelType.HMPANEL.value)
    ]
    kb.rows(buttons, width=2)
    ssl_on = (panel.options or {}).get("verify_ssl", True)
    kb.row(
        blue(t.BTN_F_SSL_ON if ssl_on else t.BTN_F_SSL_OFF, AvPanelCB(action="ssl", id=panel.id)),
        blue(
            t.BTN_F_GROUPS if panel.type == PanelType.PASARGUARD.value else t.BTN_F_INBOUNDS,
            AvPanelCB(action="edit_field", id=panel.id, arg="inbounds"),
        ),
    )
    kb.back(AvPanelCB(action="view", id=panel.id))
    await render(event, app, t.PANEL_EDIT_MENU.format(name=esc(panel.name)), kb.markup())


@router.callback_query(AvPanelCB.filter(F.action == "edit"))
async def cb_edit_menu(call: CallbackQuery, callback_data: AvPanelCB, app: App, session: AsyncSession, state: FSMContext) -> None:
    await _leave_form(call, state)
    panel = await _panel_or_alert(call, session, callback_data.id)
    if panel is None:
        await show_panels(call, app, session)
        return
    await show_edit_menu(call, app, panel)


@router.callback_query(AvPanelCB.filter(F.action == "ssl"))
async def cb_edit_ssl(call: CallbackQuery, callback_data: AvPanelCB, app: App, session: AsyncSession) -> None:
    panel = (
        await session.execute(select(Panel).where(Panel.id == callback_data.id).with_for_update())
    ).scalar_one_or_none()
    if panel is None:
        await _toast(call, common.NOT_FOUND, alert=True)
        await show_panels(call, app, session)
        return
    options = dict(panel.options or {})
    options["verify_ssl"] = not options.get("verify_ssl", True)
    panel.options = options
    await session.flush()
    await _toast(call, t.SSL_CHANGED.format(state="فعال" if options["verify_ssl"] else "غیرفعال"))
    await show_edit_menu(call, app, panel)


def _current_text(panel: Panel, field: str) -> str:
    if field in SECRET_FIELDS:
        value = getattr(panel, SECRET_FIELDS[field])
        return t.CURRENT_VALUE.format(value=t.SECRET_HIDDEN if value else t.TOKEN_UNSET)
    value = getattr(panel, field)
    return t.CURRENT_VALUE.format(value=f"<code>{esc(value)}</code>" if value else t.NONE)


async def _ask_edit(event: Message | CallbackQuery, app: App, panel: Panel, field: str, *, error: str | None = None, secret: bool = False) -> None:
    label = t.PANEL_FIELD_LABELS[field]
    question = QUESTIONS[field]
    if field == "sub_url":
        question += SUB_URL_HINTS.get(panel.type, "")
    text = t.PANEL_EDIT_ASK.format(label=label, name=esc(panel.name), current=_current_text(panel, field), question=question)
    if error:
        text = f"{error}\n\n{text}"
    kb = Kb()
    if field in ("api_token", "sub_url") and getattr(panel, SECRET_FIELDS.get(field, field)):
        kb.row(red(t.BTN_CLEAR_VALUE, AvPanelFormCB(action="clear")))
    kb.cancel(AvPanelCB(action="view", id=panel.id))
    if isinstance(event, Message):
        await render(event, app, text, kb.markup(), delete_user_message=secret)
    else:
        await render(event, app, text, kb.markup())


@router.callback_query(AvPanelCB.filter(F.action == "edit_field"))
async def cb_edit_field(
    call: CallbackQuery, callback_data: AvPanelCB, app: App, session: AsyncSession, state: FSMContext
) -> None:
    await state.clear()
    panel = await _panel_or_alert(call, session, callback_data.id)
    if panel is None:
        await show_panels(call, app, session)
        return
    field = callback_data.arg
    if field == "inbounds":
        await state.set_data({"mode": "edit", "panel_id": panel.id, "type": panel.type, "nonce": secrets.token_hex(8)})
        await connect_and_fetch(call, app, session, state)
        return
    if field not in QUESTIONS:
        await _toast(call, common.NOT_FOUND)
        await show_edit_menu(call, app, panel)
        return
    await state.set_state(PanelEdit.value)
    await state.set_data({"panel_id": panel.id, "field": field, "nonce": secrets.token_hex(8)})
    await _ask_edit(call, app, panel, field)


async def _edit_target(event: Message | CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> tuple[Panel | None, str, dict[str, Any]]:
    data = await state.get_data()
    panel = await session.get(Panel, int(data.get("panel_id") or 0))
    if panel is None:
        await state.clear()
        if isinstance(event, CallbackQuery):
            await _toast(event, common.NOT_FOUND, alert=True)
        await show_panels(event, app, session)
    return panel, str(data.get("field")), data


@router.message(StateFilter(PanelEdit.value), NOT_COMMAND)
async def msg_edit_value(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    panel, field, _ = await _edit_target(message, app, session, state)
    if panel is None:
        return
    secret = field in SECRET_FIELDS
    value, error = await _validate(app, session, field, message.text, panel.type, exclude_id=panel.id)
    if error:
        await _ask_edit(message, app, panel, field, error=error, secret=secret)
        return
    await state.update_data(new=value)
    await _show_edit_confirm(message, app, panel, field, value, state, secret=secret)


@router.callback_query(AvPanelFormCB.filter(F.action == "clear"), StateFilter(PanelEdit.value))
async def cb_edit_clear(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    panel, field, _ = await _edit_target(call, app, session, state)
    if panel is None:
        return
    if field not in ("api_token", "sub_url"):
        await _ask_edit(call, app, panel, field, error=t.USE_BUTTONS)
        return
    await state.update_data(new=None)
    await _show_edit_confirm(call, app, panel, field, None, state)


def _display(field: str, value: Any) -> str:
    if field in SECRET_FIELDS:
        return t.SECRET_HIDDEN if value else t.TOKEN_UNSET
    return f"<code>{esc(value)}</code>" if value else t.NONE


async def _show_edit_confirm(event: Message | CallbackQuery, app: App, panel: Panel, field: str, value: Any,
                             state: FSMContext, *, secret: bool = False) -> None:
    await state.set_state(PanelEdit.confirm)
    old = getattr(panel, SECRET_FIELDS.get(field, field))
    text = t.EDIT_CONFIRM.format(
        label=t.PANEL_FIELD_LABELS[field],
        subject=f"🖧 پنل: «{esc(panel.name)}»\n",
        old=_display(field, old),
        new=_display(field, value),
    )
    markup = confirm_save(AvPanelFormCB(action="save"), AvPanelCB(action="view", id=panel.id))
    if isinstance(event, Message):
        await render(event, app, text, markup, delete_user_message=secret)
    else:
        await render(event, app, text, markup)


@router.message(StateFilter(PanelEdit.confirm), NOT_COMMAND)
async def msg_edit_confirm_buttons(message: Message, app: App, session: AsyncSession, state: FSMContext) -> None:
    panel, field, data = await _edit_target(message, app, session, state)
    if panel is None:
        return
    await _show_edit_confirm(message, app, panel, field, data.get("new"), state, secret=field in SECRET_FIELDS)


@router.callback_query(AvPanelFormCB.filter(F.action == "save"), StateFilter(PanelEdit.confirm))
async def cb_edit_save(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    data = await state.get_data()
    if not await _once(app, f"panel-edit:{data.get('nonce')}"):
        await _toast(call, t.FORM_EXPIRED)
        return
    panel = (
        await session.execute(select(Panel).where(Panel.id == int(data.get("panel_id") or 0)).with_for_update())
    ).scalar_one_or_none()
    await state.clear()
    if panel is None:
        await _toast(call, common.NOT_FOUND, alert=True)
        await show_panels(call, app, session)
        return
    field = str(data.get("field"))
    value = data.get("new")
    if field == "name" and await _name_taken(session, str(value), exclude_id=panel.id):
        await _toast(call, t.ERR_NAME_TAKEN, alert=True)
        await show_edit_menu(call, app, panel)
        return
    setattr(panel, SECRET_FIELDS.get(field, field), value)
    await session.flush()
    await _toast(call, t.SAVED)
    await show_panel(call, app, session, panel)


# ================================================================= stale form buttons


@router.callback_query(AvPanelFormCB.filter())
async def cb_form_expired(call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext) -> None:
    await state.clear()
    await _toast(call, t.FORM_EXPIRED, alert=True)
    await show_panels(call, app, session)


__all__ = ["build_options", "connect_and_fetch", "normalize_url", "router", "show_panel", "show_panels"]

