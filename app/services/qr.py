"""QR images for subscription links: the designed card (default) or a plain QR code."""

from __future__ import annotations

import asyncio
import io
import logging

from aiogram import Bot

from app.core.context import App
from app.services.settings import K
from app.utils.codes import qr_png
from app.utils.qrcard import render_qr_card

logger = logging.getLogger(__name__)

_backgrounds: dict[str, bytes] = {}


async def _background(app: App, bot: Bot) -> bytes | None:
    file_id = await app.settings.get(K.QR_BACKGROUND_FILE_ID)
    if not file_id:
        return None
    if file_id not in _backgrounds:
        try:
            buffer = io.BytesIO()
            await bot.download(file_id, destination=buffer)
            _backgrounds.clear()
            _backgrounds[file_id] = buffer.getvalue()
        except Exception:
            logger.warning("Could not download the QR background %s", file_id, exc_info=True)
            return None
    return _backgrounds[file_id]


async def subscription_qr(app: App, bot: Bot, data: str, lines: list[str] | None = None) -> bytes:
    """PNG bytes for a subscription link / config URI. Rendering runs in a thread (CPU work)."""
    if not await app.settings.get(K.QR_CARD_ENABLED):
        return qr_png(data)
    title = (await app.settings.get(K.QR_BRAND_NAME)) or await app.settings.get(K.SHOP_NAME)
    subtitle = await app.settings.get(K.QR_SUBTITLE) or ""
    background = await _background(app, bot)
    try:
        return await asyncio.to_thread(
            render_qr_card, data, title=title, subtitle=subtitle, lines=lines or [], background=background
        )
    except Exception:
        logger.exception("QR card rendering failed; sending a plain QR code")
        return qr_png(data)
