"""Texts of the smart troubleshooting section (admin)."""

from __future__ import annotations

BTN_DIAG = "عیب‌یابی هوشمند 🩺"
BTN_RUN = "بررسی کامل سیستم 🔍"
BTN_FIX_ALL = "رفع خودکار همه‌ی مشکلات 🛠"
BTN_ERRORS = "خطاهای اخیر 🧾"
BTN_ERRORS_CLEAR = "پاک کردن خطاها 🗑"
BTN_USER = "عیب‌یابی یک کاربر 👤"
BTN_CACHES = "پاک کردن حافظه‌های موقت ♻️"
BTN_AUTOHEAL_ON = "رفع خودکار مشکلات: روشن ✅"
BTN_AUTOHEAL_OFF = "رفع خودکار مشکلات: خاموش ⛔️"
AUTOHEAL_ON = "✅ رفع خودکار مشکلات روشن شد؛ ربات هر چند دقیقه بخش‌ها را بررسی و مشکلات را خودکار برطرف می‌کند."
AUTOHEAL_OFF = "⛔️ رفع خودکار مشکلات خاموش شد."
BTN_BACK = "بازگشت به عیب‌یابی ⏮"
BTN_FIX = "رفع: {title}"
BTN_USER_RESET = "ریست وضعیت کاربر ♻️"
BTN_TRACE_ON = "شروع ردیابی 🔴"
BTN_TRACE_OFF = "توقف ردیابی ⏹"
BTN_TRACE_SHOW = "نمایش ردیابی 📜"
BTN_USER_REFRESH = "به‌روزرسانی 🔄"

HOME = (
    "🩺 <b>عیب‌یابی هوشمند</b>\n\n"
    "{summary}\n"
    "🧾 خطاهای ۲۴ ساعت اخیر: <b>{errors}</b>\n\n"
    "• <b>بررسی کامل</b>: دیتابیس و مایگریشن‌ها، Redis، اتصال تلگرام، ورکر، تنظیمات، روش‌های پرداخت، "
    "ایموجی‌های پریمیوم، پنل‌ها و فاکتورهای گیرکرده را بررسی می‌کند و برای هر مشکل دکمه‌ی رفع خودکار می‌دهد.\n"
    "• <b>عیب‌یابی کاربر</b>: وضعیت فرم، فاکتورهای باز و احراز هویت یک کاربر + ریست و ردیابی دکمه‌هایی که می‌زند.\n"
    "• هر خطای سیستم ثبت و (یک بار در ساعت برای هر خطا) به مدیران اصلی اطلاع داده می‌شود."
)
SUMMARY_NONE = "ℹ️ هنوز بررسی‌ای انجام نشده است."
SUMMARY_OK = "✅ آخرین بررسی ({time}): همه‌چیز سالم است."
SUMMARY_PROBLEMS = "⚠️ آخرین بررسی ({time}): <b>{count}</b> مشکل"
RUNNING = "⏳ در حال بررسی همه‌ی بخش‌ها... (چند ثانیه)"
REPORT = "🔍 <b>نتیجه‌ی بررسی کامل</b> — {time}\n\n{lines}\n\n{footer}"
REPORT_LINE = "{icon} <b>{title}</b>{detail}"
REPORT_DETAIL = "\n      <i>{detail}</i>"
REPORT_ALL_OK = "✅ همه‌ی بخش‌ها سالم هستند."
REPORT_FIXABLE = "🛠 {count} مشکل به‌صورت خودکار قابل رفع است؛ دکمه‌ی هر مورد یا «رفع خودکار همه» را بزنید."
REPORT_MANUAL = "ℹ️ مشکلات باقی‌مانده رفع خودکار ندارند؛ توضیح هر مورد را ببینید."
ICONS = {"ok": "✅", "warn": "⚠️", "fail": "❌"}
FIX_RESULTS = "🛠 <b>نتیجه‌ی رفع خودکار</b>\n\n{lines}\n\nبرای اطمینان دوباره «بررسی کامل» را بزنید."
NOTHING_TO_FIX = "✅ مشکلی برای رفع خودکار پیدا نشد."
NOT_ALLOWED = "⛔️ این بخش فقط برای مدیران اصلی است."
TIMEOUT = "در زمان مجاز پاسخ نداد"

