"""VPS texts: catalogue, purchase, server panel, request system, health check and the admin section.

Every static button label is a BTN_* constant (the admin can recolor/rename/give it a premium icon).
"""

from __future__ import annotations

SEP = "━━━━━━━━━━━━━━"

# =====================================================================================  buttons (user)
BTN_MY_SERVERS = "سرورهای من 🖥"
BTN_MY_HOSTS = "هاست‌های من 🌐"
BTN_BUY_SERVER = "خرید سرور 🛒"
BTN_BUY_HOST_PLAN = "خرید هاست 🛒"
BTN_PAY_ORDER = "پرداخت و ثبت سفارش ✅"
BTN_OPEN_PANEL = "مشاهده سرور 🖥"
BTN_OPEN_HOST = "مشاهده هاست 🌐"
BTN_MANAGE = "مدیریت سرور / درخواست‌ها ⚙️"
BTN_HEALTH = "بررسی سلامت (Check Host) 🩺"
BTN_HEALTH_AGAIN = "بررسی مجدد 🩺"
BTN_REFRESH = "بروزرسانی 🔄"
BTN_COPY_PASSWORD = "کپی پسورد 🔑"
BTN_COPY_SSH = "کپی دستور SSH 🔗"
BTN_COPY_HOST_URL = "کپی آدرس پنل 🔗"
BTN_COPY_HOST_USER = "کپی یوزرنیم 👤"
BTN_REQ_REBUILD = "ری‌بیلد / نصب مجدد 💿"
BTN_REQ_RESTART = "ریبوت 🔁"
BTN_REQ_SHUTDOWN = "خاموش ⏻"
BTN_REQ_START = "روشن ▶️"
BTN_REQ_SETTINGS = "تغییر تنظیمات 🛠"
BTN_REQ_PROBLEM = "گزارش مشکل 🆘"
BTN_MY_REQUESTS = "درخواست‌های من 📋"
BTN_CANCEL_REQUEST = "لغو درخواست ❌"
BTN_SUBMIT_REQUEST = "ثبت درخواست ✅"
BTN_CONFIRM_REBUILD = "تأیید و ثبت ری‌بیلد ✅"
BTN_VIEW_REQUEST = "مشاهده درخواست 📋"
BTN_PAY_RENEW = "پرداخت و تمدید ✅"

# =====================================================================================  buttons (admin)
BTN_ADM_LOCATIONS = "لوکیشن‌ها 📍"
BTN_ADM_PLANS = "پلن‌ها 📦"
BTN_ADM_PENDING = "سفارش‌های در انتظار 📥"
BTN_ADM_REQUESTS = "درخواست‌ها 🛠"
BTN_ADM_SERVERS = "همه سرورها 🖥"
BTN_ADM_SEARCH = "جستجوی سرور 🔎"
BTN_ADM_OSES = "سیستم‌عامل‌ها 🖥"
BTN_ADM_HOME = "بخش سرور مجازی 🖥"
BTN_ADD_LOCATION = "افزودن لوکیشن ➕"
BTN_ADD_PLAN = "افزودن پلن ➕"
BTN_ADD_PLAN_HERE = "افزودن پلن در این لوکیشن ➕"
BTN_EDIT_NAME = "نام ✏️"
BTN_EDIT_FLAG = "پرچم 🏳️"
BTN_EDIT_DESC = "توضیحات 📝"
BTN_MOVE_UP = "بالا ⬆️"
BTN_MOVE_DOWN = "پایین ⬇️"
BTN_ACTIVATE = "فعال کردن ✅"
BTN_DEACTIVATE = "غیرفعال کردن ⛔️"
BTN_LOCATION_PLANS = "پلن‌های این لوکیشن 📦"
BTN_DELETE = "حذف 🗑"
BTN_DELETE_CONFIRM = "بله، حذف شود 🗑"
BTN_DUPLICATE = "کپی پلن 📑"
BTN_DELIVER = "تحویل سرور 🖥"
BTN_HOST_DELIVER = "تحویل هاست 🌐"
BTN_SERVER_DETAILS = "جزئیات سرور 🔍"
BTN_GEN_PASSWORD = "تولید پسورد 🎲"
BTN_PORT_22 = "پورت 22 🔌"
BTN_USER_ROOT = "root 👤"
BTN_EXTEND = "تمدید دستی ➕"
BTN_SERVER_REQUESTS = "درخواست‌های سرور 📋"
BTN_DELETE_SERVER = "حذف سرور 🗑"
BTN_REFUND_ORDER = "لغو سفارش و بازگشت وجه 💸"
BTN_REFUND_CONFIRM = "بله، لغو و بازگشت وجه 💸"
BTN_REQ_PROGRESS = "در حال انجام ⏳"
BTN_REQ_DONE = "انجام شد ✅"
BTN_REQ_REJECT = "رد ❌"
BTN_REQ_REPLY = "پاسخ به کاربر 💬"
BTN_REQ_PHOTO = "مشاهده تصویر 🖼"
BTN_RF_PENDING = "در انتظار بررسی ⏳"
BTN_RF_PROGRESS = "در حال انجام 🔧"
BTN_RF_DONE = "انجام شده ✅"
BTN_RF_REJECTED = "رد شده ❌"
BTN_FORM_CONFIRM = "ثبت نهایی ✅"
BTN_DAYS_30 = "30 روز ⏳"

# plan form quick choices
BTN_DISK_NVME = "NVMe 💾"
BTN_DISK_SSD = "SSD 💾"
BTN_DISK_HDD = "HDD 💾"
BTN_BW_UNLIMITED = "نامحدود ♾"
BTN_PORT_1G = "1 Gbps 🚀"
BTN_PORT_10G = "10 Gbps 🚀"
BTN_DC_ALL = "همه دیتاسنترها 🗂"
BTN_DCT_PRIVATE = "پرایوت 🔒"
BTN_DCT_SHARED = "اشتراکی 👥"
BTN_DCT_DEDICATED = "دیدیکیتد 🏢"
BTN_VIRT_KVM = "KVM 🧩"
BTN_IPV4_ONE = "1 عدد 🌐"
BTN_STOCK_UNLIMITED = "موجودی نامحدود ♾"
BTN_CLEAR_VALUE = "حذف مقدار 🧹"
# product type + hosting control panels
BTN_PTYPE_VPS = "🖥 سرور مجازی"
BTN_PTYPE_HOST = "🌐 هاست"
BTN_PANEL_CPANEL = "cPanel 🧰"
BTN_PANEL_DA = "DirectAdmin 🧰"
BTN_PANEL_PLESK = "Plesk 🧰"
BTN_PANEL_NONE = "بدون کنترل‌پنل ✋"
BTN_WS_LITESPEED = "LiteSpeed 🚀"
BTN_WS_APACHE = "Apache 🌐"
BTN_WS_NGINX = "Nginx 🌐"
PTYPE_LABELS = {"vps": "🖥 سرور مجازی", "host": "🌐 هاست"}

# plan fields (edit buttons on the plan detail screen)
BTN_PF_LOCATION = "لوکیشن 📍"
BTN_PF_TITLE = "عنوان ✏️"
BTN_PF_CPU = "پردازنده ⚙️"
BTN_PF_RAM = "رم 🧠"
BTN_PF_DISK = "دیسک 💾"
BTN_PF_DISK_TYPE = "نوع دیسک 💽"
BTN_PF_BANDWIDTH = "ترافیک 📶"
BTN_PF_PORT = "پورت شبکه 🚀"
BTN_PF_DC = "دیتاسنتر 🏢"
BTN_PF_DC_TYPE = "نوع دیتاسنتر 🏷"
BTN_PF_VIRT = "مجازی‌سازی 🧩"
BTN_PF_IPV4 = "تعداد IPv4 🌐"
BTN_PF_IPV6 = "IPv6 🌍"
BTN_PF_DAYS = "مدت دوره ⏳"
BTN_PF_PRICE = "قیمت 💰"
BTN_PF_STOCK = "موجودی 📦"
BTN_PF_NOTE = "توضیح لوکیشن 🗺"
BTN_PF_PTYPE = "نوع محصول 🧷"
# host plan fields (edit buttons on the host plan detail screen)
BTN_HF_PANEL = "کنترل‌پنل 🧰"
BTN_HF_WEBSERVER = "وب‌سرور 🌐"
BTN_HF_CPU = "سهم پردازنده ⚙️"
BTN_HF_RAM = "میزان رم 🧠"
BTN_HF_CLOUDFLARE = "نصب کلادفلر ☁️"
BTN_HF_DNS = "DNS اختصاصی 🧭"
BTN_HF_DISK = "فضای دیسک 💾"
BTN_HF_DISK_TYPE = "نوع دیسک 💽"
BTN_HF_BANDWIDTH = "پهنای باند 📶"
BTN_HF_DOMAINS = "تعداد دامنه 🌐"
BTN_HF_SUBDOMAINS = "ساب‌دامین 🔗"
BTN_HF_DATABASES = "دیتابیس 🗄"
BTN_HF_EMAIL = "ایمیل ✉️"
BTN_HF_SSL = "SSL رایگان 🔒"
BTN_HF_BACKUP = "بکاپ خودکار 🧯"

# host account fields (admin host card)
BTN_HS_PANEL_URL = "آدرس پنل 🧰"
BTN_HS_USER = "یوزرنیم 👤"
BTN_HS_PASS = "پسورد 🔑"
BTN_HS_DOMAIN = "دامنه 🌐"
BTN_HS_NOTE = "یادداشت 📝"

# server fields (admin server card)
BTN_SF_IP = "آی‌پی 🌐"
BTN_SF_PORT = "پورت SSH 🔌"
BTN_SF_USER = "یوزرنیم 👤"
BTN_SF_PASS = "پسورد 🔑"
BTN_SF_NOTE = "یادداشت 📝"
BTN_SF_OS = "سیستم‌عامل 🐧"
BTN_ST_ACTIVE = "وضعیت: فعال ✅"
BTN_ST_SUSPEND = "وضعیت: مسدود ⛔️"
BTN_ST_EXPIRED = "وضعیت: منقضی ⌛️"

# =====================================================================================  shared bits
STATUS = {
    "pending": "⏳ در حال آماده‌سازی",
    "active": "✅ فعال",
    "expired": "⌛️ منقضی شده",
    "suspended": "⛔️ مسدود",
    "cancelled": "❌ لغو شده",
    "failed": "⚠️ ناموفق",
}
REQ_STATUS = {
    "pending": "⏳ در انتظار بررسی",
    "in_progress": "🔧 در حال انجام",
    "done": "✅ انجام شد",
    "rejected": "❌ رد شد",
    "cancelled": "🚫 لغو شده",
}
REQ_STATUS_ICON = {"pending": "⏳", "in_progress": "🔧", "done": "✅", "rejected": "❌", "cancelled": "🚫"}
ACTION = {
    "rebuild": "ری‌بیلد (نصب مجدد)",
    "restart": "ریبوت",
    "shutdown": "خاموش کردن",
    "start": "روشن کردن",
    "settings": "تغییر تنظیمات",
    "problem": "گزارش مشکل",
}
ACTION_ICON = {"rebuild": "💿", "restart": "🔁", "shutdown": "⏻", "start": "▶️", "settings": "🛠", "problem": "🆘"}
PERIODS = {30: "ماهانه", 60: "دوماهه", 90: "سه‌ماهه", 180: "شش‌ماهه", 365: "سالانه"}
PERIOD_DAYS = "{days} روزه"
UNLIMITED = "نامحدود"
SOLD_OUT = "ناموجود"
YES = "بله"
NO = "خیر"
EMPTY_VALUE = "—"
LTS = "LTS"

