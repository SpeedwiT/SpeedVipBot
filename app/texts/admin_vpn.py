"""Texts of the admin VPN sections: panels (section='panels') and VPN products (section='vpn').

Every static button label is a BTN_* constant (the admin "button theme" screen lists them).
Owner: feature B3.
"""

from __future__ import annotations

# ============================================================== buttons: panels

BTN_PANEL_ADD = "افزودن پنل ➕"
BTN_PANELS_STATUS = "وضعیت همه پنل‌ها 📊"
BTN_PANEL_TEST = "تست اتصال 🔌"
BTN_PANEL_STATUS = "وضعیت سرور 📊"
BTN_PANEL_EDIT = "ویرایش ✏️"
BTN_PANEL_VIEW = "مشاهده پنل 🔍"
BTN_PANELS_LIST = "لیست پنل‌ها 🖧"
BTN_ENABLE = "فعال کردن ✅"
BTN_DISABLE = "غیرفعال کردن ⛔️"
BTN_DELETE = "حذف 🗑"
BTN_DELETE_CONFIRM = "بله، حذف شود 🗑"
BTN_REFRESH = "بروزرسانی 🔄"
BTN_RETRY = "تلاش مجدد 🔄"

BTN_TYPE_MARZBAN = "Marzban"
BTN_TYPE_XUI = "3x-ui (ثنایی)"
BTN_TYPE_HMPANEL = "HMPanel"
BTN_TYPE_NOVA = "Nova-X Panel (3x-ui + OpenVPN)"
BTN_TYPE_PASARGUARD = "Pasarguard"
BTN_SSL_ON = "فعال (پیشنهادی) 🔒"
BTN_SSL_OFF = "غیرفعال (self-signed) 🔓"

BTN_INBOUNDS_DONE = "تایید انتخاب ✅"
BTN_SELECT_ALL = "انتخاب همه ☑️"
BTN_SELECT_NONE = "حذف همه انتخاب‌ها ⬜️"
BTN_REFETCH = "دریافت مجدد از پنل 🔄"
BTN_MANUAL_INBOUND = "ورود دستی شناسه اینباند ✍️"
BTN_SAVE_WITHOUT_TEST = "ذخیره بدون تست 💾"
BTN_ADD_ANOTHER_ID = "افزودن شناسه دیگر ➕"
BTN_FINISH = "اتمام ✅"
BTN_SAVE_PANEL = "ذخیره پنل 💾"
BTN_SAVE = "ذخیره ✅"
BTN_CLEAR_VALUE = "حذف مقدار فعلی 🗑"

BTN_F_NAME = "نام پنل ✏️"
BTN_F_URL = "آدرس پنل 🌐"
BTN_F_USERNAME = "نام کاربری 👤"
BTN_F_PASSWORD = "رمز عبور 🔑"
BTN_F_TOKEN = "توکن API 🔐"
BTN_F_SUB_URL = "آدرس اشتراک (Sub) 🔗"
BTN_F_SSL_ON = "بررسی SSL: فعال 🔒"
BTN_F_SSL_OFF = "بررسی SSL: غیرفعال 🔓"
BTN_F_INBOUNDS = "اینباندها 📡"
BTN_F_GROUPS = "گروه‌ها 📡"

# ============================================================== buttons: VPN products

BTN_CATEGORIES = "دسته‌بندی‌ها 📂"
BTN_PLANS = "پلن‌ها 📦"
BTN_CUSTOM = "پلن دلخواه ⚙️"
BTN_TEST_ACCOUNT = "اکانت تست 🧪"

BTN_CAT_ADD = "افزودن دسته‌بندی ➕"
BTN_CAT_PLANS = "پلن‌های این دسته 📦"
BTN_CAT_SAVE = "ثبت دسته‌بندی ✅"
BTN_EDIT_TITLE = "ویرایش عنوان ✏️"
BTN_EDIT_ICON = "ویرایش آیکون 🎨"
BTN_EDIT_DESC = "ویرایش توضیحات 📝"
BTN_EDIT_PANEL = "تغییر پنل 🖧"
BTN_NOVA_DELIVERY = "نوع تحویل روی نوا 🧭"
NOVA_DELIVERY_PICK = (
    "🧭 <b>نوع تحویل روی پنل نوا — {title}</b>\n\n"
    "مشخص کنید این پلن روی پنل نوا به چه شکلی تحویل داده شود. گزینه فعلی با 🟢 مشخص است.\n\n"
    "• <b>V2Ray / Xray</b>: کاربر یک اکانت xray دریافت می‌کند (لینک ساب + کانفیگ‌های VLESS/VMess/Trojan/Shadowsocks بسته به اینباندهای انتخاب‌شده).\n"
    "• <b>OpenVPN</b>: کاربر یک اکانت OpenVPN با فایل <code>.ovpn</code> به همراه یوزرنیم و پسوورد دریافت می‌کند. اینباندهای xray این پنل نادیده گرفته می‌شوند.\n"
    "• <b>WireGuard</b>: کاربر یک اکانت xray در حالت WireGuard دریافت می‌کند (پنل نوا باید یک اینباند با پروتکل WireGuard داشته باشد که آن را از لیست اینباندهای پنل انتخاب کنید)."
)
BTN_CAT_TEST_ON = "اکانت تست: فعال ✅"
BTN_CAT_TEST_OFF = "اکانت تست: غیرفعال ❌"
BTN_CAT_FEATURED_ON = "منوی اصلی: نمایش ✅"
BTN_CAT_FEATURED_OFF = "منوی اصلی: عدم نمایش ❌"
# Nova test-account protocol toggles (which protocols the free test may be issued on)
TMODE_LABELS = {"xray": "V2Ray", "openvpn": "OpenVPN", "wireguard": "WireGuard"}
BTN_TMODE_ON = "{name}: مجاز ✅"
BTN_TMODE_OFF = "{name}: غیرمجاز ⚪️"
TMODE_HINT = "پروتکل‌های مجاز برای اکانت تست (فقط پنل نوا) — فقط موارد انتخاب‌شده به کاربر پیشنهاد می‌شود:"
TMODE_MIN_ONE = "حداقل یک پروتکل باید برای اکانت تست مجاز باشد."
BTN_MOVE_UP = "انتقال به بالا 🔼"
BTN_MOVE_DOWN = "انتقال به پایین 🔽"
BTN_NO_PANEL = "بدون پنل (تحویل دستی) ✋"

