"""Effective social-login configuration.

Google OAuth credentials can come from the environment (.env) OR be set from the bot (stored in the shared
settings table). This resolves whichever is present so the owner can configure Google entirely from the bot.
"""

from __future__ import annotations

from app.services.settings import K

from web.core.config import get_settings
from web.runtime import get_app


async def google_creds() -> tuple[str, str]:
    s = get_settings()
    if s.google_client_id and s.google_client_secret:
        return s.google_client_id, s.google_client_secret
    try:
        app = get_app()
        cid = str(await app.settings.get(K.SITE_GOOGLE_CLIENT_ID) or "")
        sec = str(await app.settings.get(K.SITE_GOOGLE_SECRET) or "")
        return cid, sec
    except Exception:
        return "", ""


async def google_enabled() -> bool:
    cid, sec = await google_creds()
    return bool(cid and sec)


async def telegram_bot_username() -> str:
    """The bot @username for the Telegram login widget: env override, else the one the bot cached at startup."""
    s = get_settings()
    if s.telegram_bot_username_override:
        return s.telegram_bot_username_override.lstrip("@")
    try:
        app = get_app()
        return str(await app.settings.get(K.BOT_USERNAME) or "").lstrip("@")
    except Exception:
        return ""
