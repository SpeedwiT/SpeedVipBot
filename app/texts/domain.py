"""Domain texts: search & WHOIS, purchase, nameservers, renewal and the admin section (Persian).

Every static button label is a BTN_* constant (the admin can recolor/rename/give it a premium icon).
Dynamic button labels (domain names, prices) use the *_LABEL format strings below.
"""

from __future__ import annotations

# =====================================================================================  buttons (user)
BTN_SEARCH = "جستجو و خرید دامنه 🔎"
BTN_MY_DOMAINS = "دامنه‌های من 🌐"
BTN_PRICES = "قیمت پسوندها 💲"
BTN_SEARCH_AGAIN = "جستجوی دامنه دیگر 🔎"
BTN_PAY = "پرداخت و ثبت سفارش 🛒"
BTN_VIEW_DOMAIN = "مشاهده دامنه 🔍"
BTN_SET_NS = "ثبت نیم‌سرورها 🌐"
BTN_RESUBMIT_NS = "ثبت مجدد نیم‌سرورها 🌐"
BTN_WHOIS = "بررسی WHOIS 🔎"
BTN_RENEW = "تمدید ⏳"
BTN_NS_DONE = "اتمام ✅"
BTN_NS_SUBMIT = "ثبت درخواست ✅"
BTN_NS_CANCEL_REQUEST = "لغو درخواست نیم‌سرور ❌"
BTN_PAY_RENEW = "پرداخت و تمدید ✅"

# =====================================================================================  buttons (admin)
BTN_ADM_TLDS = "پسوندها و قیمت‌ها 💲"
BTN_ADM_PENDING = "سفارش‌های در انتظار 📥"
BTN_ADM_NS_REVIEWS = "بررسی نیم‌سرورها 🌐"
BTN_ADM_ALL = "همه دامنه‌ها 📋"
BTN_ADM_SEARCH = "جستجوی دامنه 🔎"
BTN_ADM_SALES_ON = "فعال‌سازی فروش دامنه ✅"
BTN_ADM_SALES_OFF = "توقف فروش دامنه ⛔️"
BTN_ADM_TLD_ADD = "افزودن پسوند ➕"
BTN_ADM_TLD_NAME = "ویرایش پسوند ✏️"
BTN_ADM_TLD_REGISTER = "قیمت ثبت ✏️"
BTN_ADM_TLD_RENEW = "قیمت تمدید ✏️"
BTN_ADM_TLD_ENABLE = "فعال کردن ✅"
BTN_ADM_TLD_DISABLE = "غیرفعال کردن ⛔️"
BTN_ADM_TLD_DELETE = "حذف پسوند 🗑"
BTN_ADM_DELETE_CONFIRM = "بله، حذف شود 🗑"
BTN_ADM_SAVE = "تایید و ذخیره ✅"
BTN_ADM_APPROVE_ORDER = "تایید و ثبت ✅"
BTN_ADM_REJECT = "رد ❌"
BTN_ADM_APPROVE_NS = "تایید و اعمال نیم‌سرور ✅"
BTN_ADM_REJECT_NS = "رد نیم‌سرور ❌"
BTN_ADM_SET_STATUS = "تغییر وضعیت 🔄"
BTN_ADM_EDIT_NS = "ویرایش نیم‌سرورها ✏️"
BTN_ADM_VIEW = "جزئیات دامنه 🔍"
BTN_ADM_STATUS_AWAITING_ADMIN = "در انتظار ثبت ⏳"
BTN_ADM_STATUS_AWAITING_NS = "در انتظار نیم‌سرور 🌐"
BTN_ADM_STATUS_NS_REVIEW = "بررسی نیم‌سرور 🔎"
BTN_ADM_STATUS_ACTIVE = "فعال ✅"
BTN_ADM_STATUS_REJECTED = "لغو (بدون بازگشت وجه) ❌"

STATUS_BUTTONS = {
    "awaiting_admin": BTN_ADM_STATUS_AWAITING_ADMIN,
    "awaiting_ns": BTN_ADM_STATUS_AWAITING_NS,
    "ns_review": BTN_ADM_STATUS_NS_REVIEW,
    "active": BTN_ADM_STATUS_ACTIVE,
    "rejected": BTN_ADM_STATUS_REJECTED,
}

# Dynamic labels (not themable: they contain names/prices)
YEARS_LABEL = "{years} ساله • {price} 📅"
DOMAIN_LABEL = "{domain} {icon}"
ORDER_LABEL = "{domain} • {years} ساله ⏳"
TLD_LABEL = ".{tld} • {price} {icon}"
COUNT_LABEL = "{label} ({count}) {emoji}"