BTN_PLAN_ADD = "افزودن پلن ➕"
BTN_PLAN_SAVE = "ثبت پلن ✅"
BTN_UNLIMITED = "نامحدود ♾"
BTN_CATEGORY_PANEL = "پنل دسته‌بندی (پیش‌فرض) 📂"
BTN_EDIT_GB = "حجم 📦"
BTN_EDIT_DAYS = "مدت ⏳"
BTN_EDIT_USERS = "تعداد کاربر 👥"
BTN_EDIT_PRICE = "قیمت 💰"
BTN_EDIT_STOCK = "موجودی 🗃"
BTN_EDIT_CATEGORY = "تغییر دسته‌بندی 📂"

BTN_PRICE_GB = "قیمت هر گیگ 💰"
BTN_PRICE_DAY = "قیمت هر روز 📅"
BTN_MIN_GB = "حداقل حجم 🔻"
BTN_MAX_GB = "حداکثر حجم 🔺"
BTN_MIN_DAYS = "حداقل مدت 🔻"
BTN_MAX_DAYS = "حداکثر مدت 🔺"
BTN_CUSTOM_PANEL = "انتخاب پنل 🖧"

BTN_TEST_GB = "حجم اکانت تست 📦"
BTN_TEST_DAYS = "مدت اکانت تست ⏳"
BTN_RESET_USER = "ریست اکانت تست کاربر 🔄"
BTN_RESET_ALL = "ریست برای همه ♻️"
BTN_RESET_CONFIRM = "تایید ریست ✅"

# ============================================================== shared bits

ON = "✅ فعال"
OFF = "⛔️ غیرفعال"
YES = "✅ بله"
NO = "❌ خیر"
NONE = "—"
UNLIMITED = "نامحدود"
SAVED = "✅ ذخیره شد"
DELETED = "🗑 حذف شد"
FORM_EXPIRED = "⌛️ این فرم منقضی شده است؛ لطفاً دوباره شروع کنید."
USE_BUTTONS = "❗️ لطفاً یکی از دکمه‌های زیر را انتخاب کنید."
STEP = "🔹 مرحله {step} از {total}"
CURRENT_VALUE = "مقدار فعلی: {value}"
SECRET_HIDDEN = "•••••••• (ثبت شده)"
SECRET_NOTICE = "🔒 پیام شما بلافاصله از گفتگو پاک می‌شود و مقدار به‌صورت رمزنگاری‌شده ذخیره می‌شود."
CHECKED_AT = "🕒 آخرین بررسی: {time}"

# ============================================================== panels

PANEL_TYPE_NAMES = {"marzban": "Marzban", "xui": "3x-ui (ثنایی)", "pasarguard": "Pasarguard",
                    "hmpanel": "HMPanel", "nova": "Nova-X Panel"}
PANEL_TYPE_SHORT = {"marzban": "Marzban", "xui": "3x-ui", "pasarguard": "Pasarguard",
                    "hmpanel": "HMPanel", "nova": "Nova-X"}

PANELS_TITLE = "🖧 <b>پنل‌های VPN</b>"
PANELS_LIST = (
    PANELS_TITLE + "\n\n"
    "تعداد پنل‌ها: <b>{total}</b> (فعال: {active})\n"
    "اکانت‌های فروخته‌شده روی پنل‌ها ساخته می‌شوند؛ برای مدیریت هر پنل روی آن بزنید:"
)
PANELS_EMPTY = (
    PANELS_TITLE + "\n\n"
    "هنوز هیچ پنلی اضافه نشده است.\n"
    "برای تحویل خودکار اشتراک‌ها، یک پنل Marzban، 3x-ui (ثنایی)، Pasarguard یا HMPanel اضافه کنید 👇"
)

ADD_PANEL_TITLE = "➕ <b>افزودن پنل جدید</b>"
PANEL_ASK_NAME = (
    "یک نام برای این پنل بفرستید.\n"
    "این نام فقط در پنل مدیریت نمایش داده می‌شود (مثلاً: «آلمان 1» یا «سرور اصلی»).\n\n"
    "📌 حداکثر 32 کاراکتر"
)
PANEL_ASK_TYPE = "نوع پنل را انتخاب کنید:"
PANEL_ASK_URL = (
    "آدرس پنل را به‌همراه <code>http://</code> یا <code>https://</code> و پورت بفرستید.\n\n"
    "نمونه‌ها:\n"
    "• Marzban / Pasarguard: <code>https://panel.example.com:8000</code>\n"
    "• 3x-ui: <code>https://panel.example.com:2053/AbCdEf</code>\n\n"
    "⚠️ برای 3x-ui حتماً «مسیر پایه پنل» (Web Base Path) را هم در انتهای آدرس بنویسید؛ "
    "همان آدرسی که صفحه‌ی ورود پنل با آن باز می‌شود."
)
PANEL_ASK_USERNAME = "نام کاربری ادمین پنل را بفرستید:"
PANEL_ASK_PASSWORD = "رمز عبور ادمین پنل را بفرستید:\n\n" + SECRET_NOTICE
PANEL_ASK_TOKEN = (
    "توکن API پنل را بفرستید (اختیاری).\n\n"
    "اگر برای پنل توکن API ساخته‌اید (مثلاً توکن ادمین Marzban یا Pasarguard) آن را بفرستید؛ "
    "در غیر این صورت «رد کردن» را بزنید تا ربات با نام کاربری و رمز وارد شود.\n\n" + SECRET_NOTICE
)
PANEL_ASK_SUB_URL = (
    "آدرس پایه‌ی لینک اشتراک (Sub URL) را بفرستید (اختیاری).\n\n"
    "نمونه: <code>https://sub.example.com:2096/sub</code>\n"
    "اگر رد کنید، از آدرسی که خود پنل برمی‌گرداند استفاده می‌شود."
)
PANEL_ASK_SUB_URL_XUI = (
    "\n\nℹ️ در 3x-ui اگر این مرحله را رد کنید، آدرس لینک اشتراک به‌طور خودکار از تنظیمات اشتراک خود پنل "
    "(Subscription) خوانده می‌شود. فقط اگر لینک اشتراک را پشت دامنه یا پروکسی دیگری منتشر می‌کنید، "
    "آدرس آن را وارد کنید (مثلاً <code>https://domain.com:2096/sub</code>)."
)
PANEL_EDIT_TOKEN = (
    "توکن API جدید را بفرستید.\n"
    "برای ورود با نام کاربری و رمز، «حذف مقدار فعلی» را بزنید.\n\n" + SECRET_NOTICE
)
PANEL_EDIT_SUB_URL = (
    "آدرس پایه‌ی جدید لینک اشتراک (Sub URL) را بفرستید.\n"
    "نمونه: <code>https://sub.example.com:2096/sub</code>"
)
PANEL_ASK_SSL = (
    "بررسی گواهی SSL پنل:\n\n"
    "• <b>فعال</b>: برای پنل‌هایی با گواهی معتبر (پیشنهادی)\n"
    "• <b>غیرفعال</b>: برای گواهی self-signed یا اتصال با آی‌پی"
)
URL_ACCEPTED = "✅ آدرس ثبت شد: <code>{url}</code>"

