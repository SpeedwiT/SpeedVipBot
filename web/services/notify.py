"""Notify the bot's admins from the website using the bot's own token (direct Telegram Bot API call).

The website runs in its own process with no aiogram Bot, so it sends a plain sendMessage over HTTP. This
is how a new website ticket (or a reply) reaches the owner in Telegram even though the site is independent.
"""

from __future__ import annotations

import logging

from app.config import get_settings as get_bot_settings

logger = logging.getLogger("speedshop.notify")


async def notify_admins(text: str) -> None:
    import aiohttp

    s = get_bot_settings()
    token = s.bot_token.get_secret_value()
    admins = list(s.admin_ids)
    if not token or not admins:
        return
    base = (s.telegram_api_url or "").rstrip("/") or "https://api.telegram.org"
    url = f"{base}/bot{token}/sendMessage"
    timeout = aiohttp.ClientTimeout(total=15)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as http:
            for admin_id in admins:
                try:
                    await http.post(url, json={"chat_id": admin_id, "text": text, "parse_mode": "HTML",
                                               "disable_web_page_preview": True})
                except Exception:
                    logger.warning("could not notify admin %s", admin_id)
    except Exception:
        logger.exception("notify_admins failed")
