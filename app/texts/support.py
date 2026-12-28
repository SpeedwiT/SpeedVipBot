"""Support texts: support menu, tickets (user + admin), AI support, tutorials (feature E).

Every static button label is a BTN_* constant (the admin can recolor / rename / give it a premium icon).
"""

from __future__ import annotations

# =====================================================================================
# Buttons: support menu / tickets (user)
# =====================================================================================
BTN_TICKETS = "سیستم تیکت 🎟"
BTN_AI = "پشتیبان هوشمند 🤖"
BTN_NEW_TICKET = "ایجاد تیکت جدید ✉️"
BTN_MY_TICKETS = "مشاهده تیکت‌ها 📋"
BTN_PRIO_URGENT = "فوری 🔴"
BTN_PRIO_HIGH = "بالا 🟠"
BTN_PRIO_MEDIUM = "متوسط 🟡"
BTN_PRIO_LOW = "کم 🟢"
BTN_TICKET_SEND = "ارسال پیام ✍️"
BTN_TICKET_CLOSE = "بستن تیکت 🔒"
BTN_TICKET_CLOSE_CONFIRM = "بله، بسته شود ✅"
BTN_TICKET_VIEW = "مشاهده تیکت 🔍"
BTN_TICKET_ANSWER = "ارسال پاسخ ✍️"
BTN_BACK_TO_TICKETS = "بازگشت به تیکت‌ها ⏮"

# ---- ticket departments (shown dynamically based on active bot sections)
BTN_DEPT_VPN = "اشتراک VPN 🔐"
BTN_DEPT_VPS = "سرور مجازی 🖥"
BTN_DEPT_HOST = "هاست وب 🌐"
BTN_DEPT_DOMAIN = "دامنه 🌐"
BTN_DEPT_RESELLER = "پنل نمایندگی 💎"
BTN_DEPT_VIRTUAL = "خدمات مجازی ✨"
BTN_DEPT_BOTLIC = "خرید و لایسنس ربات 🤖"
BTN_DEPT_WALLET = "کیف پول و مالی 💳"
BTN_DEPT_REFERRAL = "زیرمجموعه‌گیری 👥"
BTN_DEPT_SITE = "وب‌سایت 🌐"
BTN_DEPT_MULTIMEDIA = "درخواستی محتوای بخش مولتی‌مدیا 🎬"
BTN_DEPT_GENERAL = "سایر 💬"

# =====================================================================================
# Buttons: AI support (user)
# =====================================================================================
BTN_AI_NEW = "شروع چت جدید 💬"
BTN_AI_HISTORY = "چت‌های قبلی 📝"
BTN_AI_END = "پایان چت ❌"
BTN_AI_HUMAN = "گفتگو با پشتیبان انسانی 👤"
BTN_AI_CONTINUE = "ادامه این چت ▶️"

# =====================================================================================
# Buttons: tutorials (user)
# =====================================================================================
BTN_TUTORIAL_CHANNEL = "کانال آموزش‌ها 📢"
BTN_BACK_TO_TUTORIALS = "بازگشت به آموزش‌ها ⏮"
BTN_TUT_CATS = "دسته‌بندی‌ها 📁"
BTN_TUT_CAT_ADD = "افزودن دسته‌بندی ➕"
BTN_TUT_SETCAT = "تغییر دسته‌بندی 📁"
BTN_TUT_NO_CAT = "بدون دسته‌بندی (عمومی) 📄"

# =====================================================================================
# Buttons: admin tickets
# =====================================================================================
BTN_ADMIN_REPLY = "پاسخ ✍️"
BTN_ADMIN_CLOSE = "بستن 🔒"
BTN_ADMIN_REOPEN = "بازگشایی 🔓"
BTN_FILTER_OPEN = "در انتظار پاسخ 🟡"
BTN_FILTER_ANSWERED = "پاسخ داده شده 🟢"
BTN_FILTER_CLOSED = "بسته شده ⚪️"
BTN_REFRESH = "بروزرسانی 🔄"

# =====================================================================================
# Buttons: admin AI
# =====================================================================================
BTN_AI_ENABLE = "فعال‌سازی هوش مصنوعی ✅"
BTN_AI_DISABLE = "غیرفعال‌سازی هوش مصنوعی ⛔️"
BTN_AI_LIMIT = "سقف پیام روزانه 📊"
BTN_AI_EXTRA = "دانش تکمیلی 📚"
BTN_AI_EXTRA_CLEAR = "پاک کردن دانش تکمیلی 🗑"
BTN_AI_TEST = "تست هوش مصنوعی 🧪"
BTN_AI_KEY = "کلید API 🔑"
BTN_AI_MODEL = "مدل 🧠"
BTN_AI_BASE_URL = "آدرس API 🌐"
BTN_AI_SETTING_RESET = "حذف و استفاده از مقدار پیش‌فرض 🗑"
BTN_AI_KB = "پیش‌نمایش دانش‌نامه 📖"
BTN_AI_KB_FILE = "دریافت فایل کامل 📄"
BTN_AI_TEST_END = "پایان تست ❌"

# =====================================================================================
# Buttons: admin tutorials
# =====================================================================================
BTN_TUT_ADD = "افزودن آموزش ➕"
BTN_TUT_CHANNEL = "تنظیم کانال آموزش 📢"
BTN_TUT_PREVIEW = "پیش‌نمایش 👁"
BTN_TUT_UP = "انتقال به بالا ⬆️"
BTN_TUT_DOWN = "انتقال به پایین ⬇️"
BTN_TUT_ENABLE = "فعال کردن ✅"
BTN_TUT_DISABLE = "غیرفعال کردن ⛔️"
BTN_TUT_DELETE = "حذف آموزش 🗑"
BTN_TUT_DELETE_CONFIRM = "بله، حذف شود 🗑"
BTN_TUT_SAVE = "تایید و ذخیره ✅"
BTN_TUT_BUTTONS = "🎛 دکمه‌های شیشه‌ای"
BTN_CHANNEL_CLEAR = "حذف کانال 🗑"

