"""Shared texts: main menu buttons, navigation, common errors. Each feature keeps its own texts module."""

from __future__ import annotations

# ---- main menu (labels end with their emoji; premium emoji mapping turns it into a button icon) ----
BTN_BUY_VPN = "خرید اشتراک 🛒"
BTN_TEST = "اکانت تست 🔑"
BTN_BUY_VPS = "خرید سرور مجازی 🖥"
BTN_BUY_HOST = "خرید هاست 🌐"
BTN_BUY_DOMAIN = "خرید دامنه 🌐"
BTN_BUY_RESELLER = "خرید پنل نمایندگی 💎"
BTN_VIRTUAL = "خدمات مجازی ✨"
BTN_MY_SERVICES = "سرویس‌های من 🌍"
BTN_RENEW = "تمدید سرویس ⏳"
BTN_WALLET = "کیف پول 💳"
BTN_REFERRAL = "زیرمجموعه گیری 👥"
BTN_ACCOUNT = "حساب کاربری 👤"
BTN_TUTORIALS = "آموزش 📚"
BTN_SUPPORT = "پشتیبانی ☎️"
BTN_OPEN_SITE = "ورود به وب‌سایت 🌐"
BTN_ENTER_BOT = "ورود به ربات 🚀"
BTN_ADMIN = "پنل مدیریت ⚙️"

# ---- navigation ----
BTN_BACK = "بازگشت ⏮"
BTN_HOME = "منوی اصلی 🏠"
BTN_CANCEL = "لغو ❌"
BTN_CONFIRM = "تایید ✅"
BTN_NEXT = "بعدی ⬅️"
BTN_PREV = "➡️ قبلی"
BTN_SKIP = "رد کردن ⏭"
BTN_YES = "بله ✅"
BTN_NO = "خیر ❌"

# ---- screens ----
MENU_ITEM_OFF = "⛔️ این بخش موقتاً غیرفعال است."
MAIN_MENU_FOOTER = "\n\n<i>{shop} • v{version}</i>"
ACCOUNT = (
    "👤 <b>حساب کاربری</b>\n\n"
    "🆔 شناسه: <code>{user_id}</code>\n"
    "👤 نام: {name}\n"
    "💰 موجودی: <b>{balance}</b>\n"
    "🛍 سرویس‌های فعال: <b>{active}</b> از {total}\n"
    "👥 زیرمجموعه‌ها: <b>{referrals}</b>\n"
    "📅 تاریخ عضویت: {joined}"
)
MY_SERVICES_TITLE = "🌍 <b>سرویس‌های من</b>\n\nبرای مدیریت هر سرویس روی آن بزنید:"
MY_SERVICES_SUMMARY = (
    "🌍 <b>سرویس‌های من</b>\n\n"
    "همه سرویس‌ها و سفارش‌های شما در یک نگاه:\n\n"
    "✅ سرویس‌های فعال: <b>{active} سرویس</b>\n"
    "⏳ در انتظار: <b>{pending} مورد</b>\n"
    "📦 مجموع سرویس‌ها: <b>{total} مورد</b>\n\n"
    "برای مدیریت هر سرویس روی آن بزنید 👇"
)
MAIN_MENU_RICH = (
    "🚀 <b>{shop}</b>\n\n"
    "سلام <b>{name}</b> عزیز 👋\n\n"
    "{welcome}\n\n"
    "💰 موجودی کیف پول: <b>{balance}</b>\n"
    "🌍 سرویس‌های فعال: <b>{active} سرویس</b>\n"
    "🆔 شناسه کاربری: <code>{user_id}</code>\n"
    "🏷 نسخه: v{version}"
)
MAIN_MENU_PROMPT = "\n\nبرای شروع یکی از گزینه‌های منو را انتخاب کنید 👇"
NO_SERVICES = "📂 شما هیچ سرویسی ندارید\n🛒 برای خرید اشتراک اقدام کنید"
SERVICE_KIND = {"vpn": "🔐", "vps": "🖥", "domain": "🌐", "reseller": "💎", "virtual": "✨", "botlicense": "🤖"}
SERVICE_STATUS = {
    "pending": "⏳ در انتظار",
    "active": "✅ فعال",
    "expired": "⌛️ منقضی",
    "suspended": "⛔️ مسدود",
    "cancelled": "❌ لغو شده",
    "failed": "⚠️ ناموفق",
}

# ---- errors / guards ----
BANNED = "⛔️ دسترسی شما به ربات مسدود شده است.\nدر صورت اعتراض با پشتیبانی تماس بگیرید."
MAINTENANCE = "🛠 ربات در حال به‌روزرسانی است.\nلطفاً کمی بعد دوباره امتحان کنید."
RESTORING = "♻️ اطلاعات ربات در حال بازیابی از نسخه پشتیبان است.\nلطفاً یک دقیقه دیگر دوباره امتحان کنید."
THROTTLED = "⏳ لطفاً کمی آهسته‌تر!"
EXPIRED_BUTTON = "این دکمه منقضی شده است؛ منوی اصلی دوباره نمایش داده شد."
NOT_ALLOWED = "⛔️ اجازه‌ی این کار را ندارید."
NOT_FOUND = "❗️ موردی یافت نشد."
ERROR = "⚠️ خطایی رخ داد. لطفاً دوباره تلاش کنید."
INVALID_NUMBER = "❗️ لطفاً یک عدد معتبر (فقط رقم) ارسال کنید."
SEND_TEXT = "❗️ لطفاً پاسخ را به‌صورت متن ارسال کنید."
CANCELLED = "❌ عملیات لغو شد."
UNKNOWN_INPUT = "از دکمه‌های منو استفاده کنید 👇"

