"""Per-admin section permissions (محدودیت دسترسی ادمین‌ها به بخش‌های ربات).

Super admins (listed in `.env` `ADMIN_IDS`) always have unrestricted access.
Extra admins (from the `admins` table) have full access by default (`None` / not in map) until a
super admin configures an explicit list of allowed section keys for them in `K.ADMIN_PERMISSIONS`.
"""

from __future__ import annotations

from typing import Any

from app.core.context import App
from app.services.settings import K

SECTIONS: tuple[tuple[str, str], ...] = (
    ("stats", "📊 آمار و گزارش"),
    ("users", "👥 کاربران"),
    ("payments", "💳 پرداخت‌ها و تایید"),
    ("rates", "💱 نرخ ارز و طلا"),
    ("discounts", "🏷 کدهای تخفیف"),
    ("panels", "🖥 پنل‌های VPN"),
    ("vpn", "🛡 محصولات VPN"),
    ("vps", "💻 سرور مجازی"),
    ("host", "🌐 هاست"),
    ("domains", "🌍 دامنه"),
    ("reseller", "💎 پنل نمایندگی"),
    ("virtual", "✨ خدمات مجازی"),
    ("referral", "👥 زیرمجموعه‌گیری"),
    ("tickets", "🎟 تیکت‌ها"),
    ("feedback", "💡 پیشنهاد و انتقاد"),
    ("tutorials", "📚 آموزش‌ها"),
    ("ai", "🤖 هوش مصنوعی"),
    ("broadcast", "📢 پیام همگانی"),
    ("channelpost", "📣 ارسال پست به کانال"),
    ("phone_verify", "📱 احراز هویت شماره"),
    ("force_join", "🔒 عضویت اجباری"),
    ("rules", "📜 قوانین ربات"),
    ("emoji", "⭐️ ایموجی پریمیوم"),
    ("theme", "🎨 ظاهر دکمه‌ها و QR"),
    ("settings", "⚙️ تنظیمات"),
    ("menu", "🎛 مدیریت دکمه‌های منو"),
    ("data", "📦 مدیریت داده‌ها"),
    ("backup", "💾 بکاپ"),
    ("diag", "🩺 عیب‌یابی"),
    ("monitor", "📡 مانیتورینگ"),
    ("website", "🌐 وب‌سایت"),
    ("updater", "🔄 آپدیت ربات"),
    ("restart", "🔁 ری‌استارت ربات"),
)

SECTION_KEYS: set[str] = {k for k, _ in SECTIONS}
SECTION_LABELS: dict[str, str] = dict(SECTIONS)

# Map callback prefixes of admin routers -> their section key so restricted admins
# cannot bypass the menu via old/cached inline buttons.
PREFIX_TO_SECTION: dict[str, str] = {
    "au": "users",
    "ap": "payments",
    "art": "rates",
    "ad": "discounts",
    "apn": "panels",
    "av": "vpn",
    "avps": "vps",
    "adm": "domains",
    "ar": "reseller",
    "ags": "virtual",
    "arf": "referral",
    "at": "tickets",
    "afb": "feedback",
    "atut": "tutorials",
    "aai": "ai",
    "ab": "broadcast",
    "acp": "channelpost",
    "afj": "force_join",
    "arules": "rules",
    "ae": "emoji",
    "ath": "theme",
    "aset": "settings",
    "mt": "menu",
    "cmb": "menu",
    "adata": "data",
    "abk": "backup",
    "diag": "diag",
    "mon": "monitor",
    "aw": "website",
    "aup": "updater",
    "hp": "host_panel",
}


async def load_map(app: App) -> dict[str, list[str]]:
    raw = await app.settings.get(K.ADMIN_PERMISSIONS)
    if not isinstance(raw, dict):
        return {}
    out: dict[str, list[str]] = {}
    for k, v in raw.items():
        if isinstance(v, list):
            out[str(k)] = [str(x) for x in v if str(x) in SECTION_KEYS]
    return out


async def save_map(app: App, data: dict[str, list[str]]) -> None:
    await app.settings.set(K.ADMIN_PERMISSIONS, data)


async def allowed_sections(app: App, user_id: int) -> set[str] | None:
    """Returns `None` for unrestricted access (super admins or admins with no restriction set),
    or a `set[str]` of allowed section keys when restricted."""
    if app.config.is_super_admin(user_id):
        return None
    perms = await load_map(app)
    key = str(user_id)
    if key not in perms:
        return None
    return set(perms[key])


async def is_allowed(app: App, user_id: int, section: str) -> bool:
    if section in ("home", ""):
        return True
    allowed = await allowed_sections(app, user_id)
    if allowed is None:
        return True
    return section in allowed


async def toggle_section(app: App, user_id: int, section: str) -> tuple[bool, set[str]]:
    """Toggle `section` for `user_id`. If `user_id` previously had full access (`None`),
    initializes their list with all sections EXCEPT `section`."""
    perms = await load_map(app)
    key = str(user_id)
    if key not in perms:
        cur = set(SECTION_KEYS) - {section}
    else:
        cur = set(perms[key])
        if section in cur:
            cur.discard(section)
        else:
            cur.add(section)
    perms[key] = sorted(cur)
    await save_map(app, perms)
    return (section in cur), cur


async def set_full_access(app: App, user_id: int) -> None:
    perms = await load_map(app)
    if str(user_id) in perms:
        perms.pop(str(user_id), None)
        await save_map(app, perms)


async def set_empty_access(app: App, user_id: int) -> None:
    perms = await load_map(app)
    perms[str(user_id)] = []
    await save_map(app, perms)


def callback_section(cb_data: str) -> str | None:
    """Resolve an admin callback string to its section key (or None if not section-gated)."""
    if not cb_data:
        return None
    if cb_data.startswith("a:"):  # AdminCB(prefix="a", section=...)
        parts = cb_data.split(":", 2)
        return parts[1] if len(parts) >= 2 else None
    prefix = cb_data.split(":", 1)[0]
    return PREFIX_TO_SECTION.get(prefix)