# ---- tutorial inline "glass" button builder ----
TUT_BUILDER = (
    "🎛 <b>دکمه‌های آموزش</b>\n\n"
    "می‌توانید زیر این آموزش دکمه‌های شیشه‌ای رنگی اضافه کنید؛ هر دکمه می‌تواند به یکی از بخش‌های "
    "ربات (خرید کانفیگ، کیف پول، سرور مجازی و …) یا به یک لینک دلخواه خارج از ربات وصل شود.\n\n"
    "<b>دکمه‌های فعلی:</b>\n{buttons}"
)
TUT_NO_BUTTONS = "— هنوز دکمه‌ای اضافه نشده —"
TUT_BUTTON_LINE = "{i}. {color} <b>{label}</b> ← {target}"
TUT_BTN_ADD = "افزودن دکمه ➕"
TUT_BTN_CLEAR = "حذف همه دکمه‌ها 🗑"
TUT_BTN_DONE = "ذخیره دکمه‌ها ✅"
TUT_MAX_BUTTONS = "حداکثر تعداد دکمه‌ها اضافه شده است."
TUT_ASK_LABEL = "✍️ متن روی دکمه را بفرستید (حداکثر ۶۴ کاراکتر):"
TUT_LABEL_BAD = "❗️ متن دکمه نامعتبر است (۱ تا ۶۴ کاراکتر)."
TUT_ASK_COLOR = "🎨 رنگ دکمه «<b>{label}</b>» را انتخاب کنید:"
TUT_COLOR_BLUE = "آبی 🔵"
TUT_COLOR_GREEN = "سبز 🟢"
TUT_COLOR_RED = "قرمز 🔴"
TUT_ASK_TARGET = "🎯 مقصد دکمه «<b>{label}</b>» را انتخاب کنید:"
TUT_TARGET_CUSTOM = "لینک دلخواه 🔗"
TUT_ASK_URL = "🔗 لینک دکمه را بفرستید (با http:// یا https://):"
TUT_BAD_URL = "❗️ لینک نامعتبر است."
TUT_BUTTON_ADDED = "دکمه «{label}» اضافه شد ✅"
TUT_BUTTONS_CLEARED = "همه دکمه‌ها حذف شدند."
TUT_CONFIRM_BUTTONS = "\n🎛 دکمه‌های پیوست‌شده: <b>{count}</b>"

# =====================================================================================
# Shared labels
# =====================================================================================
DEPARTMENT_LABELS = {
    "vpn": BTN_DEPT_VPN,
    "vps": BTN_DEPT_VPS,
    "host": BTN_DEPT_HOST,
    "domain": BTN_DEPT_DOMAIN,
    "reseller": BTN_DEPT_RESELLER,
    "virtual": BTN_DEPT_VIRTUAL,
    "botlic": BTN_DEPT_BOTLIC,
    "wallet": BTN_DEPT_WALLET,
    "referral": BTN_DEPT_REFERRAL,
    "site": BTN_DEPT_SITE,
    "multimedia": BTN_DEPT_MULTIMEDIA,
    "ai": BTN_AI,
    "general": BTN_DEPT_GENERAL,
}
PRIORITY_LABELS = {"urgent": "فوری", "high": "بالا", "medium": "متوسط", "low": "کم"}
PRIORITY_BADGES = {"urgent": "🔴", "high": "🟠", "medium": "🟡", "low": "🟢"}
STATUS_LABELS = {"open": "در انتظار پاسخ", "answered": "پاسخ داده شده", "closed": "بسته"}
STATUS_ICONS = {"open": "🟡", "answered": "🟢", "closed": "⚪️"}
MEDIA_LABELS = {
    "photo": "🖼 تصویر",
    "document": "📎 فایل",
    "video": "🎬 ویدیو",
    "animation": "🎞 گیف",
    "voice": "🎤 پیام صوتی",
    "audio": "🎵 فایل صوتی",
}
CONTENT_KINDS = {"text": "📝 متن", **MEDIA_LABELS}
SENDER_USER_SELF = "شما"
SENDER_USER = "کاربر"
SENDER_ADMIN = "پشتیبانی"
SENDER_AI = "پشتیبان هوشمند"
SENDER_SYSTEM = "سیستم"
SENDER_ICONS = {"user": "👤", "admin": "🎧", "ai": "🤖", "system": "⚙️"}
EMPTY_MESSAGE = "<i>(بدون متن)</i>"
NO_MESSAGES = "<i>پیامی ثبت نشده است.</i>"

# =====================================================================================
# Support menu
# =====================================================================================
SUPPORT_MENU = (
    "☎️ <b>پشتیبانی</b>\n\n"
    "می‌توانید از یکی از دو روش زیر استفاده کنید:\n"
    "• <b>سیستم تیکت 🎟</b>: ارسال تیکت مستقیم به ادمین با انتخاب دپارتمان مرتبط\n"
    "• <b>پشتیبان هوشمند 🤖</b>: پاسخ‌گویی آنی و ۲۴ ساعته با هوش مصنوعی"
)
SUPPORT_USERNAME_LINE = "\n\n👤 ارتباط مستقیم با پشتیبانی: {username}"