# =====================================================================================  statuses
DOMAIN_STATUS = {
    "awaiting_admin": "⏳ در انتظار ثبت توسط پشتیبانی",
    "awaiting_ns": "🌐 در انتظار ثبت نیم‌سرورها",
    "ns_review": "🔎 بررسی نیم‌سرورها",
    "active": "✅ فعال",
    "rejected": "❌ رد شده",
}
SERVICE_OVERRIDE = {
    "expired": "⌛️ منقضی شده",
    "suspended": "⛔️ مسدود شده",
    "cancelled": "❌ لغو شده",
    "failed": "⚠️ ناموفق",
}
STATUS_ICON = {
    "awaiting_admin": "⏳",
    "awaiting_ns": "🌐",
    "ns_review": "🔎",
    "active": "✅",
    "rejected": "❌",
    "expired": "⌛️",
    "suspended": "⛔️",
    "cancelled": "❌",
    "failed": "⚠️",
}
WHOIS_STATUS = {
    "available": "🟢 آزاد",
    "registered": "🔴 ثبت شده",
    "unknown": "⚪️ نامشخص (استعلام خودکار ممکن نشد)",
}

# =====================================================================================  user: home & search
HOME = (
    "🌐 <b>خرید دامنه</b>\n\n"
    "دامنه‌ی دلخواه خود را جستجو کنید؛ پس از بررسی آزاد بودن آن، سفارش را همین‌جا ثبت کنید.\n"
    "ثبت دامنه توسط پشتیبانی انجام می‌شود و سپس می‌توانید نیم‌سرورهای (DNS) آن را از طریق ربات تنظیم کنید.\n\n"
    "🔹 پسوندهای قابل ثبت: {tlds}"
)
HOME_NO_TLDS = (
    "🌐 <b>خرید دامنه</b>\n\n"
    "⚠️ در حال حاضر هیچ پسوندی برای ثبت فعال نیست.\n"
    "لطفاً بعداً دوباره سر بزنید؛ مدیریت دامنه‌های فعلی از بخش «دامنه‌های من» امکان‌پذیر است."
)
SALES_DISABLED = (
    "🌐 <b>خرید دامنه</b>\n\n"
    "⛔️ ثبت سفارش دامنه در حال حاضر غیرفعال است.\n"
    "مدیریت و تمدید دامنه‌های فعلی شما از بخش «دامنه‌های من» امکان‌پذیر است."
)
SALES_DISABLED_ALERT = "⛔️ ثبت سفارش دامنه در حال حاضر غیرفعال است."
NO_TLDS_ALERT = "⚠️ در حال حاضر هیچ پسوندی برای ثبت فعال نیست."

SEARCH_PROMPT = (
    "🔎 <b>جستجوی دامنه</b>\n\n"
    "نام دامنه‌ی مورد نظر را همراه با پسوند ارسال کنید.\n"
    "مثال: <code>example.com</code>\n\n"
    "🔹 پسوندهای قابل ثبت: {tlds}"
)
DOMAIN_ERRORS = {
    "empty": "❗️ لطفاً نام دامنه را ارسال کنید.",
    "invalid": (
        "❗️ نام دامنه معتبر نیست.\n"
        "فقط حروف انگلیسی یا فارسی، اعداد و خط تیره (-) مجاز است و هر بخش نباید با خط تیره شروع یا تمام شود."
    ),
    "too_long": "❗️ نام دامنه بیش از حد طولانی است (هر بخش حداکثر 63 کاراکتر).",
    "no_tld": "❗️ پسوند دامنه را هم بنویسید؛ مثلاً <code>example.com</code>",
    "idna": "❗️ این نام دامنه‌ی فارسی/بین‌المللی معتبر نیست؛ فقط از حروف یک زبان، اعداد و خط تیره استفاده کنید.",
    "ip": "❗️ آدرس IP قابل ثبت نیست؛ نام دامنه را ارسال کنید.",
    "subdomain": "❗️ ثبت زیردامنه امکان‌پذیر نیست؛ فقط نام اصلی دامنه را ارسال کنید (مثلاً <code>example.com</code>).",
    "unsupported": "❗️ پسوند <b>.{tld}</b> در حال حاضر قابل ثبت نیست.",
}
CHECKING = "⏳ <b>در حال بررسی دامنه…</b>\n\n🌐 <code>{domain}</code>\n\nلطفاً چند لحظه صبر کنید."

DOMAIN_LINE = "🌐 دامنه: <code>{domain}</code>\n"
DOMAIN_IDN_LINE = "🌐 دامنه: <b>{display}</b>\n🔤 شکل لاتین (Punycode): <code>{domain}</code>\n"

