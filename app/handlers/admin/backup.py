"""Backups admin (section='backup'): manual backup, automatic schedule, server files, restore.

Owner: feature H. Every admin may create/download backups and change the schedule; restoring is
reserved for super admins (ADMIN_IDS in .env).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message, MessageOriginChannel, MessageOriginChat
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.filters import IsAdmin, IsPrivate
from app.jobs import backup as jobs
from app.keyboards import backup as kb
from app.keyboards.backup import BackupCB
from app.keyboards.common import AdminCB
from app.services import backup as svc
from app.services import config_backup
from app.services.settings import K
from app.states.backup import BackupStates
from app.texts import backup as t
from app.texts import common
from app.ui.screen import remember_screen
from app.ui.screen import render
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, num, parse_int, to_en_digits

logger = logging.getLogger(__name__)

router = Router(name="admin.backup")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

CHAT_TITLE_KEY = "vipbot:backup:chat_title:{chat_id}"
NOW_LOCK_KEY = "vipbot:backup:now:{admin_id}"
ONCE_KEY = "vipbot:backup:once:{token}"
_CHANNEL_RE = re.compile(r"^@([A-Za-z][A-Za-z0-9_]{3,31})$")
_ID_RE = re.compile(r"^-?\d{5,20}$")


# ================================================================ helpers


def _stamp(name: str) -> str:
    return name[len(svc.PREFIX) : -len(svc.SUFFIX)]


def _name(stamp: str) -> str:
    return f"{svc.PREFIX}{stamp}{svc.SUFFIX}"


async def _use_worker(app: App) -> bool:
    """Run long operations in the worker when one is alive; otherwise inline in the bot process."""
    queue = app.queue
    if queue is None:
        return False
    getter = getattr(queue, "get", None)
    if getter is None:  # a queue without Redis access (tests): trust it
        return True
    from app.worker import HEARTBEAT_KEY

    try:
        return bool(await getter(HEARTBEAT_KEY))
    except Exception:
        return False


async def _claim(app: App, key: str, ttl: int) -> bool:
    try:
        return bool(await app.redis.set(key, 1, nx=True, ex=ttl))
    except Exception:
        return True


async def _chat_title(app: App, bot: Bot, chat_id: int) -> str:
    key = CHAT_TITLE_KEY.format(chat_id=chat_id)
    with contextlib.suppress(Exception):
        cached = await app.redis.get(key)
        if cached:
            return cached.decode()
    try:
        chat = await bot.get_chat(chat_id)
        title = chat.title or (f"@{chat.username}" if chat.username else str(chat_id))
    except TelegramAPIError:
        return str(chat_id)
    with contextlib.suppress(Exception):
        await app.redis.set(key, title, ex=7 * 24 * 3600)
    return title


async def _destination_text(app: App, bot: Bot) -> str:
    chat_id = await app.settings.get(K.BACKUP_CHAT_ID)
    if not chat_id:
        return t.DEST_ADMINS
    return t.DEST_CHANNEL.format(title=esc(await _chat_title(app, bot, int(chat_id))), chat_id=int(chat_id))


async def section_text(app: App, bot: Bot) -> str:
    values = await app.settings.get_many(
        K.BACKUP_AUTO_ENABLED, K.BACKUP_INTERVAL_HOURS, K.BACKUP_KEEP, K.BACKUP_SEND, K.BACKUP_LAST_AT
    )
    files = await asyncio.to_thread(svc.list_backups, app)
    last_at = svc.last_backup_at(values[K.BACKUP_LAST_AT])
    if files:
        newest = files[0]
        manifest = await asyncio.to_thread(svc.read_manifest_quick, newest.path)
        source = t.SOURCE.get(str((manifest or {}).get("source")), "—")
        when = last_at if last_at and last_at >= newest.created_at else newest.created_at
        last = t.LAST_LINE.format(date=jdatetime_str(when, app.config.tz), size=svc.human_size(newest.size), source=source)
    elif last_at:
        last = f"<b>{jdatetime_str(last_at, app.config.tz)}</b>"
    else:
        last = t.NEVER
    return t.SECTION.format(
        last=last,
        auto=t.ON if values[K.BACKUP_AUTO_ENABLED] else t.OFF,
        interval=values[K.BACKUP_INTERVAL_HOURS],
        keep=values[K.BACKUP_KEEP],
        destination=await _destination_text(app, bot),
        send=t.ON if values[K.BACKUP_SEND] else t.OFF,
        files=len(files),
        total=svc.human_size(sum(f.size for f in files)),
        confidential=t.CONFIDENTIAL,
    )


async def show_section(event: Message | CallbackQuery, app: App, bot: Bot, user_id: int) -> None:
    auto = bool(await app.settings.get(K.BACKUP_AUTO_ENABLED))
    await render(event, app, await section_text(app, bot), kb.section(auto, await can_restore(app, user_id)))


async def _drop_upload(app: App, state: FSMContext) -> None:
    data = await state.get_data()
    path = data.get("bk_path")
    if path and data.get("bk_uploaded"):
        file = Path(path)
        if svc.is_upload(app, file):
            with contextlib.suppress(OSError):
                file.unlink()


async def _send_screen(app: App, bot: Bot, chat_id: int, text: str, markup: Any) -> None:
    message = await bot.send_message(chat_id, text, reply_markup=markup)
    await remember_screen(app, chat_id, message.message_id)


# ================================================================ section


@router.callback_query(AdminCB.filter(F.section == "backup"))
async def cb_section(call: CallbackQuery, state: FSMContext, app: App, bot: Bot) -> None:
    await _drop_upload(app, state)
    await state.clear()
    await show_section(call, app, bot, call.from_user.id)


@router.callback_query(BackupCB.filter(F.action == "cancel"))
async def cb_cancel(call: CallbackQuery, state: FSMContext, app: App, bot: Bot) -> None:
    await _drop_upload(app, state)
    await state.clear()
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(common.CANCELLED)
    await show_section(call, app, bot, call.from_user.id)


@router.callback_query(BackupCB.filter(F.action == "auto"))
async def cb_toggle_auto(call: CallbackQuery, app: App, bot: Bot) -> None:
    await app.settings.set(K.BACKUP_AUTO_ENABLED, not await app.settings.get(K.BACKUP_AUTO_ENABLED))
    await show_section(call, app, bot, call.from_user.id)


# ================================================================ backup now


@router.callback_query(BackupCB.filter(F.action == "migrate"))
async def cb_migrate(call: CallbackQuery, state: FSMContext, app: App, bot: Bot) -> None:
    await state.clear()
    await render(call, app, t.MIGRATE, kb.migrate_menu())


@router.callback_query(BackupCB.filter(F.action.in_({"mig_host", "mig_linux"})))
async def cb_migrate_guide(call: CallbackQuery, callback_data: BackupCB, state: FSMContext, app: App) -> None:
    await state.clear()
    text = t.MIGRATE_TO_HOST if callback_data.action == "mig_host" else t.MIGRATE_TO_LINUX
    await render(call, app, text, kb.migrate_detail())


@router.callback_query(BackupCB.filter(F.action == "mig_zip"))
async def cb_migrate_zip(call: CallbackQuery, app: App, bot: Bot) -> None:
    from aiogram.types import BufferedInputFile

    from app.services import botlicense as bl, licserver
    from app.services.host_package import HOST_ZIP_NAME, build_host_zip

    if not await can_restore(app, call.from_user.id):
        await call.answer(t.SUPER_ONLY, show_alert=True)
        return
    await call.answer()
    bootstrap = {"vendor_bot": str(await app.settings.get("bot_username") or "")} if bl.is_vendor(app) else {}
    try:
        zip_bytes = await asyncio.to_thread(build_host_zip, licserver._source(app), bootstrap=bootstrap or None)
    except Exception:
        await render(call, app, common.ERROR, kb.back_to_section())
        return
    await bot.send_document(
        call.from_user.id,
        BufferedInputFile(zip_bytes, filename=HOST_ZIP_NAME),
        caption="📦 <b>SpeediT-Host.zip</b> — پس از آپلود و Extract روی هاست جدید، در <code>/setup</code> فایل بکاپ را وارد کنید.",
    )


@router.callback_query(BackupCB.filter(F.action == "now"))
async def cb_backup_now(call: CallbackQuery, session: AsyncSession, app: App, bot: Bot) -> None:
    admin_id = call.from_user.id
    if not await _claim(app, NOW_LOCK_KEY.format(admin_id=admin_id), 30):
        await call.answer(t.BUSY, show_alert=True)
        return
    await session.commit()  # release row locks before the long operation
    if await _use_worker(app):
        progress = await render(call, app, t.PROGRESS_QUEUED, kb.progress())
        await app.enqueue("backup_now", admin_id, message_id=progress.message_id)
        return
    progress = await render(call, app, t.PROGRESS, kb.progress())
    await jobs.do_backup_now(app, bot, admin_id, progress.message_id)


# ================================================================ interval / keep


@router.callback_query(BackupCB.filter(F.action == "interval"))
async def cb_interval(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    hours = int(await app.settings.get(K.BACKUP_INTERVAL_HOURS) or 24)
    await render(call, app, t.INTERVAL.format(hours=hours), kb.interval(hours))


@router.callback_query(BackupCB.filter(F.action == "int"))
async def cb_interval_preset(call: CallbackQuery, callback_data: BackupCB, app: App, bot: Bot) -> None:
    hours = parse_int(callback_data.arg)
    if hours not in kb.INTERVAL_PRESETS:
        await call.answer(common.ERROR, show_alert=True)
        return
    await app.settings.set(K.BACKUP_INTERVAL_HOURS, hours)
    with contextlib.suppress(TelegramBadRequest):
        await call.answer(t.SAVED)
    await show_section(call, app, bot, call.from_user.id)


@router.callback_query(BackupCB.filter(F.action == "intc"))
async def cb_interval_custom(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(BackupStates.interval)
    await render(call, app, t.ASK_INTERVAL, kb.cancel())


@router.message(BackupStates.interval)
async def msg_interval(message: Message, state: FSMContext, app: App, bot: Bot) -> None:
    hours = parse_int(message.text)
    if hours is None or not 1 <= hours <= 168:
        await render(message, app, t.BAD_INTERVAL if message.text else common.SEND_TEXT, kb.cancel())
        return
    await app.settings.set(K.BACKUP_INTERVAL_HOURS, hours)
    await state.clear()
    await show_section(message, app, bot, message.from_user.id)


@router.callback_query(BackupCB.filter(F.action == "keep"))
async def cb_keep(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(BackupStates.keep)
    await render(call, app, t.ASK_KEEP.format(keep=await app.settings.get(K.BACKUP_KEEP)), kb.cancel())


@router.message(BackupStates.keep)
async def msg_keep(message: Message, state: FSMContext, app: App, bot: Bot) -> None:
    keep = parse_int(message.text)
    if keep is None or not 1 <= keep <= 100:
        await render(message, app, t.BAD_KEEP if message.text else common.SEND_TEXT, kb.cancel())
        return
    await app.settings.set(K.BACKUP_KEEP, keep)
    await state.clear()
    await asyncio.to_thread(svc.prune, app, keep)
    await show_section(message, app, bot, message.from_user.id)


# ================================================================ destination


async def _show_destination(event: Message | CallbackQuery, app: App, bot: Bot, note: str = "") -> None:
    chat_id = await app.settings.get(K.BACKUP_CHAT_ID)
    send = bool(await app.settings.get(K.BACKUP_SEND))
    text = (note + "\n\n" if note else "") + t.DESTINATION.format(
        destination=await _destination_text(app, bot), send=t.ON if send else t.OFF
    )
    await render(event, app, text, kb.destination(bool(chat_id), send))


@router.callback_query(BackupCB.filter(F.action == "dest"))
async def cb_destination(call: CallbackQuery, state: FSMContext, app: App, bot: Bot) -> None:
    await state.clear()
    await _show_destination(call, app, bot)


@router.callback_query(BackupCB.filter(F.action == "send"))
async def cb_toggle_send(call: CallbackQuery, app: App, bot: Bot) -> None:
    await app.settings.set(K.BACKUP_SEND, not await app.settings.get(K.BACKUP_SEND))
    await _show_destination(call, app, bot)


@router.callback_query(BackupCB.filter(F.action == "dpm"))
async def cb_admins_pm(call: CallbackQuery, app: App, bot: Bot) -> None:
    await app.settings.set(K.BACKUP_CHAT_ID, None)
    await _show_destination(call, app, bot, t.ADMINS_PM_SAVED)


@router.callback_query(BackupCB.filter(F.action == "dset"))
async def cb_set_channel(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(BackupStates.channel)
    await render(call, app, t.ASK_CHANNEL, kb.cancel())


def _channel_ref(message: Message) -> tuple[int | str | None, str | None]:
    origin = message.forward_origin
    if isinstance(origin, MessageOriginChannel):
        return origin.chat.id, origin.chat.title
    if isinstance(origin, MessageOriginChat):
        return origin.sender_chat.id, origin.sender_chat.title
    if origin is not None or not message.text:
        return None, None
    value = to_en_digits(message.text.strip())
    if _ID_RE.match(value):
        return int(value), None
    match = _CHANNEL_RE.match(value)
    if match:
        return f"@{match.group(1)}", None
    if value.startswith(("https://t.me/", "http://t.me/", "t.me/")):
        handle = value.rstrip("/").rsplit("/", 1)[-1]
        if _CHANNEL_RE.match(f"@{handle}"):
            return f"@{handle}", None
    return None, None


@router.message(BackupStates.channel)
async def msg_channel(message: Message, state: FSMContext, app: App, bot: Bot) -> None:
    ref, title = _channel_ref(message)
    if ref is None:
        await render(message, app, t.BAD_CHANNEL, kb.cancel())
        return
    try:
        chat = await bot.get_chat(ref)
        chat_id = chat.id
        title = chat.title or title or (f"@{chat.username}" if chat.username else str(chat_id))
        reachable = chat.type != "private"
        if reachable:
            test = await bot.send_message(chat_id, t.CHANNEL_TEST)
            with contextlib.suppress(TelegramAPIError):
                await bot.delete_message(chat_id, test.message_id)
    except TelegramAPIError as exc:
        logger.info("Backup channel %s rejected: %s", ref, exc)
        reachable = False
    if not reachable:
        await render(message, app, t.CHANNEL_UNREACHABLE, kb.cancel())
        return
    await app.settings.set(K.BACKUP_CHAT_ID, int(chat_id))
    with contextlib.suppress(Exception):
        await app.redis.set(CHAT_TITLE_KEY.format(chat_id=chat_id), title or str(chat_id), ex=7 * 24 * 3600)
    await state.clear()
    await _show_destination(message, app, bot, t.CHANNEL_SAVED.format(title=esc(title or chat_id)))


# ================================================================ files on the server


@router.callback_query(BackupCB.filter(F.action == "files"))
async def cb_files(call: CallbackQuery, callback_data: BackupCB, state: FSMContext, app: App) -> None:
    await state.clear()
    files = await asyncio.to_thread(svc.list_backups, app)
    if not files:
        await render(call, app, t.FILES_EMPTY, kb.back_to_section())
        return
    pages = max(1, (len(files) + kb.FILES_PAGE - 1) // kb.FILES_PAGE)
    page = min(max(0, callback_data.page), pages - 1)
    chunk = files[page * kb.FILES_PAGE : (page + 1) * kb.FILES_PAGE]
    items = [
        (t.FILE_LABEL.format(date=jdatetime_str(f.created_at, app.config.tz), size=svc.human_size(f.size)), _stamp(f.name))
        for f in chunk
    ]
    text = t.FILES.format(count=len(files), total=svc.human_size(sum(f.size for f in files)))
    await render(call, app, text, kb.files(items, page, page + 1 < pages))


async def _file_or_alert(call: CallbackQuery, app: App, stamp: str) -> Path | None:
    path = svc.file_in_dir(app, _name(stamp))
    if path is None:
        await call.answer(t.FILE_GONE, show_alert=True)
    return path


async def _file_screen(app: App, path: Path, user_id: int, page: int) -> tuple[str, Any]:
    stat = path.stat()
    created = svc.created_from_name(path.name)
    manifest = await asyncio.to_thread(svc.read_manifest_quick, path)
    if manifest:
        tables = manifest.get("tables") or {}
        details = t.FILE_DETAILS.format(
            source=t.SOURCE.get(str(manifest.get("source")), esc(manifest.get("source"))),
            version=esc(manifest.get("app_version", "?")),
            users=num(int(tables.get("users", 0))),
            services=num(int(tables.get("services", 0))),
            invoices=num(int(tables.get("invoices", 0))),
        )
    else:
        details = t.FILE_INVALID.format(error=t.ERR_NOT_OURS)
    text = t.FILE.format(
        name=esc(path.name),
        date=jdatetime_str(created.astimezone(timezone.utc) if created else None, app.config.tz),
        size=svc.human_size(stat.st_size),
        details=details,
    )
    markup = kb.file(_stamp(path.name), page, await can_restore(app, user_id), bool(manifest))
    return text, markup


@router.callback_query(BackupCB.filter(F.action == "file"))
async def cb_file(call: CallbackQuery, callback_data: BackupCB, state: FSMContext, app: App) -> None:
    await state.clear()
    path = await _file_or_alert(call, app, callback_data.arg)
    if path is None:
        return
    text, markup = await _file_screen(app, path, call.from_user.id, callback_data.page)
    await render(call, app, text, markup)


@router.callback_query(BackupCB.filter(F.action == "dl"))
async def cb_download(call: CallbackQuery, callback_data: BackupCB, app: App, bot: Bot) -> None:
    path = await _file_or_alert(call, app, callback_data.arg)
    if path is None:
        return
    if path.stat().st_size > svc.send_limit(app):
        await call.answer(t.FILE_TOO_BIG.format(limit=svc.human_size(svc.send_limit(app))), show_alert=True)
        return
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()
    manifest = await asyncio.to_thread(svc.read_manifest_quick, path) or {}
    created = svc.created_from_name(path.name)
    caption = await svc.backup_caption(
        app,
        created_at=created or svc.utcnow(),
        size=path.stat().st_size,
        source=str(manifest.get("source", "?")),
        tables={k: int(v) for k, v in (manifest.get("tables") or {}).items()},
    )
    if isinstance(call.message, Message):
        with contextlib.suppress(TelegramBadRequest):
            await call.message.delete()
    result = await svc.send_backup_file(app, bot, path, caption, [call.from_user.id])
    text, markup = await _file_screen(app, path, call.from_user.id, callback_data.page)
    if not result.sent_to:
        text = common.ERROR + "\n\n" + text
    await _send_screen(app, bot, call.from_user.id, text, markup)


@router.callback_query(BackupCB.filter(F.action == "del"))
async def cb_delete(call: CallbackQuery, callback_data: BackupCB, app: App) -> None:
    path = await _file_or_alert(call, app, callback_data.arg)
    if path is None:
        return
    await render(call, app, t.CONFIRM_DELETE.format(name=esc(path.name)), kb.confirm_delete(callback_data.arg, callback_data.page))


@router.callback_query(BackupCB.filter(F.action == "delok"))
async def cb_delete_ok(call: CallbackQuery, callback_data: BackupCB, state: FSMContext, app: App) -> None:
    if not svc.delete_backup(app, _name(callback_data.arg)):
        await call.answer(t.FILE_GONE, show_alert=True)
    else:
        with contextlib.suppress(TelegramBadRequest):
            await call.answer(t.DELETED)
    await cb_files(call, BackupCB(action="files", page=callback_data.page), state, app)


# ================================================================ restore


async def can_restore(app: App, user_id: int | None) -> bool:
    """Restoring a backup is for the bot owner: a super admin from .env, or a logged-in creator (on a
    customer bot the operator may hold a creator token instead of being listed in ADMIN_IDS)."""
    from app.services import botlicense as bl

    return app.config.is_super_admin(user_id) or await bl.is_creator(app, user_id)


async def _refuse_restore(event: Message | CallbackQuery, app: App) -> bool:
    user_id = event.from_user.id if event.from_user else None
    if await can_restore(app, user_id):
        return False
    if isinstance(event, CallbackQuery):
        await event.answer(t.SUPER_ONLY, show_alert=True)
    else:
        await event.answer(t.SUPER_ONLY)
    return True


async def _show_summary(event: Message | CallbackQuery, app: App, state: FSMContext, manifest: svc.Manifest, *, uploaded: bool) -> None:
    token = secrets.token_hex(6)
    await state.set_state(BackupStates.confirm)
    await state.update_data(bk_path=str(manifest.path), bk_uploaded=uploaded, bk_token=token, bk_step=1)
    same_key = manifest.key_fingerprint == svc.fingerprint(app.config.secret_key.get_secret_value())
    text = t.SUMMARY.format(
        date=jdatetime_str(manifest.created_at, app.config.tz),
        version=esc(manifest.app_version),
        source=t.SOURCE.get(manifest.source, esc(manifest.source)),
        users=num(manifest.count("users")),
        services=num(manifest.count("services")),
        invoices=num(manifest.count("invoices")),
        tx=num(manifest.count("wallet_transactions")),
        rows=num(manifest.rows),
        key_note=t.KEY_SAME if same_key else t.KEY_DIFFERENT,
    )
    await render(event, app, text, kb.restore_first(token))


@router.callback_query(BackupCB.filter(F.action == "up"))
async def cb_restore_upload(call: CallbackQuery, state: FSMContext, app: App) -> None:
    if await _refuse_restore(call, app):
        return
    await _drop_upload(app, state)
    await state.clear()
    await state.set_state(BackupStates.upload)
    await render(call, app, t.ASK_FILE.format(limit=svc.human_size(svc.download_limit(app))), kb.cancel())


@router.message(BackupStates.upload, F.document)
async def msg_restore_file(message: Message, state: FSMContext, app: App, bot: Bot) -> None:
    if await _refuse_restore(message, app):
        await state.clear()
        return
    document = message.document
    name = (document.file_name or "").lower()
    if not name.endswith((".tar.gz", ".tgz")):
        await render(message, app, t.BAD_EXTENSION, kb.cancel())
        return
    limit = svc.download_limit(app)
    if document.file_size and document.file_size > limit:
        await render(
            message, app, t.FILE_TOO_LARGE.format(size=svc.human_size(document.file_size), limit=svc.human_size(limit)), kb.cancel()
        )
        return
    await _drop_upload(app, state)
    target = svc.upload_path(app)
    try:
        await bot.download(document, destination=target, timeout=600)
    except Exception as exc:  # Telegram/network problems
        logger.warning("Backup download failed: %s", exc)
        with contextlib.suppress(OSError):
            target.unlink()
        await render(message, app, t.DOWNLOAD_FAILED, kb.cancel())
        return
    try:
        manifest = await svc.inspect_backup(target)
    except svc.BackupError as exc:
        with contextlib.suppress(OSError):
            target.unlink()
        await render(message, app, t.INVALID_FILE.format(error=exc.message), kb.cancel())
        return
    await _show_summary(message, app, state, manifest, uploaded=True)


@router.message(BackupStates.upload)
async def msg_restore_not_document(message: Message, app: App) -> None:
    await render(message, app, t.SEND_DOCUMENT, kb.cancel())


@router.callback_query(BackupCB.filter(F.action == "rs"))
async def cb_restore_server_file(call: CallbackQuery, callback_data: BackupCB, state: FSMContext, app: App) -> None:
    if await _refuse_restore(call, app):
        return
    path = await _file_or_alert(call, app, callback_data.arg)
    if path is None:
        return
    await _drop_upload(app, state)
    try:
        manifest = await svc.inspect_backup(path)
    except svc.BackupError as exc:
        await call.answer(t.FILE_INVALID.format(error=exc.message)[:200], show_alert=True)
        return
    await _show_summary(call, app, state, manifest, uploaded=False)


@router.message(BackupStates.confirm)
async def msg_while_confirming(message: Message, app: App) -> None:
    await message.answer(common.UNKNOWN_INPUT)


async def _check_token(call: CallbackQuery, state: FSMContext, token: str, step: int) -> dict[str, Any] | None:
    data = await state.get_data()
    if await state.get_state() != BackupStates.confirm.state or data.get("bk_token") != token or data.get("bk_step") != step:
        await call.answer(common.EXPIRED_BUTTON, show_alert=True)
        return None
    return data


@router.callback_query(BackupCB.filter(F.action == "rsy"))
async def cb_restore_yes(call: CallbackQuery, callback_data: BackupCB, state: FSMContext, app: App) -> None:
    if await _refuse_restore(call, app):
        return
    if await _check_token(call, state, callback_data.arg, 1) is None:
        return
    await state.update_data(bk_step=2)
    await render(call, app, t.CONFIRM_FINAL, kb.restore_final(callback_data.arg))


@router.callback_query(BackupCB.filter(F.action == "rsf"))
async def cb_restore_final(
    call: CallbackQuery, callback_data: BackupCB, state: FSMContext, session: AsyncSession, app: App, bot: Bot
) -> None:
    if await _refuse_restore(call, app):
        return
    data = await _check_token(call, state, callback_data.arg, 2)
    if data is None:
        return
    if not await _claim(app, ONCE_KEY.format(token=callback_data.arg), 24 * 3600):
        await call.answer(t.BUSY, show_alert=True)
        return
    path = str(data["bk_path"])
    await state.clear()
    if not Path(path).is_file():
        await render(call, app, t.RESTORE_FAILED.format(error=t.ERR_NOT_FOUND), kb.back_to_section())
        return
    await session.commit()  # release every lock of this update before the schema is dropped
    admin_id = call.from_user.id
    if await _use_worker(app):
        progress = await render(call, app, t.RESTORING, kb.progress())
        await app.enqueue("restore_now", admin_id, path, message_id=progress.message_id)
        return
    progress = await render(call, app, t.RESTORING, kb.progress())
    await jobs.do_restore_now(app, bot, admin_id, path, progress.message_id)


# ================================================================ settings backup (JSON, configuration only)

CONFIG_KEY = "vipbot:backup:config:{token}"
CONFIG_TTL = 15 * 60


async def show_config(event: Message | CallbackQuery, app: App, user_id: int, selected: set[str]) -> None:
    from sqlalchemy import func, select

    from app.db.models import (
        Admin, DomainTld, EmojiReplacement, ForceJoinChannel, Panel, PaymentCard, Product, Setting, Tutorial,
    )

    async with app.session_factory() as session:
        async def count(model: Any, *where: Any) -> int:
            return int((await session.execute(select(func.count()).select_from(model).where(*where))).scalar_one())

        counts = {
            "emojis": await count(EmojiReplacement), "cards": await count(PaymentCard),
            "channels": await count(ForceJoinChannel), "tutorials": await count(Tutorial), "admins": await count(Admin),
            "panels": await count(Panel), "tlds": await count(DomainTld),
        }
        for kind in config_backup.CATALOG_KINDS:
            counts[config_backup.product_section(kind)] = await count(Product, Product.kind == kind)
        keys = list((await session.execute(select(Setting.key))).scalars())
    counts["settings"] = sum(1 for key in keys if key in config_backup.DEFAULTS and key not in config_backup.NOT_EXPORTED)
    text = t.CONFIG_SECTION.format(**counts) + t.CONFIG_PICK_HINT
    await render(event, app, text, kb.config(await can_restore(app, user_id), selected))


async def _config_selection(state: FSMContext) -> set[str]:
    data = await state.get_data()
    stored = data.get("cfg_sel")
    return set(stored) if stored is not None else set(kb.CONFIG_SECTIONS)


@router.callback_query(BackupCB.filter(F.action == "cfg"))
async def cb_config(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await _drop_upload(app, state)
    data = await state.get_data()
    selected = set(data.get("cfg_sel", kb.CONFIG_SECTIONS))
    await state.clear()
    await state.update_data(cfg_sel=sorted(selected))
    await show_config(call, app, call.from_user.id, selected)


@router.callback_query(BackupCB.filter(F.action == "cfgt"))
async def cb_config_toggle(call: CallbackQuery, callback_data: BackupCB, state: FSMContext, app: App) -> None:
    selected = await _config_selection(state)
    key = callback_data.arg
    if key == "*all":
        selected = set(kb.CONFIG_SECTIONS)
    elif key == "*none":
        selected = set()
    elif key == "*products":
        selected = set(kb.PRODUCT_ONLY)
    elif key in selected:
        selected.discard(key)
    elif key in kb.CONFIG_SECTIONS:
        selected.add(key)
    await state.update_data(cfg_sel=sorted(selected))
    await show_config(call, app, call.from_user.id, selected)


@router.callback_query(BackupCB.filter(F.action == "cfgx"))
async def cb_config_export(call: CallbackQuery, callback_data: BackupCB, app: App, bot: Bot, state: FSMContext) -> None:
    with_secrets = callback_data.arg == "s"
    if with_secrets and await _refuse_restore(call, app):
        return
    sections = await _config_selection(state)
    if not sections:
        await call.answer()
        return
    raw = await config_backup.export(app, bot.id, with_secrets=with_secrets, sections=sections)
    _, summary = config_backup.parse(raw, bot.id)
    now = datetime.now(timezone.utc)
    counts = summary.counts
    products = sum(counts[config_backup.product_section(k)] for k in config_backup.CATALOG_KINDS)
    catalog = ""
    if products or counts["panels"] or counts["tlds"]:
        catalog = t.CONFIG_CAPTION_CATALOG.format(
            panels=counts["panels"], products=products, tlds=counts["tlds"]
        )
    caption = t.CONFIG_CAPTION.format(
        date=jdatetime_str(now, app.config.tz), settings=counts["settings"], emojis=counts["emojis"],
        cards=counts["cards"], channels=counts["force_join"], tutorials=counts["tutorials"], admins=counts["admins"],
        catalog=catalog,
        secrets=t.CONFIG_WITH_SECRETS if with_secrets else t.CONFIG_NO_SECRETS,
    )
    name = f"speedvipbot-settings-{now.strftime('%Y%m%d-%H%M%S')}.json"
    with contextlib.suppress(TelegramBadRequest):
        await call.answer()
    await bot.send_document(call.from_user.id, BufferedInputFile(raw, filename=name), caption=caption)
    message = await bot.send_message(call.from_user.id, t.BTN_CONFIG, reply_markup=kb.back_to_config())
    await remember_screen(app, call.from_user.id, message.message_id)


@router.callback_query(BackupCB.filter(F.action == "cfgup"))
async def cb_config_upload(call: CallbackQuery, state: FSMContext, app: App) -> None:
    if await _refuse_restore(call, app):
        return
    await state.set_state(BackupStates.config_upload)
    await render(call, app, t.CONFIG_ASK_FILE, kb.config_cancel())


@router.message(BackupStates.config_upload, F.document)
async def msg_config_file(message: Message, state: FSMContext, app: App, bot: Bot) -> None:
    if await _refuse_restore(message, app):
        await state.clear()
        return
    document = message.document
    if document.file_size and document.file_size > config_backup.MAX_SIZE:
        await render(message, app, t.CONFIG_ERRORS["size"], kb.config_cancel())
        return
    try:
        buffer = await bot.download(document, timeout=120)
        raw = buffer.read() if buffer else b""
    except Exception as exc:
        logger.warning("Settings backup download failed: %s", exc)
        await render(message, app, t.CONFIG_DOWNLOAD_FAILED, kb.config_cancel())
        return
    try:
        _, summary = config_backup.parse(raw, bot.id)
    except config_backup.ConfigBackupError as exc:
        await render(message, app, t.CONFIG_ERRORS.get(exc.reason, t.CONFIG_ERRORS["format"]), kb.config_cancel())
        return
    token = secrets.token_hex(6)
    await app.redis.set(CONFIG_KEY.format(token=token), raw, ex=CONFIG_TTL)
    await state.clear()
    created = summary.created_at
    with contextlib.suppress(ValueError):
        created = jdatetime_str(datetime.fromisoformat(summary.created_at), app.config.tz)
    counts = summary.counts
    text = t.CONFIG_PREVIEW.format(
        date=esc(created or "—"), source=t.CONFIG_SOURCE_SAME if summary.same_bot else t.CONFIG_SOURCE_OTHER,
        settings=counts["settings"], emojis=counts["emojis"], cards=counts["cards"], channels=counts["force_join"],
        tutorials=counts["tutorials"], admins=counts["admins"],
        catalog=_catalog_preview(counts),
        secrets=t.CONFIG_PREVIEW_SECRETS if summary.secrets else t.CONFIG_PREVIEW_NO_SECRETS,
    )
    await render(message, app, text, kb.config_confirm(token))


@router.message(BackupStates.config_upload)
async def msg_config_not_document(message: Message, app: App) -> None:
    await render(message, app, t.CONFIG_SEND_DOCUMENT, kb.config_cancel())


@router.callback_query(BackupCB.filter(F.action == "cfgok"))
async def cb_config_apply(call: CallbackQuery, callback_data: BackupCB, app: App, bot: Bot) -> None:
    if await _refuse_restore(call, app):
        return
    key = CONFIG_KEY.format(token=callback_data.arg)
    raw = await app.redis.get(key)
    if not raw:
        await render(call, app, t.CONFIG_EXPIRED, kb.back_to_config())
        return
    await app.redis.delete(key)
    try:
        data, _ = config_backup.parse(raw if isinstance(raw, bytes) else str(raw).encode(), bot.id)
        applied = await config_backup.restore(app, data, bot.id)
    except Exception as exc:
        logger.exception("Settings restore failed")
        await render(call, app, t.CONFIG_FAILED.format(error=esc(str(exc)[:300])), kb.back_to_config())
        return
    products = sum(applied[config_backup.product_section(k)] for k in config_backup.CATALOG_KINDS)
    catalog = ""
    if products or applied["panels"] or applied["tlds"]:
        catalog = t.CONFIG_DONE_CATALOG.format(
            panels=applied["panels"], products=products, tlds=applied["tlds"]
        )
    await render(call, app, t.CONFIG_DONE.format(
        settings=applied["settings"], emojis=applied["emojis"], cards=applied["cards"], channels=applied["force_join"],
        tutorials=applied["tutorials"], admins=applied["admins"], catalog=catalog,
    ), kb.back_to_config())


def _catalog_preview(counts: dict[str, int]) -> str:
    """The catalogue lines of the restore preview — left out when the file carries no catalogue."""
    if not any(counts.get(name) for name in (*kb.PRODUCT_ONLY,)):
        return ""
    return t.CONFIG_PREVIEW_CATALOG.format(
        panels=counts.get("panels", 0),
        tlds=counts.get("tlds", 0),
        **{
            config_backup.product_section(k): counts.get(config_backup.product_section(k), 0)
            for k in config_backup.CATALOG_KINDS
        },
    )