# =====================================================================================  shop
SHOP_HOME = (
    "🖥 <b>خرید سرور مجازی</b>\n\n"
    "🖥 سیستم‌عامل: {versions}\n"
    "🛠 تحویل پس از آماده‌سازی توسط تیم فنی\n\n"
    "📍 لوکیشن مورد نظر را انتخاب کنید 👇"
)
SHOP_EMPTY = (
    "🖥 <b>خرید سرور مجازی</b>\n\n"
    "😔 در حال حاضر سروری برای فروش موجود نیست.\n"
    "لوکیشن‌های جدید به‌زودی اضافه می‌شوند؛ لطفاً کمی بعد دوباره سر بزنید."
)
LOCATION_PLANS = (
    "{flag} <b>{title}</b>\n"
    "{description}\n"
    "📦 {count} پلن{price}\n\n"
    "👇 پلن مورد نظر را انتخاب کنید؛ مشخصات کامل و دیتاسنتر بعد از انتخاب نمایش داده می‌شود."
)
LOCATION_PLANS_FROM = " · از {price}"
HOST_SHOP_HOME = (
    "🌐 <b>خرید هاست</b>\n\n"
    "📦 {count} پلن هاست{price}\n"
    "🛠 تحویل پس از آماده‌سازی توسط تیم فنی\n\n"
    "👇 پلن مورد نظر را انتخاب کنید؛ مشخصات کامل (کنترل‌پنل، فضا، پهنای باند، دیتابیس و ...) بعد از انتخاب نمایش داده می‌شود."
)
HOST_SHOP_EMPTY = (
    "🌐 <b>خرید هاست</b>\n\n"
    "😔 در حال حاضر پلن هاستی برای فروش موجود نیست.\n"
    "پلن‌های جدید به‌زودی اضافه می‌شوند؛ لطفاً کمی بعد دوباره سر بزنید."
)
LOCATION_EMPTY = "{flag} <b>{title}</b>\n\n😔 در حال حاضر پلنی برای این لوکیشن موجود نیست."
PLAN_LINE = "▫️ <b>{title}</b> — {specs}{dc} — {price} / {period}"
PLAN_LINE_SOLD_OUT = "🚫 <s>{title}</s> — {specs} — <i>ناموجود</i>"
PLAN_UNAVAILABLE = "❗️ این پلن دیگر در دسترس نیست."
PLAN_SOLD_OUT_ALERT = "😔 موجودی این پلن به پایان رسیده است. لطفاً پلن دیگری انتخاب کنید."
LOCATION_UNAVAILABLE = "❗️ این لوکیشن دیگر در دسترس نیست."

# plan card lines
CARD_TITLE = "🖥 <b>{title}</b>\n"
CARD_LOCATION = "📍 لوکیشن: {flag} {location}"
CARD_DC = "🏢 دیتاسنتر: {dc}"
CARD_CPU = "⚙️ پردازنده: {cpu} هسته (vCPU)"
CARD_RAM = "🧠 رم: {ram} گیگابایت"
CARD_DISK = "💾 دیسک: {disk} گیگابایت {disk_type}"
CARD_BANDWIDTH = "📶 ترافیک: {bandwidth}"
CARD_PORT = "🚀 پورت شبکه: {port}"
CARD_IP = "🌐 آی‌پی: {ipv4} عدد IPv4{ipv6}"
CARD_IPV6 = " + IPv6"
CARD_VIRT = "🧩 مجازی‌سازی: {virt}"
CARD_OS = "🖥 سیستم‌عامل: {versions}"
# web hosting card lines
CARD_HOST_PANEL = "🧰 کنترل‌پنل: {panel}"
CARD_HOST_WEBSERVER = "🌐 وب‌سرور: {webserver}"
CARD_HOST_CPU = "⚙️ سهم پردازنده: {cpu}"
CARD_HOST_RAM = "🧠 رم: {ram}"
CARD_HOST_CLOUDFLARE = "☁️ کلادفلر: نصب‌شده"
CARD_HOST_DNS = "🧭 DNS اختصاصی رایگان: دارد"
CARD_HOST_DISK = "💾 فضای میزبانی: {disk} گیگابایت {disk_type}"
CARD_HOST_BANDWIDTH = "📶 پهنای باند ماهانه: {bandwidth}"
CARD_HOST_DOMAINS = "🌐 دامنه (Addon): {domains}"
CARD_HOST_SUBDOMAINS = "🔗 ساب‌دامین: {subdomains}"
CARD_HOST_DATABASES = "🗄 دیتابیس: {databases}"
CARD_HOST_EMAIL = "✉️ اکانت ایمیل: {email}"
CARD_HOST_SSL = "🔒 گواهی SSL رایگان: {ssl}"
CARD_HOST_BACKUP = "🧯 بکاپ‌گیری خودکار: بله"
CARD_PERIOD = "⏳ دوره: {days} روز ({period})"
CARD_PRICE = "💰 قیمت: <b>{price}</b>"
CARD_PRICE_OLD = "💰 قیمت: <s>{price}</s>"
CARD_DISCOUNT = "🏷 تخفیف ({code}): {amount}"
CARD_FINAL = "💳 مبلغ نهایی: <b>{price}</b>"
CARD_STOCK = "📦 موجودی: {stock} عدد"
CARD_DELIVERY = "🛠 تحویل پس از آماده‌سازی توسط تیم فنی"
CARD_NOTE = "🗺 {note}"
CARD_DESCRIPTION = "\n📝 {description}"

CHOOSE_OS = (
    "🖥 <b>انتخاب سیستم‌عامل</b>\n\n"
    "🧾 پلن: <b>{plan}</b> · {flag} {location}\n\n"
    "سیستم‌عاملی که می‌خواهید روی سرور نصب شود را انتخاب کنید:\n"
    "<i>💡 اگر مطمئن نیستید، <b>{recommended}</b> پیشنهاد ما است.</i>\n\n"
    "🔎 با انتخاب هر گزینه می‌توانید جزئیات کامل آن را ببینید."
)
OS_BUTTON = "{label} 🐧"
OS_BUTTON_LTS = "{label} 🐧"
OS_BUTTON_WINDOWS = "{label} 🪟"
OS_BUTTON_DEBIAN = "{label} 🌀"
OS_BUTTON_CURRENT = "{label} (فعلی) ✅"
OS_DETAILS = (
    "🖥 <b>{label}</b>\n\n"
    "{description}\n\n"
    "{family_note}"
)
OS_DETAILS_UBUNTU = "🐧 خانواده: Ubuntu Linux · دسترسی از طریق SSH"
OS_DETAILS_WINDOWS = "🪟 خانواده: Windows Server · دسترسی از طریق Remote Desktop (RDP)"
OS_DETAILS_DEBIAN = "🌀 خانواده: Debian GNU/Linux · دسترسی از طریق SSH"
OS_DETAILS_UNKNOWN = "🖥 سیستم‌عامل انتخابی"
OS_DETAILS_NO_DESCRIPTION = "<i>برای این سیستم‌عامل توضیحی ثبت نشده است.</i>"
BTN_OS_CONFIRM = "✅ انتخاب و ادامه"
BTN_OS_BACK = "⬅️ انتخاب سیستم‌عامل دیگر"
BAD_OS = "❗️ این سیستم‌عامل در دسترس نیست."
CONFIRM_ORDER = (
    "🧾 <b>تأیید نهایی سفارش</b>\n\n"
    "🖥 پلن: <b>{plan}</b>\n"
    "📍 لوکیشن: {flag} {location}\n"
    "⚙️ {specs}\n"
    "🏢 دیتاسنتر: {dc}\n"
    "🖥 سیستم‌عامل: {os}\n"
    "⏳ مدت: {days} روز ({period})\n"
    f"{SEP}\n"
    "{price_lines}\n"
    "👛 موجودی کیف پول: {balance}\n\n"
    "پس از پرداخت، سفارش برای تیم فنی ارسال می‌شود و اطلاعات ورود سرور در همین ربات برایتان ارسال خواهد شد."
)
CONFIRM_HOST_ORDER = (
    "🧾 <b>تأیید نهایی سفارش هاست</b>\n\n"
    "🌐 پلن: <b>{plan}</b>\n"
    "📍 لوکیشن: {flag} {location}\n"
    "⚙️ {specs}\n"
    "⏳ مدت: {days} روز ({period})\n"
    f"{SEP}\n"
    "{price_lines}\n"
    "👛 موجودی کیف پول: {balance}\n\n"
    "پس از پرداخت، سفارش برای تیم فنی ارسال می‌شود و اطلاعات دسترسی به کنترل‌پنل در همین ربات برایتان ارسال خواهد شد."
)
PRICE_LINE = "💰 مبلغ: {price}"
PRICE_DISCOUNT_LINE = "🏷 تخفیف ({code}): {amount}"
PRICE_FINAL_LINE = "💳 مبلغ قابل پرداخت: <b>{price}</b>"
ORDER_DONE = (
    "✅ <b>سفارش #{id} با موفقیت ثبت شد</b>\n\n"
    "🖥 پلن: {plan} · {flag} {location}\n"
    "🖥 سیستم‌عامل: {os}\n"
    "💳 مبلغ پرداختی: {price}\n"
    "🧾 کد پیگیری: <code>{code}</code>\n\n"
    "⏳ سرور شما در حال آماده‌سازی توسط تیم فنی است. به‌محض آماده شدن، اطلاعات ورود "
    "(آی‌پی، یوزر و پسورد) در همین ربات برایتان ارسال می‌شود."
)
HOST_ORDER_DONE = (
    "✅ <b>سفارش #{id} با موفقیت ثبت شد</b>\n\n"
    "🌐 پلن: {plan} · {flag} {location}\n"
    "💳 مبلغ پرداختی: {price}\n"
    "🧾 کد پیگیری: <code>{code}</code>\n\n"
    "⏳ هاست شما در حال آماده‌سازی توسط تیم فنی است. به‌محض آماده شدن، اطلاعات دسترسی "
    "به کنترل‌پنل (آدرس، یوزر و پسورد) در همین ربات برایتان ارسال می‌شود."
)
ORDER_BUSY = "⏳ سفارش شما در حال پردازش است…"
ORDER_STALE = "❗️ این صفحه منقضی شده است؛ لطفاً دوباره سفارش را بررسی و تأیید کنید."
REFERRAL_REWARD = "🎉 پورسانت <b>{amount}</b> از خرید زیرمجموعه‌ی شما به کیف پول‌تان اضافه شد."