AVAILABLE = (
    "✅ <b>این دامنه آزاد است!</b>\n\n"
    "{domain_lines}"
    "💰 هزینه ثبت: {register} (سالانه)\n"
    "🔁 هزینه تمدید: {renew} (سالانه)\n\n"
    "مدت ثبت را انتخاب کنید 👇"
)
UNKNOWN = (
    "⚠️ <b>آزاد بودن دامنه به‌صورت خودکار مشخص نشد</b>\n\n"
    "{domain_lines}"
    "💰 هزینه ثبت: {register} (سالانه)\n"
    "🔁 هزینه تمدید: {renew} (سالانه)\n\n"
    "استعلام خودکار این دامنه در حال حاضر ممکن نبود. در صورت تمایل سفارش را ثبت کنید؛ "
    "بررسی نهایی توسط پشتیبانی انجام می‌شود و اگر دامنه قابل ثبت نباشد، کل مبلغ به کیف پول شما بازگردانده می‌شود.\n\n"
    "مدت ثبت را انتخاب کنید 👇"
)
REGISTERED = (
    "❌ <b>این دامنه قبلاً ثبت شده است</b>\n\n"
    "{domain_lines}"
    "{expiry}"
    "\nنام دیگری را امتحان کنید؛ می‌توانید همین حالا دامنه‌ی جدید را ارسال کنید 👇"
)
# full registration details (registered domains): search result and WHOIS screens
DETAILS_TITLE = "\n📋 <b>مشخصات ثبت در رجیستری</b>\n"
DETAIL_REGISTRAR = "🏢 ثبت‌کننده (Registrar): {value}\n"
DETAIL_CREATED = "🗓 تاریخ ثبت: {value}\n"
DETAIL_EXPIRES = "⏳ تاریخ انقضا: {value}\n"
DETAIL_UPDATED = "🔄 آخرین تغییر: {value}\n"
DETAIL_STATUSES = "🔒 وضعیت: {value}\n"
DETAIL_DNSSEC = "🛡 DNSSEC: {value}\n"
DETAIL_NAMESERVERS = "🖧 نیم‌سرورها:\n{value}\n"
DETAIL_SOURCE = "🔎 منبع استعلام: {value}\n"
DETAIL_DAYS_LEFT = "{date} ({days} روز مانده)"
DETAIL_EXPIRED = "{date} (منقضی شده)"
DNSSEC_NAMES = {"signed": "فعال ✅", "unsigned": "غیرفعال"}
SOURCE_NAMES = {"rdap": "RDAP (رجیستری)", "whois": "WHOIS", "dns": "DNS (بررسی نیم‌سرورها)"}
# EPP status codes (https://icann.org/epp) in Persian
STATUS_NAMES = {
    "ok": "عادی",
    "active": "فعال",
    "inactive": "بدون نیم‌سرور",
    "clienttransferprohibited": "قفل انتقال",
    "servertransferprohibited": "قفل انتقال (رجیستری)",
    "clientdeleteprohibited": "قفل حذف",
    "serverdeleteprohibited": "قفل حذف (رجیستری)",
    "clientupdateprohibited": "قفل تغییرات",
    "serverupdateprohibited": "قفل تغییرات (رجیستری)",
    "clientrenewprohibited": "قفل تمدید",
    "serverrenewprohibited": "قفل تمدید (رجیستری)",
    "clienthold": "معلق (Hold)",
    "serverhold": "معلق توسط رجیستری (Hold)",
    "redemptionperiod": "دوره بازخرید (پس از انقضا)",
    "pendingdelete": "در انتظار حذف",
    "pendingtransfer": "در حال انتقال",
    "pendingrenew": "در حال تمدید",
    "pendingcreate": "در حال ثبت",
    "autorenewperiod": "تمدید خودکار",
    "addperiod": "تازه ثبت‌شده",
    "renewperiod": "دوره تمدید",
    "transferperiod": "تازه منتقل‌شده",
    "transfer prohibited": "قفل انتقال",
    "delete prohibited": "قفل حذف",
    "update prohibited": "قفل تغییرات",
    "renew prohibited": "قفل تمدید",
    "client transfer prohibited": "قفل انتقال",
    "client delete prohibited": "قفل حذف",
    "client update prohibited": "قفل تغییرات",
}
REGISTERED_EXPIRY = "📅 تاریخ انقضا در رجیستری: {date}\n"
ALREADY_YOURS = (
    "ℹ️ <b>این دامنه را قبلاً سفارش داده‌اید</b>\n\n"
    "{domain_lines}"
    "📌 وضعیت: {status}\n\n"
    "برای مدیریت آن از دکمه‌ی زیر استفاده کنید 👇"
)
TAKEN_IN_SHOP = (
    "❌ <b>این دامنه قابل سفارش نیست</b>\n\n"
    "{domain_lines}"
    "برای این دامنه یک سفارش فعال در حال پیگیری است.\n"
    "نام دیگری را امتحان کنید؛ می‌توانید همین حالا دامنه‌ی جدید را ارسال کنید 👇"
)