CHECK_DB = "دیتابیس"
CHECK_MIGRATIONS = "ساختار دیتابیس (مایگریشن)"
CHECK_REDIS = "Redis"
CHECK_TELEGRAM = "اتصال به تلگرام"
CHECK_WORKER = "ورکر (کارهای زمان‌بندی‌شده)"
CHECK_SETTINGS = "تنظیمات"
CHECK_PAYMENTS = "روش‌های پرداخت"
CHECK_EMOJIS = "ایموجی‌های پریمیوم"
CHECK_PANELS = "پنل‌ها"
CHECK_INVOICES = "فاکتورهای آنلاین"
CHECK_ERRORS = "خطاهای اخیر"

MIGRATIONS_OK = "نسخه {rev}"
MIGRATIONS_BEHIND = "دیتابیس روی نسخه‌ی {current} است ولی کد به {head} نیاز دارد؛ بخش‌های جدید خطا می‌دهند"
WORKER_DOWN = "ورکر جواب نمی‌دهد: پرداخت‌های آنلاین خودکار تایید نمی‌شوند و یادآوری‌ها ارسال نمی‌شود"
WORKER_STALE = "آخرین علامت حیات {age} ثانیه پیش"
WORKER_OK = "فعال (آخرین علامت حیات {age} ثانیه پیش)"
SETTINGS_BROKEN = "مقادیر نامعتبر: {keys}"
PAYMENTS_BROKEN = "روشن ولی تنظیم‌نشده: {methods} (کاربران با خطا روبه‌رو می‌شوند)"
PAYMENTS_NONE = "هیچ روش پرداختی فعال نیست"
PAYMENTS_OK = "{count} روش فعال و آماده"
EMOJIS_INVALID = "تلگرام این ایموجی‌ها را نمی‌شناسد: {emojis}"
EMOJIS_BLOCKED = "به‌طور موقت کنار گذاشته شده: {emojis}"
PANELS_NONE = "پنلی ثبت نشده"
PANELS_OK = "{count} پنل در دسترس"
PANELS_DOWN = "در دسترس نیست:\n{lines}"
INVOICES_STUCK = "{count} فاکتور با مهلت تمام‌شده هنوز باز است"
ERRORS_NONE = "خطایی ثبت نشده"
ERRORS_RECENT = "{count} خطا ({kinds} نوع) — «خطاهای اخیر» را ببینید"
METHOD_KEYS = {
    "card_enabled": "کارت‌به‌کارت (کارتی فعال نیست)",
    "zarinpal_enabled": "زرین‌پال (مرچنت کد ندارد)",
    "cubepay_enabled": "CubePay (توکن ندارد)",
    "nowpayments_enabled": "NowPayments (API Key یا ارز ندارد)",
}