# =====================================================================================
# Tickets (user)
# =====================================================================================
TICKETS_MENU = (
    "🎟 <b>سیستم تیکت</b>\n\n"
    "برای ایجاد تیکت جدید یا مشاهده تیکت‌های خود از گزینه‌های زیر استفاده کنید:"
)
TICKET_LIMIT = (
    "⚠️ <b>سقف تیکت‌های باز</b>\n\n"
    "شما در حال حاضر <b>{count}</b> تیکت باز دارید و حداکثر {max} تیکت باز مجاز است.\n"
    "لطفاً پیگیری را در همان تیکت‌ها ادامه دهید یا پس از بسته شدن یکی از آن‌ها، تیکت جدید ثبت کنید 🙏"
)
TICKET_DEPT_ASK = (
    "🎟 <b>ایجاد تیکت جدید</b>\n\n"
    "<b>مرحله 1 از 4:</b> دپارتمان مرتبط با درخواست خود را انتخاب کنید 👇"
)
TICKET_DEPT_INVALID = "❗️ لطفاً دپارتمان تیکت را از دکمه‌های زیر انتخاب کنید."
TICKET_PRIORITY_ASK = (
    "🎟 <b>ایجاد تیکت جدید</b>\n\n"
    "🏢 دپارتمان: <b>{department}</b>\n\n"
    "<b>مرحله 2 از 4:</b> اولویت تیکت را انتخاب کنید 👇\n\n"
    "🔴 فوری: قطعی کامل سرویس یا مشکل پرداخت\n"
    "🟠 بالا: اختلال جدی در استفاده از سرویس\n"
    "🟡 متوسط: سؤال یا مشکل معمولی\n"
    "🟢 کم: پیشنهاد یا درخواست غیرفوری"
)
TICKET_PRIORITY_INVALID = "❗️ لطفاً اولویت تیکت را با یکی از دکمه‌های زیر انتخاب کنید."
TICKET_SUBJECT_ASK = (
    "🎟 <b>ایجاد تیکت جدید</b>\n\n"
    "🏢 دپارتمان: <b>{department}</b>\n"
    "{badge} اولویت: <b>{priority}</b>\n\n"
    "<b>مرحله 3 از 4:</b> موضوع تیکت را در یک جمله‌ی کوتاه بنویسید (حداکثر {max} کاراکتر).\n\n"
    "مثال: <i>قطعی کانفیگ روی اینترنت همراه</i>"
)
TICKET_SUBJECT_TOO_LONG = (
    "❗️ موضوع تیکت حداکثر می‌تواند {max} کاراکتر باشد (متن شما {length} کاراکتر است).\n"
    "لطفاً کوتاه‌تر بنویسید."
)
TICKET_SUBJECT_EMPTY = "❗️ موضوع تیکت نمی‌تواند خالی باشد. لطفاً موضوع را به‌صورت متن بنویسید."
TICKET_MESSAGE_ASK = (
    "🎟 <b>ایجاد تیکت جدید</b>\n\n"
    "🏢 دپارتمان: <b>{department}</b>\n"
    "{badge} اولویت: <b>{priority}</b>\n"
    "📝 موضوع: <b>{subject}</b>\n\n"
    "<b>مرحله 4 از 4:</b> مشکل یا درخواست خود را کامل توضیح دهید.\n"
    "📎 در صورت نیاز می‌توانید تصویر، ویدیو یا فایل (همراه با توضیح) هم ارسال کنید."
)
TICKET_MESSAGE_INVALID = (
    "❗️ فقط متن، تصویر، ویدیو یا فایل قابل ارسال است.\nلطفاً پیام خود را دوباره بفرستید."
)
TICKET_CREATED = (
    "✅ <b>تیکت #{id} ثبت شد</b>\n\n"
    "🏢 دپارتمان: {department}\n"
    "{badge} اولویت: {priority}\n"
    "📝 موضوع: {subject}\n\n"
    "تیکت شما برای تیم پشتیبانی ارسال شد و پاسخ در همین ربات به دستتان می‌رسد 🙏\n"
    "💡 برای ادامه‌ی گفتگو کافی است روی پیام پاسخ پشتیبانی <b>Reply</b> بزنید."
)
TICKETS_LIST = (
    "📋 <b>تیکت‌های شما</b>\n\n"
    "🟡 در انتظار پاسخ  •  🟢 پاسخ داده شده  •  ⚪️ بسته\n\n"
    "برای مشاهده‌ی جزئیات روی تیکت بزنید:"
)
TICKETS_EMPTY = "📭 <b>هنوز تیکتی ثبت نکرده‌اید</b>\n\nبرای ارتباط با تیم پشتیبانی، یک تیکت جدید ایجاد کنید."
TICKET_VIEW = (
    "🎟 <b>تیکت #{id}</b>\n\n"
    "🏢 دپارتمان: {department}\n"
    "📝 موضوع: <b>{subject}</b>\n"
    "{badge} اولویت: {priority}\n"
    "{status_icon} وضعیت: {status}\n"
    "📅 تاریخ ثبت: {created}\n"
    "🔄 آخرین به‌روزرسانی: {updated}\n\n"
    "💬 <b>آخرین پیام‌ها:</b>\n"
    "{transcript}"
)
TICKET_VIEW_CLOSED = "\n\n🔒 این تیکت بسته شده است. برای پیگیری دوباره، تیکت جدید ثبت کنید."
TRANSCRIPT_ITEM = "\n{icon} <b>{sender}</b> • <i>{time}</i>\n{body}\n"
TRANSCRIPT_OLDER = "<i>… {count} پیام قدیمی‌تر</i>\n"
TICKET_REPLY_ASK = (
    "✍️ <b>ارسال پیام — تیکت #{id}</b>\n"
    "📝 موضوع: {subject}\n\n"
    "پیام خود را بنویسید. می‌توانید تصویر، ویدیو یا فایل (همراه با توضیح) هم ارسال کنید."
)
TICKET_REPLY_SENT = (
    "✅ <b>پیام شما ثبت شد</b>\n\n"
    "پیام به تیکت #{id} اضافه شد و برای تیم پشتیبانی ارسال شد.\n"
    "پاسخ در همین ربات به دستتان می‌رسد 🙏"
)
TICKET_THREAD_SENT = "✅ پیام شما به تیکت #{id} اضافه شد و برای پشتیبانی ارسال شد."
TICKET_IS_CLOSED = "🔒 <b>تیکت #{id} بسته شده است</b>\n\nبرای پیگیری، لطفاً یک تیکت جدید ثبت کنید."
TICKET_CLOSE_CONFIRM = (
    "🔒 <b>بستن تیکت #{id}</b>\n\n"
    "آیا از بستن این تیکت مطمئن هستید؟\n"
    "پس از بستن، امکان ارسال پیام در این تیکت وجود ندارد."
)
TICKET_CLOSED_BY_USER = "🔒 <b>تیکت #{id} بسته شد</b>\n\nاز اینکه با ما در ارتباط بودید سپاسگزاریم 🌹"
TICKET_ALREADY_CLOSED = "این تیکت قبلاً بسته شده است."
TICKET_NOT_FOUND = "❗️ این تیکت یافت نشد."

