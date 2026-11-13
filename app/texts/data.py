"""Texts of the admin data center "📂 مرکز داده": orders of every kind, global search, CSV exports. Owner: feature H."""

from __future__ import annotations

# ---- buttons ----
BTN_ALL_USERS = "همه کاربران 👥"
BTN_ALL_INVOICES = "همه فاکتورها 🧾"
BTN_ALL_TX = "تراکنش‌های کیف پول 📒"
BTN_ALL_ORDERS = "همه سفارش‌ها 🛍"
BTN_SEARCH = "جستجوی سراسری 🔎"
BTN_EXPORT = "خروجی اکسل 📤"
BTN_REFRESH = "بروزرسانی آمار 🔄"
BTN_BACK_TO_DATA = "بازگشت به مرکز داده ⏮"
BTN_BACK_TO_ORDERS = "بازگشت به لیست سفارش‌ها ⏮"
BTN_BACK_TO_ORDER = "بازگشت به سفارش ⏮"
BTN_OWNER = "کارت کاربر 👤"
BTN_USER_ORDERS = "سفارش‌های این کاربر 🛍"
BTN_CLEAR_USER = "همه کاربران (حذف فیلتر) 👥"
BTN_EXTEND = "تمدید دستی ⏳"
BTN_STATUS = "تغییر وضعیت 🔄"
BTN_NOTE = "یادداشت ادمین 📝"
BTN_NOTE_DELETE = "حذف یادداشت 🗑"
BTN_DELETE = "حذف سفارش 🗑"
BTN_DELETE_ONLY = "فقط حذف از ربات 🗑"
BTN_DELETE_WITH_PANEL = "حذف از ربات و پنل ⛔️"
BTN_CONFIRM = "تأیید و ثبت ✅"
BTN_NEW_SEARCH = "جستجوی جدید 🔎"
BTN_EXPORT_USERS = "کاربران 👥"
BTN_EXPORT_INVOICES = "فاکتورها 🧾"
BTN_EXPORT_ORDERS = "سفارش‌ها 🛍"
BTN_EXPORT_TX = "تراکنش‌ها 📒"
BTN_PERIOD_TODAY = "امروز 📅"
BTN_PERIOD_7D = "7 روز اخیر 📅"
BTN_PERIOD_30D = "30 روز اخیر 📅"
BTN_PERIOD_ALL = "کل اطلاعات 🗂"

# ---- home ----
HOME = (
    "📂 <b>مرکز داده</b>\n\n"
    "👥 کاربران: <b>{users}</b> (امروز +{users_today})\n"
    "🛍 سفارش‌ها: <b>{services}</b>\n"
    "{service_lines}\n\n"
    "🧾 فاکتورهای پرداخت‌شده امروز: <b>{paid_today}</b> ({paid_today_sum})\n"
    "💰 فروش امروز: {sales_today}\n"
    "📈 فروش این ماه ({month}): <b>{sales_month}</b>\n"
    "⏳ فاکتورهای در انتظار بررسی: <b>{review}</b>\n\n"
    "<i>بروزرسانی: {now}</i>"
)
SERVICE_LINE = "   {label}: {count}"
NO_SERVICES = "   —"

# ---- kinds / statuses (filters & cards) ----
KIND_NAMES = {"vpn": "VPN", "vps": "سرور", "domain": "دامنه", "reseller": "نمایندگی", "virtual": "مجازی", "botlicense": "لایسنس"}
KIND_FULL = {"vpn": "اشتراک VPN", "vps": "سرور مجازی", "domain": "دامنه", "reseller": "پنل نمایندگی", "virtual": "خدمات مجازی", "botlicense": "لایسنس ربات"}
STATUS_SHORT = {
    "pending": "در انتظار",
    "active": "فعال",
    "expired": "منقضی",
    "suspended": "معلق",
    "cancelled": "لغو",
    "failed": "ناموفق",
}
FILTER_ALL = "همه"
FILTER_MARK = "✅ "
INVOICE_STATUS = {
    "pending": "⏳ در انتظار پرداخت",
    "review": "🔎 در انتظار بررسی",
    "paid": "✅ پرداخت‌شده",
    "rejected": "❌ رد شده",
    "cancelled": "🚫 لغو شده",
    "expired": "⌛️ منقضی",
}
INVOICE_KIND = {
    "topup": "شارژ کیف پول",
    "purchase": "خرید",
    "renewal": "تمدید",
    "refund": "بازگشت وجه",
    "admin": "تغییر دستی",
    "referral": "پورسانت",
    "bot_license": "لایسنس ربات",
}
DOMAIN_STATUS = {
    "awaiting_admin": "⏳ در انتظار ثبت توسط ادمین",
    "awaiting_ns": "🕓 در انتظار نیم‌سرورهای کاربر",
    "ns_review": "🔎 بررسی نیم‌سرورها",
    "active": "✅ فعال",
    "rejected": "❌ رد شده",
}

