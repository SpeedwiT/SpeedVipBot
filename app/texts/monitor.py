"""Texts for the server/config monitoring section."""

from __future__ import annotations

# ---- buttons
BTN_MONITOR = "مانیتورینگ سرورها 📡"
BTN_ALL = "بررسی همهٔ پنل‌ها 🌐"
BTN_RECHECK = "بررسی دوباره 🔄"
BTN_RECHECK_ALL = "بررسی دوبارهٔ همه 🔄"
BTN_BACK = "بازگشت به مانیتورینگ ⏮"
BTN_USER_MONITOR = "مانیتورینگ لحظه‌ای 📡"

# ---- admin section
SECTION = (
    "📡 <b>مانیتورینگ سرورها</b>\n\n"
    "وضعیت، پینگ و دسترسیِ سرورهای هر پنل را از داخل ایران و چند دیتاسنتر بررسی کن.\n"
    "یک پنل را انتخاب کن 👇"
)
SECTION_EMPTY = "📡 <b>مانیتورینگ سرورها</b>\n\nهنوز پنلی ثبت نشده است. ابتدا از «پنل‌های VPN» یک پنل اضافه کن."
CHECKING = "⏳ در حال بررسی از نقاط مختلف (ایران + دیتاسنتر)… چند لحظه صبر کن."
CHECKING_ALL = "⏳ در حال بررسی همهٔ پنل‌ها… این ممکن است کمی طول بکشد."

# ---- result caption (admin, single panel)
RESULT = (
    "📡 <b>{name}</b>\n"
    "{status}  ·  آپ‌تایم {uptime}\n"
    "🌐 میزبان: <code>{host}</code>{ip}\n"
    "🇮🇷 پینگ ایران: <b>{iran}</b>  ·  دسترسی: {reached}/{total}\n"
    "⚡️ بهترین: {best}  ·  🐢 بدترین: {worst}"
)
STATUS_UP = "🟢 آنلاین"
STATUS_DOWN = "🔴 آفلاین"
IP_LINE = "\n🔢 آی‌پی: <code>{ip}</code>"
NONE = "—"

ALL_HEAD = "📡 <b>وضعیت همهٔ پنل‌ها</b>\n\n"
ALL_ROW = "{dot} <b>{name}</b> — {iran} · آپ‌تایم {uptime} · {reached}/{total}\n"
ALL_EMPTY = "پنلی برای بررسی نیست."

NO_HOST = "❗️ میزبان این پنل مشخص نیست (آدرس پنل را بررسی کن)."

# ---- customer (config monitoring)
USER_CHECKING = "⏳ در حال بررسی سرورِ کانفیگ از داخل ایران…"
USER_RESULT = (
    "📡 <b>مانیتورینگ کانفیگ</b>\n"
    "{status}  ·  آپ‌تایم {uptime}\n"
    "🌐 سرور: <code>{host}</code>\n"
    "🇮🇷 پینگ از ایران: <b>{iran}</b>  ·  دسترسی: {reached}/{total}"
)
USER_NO_HOST = "❗️ سرور این کانفیگ قابل تشخیص نیست."
