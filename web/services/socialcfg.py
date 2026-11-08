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
    """The bot @username for the Telegram login widget.

    Order: env override → the username the bot cached at startup → a live `getMe` call (then cache it),
    so the Telegram login works even if the bot process hasn't restarted since the username was added."""
    s = get_settings()
    if s.telegram_bot_username_override:
        return s.telegram_bot_username_override.lstrip("@")
    try:
        app = get_app()
    except Exception:
        return ""
    with _suppress():
        cached = str(await app.settings.get(K.BOT_USERNAME) or "").lstrip("@")
        if cached:
            return cached
    # resolve live from Telegram and cache it (no bot restart needed)
    username = await _resolve_username_via_getme(app)
    if username:
        with _suppress():
            await app.settings.set(K.BOT_USERNAME, username)
    return username.lstrip("@")


def _suppress():
    import contextlib
    return contextlib.suppress(Exception)


async def _resolve_username_via_getme(app) -> str:
    import aiohttp
    try:
        token = app.config.bot_token.get_secret_value()
    except Exception:
        token = ""
    if not token:
        return ""
    base = (getattr(app.config, "telegram_api_url", "") or "").rstrip("/") or "https://api.telegram.org"
    url = f"{base}/bot{token}/getMe"
    try:
        timeout = aiohttp.ClientTimeout(total=10)
        async with aiohttp.ClientSession(timeout=timeout) as http:
            async with http.get(url) as resp:
                data = await resp.json()
        if data.get("ok"):
            return str((data.get("result") or {}).get("username") or "")
    except Exception:
        pass
    return ""


async def telegram_enabled() -> bool:
    return bool(get_settings().telegram_bot_token and await telegram_bot_username())