ADMIN_NEW_ORDER = (
    "🛒 <b>سفارش جدید سرور مجازی</b>\n\n"
    "🆔 سفارش: <b>#{id}</b>\n"
    "👤 کاربر: {user} · <code>{user_id}</code>\n"
    "📍 لوکیشن: {flag} {location}\n"
    "📦 پلن: {plan}\n"
    "⚙️ {specs}\n"
    "🏢 دیتاسنتر: {dc}\n"
    "🖥 سیستم‌عامل: {os}\n"
    "⏳ مدت: {days} روز\n"
    "💰 مبلغ پرداختی: {price}{discount}\n"
    "🧾 کد پیگیری: <code>{code}</code>\n\n"
    "برای ارسال اطلاعات ورود به کاربر، روی «تحویل سرور» بزنید 👇"
    "\n🕘 زمان: {time}"
)
ADMIN_NEW_HOST_ORDER = (
    "🛒 <b>سفارش جدید هاست</b>\n\n"
    "🆔 سفارش: <b>#{id}</b>\n"
    "👤 کاربر: {user} · <code>{user_id}</code>\n"
    "📍 لوکیشن: {flag} {location}\n"
    "📦 پلن: {plan}\n"
    "⚙️ {specs}\n"
    "⏳ مدت: {days} روز\n"
    "💰 مبلغ پرداختی: {price}{discount}\n"
    "🧾 کد پیگیری: <code>{code}</code>\n\n"
    "برای ارسال اطلاعات دسترسی به کاربر، روی «تحویل هاست» بزنید 👇"
    "\n🕘 زمان: {time}"
)
ADMIN_ORDER_DISCOUNT = " (کد تخفیف: {code})"

# =====================================================================================  discount
DISCOUNT_PROMPT_ERROR = "{error}\n\n{prompt}"

# =====================================================================================  my servers
MY_SERVERS = "🖥 <b>سرورهای من</b>\n\nبرای مدیریت هر سرور روی آن بزنید:"
MY_SERVERS_EMPTY = "🖥 <b>سرورهای من</b>\n\n📂 شما هنوز سرور مجازی ندارید.\nهمین حالا اولین سرور خود را تهیه کنید 👇"
MY_HOSTS = "🌐 <b>هاست‌های من</b>\n\nبرای مدیریت هر هاست روی آن بزنید:"
MY_HOSTS_EMPTY = "🌐 <b>هاست‌های من</b>\n\n📂 شما هنوز هاستی ندارید.\nهمین حالا اولین هاست خود را تهیه کنید 👇"
SERVER_BUTTON = "{icon} #{id} · {name} 🖥"
HOST_BUTTON = "{icon} #{id} · {name} 🌐"

# =====================================================================================  server panel
PANEL_HEADER = "🖥 <b>سرور #{id}</b> · {flag} {location}"
PANEL_HOST_HEADER = "🌐 <b>هاست #{id}</b> · {flag} {location}"
PANEL_SPECS = "⚙️ {specs}"
PANEL_STATUS = "📌 وضعیت: {status}"
PANEL_REMAINING = "⏳ {days} روز مانده · انقضا {date}"
PANEL_EXPIRED_AT = "⌛️ منقضی شده در {date}"
PANEL_RENEW_PRICE = "💰 تمدید: {price} / {period}"
PANEL_LOGIN_TITLE = "🔐 <b>اطلاعات ورود</b> (لمس = کپی)"
PANEL_HOST_LOGIN_TITLE = "🔐 <b>اطلاعات دسترسی به کنترل‌پنل</b> (لمس = کپی)"
PANEL_HOST_URL = "🔗 آدرس کنترل‌پنل: <code>{url}</code>"
PANEL_HOST_DOMAIN = "🌐 دامنه اصلی: <code>{domain}</code>"
PANEL_IP = "🌐 آی‌پی: <code>{ip}</code>"
PANEL_USER_PASS = "👤 یوزر: <code>{user}</code> · 🔑 پسورد: <code>{password}</code>"
PANEL_PORT = "🔌 پورت SSH: <code>{port}</code>"
PANEL_SSH = "🔗 <code>{ssh}</code>"
PANEL_OS = "🖥 سیستم‌عامل: {os}"
PANEL_NOTE = "📝 یادداشت: {note}"
PANEL_OPEN_REQUEST = "📌 درخواست باز: {action} ({status})"
PANEL_PREPARING = (
    "⏳ <b>در حال آماده‌سازی</b>\n"
    "سفارش شما توسط تیم فنی در حال آماده‌سازی است. به‌محض آماده شدن، اطلاعات ورود "
    "در همین صفحه نمایش داده می‌شود و پیام آن نیز برایتان ارسال خواهد شد."
)
PANEL_EXPIRED_HINT = "⚠️ سرور منقضی شده است؛ برای جلوگیری از حذف اطلاعات، هرچه زودتر آن را تمدید کنید."
PANEL_SUSPENDED_HINT = "⛔️ این سرور مسدود شده است. برای پیگیری با پشتیبانی در تماس باشید."
PANEL_CANCELLED_HINT = "❌ این سفارش لغو شده و مبلغ آن به کیف پول شما بازگشته است."
PANEL_UPDATED = "✅ اطلاعات سرور بروز است."
SSH_COMMAND = "ssh {user}@{ip} -p {port}"
SSH_COMMAND_V6 = "ssh {user}@{ip} -p {port}"
SERVER_NOT_FOUND = "❗️ این سرور پیدا نشد یا متعلق به شما نیست."
SERVER_NOT_READY = "⏳ سرور هنوز تحویل داده نشده است."
SERVER_NOT_ACTIVE = "❗️ این امکان فقط برای سرورهای فعال در دسترس است."

DELIVERED = (
    "🎉 <b>سرور شما آماده است!</b>\n\n"
    "🖥 سرور #{id} · {flag} {location}\n"
    "⚙️ {specs}\n"
    f"{SEP}\n"
    "🔐 <b>اطلاعات ورود</b> (برای کپی، لمس کنید)\n"
    "🌐 آی‌پی: <code>{ip}</code>\n"
    "🔌 پورت SSH: <code>{port}</code>\n"
    "👤 یوزر: <code>{user}</code>\n"
    "🔑 پسورد: <code>{password}</code>\n"
    "🔗 <code>{ssh}</code>\n"
    "🖥 سیستم‌عامل: {os}\n"
    f"{SEP}\n"
    "📅 انقضا: {date} ({days} روز)\n"
    "{note}"
    "\n🔒 برای امنیت بیشتر، پس از اولین ورود پسورد را تغییر دهید. "
    "در صورت تغییر، پسورد جدید را نزد خود نگه دارید؛ ربات از آن مطلع نمی‌شود."
)
HOST_DELIVERED = (
    "🎉 <b>هاست شما آماده است!</b>\n\n"
    "🌐 هاست #{id} · {flag} {location}\n"
    "⚙️ {specs}\n"
    f"{SEP}\n"
    "🔐 <b>اطلاعات دسترسی به کنترل‌پنل</b> (برای کپی، لمس کنید)\n"
    "🔗 آدرس: <code>{url}</code>\n"
    "👤 یوزر: <code>{user}</code>\n"
    "🔑 پسورد: <code>{password}</code>\n"
    "🌐 دامنه اصلی: <code>{domain}</code>\n"
    f"{SEP}\n"
    "📅 انقضا: {date} ({days} روز)\n"
    "{note}"
)
DELIVERED_NOTE = "📝 توضیحات: {note}\n"
LOGIN_UPDATED = (
    "🔐 <b>اطلاعات ورود سرور #{id} بروزرسانی شد</b>\n\n"
    "🌐 آی‌پی: <code>{ip}</code>\n"
    "🔌 پورت SSH: <code>{port}</code>\n"
    "👤 یوزر: <code>{user}</code>\n"
    "🔑 پسورد: <code>{password}</code>\n"
    "🔗 <code>{ssh}</code>"
)
HOST_LOGIN_UPDATED = (
    "🔐 <b>اطلاعات دسترسی هاست #{id} بروزرسانی شد</b>\n\n"
    "🔗 آدرس کنترل‌پنل: <code>{url}</code>\n"
    "👤 یوزر: <code>{user}</code>\n"
    "🔑 پسورد: <code>{password}</code>\n"
    "🌐 دامنه اصلی: <code>{domain}</code>"
)

# =====================================================================================  renewal
RENEW = (
    "⏳ <b>تمدید سرور #{id}</b>\n\n"
    "🖥 پلن: {plan} · {flag} {location}\n"
    "🌐 آی‌پی: <code>{ip}</code>\n"
    "📅 انقضای فعلی: {current}\n"
    "➕ مدت تمدید: {days} روز ({period})\n"
    "📅 انقضای جدید: <b>{new}</b>\n"
    f"{SEP}\n"
    "{price_lines}\n"
    "👛 موجودی کیف پول: {balance}"
)
HOST_RENEW = (
    "⏳ <b>تمدید هاست #{id}</b>\n\n"
    "🌐 پلن: {plan} · {flag} {location}\n"
    "🔗 دامنه: <code>{domain}</code>\n"
    "📅 انقضای فعلی: {current}\n"
    "➕ مدت تمدید: {days} روز ({period})\n"
    "📅 انقضای جدید: <b>{new}</b>\n"
    f"{SEP}\n"
    "{price_lines}\n"
    "👛 موجودی کیف پول: {balance}"
)
RENEW_DONE = (
    "✅ <b>سرور #{id} با موفقیت تمدید شد</b>\n\n"
    "📅 انقضای جدید: <b>{date}</b> ({days} روز مانده)\n"
    "💳 مبلغ پرداختی: {price}\n"
    "🧾 کد پیگیری: <code>{code}</code>"
)
HOST_RENEW_DONE = (
    "✅ <b>هاست #{id} با موفقیت تمدید شد</b>\n\n"
    "📅 انقضای جدید: <b>{date}</b> ({days} روز مانده)\n"
    "💳 مبلغ پرداختی: {price}\n"
    "🧾 کد پیگیری: <code>{code}</code>"
)
RENEW_DONE_REACTIVATE = "\n\n⏳ سرور شما منقضی شده بود؛ تیم فنی به‌زودی آن را دوباره فعال می‌کند."
HOST_RENEW_DONE_REACTIVATE = "\n\n⏳ هاست شما منقضی شده بود؛ تیم فنی به‌زودی آن را دوباره فعال می‌کند."
RENEW_NOT_ALLOWED = {
    "pending": "⏳ سرور هنوز تحویل داده نشده و قابل تمدید نیست.",
    "suspended": "⛔️ این سرور مسدود است؛ برای تمدید با پشتیبانی در تماس باشید.",
    "cancelled": "❌ این سفارش لغو شده است.",
}
ADMIN_RENEWED = (
    "🔄 <b>تمدید سرور مجازی</b>\n\n"
    "🖥 سرور #{id} · {flag} {location}\n"
    "🌐 آی‌پی: <code>{ip}</code>\n"
    "👤 کاربر: {user} · <code>{user_id}</code>\n"
    "💰 مبلغ: {price}\n"
    "📅 انقضای جدید: {date}"
    "\n🕘 زمان: {time}"
)
ADMIN_HOST_RENEWED = (
    "🔄 <b>تمدید هاست</b>\n\n"
    "🌐 هاست #{id} · {flag} {location}\n"
    "🔗 دامنه: <code>{domain}</code>\n"
    "👤 کاربر: {user} · <code>{user_id}</code>\n"
    "💰 مبلغ: {price}\n"
    "📅 انقضای جدید: {date}"
    "\n🕘 زمان: {time}"
)
ADMIN_RENEWED_REACTIVATE = "\n\n⚠️ <b>این سرور منقضی شده بود؛ لطفاً آن را دوباره روشن/فعال کنید.</b>"
ADMIN_HOST_RENEWED_REACTIVATE = "\n\n⚠️ <b>این هاست منقضی شده بود؛ لطفاً آن را دوباره فعال کنید.</b>"