# ---- orders list ----
ORDERS = (
    "🛍 <b>همه سفارش‌ها</b>{user}\n\n"
    "🔎 فیلتر: {kind} · {status}\n"
    "📊 تعداد: <b>{count}</b> سفارش · صفحه {page} از {pages}\n\n"
    "{lines}"
)
ORDERS_USER = "\n👤 کاربر: {name} (<code>{user_id}</code>)"
ORDERS_EMPTY = "📭 سفارشی با این فیلتر پیدا نشد."
ORDER_LINE = "<b>#{id}</b> · {icon} {kind} · {title} · {status} · {price} · {date} · 👤 <code>{user_id}</code>"
ORDER_BUTTON = "#{id} · {kind} · {status}"
KIND_FILTER_LABEL = "{mark}{name} ({count})"

# ---- order card ----
ORDER = (
    "🛍 <b>سفارش #{id}</b>\n\n"
    "👤 مالک: {owner} (<code>{user_id}</code>)\n"
    "🏷 نوع: {icon} {kind}\n"
    "📦 عنوان: {title}\n"
    "🧩 محصول: {product}\n"
    "💰 قیمت: {price}\n"
    "📊 وضعیت: {status}\n"
    "📅 ثبت: {created}\n"
    "⏳ انقضا: {expires}\n"
    "🔔 یادآوری‌های ارسال‌شده: {reminders}\n"
    "📝 یادداشت ادمین: {note}\n"
    "{details}\n\n"
    "🧾 <b>فاکتورها</b>\n{invoices}"
)
UNLIMITED = "نامحدود"
EXPIRES = "{date} ({days})"
DAYS_LEFT = "{days} روز مانده"
EXPIRED_AGO = "منقضی شده"
REMINDER_DAYS = "{days} روز"
REMINDER_EXPIRED = "اعلام انقضا"
NONE = "—"
NO_INVOICES = "فاکتوری برای این سفارش ثبت نشده است."
INVOICE_LINE = "• <code>{code}</code> · {kind} · {amount} · {status} · {date}"
INVOICE_BUTTON = "🧾 {code} · {status}"
DETAILS_MISSING = "\n⚠️ اطلاعات تکمیلی این سرویس ثبت نشده است."
VPN_DETAILS = (
    "\n🔐 <b>جزئیات VPN</b>\n"
    "🖥 پنل: {panel}\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "📦 حجم: {used} از {limit}\n"
    "📅 مدت پلن: {days}\n"
    "📱 تعداد کاربر: {users}\n"
    "{test}"
    "🔄 آخرین همگام‌سازی: {synced}\n"
    "🔗 لینک اشتراک: {sub}"
)
VPN_TEST = "🧪 اکانت تست\n"
VPS_DETAILS = (
    "\n🖥 <b>جزئیات سرور</b>\n"
    "🌐 IP: <code>{ip}</code>\n"
    "🔌 پورت SSH: {port}\n"
    "👤 کاربر: <code>{user}</code>\n"
    "💿 سیستم‌عامل: Ubuntu {os}\n"
    "⚙️ مشخصات: {specs}\n"
    "📨 درخواست‌های باز: <b>{requests}</b>"
)
DOMAIN_DETAILS = (
    "\n🌐 <b>جزئیات دامنه</b>\n"
    "🔤 دامنه: <code>{domain}</code>\n"
    "📅 مدت: {years} سال\n"
    "📊 وضعیت: {status}\n"
    "🧭 نیم‌سرورها: {ns}\n"
    "🕓 نیم‌سرورهای درخواستی: {requested}"
)
BOTLICENSE_DETAILS = (
    "\n🤖 <b>جزئیات لایسنس ربات</b>\n"
    "🔢 کدها: {codes}\n"
    "🤖 فعال روی ربات: {bot}\n"
    "📅 تاریخ فعال‌سازی: {activated}\n"
    "🌐 آخرین بررسی آنلاین: {check}"
)
VIRTUAL_DETAILS = (
    "\n✨ <b>جزئیات خدمات مجازی</b>\n"
    "📝 اطلاعات خریدار: {input}\n"
    "📦 اطلاعات تحویل: {delivery}\n"
    "📅 زمان تحویل: {delivered}"
)
RESELLER_DETAILS = (
    "\n💎 <b>جزئیات نمایندگی</b>\n"
    "🖥 پنل: {panel}\n"
    "🔗 آدرس ورود: {url}\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "🚚 تحویل: {mode}\n"
    "📅 زمان تحویل: {delivered}"
)
AUTO = "خودکار"
MANUAL = "دستی"

