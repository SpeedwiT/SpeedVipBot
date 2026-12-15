"""In-bot updater (section='updater'): check for a new version and install it through `SpeediT agent` on the
host (see app.services.updater). Only the super admins of .env and creators may use it."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from datetime import datetime

from aiogram import F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app import __version__
from app.core.context import App
from app.filters import IsAdmin
from app.keyboards.common import AdminCB
from app.services import botlicense as bl
from app.services import github_updater, updater
from app.services.settings import K
from app.texts import updater as t
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, fit

router = Router(name="admin.updater")
router.callback_query.filter(IsAdmin())

CHECK_WAIT = 25  # seconds the screen waits for the agent's answer
POLL = 1.0


class UpdateNotesForm(StatesGroup):
    text = State()


class UpGhForm(StatesGroup):
    repo = State()
    branch = State()
    token = State()


class UpCB(CallbackData, prefix="up"):
    """action: home | check | install | confirm | auto | notes | provider | gh | gh_repo | gh_branch |
    gh_token | gh_clear."""

    action: str


async def _allowed(app: App, user_id: int) -> bool:
    return app.config.is_super_admin(user_id) or await bl.is_creator(app, user_id)


async def _gh_allowed(app: App, user_id: int) -> bool:
    return bl.is_vendor(app) and await _allowed(app, user_id)


def _when(app: App, value: datetime | None) -> str:
    return jdatetime_str(value, app.config.tz) if value else "—"


def _last(app: App, status: updater.AgentStatus | None) -> str:
    if status is None:
        return t.LAST_NONE
    at = _when(app, status.at)
    if status.state == "running":
        return t.LAST_RUNNING.format(at=at)
    if status.state == "failed":
        return t.LAST_FAILED.format(at=at, message=esc(fit(status.message, 600)))
    if status.action != "check":
        return t.LAST_NONE
    if status.update_available:
        changes = ""
        if status.changes:
            changes = t.CHANGES_TITLE + "".join(t.CHANGE_LINE.format(line=esc(fit(line, 90))) for line in status.changes[:10])
        return t.LAST_CHECK_NEW.format(at=at, current=esc(status.current), latest=esc(status.latest), changes=changes)
    return t.LAST_CHECK_SAME.format(at=at)


def _host_mode(app: App) -> bool:
    return github_updater.is_host_environment(app)


def _host_last(app: App, check: github_updater.HostCheckResult | None) -> str:
    if check is None:
        return t.LAST_NONE
    dt = None
    if check.at:
        with contextlib.suppress(ValueError):
            dt = datetime.fromisoformat(check.at)
    at = _when(app, dt)
    if not check.ok:
        return t.LAST_FAILED.format(at=at, message=esc(fit(check.error or "—", 600)))
    if check.update_available:
        structured = github_updater.format_structured_changelog(check.changes, notes=check.notes)
        changes = f"\n{structured}\n" if structured else ""
        return t.LAST_CHECK_NEW.format(at=at, current=esc(check.current), latest=esc(check.latest), changes=changes)
    return t.LAST_CHECK_SAME.format(at=at)


async def _customer_source_label(app: App, gh: github_updater.GitHubConfig, *, docker_mode: bool = False) -> str:
    if gh.configured:
        if bl.is_vendor(app):
            tpl = t.SOURCE_GH_PRIVATE if gh.is_private else t.SOURCE_GH_PUBLIC
            return tpl.format(repo=esc(gh.repo), branch=esc(gh.branch))
        return t.SOURCE_GH_PRIVATE_CUSTOMER if gh.is_private else t.SOURCE_GH_PUBLIC_CUSTOMER
    if docker_mode:
        from pathlib import Path
        import json as _json

        sync_file = Path(app.config.control_dir) / "github_sync.json"
        if sync_file.is_file():
            with contextlib.suppress(Exception):
                raw = _json.loads(sync_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("repo"):
                    return t.SOURCE_GH_PRIVATE_CUSTOMER if raw.get("token") else t.SOURCE_GH_PUBLIC_CUSTOMER
        return t.SOURCE_PACKAGE if updater.install_mode(app) == "package" else t.SOURCE_GIT
    return t.SOURCE_PACKAGE if not bl.is_vendor(app) else t.SOURCE_GIT


async def show_section(event: CallbackQuery | Message, app: App, note: str = "") -> None:
    if app.config.managed:  # hosted tenant: updates go through the provider, not a local agent
        text = t.MANAGED_SECTION.format(version=__version__)
        kb = Kb().row(green(t.BTN_MANAGED_UPDATE, UpCB(action="provider"))).back(AdminCB(section="home"))
        await render(event, app, f"{note}\n\n{text}" if note else text, kb.markup())
        return
    if _host_mode(app):
        gh = await github_updater.resolve_github_config(app)
        last_check = await github_updater.read_last_check(app)
        source_label = await _customer_source_label(app, gh, docker_mode=False)
        text = t.SECTION.format(
            version=__version__,
            build=esc(github_updater.current_host_build(app)),
            source=source_label,
            agent=t.HOST_MODE_OK,
            last=_host_last(app, last_check),
        )
        kb = Kb().row(green(t.BTN_UP_CHECK, UpCB(action="check")), blue(t.BTN_UP_REFRESH, UpCB(action="home")))
        if last_check is not None and last_check.ok and last_check.update_available:
            kb.row(green(t.BTN_UP_INSTALL, UpCB(action="install")))
        if bl.is_vendor(app):
            kb.row(blue(t.BTN_UP_GITHUB, UpCB(action="gh")), blue(t.BTN_UP_NOTES, UpCB(action="notes")))
        else:
            from app.keyboards.botlicense import BlCB

            kb.row(blue(t.BTN_UP_SERVER, BlCB(action="server")))
        kb.back(AdminCB(section="home"))
        await render(event, app, f"{note}\n\n{text}" if note else text, kb.markup())
        return
    status = updater.read_status(app)
    gh = await github_updater.resolve_github_config(app)
    source_label = await _customer_source_label(app, gh, docker_mode=True)
    text = t.SECTION.format(
        version=__version__, build=esc(updater.current_build(app)),
        source=source_label,
        agent=t.AGENT_OK if updater.agent_installed(app) else t.AGENT_MISSING,
        last=_last(app, status),
    )
    kb = Kb().row(green(t.BTN_UP_CHECK, UpCB(action="check")), blue(t.BTN_UP_REFRESH, UpCB(action="home")))
    if status is not None and status.update_available:
        kb.row(green(t.BTN_UP_INSTALL, UpCB(action="install")))
    if updater.install_mode(app) == "package" and not bl.is_vendor(app):
        from app.keyboards.botlicense import BlCB

        auto = bool(await app.settings.get(K.UPDATE_AUTO_INSTALL))
        kb.row(
            (green if auto else blue)(t.BTN_UP_AUTO_ON if auto else t.BTN_UP_AUTO_OFF, UpCB(action="auto")),
            blue(t.BTN_UP_SERVER, BlCB(action="server")),
        )
    if bl.is_vendor(app):
        # The seller writes what's new; customers see it in the update notification + on update.
        kb.row(blue(t.BTN_UP_GITHUB, UpCB(action="gh")), blue(t.BTN_UP_NOTES, UpCB(action="notes")))
    kb.back(AdminCB(section="home"))
    await render(event, app, f"{note}\n\n{text}" if note else text, kb.markup())


@router.callback_query(AdminCB.filter(F.section == "updater"))
@router.callback_query(UpCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    if not await _allowed(app, call.from_user.id):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    await show_section(call, app)


@router.callback_query(UpCB.filter(F.action == "auto"))
async def cb_auto(call: CallbackQuery, app: App) -> None:
    if not await _allowed(app, call.from_user.id):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    new = not await app.settings.get(K.UPDATE_AUTO_INSTALL)
    await app.settings.set(K.UPDATE_AUTO_INSTALL, new)
    await show_section(call, app, t.AUTO_ON if new else t.AUTO_OFF)


@router.callback_query(UpCB.filter(F.action == "check"))
async def cb_check(call: CallbackQuery, app: App) -> None:
    if not await _allowed(app, call.from_user.id):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    if _host_mode(app):
        await call.answer(t.CHECKING)
        await github_updater.check_host_updates(app)
        await show_section(call, app)
        return
    if updater.request_pending(app):
        await call.answer(t.BUSY, show_alert=True)
        return
    try:
        request_id = await updater.send_request(app, "check", call.from_user.id)
    except OSError:
        await show_section(call, app, t.WRITE_FAILED)
        return
    await call.answer(t.CHECKING)
    waited = 0.0
    while waited < CHECK_WAIT:
        await asyncio.sleep(POLL)
        waited += POLL
        status = updater.read_status(app)
        if status is not None and status.id == request_id and status.finished:
            await updater.finished_pending(app)
            await show_section(call, app)
            return
    updater.clear_request(app, request_id)
    pending_row = await updater.pending(app)
    if pending_row is not None and pending_row.get("id") == request_id:
        await app.settings.set(K.UPDATE_PENDING, None)
    await show_section(call, app, t.NO_ANSWER)


@router.callback_query(UpCB.filter(F.action == "install"))
async def cb_install(call: CallbackQuery, app: App) -> None:
    if not await _allowed(app, call.from_user.id):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    if _host_mode(app):
        last_check = await github_updater.read_last_check(app)
        if last_check is None or not last_check.ok or not last_check.update_available:
            await show_section(call, app)
            return
        kb = Kb().row(green(t.BTN_UP_CONFIRM, UpCB(action="confirm"))).back(UpCB(action="home"))
        await render(call, app, t.CONFIRM.format(current=esc(last_check.current), latest=esc(last_check.latest)), kb.markup())
        return
    status = updater.read_status(app)
    if status is None or not status.update_available:
        await show_section(call, app)
        return
    kb = Kb().row(green(t.BTN_UP_CONFIRM, UpCB(action="confirm"))).back(UpCB(action="home"))
    await render(call, app, t.CONFIRM.format(current=esc(status.current), latest=esc(status.latest)), kb.markup())


@router.callback_query(UpCB.filter(F.action == "confirm"))
async def cb_confirm(call: CallbackQuery, app: App) -> None:
    if not await _allowed(app, call.from_user.id):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    if _host_mode(app):
        lock_key = "updater:host_busy"
        locked = True
        with contextlib.suppress(Exception):
            locked = bool(await app.redis.set(lock_key, "1", nx=True, ex=180))
        if not locked:
            await call.answer(t.BUSY, show_alert=True)
            return
        try:
            await call.answer()
            await render(call, app, t.HOST_UPDATING, Kb().back(UpCB(action="home")).markup())
            outcome = await github_updater.install_host_update(app)
            if outcome.ok:
                structured = github_updater.format_structured_changelog(outcome.changes, notes=outcome.notes)
                changelog_block = f"\n{structured}\n" if structured else ""
                msg = t.HOST_DONE.format(
                    prev=esc(outcome.previous_build),
                    new=esc(outcome.new_build),
                    files=outcome.updated_files,
                    backup=esc(outcome.backup_name or "—"),
                    reloaded="✅ انجام شد" if outcome.restarted_passenger else "⚠️ دستی انجام دهید",
                    changelog=changelog_block,
                )
                from app.services.notify import admin_targets, safe_send

                for uid in await admin_targets(app):
                    if uid and uid != call.from_user.id:
                        with contextlib.suppress(Exception):
                            await safe_send(call.bot, uid, msg)
            else:
                msg = t.HOST_FAILED.format(message=esc(fit(outcome.error or "—", 600)))
            await render(call, app, msg, Kb().back(UpCB(action="home")).markup())
        finally:
            with contextlib.suppress(Exception):
                await app.redis.delete(lock_key)
        return
    await updater.finished_pending(app)
    if updater.request_pending(app) or await updater.pending(app):
        await call.answer(t.BUSY, show_alert=True)
        return
    try:
        await updater.send_request(app, "update", call.from_user.id)
    except OSError:
        await show_section(call, app, t.WRITE_FAILED)
        return
    await render(call, app, t.STARTED, Kb().row(blue(t.BTN_UP_REFRESH, UpCB(action="home"))).markup())


async def _show_gh_settings(event: CallbackQuery | Message, app: App, note: str = "") -> None:
    gh = await github_updater.resolve_github_config(app)
    text = t.GH_SECTION.format(
        repo=esc(gh.repo) or t.GH_NOT_SET,
        branch=esc(gh.branch or "main"),
        privacy=t.GH_PRIVACY_PRIVATE if gh.is_private else t.GH_PRIVACY_PUBLIC,
        token=esc(gh.masked_token),
    )
    kb = Kb().row(blue(t.BTN_GH_REPO, UpCB(action="gh_repo")), blue(t.BTN_GH_BRANCH, UpCB(action="gh_branch")))
    if gh.is_private:
        kb.row(green(t.BTN_GH_TOKEN, UpCB(action="gh_token")), red(t.BTN_GH_CLEAR_TOKEN, UpCB(action="gh_clear")))
    else:
        kb.row(green(t.BTN_GH_TOKEN, UpCB(action="gh_token")))
    kb.back(UpCB(action="home"))
    await render(event, app, f"{note}\n\n{text}" if note else text, kb.markup())


@router.callback_query(UpCB.filter(F.action == "gh"))
async def cb_gh(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    if not await _gh_allowed(app, call.from_user.id):
        await call.answer(t.GH_VENDOR_ONLY, show_alert=True)
        return
    await _show_gh_settings(call, app)


@router.callback_query(UpCB.filter(F.action == "gh_repo"))
async def cb_gh_repo(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not await _gh_allowed(app, call.from_user.id):
        await call.answer(t.GH_VENDOR_ONLY, show_alert=True)
        return
    await state.set_state(UpGhForm.repo)
    await render(call, app, t.GH_ASK_REPO, Kb().back(UpCB(action="gh")).markup())


@router.message(UpGhForm.repo, F.text)
async def msg_gh_repo(message: Message, app: App, state: FSMContext) -> None:
    if not await _gh_allowed(app, message.from_user.id):
        return
    raw = (message.text or "").strip()
    if raw == "-":
        await state.clear()
        await app.settings.set(K.GITHUB_REPO, "")
        await _show_gh_settings(message, app, t.GH_REPO_CLEARED)
        return
    try:
        repo = github_updater.parse_github_repo(raw)
    except ValueError as exc:
        await render(message, app, t.GH_REPO_INVALID.format(error=esc(str(exc))), Kb().back(UpCB(action="gh")).markup())
        return
    await state.clear()
    await app.settings.set(K.GITHUB_REPO, repo)
    await _show_gh_settings(message, app, t.GH_REPO_SAVED.format(value=esc(repo)))


@router.callback_query(UpCB.filter(F.action == "gh_branch"))
async def cb_gh_branch(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not await _gh_allowed(app, call.from_user.id):
        await call.answer(t.GH_VENDOR_ONLY, show_alert=True)
        return
    gh = await github_updater.resolve_github_config(app)
    await state.set_state(UpGhForm.branch)
    await render(call, app, t.GH_ASK_BRANCH.format(current=esc(gh.branch or "main")), Kb().back(UpCB(action="gh")).markup())


@router.message(UpGhForm.branch, F.text)
async def msg_gh_branch(message: Message, app: App, state: FSMContext) -> None:
    if not await _gh_allowed(app, message.from_user.id):
        return
    branch = (message.text or "").strip().lstrip("/")[:120] or "main"
    await state.clear()
    await app.settings.set(K.GITHUB_BRANCH, branch)
    await _show_gh_settings(message, app, t.GH_BRANCH_SAVED.format(value=esc(branch)))


@router.callback_query(UpCB.filter(F.action == "gh_token"))
async def cb_gh_token(call: CallbackQuery, app: App, state: FSMContext) -> None:
    if not await _gh_allowed(app, call.from_user.id):
        await call.answer(t.GH_VENDOR_ONLY, show_alert=True)
        return
    await state.set_state(UpGhForm.token)
    await render(call, app, t.GH_ASK_TOKEN, Kb().back(UpCB(action="gh")).markup())


@router.message(UpGhForm.token, F.text)
async def msg_gh_token(message: Message, app: App, state: FSMContext) -> None:
    if not await _gh_allowed(app, message.from_user.id):
        return
    token = (message.text or "").strip()
    with contextlib.suppress(Exception):
        await message.delete()
    await state.clear()
    if token == "-":
        await app.settings.set(K.GITHUB_TOKEN, "")
        await _show_gh_settings(message, app, t.GH_TOKEN_CLEARED)
        return
    await app.settings.set(K.GITHUB_TOKEN, token)
    await _show_gh_settings(message, app, t.GH_TOKEN_SAVED)


@router.callback_query(UpCB.filter(F.action == "gh_clear"))
async def cb_gh_clear(call: CallbackQuery, app: App) -> None:
    if not await _gh_allowed(app, call.from_user.id):
        await call.answer(t.GH_VENDOR_ONLY, show_alert=True)
        return
    await app.settings.set(K.GITHUB_TOKEN, "")
    await _show_gh_settings(call, app, t.GH_TOKEN_CLEARED)


@router.callback_query(UpCB.filter(F.action == "notes"))
async def cb_notes(call: CallbackQuery, app: App, state: FSMContext) -> None:
    """Seller: edit the release notes shown to customers when a new version is available."""
    if not await _allowed(app, call.from_user.id) or not bl.is_vendor(app):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    current = str(await app.settings.get(K.UPDATE_NOTES) or "")
    await state.set_state(UpdateNotesForm.text)
    await render(call, app, t.NOTES_ASK.format(current=esc(current) or t.NOTES_NONE),
                 Kb().back(UpCB(action="home")).markup())


@router.message(UpdateNotesForm.text, F.text)
async def msg_notes(message: Message, app: App, state: FSMContext) -> None:
    await state.clear()
    text = (message.text or "").strip()
    value = "" if text == "-" else text[:2000]
    await app.settings.set(K.UPDATE_NOTES, value)
    await show_section(message, app, t.NOTES_SAVED)


@router.callback_query(UpCB.filter(F.action == "provider"))
async def cb_provider_update(call: CallbackQuery, app: App) -> None:
    """Hosted tenant: ask the provider to rebuild/update this bot."""
    if not await _allowed(app, call.from_user.id):
        await call.answer(t.NOT_ALLOWED, show_alert=True)
        return
    try:
        await bl.request_managed_update(app)
    except bl.BotLicenseError:
        await show_section(call, app, t.MANAGED_FAILED)
        return
    await render(call, app, t.MANAGED_REQUESTED, Kb().back(AdminCB(section="home")).markup())


logger = logging.getLogger(__name__)


async def _ai_changelog(app: App, bot_username: str | None, changes: list[str]) -> str:
    """A short Persian summary of the commit subjects (features added / bugs fixed), when AI is set up."""
    from app.services.ai.client import OpenRouterClient

    client = await OpenRouterClient.for_app(app, bot_username=bot_username)
    prompt = (
        "این فهرست پیام‌های کامیتِ یک ربات تلگرامِ فروش سرویس است. آن را به فارسیِ روان خلاصه کن: "
        "«چه قابلیت‌هایی اضافه شده» و «چه باگ‌هایی رفع شده». فقط چند بولت کوتاه فارسی بده (با «•»)، "
        "بدون اصطلاحات فنی گیت و بدون هش کامیت.\n\n" + "\n".join(changes[:20])
    )
    res = await client.complete([{"role": "user", "content": prompt}], max_tokens=400)
    return (res.content or "").strip()


async def _updated_message(app: App, bot_username: str | None, status: updater.AgentStatus) -> str:
    to = ""
    if status.latest and status.latest != status.current:
        to = f" ← <code>{esc(status.latest)}</code>"
    changes = list(status.changes or [])
    body, summary = "", ""
    if changes:
        with contextlib.suppress(Exception):
            summary = await _ai_changelog(app, bot_username, changes)
    if summary:
        body += t.UPDATED_SUMMARY_HEADER + esc(summary) + "\n"
    if changes:
        structured = github_updater.format_structured_changelog(changes)
        if structured:
            body += ("\n" if body else "") + structured
        else:
            body += t.UPDATED_CHANGES_HEADER + "".join(t.CHANGE_LINE.format(line=esc(fit(c, 90))) for c in changes[:12])
    if not body:
        body = t.UPDATED_NO_CHANGES
    return t.UPDATED_NOTIFY.format(current=esc(status.current), to=to, body=body)


async def notify_finished(app: App, bot, bot_username: str | None = None) -> None:
    """Called once on startup: if the bot just restarted from an update, tell the admin who asked
    (and the super admins) the result — so every update reliably reports back, with a changelog."""
    from app.services.notify import admin_targets, safe_send

    try:
        done = await updater.finished_pending(app)
    except Exception:
        logger.warning("update reconcile failed", exc_info=True)
        return
    if not done:
        return
    current, status = done
    if status is None or status.action != "update":
        return
    if status.state == "done":
        text = await _updated_message(app, bot_username, status)
    else:
        text = t.FAILED_NOTIFY.format(message=esc(fit(status.message or "—", 600)))
    who = int(current.get("by") or 0)
    targets: list[int] = []
    for uid in ([who] if who else []) + list(await admin_targets(app)):
        if uid and uid not in targets:
            targets.append(uid)
    for uid in targets:
        with contextlib.suppress(Exception):
            await safe_send(bot, uid, text)
