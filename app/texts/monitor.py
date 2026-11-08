"""Texts for the server/config monitoring section."""

from __future__ import annotations

# ---- buttons
BTN_MONITOR = "مانیتورینگ سرورها 📡"
BTN_ALL = "بررسی همهٔ پنل‌ها 🌐"
BTN_RECHECK = "بررسی دوباره 🔄"
BTN_RECHECK_ALL = "بررسی دوبارهٔ همه 🔄"
BTN_BACK = "بازگشت به مانیتورینگ ⏮"
BTN_USER_MONITOR = "مانیتورینگ لحظه‌ای 📡"
BTN_STYLE = "🎨 طرح کارت: {style}"
STYLE_NAMES = {"intel": "تکنیکال", "cyber": "سایبری", "mono": "مینیمال", "pro": "کلاسیک"}

# ---- admin section
SECTION = (
    "📡 <b>مانیتورینگ سرورها</b>\n\n"
    "وضعیت، پینگ و دسترسیِ سرورهای هر پنل را از داخل ایران و چند دیتاسنتر بررسی کن.\n"
    "یک پنل را انتخاب کن 👇"
)
SECTION_EMPTY = "📡 <b>مانیتورینگ سرورها</b>\n\nهنوز پنلی ثبت نشده است. ابتدا از «پنل‌های VPN» یک پنل اضافه کن."
CHECKING = "⏳ در حال بررسی از نقاط مختلف (ایران + دیتاسنتر)… چند لحظه صبر کن."
CHECKING_ALL = "⏳ در حال بررسی همهٔ پنل‌ها… این ممکن است کمی طول بکشد."

# ---- result caption (admin, one panel's configs)
RESULT = (
    "📡 <b>{name}</b>\n"
    "🟢 آنلاین: <b>{online}/{servers}</b> سرور  ·  بهترین پینگ ایران: <b>{best}</b>\n"
    "🌐 اینترنت بین‌الملل ایران: <b>{intl}</b> ({intl_ms})\n\n"
    "جزئیات هر سرور/کانفیگ در تصویر 👆"
)
STATUS_UP = "🟢 آنلاین"
STATUS_DOWN = "🔴 آفلاین"
NONE = "—"

ALL_HEAD = "📡 <b>وضعیت همهٔ پنل‌ها</b>\n\n"
INTL_ROW = "🌐 اینترنت بین‌الملل ایران: <b>{status}</b> ({ms})\n\n"
ALL_ROW = "{dot} <b>{name}</b> — {iran} · آنلاین {reached}/{total}\n"
ALL_EMPTY = "پنلی برای بررسی نیست."

NO_HOST = "❗️ میزبان این پنل مشخص نیست (آدرس پنل را بررسی کن)."

# ---- customer (config monitoring)
USER_CHECKING = "⏳ در حال بررسی سرورِ کانفیگ از داخل ایران…"
USER_RESULT = (
    "📡 <b>مانیتورینگ کانفیگ</b>\n"
    "{status}  ·  آپ‌تایم {uptime}\n"
    "🌐 سرور: <code>{host}</code>\n"
    "🇮🇷 پینگ از ایران: <b>{iran}</b>  ·  دسترسی: {reached}/{total}\n"
    "🌍 اینترنت بین‌الملل ایران: <b>{intl}</b>"
)
USER_NO_HOST = "❗️ سرور این کانفیگ قابل تشخیص نیست."