# ---- order actions ----
ASK_DAYS = (
    "⏳ <b>تمدید دستی سفارش #{id}</b>\n\n"
    "انقضای فعلی: {expires}\n\n"
    "چند روز اضافه شود؟ (1 تا 3650)\n"
    "<i>اگر سرویس منقضی شده باشد، تمدید از امروز حساب می‌شود.</i>"
)
BAD_DAYS = "❗️ تعداد روز باید عددی بین 1 تا 3650 باشد. دوباره ارسال کنید:"
CONFIRM_EXTEND = (
    "⏳ <b>تأیید تمدید دستی</b>\n\n"
    "🛍 سفارش: #{id} · {title}\n"
    "➕ مدت: <b>{days}</b> روز\n"
    "📅 انقضای فعلی: {old}\n"
    "📅 انقضای جدید: <b>{new}</b>\n"
    "{panel_note}"
)
PANEL_NOTE = "🖥 تاریخ انقضا روی پنل VPN هم به‌روزرسانی می‌شود.\n"
EXTENDED = "✅ سفارش #{id} تا {date} تمدید شد."
EXTEND_PANEL_FAILED = "⚠️ تمدید روی پنل VPN ناموفق بود؛ تغییری اعمال نشد.\n{error}"
STATUS_SCREEN = (
    "🔄 <b>تغییر وضعیت سفارش #{id}</b>\n\n"
    "وضعیت فعلی: {status}\n\n"
    "وضعیت جدید را انتخاب کنید:\n"
    "<i>این تغییر فقط در ربات ثبت می‌شود و روی پنل یا سرور اعمال نمی‌شود.</i>"
)
STATUS_CHANGED = "✅ وضعیت به «{status}» تغییر کرد."
STATUS_SAME = "این سفارش همین حالا در این وضعیت است."
DELETE_SCREEN = (
    "🗑 <b>حذف سفارش #{id}</b>\n\n"
    "🛍 {title}\n"
    "👤 کاربر: <code>{user_id}</code>\n"
    "وضعیت: {status}\n\n"
    "{panel_note}"
    "⚠️ سفارش از ربات پاک می‌شود و دیگر در «سرویس‌های من» کاربر دیده نمی‌شود. "
    "فاکتورهای پرداختی کاربر برای حسابداری باقی می‌مانند.\n"
    "<b>این کار برگشت‌پذیر نیست.</b>"
)
DELETE_PANEL_NOTE = (
    "🖥 این سفارش یک اکانت روی پنل <b>{panel}</b> دارد (<code>{username}</code>).\n"
    "اگر «حذف از ربات و پنل» را بزنید، اکانت روی پنل هم پاک می‌شود.\n\n"
)
DELETED = "✅ سفارش #{id} حذف شد."
DELETED_WITH_PANEL = "✅ سفارش #{id} حذف شد و اکانت روی پنل هم پاک شد."
DELETE_PANEL_FAILED = "⚠️ سفارش #{id} از ربات حذف شد، اما حذف از پنل انجام نشد:\n{error}"
ASK_NOTE = (
    "📝 <b>یادداشت ادمین برای سفارش #{id}</b>\n\n"
    "یادداشت فعلی: {note}\n\n"
    "متن یادداشت را ارسال کنید (حداکثر 1000 کاراکتر). این یادداشت فقط برای ادمین‌ها نمایش داده می‌شود."
)
NOTE_TOO_LONG = "❗️ یادداشت حداکثر 1000 کاراکتر است. کوتاه‌تر ارسال کنید:"
CONFIRM_NOTE = "📝 <b>تأیید یادداشت</b>\n\n🛍 سفارش: #{id}\n\n{note}"
NOTE_SAVED = "✅ یادداشت ذخیره شد."
NOTE_DELETED = "✅ یادداشت حذف شد."
ORDER_NOT_FOUND = "❗️ این سفارش پیدا نشد (ممکن است حذف شده باشد)."