ERR_NAME = "❗️ نام باید بین 1 تا 32 کاراکتر و در یک خط باشد."
ERR_NAME_TAKEN = "❗️ پنلی با این نام وجود دارد؛ نام دیگری انتخاب کنید."
ERR_URL = (
    "❗️ آدرس معتبر نیست. آدرس باید با <code>http://</code> یا <code>https://</code> شروع شود، "
    "فاصله نداشته باشد و حداکثر 256 کاراکتر باشد."
)
ERR_USERNAME = "❗️ نام کاربری باید بین 1 تا 128 کاراکتر و در یک خط باشد."
ERR_PASSWORD = "❗️ رمز عبور باید بین 1 تا 256 کاراکتر و در یک خط باشد."
ERR_TOKEN = "❗️ توکن معتبر نیست؛ توکن باید بدون فاصله و حداکثر 4096 کاراکتر باشد."
ERR_INBOUND_ID = "❗️ شناسه اینباند باید یک عدد مثبت باشد (مثلاً 1)."
ERR_INBOUND_DUP = "❗️ این شناسه قبلاً اضافه شده است."
ERR_SELECT_ONE = "❗️ برای 3x-ui حداقل یک اینباند را انتخاب کنید."

CONNECTING = "⏳ <b>در حال اتصال به پنل…</b>\n\nلطفاً چند لحظه صبر کنید؛ اطلاعات ورود بررسی و لیست {word}ها دریافت می‌شود."
INBOUNDS_PICK = (
    "✅ <b>اتصال به پنل برقرار شد</b>\n\n"
    "{count} {word} روی پنل پیدا شد.\n"
    "{word}هایی را که اکانت‌های جدید روی آن‌ها ساخته شوند انتخاب کنید (هر بار زدن، انتخاب را تغییر می‌دهد):\n\n"
    "{hint}\n\n"
    "انتخاب‌شده: <b>{selected}</b>"
)
INBOUNDS_HINT_XUI = "📌 حداقل یک اینباند لازم است؛ هر کاربر روی همه‌ی اینباندهای انتخاب‌شده ساخته می‌شود."
INBOUNDS_HINT_ALL = "📌 اگر هیچ موردی انتخاب نشود، همه‌ی {word}های پنل استفاده می‌شوند."
INBOUNDS_EMPTY_XUI = (
    "⚠️ <b>هیچ اینباندی روی پنل پیدا نشد</b>\n\n"
    "ابتدا در پنل 3x-ui یک اینباند بسازید و «دریافت مجدد» را بزنید، یا شناسه‌ی اینباند را دستی وارد کنید."
)
INBOUNDS_TOO_MANY = "\n\n<i>فقط {shown} مورد اول نمایش داده شده است.</i>"
ALL_INBOUNDS = "همه (پیش‌فرض)"
INBOUNDS_MISSING = "⚠️ انتخاب نشده (ساخت اکانت ممکن نیست)"
INBOUNDS_SAVED = "✅ {word}های پنل ذخیره شد"
CONNECT_FAILED = (
    "❌ <b>اتصال به پنل ناموفق بود</b>\n\n"
    "خطا: <code>{error}</code>\n\n"
    "موارد زیر را بررسی کنید:\n"
    "• درستی آدرس و پورت (و مسیر پایه برای 3x-ui)\n"
    "• نام کاربری، رمز عبور یا توکن\n"
    "• باز بودن پورت روی سرور و تنظیم بررسی SSL\n\n"
    "{options}"
)
CONNECT_FAILED_OPTIONS_ADD = (
    "می‌توانید دوباره تلاش کنید یا پنل را بدون تست ذخیره کنید و بعداً از بخش «ویرایش» اطلاعات را اصلاح کنید."
)
CONNECT_FAILED_OPTIONS_XUI = (
    "می‌توانید دوباره تلاش کنید یا شناسه‌ی اینباندها را دستی وارد کنید و پنل را بدون تست ذخیره کنید."
)
CONNECT_FAILED_OPTIONS_HM = (
    "نشانی پنل، نام کاربری و رمز عبور HMPanel را بررسی کنید و دوباره تلاش کنید "
    "(HMPanel کلید API ندارد و ربات با همان نام کاربری و رمز وارد پنل می‌شود)."
)
INBOUNDS_EMPTY_HM = (
    "⚠️ <b>هیچ اینباندی در HMPanel پیدا نشد</b>\n\n"
    "ابتدا در HMPanel سرور 3x-ui را اضافه و همگام‌سازی کنید (اینباندها باید در HMPanel دیده شوند)، "
    "سپس «دریافت مجدد» را بزنید."
)
PANEL_ASK_SUB_URL_HM = (
    "\n\nℹ️ در HMPanel لینک اشتراک خودِ HMPanel (<code>/s/…</code>) به‌طور خودکار تحویل داده می‌شود؛ "
    "فقط اگر برای لینک‌ها دامنه‌ی جداگانه دارید، آدرس پایه را وارد کنید."
)
CONNECT_FAILED_OPTIONS_EDIT = "می‌توانید دوباره تلاش کنید یا به صفحه‌ی پنل برگردید."
MANUAL_ASK = (
    "✍️ <b>ورود دستی شناسه اینباند</b>\n\n"
    "شناسه‌ی عددی (ID) یک اینباند را بفرستید.\n"
    "شناسه را در صفحه‌ی Inbounds پنل 3x-ui، ستون ID ببینید."
)
MANUAL_ADDED = (
    "✅ شناسه <b>{id}</b> اضافه شد.\n\n"
    "شناسه‌های ثبت‌شده: <b>{ids}</b>\n\n"
    "شناسه‌ی دیگری اضافه می‌کنید یا کار تمام است؟"
)