# ---- delivered to the user by the support team ----
SUPPORT_REPLY = "📩 <b>پاسخ پشتیبانی — تیکت #{id}</b>\n📝 موضوع: {subject}"
SUPPORT_REPLY_HINT = "\n\n<i>💬 برای پاسخ، روی همین پیام Reply بزنید.</i>"
TICKET_CLOSED_BY_ADMIN = (
    "🔒 <b>تیکت #{id} توسط پشتیبانی بسته شد</b>\n"
    "📝 موضوع: {subject}\n\n"
    "اگر مشکل همچنان پابرجاست، می‌توانید تیکت جدیدی ثبت کنید 🙏"
)
TICKET_REOPENED_USER = (
    "🔓 <b>تیکت #{id} دوباره باز شد</b>\n"
    "📝 موضوع: {subject}\n\n"
    "برای ادامه‌ی گفتگو، روی همین پیام Reply بزنید."
)

# =====================================================================================
# Tickets (admin side: notifications in the support group / admin PMs)
# =====================================================================================
ADMIN_TICKET_NEW = "🎟 <b>تیکت جدید #{id}</b>\n\n{header}"
ADMIN_TICKET_FOLLOWUP = "💬 <b>پیام جدید کاربر — تیکت #{id}</b>\n\n{header}"
ADMIN_TICKET_AI = "🤖 <b>تیکت جدید از پشتیبان هوشمند — #{id}</b>\n\n{header}"
ADMIN_TICKET_HEADER = (
    "🏢 دپارتمان: <b>{department}</b>\n"
    "{badge} اولویت: <b>{priority}</b>\n"
    "👤 کاربر: {name}\n"
    "🆔 شناسه: <code>{user_id}</code>\n"
    "📝 موضوع: {subject}\n"
    "🕐 زمان: {time}"
)
ADMIN_TICKET_BODY = "\n\n💬 <b>متن پیام:</b>\n{body}"
ADMIN_TICKET_HINT = "\n\n<i>↩️ برای پاسخ، روی همین پیام Reply بزنید.</i>"
ADMIN_USER_CLOSED = "🔒 <b>کاربر تیکت #{id} را بست</b>\n📝 موضوع: {subject}"
ADMIN_CLOSED_NOTE = "🔒 تیکت #{id} توسط {admin} بسته شد."
ADMIN_REOPENED_NOTE = "🔓 تیکت #{id} توسط {admin} بازگشایی شد."
ADMIN_REPLY_ASK = (
    "✍️ <b>پاسخ به تیکت #{id}</b>\n"
    "👤 کاربر: {name}\n"
    "📝 موضوع: {subject}\n\n"
    "پاسخ خود را بنویسید (متن، تصویر، ویدیو یا فایل)."
)
ADMIN_REPLY_ASK_GROUP = "\n<i>در گروه، پاسخ را روی همین پیام Reply کنید.</i>"
ADMIN_REPLY_SENT = "✅ پاسخ برای کاربر ارسال شد — تیکت #{id}"
ADMIN_REPLY_FAILED = (
    "⚠️ پاسخ در تیکت #{id} ثبت شد، اما به کاربر تحویل نشد (احتمالاً ربات را مسدود کرده است)."
)
ADMIN_TICKET_IS_CLOSED = "🔒 تیکت #{id} بسته است. برای ارسال پاسخ ابتدا آن را بازگشایی کنید."
ADMIN_UNSUPPORTED = (
    "❗️ این نوع پیام قابل ارسال برای کاربر نیست.\n"
    "لطفاً متن، تصویر، ویدیو، فایل، گیف یا پیام صوتی بفرستید."
)
ADMIN_CLOSED_ALERT = "🔒 تیکت #{id} بسته شد و به کاربر اطلاع داده شد."
ADMIN_REOPENED_ALERT = "🔓 تیکت #{id} بازگشایی شد."
ADMIN_ALREADY_OPEN = "این تیکت هم‌اکنون باز است."
ADMIN_REPLY_CANCELLED = "❌ ارسال پاسخ لغو شد."

# ---- admin panel ----
ADMIN_TICKETS_HOME = (
    "🎟 <b>مدیریت تیکت‌ها</b>\n\n"
    "🟡 در انتظار پاسخ: <b>{open}</b>\n"
    "🟢 پاسخ داده شده: <b>{answered}</b>\n"
    "⚪️ بسته شده: <b>{closed}</b>\n\n"
    "{section}"
)
ADMIN_TICKETS_SECTION = {
    "open": "📌 تیکت‌های در انتظار پاسخ (به ترتیب اولویت و قدمت):",
    "answered": "📌 تیکت‌های پاسخ داده شده (جدیدترین اول):",
    "closed": "📌 تیکت‌های بسته شده (جدیدترین اول):",
}
ADMIN_TICKETS_EMPTY = "\n\n✨ تیکتی در این بخش وجود ندارد."
ADMIN_TICKET_VIEW = (
    "🎟 <b>تیکت #{id}</b>\n\n"
    "🏢 دپارتمان: <b>{department}</b>\n"
    "👤 کاربر: {name}\n"
    "🆔 شناسه: <code>{user_id}</code>\n"
    "📝 موضوع: <b>{subject}</b>\n"
    "{badge} اولویت: {priority}\n"
    "{status_icon} وضعیت: {status}\n"
    "📅 تاریخ ثبت: {created}\n"
    "🔄 آخرین به‌روزرسانی: {updated}{closed}\n"
    "💬 تعداد پیام‌ها: {count}\n\n"
    "<b>آخرین پیام‌ها:</b>\n"
    "{transcript}"
)
ADMIN_TICKET_CLOSED_AT = "\n🔒 تاریخ بستن: {closed}"
ADMIN_NOTICE_SENT = "✅ پاسخ شما برای کاربر ارسال شد.\n\n"
ADMIN_NOTICE_FAILED = "⚠️ پاسخ ثبت شد، اما به کاربر تحویل نشد (احتمالاً ربات را مسدود کرده است).\n\n"
ADMIN_NOTICE_CLOSED = "🔒 تیکت بسته شد و به کاربر اطلاع داده شد.\n\n"
ADMIN_NOTICE_REOPENED = "🔓 تیکت بازگشایی شد و به کاربر اطلاع داده شد.\n\n"

