"""Backup jobs: automatic backups on the admin-set interval, manual backups/restores requested in the bot.

Owner: feature H. Job signature: `async def job(ctx: dict, ...)`; `ctx["app"]` is the App and
`ctx["bot"]` the VipBot.

* `auto_backup` (cron, every 10 minutes): creates a backup when it is due, sends it to the backup
  destination and prunes old files. A Redis lock keeps two workers from backing up twice; failures
  are reported to the admins at most once per interval.
* `backup_now(ctx, admin_id)` / `restore_now(ctx, admin_id, path)`: enqueued by the admin section
  "💾 پشتیبان‌گیری" (or run inline by the bot when no worker is available).
"""

from __future__ import annotations

import contextlib
import logging
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from arq import cron

from app.core.context import App
from app.keyboards import backup as kb
from app.services import backup as svc
from app.services.notify import notify_admins, safe_send
from app.services.settings import K
from app.texts import backup as t
from app.ui.screen import _remember as remember_screen  # no public helper yet
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, num

logger = logging.getLogger(__name__)

AUTO_LOCK_KEY = "vipbot:backup:auto:lock"
AUTO_LOCK_TTL = 900
AUTO_ERROR_KEY = "vipbot:backup:auto:error"
MANUAL_LOCK_KEY = "vipbot:backup:manual:{admin_id}"


# ================================================================ automatic backups


async def run_auto_backup(app: App, bot: Bot, now: datetime | None = None) -> str:
    """Returns disabled | not_due | locked | done | failed."""
    values = await app.settings.get_many(
        K.BACKUP_AUTO_ENABLED, K.BACKUP_INTERVAL_HOURS, K.BACKUP_LAST_AT, K.BACKUP_SEND
    )
    if not values[K.BACKUP_AUTO_ENABLED]:
        return "disabled"
    interval = max(1, int(values[K.BACKUP_INTERVAL_HOURS] or 24))
    if not svc.is_due(svc.last_backup_at(values[K.BACKUP_LAST_AT]), interval, now):
        return "not_due"
    token = secrets.token_hex(8)
    if not await app.redis.set(AUTO_LOCK_KEY, token, nx=True, ex=AUTO_LOCK_TTL):
        return "locked"
    try:
        # Another worker may have finished a backup while we waited for the lock.
        app.settings.clear_cache()
        if not svc.is_due(svc.last_backup_at(await app.settings.get(K.BACKUP_LAST_AT)), interval, now):
            return "not_due"
        try:
            info = await svc.create_backup(app, source="auto")
        except Exception as exc:
            logger.exception("Automatic backup failed")
            error = exc.message if isinstance(exc, svc.BackupError) else esc(f"{type(exc).__name__}: {exc}")[:500]
            with contextlib.suppress(Exception):
                if await app.redis.set(AUTO_ERROR_KEY, 1, nx=True, ex=interval * 3600):
                    await notify_admins(bot, app, t.AUTO_FAILED.format(error=error))
            return "failed"
        with contextlib.suppress(Exception):
            await app.redis.delete(AUTO_ERROR_KEY)
        if values[K.BACKUP_SEND]:
            await deliver(app, bot, info, await svc.destination_chats(app))
        return "done"
    finally:
        with contextlib.suppress(Exception):
            if (await app.redis.get(AUTO_LOCK_KEY) or b"").decode() == token:
                await app.redis.delete(AUTO_LOCK_KEY)


async def deliver(app: App, bot: Bot, info: svc.BackupInfo, chat_ids: list[int]) -> svc.SendResult:
    caption = await svc.backup_caption(
        app, created_at=info.created_at, size=info.size, source=info.source, tables=info.tables
    )
    result = await svc.send_backup_file(app, bot, info.path, caption, chat_ids)
    if result.too_big:
        text = t.AUTO_TOO_BIG.format(name=esc(info.name), size=svc.human_size(info.size))
        for chat_id in chat_ids:
            await safe_send(bot, chat_id, text)
    return result


async def auto_backup(ctx: dict[str, Any]) -> str:
    return await run_auto_backup(ctx["app"], ctx["bot"])


# ================================================================ manual backup / restore