PANEL_SUMMARY = (
    "📋 <b>تأیید اطلاعات پنل</b>\n\n"
    "🏷 نام: <b>{name}</b>\n"
    "🧩 نوع: {type}\n"
    "🌐 آدرس: <code>{url}</code>\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "🔑 رمز عبور: {password}\n"
    "🔐 توکن API: {token}\n"
    "🔗 آدرس اشتراک: {sub_url}\n"
    "🛡 بررسی SSL: {ssl}\n"
    "📡 {word}ها: {inbounds}\n"
    "🔌 اتصال: {tested}\n\n"
    "اگر اطلاعات درست است «ذخیره پنل» را بزنید."
)
TESTED_OK = "✅ با موفقیت تست شد"
TESTED_NO = "⚠️ تست نشده"
PANEL_SAVED = (
    "✅ <b>پنل «{name}» ذخیره شد</b>\n\n"
    "از این پس می‌توانید این پنل را برای دسته‌بندی‌ها و پلن‌ها انتخاب کنید.\n"
    "{hint}"
)
PANEL_SAVED_TEST_HINT = "💡 پیشنهاد می‌شود همین حالا اتصال را تست کنید."

PANEL_DETAIL = (
    "🖧 <b>{name}</b>\n\n"
    "🧩 نوع: {type}\n"
    "🌐 آدرس: <code>{url}</code>\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "🔐 توکن API: {token}\n"
    "🔗 آدرس اشتراک: {sub_url}\n"
    "🛡 بررسی SSL: {ssl}\n"
    "📡 {word}ها: {inbounds}\n"
    "📍 وضعیت: {status}\n\n"
    "👥 اکانت‌های VPN روی این پنل: <b>{active}</b> فعال از {total}\n"
    "📂 دسته‌بندی‌های متصل: {categories} · 📦 پلن‌های متصل: {products}{custom}\n"
    "📅 تاریخ افزودن: {created}"
)
PANEL_IS_CUSTOM = "\n⚙️ پنل «پلن دلخواه» است"
TOKEN_SET = "ثبت شده 🔒"
TOKEN_UNSET = "ندارد"
SSL_ON = "فعال 🔒"
SSL_OFF = "غیرفعال (self-signed) 🔓"
PANEL_ACTIVE = "✅ فعال"
PANEL_INACTIVE = "⛔️ غیرفعال (برای فروش جدید استفاده نمی‌شود)"

TESTING = "⏳ <b>در حال تست اتصال به «{name}»…</b>"
TEST_OK = (
    "✅ <b>اتصال به پنل «{name}» برقرار است</b>\n\n"
    "⏱ زمان پاسخ: {ms} میلی‌ثانیه\n"
    + CHECKED_AT
)
TEST_FAILED = (
    "❌ <b>اتصال به پنل «{name}» ناموفق بود</b>\n\n"
    "خطا: <code>{error}</code>\n\n"
    "آدرس، اطلاعات ورود و تنظیم SSL را از بخش «ویرایش» بررسی کنید.\n"
    + CHECKED_AT
)

PANEL_EDIT_MENU = "✏️ <b>ویرایش پنل «{name}»</b>\n\nکدام مورد را تغییر می‌دهید؟"
PANEL_EDIT_ASK = "✏️ <b>ویرایش {label}</b> — پنل «{name}»\n\n{current}\n\n{question}"
EDIT_CONFIRM = (
    "✏️ <b>تأیید ویرایش {label}</b>\n\n"
    "{subject}"
    "مقدار فعلی: {old}\n"
    "مقدار جدید: <b>{new}</b>\n\n"
    "ذخیره شود؟"
)
PANEL_FIELD_LABELS = {
    "name": "نام",
    "base_url": "آدرس پنل",
    "username": "نام کاربری",
    "password": "رمز عبور",
    "api_token": "توکن API",
    "sub_url": "آدرس اشتراک",
}
SSL_CHANGED = "✅ بررسی SSL {state} شد"
PANEL_ENABLED = "✅ پنل فعال شد"
PANEL_DISABLED = "⛔️ پنل غیرفعال شد؛ فروش جدید روی آن انجام نمی‌شود."

PANEL_DELETE_CONFIRM = (
    "🗑 <b>حذف پنل «{name}»</b>\n\n"
    "آیا مطمئن هستید؟ این کار قابل بازگشت نیست.\n\n"
    "{consequences}"
)
PANEL_DELETE_LINKED = (
    "• {categories} دسته‌بندی و {products} پلن به این پنل متصل‌اند و پس از حذف «بدون پنل» می‌شوند "
    "(تا پنل دیگری برایشان انتخاب کنید، تحویل خودکار انجام نمی‌شود)."
)
PANEL_DELETE_OLD = "• اطلاعات {count} اکانت قدیمی (منقضی/لغوشده) در ربات می‌ماند ولی دیگر به پنلی متصل نیست."
PANEL_DELETE_CUSTOM = "• این پنل برای «پلن دلخواه» انتخاب شده است و این تنظیم خالی می‌شود."
PANEL_DELETE_NOTHING = "• هیچ دسته‌بندی، پلن یا اکانتی به این پنل وابسته نیست."
PANEL_DELETE_BLOCKED = (
    "⛔️ <b>امکان حذف پنل «{name}» وجود ندارد</b>\n\n"
    "{count} سرویس فعال یا در انتظار روی این پنل وجود دارد.\n"
    "برای توقف فروش جدید، پنل را <b>غیرفعال</b> کنید و پس از پایان یا انتقال این سرویس‌ها آن را حذف کنید."
)
PANEL_DELETED = "🗑 پنل «{name}» حذف شد."