# ---- global search ----
ASK_SEARCH = (
    "🔎 <b>جستجوی سراسری</b>\n\n"
    "یکی از موارد زیر را ارسال کنید:\n"
    "• کد پیگیری فاکتور (<code>TXN-…</code>)\n"
    "• آیدی عددی کاربر یا شماره سفارش (<code>#173</code>)\n"
    "• یوزرنیم تلگرام (<code>@username</code>)\n"
    "• آی‌پی سرور (IPv4 / IPv6)\n"
    "• نام دامنه (<code>example.com</code>)\n"
    "• نام کاربری اکانت VPN یا نام کاربر"
)
SEARCH_RESULTS = "🔎 <b>نتایج جستجو برای</b> «{query}»\n\n{lines}\n\nبرای جستجوی دیگر، عبارت جدید را ارسال کنید."
SEARCH_NONE = "🔎 نتیجه‌ای یافت نشد برای «{query}».\n\nعبارت دیگری ارسال کنید:"
SEARCH_TOO_LONG = "❗️ عبارت جستجو خیلی طولانی است. کوتاه‌تر ارسال کنید:"
RESULT_INVOICE = "🧾 فاکتور {code} · {amount} · {status}"
RESULT_USER = "👤 کاربر {name} · {user_id}"
RESULT_ORDER = "{icon} سفارش #{id} · {title} · {status}"
RESULTS_MORE = "\n<i>… و موارد بیشتر؛ عبارت دقیق‌تری جستجو کنید.</i>"
BTN_RESULT_INVOICE = "🧾 {code}"
BTN_RESULT_USER = "👤 {name}"
BTN_RESULT_ORDER = "#{id} · {kind} · {status}"

# ---- exports ----
EXPORT = "📤 <b>خروجی اکسل (CSV)</b>\n\nکدام اطلاعات را می‌خواهید؟"
EXPORT_PERIOD = "📤 <b>خروجی {dataset}</b>\n\nبازه زمانی را انتخاب کنید:"
EXPORT_PROGRESS = "⏳ در حال آماده‌سازی فایل خروجی…"
EXPORT_CAPTION = (
    "📤 <b>خروجی {dataset}</b>\n"
    "🗓 بازه: {period}\n"
    "🧮 تعداد ردیف: {rows}{part}\n"
    "<i>فایل CSV با Excel باز می‌شود؛ تاریخ‌ها به شمسی و میلادی آمده‌اند.</i>"
)
EXPORT_PART = " (بخش {n} از {total})"
EXPORT_DONE = "✅ <b>خروجی {dataset}</b> آماده شد.\n\n🗓 بازه: {period}\n🧮 تعداد ردیف: {rows}\n📄 تعداد فایل: {files}"
EXPORT_EMPTY = "📭 در این بازه هیچ ردیفی برای خروجی {dataset} وجود ندارد."
EXPORT_TOO_BIG = "⚠️ حجم فایل خروجی از سقف ارسال تلگرام بیشتر است؛ بازه کوتاه‌تری انتخاب کنید."
EXPORT_FAILED = "⚠️ تهیه خروجی ناموفق بود. لطفاً دوباره تلاش کنید."
EXPORT_BUSY = "⏳ یک خروجی دیگر در حال آماده‌سازی است؛ لطفاً صبر کنید."
DATASET_NAMES = {"users": "کاربران", "invoices": "فاکتورها", "orders": "سفارش‌ها", "tx": "تراکنش‌ها"}
PERIOD_NAMES = {"today": "امروز", "7d": "7 روز اخیر", "30d": "30 روز اخیر", "all": "کل اطلاعات"}
YES = "بله"
NO = "خیر"