# =====================================================================================  requests (user)
MANAGE = (
    "⚙️ <b>مدیریت سرور #{id}</b>\n"
    "🌐 <code>{ip}</code> · 🖥 {os}\n\n"
    "این سرور توسط تیم فنی مدیریت می‌شود. درخواست خود را انتخاب کنید تا مستقیماً برای تیم فنی ثبت شود؛ "
    "نتیجه‌ی هر مرحله برایتان ارسال می‌شود و از «درخواست‌های من» قابل پیگیری است.\n\n"
    "💿 <b>ری‌بیلد / تغییر سیستم‌عامل:</b> نصب مجدد سیستم‌عامل (تمام اطلاعات پاک می‌شود)\n"
    "🔁 <b>ریبوت:</b> راه‌اندازی مجدد سرور\n"
    "⏻ <b>خاموش</b> / ▶️ <b>روشن:</b> تغییر وضعیت روشن بودن سرور\n"
    "🛠 <b>تغییر تنظیمات:</b> مثل hostname، rDNS یا فایروال\n"
    "🆘 <b>گزارش مشکل:</b> هر مشکل دیگر، همراه با تصویر"
    "{open}"
)
HOST_MANAGE = (
    "⚙️ <b>مدیریت هاست #{id}</b>\n"
    "🌐 <code>{domain}</code> · 🔗 <code>{url}</code>\n\n"
    "درخواست خود را انتخاب کنید تا مستقیماً برای تیم فنی ثبت شود؛ "
    "نتیجه‌ی هر مرحله برایتان ارسال می‌شود و از «درخواست‌های من» قابل پیگیری است.\n\n"
    "🛠 <b>تغییر تنظیمات:</b> مثل اتصال دامنه، تغییر نسخه PHP یا تنظیمات پنل\n"
    "🆘 <b>گزارش مشکل:</b> هر مشکل دیگر، همراه با تصویر"
    "{open}"
)
HOST_HEALTH_UNSUPPORTED = "ℹ️ بررسی سلامت پورت SSH فقط برای سرورهای مجازی است."
HOST_REBUILD_UNSUPPORTED = "ℹ️ این عملیات فقط برای سرورهای مجازی در دسترس است."
MANAGE_OPEN = "\n\n📌 <b>درخواست باز:</b> #{rid} · {action} · {status}\nتا تکمیل این درخواست، امکان ثبت درخواست جدید وجود ندارد."
OPEN_EXISTS = (
    "📌 <b>یک درخواست باز دارید</b>\n\n"
    "برای هر سرور فقط یک درخواست باز می‌تواند وجود داشته باشد. پس از تکمیل درخواست زیر، "
    "می‌توانید درخواست جدید ثبت کنید.\n\n"
    "{request}"
)
REBUILD_CHOOSE_OS = (
    "💿 <b>تغییر سیستم‌عامل سرور #{id}</b>\n\n"
    "سیستم‌عامل جدیدی که می‌خواهید روی سرور نصب شود را انتخاب کنید:\n"
    "🖥 سیستم‌عامل فعلی: <b>{os}</b>\n\n"
    "<i>💡 با زدن هر دکمه، جزئیات کامل آن سیستم‌عامل نمایش داده می‌شود.</i>"
)
REBUILD_CONFIRM = (
    "⚠️ <b>هشدار: تغییر سیستم‌عامل سرور #{id}</b>\n\n"
    "🖥 سیستم‌عامل جدید: <b>{os}</b>\n\n"
    "❗️ با تغییر سیستم‌عامل / ری‌بیلد، <b>تمام اطلاعات سرور پاک می‌شود</b> و سیستم‌عامل از نو نصب خواهد شد. "
    "این کار قابل بازگشت نیست؛ قبل از تأیید از اطلاعات مهم خود نسخه‌ی پشتیبان تهیه کنید.\n\n"
    "پس از انجام، اطلاعات ورود جدید سرور برایتان ارسال می‌شود."
)
POWER_CONFIRM = {
    "restart": (
        "🔁 <b>ریبوت سرور #{id}</b>\n\n"
        "سرور برای چند دقیقه در دسترس نخواهد بود و سپس دوباره بالا می‌آید.\n"
        "آیا درخواست ریبوت ثبت شود؟"
    ),
    "shutdown": (
        "⏻ <b>خاموش کردن سرور #{id}</b>\n\n"
        "پس از خاموش شدن، سرور تا زمانی که درخواست «روشن» ثبت نکنید در دسترس نخواهد بود.\n"
        "⚠️ خاموش بودن سرور، زمان اشتراک را متوقف نمی‌کند.\n\n"
        "آیا درخواست خاموش کردن ثبت شود؟"
    ),
    "start": "▶️ <b>روشن کردن سرور #{id}</b>\n\nآیا درخواست روشن کردن سرور ثبت شود؟",
}
ASK_DETAILS = {
    "settings": (
        "🛠 <b>تغییر تنظیمات سرور #{id}</b>\n\n"
        "تغییر مورد نظر را دقیق و کامل بنویسید؛ مثلاً تغییر hostname، تنظیم rDNS، باز کردن پورت یا تغییرات شبکه.\n\n"
        "✍️ متن درخواست را ارسال کنید (حداقل {min} کاراکتر):"
    ),
    "problem": (
        "🆘 <b>گزارش مشکل سرور #{id}</b>\n\n"
        "مشکل را با جزئیات توضیح دهید: از چه زمانی شروع شده، چه پیغامی می‌بینید و چه کارهایی انجام داده‌اید.\n\n"
        "✍️ توضیحات را ارسال کنید (حداقل {min} کاراکتر):"
    ),
}
DETAILS_TOO_SHORT = "❗️ توضیحات خیلی کوتاه است؛ لطفاً حداقل {min} کاراکتر بنویسید."
DETAILS_TOO_LONG = "❗️ توضیحات خیلی طولانی است؛ حداکثر {max} کاراکتر مجاز است."
ASK_PHOTO = (
    "📷 <b>تصویر (اختیاری)</b>\n\n"
    "اگر اسکرین‌شاتی از مشکل یا پیغام خطا دارید ارسال کنید؛ در غیر این صورت «رد کردن» را بزنید."
)
PHOTO_EXPECTED = "❗️ لطفاً یک تصویر ارسال کنید یا دکمه‌ی «رد کردن» را بزنید."
REQUEST_SUMMARY = (
    "📋 <b>بررسی و ارسال درخواست</b>\n\n"
    "🖥 سرور: #{id}\n"
    "📌 نوع درخواست: {icon} {action}\n"
    "📝 توضیحات:\n{details}\n"
    "📷 تصویر: {photo}\n\n"
    "در صورت صحیح بودن، درخواست را ثبت کنید."
)
PHOTO_ATTACHED = "پیوست شد ✅"
PHOTO_NONE = "ندارد"
REQUEST_CREATED = (
    "✅ <b>درخواست #{rid} ثبت شد</b>\n\n"
    "🖥 سرور: #{id}\n"
    "📌 نوع درخواست: {icon} {action}\n"
    "{extra}"
    "📍 وضعیت: ⏳ در انتظار بررسی\n\n"
    "درخواست شما برای تیم فنی ارسال شد. نتیجه‌ی هر مرحله در همین ربات به شما اطلاع داده می‌شود."
)
REQUEST_CREATED_OS = "🖥 سیستم‌عامل: {os}\n"
FORM_EXPIRED = "❗️ مهلت این فرم تمام شده است؛ لطفاً دوباره از منوی مدیریت سرور اقدام کنید."
MY_REQUESTS = "📋 <b>درخواست‌های سرور #{id}</b>\n\n{lines}\n\nبرای مشاهده‌ی جزئیات، روی درخواست بزنید 👇"
MY_REQUESTS_EMPTY = "📋 <b>درخواست‌های سرور #{id}</b>\n\nهنوز درخواستی برای این سرور ثبت نکرده‌اید."
REQUEST_LINE = "{icon} #{rid} · {action} · {date}"
REQUEST_BUTTON = "{icon} #{rid} · {action}"
REQUEST_DETAIL = (
    "📋 <b>درخواست #{rid}</b>\n\n"
    "🖥 سرور: #{id}\n"
    "📌 نوع: {icon} {action}\n"
    "{os}"
    "📍 وضعیت: {status}\n"
    "📅 ثبت: {created}\n"
    "{handled}"
    "{details}"
    "{reply}"
)
REQUEST_DETAIL_OS = "🖥 سیستم‌عامل: {os}\n"
REQUEST_DETAIL_HANDLED = "🕒 آخرین بروزرسانی: {date}\n"
REQUEST_DETAIL_DETAILS = "\n📝 <b>توضیحات شما:</b>\n{details}\n"
REQUEST_DETAIL_PHOTO = "📷 تصویر پیوست شده است.\n"
REQUEST_DETAIL_REPLY = "\n💬 <b>پاسخ تیم فنی:</b>\n{reply}"
REQUEST_NOT_FOUND = "❗️ درخواست پیدا نشد."
REQUEST_CANCELLED = "✅ درخواست #{rid} لغو شد."
REQUEST_CANNOT_CANCEL = "❗️ این درخواست در حال انجام یا بسته شده است و دیگر قابل لغو نیست."

ADMIN_NEW_REQUEST = (
    "🛠 <b>درخواست جدید سرور مجازی</b>\n\n"
    "🆔 درخواست: <b>#{rid}</b>\n"
    "📌 نوع: {icon} <b>{action}</b>\n"
    "{os}"
    "🖥 سرور: #{id} · {flag} {location}\n"
    "🌐 آی‌پی: <code>{ip}</code> · پورت {port}\n"
    "👤 کاربر: {user} · <code>{user_id}</code>\n"
    "{details}"
)
ADMIN_NEW_REQUEST_HOST = (
    "🛠 <b>درخواست جدید هاست</b>\n\n"
    "🆔 درخواست: <b>#{rid}</b>\n"
    "📌 نوع: {icon} <b>{action}</b>\n"
    "🌐 هاست: #{id} · {flag} {location}\n"
    "🔗 دامنه: <code>{domain}</code>\n"
    "🧰 کنترل‌پنل: <code>{url}</code>\n"
    "👤 کاربر: {user} · <code>{user_id}</code>\n"
    "{details}"
)
ADMIN_REQUEST_OS = "🖥 سیستم‌عامل درخواستی: {os} (فعلی: {current})\n"
ADMIN_REQUEST_DETAILS = "\n📝 توضیحات کاربر:\n{details}"
ADMIN_REQUEST_CANCELLED = "🚫 کاربر درخواست <b>#{rid}</b> ({action}) سرور #{id} را لغو کرد."

