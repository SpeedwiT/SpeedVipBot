"""Helpers for virtual-service instant file delivery and automatic file-to-download-link uploads.

Supports ALL Telegram file types (`document`, `photo`, `video`, `audio`, `voice`, `animation`).
For auto-generating direct download links without requiring an account, tries in order:
  1. Catbox.moe (permanent direct link, up to 200 MB)
  2. 0x0.st     (direct link, up to 512 MB)
  3. Gofile.io  (anonymous upload page link)
"""

from __future__ import annotations

import logging
import os
import secrets
from pathlib import Path
from typing import Any
from urllib.parse import quote

import aiohttp
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup, Message

logger = logging.getLogger(__name__)

MAX_TELEGRAM_DOWNLOAD_BYTES = 20 * 1024 * 1024  # Bot API getFile limit
UPLOAD_TIMEOUT = aiohttp.ClientTimeout(total=180)

FILE_KIND_LABELS = {
    "document": "فایل / سند",
    "photo": "تصویر",
    "video": "ویدیو",
    "audio": "فایل صوتی",
    "voice": "پیام صوتی (ویس)",
    "animation": "گیف / انیمیشن",
}


def extract_media(message: Message) -> tuple[str, str, str] | None:
    """Extract `(file_id, file_kind, filename)` from any supported Telegram media message."""
    if message.document:
        doc = message.document
        return doc.file_id, "document", (doc.file_name or "file.bin")
    if message.photo:
        return message.photo[-1].file_id, "photo", "image.jpg"
    if message.video:
        vid = message.video
        return vid.file_id, "video", (vid.file_name or "video.mp4")
    if message.audio:
        aud = message.audio
        return aud.file_id, "audio", (aud.file_name or "audio.mp3")
    if message.voice:
        return message.voice.file_id, "voice", "voice.ogg"
    if message.animation:
        anim = message.animation
        return anim.file_id, "animation", (anim.file_name or "animation.mp4")
    return None


async def send_delivery_media(
    bot: Bot,
    chat_id: int,
    file_id: str,
    file_kind: str = "document",
    *,
    caption: str | None = None,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> bool:
    """Send any Telegram file kind (`document`/`photo`/`video`/`audio`/`voice`/`animation`)."""
    kwargs: dict[str, Any] = {}
    if caption:
        kwargs["caption"] = caption[:1024]
    if reply_markup is not None:
        kwargs["reply_markup"] = reply_markup
    kind = (file_kind or "document").lower()
    try:
        if kind == "photo":
            await bot.send_photo(chat_id, file_id, **kwargs)
        elif kind == "video":
            await bot.send_video(chat_id, file_id, **kwargs)
        elif kind == "audio":
            await bot.send_audio(chat_id, file_id, **kwargs)
        elif kind == "voice":
            await bot.send_voice(chat_id, file_id, **kwargs)
        elif kind == "animation":
            await bot.send_animation(chat_id, file_id, **kwargs)
        else:
            await bot.send_document(chat_id, file_id, **kwargs)
        return True
    except TelegramAPIError:
        logger.warning("send_delivery_media failed (chat=%s kind=%s)", chat_id, kind, exc_info=True)
        return False


async def _upload_catbox(http: aiohttp.ClientSession, filename: str, data: bytes) -> str | None:
    form = aiohttp.FormData()
    form.add_field("reqtype", "fileupload")
    form.add_field("fileToUpload", data, filename=filename)
    async with http.post("https://catbox.moe/user/api.php", data=form, timeout=UPLOAD_TIMEOUT) as resp:
        if resp.status != 200:
            return None
        text = (await resp.text()).strip()
        return text if text.startswith("https://") else None


async def _upload_0x0(http: aiohttp.ClientSession, filename: str, data: bytes) -> str | None:
    form = aiohttp.FormData()
    form.add_field("file", data, filename=filename)
    async with http.post("https://0x0.st", data=form, timeout=UPLOAD_TIMEOUT) as resp:
        if resp.status != 200:
            return None
        text = (await resp.text()).strip()
        return text if text.startswith("https://") else None


async def _upload_gofile(http: aiohttp.ClientSession, filename: str, data: bytes) -> str | None:
    async with http.get("https://api.gofile.io/servers", timeout=UPLOAD_TIMEOUT) as resp:
        if resp.status != 200:
            return None
        payload = await resp.json()
    servers = ((payload or {}).get("data") or {}).get("servers") or []
    if not servers:
        return None
    server = servers[0].get("name")
    if not server:
        return None
    form = aiohttp.FormData()
    form.add_field("file", data, filename=filename)
    async with http.post(f"https://{server}.gofile.io/contents/uploadFile", data=form, timeout=UPLOAD_TIMEOUT) as resp:
        if resp.status != 200:
            return None
        res = await resp.json()
    return ((res or {}).get("data") or {}).get("downloadPage") or None


async def _upload_litterbox(http: aiohttp.ClientSession, filename: str, data: bytes) -> str | None:
    form = aiohttp.FormData()
    form.add_field("reqtype", "fileupload")
    form.add_field("time", "72h")
    form.add_field("fileToUpload", data, filename=filename)
    async with http.post("https://litterbox.catbox.moe/resources/internals/api.php", data=form, timeout=UPLOAD_TIMEOUT) as resp:
        if resp.status != 200:
            return None
        text = (await resp.text()).strip()
        return text if text.startswith("https://") else None


async def _save_local_dl(http: aiohttp.ClientSession, filename: str, data: bytes) -> str | None:
    backups_dir = Path(os.environ.get("BACKUP_DIR") or "/app/backups")
    if not backups_dir.is_dir():
        return None
    base_url = (os.environ.get("DL_PUBLIC_BASE_URL") or "http://104.237.232.237:8081").rstrip("/")
    try:
        async with http.get(f"{base_url}/health", timeout=aiohttp.ClientTimeout(total=3)) as resp:
            if resp.status != 200:
                return None
    except Exception:
        return None
    token = secrets.token_hex(8)
    clean_name = "".join(c for c in Path(filename or "video.mp4").name if c.isalnum() or c in "._-") or "video.mp4"
    target_dir = backups_dir / "dl_links" / token
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / clean_name).write_bytes(data)
    return f"{base_url}/dl/{token}/{quote(clean_name)}"