# ---- panel status ----
STATUS_LOADING = "⏳ <b>در حال دریافت وضعیت {target}…</b>"
STATUS_TARGET_ALL = "پنل‌ها"
STATUS_ALL_TITLE = "📊 <b>وضعیت پنل‌ها</b>"
STATUS_ALL_EMPTY = STATUS_ALL_TITLE + "\n\nهیچ پنل فعالی وجود ندارد."
STATUS_ALL_FOOTER = "\n🟢 آنلاین: {online} · 🔴 خطا: {failed}{inactive}\n" + CHECKED_AT
STATUS_INACTIVE_NOTE = " · ⛔️ غیرفعال (بررسی نشده): {count}"
STATUS_ROW_OK = (
    "✅ <b>{name}</b> · {type}\n"
    "   🖥 CPU: {cpu} · 🧠 RAM: {ram}\n"
    "   👥 کاربران: {active} فعال از {total} · 🟢 آنلاین: {online}"
)
STATUS_ROW_FAIL = "❌ <b>{name}</b> · {type}\n   ⚠️ {error}"
STATUS_TRUNCATED = "\n…"
STATUS_DETAIL = (
    "📊 <b>وضعیت پنل «{name}»</b>\n\n"
    "📍 وضعیت: ✅ آنلاین · {type}\n"
    "🏷 نسخه: {version}\n"
    "⚙️ هسته (Xray): {core}\n"
    "⏱ آپتایم: {uptime}\n\n"
    "🖥 <b>پردازنده</b> ({cores})\n"
    "<code>{cpu_bar}</code>\n"
    "🧠 <b>حافظه رم</b>: {ram}\n"
    "<code>{ram_bar}</code>\n"
    "💽 <b>دیسک</b>: {disk}\n\n"
    "👥 <b>کاربران پنل</b>\n"
    "کل: {users_total} · فعال: {users_active} · آنلاین: {users_online}\n"
    "📶 ترافیک: ⬆️ {up} · ⬇️ {down}\n"
    "🤖 اکانت‌های ربات روی این پنل: {bot_active} فعال از {bot_total}"
    "{extra}\n\n"
    + CHECKED_AT
)
STATUS_DETAIL_FAIL = (
    "📊 <b>وضعیت پنل «{name}»</b>\n\n"
    "📍 وضعیت: ❌ خطا در ارتباط · {type}\n"
    "⚠️ خطا: <code>{error}</code>\n\n"
    "🤖 اکانت‌های ربات روی این پنل: {bot_active} فعال از {bot_total}\n\n"
    + CHECKED_AT
)
CORE_RUNNING = "✅ در حال اجرا"
CORE_STOPPED = "❌ متوقف"
CORES = "{count} هسته"
UNKNOWN = "نامشخص"
ERR_TIMEOUT = "پاسخی از پنل دریافت نشد (مهلت اتصال تمام شد)"
ERR_UNREACHABLE = "خطای ناشناخته"
UPTIME_DAYS = "{days} روز و {hours} ساعت"
UPTIME_HOURS = "{hours} ساعت و {minutes} دقیقه"
UPTIME_MINUTES = "{minutes} دقیقه"

# ============================================================== VPN products

VPN_HOME = (
    "🔐 <b>محصولات VPN</b>\n\n"
    "📂 دسته‌بندی‌ها: <b>{categories}</b> (فعال: {active_categories})\n"
    "📦 پلن‌ها: <b>{plans}</b> (فعال: {active_plans})\n"
    "⚙️ پلن دلخواه: {custom}\n"
    "🧪 اکانت تست: {test}\n\n"
    "بخش مورد نظر را انتخاب کنید:"
)

# ---- categories ----
CATS_TITLE = "📂 <b>دسته‌بندی‌های VPN</b>"
CATS_LIST = (
    CATS_TITLE + "\n\n"
    "دسته‌بندی‌ها به همین ترتیب به کاربران نمایش داده می‌شوند.\n"
    "برای مدیریت هر دسته‌بندی روی آن بزنید:"
)
CATS_EMPTY = (
    CATS_TITLE + "\n\n"
    "هنوز هیچ دسته‌بندی‌ای ساخته نشده است.\n"
    "برای شروع فروش، ابتدا یک دسته‌بندی (مثلاً «ویژه تانل» یا «اقتصادی») بسازید 👇"
)
CAT_DETAIL = (
    "📂 <b>{title}</b>\n\n"
    "🎨 آیکون: {icon}\n"
    "📝 توضیحات: {description}\n"
    "🖧 پنل: {panel}\n"
    "🧪 اکانت تست: {test}\n"
    "⭐️ نمایش در منوی اصلی: {featured}\n"
    "📍 وضعیت: {status}\n"
    "📦 پلن‌ها: <b>{plans}</b> (فعال: {active_plans})\n"
    "🔢 ترتیب نمایش: {position} از {count}"
)
ADD_CAT_TITLE = "➕ <b>افزودن دسته‌بندی</b>"
CAT_ASK_TITLE = (
    "عنوان دسته‌بندی را بفرستید.\n"
    "نمونه: «ویژه تانل»، «اقتصادی (مستقیم)» یا «گیمینگ»\n\n"
    "📌 حداکثر 32 کاراکتر"
)
CAT_ASK_ICON = "یک ایموجی برای نمایش کنار عنوان دسته‌بندی بفرستید (مثلاً 🚀 یا 🎮) یا «رد کردن» را بزنید:"
CAT_ASK_DESC = (
    "توضیحات دسته‌بندی را بفرستید (اختیاری).\n"
    "این متن هنگام انتخاب دسته‌بندی به کاربر نمایش داده می‌شود (حداکثر 1000 کاراکتر)."
)
CAT_ASK_PANEL = "پنلی را انتخاب کنید که اکانت‌های این دسته‌بندی روی آن ساخته می‌شوند:"
CAT_ASK_PANEL_NONE = "\n\n⚠️ هنوز پنل فعالی ثبت نشده است؛ می‌توانید «بدون پنل» را بزنید و بعداً پنل را تعیین کنید."
CAT_ASK_TEST = "آیا در این دسته‌بندی <b>اکانت تست</b> ارائه شود؟"
CAT_ASK_FEATURED = "آیا این دسته‌بندی به‌صورت یک دکمه‌ی جداگانه در <b>منوی اصلی</b> نمایش داده شود؟"
CAT_SUMMARY = "📋 <b>تأیید اطلاعات دسته‌بندی</b>\n\n{lines}\n\nاگر اطلاعات درست است «ثبت دسته‌بندی» را بزنید."
CAT_WARN_TEST_NO_PANEL = "\n\n⚠️ دسته‌بندی بدون پنل نمی‌تواند اکانت تست بسازد."
CAT_SAVED = "✅ دسته‌بندی «{title}» ثبت شد."
CAT_LABELS = {
    "title": "عنوان",
    "icon": "آیکون",
    "description": "توضیحات",
    "panel_id": "پنل",
    "test_enabled": "اکانت تست",
    "is_featured": "نمایش در منوی اصلی",
}
ERR_CAT_TITLE = "❗️ عنوان باید بین 1 تا 32 کاراکتر و در یک خط باشد."
ERR_CAT_TITLE_TAKEN = "❗️ دسته‌بندی دیگری با همین عنوان وجود دارد."
ERR_ICON = "❗️ فقط یک ایموجی بفرستید (مثلاً 🚀)."
ERR_DESC = "❗️ توضیحات حداکثر می‌تواند 1000 کاراکتر باشد."
CAT_DELETE_CONFIRM = (
    "🗑 <b>حذف دسته‌بندی «{title}»</b>\n\n"
    "آیا مطمئن هستید؟ این کار قابل بازگشت نیست."
)
CAT_DELETE_BLOCKED = (
    "⛔️ <b>امکان حذف دسته‌بندی «{title}» وجود ندارد</b>\n\n"
    "این دسته‌بندی {count} پلن دارد. ابتدا پلن‌های آن را حذف کنید یا از صفحه‌ی هر پلن "
    "«تغییر دسته‌بندی» را بزنید.\n"
    "💡 برای پنهان کردن موقت، کافی است دسته‌بندی را غیرفعال کنید."
)
CAT_DELETED = "🗑 دسته‌بندی «{title}» حذف شد."
MOVED = "✅ جابه‌جا شد"
MOVE_EDGE = "این مورد در همین جهت جابه‌جا نمی‌شود."