ORDER_DETAILS = (
    "🧾 <b>جزئیات سفارش دامنه</b>\n\n"
    "{domain_lines}"
    "📅 مدت ثبت: {years} سال\n"
    "💰 قیمت: {price}\n"
    "{discount}"
    "💳 مبلغ قابل پرداخت: <b>{final}</b>\n"
    "{unknown_note}"
    "\nپس از پرداخت، دامنه توسط پشتیبانی ثبت می‌شود و نتیجه از طریق همین ربات به شما اطلاع داده خواهد شد."
)
DISCOUNT_LINE = "🏷 تخفیف (<code>{code}</code>): {amount}\n"
UNKNOWN_NOTE = (
    "\n⚠️ آزاد بودن این دامنه به‌صورت خودکار تایید نشده است؛ اگر پشتیبانی امکان ثبت آن را نداشته باشد، "
    "کل مبلغ به کیف پول شما بازمی‌گردد.\n"
)
ORDER_PLACED = (
    "⏳ <b>سفارش شما ثبت شد و در انتظار تایید ادمین است</b>\n\n"
    "🧾 کد پیگیری: <code>{code}</code>\n"
    "{domain_lines}"
    "📅 مدت: {years} سال\n"
    "💳 مبلغ پرداختی: {amount}\n\n"
    "پس از ثبت دامنه توسط پشتیبانی، از طریق همین ربات به شما اطلاع می‌دهیم تا نیم‌سرورهای دامنه را ثبت کنید."
)
SESSION_EXPIRED = "⌛️ اطلاعات این سفارش منقضی شده است؛ لطفاً دامنه را دوباره جستجو کنید."
TLD_UNAVAILABLE = "❗️ این پسوند دیگر قابل ثبت نیست؛ لطفاً دامنه‌ی دیگری را جستجو کنید."
REFERRAL_REWARD = (
    "🎉 <b>پورسانت زیرمجموعه</b>\n\n"
    "مبلغ {amount} بابت خرید یکی از زیرمجموعه‌های شما به کیف پولتان اضافه شد."
)

# =====================================================================================  user: prices & lists
PRICES = (
    "💲 <b>تعرفه‌ی دامنه‌ها</b>\n"
    "<i>{note}</i>\n\n"
    "<pre>{table}</pre>\n"
    "🔎 برای ثبت، دامنه‌ی دلخواه را جستجو کنید."
)
PRICES_NOTE_SAME = "قیمت‌ها سالانه و به تومان است · تمدید با همان قیمت ثبت"
PRICES_NOTE_SPLIT = "قیمت‌ها سالانه و به تومان است"
PRICES_HEAD = ("TLD", "REGISTER", "RENEW")
PRICES_EMPTY = "💲 <b>تعرفه‌ی دامنه</b>\n\nدر حال حاضر هیچ پسوندی برای ثبت فعال نیست."

MY_DOMAINS = "🌐 <b>دامنه‌های من</b>\n\nبرای مدیریت هر دامنه روی آن بزنید:"
NO_DOMAINS = (
    "📂 <b>دامنه‌های من</b>\n\n"
    "هنوز هیچ دامنه‌ای ثبت نکرده‌اید.\n"
    "برای شروع، دامنه‌ی دلخواه خود را جستجو کنید 🔎"
)

# =====================================================================================  user: domain panel
DOMAIN_VIEW = (
    "🌐 <b>مدیریت دامنه</b>\n\n"
    "{domain_lines}"
    "📌 وضعیت: {status}\n"
    "📅 تاریخ سفارش: {created}\n"
    "⏳ تاریخ انقضا: {expires}{remaining}\n"
    "\n🖧 <b>نیم‌سرورهای فعلی:</b>\n{nameservers}"
    "{requested}"
    "{note}"
    "{hint}"
)
REMAINING = " ({days} روز مانده)"
NS_NONE = "<i>هنوز ثبت نشده است</i>"
NS_ITEM = "NS{index}: <code>{host}</code>"
REQUESTED_BLOCK = "\n\n🕓 <b>نیم‌سرورهای درخواستی (در حال بررسی):</b>\n{nameservers}"
NOTE_BLOCK = "\n\n📝 پیام پشتیبانی: {note}"
VIEW_HINTS = {
    "awaiting_admin": "\n\n⏳ سفارش شما در صف ثبت توسط پشتیبانی است؛ نتیجه به شما اطلاع داده می‌شود.",
    "awaiting_ns": "\n\n👇 برای راه‌اندازی دامنه، نیم‌سرورهای آن را ثبت کنید.",
    "ns_review": "\n\n🔎 درخواست تغییر نیم‌سرور شما در حال بررسی است.",
}