USER_REQ_IN_PROGRESS = (
    "🔧 <b>درخواست #{rid} در حال انجام است</b>\n\n"
    "📌 {icon} {action} · سرور #{id}\n"
    "تیم فنی رسیدگی به درخواست شما را آغاز کرد. پس از اتمام به شما اطلاع داده می‌شود."
)
USER_REQ_DONE = "✅ <b>درخواست #{rid} انجام شد</b>\n\n📌 {icon} {action} · سرور #{id}{note}"
USER_REQ_DONE_REBUILD = (
    "✅ <b>ری‌بیلد سرور #{id} انجام شد</b> (درخواست #{rid})\n\n"
    "🖥 سیستم‌عامل جدید: {os}\n"
    "🔐 <b>اطلاعات ورود جدید</b> (لمس = کپی)\n"
    "🌐 آی‌پی: <code>{ip}</code>\n"
    "👤 یوزر: <code>{user}</code>\n"
    "🔑 پسورد جدید: <code>{password}</code>\n"
    "🔗 <code>{ssh}</code>{note}"
)
USER_REQ_REJECTED = "❌ <b>درخواست #{rid} رد شد</b>\n\n📌 {icon} {action} · سرور #{id}{note}"
USER_REQ_REPLY = "💬 <b>پاسخ تیم فنی به درخواست #{rid}</b>\n\n📌 {icon} {action} · سرور #{id}\n\n{text}"
USER_NOTE = "\n\n💬 توضیحات تیم فنی:\n{note}"
USER_REASON = "\n\n📝 دلیل: {note}"

# =====================================================================================  health check
HEALTH_RUNNING = (
    "🩺 <b>بررسی سلامت سرور #{id}</b>\n\n"
    "⏳ در حال تست اتصال از سرور ربات و چند نقطه در ایران و جهان…\n"
    "این کار چند ثانیه طول می‌کشد."
)
HEALTH_RATE_LIMIT = "⏳ هر سرور هر ۶۰ ثانیه یک بار قابل بررسی است؛ لطفاً {seconds} ثانیه دیگر دوباره امتحان کنید."
HEALTH_REPORT = (
    "🩺 <b>گزارش سلامت سرور #{id}</b>\n"
    "🌐 <code>{target}</code>\n\n"
    "📡 <b>اتصال مستقیم از سرور ربات:</b>\n{direct}\n\n"
    "🌍 <b>تست از نقاط مختلف</b> (check-host.net):\n{nodes}\n"
    f"{SEP}\n"
    "{verdict}\n\n"
    "🕒 زمان بررسی: {date}"
)
HEALTH_DIRECT_OK = "✅ برقرار ({ms} ms)"
HEALTH_DIRECT_FAIL = "❌ {error}"
HEALTH_NODE_OK = "{flag} {place}: ✅ {ms} ms"
HEALTH_NODE_FAIL = "{flag} {place}: ❌ {error}"
HEALTH_NODE_UNKNOWN = "{flag} {place}: ⚪️ بدون پاسخ"
HEALTH_NODES_UNAVAILABLE = "⚠️ سرویس check-host.net در حال حاضر پاسخ نمی‌دهد؛ فقط نتیجه‌ی اتصال مستقیم نمایش داده شده است."
HEALTH_NODES_EMPTY = "⚪️ هیچ نقطه‌ای نتیجه‌ای گزارش نکرد."
HEALTH_ERRORS = {
    "timeout": "پاسخی دریافت نشد (مهلت اتصال تمام شد)",
    "refused": "اتصال رد شد (پورت بسته است)",
    "unreachable": "در دسترس نیست",
    "failed": "ناموفق",
}
HEALTH_VERDICT = {
    "iran_ok": "🟢 <b>نتیجه: در دسترس از ایران</b>\nسرور روشن است و از داخل ایران به آن دسترسی وجود دارد.",
    "filtered": (
        "🟠 <b>نتیجه: احتمال فیلتر شدن در ایران</b>\n"
        "سرور روشن است اما از نقاط ایران در دسترس نیست. اگر مشکل ادامه داشت، از «گزارش مشکل» به تیم فنی اطلاع دهید."
    ),
    "up_no_iran": (
        "🟢 <b>نتیجه: سرور روشن و در دسترس است</b>\n"
        "نتیجه‌ی تست از نقاط ایران در دسترس نبود."
    ),
    "down": (
        "🔴 <b>نتیجه: سرور خاموش یا در دسترس نیست</b>\n"
        "اگر سرور را خاموش نکرده‌اید، از «گزارش مشکل» به تیم فنی اطلاع دهید."
    ),
}
COUNTRIES = {
    "ir": "ایران",
    "de": "آلمان",
    "nl": "هلند",
    "fi": "فنلاند",
    "fr": "فرانسه",
    "gb": "انگلستان",
    "us": "آمریکا",
    "ca": "کانادا",
    "tr": "ترکیه",
    "ru": "روسیه",
    "ae": "امارات",
    "ua": "اوکراین",
    "pl": "لهستان",
    "se": "سوئد",
    "ch": "سوئیس",
    "at": "اتریش",
    "it": "ایتالیا",
    "es": "اسپانیا",
    "pt": "پرتغال",
    "cz": "چک",
    "bg": "بلغارستان",
    "ro": "رومانی",
    "rs": "صربستان",
    "hu": "مجارستان",
    "lt": "لیتوانی",
    "lv": "لتونی",
    "md": "مولداوی",
    "kz": "قزاقستان",
    "am": "ارمنستان",
    "ge": "گرجستان",
    "hk": "هنگ‌کنگ",
    "sg": "سنگاپور",
    "jp": "ژاپن",
    "in": "هند",
    "br": "برزیل",
}
CITIES = {
    "tehran": "تهران",
    "shiraz": "شیراز",
    "isfahan": "اصفهان",
    "esfahan": "اصفهان",
    "karaj": "کرج",
    "mashhad": "مشهد",
    "tabriz": "تبریز",
    "qom": "قم",
    "frankfurt": "فرانکفورت",
    "nuremberg": "نورنبرگ",
    "amsterdam": "آمستردام",
    "helsinki": "هلسینکی",
    "paris": "پاریس",
    "london": "لندن",
    "istanbul": "استانبول",
    "moscow": "مسکو",
    "dubai": "دبی",
}

# =====================================================================================  admin: home
ADMIN_HOME = (
    "🖥 <b>مدیریت سرور مجازی</b>\n\n"
    "📍 لوکیشن‌ها: <b>{locations}</b> ({locations_active} فعال)\n"
    "📦 پلن‌ها: <b>{plans}</b> ({plans_active} فعال)\n"
    "🖥 سرورهای فعال: <b>{active}</b>\n"
    "📥 سفارش‌های در انتظار تحویل: <b>{pending}</b>\n"
    "🛠 درخواست‌های باز: <b>{requests}</b>\n"
    "⌛️ سرورهای منقضی: <b>{expired}</b>"
)
COUNT_LABEL = "{label} ({count}) {emoji}"

# locations
ADMIN_LOCATIONS = "📍 <b>لوکیشن‌ها</b>\n\n{lines}\n\nبرای مدیریت هر لوکیشن روی آن بزنید:"
ADMIN_LOCATIONS_EMPTY = "📍 <b>لوکیشن‌ها</b>\n\nهنوز لوکیشنی نساخته‌اید. با «افزودن لوکیشن» شروع کنید."
ADMIN_LOCATION_LINE = "{state} {flag} <b>{title}</b> — {plans} پلن"
ADMIN_LOCATION = (
    "📍 <b>لوکیشن: {flag} {title}</b>\n\n"
    "🏳️ پرچم: {flag_value}\n"
    "📝 توضیحات: {description}\n"
    "📦 پلن‌ها: {plans} ({active_plans} فعال)\n"
    "🔢 ترتیب نمایش: {sort}\n"
    "📌 وضعیت: {state}"
)
STATE_ACTIVE = "✅ فعال"
STATE_INACTIVE = "⛔️ غیرفعال"
LOCATION_NOT_FOUND = "❗️ این لوکیشن پیدا نشد."
LOCATION_HAS_PLANS = "❗️ این لوکیشن {count} پلن دارد؛ ابتدا پلن‌ها را حذف یا به لوکیشن دیگری منتقل کنید."
LOCATION_DELETE_CONFIRM = "🗑 <b>حذف لوکیشن {flag} {title}</b>\n\nآیا از حذف این لوکیشن مطمئن هستید؟"
LOCATION_DELETED = "✅ لوکیشن حذف شد."
LOCATION_CREATED = "✅ لوکیشن ساخته شد."
SAVED = "✅ ذخیره شد."
NEED_LOCATION_FIRST = "❗️ ابتدا حداقل یک لوکیشن بسازید، سپس پلن اضافه کنید."