# ---- plans ----
PLANS_CATS = "📦 <b>پلن‌های VPN</b>\n\nدسته‌بندی مورد نظر را انتخاب کنید:"
PLANS_NO_CATS = "📦 <b>پلن‌های VPN</b>\n\nهنوز دسته‌بندی‌ای وجود ندارد؛ هر پلن باید داخل یک دسته‌بندی باشد. ابتدا یک دسته‌بندی بسازید 👇"
PLANS_LIST = "📦 <b>پلن‌های «{category}»</b>\n\nتعداد پلن‌ها: <b>{count}</b>\nبرای مدیریت هر پلن روی آن بزنید:"
PLANS_EMPTY = "📦 <b>پلن‌های «{category}»</b>\n\nاین دسته‌بندی هنوز پلنی ندارد. اولین پلن را اضافه کنید 👇"
PLAN_DETAIL = (
    "📦 <b>{title}</b>\n\n"
    "📂 دسته‌بندی: {category}\n"
    "💾 حجم: {gb}\n"
    "⏳ مدت: {days}\n"
    "👥 تعداد کاربر: {users}\n"
    "💰 قیمت: <b>{price}</b>\n"
    "🖧 پنل: {panel}\n"
    "🗃 موجودی: {stock}\n"
    "📝 توضیحات: {description}\n"
    "📍 وضعیت: {status}\n"
    "🛍 فروش: {sold} سرویس"
)
ADD_PLAN_TITLE = "➕ <b>افزودن پلن به «{category}»</b>"
PLAN_ASK_TITLE = (
    "عنوان پلن را بفرستید.\n"
    "پیشنهاد: عنوان کوتاه مثل «20 گیگ» یا «50 گیگ یک ماهه» تا کنار قیمت روی دکمه جا شود.\n\n"
    "📌 حداکثر 32 کاراکتر"
)
PLAN_ASK_GB = "حجم پلن را به <b>گیگابایت</b> بفرستید (مثلاً 20) یا «نامحدود» را بزنید:"
PLAN_ASK_DAYS = "مدت پلن را به <b>روز</b> بفرستید (مثلاً 30) یا «نامحدود» را بزنید:"
PLAN_ASK_USERS = "تعداد کاربر (دستگاه) هم‌زمان را بفرستید (مثلاً 2) یا «نامحدود» را بزنید:"
PLAN_ASK_PRICE = "قیمت پلن را بفرستید (تومانی مثلاً 80,000)." + "\n\n💵 <b>قیمت دلاری:</b> عدد را با علامت $ بفرستید (مثلاً <code>12.5$</code>)؛ قیمت تومانی خودکار با نرخ لحظه‌ای دلار حساب و به‌روز می‌شود.\n🇮🇷 <b>قیمت تومانی ثابت:</b> فقط عدد بفرستید."
PLAN_ASK_PANEL = (
    "پنل این پلن را انتخاب کنید.\n"
    "به‌طور پیش‌فرض اکانت روی پنل دسته‌بندی ساخته می‌شود: <b>{category_panel}</b>"
)
PLAN_ASK_DESC = "توضیحات پلن را بفرستید (اختیاری، حداکثر 1000 کاراکتر):"
PLAN_ASK_STOCK = (
    "موجودی پلن (تعداد قابل فروش) را بفرستید یا «نامحدود» را بزنید.\n"
    "با هر فروش یک واحد کم می‌شود و با رسیدن به صفر، پلن به کاربران نمایش داده نمی‌شود."
)
PLAN_SUMMARY = "📋 <b>تأیید اطلاعات پلن</b>\n\n{lines}\n\nاگر اطلاعات درست است «ثبت پلن» را بزنید."
PLAN_SAVED = "✅ پلن «{title}» ثبت شد."
PLAN_LABELS = {
    "title": "عنوان",
    "category_id": "دسته‌بندی",
    "data_gb": "حجم",
    "days": "مدت",
    "user_limit": "تعداد کاربر",
    "price": "قیمت",
    "panel_id": "پنل",
    "description": "توضیحات",
    "stock": "موجودی",
}
CATEGORY_PANEL_DEFAULT = "پنل دسته‌بندی ({panel})"
NO_PANEL = "بدون پنل (تحویل دستی)"
PANEL_MISSING = "⚠️ پنل حذف‌شده"
DAYS_FMT = "{days} روز"
USERS_FMT = "{users} کاربر"
STOCK_FMT = "{stock} عدد"
ERR_PLAN_TITLE = "❗️ عنوان پلن باید بین 1 تا 32 کاراکتر و در یک خط باشد."
ERR_PLAN_TITLE_TAKEN = "❗️ این دسته‌بندی پلن دیگری با همین عنوان دارد."
ERR_GB = "❗️ حجم باید عددی بین 1 تا 100,000 گیگ باشد (یا «نامحدود» را بزنید)."
ERR_DAYS = "❗️ مدت باید عددی بین 1 تا 3,650 روز باشد (یا «نامحدود» را بزنید)."
ERR_USERS = "❗️ تعداد کاربر باید عددی بین 1 تا 1,000 باشد (یا «نامحدود» را بزنید)."
ERR_PRICE = "❗️ قیمت باید عددی بین 1,000 تا 1,000,000,000 تومان باشد."
ERR_STOCK = "❗️ موجودی باید عددی بین 0 تا 1,000,000 باشد (یا «نامحدود» را بزنید)."
PLAN_DELETE_CONFIRM = (
    "🗑 <b>حذف پلن «{title}»</b>\n\n"
    "آیا مطمئن هستید؟ این کار قابل بازگشت نیست.\n"
    "{sold}"
)
PLAN_DELETE_SOLD = (
    "\n⚠️ {count} سرویس با این پلن فروخته شده است. سرویس‌ها باقی می‌مانند، اما برای تمدید باید پلن دیگری "
    "انتخاب کنند.\n💡 برای توقف فروش بدون حذف، پلن را غیرفعال کنید."
)
PLAN_DELETED = "🗑 پلن «{title}» حذف شد."
CHOOSE_CATEGORY = "دسته‌بندی جدید این پلن را انتخاب کنید:"