async def upload_bytes(
    http: aiohttp.ClientSession,
    filename: str,
    data: bytes,
) -> tuple[str | None, str | None]:
    """Upload file bytes anonymously and return `(direct_url, provider_name)` or `(None, None)`."""
    safe_name = (filename or "file.bin").strip()[:120]
    try:
        local_url = await _save_local_dl(http, safe_name, data)
        if local_url:
            return local_url, "local"
    except Exception:
        logger.warning("filehost local dl save failed", exc_info=True)
    for provider, uploader in (
        ("catbox.moe", _upload_catbox),
        ("litterbox.catbox.moe", _upload_litterbox),
        ("0x0.st", _upload_0x0),
    ):
        try:
            url = await uploader(http, safe_name, data)
            if url:
                return url, provider
        except Exception:
            logger.warning("filehost upload via %s failed", provider, exc_info=True)
    return None, None


async def telegram_file_to_link(
    bot: Bot,
    http: aiohttp.ClientSession,
    file_id: str,
    filename: str,
) -> tuple[str | None, str | None, str | None]:
    """Download a Telegram file and upload it to a public file host.

    Returns `(url, provider, error_code)` where `error_code` is None on success or
    `"too_large"` | `"download_failed"` | `"upload_failed"`.
    """
    try:
        tg_file = await bot.get_file(file_id)
        if tg_file.file_size and tg_file.file_size > MAX_TELEGRAM_DOWNLOAD_BYTES:
            return None, None, "too_large"
        buf = await bot.download_file(tg_file.file_path)
        data = buf.read() if hasattr(buf, "read") else bytes(buf)
    except Exception:
        logger.warning("telegram_file_to_link download failed", exc_info=True)
        return None, None, "download_failed"
    if len(data) > MAX_TELEGRAM_DOWNLOAD_BYTES:
        return None, None, "too_large"
    url, provider = await upload_bytes(http, filename, data)
    if not url:
        return None, None, "upload_failed"
    return url, provider, None