FIXED_MIGRATIONS = "✅ مایگریشن‌ها اجرا شد و ساختار دیتابیس به‌روز شد."
FIXED_SETTINGS = "✅ این تنظیمات به مقدار پیش‌فرض برگشت: {keys}"
FIXED_PAYMENTS = "✅ این روش‌ها خاموش شد تا کاربران خطا نبینند (پس از تنظیم دوباره روشن کنید): {methods}"
FIXED_EMOJIS = "✅ ایموجی‌های نامعتبر حذف شد: {emojis}"
FIXED_UNBLOCK = "✅ ایموجی‌های کنارگذاشته دوباره امتحان می‌شوند."
FIXED_INVOICES = "✅ فاکتورها بررسی شد: {credited} مورد شارژ و {expired} مورد منقضی شد."
FIXED_CACHES = "✅ حافظه‌های موقت تنظیمات و ایموجی پاک شد"
FIXED_CACHES_AI = " (دانش‌نامه‌ی هوش مصنوعی هم دوباره ساخته می‌شود)"
FIXED_WORKER = "✅ ورکر دوباره راه‌اندازی شد و کار می‌کند."
FIXED_WORKER_INVOICES = "🧾 در این فاصله فاکتورهای آنلاین بررسی شد: {credited} مورد شارژ و {expired} مورد منقضی شد."
FIXED_ERRORS = "✅ فهرست «خطاهای اخیر» پاک شد؛ همهٔ بخش‌ها الان سالم‌اند و این خطاها گذرا بوده‌اند."
FIX_WORKER_SENT = "⏳ دستور راه‌اندازی دوباره‌ی ورکر به سرور فرستاده شد."
FIX_WORKER_SLOW = (
    "⚠️ دستور راه‌اندازی دوباره‌ی ورکر فرستاده شد ولی هنوز علامت حیات نداده؛ یکی دو دقیقه بعد دوباره «بررسی کامل» "
    "را بزنید. اگر باز هم خطا بود روی سرور <code>SpeediT logs</code> را ببینید."
)
FIX_RESTART_SENT = "⏳ دستور راه‌اندازی دوباره‌ی سرویس‌ها (دیتابیس، Redis، ورکر) به سرور فرستاده شد؛ یک دقیقه بعد دوباره بررسی کنید."
FIX_NO_AGENT = (
    "❗️ دستیار سرور نصب نیست، پس ربات نمی‌تواند سرویس‌ها را راه‌اندازی کند. یک بار روی سرور "
    "<code>SpeediT restart</code> را بزنید (دستیار هم نصب می‌شود و از این به بعد رفع خودکار کار می‌کند)."
)
FIX_AGENT_BUSY = "⏳ سرور در حال انجام یک کار دیگر است (مثلاً به‌روزرسانی)؛ کمی بعد دوباره امتحان کنید."
FIX_FAILED = "❌ رفع خودکار ناموفق بود: {error}"
FIX_UNKNOWN = "❌ رفع خودکاری برای این مورد وجود ندارد."

ERRORS = "🧾 <b>خطاهای اخیر</b> (جدیدترین بالا)\n\n{items}"
ERRORS_EMPTY = "🧾 خطایی ثبت نشده است. 👌"
ERROR_ITEM = (
    "❌ <b>{type}</b> — {time}\n"
    "📍 {where}{user}\n"
    "💬 <code>{message}</code>\n"
    "<pre>{trace}</pre>"
    "{hint}\n"
)
ERROR_USER = " · 👤 <code>{user}</code>"
ERROR_HINT = "💡 {hint}\n"
ERRORS_CLEARED = "🗑 خطاها پاک شد."
ADMIN_ALERT = (
    "🚨 <b>خطای سیستم</b>\n\n"
    "📍 {where}{user}\n"
    "❌ <code>{type}: {message}</code>\n"
    "{hint}\n"
    "برای بررسی و رفع، «عیب‌یابی هوشمند» را بزنید. (این خطا تا یک ساعت دوباره اطلاع داده نمی‌شود)"
)

HINT_MIGRATION = "ساختار دیتابیس قدیمی است؛ در «بررسی کامل» دکمه‌ی رفع مایگریشن را بزنید."
HINT_DATABASE = "اتصال به دیتابیس قطع شده؛ روی سرور SpeediT status و SpeediT restart را بزنید."
HINT_REDIS = "Redis در دسترس نیست؛ روی سرور SpeediT status را بررسی کنید."
HINT_EMOJI = "تلگرام یک ایموجی پریمیوم را نپذیرفت؛ «بررسی کامل» ایموجی‌های نامعتبر را پیدا و حذف می‌کند."
HINT_TIMEOUT = "یک سرویس بیرونی (پنل، درگاه یا تلگرام) دیر جواب داد؛ اگر تکرار شد اتصال سرور را بررسی کنید."
HINT_PANEL = "پنل جواب درست نداد؛ «بررسی کامل» وضعیت پنل‌ها را نشان می‌دهد."
HINT_SECRET_KEY = "مقادیر رمزنگاری‌شده با SECRET_KEY فعلی باز نمی‌شوند؛ احتمالاً SECRET_KEY فایل .env عوض شده است."
HINT_TRANSIENT = "اختلال موقتیِ شبکه/تلگرام بود؛ معمولاً با تلاش دوباره درست می‌شود. اگر الان همهٔ بخش‌ها سالم‌اند، از همین صفحه «خطاهای اخیر» را پاک کن."