# ---- generic edit ----
FIELD_EDIT_ASK = "✏️ <b>ویرایش {label}</b>{subject}\n\n{current}\n\n{question}"
CAT_SUBJECT = "📂 دسته‌بندی: «{title}»"
PLAN_SUBJECT = "📦 پلن: «{title}»"
SETTING_SUBJECT = {"custom": "⚙️ پلن دلخواه", "test": "🧪 اکانت تست"}
NOT_FOUND_ANYMORE = "❗️ این مورد دیگر وجود ندارد."
ERR_PANEL_GONE = "❗️ پنل انتخاب‌شده دیگر وجود ندارد؛ دوباره انتخاب کنید."
ERR_CATEGORY_GONE = "❗️ دسته‌بندی انتخاب‌شده دیگر وجود ندارد."

# ---- custom plan ----
CUSTOM_TITLE = "⚙️ <b>پلن دلخواه</b>"
CUSTOM_SCREEN = (
    CUSTOM_TITLE + "\n\n"
    "کاربر حجم و مدت دلخواه خود را انتخاب می‌کند و قیمت به‌صورت خودکار محاسبه می‌شود.\n\n"
    "📍 وضعیت: {status}\n"
    "💰 قیمت هر گیگ: {per_gb}\n"
    "📅 قیمت هر روز: {per_day}\n"
    "📦 حجم مجاز: {min_gb} تا {max_gb} گیگ\n"
    "⏳ مدت مجاز: {min_days} تا {max_days} روز\n"
    "🖧 پنل: {panel}\n\n"
    "🧮 نمونه قیمت ({sample_gb} گیگ / {sample_days} روز): <b>{sample}</b>"
    "{warning}"
)
CUSTOM_NO_PANEL = "\n\n⚠️ پنلی برای پلن دلخواه انتخاب نشده است؛ سفارش‌ها نیاز به تحویل دستی دارند."
CUSTOM_PANEL_INACTIVE = "\n\n⚠️ پنل انتخاب‌شده غیرفعال است یا حذف شده؛ پنل دیگری انتخاب کنید."
CUSTOM_ENABLED = "✅ پلن دلخواه فعال شد"
CUSTOM_DISABLED = "⛔️ پلن دلخواه غیرفعال شد"
SETTING_LABELS = {
    "vpn_price_per_gb": "قیمت هر گیگ",
    "vpn_price_per_day": "قیمت هر روز",
    "vpn_custom_min_gb": "حداقل حجم",
    "vpn_custom_max_gb": "حداکثر حجم",
    "vpn_custom_min_days": "حداقل مدت",
    "vpn_custom_max_days": "حداکثر مدت",
    "vpn_custom_panel_id": "پنل پلن دلخواه",
    "test_data_gb": "حجم اکانت تست",
    "test_days": "مدت اکانت تست",
}
ASK_PRICE_PER_GB = "قیمت هر گیگابایت را به تومان بفرستید (مثلاً 3,000):"
ASK_PRICE_PER_DAY = "قیمت هر روز را به تومان بفرستید (مثلاً 500). عدد 0 یعنی مدت هزینه‌ای ندارد:"
ASK_MIN_GB = "حداقل حجمی که کاربر می‌تواند انتخاب کند را به گیگ بفرستید (مثلاً 5):"
ASK_MAX_GB = "حداکثر حجمی که کاربر می‌تواند انتخاب کند را به گیگ بفرستید (مثلاً 1000):"
ASK_MIN_DAYS = "حداقل مدتی که کاربر می‌تواند انتخاب کند را به روز بفرستید (مثلاً 7):"
ASK_MAX_DAYS = "حداکثر مدتی که کاربر می‌تواند انتخاب کند را به روز بفرستید (مثلاً 365):"
ASK_CUSTOM_PANEL = "پنلی که اکانت‌های پلن دلخواه روی آن ساخته می‌شوند را انتخاب کنید:"
ERR_UNIT_PRICE = "❗️ قیمت باید عددی بین 0 تا 100,000,000 تومان باشد."
ERR_BOTH_ZERO = "❗️ قیمت هر گیگ و قیمت هر روز نمی‌توانند هر دو صفر باشند."
ERR_RANGE_GB = "❗️ حجم باید عددی بین 1 تا 100,000 گیگ باشد."
ERR_RANGE_DAYS = "❗️ مدت باید عددی بین 1 تا 3,650 روز باشد."
ERR_MIN_LT_MAX = "❗️ حداقل باید کمتر از حداکثر باشد (حداکثر فعلی: {max})."
ERR_MAX_GT_MIN = "❗️ حداکثر باید بیشتر از حداقل باشد (حداقل فعلی: {min})."