# plans
ADMIN_PLANS = "📦 <b>پلن‌های سرور مجازی</b>{filter}\n\n{lines}\n\nبرای ویرایش هر پلن روی آن بزنید:"
ADMIN_PLANS_FILTER = " · {flag} {title}"
ADMIN_PLANS_EMPTY = "📦 <b>پلن‌های سرور مجازی</b>{filter}\n\nهنوز پلنی ثبت نشده است."
ADMIN_PLAN_LINE = "{state} <b>{title}</b> — {specs} — {price}{stock}"
ADMIN_PLAN_STOCK = " · موجودی {stock}"
ADMIN_PLAN_BUTTON = "{state} {title} · {flag}"
ADMIN_PLAN = (
    "📦 <b>پلن: {title}</b>\n\n"
    "📍 لوکیشن: {location}\n"
    "⚙️ پردازنده: {cpu} هسته\n"
    "🧠 رم: {ram} گیگابایت\n"
    "💾 دیسک: {disk} گیگابایت {disk_type}\n"
    "📶 ترافیک: {bandwidth}\n"
    "🚀 پورت شبکه: {port}\n"
    "🏢 دیتاسنتر: {dc} ({dc_type})\n"
    "🧩 مجازی‌سازی: {virt}\n"
    "🌐 IPv4: {ipv4} · IPv6: {ipv6}\n"
    "⏳ دوره: {days} روز ({period})\n"
    "💰 قیمت: {price}\n"
    "📦 موجودی: {stock}\n"
    "🗺 توضیح لوکیشن: {note}\n"
    "📝 توضیحات: {description}\n"
    "🛒 فروش: {sold} سرور\n"
    "📌 وضعیت: {state}\n\n"
    "برای ویرایش، فیلد مورد نظر را انتخاب کنید:"
)
ADMIN_HOST_PLAN = (
    "🌐 <b>هاست: {title}</b>\n\n"
    "📍 لوکیشن: {location}\n"
    "🧰 کنترل‌پنل: {panel} · 🌐 وب‌سرور: {webserver}\n"
    "⚙️ سهم پردازنده: {cpu} · 🧠 رم: {ram}\n"
    "💾 فضا: {disk} گیگابایت {disk_type}\n"
    "📶 پهنای باند ماهانه: {bandwidth}\n"
    "🌐 دامنه (Addon): {domains} · 🔗 ساب‌دامین: {subdomains}\n"
    "🗄 دیتابیس: {databases} · ✉️ ایمیل: {email}\n"
    "🔒 SSL رایگان: {ssl} · 🧯 بکاپ: {backup}\n"
    "☁️ کلادفلر: {cloudflare} · 🧭 DNS اختصاصی: {dns}\n"
    "🏢 دیتاسنتر: {dc}\n"
    "⏳ دوره: {days} روز ({period})\n"
    "💰 قیمت: {price}\n"
    "📦 موجودی: {stock}\n"
    "🗺 توضیح لوکیشن: {note}\n"
    "📝 توضیحات: {description}\n"
    "🛒 فروش: {sold} سرویس\n"
    "📌 وضعیت: {state}\n\n"
    "برای ویرایش، فیلد مورد نظر را انتخاب کنید:"
)
ADMIN_HOST_HOME = (
    "🌐 <b>محصولات هاست</b>\n\n"
    "📦 مجموع پلن‌ها: {total}\n"
    "✅ فعال: {active}\n\n"
    "برای ویرایش روی هر پلن بزنید، یا یک پلن هاست جدید اضافه کنید:"
)
ADMIN_HOST_PLAN_BUTTON = "{state} {title} — {price} ت"
BTN_ADD_HOST_PLAN = "افزودن پلن هاست ➕"
PLAN_NOT_FOUND = "❗️ این پلن پیدا نشد."
PLAN_CREATED = "✅ پلن ساخته شد."
PLAN_DUPLICATED = "✅ از پلن کپی گرفته شد (غیرفعال). پس از ویرایش، آن را فعال کنید."
PLAN_COPY_SUFFIX = " (کپی)"
PLAN_DELETE_CONFIRM = "🗑 <b>حذف پلن {title}</b>\n\n{warning}آیا از حذف این پلن مطمئن هستید؟"
PLAN_DELETE_WARNING = "⚠️ {count} سرور با این پلن فروخته شده است؛ تمدید آن‌ها با قیمت ذخیره‌شده ادامه پیدا می‌کند.\n\n"
PLAN_DELETED = "✅ پلن حذف شد."

# pending orders
ADMIN_PENDING = "📥 <b>سفارش‌های در انتظار تحویل</b> ({count})\n\n{lines}\n\nبرای تحویل، سفارش را انتخاب کنید:"
ADMIN_PENDING_EMPTY = "📥 <b>سفارش‌های در انتظار تحویل</b>\n\n✨ همه‌ی سفارش‌ها تحویل داده شده‌اند."
ADMIN_PENDING_LINE = "⏳ <b>#{id}</b> · {plan} · {flag} {location} · {os} · {date}"
ADMIN_PENDING_HOST_LINE = "⏳ <b>#{id}</b> · 🌐 {plan} · {flag} {location} · {panel} · {date}"
ADMIN_PENDING_BUTTON = "#{id} · {plan} · {flag}"

# servers
ADMIN_SERVERS = "🖥 <b>همه سرورها</b> ({count})\n\nبرای مدیریت هر سرور روی آن بزنید یا جستجو کنید:"
ADMIN_SERVERS_EMPTY = "🖥 <b>همه سرورها</b>\n\nهنوز سروری فروخته نشده است."
ADMIN_SERVER_BUTTON = "{icon} #{id} · {name} · {user_id}"
ADMIN_SEARCH = (
    "🔎 <b>جستجوی سرور</b>\n\n"
    "یکی از موارد زیر را ارسال کنید:\n"
    "• آی‌پی سرور (کامل یا بخشی از آن)\n"
    "• شناسه‌ی عددی کاربر\n"
    "• شماره‌ی سرور، مثل <code>#173</code>"
)
ADMIN_SEARCH_EMPTY = "❗️ سروری با «{query}» پیدا نشد. عبارت دیگری ارسال کنید:"
ADMIN_SEARCH_RESULTS = "🔎 <b>نتایج جستجو برای «{query}»</b> ({count})\n\nسرور مورد نظر را انتخاب کنید:"
ADMIN_SERVER = (
    "🖥 <b>سرور #{id}</b> · {flag} {location}\n"
    "👤 کاربر: {user} · <code>{user_id}</code>\n"
    "📦 پلن: {plan}\n"
    "⚙️ {specs}\n"
    "🏢 دیتاسنتر: {dc}\n"
    "📌 وضعیت: {status}\n"
    "📅 ثبت سفارش: {created}\n"
    "⏳ انقضا: {expires}\n"
    "💰 مبلغ پرداختی: {price} · تمدید: {renew}\n"
    f"{SEP}\n"
    "🌐 آی‌پی: {ip} · 🔌 پورت: {port}\n"
    "👤 یوزر: {username} · 🔑 پسورد: {password}\n"
    "🖥 {os}\n"
    "📝 یادداشت (نمایش به کاربر): {note}"
    "{open}"
)
ADMIN_HOST_SERVER = (
    "🌐 <b>هاست #{id}</b> · {flag} {location}\n"
    "👤 کاربر: {user} · <code>{user_id}</code>\n"
    "📦 پلن: {plan}\n"
    "⚙️ {specs}\n"
    "📌 وضعیت: {status}\n"
    "📅 ثبت سفارش: {created}\n"
    "⏳ انقضا: {expires}\n"
    "💰 مبلغ پرداختی: {price} · تمدید: {renew}\n"
    f"{SEP}\n"
    "🧰 کنترل‌پنل: {url}\n"
    "👤 یوزر: {username} · 🔑 پسورد: {password}\n"
    "🌐 دامنه اصلی: {domain}\n"
    "📝 یادداشت (نمایش به کاربر): {note}"
    "{open}"
)
ADMIN_SERVER_OPEN = "\n🛠 درخواست باز: #{rid} · {action} · {status}"
ADMIN_REMAINING = "{date} ({days} روز مانده)"
SERVER_ADMIN_NOT_FOUND = "❗️ این سرور پیدا نشد."
ALREADY_DELIVERED = "❗️ این سرور قبلاً تحویل داده شده است."
ORDER_CANCELLED_ALERT = "❗️ این سفارش لغو شده است."
NOT_DELIVERED_YET = "❗️ این سرور هنوز تحویل داده نشده است."
DELIVERED_ADMIN = "✅ سرور #{id} تحویل شد و اطلاعات ورود برای کاربر ارسال گردید."
HOST_DELIVERED_ADMIN = "✅ هاست #{id} تحویل شد و اطلاعات دسترسی برای کاربر ارسال گردید."
STATUS_CHANGED = "✅ وضعیت سرور تغییر کرد."
STATUS_SAME = "ℹ️ وضعیت سرور همین حالا هم همین است."
STATUS_NEEDS_EXTEND = "❗️ تاریخ انقضای این سرور گذشته است؛ ابتدا با «تمدید دستی» آن را تمدید کنید."
USER_STATUS_CHANGED = {
    "active": "✅ <b>سرور #{id} فعال شد</b>\n\nسرور شما دوباره در دسترس است.",
    "suspended": "⛔️ <b>سرور #{id} مسدود شد</b>\n\nبرای پیگیری با پشتیبانی در تماس باشید.",
    "expired": "⌛️ <b>سرور #{id} منقضی شد</b>\n\nبرای ادامه‌ی استفاده، سرور را تمدید کنید.",
}
EXTENDED_USER = "🎁 <b>سرور #{id} به مدت {days} روز تمدید شد</b>\n\n📅 انقضای جدید: <b>{date}</b>"
EXTENDED_ADMIN = "✅ سرور #{id} به مدت {days} روز تمدید شد. انقضای جدید: {date}"
SERVER_DELETE_CONFIRM = (
    "🗑 <b>حذف سرور #{id}</b>\n\n"
    "سرور، اطلاعات ورود و تمام درخواست‌های آن برای همیشه حذف می‌شوند. آیا مطمئن هستید؟"
)
SERVER_DELETED = "✅ سرور #{id} حذف شد."
REFUND_CONFIRM = (
    "💸 <b>لغو سفارش #{id}</b>\n\n"
    "سفارش لغو و مبلغ <b>{amount}</b> به کیف پول کاربر بازگردانده می‌شود"
    " (موجودی پلن نیز یک واحد افزایش می‌یابد). آیا مطمئن هستید؟"
)
REFUND_DONE = "✅ سفارش #{id} لغو شد و {amount} به کیف پول کاربر بازگشت."
REFUND_USER = (
    "💸 <b>سفارش #{id} لغو شد</b>\n\n"
    "متأسفانه امکان تحویل این سفارش وجود نداشت. مبلغ <b>{amount}</b> به کیف پول شما بازگردانده شد.\n"
    "🧾 کد پیگیری: <code>{code}</code>"
)
REFUND_NOT_PENDING = "❗️ فقط سفارش‌های تحویل‌نشده قابل لغو هستند."

# requests (admin)
ADMIN_REQUESTS = (
    "🛠 <b>درخواست‌های سرور مجازی</b>\n\n"
    "⏳ در انتظار بررسی: <b>{pending}</b>\n"
    "🔧 در حال انجام: <b>{in_progress}</b>\n"
    "✅ انجام شده: <b>{done}</b>\n"
    "❌ رد شده: <b>{rejected}</b>\n\n"
    "فیلتر مورد نظر را انتخاب کنید:"
)
ADMIN_REQUESTS_LIST = "🛠 <b>درخواست‌ها · {filter}</b>\n\n{lines}"
ADMIN_REQUESTS_LIST_EMPTY = "🛠 <b>درخواست‌ها · {filter}</b>\n\nدرخواستی در این بخش وجود ندارد."
ADMIN_REQUESTS_SERVER = "🛠 <b>درخواست‌های سرور #{id}</b>\n\n{lines}"
ADMIN_REQUESTS_SERVER_EMPTY = "🛠 <b>درخواست‌های سرور #{id}</b>\n\nدرخواستی ثبت نشده است."
ADMIN_REQUEST_LINE = "{icon} <b>#{rid}</b> · {action} · سرور #{id} · {date}"
ADMIN_REQUEST_BUTTON = "{icon} #{rid} · {action} · سرور #{id}"
ADMIN_REQUEST = (
    "🛠 <b>درخواست #{rid}</b>\n\n"
    "📌 نوع: {icon} <b>{action}</b>\n"
    "{os}"
    "📍 وضعیت: {status}\n"
    "📅 ثبت: {created}\n"
    "{handled}"
    f"{SEP}\n"
    "🖥 سرور: #{id} · {flag} {location}\n"
    "⚙️ {specs}\n"
    "🌐 آی‌پی: {ip} · پورت {port} · {current_os}\n"
    "📌 وضعیت سرور: {server_status}\n"
    "👤 کاربر: {user} · <code>{user_id}</code>\n"
    "{photo}"
    "{details}"
    "{notes}"
)
ADMIN_REQUEST_HANDLED = "👮 رسیدگی: <code>{admin}</code> · {date}\n"
ADMIN_REQUEST_PHOTO = "📷 تصویر پیوست دارد.\n"
ADMIN_REQUEST_NOTES = "\n💬 <b>پاسخ‌ها و یادداشت‌ها:</b>\n{notes}"
REQUEST_STATE_CHANGED = "❗️ وضعیت این درخواست تغییر کرده است (احتمالاً ادمین دیگری رسیدگی کرده)."
REQUEST_MARKED_PROGRESS = "✅ درخواست در حال انجام قرار گرفت و به کاربر اطلاع داده شد."
REQUEST_MARKED_DONE = "✅ درخواست #{rid} انجام شد و به کاربر اطلاع داده شد."
REQUEST_MARKED_REJECTED = "✅ درخواست #{rid} رد شد و به کاربر اطلاع داده شد."
REQUEST_REPLIED = "✅ پاسخ برای کاربر ارسال شد."
REQUEST_PHOTO_CAPTION = "📷 تصویر پیوست درخواست #{rid}"
NOTE_ENTRY = "🕒 {date}\n{text}"
NOTE_DONE = "✅ انجام شد: {text}"
NOTE_REJECTED = "❌ دلیل رد: {text}"