ASK_USER = "👤 آیدی عددی کاربر (یا یوزرنیم با @) را بفرستید:"
USER_NOT_FOUND = "❗️ کاربری با این مشخصات پیدا نشد."
USER = (
    "👤 <b>عیب‌یابی کاربر</b> <code>{id}</code> — {name}\n\n"
    "🚦 حساب: {status}\n"
    "📝 وضعیت فرم: {state}\n"
    "🧾 فاکتورهای باز: {invoices}\n"
    "🪪 احراز هویت کارت: {kyc}\n"
    "🔴 ردیابی: {trace}\n"
    "🧾 خطاهای این کاربر (اخیر): <b>{errors}</b>\n\n"
    "{advice}"
)
USER_ACTIVE = "✅ فعال"
USER_BANNED = "⛔️ مسدود"
STATE_NONE = "هیچ (عادی)"
TRACE_ON = "روشن — هر دکمه یا پیام این کاربر ثبت می‌شود"
TRACE_OFF = "خاموش"
ADVICE_STATE = "💡 کاربر در وسط یک فرم مانده است؛ اگر گیر کرده، «ریست وضعیت کاربر» را بزنید.\n"
ADVICE_TRACE = (
    "💡 برای پیدا کردن علت یک رفتار عجیب: «شروع ردیابی» را بزنید، از کاربر بخواهید همان کار را تکرار کند، "
    "سپس «نمایش ردیابی» را ببینید؛ برای هر دکمه نشان داده می‌شود کدام بخش ربات جواب داده است.\n"
)
USER_RESET_DONE = "♻️ وضعیت فرم و قفل‌های کاربر ریست شد."
TRACE = "📜 <b>ردیابی کاربر</b> <code>{id}</code> (جدیدترین بالا)\n\n{items}"
TRACE_EMPTY = "📜 هنوز چیزی ثبت نشده؛ از کاربر بخواهید کارش را تکرار کند و دوباره «نمایش ردیابی» را بزنید."
TRACE_ITEM = "🕘 {time} · {kind} <code>{what}</code>\n    ⚙️ {handler}\n    📝 {before} ← {after}{error}\n"
TRACE_ERROR = "\n    ❌ <code>{error}</code>"
TRACE_FALLBACK = "⚠️ هیچ بخشی جواب نداد (برگشت به منوی اصلی)"
KIND_CALLBACK = "🔘 دکمه"
KIND_MESSAGE = "✉️ پیام"


# ---- automatic self-healing (background) ----
HEAL_REPORT = (
    "🩺 <b>عیب‌یابی خودکار</b>\n\n"
    "{found}\n\n"
    "{fixed}{manual}"
)
HEAL_FOUND = "⚠️ ربات {count} مشکل پیدا کرد و به‌صورت خودکار بررسی کرد:"
HEAL_FIXED_HEAD = "✅ <b>به‌صورت خودکار برطرف شد:</b>\n{items}"
HEAL_FIXED_ITEM = "• <b>{title}</b> — {message}"
HEAL_MANUAL_HEAD = "\n\n❗️ <b>نیاز به بررسی شما:</b>\n{items}"
HEAL_MANUAL_ITEM = "• <b>{title}</b>: {detail}"
BTN_DIAG_OPEN = "باز کردن عیب‌یابی 🩺"