# =====================================================================================
# AI support (user)
# =====================================================================================
AI_HOME = (
    "🤖 <b>پشتیبانی هوشمند</b>\n\n"
    "سؤال‌های خود درباره‌ی خرید، تمدید، قیمت‌ها، اتصال کانفیگ، سرور مجازی و دامنه را بپرسید "
    "و در چند ثانیه پاسخ بگیرید ⚡️\n\n"
    "{quota}"
)
AI_QUOTA = "📊 سهمیه‌ی امروز شما: <b>{left}</b> از {limit} پیام"
AI_QUOTA_UNLIMITED = "📊 سهمیه‌ی امروز شما: <b>نامحدود</b>"
AI_DISABLED = (
    "🤖 <b>پشتیبانی هوشمند</b>\n\n"
    "پشتیبانی هوشمند در حال حاضر فعال نیست 🙏\n"
    "برای ارتباط با تیم پشتیبانی از سیستم تیکت استفاده کنید؛ پاسخ در همین ربات برایتان ارسال می‌شود."
)
AI_CHAT_START = (
    "💬 <b>چت جدید با پشتیبان هوشمند</b>\n\n"
    "سؤالت رو بنویس… 👇\n\n"
    "مثلاً:\n"
    "• «قیمت سرویس‌های یک‌ماهه چنده؟»\n"
    "• «کانفیگ روی آیفون وصل نمی‌شه، چی کار کنم؟»\n\n"
    "<i>🔐 هرگز رمز عبور یا اطلاعات کارت بانکی خود را در چت ارسال نکنید.</i>"
)
AI_CHAT_RESUME = "💬 <b>ادامه‌ی گفتگو: {title}</b>\n\nسؤال بعدی‌ات رو بنویس… 👇"
AI_TEXT_ONLY = "📝 پشتیبان هوشمند فعلاً فقط پیام متنی را پشتیبانی می‌کند. لطفاً سؤال خود را به‌صورت متن بنویسید."
AI_TOO_LONG = "❗️ پیام شما خیلی طولانی است. لطفاً سؤال را کوتاه‌تر بنویسید (حداکثر {max} کاراکتر)."
AI_LIMIT_REACHED = (
    "⏳ <b>سهمیه‌ی امروز تمام شد</b>\n\n"
    "سقف {limit} پیام روزانه‌ی پشتیبان هوشمند برای امروز به پایان رسیده است. فردا دوباره در خدمتتان هستیم 🙏\n"
    "در صورت نیاز فوری، از سیستم تیکت استفاده کنید."
)
AI_ERROR = (
    "⚠️ <b>پشتیبان هوشمند در حال حاضر پاسخگو نیست</b>\n\n"
    "لطفاً چند دقیقه‌ی دیگر دوباره امتحان کنید یا با پشتیبان انسانی گفتگو کنید.\n"
    "<i>این پیام از سهمیه‌ی روزانه‌ی شما کسر نشد.</i>"
)
AI_BUSY = "⏳ لطفاً صبر کنید تا پاسخ پیام قبلی آماده شود."
AI_EMPTY_ANSWER = (
    "متأسفانه نتوانستم پاسخ مناسبی آماده کنم. لطفاً سؤال را دقیق‌تر بپرسید یا با پشتیبان انسانی گفتگو کنید."
)
AI_TICKET_FALLBACK = "✅ تیکت #{id} برای شما ثبت شد و پاسخ کارشناسان در همین ربات ارسال می‌شود."
AI_ESCALATED = (
    "✅ <b>گفتگو به پشتیبان انسانی ارجاع شد</b>\n\n"
    "🎟 تیکت #{id} ثبت شد و خلاصه‌ی گفتگو برای کارشناسان ارسال شد.\n"
    "پاسخ در همین ربات برایتان ارسال می‌شود 🙏"
)
AI_ALREADY_ESCALATED = (
    "ℹ️ این گفتگو قبلاً در تیکت #{id} برای پشتیبانی ارسال شده است.\n"
    "پاسخ کارشناسان در همین ربات به دستتان می‌رسد 🙏"
)
AI_ESCALATE_EMPTY = "ابتدا سؤال خود را بنویسید، سپس در صورت نیاز با پشتیبان انسانی گفتگو کنید."
AI_CHAT_NOT_FOUND = "این گفتگو یافت نشد."
AI_CHATS = "📝 <b>چت‌های قبلی</b>\n\nبرای مشاهده یا ادامه‌ی هر گفتگو روی آن بزنید:"
AI_CHATS_EMPTY = "📭 <b>هنوز گفتگویی ندارید</b>\n\nبا «شروع چت جدید» اولین سؤال خود را بپرسید."
AI_CHAT_VIEW = "💬 <b>{title}</b>\n📅 {date}{ticket}\n\n{transcript}"
AI_CHAT_VIEW_TICKET = "\n🎟 ارجاع شده به تیکت #{id}"
AI_ROLE_USER = "👤 شما"
AI_ROLE_ASSISTANT = "🤖 پشتیبان"
AI_UNTITLED = "گفتگوی بدون عنوان"