async def _screen(app: App, bot: Bot, chat_id: int, text: str) -> None:
    """Send a result screen (with a back button) and remember it as the chat's current screen."""
    message = await safe_send(bot, chat_id, text, kb.back_to_section())
    if message is not None:
        await remember_screen(app, chat_id, message.message_id)


async def _drop_progress(bot: Bot, chat_id: int, message_id: int | None) -> None:
    if message_id:
        with contextlib.suppress(TelegramAPIError):
            await bot.delete_message(chat_id, message_id)


async def do_backup_now(app: App, bot: Bot, admin_id: int, message_id: int | None = None) -> svc.BackupInfo | None:
    """Create a backup for an admin: the file to the admin (and the backup channel), then a result screen."""
    try:
        info = await svc.create_backup(app, source="bot")
    except Exception as exc:
        logger.exception("Manual backup failed")
        error = exc.message if isinstance(exc, svc.BackupError) else esc(f"{type(exc).__name__}: {exc}")[:500]
        await _drop_progress(bot, admin_id, message_id)
        await _screen(app, bot, admin_id, t.CREATE_FAILED.format(error=error))
        return None
    chats = [admin_id]
    channel = await app.settings.get(K.BACKUP_CHAT_ID)
    if channel and await app.settings.get(K.BACKUP_SEND):
        chats.append(int(channel))
    await _drop_progress(bot, admin_id, message_id)
    result = await deliver(app, bot, info, chats)
    if result.too_big:
        sent = t.NOT_SENT_TOO_BIG.format(limit=svc.human_size(svc.send_limit(app)))
    elif channel and int(channel) in result.sent_to:
        sent = t.SENT_TO_YOU_AND_CHANNEL
    else:
        sent = t.SENT_TO_YOU
    text = t.CREATED.format(name=esc(info.name), size=svc.human_size(info.size), rows=num(info.rows), sent=sent)
    await _screen(app, bot, admin_id, text)
    return info


async def backup_now(ctx: dict[str, Any], admin_id: int, message_id: int | None = None) -> bool:
    return await do_backup_now(ctx["app"], ctx["bot"], admin_id, message_id) is not None


def restore_done_text(app: App, report: svc.RestoreReport) -> str:
    m = report.manifest
    return t.RESTORE_DONE.format(
        date=jdatetime_str(m.created_at, app.config.tz),
        rows=num(report.rows),
        users=num(report.tables.get("users", 0)),
        services=num(report.tables.get("services", 0)),
        invoices=num(report.tables.get("invoices", 0)),
        seconds=report.seconds,
        reencrypted=(t.REENCRYPTED.format(count=report.reencrypted) if report.reencrypted else "")
        + (t.REENCRYPT_FAILED.format(count=report.reencrypt_failed) if report.reencrypt_failed else ""),
        safety=t.SAFETY.format(name=esc(report.safety_backup.name)) if report.safety_backup else "",
    )


async def do_restore_now(
    app: App, bot: Bot, admin_id: int, path: str, message_id: int | None = None
) -> svc.RestoreReport | None:
    file = Path(path)
    try:
        report = await svc.restore_backup(app, file)
    except Exception as exc:
        logger.exception("Restore failed")
        error = exc.message if isinstance(exc, svc.BackupError) else esc(f"{type(exc).__name__}: {exc}")[:500]
        await _drop_progress(bot, admin_id, message_id)
        await _screen(app, bot, admin_id, t.RESTORE_FAILED.format(error=error))
        return None
    finally:
        if svc.is_upload(app, file):
            with contextlib.suppress(OSError):
                file.unlink()
    await _drop_progress(bot, admin_id, message_id)
    await _screen(app, bot, admin_id, restore_done_text(app, report))
    return report


async def restore_now(ctx: dict[str, Any], admin_id: int, path: str, message_id: int | None = None) -> bool:
    return await do_restore_now(ctx["app"], ctx["bot"], admin_id, path, message_id) is not None


FUNCTIONS: list[Any] = [backup_now, restore_now]
CRON_JOBS: list[Any] = [
    cron(auto_backup, minute=set(range(3, 60, 10)), second=30, timeout=3600, unique=True),
]