# =====================================================================================  user: nameservers
NS_PROMPT = (
    "🌐 <b>ثبت نیم‌سرورها</b> — مرحله {step} از 4\n\n"
    "🔗 دامنه: <code>{domain}</code>\n"
    "{collected}"
    "\n{question}\n"
    "مثال: <code>ns{step}.example.com</code>"
)
NS_QUESTIONS = {
    1: "نیم‌سرور اول (NS1) را ارسال کنید:",
    2: "نیم‌سرور دوم (NS2) را ارسال کنید:",
    3: "در صورت نیاز نیم‌سرور سوم (NS3) را ارسال کنید؛ در غیر این صورت «اتمام» را بزنید:",
    4: "در صورت نیاز نیم‌سرور چهارم (NS4) را ارسال کنید؛ در غیر این صورت «اتمام» را بزنید:",
}
NS_COLLECTED = "\n✅ ثبت‌شده تا این مرحله:\n{nameservers}\n"
NS_ERRORS = {
    "empty": "❗️ لطفاً نام نیم‌سرور را ارسال کنید.",
    "invalid": "❗️ نام نیم‌سرور معتبر نیست؛ باید یک نام میزبان کامل مانند <code>ns1.example.com</code> باشد.",
    "too_long": "❗️ نام نیم‌سرور بیش از حد طولانی است.",
    "idna": "❗️ نام نیم‌سرور معتبر نیست؛ باید یک نام میزبان کامل مانند <code>ns1.example.com</code> باشد.",
    "ip": "❗️ به‌جای آدرس IP، نام نیم‌سرور را ارسال کنید (مانند <code>ns1.example.com</code>).",
    "duplicate": "❗️ این نیم‌سرور را قبلاً وارد کرده‌اید؛ یک نیم‌سرور متفاوت ارسال کنید.",
    "count": "❗️ حداقل دو نیم‌سرور لازم است.",
}
NS_CONFIRM = (
    "🧾 <b>تایید نیم‌سرورها</b>\n\n"
    "🔗 دامنه: <code>{domain}</code>\n\n"
    "{nameservers}\n\n"
    "در صورت صحت اطلاعات، درخواست را ثبت کنید. نیم‌سرورها پس از بررسی پشتیبانی اعمال می‌شوند."
)
NS_SAME = "❗️ نیم‌سرورهای وارد شده با نیم‌سرورهای فعلی دامنه یکسان است."
NS_NOT_ALLOWED = "❗️ در وضعیت فعلی امکان ثبت نیم‌سرور برای این دامنه وجود ندارد."
NS_SUBMITTED = "✅ درخواست ثبت نیم‌سرورها ارسال شد و پس از بررسی پشتیبانی اعمال می‌شود."
NS_REQUEST_CANCELLED = "✅ درخواست تغییر نیم‌سرور لغو شد."
NS_NOTHING_TO_CANCEL = "ℹ️ درخواستی برای لغو وجود ندارد."

# =====================================================================================  user: WHOIS
WHOIS_VIEW = (
    "🔎 <b>استعلام WHOIS</b>\n\n"
    "{domain_lines}"
    "📌 نتیجه: {result}\n"
    "{server}{details}{raw}{failed}"
)
WHOIS_RESULT = {
    "available": "🟢 ثبت نشده (آزاد)",
    "registered": "🔴 ثبت شده",
    "unknown": "⚪️ نامشخص",
}
WHOIS_SERVER = "🖥 سرور: <code>{server}</code>\n"
WHOIS_EXPIRY = "📅 انقضا در رجیستری: {date}\n"
WHOIS_NAMESERVERS = "🖧 نیم‌سرورها در رجیستری:\n{nameservers}\n"
WHOIS_RAW = "\n<pre>{raw}</pre>"
WHOIS_FAILED = "\n⚠️ پاسخ قابل‌استفاده‌ای از سرور WHOIS دریافت نشد؛ لطفاً کمی بعد دوباره امتحان کنید."

# =====================================================================================  user: renewal
RENEW = (
    "⏳ <b>تمدید دامنه</b>\n\n"
    "{domain_lines}"
    "📅 تاریخ انقضای فعلی: {expires}\n"
    "💰 هزینه تمدید: {price} (سالانه)\n\n"
    "مدت تمدید را انتخاب کنید 👇"
)
RENEW_DETAILS = (
    "🧾 <b>جزئیات تمدید دامنه</b>\n\n"
    "{domain_lines}"
    "📅 مدت تمدید: {years} سال\n"
    "💰 قیمت: {price}\n"
    "{discount}"
    "💳 مبلغ قابل پرداخت: <b>{final}</b>\n"
    "⏳ تاریخ انقضای جدید: {new_expiry}"
)
RENEW_DONE = (
    "✅ <b>دامنه با موفقیت تمدید شد</b>\n\n"
    "🧾 کد پیگیری: <code>{code}</code>\n"
    "{domain_lines}"
    "📅 مدت تمدید: {years} سال\n"
    "💳 مبلغ پرداختی: {amount}\n"
    "⏳ تاریخ انقضای جدید: {expires}\n\n"
    "تمدید در رجیستری توسط پشتیبانی انجام می‌شود."
)
RENEW_NOT_ALLOWED = "❗️ در وضعیت فعلی امکان تمدید این دامنه وجود ندارد."
RENEW_TOO_LATE = "❗️ بیش از {days} روز از انقضای این دامنه گذشته است؛ برای تمدید با پشتیبانی تماس بگیرید."
RENEW_NO_PRICE = "❗️ تعرفه‌ی تمدید این پسوند در دسترس نیست؛ لطفاً با پشتیبانی تماس بگیرید."
RENEW_CHANGED = "ℹ️ این دامنه همین حالا تمدید شده است؛ وضعیت به‌روز آن نمایش داده شد."

