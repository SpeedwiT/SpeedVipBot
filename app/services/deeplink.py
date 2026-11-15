"""Deep-link targets: where a `t.me/<bot>?start=go-<key>` link lands inside the bot.

The channel-post composer builds inline buttons whose URL is such a deep link, so a reader who taps
a button in a channel opens the bot straight on that section (e.g. the VPN/config shop). The `/start`
handler calls `open(key, ...)` to route there. Each opener is a thin wrapper over the section's own
show function; imports are lazy to avoid an import cycle (start ↔ sections).
"""

from __future__ import annotations

from typing import Any

# key -> Persian label shown to the admin when picking a button's target.
TARGETS: dict[str, str] = {
    "menu": "منوی اصلی 🏠",
    "vpn": "خرید کانفیگ / VPN 🛒",
    "vps": "خرید سرور مجازی 🖥",
    "virtual": "خدمات مجازی ✨",
    "wallet": "کیف پول 💳",
    "services": "سرویس‌های من 🌍",
    "support": "پشتیبانی 💬",
    "tutorials": "آموزش‌ها 📚",
}

PREFIX = "go-"


def is_target(key: str) -> bool:
    return key in TARGETS


def payload_for(key: str) -> str:
    """The `start` payload a channel button carries for this target."""
    return f"{PREFIX}{key}"


def target_of(payload: str) -> str | None:
    """The target key inside a `start` payload, or None when it is not a deep link of ours."""
    if payload.startswith(PREFIX):
        key = payload[len(PREFIX):]
        if key in TARGETS:
            return key
    return None


async def open(key: str, message: Any, app: Any, session: Any, user: Any, state: Any, bot: Any) -> bool:
    """Open the section a deep link points at. Returns False for an unknown key (the caller then
    just shows the main menu)."""
    if key == "menu":
        return False  # the caller already shows the main menu
    if key == "vpn":
        from app.handlers.user import vpn

        await vpn._show_categories(message, app, session)
        return True
    if key == "vps":
        from app.handlers.user import vps

        await vps._show_shop(message, app, session)
        return True
    if key == "virtual":
        from app.handlers.user import virtual

        await virtual.show_home(message, app, session)
        return True
    if key == "wallet":
        from app.handlers.user import wallet

        await wallet.show_wallet(message, app, session, user, state)
        return True
    if key == "services":
        from app.handlers.user import start as start_handlers

        await start_handlers.show_services(message, app, session, user)
        return True
    if key == "support":
        from app.handlers.user import support

        await support.show_support(message, app)
        return True
    if key == "tutorials":
        from app.handlers.user import tutorials

        await tutorials.show_list(message, app)
        return True
    return False