# ---- force join ----
FORCE_JOIN = (
    "📢 <b>عضویت در کانال</b>\n\n"
    "برای استفاده از ربات ابتدا در کانال‌های زیر عضو شوید و سپس روی «✅ عضو شدم» بزنید:"
)
FORCE_JOIN_SUSPENDED_SCREEN = (
    "⚠️ <b>حساب کاربری شما موقتاً غیرفعال است</b>\n\n"
    "به دلیل خروج از کانال‌های اسپانسر ربات، حساب شما موقتاً غیرفعال شده است.\n"
    "لطفاً دوباره در کانال‌های زیر عضو شوید و سپس روی «عضو شدم ✅» بزنید تا اکانت شما مجدداً فعال شود 👇"
)
FORCE_JOIN_LEFT_SUSPENDED = (
    "⚠️ <b>حساب کاربری شما موقتاً غیرفعال شد</b>\n\n"
    "شما از کانال‌های اسپانسر ربات خارج شده‌اید؛ به همین دلیل دسترسی حساب شما تا زمان عضویت مجدد "
    "موقتاً غیرفعال شد.\n\n"
    "لطفاً دوباره در کانال‌های زیر عضو شوید و روی «عضو شدم ✅» بزنید تا اکانت شما مجدداً فعال شود 👇"
)
FORCE_JOIN_LEFT_SUSPENDED_VPN = (
    "⚠️ <b>حساب کاربری و سرویس‌های VPN شما موقتاً غیرفعال شدند</b>\n\n"
    "شما از کانال‌های اسپانسر ربات خارج شده‌اید؛ به همین دلیل دسترسی شما به ربات و "
    "سرویس‌های VPN فعالتان ({count} سرویس) در پنل موقتاً قطع و غیرفعال شد.\n\n"
    "تا زمانی که عضو کانال‌های زیر نشوید، سرویس‌ها فعال نخواهند شد.\n"
    "لطفاً دوباره عضو شوید و روی «عضو شدم ✅» بزنید 👇"
)
FORCE_JOIN_REACTIVATED = (
    "✅ <b>اکانت شما مجدداً فعال شد</b>\n\n"
    "عضویت شما در کانال‌های اسپانسر تأیید شد و حساب کاربری (و سرویس‌های فعال) شما دوباره فعال گردید."
)
FORCE_JOIN_REACTIVATED_TOAST = "✅ عضویت شما تأیید شد و اکانت شما مجدداً فعال گردید."
BTN_JOINED = "عضو شدم ✅"
NOT_JOINED_YET = "❗️ هنوز در همه‌ی کانال‌ها عضو نشده‌اید."

# ---- expiry reminders (worker) ----
BTN_RENEW_SERVICE = "تمدید سرویس ⏳"
BTN_VIEW_SERVICE = "مشاهده سرویس 🔍"
SERVICE_EXPIRY_REMINDER = (
    "⏰ <b>یادآوری تمدید سرویس</b>\n\n"
    "{icon} سرویس <b>{title}</b> رو به اتمام است.\n"
    "⏳ زمان باقی‌مانده: <b>{remaining}</b>\n"
    "📅 تاریخ انقضا: {date}\n\n"
    "برای جلوگیری از قطع شدن سرویس، همین حالا آن را تمدید کنید 👇"
)
SERVICE_EXPIRED_NOTICE = (
    "⌛️ <b>سرویس شما منقضی شد</b>\n\n"
    "{icon} سرویس <b>{title}</b> در تاریخ {date} به پایان رسید.\n"
    "برای ادامه‌ی استفاده، سرویس را تمدید کنید 👇"
)
ADMIN_SERVICES_EXPIRED = "⌛️ <b>{count} سرویس دستی منقضی شد</b>\n(در صورت نیاز آن‌ها را غیرفعال کنید)\n\n{lines}"

# ---- wallet shortcut used by every purchase flow ----
INSUFFICIENT_BALANCE = (
    "❗️ <b>موجودی کیف پول کافی نیست</b>\n\n"
    "💰 موجودی شما: {balance}\n"
    "🧾 مبلغ قابل پرداخت: {price}\n"
    "➕ کسری: <b>{missing}</b>\n\n"
    "برای ادامه، کیف پول خود را شارژ کنید."
)
BTN_TOPUP_MISSING = "شارژ کیف پول 💳"

# ---- discount codes (shared by all purchase flows) ----
BTN_DISCOUNT = "استفاده از کد تخفیف 🏷"
ENTER_DISCOUNT = "🏷 <b>کد تخفیف را وارد کنید</b>\n\nکد تخفیف خود را ارسال کنید:"
DISCOUNT_ERRORS = {
    "not_found": "❗️ کد تخفیف معتبر نیست.",
    "inactive": "❗️ این کد تخفیف غیرفعال است.",
    "expired": "❗️ مهلت استفاده از این کد تخفیف تمام شده است.",
    "used_up": "❗️ ظرفیت این کد تخفیف تکمیل شده است.",
    "already_used": "❗️ شما قبلاً از این کد تخفیف استفاده کرده‌اید.",
    "not_applicable": "❗️ این کد تخفیف برای این محصول قابل استفاده نیست.",
}
DISCOUNT_APPLIED = "✅ کد تخفیف <b>{code}</b> اعمال شد: {amount} تخفیف"