# =====================================================================================  user notifications
USER_ORDER_APPROVED = (
    "🎉 <b>دامنه‌ی شما ثبت شد</b>\n\n"
    "{domain_lines}"
    "📅 مدت: {years} سال\n"
    "⏳ تاریخ انقضا: {expires}\n\n"
    "برای راه‌اندازی دامنه، نیم‌سرورهای مورد نظرتان را ثبت کنید 👇"
)
USER_ORDER_REJECTED = (
    "❌ <b>سفارش دامنه‌ی شما رد شد</b>\n\n"
    "{domain_lines}"
    "{reason}"
    "{refund}"
    "\nمی‌توانید دامنه‌ی دیگری را جستجو کنید یا برای راهنمایی با پشتیبانی در تماس باشید."
)
REFUND_LINE = "💰 مبلغ {amount} به کیف پول شما بازگردانده شد.\n"
REASON_LINE = "📝 دلیل: {reason}\n"
USER_NS_APPROVED = (
    "✅ <b>نیم‌سرورهای دامنه تنظیم شد</b>\n\n"
    "{domain_lines}\n"
    "{nameservers}\n\n"
    "اعمال کامل تغییرات DNS ممکن است تا 24 ساعت زمان ببرد."
)
USER_NS_REJECTED = (
    "❌ <b>درخواست تغییر نیم‌سرور رد شد</b>\n\n"
    "{domain_lines}"
    "{reason}"
    "\nدر صورت نیاز، نیم‌سرورها را دوباره ثبت کنید 👇"
)
USER_NS_SET_BY_ADMIN = (
    "🛠 <b>نیم‌سرورهای دامنه به‌روزرسانی شد</b>\n\n"
    "{domain_lines}\n"
    "{nameservers}"
)
USER_STATUS_CHANGED = (
    "ℹ️ <b>وضعیت دامنه تغییر کرد</b>\n\n"
    "{domain_lines}"
    "📌 وضعیت جدید: {status}"
)

# =====================================================================================  admin
ADMIN_HOME = (
    "🌐 <b>مدیریت دامنه‌ها</b>\n\n"
    "🔌 فروش دامنه: {sales}\n"
    "💲 پسوندهای فعال: {tlds_active} از {tlds_total}\n"
    "📥 سفارش‌های در انتظار ثبت: <b>{pending}</b>\n"
    "🌐 درخواست‌های نیم‌سرور: <b>{ns_review}</b>\n"
    "✅ دامنه‌های فعال: {active} (کل سفارش‌ها: {total})\n\n"
    "یکی از بخش‌ها را انتخاب کنید 👇"
)
SALES_ON = "✅ فعال"
SALES_OFF = "⛔️ غیرفعال"
SALES_TOGGLED_ON = "✅ فروش دامنه فعال شد."
SALES_TOGGLED_OFF = "⛔️ فروش دامنه متوقف شد."

