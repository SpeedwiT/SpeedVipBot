"""Shared-host & webhook management panel (section='host_panel') for Host/Passenger installs."""

from __future__ import annotations

import contextlib
import os
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from aiogram import F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.config import get_settings
from app.core.context import App
from app.db.compat import dialect_name
from app.filters import IsAdmin
from app.keyboards.common import AdminCB
from app import setup_wizard
from app.services import botlicense as bl, github_updater, host_cron
from app.texts import host_panel as t
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc

router = Router(name="admin.host_panel")
router.callback_query.filter(IsAdmin())


class HostPanelCB(CallbackData, prefix="hp"):
    """action: home | sync_wh | set_domain | run_cron | cron_cmd | reload | del_wh | del_wh_ok."""

    action: str


class HostDomainForm(StatesGroup):
    domain = State()


def _upsert_dotenv(env_path: Path, key: str, value: str) -> bool:
    if not env_path.is_file():
        return False
    lines = env_path.read_text(encoding="utf-8").splitlines()
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    newline = f'{key}="{escaped}"'
    replaced = False
    out: list[str] = []
    for line in lines:
        if line.strip().startswith(f"{key}="):
            out.append(newline)
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.append(newline)
    tmp = env_path.with_name(".env.tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o600)
    os.replace(tmp, env_path)
    return True


def _cron_command(app: App) -> tuple[str, str]:
    base = (app.config.webhook_base_url or "").rstrip("/")
    secret = app.config.resolved_cron_secret
    url = f"{base}/cron/tick?key={secret}" if base else f"https://YOUR-DOMAIN/cron/tick?key={secret}"
    cmd = f'curl -fsSkL --max-time 45 "{url}" >/dev/null 2>&1'
    return url, cmd


def _runtime_labels(app: App) -> tuple[str, str]:
    bind = app.session_factory.kw.get("bind")
    db = "SQLite (محلی)" if (bind is not None and dialect_name(bind) == "sqlite") else "PostgreSQL"
    redis_kind = type(app.redis).__name__
    cache = "DbRedis + DbFSMStorage (بدون Redis)" if redis_kind == "DbRedis" else "Redis"
    return db, cache


async def _webhook_status_line(event: CallbackQuery | Message, app: App) -> str:
    expected = (app.config.webhook_base_url or "").rstrip("/")
    expected_full = f"{expected}/bot/webhook/{app.config.resolved_webhook_secret}" if expected else ""
    try:
        info = await event.bot.get_webhook_info()
    except Exception as exc:
        return t.WH_ERR.format(error=esc(type(exc).__name__))
    url = str(getattr(info, "url", "") or "").strip()
    pending = int(getattr(info, "pending_update_count", 0) or 0)
    if not url:
        return t.WH_EMPTY
    if expected_full and url != expected_full:
        return t.WH_MISMATCH.format(url=esc(url))
    return t.WH_OK.format(url=esc(url), pending=pending)


async def show_section(event: CallbackQuery | Message, app: App, note: str = "") -> None:
    root = github_updater.app_root(app)
    db_label, cache_label = _runtime_labels(app)
    wh_line = await _webhook_status_line(event, app)
    cron_info = await host_cron.last_cron_status(app)
    if cron_info and cron_info.get("at"):
        dt = datetime.fromtimestamp(int(cron_info["at"]), tz=timezone.utc)
        ran_list = cron_info.get("ran") or []
        cron_line = t.CRON_STATUS.format(
            at=jdatetime_str(dt, app.config.tz),
            ran=len(ran_list),
            ms=int(cron_info.get("duration_ms") or 0),
        )
    else:
        cron_line = t.CRON_NONE

    locked = setup_wizard.is_setup_locked(root)
    is_vendor = bl.is_vendor(app)
    text = t.SECTION.format(
        db_backend=db_label,
        redis_backend=cache_label,
        webhook_base=esc(app.config.webhook_base_url or "تنظیم نشده"),
        webhook_status=wh_line,
        cron_status=cron_line,
        setup_lock="🔒 قفل‌شده ✅" if locked else "⚠️ باز (نیاز به قفل پس از نصب)",
        update_note=t.HOST_NOTE_VENDOR if is_vendor else t.HOST_NOTE_CUSTOMER,
    )
    if note:
        text = f"{note}\n\n{text}"

    from app.handlers.admin.updater import UpCB

    kb = (
        Kb()
        .row(green(t.BTN_SYNC_WH, HostPanelCB(action="sync_wh")), blue(t.BTN_SET_DOMAIN, HostPanelCB(action="set_domain")))
        .row(green(t.BTN_RUN_CRON, HostPanelCB(action="run_cron")), blue(t.BTN_CRON_CMD, HostPanelCB(action="cron_cmd")))
        .row(blue(t.BTN_RELOAD_PASSENGER, HostPanelCB(action="reload")), blue(t.BTN_GO_MIGRATE, AdminCB(section="backup")))
        .row(blue(t.BTN_GO_UPDATER if is_vendor else t.BTN_GO_UPDATER_PKG, UpCB(action="home")))
        .row(red(t.BTN_DEL_WH, HostPanelCB(action="del_wh")))
        .back(AdminCB(section="home"))
    )
    await render(event, app, text, kb.markup())


@router.callback_query(AdminCB.filter(F.section == "host_panel"))
@router.callback_query(HostPanelCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    if not app.config.is_super_admin(call.from_user.id):
        await call.answer(t.SUPER_ONLY, show_alert=True)
        return
    await show_section(call, app)


@router.callback_query(HostPanelCB.filter(F.action == "sync_wh"))
async def cb_sync_wh(call: CallbackQuery, app: App) -> None:
    if not app.config.is_super_admin(call.from_user.id):
        await call.answer(t.SUPER_ONLY, show_alert=True)
        return
    base = (app.config.webhook_base_url or "").rstrip("/")
    if not base:
        await show_section(call, app, t.SYNC_NO_DOMAIN)
        return
    secret = app.config.resolved_webhook_secret
    url = f"{base}/bot/webhook/{secret}"
    allowed = app.dp.resolve_used_update_types() if app.dp is not None else None
    try:
        await call.bot.set_webhook(url=url, secret_token=secret, allowed_updates=allowed)
    except Exception as exc:
        await show_section(call, app, t.SYNC_FAIL.format(error=esc(type(exc).__name__)))
        return
    await show_section(call, app, t.SYNC_OK.format(url=esc(url)))


@router.callback_query(HostPanelCB.filter(F.action == "set_domain"))
async def cb_set_domain(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not app.config.is_super_admin(call.from_user.id):
        await call.answer(t.SUPER_ONLY, show_alert=True)
        return
    await state.set_state(HostDomainForm.domain)
    await render(
        call,
        app,
        t.ASK_DOMAIN.format(current=esc(app.config.webhook_base_url or "—")),
        Kb().back(HostPanelCB(action="home")).markup(),
    )


@router.message(HostDomainForm.domain, F.text)
async def msg_set_domain(message: Message, app: App, state: FSMContext) -> None:
    if not app.config.is_super_admin(message.from_user.id):
        return
    raw = (message.text or "").strip().rstrip("/")
    parsed = urlparse(raw)
    if parsed.scheme != "https" or not parsed.netloc:
        await render(message, app, t.DOMAIN_INVALID, Kb().back(HostPanelCB(action="home")).markup())
        return
    domain = f"https://{parsed.netloc}"
    await state.clear()
    app.config = app.config.model_copy(update={"webhook_base_url": domain})
    root = github_updater.app_root(app)
    with contextlib.suppress(OSError):
        _upsert_dotenv(root / ".env", "WEBHOOK_BASE_URL", domain)
    get_settings.cache_clear()

    secret = app.config.resolved_webhook_secret
    url = f"{domain}/bot/webhook/{secret}"
    allowed = app.dp.resolve_used_update_types() if app.dp is not None else None
    wh_note = " و وب‌هوک نیز همگام‌سازی شد ✅"
    try:
        await message.bot.set_webhook(url=url, secret_token=secret, allowed_updates=allowed)
    except Exception as exc:
        wh_note = f" (همگام‌سازی وب‌هوک انجام نشد: {type(exc).__name__})"
    await show_section(message, app, t.DOMAIN_SAVED.format(domain=esc(domain), webhook_note=wh_note))


@router.callback_query(HostPanelCB.filter(F.action == "run_cron"))
async def cb_run_cron(call: CallbackQuery, app: App) -> None:
    if not app.config.is_super_admin(call.from_user.id):
        await call.answer(t.SUPER_ONLY, show_alert=True)
        return
    await call.answer(t.CRON_RUNNING)
    res = await host_cron.run_cron_tick(app, call.bot, force=True)
    if res.get("busy"):
        await show_section(call, app, t.CRON_BUSY)
        return
    ran = res.get("ran") or []
    note = t.CRON_RAN.format(
        count=len(ran),
        names=", ".join(esc(x) for x in ran[:6]) or "—",
        ms=int(res.get("duration_ms") or 0),
    )
    await show_section(call, app, note)


@router.callback_query(HostPanelCB.filter(F.action == "cron_cmd"))
async def cb_cron_cmd(call: CallbackQuery, app: App) -> None:
    if not app.config.is_super_admin(call.from_user.id):
        await call.answer(t.SUPER_ONLY, show_alert=True)
        return
    url, cmd = _cron_command(app)
    await render(
        call,
        app,
        t.CRON_CMD_SCREEN.format(cmd=esc(cmd), url=esc(url)),
        Kb().back(HostPanelCB(action="home")).markup(),
    )


@router.callback_query(HostPanelCB.filter(F.action == "reload"))
async def cb_reload(call: CallbackQuery, app: App) -> None:
    if not app.config.is_super_admin(call.from_user.id):
        await call.answer(t.SUPER_ONLY, show_alert=True)
        return
    ok = github_updater.touch_passenger_restart(github_updater.app_root(app))
    await show_section(call, app, t.RELOADED if ok else t.RELOAD_FAIL)


@router.callback_query(HostPanelCB.filter(F.action == "del_wh"))
async def cb_del_wh(call: CallbackQuery, app: App) -> None:
    if not app.config.is_super_admin(call.from_user.id):
        await call.answer(t.SUPER_ONLY, show_alert=True)
        return
    kb = Kb().row(red(t.BTN_DEL_WH_OK, HostPanelCB(action="del_wh_ok"))).back(HostPanelCB(action="home"))
    await render(call, app, t.DEL_WH_CONFIRM, kb.markup())


@router.callback_query(HostPanelCB.filter(F.action == "del_wh_ok"))
async def cb_del_wh_ok(call: CallbackQuery, app: App) -> None:
    if not app.config.is_super_admin(call.from_user.id):
        await call.answer(t.SUPER_ONLY, show_alert=True)
        return
    try:
        await call.bot.delete_webhook(drop_pending_updates=False)
    except Exception as exc:
        await show_section(call, app, t.DEL_WH_FAIL.format(error=esc(type(exc).__name__)))
        return
    await show_section(call, app, t.DEL_WH_DONE)
