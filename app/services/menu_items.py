"""Which main-menu buttons the shop owner has turned off (K.MENU_DISABLED).

Every button of the main menu has a stable key here. The owner can hide any of them from the admin panel
(«مدیریت دکمه‌های منو»); a hidden button is removed from the menu and its section is closed if a user
reaches it from an old message. Buttons that already have their own on/off setting (test, domain,
referral, virtual services) are listed too, so the owner manages them all in one place.
"""

from __future__ import annotations

from app.core.context import App
from app.services.settings import K
from app.texts import common

# key -> (label, MenuCB action). Order matches the main menu.
ITEMS: tuple[tuple[str, str, str], ...] = (
    ("vpn", common.BTN_BUY_VPN, "buy"),
    ("test", common.BTN_TEST, "test"),
    ("vps", common.BTN_BUY_VPS, "vps"),
    ("host", common.BTN_BUY_HOST, "host"),
    ("domain", common.BTN_BUY_DOMAIN, "domain"),
    ("reseller", common.BTN_BUY_RESELLER, "reseller"),
    ("virtual", common.BTN_VIRTUAL, "virtual"),
    ("services", common.BTN_MY_SERVICES, "services"),
    ("renew", common.BTN_RENEW, "renew"),
    ("wallet", common.BTN_WALLET, "wallet"),
    ("referral", common.BTN_REFERRAL, "referral"),
    ("account", common.BTN_ACCOUNT, "account"),
    ("tutorials", common.BTN_TUTORIALS, "tutorials"),
    ("support", common.BTN_SUPPORT, "support"),
    ("speedtest", "⚡️ اسپید تست", "speedtest"),
)
LABELS = {key: label for key, label, _ in ITEMS}
ACTIONS = {action: key for key, _, action in ITEMS}


async def disabled(app: App) -> set[str]:
    raw = await app.settings.get(K.MENU_DISABLED) or []
    return {str(x) for x in raw}


def is_on(off: set[str], key: str) -> bool:
    return key not in off


async def action_enabled(app: App, action: str) -> bool:
    """Whether the main-menu entry behind a MenuCB action is turned on (unknown actions are always on)."""
    key = ACTIONS.get(action)
    return key is None or key not in await disabled(app)


async def toggle(app: App, key: str) -> bool:
    off = await disabled(app)
    if key in off:
        off.discard(key)
    elif key in LABELS:
        off.add(key)
    await app.settings.set(K.MENU_DISABLED, sorted(off))
    return key not in off