# ---- ticket created from an AI chat ----
AI_TICKET_SUBJECT = "پشتیبان هوشمند: {title}"
AI_TICKET_BODY = "📝 خلاصه: {summary}\n\n— آخرین پیام‌های گفتگو با پشتیبان هوشمند —\n{transcript}"
AI_TICKET_BODY_BUTTON = "کاربر درخواست گفتگو با پشتیبان انسانی داد.\n\n— آخرین پیام‌های گفتگو با پشتیبان هوشمند —\n{transcript}"
AI_TRANSCRIPT_USER = "👤 کاربر: {text}"
AI_TRANSCRIPT_ASSISTANT = "🤖 پشتیبان هوشمند: {text}"

# =====================================================================================
# AI support (admin)
# =====================================================================================
ADMIN_AI_HOME = (
    "🤖 <b>پشتیبانی هوشمند (هوش مصنوعی)</b>\n\n"
    "🔑 کلید API: {key}\n"
    "🧠 مدل: <code>{model}</code>\n"
    "🌐 آدرس API: <code>{base_url}</code>\n"
    "⚡️ وضعیت: {status}\n"
    "📊 سقف روزانه‌ی هر کاربر: {limit}\n"
    "📈 مصرف امروز: <b>{used}</b> پیام از {users} کاربر\n"
    "💬 گفتگوهای امروز: {chats}\n"
    "📚 دانش تکمیلی: {extra}"
)
ADMIN_AI_KEY_SET = "✅ تنظیم شده <code>{masked}</code>"
ADMIN_AI_KEY_FROM_ENV = " (از فایل .env)"
ADMIN_AI_KEY_MISSING = (
    "❌ تنظیم نشده\n"
    "<i>از دکمه‌ی «کلید API 🔑» همین‌جا کلید را ثبت کنید (نیازی به ترمینال نیست).</i>"
)
ADMIN_AI_KEY_ASK = (
    "🔑 <b>کلید API هوش مصنوعی</b>\n\n"
    "کلید را بفرستید. پیام شما بلافاصله پاک و کلید رمزنگاری‌شده ذخیره می‌شود.\n\n"
    "• OpenRouter: از <a href=\"https://openrouter.ai/keys\">openrouter.ai/keys</a> کلید بسازید (با <code>sk-or-</code> شروع می‌شود)\n"
    "• هر سرویس سازگار با OpenAI هم قابل استفاده است؛ کافی است «آدرس API 🌐» را هم تنظیم کنید.\n\n"
    "کلید فعلی: {current}"
)
ADMIN_AI_KEY_INVALID = "❌ کلید نامعتبر است (فاصله یا خط جدید نباید داشته باشد)."
ADMIN_AI_KEY_REJECTED = "❌ سرویس هوش مصنوعی این کلید را نپذیرفت (کد {code}): {message}"
ADMIN_AI_KEY_SAVED = "✅ کلید API ذخیره شد و کار می‌کند.\n\n"
ADMIN_AI_KEY_SAVED_UNCHECKED = "✅ کلید API ذخیره شد، اما بررسی آن ممکن نشد ({error}). با «تست هوش مصنوعی» امتحان کنید.\n\n"
ADMIN_AI_MODEL_ASK = (
    "🧠 <b>مدل هوش مصنوعی</b>\n\n"
    "نام مدل را بفرستید، مثلاً:\n"
    "<code>openrouter/auto</code> (انتخاب خودکار)\n"
    "<code>openai/gpt-4o-mini</code>\n"
    "<code>google/gemini-2.0-flash-001</code>\n"
    "<code>deepseek/deepseek-chat</code>\n\n"
    "فهرست کامل: <a href=\"https://openrouter.ai/models\">openrouter.ai/models</a>\n\n"
    "مدل فعلی: <code>{current}</code>"
)
ADMIN_AI_MODEL_INVALID = "❌ نام مدل نامعتبر است (بدون فاصله، حداکثر ۱۲۰ کاراکتر)."
ADMIN_AI_MODEL_SAVED = "✅ مدل ذخیره شد.\n\n"
ADMIN_AI_BASE_URL_ASK = (
    "🌐 <b>آدرس API</b>\n\n"
    "برای OpenRouter نیازی به تغییر نیست. برای سرویس‌های دیگر سازگار با OpenAI آدرس پایه را بفرستید، مثلاً:\n"
    "<code>https://openrouter.ai/api/v1</code>\n"
    "<code>https://api.openai.com/v1</code>\n\n"
    "آدرس فعلی: <code>{current}</code>"
)
ADMIN_AI_BASE_URL_INVALID = "❌ آدرس نامعتبر است؛ باید با https:// شروع شود."
ADMIN_AI_BASE_URL_SAVED = "✅ آدرس API ذخیره شد.\n\n"
ADMIN_AI_SETTING_RESET_DONE = "🗑 مقدار حذف شد و مقدار پیش‌فرض (فایل .env) استفاده می‌شود.\n\n"
ADMIN_AI_ON = "🟢 فعال"
ADMIN_AI_OFF = "🔴 غیرفعال"
ADMIN_AI_ON_NO_KEY = "🟡 روشن، اما به دلیل نبود کلید API برای کاربران غیرفعال است"
ADMIN_AI_LIMIT_VALUE = "{value} پیام"
ADMIN_AI_UNLIMITED = "نامحدود"
ADMIN_AI_EXTRA_LEN = "{length} کاراکتر"
ADMIN_AI_EXTRA_EMPTY = "ثبت نشده"
ADMIN_AI_TOGGLED_ON = "✅ پشتیبانی هوشمند فعال شد."
ADMIN_AI_TOGGLED_OFF = "⛔️ پشتیبانی هوشمند غیرفعال شد."
ADMIN_AI_LIMIT_ASK = (
    "📊 <b>سقف پیام روزانه</b>\n\n"
    "مقدار فعلی: <b>{current}</b>\n\n"
    "حداکثر تعداد پیامی را که هر کاربر می‌تواند روزانه از پشتیبان هوشمند بپرسد، به‌صورت عدد بفرستید "
    "(بین 1 تا {max}).\n"
    "<i>برای نامحدود عدد 0 را بفرستید. مدیران محدودیتی ندارند.</i>"
)
ADMIN_AI_LIMIT_INVALID = "❗️ لطفاً یک عدد بین 0 تا {max} بفرستید."
ADMIN_AI_LIMIT_SAVED = "✅ سقف روزانه روی {value} تنظیم شد.\n\n"
ADMIN_AI_EXTRA_ASK = (
    "📚 <b>دانش تکمیلی</b>\n\n"
    "اطلاعاتی را که پشتیبان هوشمند باید بداند (قوانین، ساعات کاری، شرایط بازگشت وجه، توضیحات خاص فروشگاه و …) "
    "به‌صورت متن بفرستید. متن جدید جایگزین متن فعلی می‌شود (حداکثر {max} کاراکتر).\n\n"
    "<b>متن فعلی:</b>\n{current}"
)
ADMIN_AI_EXTRA_NONE = "<i>— ثبت نشده —</i>"
ADMIN_AI_EXTRA_TOO_LONG = "❗️ متن حداکثر می‌تواند {max} کاراکتر باشد (متن شما {length} کاراکتر است)."
ADMIN_AI_EXTRA_SAVED = "✅ دانش تکمیلی ذخیره شد.\n\n"
ADMIN_AI_EXTRA_CLEARED = "🗑 دانش تکمیلی پاک شد.\n\n"
ADMIN_AI_TEST_ASK = (
    "🧪 <b>تست هوش مصنوعی</b>\n\n"
    "یک سؤال بنویسید تا پاسخ پشتیبان هوشمند را همراه با میزان مصرف توکن ببینید.\n"
    "<i>در حالت تست تیکتی ثبت نمی‌شود و از سهمیه‌ی کسی کم نمی‌شود.</i>"
)
ADMIN_AI_TEST_NO_KEY = (
    "❌ <b>کلید API تنظیم نشده است</b>\n\n"
    "ابتدا از دکمه‌ی «کلید API 🔑» در همین بخش کلید را ثبت کنید."
)
ADMIN_AI_TEST_USAGE = (
    "🧪 <b>نتیجه‌ی تست</b>\n"
    "🧠 مدل: <code>{model}</code>\n"
    "🔢 توکن‌ها: ورودی {prompt} • خروجی {completion} • مجموع {total}\n"
    "🔁 تعداد درخواست‌ها: {calls}\n"
    "⏱ زمان پاسخ: {seconds} ثانیه{tool}\n\n"
    "<i>سؤال بعدی را بنویسید یا تست را پایان دهید.</i>"
)
ADMIN_AI_TEST_TOOL = "\n🎟 مدل درخواست ثبت تیکت داد (در حالت تست ثبت نشد):\nموضوع: {subject} • اولویت: {priority}"
ADMIN_AI_TEST_ERROR = "⚠️ <b>خطا در ارتباط با OpenRouter</b>\n\n<code>{error}</code>"
ADMIN_AI_KB = (
    "📖 <b>پیش‌نمایش دانش‌نامه</b>\n"
    "<i>این متن به‌صورت زنده از محصولات، قیمت‌ها و تنظیمات ساخته می‌شود ({length} کاراکتر).</i>\n\n"
    "<pre>{body}</pre>{more}"
)
ADMIN_AI_KB_MORE = "\n<i>… و {rest} کاراکتر دیگر؛ برای مشاهده‌ی کامل، فایل را دریافت کنید.</i>"
ADMIN_AI_KB_CAPTION = "📖 دانش‌نامه‌ی کامل پشتیبان هوشمند"