ADMIN_TLDS = "💲 <b>پسوندها و قیمت‌ها</b>\n\nقیمت‌ها سالانه و به تومان است. برای ویرایش روی هر پسوند بزنید:"
ADMIN_TLDS_EMPTY = (
    "💲 <b>پسوندها و قیمت‌ها</b>\n\n"
    "هنوز هیچ پسوندی تعریف نشده است.\n"
    "با دکمه‌ی زیر اولین پسوند را اضافه کنید 👇"
)
ADMIN_TLD = (
    "💲 <b>پسوند .{tld}</b>\n\n"
    "💰 قیمت ثبت (سالانه): {register}\n"
    "🔁 قیمت تمدید (سالانه): {renew}\n"
    "📌 وضعیت: {status}\n"
    "🌐 دامنه‌های فعال با این پسوند: {count}"
)
TLD_ACTIVE = "✅ فعال"
TLD_INACTIVE = "⛔️ غیرفعال (برای سفارش جدید نمایش داده نمی‌شود)"
TLD_ASK_NAME = (
    "➕ <b>افزودن پسوند</b> — مرحله 1 از 3\n\n"
    "پسوند را بدون نقطه ارسال کنید.\n"
    "مثال: <code>com</code> ، <code>ir</code> یا <code>co.ir</code>"
)
TLD_ASK_REGISTER = (
    "➕ <b>افزودن پسوند .{tld}</b> — مرحله 2 از 3\n\n"
    "💰 قیمت ثبت یک‌ساله را ارسال کنید:\n"
    "• به تومان، مثال: <code>450000</code>\n"
    "• یا به دلار (با نرخ لحظه‌ای تبدیل می‌شود)، مثال: <code>12.5$</code>"
)
TLD_ASK_RENEW = (
    "➕ <b>افزودن پسوند .{tld}</b> — مرحله 3 از 3\n\n"
    "🔁 قیمت تمدید یک‌ساله را ارسال کنید:\n"
    "• به تومان، مثال: <code>500000</code>\n"
    "• یا به دلار، مثال: <code>14$</code>"
)
TLD_CONFIRM = (
    "🧾 <b>تایید پسوند جدید</b>\n\n"
    "🔹 پسوند: <b>.{tld}</b>\n"
    "💰 قیمت ثبت: {register}\n"
    "🔁 قیمت تمدید: {renew}\n\n"
    "در صورت صحت اطلاعات، ذخیره کنید."
)
TLD_SAVED = "✅ پسوند <b>.{tld}</b> با موفقیت اضافه شد."
TLD_ERRORS = {
    "empty": "❗️ لطفاً پسوند را ارسال کنید.",
    "invalid": "❗️ پسوند معتبر نیست؛ فقط حروف، اعداد، خط تیره و نقطه (برای پسوندهایی مانند co.ir) مجاز است.",
    "idna": "❗️ پسوند معتبر نیست؛ فقط حروف، اعداد، خط تیره و نقطه (برای پسوندهایی مانند co.ir) مجاز است.",
    "too_long": "❗️ پسوند بیش از حد طولانی است (حداکثر 32 کاراکتر).",
    "exists": "❗️ پسوند <b>.{tld}</b> قبلاً تعریف شده است.",
}
PRICE_INVALID = "❗️ مبلغ معتبر نیست؛ یک عدد به تومان (مثل <code>450000</code>) یا به دلار (مثل <code>12.5$</code>) ارسال کنید."
PRICE_NEED_RATE = "❗️ برای قیمت دلاری، ابتدا باید «نرخ دلار» را در بخش تنظیمات نرخ‌ها مشخص کنید."
TLD_EDIT_NAME = "✏️ <b>ویرایش پسوند</b>\n\nپسوند فعلی: <b>.{tld}</b>\nپسوند جدید را بدون نقطه ارسال کنید:"
TLD_EDIT_REGISTER = (
    "✏️ <b>ویرایش قیمت ثبت .{tld}</b>\n\nقیمت فعلی: {value}\nقیمت جدید (سالانه، به تومان) را ارسال کنید:"
)
TLD_EDIT_RENEW = (
    "✏️ <b>ویرایش قیمت تمدید .{tld}</b>\n\nقیمت فعلی: {value}\nقیمت جدید (سالانه، به تومان) را ارسال کنید:"
)
TLD_UPDATED = "✅ تغییرات ذخیره شد."
TLD_ENABLED = "✅ پسوند فعال شد."
TLD_DISABLED = "⛔️ پسوند غیرفعال شد."
TLD_DELETE_CONFIRM = "🗑 <b>حذف پسوند .{tld}</b>\n\nآیا از حذف این پسوند مطمئن هستید؟{warning}"
TLD_DELETE_WARNING = (
    "\n\n⚠️ {count} دامنه‌ی فعال با این پسوند وجود دارد؛ پس از حذف، کاربران امکان تمدید آن‌ها را از طریق ربات "
    "نخواهند داشت. به‌جای حذف می‌توانید پسوند را غیرفعال کنید."
)
TLD_DELETED = "✅ پسوند <b>.{tld}</b> حذف شد."

ADMIN_ORDERS = "📥 <b>سفارش‌های در انتظار ثبت</b>\n\n{count} سفارش منتظر بررسی است. روی هر سفارش بزنید:"
ADMIN_ORDERS_EMPTY = "📥 <b>سفارش‌های در انتظار ثبت</b>\n\n✅ هیچ سفارشی در انتظار بررسی نیست."
ADMIN_NS_LIST = "🌐 <b>بررسی نیم‌سرورها</b>\n\n{count} درخواست منتظر بررسی است. روی هر مورد بزنید:"
ADMIN_NS_EMPTY = "🌐 <b>بررسی نیم‌سرورها</b>\n\n✅ هیچ درخواستی در انتظار بررسی نیست."
ADMIN_ALL = "📋 <b>همه دامنه‌ها</b>\n\nتعداد کل: {count}\nبرای مشاهده‌ی جزئیات روی هر دامنه بزنید:"
ADMIN_ALL_EMPTY = "📋 <b>همه دامنه‌ها</b>\n\nهنوز هیچ دامنه‌ای سفارش داده نشده است."
ADMIN_SEARCH_PROMPT = "🔎 <b>جستجوی دامنه</b>\n\nنام دامنه یا بخشی از آن را ارسال کنید:"
ADMIN_SEARCH_RESULTS = (
    "🔎 <b>نتایج جستجو برای «{query}»</b>\n\n{count} مورد یافت شد. برای جستجوی دوباره، عبارت دیگری ارسال کنید:"
)
ADMIN_SEARCH_EMPTY = "🔎 <b>جستجوی دامنه</b>\n\nهیچ دامنه‌ای با «{query}» یافت نشد.\nعبارت دیگری ارسال کنید:"