# =====================================================================================  admin forms
FORM_STEP = "<i>مرحله {step} از {total}</i>\n\n"
FORM_TITLES = {
    "loc_add": "➕ <b>افزودن لوکیشن</b>",
    "loc_edit": "✏️ <b>ویرایش لوکیشن</b>",
    "plan_add": "➕ <b>افزودن پلن سرور مجازی</b>",
    "host_plan_add": "➕ <b>افزودن پلن هاست</b>",
    "plan_edit": "✏️ <b>ویرایش پلن</b>",
    "deliver": "🖥 <b>تحویل سرور #{id}</b>",
    "deliver_host": "🌐 <b>تحویل هاست #{id}</b>",
    "srv_edit": "✏️ <b>ویرایش سرور #{id}</b>",
    "host_edit": "✏️ <b>ویرایش هاست #{id}</b>",
    "extend": "➕ <b>تمدید دستی سرور #{id}</b>",
    "req_done": "✅ <b>انجام درخواست #{id}</b>",
    "req_reject": "❌ <b>رد درخواست #{id}</b>",
    "req_reply": "💬 <b>پاسخ به درخواست #{id}</b>",
}
FORM_SUMMARY = "{title}\n\n📋 <b>بررسی نهایی</b>\n\n{lines}\n\nدر صورت صحیح بودن اطلاعات، «ثبت نهایی» را بزنید."
FORM_SUMMARY_LINE = "▫️ {label}: {value}"
FORM_CURRENT = "\n\n<i>مقدار فعلی: {value}</i>"
FORM_EXPIRED = "❗️ این فرم منقضی شده است؛ لطفاً دوباره شروع کنید."
FORM_OPTIONAL_HINT = "\n<i>(اختیاری)</i>"

# field labels (summary) and prompts
F_LOC_TITLE = "نام لوکیشن"
P_LOC_TITLE = "📍 نام لوکیشن را ارسال کنید:\n<i>مثال: آلمان - فرانکفورت</i>"
F_LOC_ICON = "پرچم / ایموجی"
P_LOC_ICON = "🏳️ ایموجی پرچم لوکیشن را ارسال کنید:\n<i>مثال: 🇩🇪</i>"
F_LOC_DESC = "توضیحات"
P_LOC_DESC = "📝 توضیحات کوتاه لوکیشن را ارسال کنید (به کاربران نمایش داده می‌شود):"

F_PLAN_LOCATION = "لوکیشن"
P_PLAN_LOCATION = "📍 لوکیشن پلن را انتخاب کنید:"
F_PLAN_TITLE = "عنوان پلن"
P_PLAN_TITLE = "✏️ عنوان پلن را ارسال کنید:\n<i>مثال: اقتصادی ۱</i>"
F_PLAN_CPU = "پردازنده (هسته)"
P_PLAN_CPU = "⚙️ تعداد هسته‌های پردازنده (vCPU) را ارسال کنید:\n<i>مثال: 2</i>"
F_PLAN_RAM = "رم (گیگابایت)"
P_PLAN_RAM = "🧠 مقدار رم را به گیگابایت ارسال کنید:\n<i>مثال: 4 یا 0.5</i>"
F_PLAN_DISK = "دیسک (گیگابایت)"
P_PLAN_DISK = "💾 حجم دیسک را به گیگابایت ارسال کنید:\n<i>مثال: 80</i>"
F_PLAN_DISK_TYPE = "نوع دیسک"
P_PLAN_DISK_TYPE = "💽 نوع دیسک را انتخاب کنید (یا تایپ کنید):"
F_PLAN_BANDWIDTH = "ترافیک"
P_PLAN_BANDWIDTH = "📶 ترافیک ماهانه را انتخاب یا ارسال کنید:\n<i>مثال: 2 TB</i>"
F_PLAN_PORT = "پورت شبکه"
P_PLAN_PORT = "🚀 سرعت پورت شبکه را انتخاب یا ارسال کنید:"
F_PLAN_DC = "دیتاسنتر"
P_PLAN_DC = "🏢 نام دیتاسنتر را ارسال کنید:\n<i>مثال: Hetzner یا OVH</i>"
F_PLAN_DC_TYPE = "نوع دیتاسنتر"
P_PLAN_DC_TYPE = "🏷 نوع دیتاسنتر را انتخاب کنید (یا تایپ کنید):"
F_PLAN_VIRT = "مجازی‌سازی"
P_PLAN_VIRT = "🧩 نوع مجازی‌سازی را انتخاب یا ارسال کنید:"
F_PLAN_IPV4 = "تعداد IPv4"
P_PLAN_IPV4 = "🌐 تعداد آی‌پی نسخه ۴ را ارسال کنید:"
F_PLAN_IPV6 = "IPv6"
P_PLAN_IPV6 = "🌍 آیا سرور IPv6 دارد؟"
F_PLAN_DAYS = "مدت دوره (روز)"
P_PLAN_DAYS = "⏳ مدت هر دوره را به روز ارسال کنید:"
F_PLAN_PRICE = "قیمت (تومان)"
P_PLAN_PRICE = "💰 قیمت هر دوره را ارسال کنید:\n<i>مثال تومانی: 1300000</i>" + "\n\n💵 <b>قیمت دلاری:</b> عدد را با علامت $ بفرستید (مثلاً <code>12.5$</code>)؛ قیمت تومانی خودکار با نرخ لحظه‌ای دلار حساب و به‌روز می‌شود.\n🇮🇷 <b>قیمت تومانی ثابت:</b> فقط عدد بفرستید."
F_PLAN_STOCK = "موجودی"
P_PLAN_STOCK = "📦 تعداد موجودی را ارسال کنید، یا برای موجودی نامحدود دکمه‌ی زیر را بزنید:"
F_PLAN_DESC = "توضیحات"
P_PLAN_DESC = "📝 توضیحات پلن را ارسال کنید (به کاربران نمایش داده می‌شود):"
F_PLAN_NOTE = "توضیح لوکیشن"
P_PLAN_NOTE = "🗺 یک توضیح کوتاه درباره‌ی لوکیشن/شبکه‌ی این پلن ارسال کنید:\n<i>مثال: مناسب برای کاربران ایران، پینگ پایین</i>"

# product type + web-hosting spec fields
F_PLAN_PTYPE = "نوع محصول"
P_PLAN_PTYPE = (
    "🧷 <b>نوع محصول این پلن را انتخاب کنید:</b>\n\n"
    "🖥 <b>سرور مجازی (VPS):</b> منابع اختصاصی (CPU/RAM/دیسک)، دسترسی کامل روت.\n"
    "🌐 <b>هاست (وب هاستینگ):</b> فضای میزبانی سایت با کنترل‌پنل (cPanel/DirectAdmin).\n\n"
    "<i>با انتخاب نوع، فیلدهای مربوط به همان نوع به‌صورت خودکار پرسیده می‌شود.</i>"
)
F_HOST_PANEL = "کنترل‌پنل"
P_HOST_PANEL = "🧰 کنترل‌پنل هاست را انتخاب کنید (یا تایپ کنید):"
F_HOST_WEBSERVER = "وب‌سرور"
P_HOST_WEBSERVER = "🌐 وب‌سرور هاست را انتخاب کنید (یا تایپ کنید):"
F_HOST_CPU = "سهم پردازنده"
P_HOST_CPU = "⚙️ سهم پردازنده را ارسال کنید:\n<i>مثال: ۱ هسته یا 100%</i>"
F_HOST_RAM = "میزان رم"
P_HOST_RAM = "🧠 میزان رم را ارسال کنید:\n<i>مثال: 1 GB یا 1024 MB</i>"
F_HOST_CLOUDFLARE = "نصب کلادفلر"
P_HOST_CLOUDFLARE = "☁️ آیا کلادفلر روی هاست نصب/فعال است؟"
F_HOST_DNS = "DNS اختصاصی رایگان"
P_HOST_DNS = "🧭 آیا DNS اختصاصی رایگان ارائه می‌شود؟"
F_HOST_DISK = "فضای دیسک (گیگابایت)"
P_HOST_DISK = "💾 فضای میزبانی را به گیگابایت ارسال کنید:\n<i>مثال: 10</i>"
F_HOST_DISK_TYPE = "نوع دیسک"
P_HOST_DISK_TYPE = "💽 نوع دیسک هاست را انتخاب کنید (یا تایپ کنید):"
F_HOST_BANDWIDTH = "پهنای باند ماهانه"
P_HOST_BANDWIDTH = "📶 پهنای باند (ترافیک) ماهانه را انتخاب یا ارسال کنید:\n<i>مثال: 100 GB یا نامحدود</i>"
F_HOST_DOMAINS = "تعداد دامنه (Addon)"
P_HOST_DOMAINS = "🌐 تعداد دامنه‌های قابل افزودن (Addon Domains) را ارسال کنید:\n<i>مثال: 1 یا نامحدود</i>"
F_HOST_SUBDOMAINS = "تعداد ساب‌دامین"
P_HOST_SUBDOMAINS = "🔗 تعداد ساب‌دامین‌های مجاز را ارسال کنید:\n<i>مثال: 10 یا نامحدود</i>"
F_HOST_DATABASES = "تعداد دیتابیس"
P_HOST_DATABASES = "🗄 تعداد دیتابیس (MySQL) مجاز را ارسال کنید:\n<i>مثال: 5 یا نامحدود</i>"
F_HOST_EMAIL = "تعداد ایمیل"
P_HOST_EMAIL = "✉️ تعداد اکانت ایمیل مجاز را ارسال کنید:\n<i>مثال: 10 یا نامحدود</i>"
F_HOST_SSL = "گواهی SSL رایگان"
P_HOST_SSL = "🔒 آیا گواهی SSL رایگان ارائه می‌شود؟"
F_HOST_BACKUP = "بکاپ خودکار"
P_HOST_BACKUP = "🧯 آیا بکاپ‌گیری خودکار دارد؟"