# =====================================================================================
# Tutorials (user)
# =====================================================================================
TUTORIALS = "📚 <b>آموزش‌ها</b>\n\nیک آموزش یا دسته‌بندی انتخاب کنید:"
TUTORIALS_CAT_HEADER = "📁 <b>{title}</b>\n\nیک آموزش انتخاب کنید:"
TUTORIAL_CAT_BTN = "{icon} {title} 📁"
TUTORIALS_CHANNEL_ONLY = "📚 <b>آموزش‌ها</b>"
TUTORIALS_CHANNEL_LINE = "\n\n📢 وارد کانال {channel} بشید و طبق آموزش‌ها پیش برید."
TUTORIALS_CHANNEL_LINK_LINE = "\n\n📢 وارد کانال آموزش‌ها بشید و طبق آموزش‌ها پیش برید."
TUTORIALS_EMPTY = (
    "📚 <b>آموزش‌ها</b>\n\n"
    "هنوز آموزشی منتشر نشده است.\n"
    "به‌زودی آموزش‌های کاربردی در این بخش قرار می‌گیرد 🙏\n\n"
    "💡 در صورت نیاز به راهنمایی، از بخش پشتیبانی کمک بگیرید."
)
TUTORIAL_GONE = "این آموزش دیگر در دسترس نیست."
TUTORIAL_VIEW = "📖 <b>{title}</b>\n\n{text}"
TUTORIAL_TITLE_ONLY = "📖 <b>{title}</b>"