ADMIN_TITLE_NEW_ORDER = "📥 <b>سفارش جدید ثبت دامنه</b>"
ADMIN_TITLE_NS_REVIEW = "🌐 <b>درخواست تغییر نیم‌سرور</b>"
ADMIN_TITLE_DETAIL = "🌐 <b>جزئیات دامنه</b>"
ADMIN_DOMAIN = (
    "{title}\n\n"
    "{domain_lines}"
    "👤 کاربر: {user}\n"
    "📌 وضعیت سفارش: {status}\n"
    "🧩 وضعیت سرویس: {service_status}\n"
    "📅 مدت: {years} سال\n"
    "💳 مبلغ پرداختی: {amount}\n"
    "🧾 کد پیگیری: {code}\n"
    "🔎 WHOIS هنگام سفارش: {whois}\n"
    "🕓 زمان سفارش: {created}\n"
    "⏳ انقضا: {expires}\n"
    "\n🖧 <b>نیم‌سرورها:</b>\n{nameservers}"
    "{requested}"
    "{note}"
)
ADMIN_REQUESTED = "\n\n🆕 <b>نیم‌سرورهای درخواستی کاربر:</b>\n{nameservers}"
ADMIN_NOTE = "\n\n📝 یادداشت: {note}"
ADMIN_USER = "{name} {username}— <code>{user_id}</code>"
ADMIN_RENEW_NOTICE = (
    "🔁 <b>تمدید دامنه — لطفاً در رجیسترار تمدید کنید</b>\n\n"
    "{domain_lines}"
    "👤 کاربر: {user}\n"
    "📅 مدت تمدید: {years} سال\n"
    "💳 مبلغ پرداختی: {amount}\n"
    "🧾 کد پیگیری: <code>{code}</code>\n"
    "⏳ انقضای جدید: {expires}"
)
ADMIN_REJECT_ORDER_PROMPT = (
    "📝 <b>رد سفارش دامنه</b>\n\n"
    "🔗 دامنه: <code>{domain}</code>\n\n"
    "دلیل رد را بنویسید تا برای کاربر ارسال شود، یا «رد کردن» را بزنید.\n"
    "مبلغ پرداختی به‌صورت خودکار به کیف پول کاربر بازگردانده می‌شود."
)
ADMIN_REJECT_NS_PROMPT = (
    "📝 <b>رد درخواست نیم‌سرور</b>\n\n"
    "🔗 دامنه: <code>{domain}</code>\n\n"
    "دلیل رد را بنویسید تا برای کاربر ارسال شود، یا «رد کردن» را بزنید."
)
REASON_TOO_LONG = "❗️ متن دلیل حداکثر 500 کاراکتر باشد؛ لطفاً کوتاه‌تر بنویسید."
ADMIN_HANDLED = "ℹ️ این مورد قبلاً بررسی شده یا وضعیت آن تغییر کرده است؛ وضعیت فعلی نمایش داده شد."
ADMIN_APPROVED = "✅ سفارش توسط {admin} تایید شد و به کاربر اطلاع داده شد."
ADMIN_REJECTED = "❌ سفارش توسط {admin} رد شد.{refund}"
ADMIN_REFUND_LINE = " مبلغ {amount} به کیف پول کاربر بازگشت."
ADMIN_NS_APPROVED = "✅ نیم‌سرورها توسط {admin} تایید و به کاربر اطلاع داده شد."
ADMIN_NS_REJECTED = "❌ درخواست نیم‌سرور توسط {admin} رد شد."
ADMIN_STATUS_PROMPT = (
    "🔄 <b>تغییر وضعیت دامنه</b>\n\n"
    "🔗 دامنه: <code>{domain}</code>\n"
    "📌 وضعیت فعلی: {status}\n\n"
    "وضعیت جدید را انتخاب کنید:\n\n"
    "<i>توجه: «لغو» وجهی بازنمی‌گرداند؛ برای رد سفارش همراه با بازگشت وجه، از دکمه‌ی «رد» در سفارش‌های "
    "در انتظار استفاده کنید.</i>"
)
ADMIN_STATUS_CHANGED = "✅ وضعیت به «{status}» تغییر کرد و به کاربر اطلاع داده شد."
ADMIN_STATUS_NO_REQUEST = "❗️ برای این دامنه درخواست نیم‌سروری ثبت نشده است."
ADMIN_NS_NOT_ALLOWED = "❗️ ابتدا سفارش را تایید کنید؛ ویرایش نیم‌سرور فقط برای دامنه‌های ثبت‌شده ممکن است."
ADMIN_NS_PROMPT = (
    "✏️ <b>ویرایش نیم‌سرورها</b> — مرحله {step} از 4\n\n"
    "🔗 دامنه: <code>{domain}</code>\n"
    "{collected}"
    "\n{question}\n"
    "مثال: <code>ns{step}.example.com</code>"
)
ADMIN_NS_CONFIRM = (
    "🧾 <b>تایید نیم‌سرورهای جدید</b>\n\n"
    "🔗 دامنه: <code>{domain}</code>\n\n"
    "{nameservers}\n\n"
    "پس از ذخیره، نیم‌سرورها به‌عنوان اعمال‌شده ثبت و به کاربر اطلاع داده می‌شود."
)
ADMIN_NS_SAVED = "✅ نیم‌سرورها ذخیره و به کاربر اطلاع داده شد."