F_SRV_IP = "آی‌پی"
P_SRV_IP = "🌐 آی‌پی سرور را ارسال کنید (IPv4 یا IPv6):"
F_SRV_PORT = "پورت SSH"
P_SRV_PORT = "🔌 پورت SSH را ارسال کنید:"
F_SRV_USER = "یوزرنیم"
P_SRV_USER = "👤 یوزرنیم ورود را ارسال کنید:"
F_SRV_PASS = "پسورد"
P_SRV_PASS = (
    "🔑 پسورد سرور را ارسال کنید یا یک پسورد امن بسازید:\n"
    "<i>🔒 پیام شما پس از دریافت، برای امنیت حذف می‌شود.</i>"
)
F_SRV_NOTE = "یادداشت"
P_SRV_NOTE = "📝 یادداشتی برای کاربر بنویسید (روی صفحه‌ی سرور نمایش داده می‌شود):"
F_SRV_OS = "سیستم‌عامل"
P_SRV_OS = "🖥 سیستم‌عاملی که روی سرور نصب است را انتخاب کنید:"

# Host delivery form fields
F_HOST_PANEL_URL = "آدرس کنترل‌پنل"
P_HOST_PANEL_URL = "🧰 آدرس کامل کنترل‌پنل را ارسال کنید:\n<i>مثال: https://cp.example.com:2083</i>"
F_HOST_USERNAME = "یوزرنیم"
P_HOST_USERNAME = "👤 یوزرنیم ورود به کنترل‌پنل را ارسال کنید:"
F_HOST_PASSWORD = "پسورد"
P_HOST_PASSWORD = (
    "🔑 پسورد کنترل‌پنل را ارسال کنید یا یک پسورد امن بسازید:\n"
    "<i>🔒 پیام شما پس از دریافت، برای امنیت حذف می‌شود.</i>"
)
F_HOST_DOMAIN = "دامنه اصلی"
P_HOST_DOMAIN = "🌐 دامنه اصلی اکانت را ارسال کنید (اختیاری):\n<i>مثال: example.com</i>"
F_HOST_NOTE = "یادداشت"
P_HOST_NOTE = "📝 یادداشتی برای کاربر بنویسید (روی صفحه‌ی هاست نمایش داده می‌شود):"
F_EXTEND_DAYS = "تعداد روز"
P_EXTEND_DAYS = "➕ چند روز به انقضای سرور اضافه شود؟"
F_REQ_PASS = "پسورد جدید"
P_REQ_PASS = (
    "🔑 پسورد جدید سرور پس از ری‌بیلد را ارسال کنید یا یک پسورد امن بسازید:\n"
    "<i>🔒 پیام شما پس از دریافت، برای امنیت حذف می‌شود.</i>"
)
F_REQ_NOTE = "توضیحات برای کاربر"
P_REQ_NOTE = "💬 توضیحاتی برای کاربر بنویسید (اختیاری):"
F_REQ_REASON = "دلیل رد"
P_REQ_REASON = "📝 دلیل رد درخواست را بنویسید (برای کاربر ارسال می‌شود):"
F_REQ_REPLY = "متن پاسخ"
P_REQ_REPLY = "💬 پاسخ خود به کاربر را بنویسید:"

# validation errors
E_TEXT = "❗️ لطفاً پاسخ را به‌صورت متن ارسال کنید."
E_LENGTH = "❗️ طول متن باید بین {min} تا {max} کاراکتر باشد."
E_EMOJI = "❗️ لطفاً فقط یک ایموجی (مثل 🇩🇪) ارسال کنید."
E_INT_RANGE = "❗️ لطفاً یک عدد صحیح بین {min} تا {max} ارسال کنید."
E_NUMBER_RANGE = "❗️ لطفاً یک عدد بین {min} تا {max} ارسال کنید (اعشار مجاز است)."
E_IP = "❗️ آی‌پی معتبر نیست. یک آدرس IPv4 (مثل 178.83.226.52) یا IPv6 ارسال کنید."
E_USERNAME = "❗️ یوزرنیم معتبر نیست؛ فقط حروف کوچک انگلیسی، عدد، - و _ (حداکثر ۳۲ کاراکتر)."
E_PASSWORD = "❗️ پسورد باید {min} تا {max} کاراکتر و بدون فاصله باشد."
E_YES_NO = "❗️ لطفاً یکی از دکمه‌های «بله» یا «خیر» را انتخاب کنید."
E_CHOICE = "❗️ لطفاً یکی از گزینه‌ها را انتخاب کنید."

# =====================================================================================  admin OS management
ADMIN_OS_HOME = (
    "🖥 <b>مدیریت سیستم‌عامل‌های سرور</b>\n\n"
    "هر سیستم‌عامل می‌تواند جداگانه فعال یا غیرفعال شود؛ موارد غیرفعال در خرید و تغییر OS "
    "به مشتریان نمایش داده نمی‌شوند.\n\n"
    "{lines}\n\n"
    "برای افزودن سیستم‌عامل جدید، دکمهٔ پایین را بزنید."
)
ADMIN_OS_EMPTY = (
    "🖥 <b>مدیریت سیستم‌عامل‌های سرور</b>\n\n"
    "هنوز سیستم‌عاملی ثبت نشده است. برای افزودن، دکمهٔ «افزودن سیستم‌عامل» را بزنید."
)
ADMIN_OS_LINE = "{state} {label}"
ADMIN_OS_STATE_ON = "🟢"
ADMIN_OS_STATE_OFF = "⛔️"
ADMIN_OS_ITEM = (
    "🖥 <b>{label}</b>\n\n"
    "{description}\n\n"
    "🔖 شناسه: <code>{token}</code>\n"
    "👪 خانواده: {family}\n"
    "🔢 نسخه: {version}\n"
    "📍 وضعیت: {state}"
)
ADMIN_OS_ITEM_NO_DESC = "<i>توضیحی ثبت نشده است.</i>"
ADMIN_OS_STATE_ACTIVE = "🟢 فعال (در دسترس مشتریان)"
ADMIN_OS_STATE_INACTIVE = "⛔️ غیرفعال (مخفی از مشتریان)"
BTN_OS_ADD = "➕ افزودن سیستم‌عامل"
BTN_OS_TOGGLE_ON = "🟢 فعال‌سازی"
BTN_OS_TOGGLE_OFF = "⛔️ غیرفعال‌سازی"
BTN_OS_EDIT_LABEL = "✏️ ویرایش عنوان"
BTN_OS_EDIT_DESC = "📝 ویرایش توضیحات"
BTN_OS_DEL = "🗑 حذف"
ADMIN_OS_DEL_CONFIRM = (
    "🗑 <b>حذف سیستم‌عامل</b>\n\n"
    "آیا از حذف «{label}» مطمئن هستید؟ بعد از حذف، این گزینه در خرید و تغییر OS به مشتریان نشان داده نمی‌شود."
)
ADMIN_OS_DELETED = "✅ سیستم‌عامل حذف شد."
ADMIN_OS_ENABLED = "🟢 سیستم‌عامل فعال شد."
ADMIN_OS_DISABLED = "⛔️ سیستم‌عامل غیرفعال شد."
ADMIN_OS_NOT_FOUND = "❗️ این سیستم‌عامل پیدا نشد."
ADMIN_OS_ADD_FAMILY = (
    "➕ <b>افزودن سیستم‌عامل — مرحلهٔ ۱ از ۴</b>\n\n"
    "خانوادهٔ سیستم‌عامل را انتخاب کنید:"
)
ADMIN_OS_ADD_VERSION = (
    "➕ <b>افزودن سیستم‌عامل — مرحلهٔ ۲ از ۴</b>\n\n"
    "شمارهٔ نسخه را وارد کنید (مثلاً <code>24.04</code> برای Ubuntu یا <code>2022</code> برای Windows):"
)
ADMIN_OS_ADD_LABEL = (
    "➕ <b>افزودن سیستم‌عامل — مرحلهٔ ۳ از ۴</b>\n\n"
    "یک عنوان نمایشی برای این سیستم‌عامل وارد کنید (مثلاً <code>Ubuntu 24.04 LTS</code> یا <code>Windows Server 2022</code>):\n\n"
    "<i>پیشنهاد: {suggestion}</i>"
)
ADMIN_OS_ADD_DESCRIPTION = (
    "➕ <b>افزودن سیستم‌عامل — مرحلهٔ ۴ از ۴</b>\n\n"
    "یک توضیح کامل وارد کنید؛ این متن هنگام انتخاب سیستم‌عامل به مشتری نمایش داده می‌شود. "
    "اگر توضیحی لازم نیست، «ـ» بفرستید."
)
ADMIN_OS_EDIT_LABEL = "✏️ عنوان جدید را وارد کنید:"
ADMIN_OS_EDIT_DESC = "📝 توضیحات جدید را وارد کنید (یا «ـ» برای خالی کردن):"
ADMIN_OS_ADDED = "✅ سیستم‌عامل جدید اضافه شد."
ADMIN_OS_UPDATED = "✅ تغییرات ذخیره شد."
ADMIN_OS_DUPLICATE = "❗️ سیستم‌عاملی با این مشخصات قبلاً اضافه شده است."
BTN_OS_FAMILY_UBUNTU = "🐧 Ubuntu"
BTN_OS_FAMILY_WINDOWS = "🪟 Windows Server"
BTN_OS_FAMILY_DEBIAN = "🌀 Debian"
E_OS_VERSION = "❗️ نسخه معتبر نیست. فقط عدد، نقطه و خط تیره مجاز است (حداکثر ۲۰ کاراکتر)."
E_OS_LABEL = "❗️ عنوان باید بین ۲ تا ۸۰ کاراکتر باشد."

# =====================================================================================  per-plan OS allow-list
BTN_PLAN_OS_PICK = "🖥 سیستم‌عامل‌های این پلن"
BTN_PLAN_OS_ALL = "🔄 حالت پیش‌فرض (همه)"
ADMIN_PLAN_OS = (
    "🖥 <b>سیستم‌عامل‌های پلن «{title}»</b>\n\n"
    "{summary}\n\n"
    "روی هر گزینه بزنید تا برای این پلن روشن/خاموش شود. اگر هیچ‌کدام را انتخاب نکنید، "
    "همهٔ سیستم‌عامل‌های فعال به مشتری نمایش داده می‌شوند."
)
ADMIN_PLAN_OS_SUMMARY_ALL = "📍 حالت فعلی: همهٔ سیستم‌عامل‌های فعال در دسترس مشتری هستند."
ADMIN_PLAN_OS_SUMMARY_PICKED = "📍 حالت فعلی: {count} سیستم‌عامل انتخاب شده‌اند."
ADMIN_PLAN_OS_SAVED = "✅ ذخیره شد."
ADMIN_PLAN_OS_RESET = "🔄 حالت پیش‌فرض اعمال شد (همهٔ سیستم‌عامل‌ها)."
PLAN_OS_EMPTY = "❗️ برای این پلن سیستم‌عاملی در دسترس نیست. با پشتیبانی تماس بگیرید."