# ---- test account ----
TEST_TITLE = "🧪 <b>اکانت تست</b>"
TEST_SCREEN = (
    TEST_TITLE + "\n\n"
    "📍 وضعیت: {status}\n"
    "📦 حجم: {gb}\n"
    "⏳ مدت: {days}\n"
    "📂 دسته‌بندی‌های دارای تست: {categories}\n\n"
    "📊 <b>آمار</b>\n"
    "👤 کاربرانی که تست گرفته‌اند: <b>{used}</b>\n"
    "🧪 اکانت‌های تست ساخته‌شده: {total} (فعال: {active})"
    "{warning}"
)
TEST_NO_CATEGORY = (
    "\n\n⚠️ هیچ دسته‌بندی فعالی اکانت تست ندارد؛ از بخش «دسته‌بندی‌ها» گزینه‌ی «اکانت تست» را برای "
    "دسته‌بندی مورد نظر فعال کنید."
)
TEST_ENABLED_MSG = "✅ اکانت تست فعال شد"
TEST_DISABLED_MSG = "⛔️ اکانت تست غیرفعال شد"
ASK_TEST_GB = (
    "حجم اکانت تست را بفرستید (حداقل 50 مگابایت تا 100 گیگ):\n"
    "• به مگابایت: <code>50مگ</code>، <code>250mb</code>، <code>500مگ</code>\n"
    "• به گیگابایت: <code>0.05</code>، <code>0.5</code>، <code>1</code>، <code>2</code>"
)
ASK_TEST_DAYS = (
    "مدت اکانت تست را بفرستید (حداقل 1 ساعت تا 30 روز):\n"
    "• به ساعت: <code>1ساعت</code>، <code>3h</code>، <code>12ساعت</code>\n"
    "• به روز: <code>0.5</code>، <code>1</code>، <code>3</code>، <code>7</code>"
)
ERR_TEST_GB = "❗️ حجم اکانت تست باید حداقل 50 مگابایت (0.05 گیگ) و حداکثر 100 گیگ باشد. مثال: 50مگ یا 0.5 یا 1"
ERR_TEST_DAYS = "❗️ مدت اکانت تست باید حداقل 1 ساعت و حداکثر 30 روز باشد. مثال: 1ساعت یا 0.5 یا 1"
RESET_ASK = (
    "🔄 <b>ریست اکانت تست کاربر</b>\n\n"
    "شناسه‌ی عددی کاربر را بفرستید یا یک پیام از او را به اینجا فوروارد کنید:"
)
ERR_RESET_INPUT = "❗️ یک شناسه‌ی عددی معتبر بفرستید یا پیامی از کاربر را فوروارد کنید."
ERR_RESET_HIDDEN = (
    "❗️ این کاربر فوروارد پیام‌هایش را مخفی کرده است و شناسه‌اش مشخص نیست؛ لطفاً شناسه‌ی عددی او را بفرستید."
)
ERR_RESET_NOT_FOUND = "❗️ کاربری با شناسه‌ی <code>{id}</code> در ربات پیدا نشد."
ERR_RESET_NOT_USED = "ℹ️ کاربر <b>{name}</b> (<code>{id}</code>) هنوز از اکانت تست استفاده نکرده است؛ شناسه‌ی دیگری بفرستید."
RESET_CONFIRM = (
    "🔄 <b>تأیید ریست اکانت تست</b>\n\n"
    "👤 کاربر: <b>{name}</b>\n"
    "🆔 شناسه: <code>{id}</code>\n\n"
    "با تأیید، این کاربر می‌تواند دوباره یک اکانت تست دریافت کند."
)
RESET_DONE = "✅ اکانت تست کاربر {id} ریست شد"
RESET_USER_NOTICE = "🎁 <b>اکانت تست</b>\n\nامکان دریافت دوباره‌ی اکانت تست برای شما فعال شد. از منوی اصلی «اکانت تست» را بزنید."
RESET_ALL_CONFIRM = (
    "♻️ <b>ریست اکانت تست برای همه</b>\n\n"
    "<b>{count}</b> کاربر قبلاً اکانت تست گرفته‌اند. با تأیید، همه‌ی آن‌ها می‌توانند دوباره اکانت تست "
    "دریافت کنند.\n\n⚠️ این کار قابل بازگشت نیست."
)
RESET_ALL_NONE = "ℹ️ هیچ کاربری تاکنون اکانت تست نگرفته است."
RESET_ALL_DONE = "✅ اکانت تست {count} کاربر ریست شد"

# ---- manual delivery of a VPN order ----
BTN_DELIVER = "📤 تحویل سرویس به خریدار"
DELIVER_ASK = (
    "📤 <b>تحویل سرویس {username} (#{service_id})</b>\n\n"
    "محتوای تحویل را همین‌جا بفرست؛ هر چه بفرستی برای خریدار ارسال می‌شود:\n"
    "• متن کانفیگ (vless/vmess/…)\n"
    "• لینک ساب (Subscription)\n"
    "• عکس QR یا فایل\n\n"
    "برای لغو /cancel را بزن."
)
DELIVER_DONE = "✅ سرویس برای خریدار ارسال و فعال شد."
DELIVER_USER_HEADER = "✅ <b>سرویس شما آماده شد</b>\n\n{body}"
DELIVER_USER_CAPTION = "✅ سرویس شما آماده شد"
DELIVER_NOT_FOUND = "❗️ این سفارش پیدا نشد یا قبلاً تحویل شده است."
DELIVER_SEND_FAILED = "⚠️ ارسال به خریدار ناموفق بود (شاید ربات را بلاک کرده). دوباره تلاش کن."