# =====================================================================================
# Tutorials (admin)
# =====================================================================================
ADMIN_TUTORIALS = (
    "📚 <b>مدیریت آموزش‌ها</b>\n\n"
    "📖 تعداد آموزش‌ها: <b>{total}</b> (فعال: {active})\n"
    "📢 کانال آموزش: {channel}\n\n"
    "{hint}"
)
ADMIN_TUTORIALS_HINT = "برای مدیریت هر آموزش روی آن بزنید (به ترتیب نمایش):"
ADMIN_TUTORIALS_EMPTY = "<i>هنوز آموزشی اضافه نشده است. با «افزودن آموزش» اولین آموزش را بسازید.</i>"
ADMIN_CHANNEL_NONE = "تنظیم نشده"
ADMIN_TUTORIAL_VIEW = (
    "📖 <b>{title}</b>\n\n"
    "⚡️ وضعیت: {status}\n"
    "🗂 نوع محتوا: {kind}\n"
    "🔢 جایگاه: {position} از {total}\n"
    "📅 تاریخ ایجاد: {created}\n\n"
    "<b>پیش‌نمایش متن:</b>\n{preview}"
)
ADMIN_TUTORIAL_ACTIVE = "✅ فعال (برای کاربران نمایش داده می‌شود)"
ADMIN_TUTORIAL_INACTIVE = "⛔️ غیرفعال (برای کاربران نمایش داده نمی‌شود)"
ADMIN_TUTORIAL_NO_TEXT = "<i>(بدون متن)</i>"
ADMIN_TUTORIAL_TITLE_ASK = (
    "➕ <b>افزودن آموزش</b>\n\n"
    "<b>مرحله 1 از 2:</b> عنوان آموزش را بفرستید (حداکثر {max} کاراکتر).\n\n"
    "مثال: <i>آموزش اتصال در اندروید</i>"
)
ADMIN_TUTORIAL_TITLE_TOO_LONG = "❗️ عنوان حداکثر می‌تواند {max} کاراکتر باشد (متن شما {length} کاراکتر است)."
ADMIN_TUTORIAL_TITLE_EMPTY = "❗️ عنوان آموزش نمی‌تواند خالی باشد. لطفاً عنوان را به‌صورت متن بفرستید."
ADMIN_TUTORIAL_CONTENT_ASK = (
    "➕ <b>افزودن آموزش</b>\n"
    "📖 عنوان: <b>{title}</b>\n\n"
    "<b>مرحله 2 از 2:</b> محتوای آموزش را بفرستید:\n"
    "• متن (قالب‌بندی مثل بولد و لینک حفظ می‌شود)\n"
    "• یا تصویر، ویدیو، فایل یا گیف همراه با توضیح"
)
ADMIN_TUTORIAL_CONTENT_INVALID = "❗️ فقط متن، تصویر، ویدیو، فایل یا گیف قابل قبول است. لطفاً دوباره بفرستید."
ADMIN_TUTORIAL_CONTENT_EMPTY = "❗️ آموزش متنی نمی‌تواند خالی باشد."
ADMIN_TUTORIAL_CONFIRM = (
    "🧾 <b>تأیید افزودن آموزش</b>\n\n"
    "📖 عنوان: <b>{title}</b>\n"
    "🗂 نوع محتوا: {kind}\n"
    "📝 طول متن: {length} کاراکتر\n\n"
    "در صورت تأیید، آموزش بلافاصله برای کاربران نمایش داده می‌شود."
)
ADMIN_TUTORIAL_SAVED = "✅ آموزش «{title}» اضافه شد.\n\n"
ADMIN_TUTORIAL_DELETE_CONFIRM = (
    "🗑 <b>حذف آموزش</b>\n\n"
    "آیا از حذف آموزش «{title}» مطمئن هستید؟\nاین کار قابل بازگشت نیست."
)
ADMIN_TUTORIAL_DELETED = "🗑 آموزش «{title}» حذف شد.\n\n"
ADMIN_TUTORIAL_MOVED = "جایگاه آموزش تغییر کرد."
ADMIN_TUTORIAL_EDGE = "این آموزش همین حالا در این جایگاه است."
ADMIN_TUTORIAL_FORM_EXPIRED = "⏳ این فرم منقضی شده است؛ لطفاً دوباره شروع کنید."
ADMIN_TUT_CATS = "📁 <b>دسته‌بندی‌های آموزش</b> ({count})\n\nمی‌توانید دسته‌بندی‌هایی مثل V2Ray، OpenVPN و ... بسازید:"
ADMIN_TUT_CATS_EMPTY = "📁 <b>دسته‌بندی‌های آموزش</b>\n\nهنوز دسته‌بندی‌ای ساخته نشده است."
ADMIN_TUT_CAT_VIEW = "📁 <b>{icon} {title}</b>\n\nوضعیت: {status}"
ADMIN_TUT_CAT_ASK_TITLE = "📁 نام دسته‌بندی را ارسال کنید (مثلاً <code>V2Ray</code>):"
ADMIN_TUT_CAT_ASK_ICON = "✨ ایموجی دسته‌بندی را ارسال کنید (مثلاً <code>🚀</code> یا برای پیش‌فرض <code>-</code> بفرستید):"
ADMIN_TUT_CAT_SAVED = "✅ دسته‌بندی «{title}» اضافه شد.\n\n"
ADMIN_TUT_CAT_DELETED = "🗑 دسته‌بندی «{title}» حذف شد.\n\n"
ADMIN_TUT_PICK_CAT = "📁 دسته‌بندی آموزش «<b>{title}</b>» را انتخاب کنید:"
ADMIN_TUT_CAT_LINE = "\n📁 دسته‌بندی: {category}"
ADMIN_CHANNEL_ASK = (
    "📢 <b>کانال آموزش‌ها</b>\n\n"
    "مقدار فعلی: {current}\n\n"
    "آیدی یا لینک کانال را به یکی از شکل‌های زیر بفرستید:\n"
    "• <code>@channel_username</code>\n"
    "• <code>https://t.me/channel_username</code>"
)
ADMIN_CHANNEL_INVALID = (
    "❗️ آدرس کانال معتبر نیست.\n"
    "نمونه‌ی درست: <code>@speed_teach</code> یا <code>https://t.me/speed_teach</code>"
)
ADMIN_CHANNEL_SAVED = "✅ کانال آموزش‌ها روی {channel} تنظیم شد.\n\n"
ADMIN_CHANNEL_CLEARED = "🗑 کانال آموزش‌ها حذف شد.\n\n"
