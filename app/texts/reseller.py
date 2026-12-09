"""Texts of the reseller-panel feature (user screens, admin screens, notifications).

Every static button label is a BTN_* constant (the admin theme catalogue is built from them).
"""

from __future__ import annotations

# ======================================================================= buttons: user
BTN_SHOP = "خرید محصول 🛒"
BTN_MY_ACCOUNTS = "اکانت‌های من 👥"
BTN_INFO = "توضیحات 📝"
BTN_BUY = "خرید 🛒"
BTN_RANDOM_NAME = "اسم رندوم 🎲"
BTN_USER_RANDOM_PASSWORD = "رمز عبور تصادفی 🎲"
BTN_PAY = "تایید و پرداخت ✅"
BTN_LOGIN = "ورود به پنل 🔗"
BTN_RENEW = "تمدید پنل ⏳"
BTN_RENEW_PAY = "تایید و تمدید ✅"
BTN_VIEW_ACCOUNT = "مشاهده اکانت 🔍"
BTN_USAGE = "وضعیت حجم و کاربران 📊"
BTN_USAGE_REFRESH = "به‌روزرسانی 🔄"
BTN_NOVA_TEST = "تست پنل نوا 🧪"

# ======================================================================= buttons: admin
BTN_ADMIN_PRODUCTS = "محصولات 📦"
BTN_ADMIN_PENDING = "تحویل‌های در انتظار 📥"
BTN_ADMIN_ACCOUNTS = "همه اکانت‌ها 📋"
BTN_ADMIN_INFO = "متن توضیحات 📝"
BTN_ADD_PRODUCT = "افزودن محصول ➕"
BTN_UNLIMITED = "نامحدود ♾"
BTN_MANUAL_DELIVERY = "تحویل دستی ✋"
BTN_USE_SUGGESTED = "استفاده از مقدار پیشنهادی ✅"
BTN_SAVE_PRODUCT = "ثبت محصول ✅"
BTN_EDIT_TITLE = "ویرایش نام ✏️"
BTN_EDIT_TRAFFIC = "ویرایش حجم ✏️"
BTN_EDIT_USERS = "ویرایش تعداد کاربر ✏️"
BTN_EDIT_DELIVERY = "ویرایش نحوه تحویل ✏️"
BTN_EDIT_PANEL_TYPE = "ویرایش نوع پنل ✏️"
BTN_EDIT_DAYS = "ویرایش مدت ✏️"
BTN_EDIT_PRICE = "ویرایش قیمت ✏️"
BTN_EDIT_DESCRIPTION = "ویرایش توضیحات ✏️"
BTN_CLEAR_DESCRIPTION = "حذف توضیحات 🗑"
BTN_ACTIVATE = "فعال‌سازی محصول ✅"
BTN_DEACTIVATE = "غیرفعال‌سازی محصول ⛔️"
BTN_DELETE_PRODUCT = "حذف محصول 🗑"
BTN_DELETE_CONFIRM = "بله، حذف شود 🗑"
BTN_DELIVER = "تحویل پنل 💎"
BTN_RETRY_AUTO = "تلاش مجدد خودکار 🔄"
BTN_REJECT = "رد و بازگشت وجه ↩️"
BTN_USE_REQUESTED = "استفاده از نام درخواستی ✅"
BTN_RANDOM_PASSWORD = "ساخت رمز تصادفی 🎲"
BTN_KEEP_CURRENT = "بدون تغییر ⏭"
BTN_CONFIRM_DELIVERY = "تایید و ارسال برای کاربر ✅"
BTN_CONFIRM_REFUND = "تایید و بازگشت وجه ✅"
BTN_SAVE_CHANGES = "ذخیره تغییرات ✅"
BTN_EDIT_CREDENTIALS = "ویرایش اطلاعات ورود ✏️"
BTN_SUSPEND = "تعلیق اکانت ⛔️"
BTN_UNSUSPEND = "رفع تعلیق ✅"
BTN_VIEW_ORDER = "مشاهده سفارش 🔍"
BTN_ADMIN_NOVA_TEST = "تست پنل نوا 🧪"
BTN_NT_TOGGLE_ON = "فعال‌سازی ✅"
BTN_NT_TOGGLE_OFF = "غیرفعال‌سازی ⛔️"
BTN_NT_EDIT_GB = "تغییر حجم 📊"
BTN_NT_EDIT_DAYS = "تغییر مدت ⏳"
BTN_NT_PICK_PANEL = "انتخاب پنل نوا 🖥"
BTN_NT_PANEL_AUTO = "خودکار (اولین پنل نوا) 🔄"

NOVA_TEST_ADMIN_SCREEN = (
    "🧪 <b>تنظیمات تست پنل نوا</b>\n\n"
    "این بخش به‌صورت خودکار برای کاربران یک اکانت پنل نمایندگی تست روی <b>پنل نوا</b> می‌سازد.\n\n"
    "📌 وضعیت: {status}\n"
    "🖥 پنل انتخابی: {panel}\n"
    "📊 حجم تست: {gb}\n"
    "⏳ مدت اعتبار: {days} روز\n"
)
NOVA_TEST_NO_PANEL = "❗️ هیچ پنل نوای فعالی ثبت نشده است. ابتدا در بخش پنل‌ها یک پنل نوا اضافه کنید."
NOVA_TEST_ASK_GB = "📊 حجم تست پنل نوا را به گیگابایت ارسال کنید (برای نامحدود <code>0</code> بفرستید):"
NOVA_TEST_ASK_DAYS = "⏳ مدت اعتبار تست پنل نوا را به روز ارسال کنید (مثلاً <code>1</code>):"
NOVA_TEST_BAD_NUMBER = "❗️ لطفاً یک عدد معتبر ارسال کنید."
NOVA_TEST_PICK_PANEL = "🖥 پنل نوای مورد نظر برای ساخت پنل تست را انتخاب کنید:"
NOVA_TEST_SAVED = "✅ تنظیمات تست پنل نوا ذخیره شد.\n\n"

NOVA_TEST_DISABLED = "ℹ️ در حال حاضر تست پنل نوا غیرفعال است."
NOVA_TEST_ALREADY_USED = "❗️ شما قبلاً از تست پنل نوا استفاده کرده‌اید."
NOVA_TEST_UNAVAILABLE = "❗️ در حال حاضر پنل نوای فعالی برای تست در دسترس نیست."
NOVA_TEST_ASK_USERNAME = (
    "🧪 <b>دریافت پنل تست نوا</b>\n\n"
    "📊 حجم: {gb}\n"
    "⏳ مدت: {days} روز\n\n"
    "لطفاً <b>نام کاربری دلخواه</b> خود را برای ورود به پنل ارسال کنید "
    "(فقط حروف انگلیسی، عدد و <code>_</code>، ۳ تا ۲۴ کاراکتر، شروع با حرف):"
)
NOVA_TEST_USERNAME_TAKEN = "❗️ این نام کاربری قبلاً استفاده شده است؛ لطفاً نام کاربری دیگری ارسال کنید:"
NOVA_TEST_ERR_USERNAME = "❗️ نام کاربری معتبر نیست؛ فقط حروف انگلیسی، عدد و <code>_</code> (۳ تا ۲۴ کاراکتر، شروع با حرف)."
NOVA_TEST_DELIVERED = (
    "🎉 <b>پنل تست نوای شما آماده شد!</b>\n\n"
    "🔗 آدرس ورود: {url}\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "🔑 رمز عبور: <code>{password}</code>\n"
    "📊 حجم: {gb}\n"
    "⏳ مدت: {days} روز (انقضا: {expiry})\n\n"
    "💡 با لمس نام کاربری یا رمز عبور می‌توانید آن را کپی کنید."
)
NOVA_TEST_ADMIN_NOTIFY = (
    "🧪 <b>پنل تست نوای جدید صادر شد</b>\n\n"
    "👤 کاربر: {user} · <code>{user_id}</code>\n"
    "🖥 پنل: {panel}\n"
    "👤 نام کاربری پنل: <code>{username}</code>\n"
    "📊 حجم: {gb} · ⏳ مدت: {days} روز"
)

# ======================================================================= shared values
UNLIMITED = "نامحدود"
USERS_FMT = "{n} کاربر"
DAYS_FMT = "{n} روز"
DELIVERY_AUTO = "تحویل آنی ⚡"
DELIVERY_MANUAL = "تحویل توسط پشتیبانی"
STATUS_PENDING = "⏳ در انتظار تحویل"
NO_VALUE = "—"
PANEL_TYPE_LABELS = {"marzban": "Marzban", "pasarguard": "Pasarguard", "xui": "3x-ui",
                     "hmpanel": "HMPanel", "nova": "Nova-X Panel"}

# ======================================================================= user: menu & shop
HOME = (
    "💎 <b>پنل نمایندگی</b>\n\n"
    "اکانت ادمین پنل خود را بخرید و حجم/کاربر دریافت کنید. سپس از آدرس پنل، آن را مدیریت کنید."
)
SHOP = "🛒 <b>خرید پنل نمایندگی</b>\n\nیکی از محصولات زیر را انتخاب کنید 👇"
SHOP_EMPTY = (
    "📂 <b>محصولی موجود نیست</b>\n\n"
    "در حال حاضر محصول پنل نمایندگی برای فروش موجود نیست.\nلطفاً کمی بعد دوباره سر بزنید."
)
INFO = "📝 <b>توضیحات پنل نمایندگی</b>\n\n{text}"

PRODUCT_DETAILS = (
    "💎 <b>جزئیات محصول</b>\n\n"
    "📦 نام: <b>{title}</b>\n"
    "📊 حجم: {traffic}\n"
    "👥 تعداد کاربر: {users}\n"
    "🖥 نوع پنل: {panel_type}\n"
    "⏳ مدت: {days}\n"
    "🚚 نوع تحویل: {delivery}\n"
    "💰 قیمت: {price}"
)
PRICE_AFTER_DISCOUNT = "\n\n{applied}\n💳 مبلغ قابل پرداخت: <b>{final}</b>"
DESCRIPTION_BLOCK = "\n\n📝 {description}"

USERNAME_PROMPT = (
    "👤 <b>انتخاب نام کاربری پنل</b>\n\n"
    "📦 محصول: {title}\n\n"
    "یک نام کاربری دلخواه برای ورود به پنل ارسال کنید:\n\n"
    "⚠️ نام کاربری باید بدون کاراکترهای اضافه مانند @، فاصله و خط تیره باشد.\n"
    "⚠️ نام کاربری باید انگلیسی باشد، با حرف شروع شود و بین 3 تا 32 کاراکتر باشد.\n\n"
    "🟢 نام‌های کاربری صحیح:\n<code>ali12 | mahdi | ws1_ksdf</code>\n\n"
    "❌ نام‌های کاربری نادرست:\n<code>ali_ | tele@ | _mahdi | محسن</code>"
)
USERNAME_INVALID = "❗️ نام کاربری «{value}» معتبر نیست؛ لطفاً طبق قوانین زیر نام دیگری ارسال کنید."
USERNAME_TAKEN = "❗️ نام کاربری «{value}» قبلاً گرفته شده است؛ لطفاً نام دیگری انتخاب کنید."

CONFIRM = (
    "🧾 <b>پیش‌فاکتور خرید</b>\n\n"
    "📦 محصول: <b>{title}</b>\n"
    "{username_line}"
    "🚚 نوع تحویل: {delivery}\n"
    "💰 قیمت: {price}\n"
    "{discount_line}"
    "💳 مبلغ قابل پرداخت: <b>{final}</b>\n"
    "👛 موجودی کیف پول: {balance}\n\n"
    "با تایید، مبلغ از کیف پول شما کسر می‌شود."
)
CONFIRM_USERNAME_LINE = "👤 نام کاربری: <code>{username}</code>\n"
CONFIRM_PASSWORD_LINE = "🔑 رمز عبور: {password}\n"
CONFIRM_PASSWORD_OWN = "رمز انتخابی شما (بعد از ساخت پنل ارسال می‌شود)"
CONFIRM_PASSWORD_RANDOM = "تصادفی و امن (بعد از ساخت پنل ارسال می‌شود)"
PASSWORD_PROMPT = (
    "🔑 <b>انتخاب رمز عبور پنل</b>\n\n"
    "📦 محصول: {title}\n"
    "👤 نام کاربری: <code>{username}</code>\n\n"
    "رمز عبور دلخواه برای ورود به پنل را ارسال کنید، یا «رمز عبور تصادفی 🎲» را بزنید تا یک رمز امن ساخته شود.\n\n"
    "⚠️ رمز باید بین 8 تا 64 کاراکتر، بدون فاصله و فقط با حروف انگلیسی، عدد و نمادهای <code>!@#$%^&amp;*._-</code> باشد.\n"
    "🔒 پیام شما بلافاصله پاک و رمز به‌صورت رمزنگاری‌شده ذخیره می‌شود."
)
PASSWORD_RULES_STRICT = (
    "\n\n⚠️ این پنل رمز قوی می‌خواهد: حداقل 12 کاراکتر، شامل دست‌کم 2 حرف بزرگ، 2 حرف کوچک، 2 عدد و 1 نماد."
)
PASSWORD_INVALID = "❗️ این رمز عبور معتبر نیست؛ لطفاً طبق قوانین زیر رمز دیگری ارسال کنید."
CONFIRM_DISCOUNT_LINE = "🏷 تخفیف ({code}): {amount}\n"

CREATING = "⏳ <b>در حال ساخت پنل شما...</b>\n\nلطفاً چند لحظه صبر کنید."
ORDER_REGISTERED = (
    "✅ <b>سفارش ثبت شد</b>\n\n"
    "📦 محصول: {title}\n"
    "💳 مبلغ پرداختی: {amount}\n"
    "🧾 کد پیگیری: <code>{code}</code>\n\n"
    "📨 اطلاعات پنل به‌زودی توسط پشتیبانی ارسال می‌شود.\n"
    "پس از تحویل، از بخش «اکانت‌های من» هم می‌توانید آن را ببینید."
)

# Credentials message (automatic delivery, manual delivery, credential updates).
CREDENTIALS = (
    "{title_line}\n\n"
    "📦 محصول: {product}\n"
    "🌐 آدرس پنل: <code>{url}</code>\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "🔑 رمز عبور: <tg-spoiler><code>{password}</code></tg-spoiler>\n"
    "📊 حجم: {traffic}\n"
    "👥 تعداد کاربر: {users}\n"
    "⏳ تاریخ انقضا: {expires}\n"
    "{notes}"
    "{code_line}"
    "\n💡 برای کپی روی هر مورد بزنید. رمز عبور را در جای امنی نگه دارید و در اختیار دیگران قرار ندهید."
)
TITLE_READY = "✅ <b>پنل نمایندگی شما آماده است</b>"
TITLE_DELIVERED = "🎉 <b>پنل نمایندگی شما تحویل داده شد</b>"
TITLE_UPDATED = "🔄 <b>اطلاعات ورود پنل نمایندگی شما به‌روزرسانی شد</b>"
CREDENTIALS_NOTES = "📝 توضیحات: {notes}\n"
CREDENTIALS_CODE = "🧾 کد پیگیری: <code>{code}</code>\n"

ORDER_EXPIRED = "❗️ این پیش‌فاکتور منقضی شده است؛ لطفاً دوباره اقدام کنید."
PRODUCT_UNAVAILABLE = "❗️ این محصول در حال حاضر قابل خرید نیست."
PROCESSING = "⏳ درخواست قبلی شما در حال پردازش است؛ لطفاً چند لحظه صبر کنید."
REFERRAL_REWARD = (
    "🎉 <b>پورسانت زیرمجموعه</b>\n\n"
    "مبلغ <b>{amount}</b> بابت خرید زیرمجموعه‌ی شما به کیف پول‌تان اضافه شد."
)

# ======================================================================= user: accounts
ACCOUNTS = "👥 <b>اکانت‌های من</b>\n\nبرای مشاهده‌ی جزئیات هر پنل روی آن بزنید 👇"
ACCOUNTS_EMPTY = (
    "📂 <b>هنوز پنل نمایندگی ندارید</b>\n\n"
    "برای شروع، از بخش «خرید محصول» یک پنل نمایندگی تهیه کنید."
)
ACCOUNT_VIEW = (
    "💎 <b>جزئیات پنل نمایندگی</b>\n\n"
    "📦 محصول: <b>{title}</b>\n"
    "📍 وضعیت: {status}\n"
    "{body}"
)
VIEW_URL = "🌐 آدرس پنل: <code>{url}</code>\n"
VIEW_USERNAME = "👤 نام کاربری: <code>{username}</code>\n"
VIEW_PASSWORD = "🔑 رمز عبور: <tg-spoiler><code>{password}</code></tg-spoiler>\n"
VIEW_PASSWORD_UNREADABLE = "🔑 رمز عبور: برای دریافت با پشتیبانی تماس بگیرید\n"
VIEW_REQUESTED_USERNAME = "👤 نام کاربری درخواستی: <code>{username}</code>\n"
VIEW_TRAFFIC = "📊 حجم: {traffic}\n"
VIEW_USERS = "👥 تعداد کاربر: {users}\n"
VIEW_NOTES = "📝 توضیحات: {notes}\n"
VIEW_CREATED = "🛍 تاریخ خرید: {date}\n"
VIEW_EXPIRES = "⏳ تاریخ انقضا: {date}\n"
VIEW_DAYS_LEFT = "{date} ({left} روز مانده)"
VIEW_EXPIRED = "{date} (منقضی شده)"
VIEW_PENDING_NOTE = "\n📨 سفارش شما ثبت شده و اطلاعات پنل به‌زودی توسط پشتیبانی ارسال می‌شود."
VIEW_SUSPENDED_NOTE = "\n⛔️ این پنل مسدود شده است؛ برای پیگیری با پشتیبانی تماس بگیرید."

# ======================================================================= user: renewal
RENEW = (
    "⏳ <b>تمدید پنل نمایندگی</b>\n\n"
    "📦 سرویس: <b>{title}</b>\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "📅 انقضای فعلی: {current}\n"
    "➕ مدت تمدید: {days} روز\n"
    "📅 انقضای جدید: {new}\n"
    "💰 قیمت: {price}\n"
    "{discount_line}"
    "💳 مبلغ قابل پرداخت: <b>{final}</b>\n\n"
    "با تایید، مبلغ از کیف پول شما کسر می‌شود."
)
RENEWED = (
    "✅ <b>پنل نمایندگی تمدید شد</b>\n\n"
    "📦 سرویس: {title}\n"
    "📅 تاریخ انقضای جدید: {expires}\n"
    "💳 مبلغ پرداختی: {amount}\n"
    "🧾 کد پیگیری: <code>{code}</code>"
)
RENEW_NOT_ALLOWED = {
    "pending": "⏳ این سفارش هنوز تحویل نشده است و قابل تمدید نیست.",
    "unlimited": "♾ مدت این پنل نامحدود است و نیازی به تمدید ندارد.",
    "no_product": "❗️ محصول این پنل دیگر موجود نیست؛ برای تمدید با پشتیبانی تماس بگیرید.",
    "suspended": "⛔️ این پنل مسدود است؛ برای پیگیری با پشتیبانی تماس بگیرید.",
    "closed": "❌ این سفارش لغو شده است و قابل تمدید نیست.",
}

# ======================================================================= user notifications (admin actions)
USER_REFUNDED = (
    "❌ <b>سفارش پنل نمایندگی لغو شد</b>\n\n"
    "📦 محصول: {title}\n"
    "💰 مبلغ بازگشتی: <b>{amount}</b>\n"
    "🧾 کد پیگیری: <code>{code}</code>\n"
    "📝 علت: {reason}\n\n"
    "مبلغ سفارش به کیف پول شما بازگردانده شد. در صورت نیاز با پشتیبانی در تماس باشید."
)
USER_SUSPENDED = (
    "⛔️ <b>پنل نمایندگی شما مسدود شد</b>\n\n"
    "📦 سرویس: {title}\n\n"
    "برای پیگیری با پشتیبانی تماس بگیرید."
)
USER_UNSUSPENDED = "✅ <b>پنل نمایندگی شما دوباره فعال شد</b>\n\n📦 سرویس: {title}"

# ======================================================================= admin: menu & lists
ADMIN_HOME = (
    "💎 <b>مدیریت پنل نمایندگی</b>\n\n"
    "📦 محصولات: {active} فعال از {total}\n"
    "📥 در انتظار تحویل: <b>{pending}</b>\n"
    "✅ اکانت‌های فعال: {accounts}\n\n"
    "یکی از بخش‌های زیر را انتخاب کنید 👇"
)
ADMIN_PRODUCTS = "📦 <b>محصولات پنل نمایندگی</b>\n\nبرای مدیریت هر محصول روی آن بزنید یا محصول جدیدی اضافه کنید 👇"
ADMIN_PRODUCTS_EMPTY = (
    "📦 <b>محصولات پنل نمایندگی</b>\n\n"
    "هنوز محصولی ثبت نشده است. با دکمه‌ی زیر اولین محصول را اضافه کنید 👇"
)
ADMIN_PRODUCT = (
    "📦 <b>محصول پنل نمایندگی</b>\n\n"
    "🆔 شناسه: <code>{id}</code>\n"
    "📦 نام: <b>{title}</b>\n"
    "📊 حجم: {traffic}\n"
    "👥 تعداد کاربر: {users}\n"
    "🚚 تحویل: {delivery}\n"
    "🖥 نوع پنل: {panel_type}\n"
    "⏳ مدت: {days}\n"
    "💰 قیمت: {price}\n"
    "📍 وضعیت: {status}\n"
    "🛍 فروش: {sold} سفارش\n"
    "📝 توضیحات: {description}"
)
ADMIN_DELIVERY_AUTO = "⚡ خودکار روی «{panel}»"
ADMIN_DELIVERY_AUTO_BROKEN = "⚠️ پنل خودکار غیرفعال یا نامعتبر است (فعلاً دستی)"
ADMIN_DELIVERY_MANUAL = "✋ دستی"
PRODUCT_ACTIVE = "✅ فعال"
PRODUCT_INACTIVE = "⛔️ غیرفعال"
STATE_ACTIVE = PRODUCT_ACTIVE
STATE_INACTIVE = PRODUCT_INACTIVE
PRODUCT_SAVED = "✅ محصول با موفقیت ثبت شد."
PRODUCT_UPDATED = "✅ تغییرات ذخیره شد."
PRODUCT_DELETE_CONFIRM = (
    "🗑 <b>حذف محصول</b>\n\n"
    "آیا از حذف محصول <b>{title}</b> اطمینان دارید؟\n\n"
    "⚠️ پس از حذف، اکانت‌های فروخته‌شده‌ی این محصول دیگر قابل تمدید نیستند. "
    "برای توقف فروش، بهتر است محصول را غیرفعال کنید."
)
PRODUCT_DELETED = "🗑 محصول حذف شد."
PRODUCT_HAS_PENDING = "❗️ این محصول سفارش در انتظار تحویل دارد؛ ابتدا آن‌ها را تحویل یا رد کنید."
PRODUCT_NOT_FOUND = "❗️ این محصول یافت نشد (احتمالاً حذف شده است)."

ADMIN_PENDING = "📥 <b>تحویل‌های در انتظار</b>\n\n{count} سفارش منتظر تحویل است. برای رسیدگی روی هر سفارش بزنید 👇"
ADMIN_PENDING_EMPTY = "📥 <b>تحویل‌های در انتظار</b>\n\n✅ هیچ سفارشی در انتظار تحویل نیست."
ADMIN_ACCOUNTS = "📋 <b>همه اکانت‌های نمایندگی</b>\n\nتعداد کل: {count}\nبرای مدیریت هر اکانت روی آن بزنید 👇"
ADMIN_ACCOUNTS_EMPTY = "📋 <b>همه اکانت‌های نمایندگی</b>\n\nهنوز هیچ پنل نمایندگی فروخته نشده است."

ADMIN_ACCOUNT = (
    "💎 <b>اکانت نمایندگی #{id}</b>\n\n"
    "👤 کاربر: {user}\n"
    "📦 محصول: {title}\n"
    "📍 وضعیت: {status}\n"
    "🚚 تحویل: {delivery}\n"
    "{credentials}"
    "💰 مبلغ پرداختی: {price}\n"
    "🛍 تاریخ خرید: {created}\n"
    "⏳ تاریخ انقضا: {expires}"
)
ADMIN_DELIVERED_AUTO = "⚡ خودکار روی «{panel}» ({date})"
ADMIN_DELIVERED_MANUAL = "✋ دستی توسط <code>{admin}</code> ({date})"
ADMIN_WAITING_AUTO = "⏳ در انتظار (پنل خودکار: «{panel}»)"
ADMIN_WAITING_MANUAL = "⏳ در انتظار تحویل دستی"
ADMIN_REASON_LINE = "📝 یادداشت: {note}\n"
ADMIN_SUSPEND_NOTE = (
    "\n\nℹ️ تعلیق و رفع تعلیق فقط در ربات ثبت می‌شود؛ در صورت نیاز اکانت را روی پنل هم غیرفعال/فعال کنید."
)
ACCOUNT_SUSPENDED = "⛔️ اکانت تعلیق شد و به کاربر اطلاع داده شد."
ACCOUNT_UNSUSPENDED = "✅ تعلیق اکانت برداشته شد و به کاربر اطلاع داده شد."
ACCOUNT_STATE_CHANGED = "ℹ️ وضعیت این اکانت تغییر کرده است؛ اطلاعات به‌روز نمایش داده شد."

# ======================================================================= admin: notifications
NOTIFY_AUTO = (
    "⚡ <b>تحویل خودکار پنل نمایندگی</b>\n\n"
    "🆔 سفارش: #{id}\n"
    "👤 کاربر: {user}\n"
    "📦 محصول: {title}\n"
    "🖥 پنل: {panel}\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "💰 مبلغ: {amount}\n"
    "🧾 کد پیگیری: <code>{code}</code>"
    "\n🕘 زمان: {time}"
)
NOTIFY_MANUAL = (
    "🛒 <b>سفارش جدید پنل نمایندگی</b>\n\n"
    "🆔 سفارش: #{id}\n"
    "👤 کاربر: {user}\n"
    "📦 محصول: {title}\n"
    "📊 حجم: {traffic} | 👥 کاربر: {users} | ⏳ مدت: {days}\n"
    "{requested}"
    "💰 مبلغ پرداختی: {amount}\n"
    "🧾 کد پیگیری: <code>{code}</code>\n\n"
    "⚠️ علت تحویل دستی: {reason}\n\n"
    "برای تحویل، اطلاعات پنل را از دکمه‌ی زیر وارد کنید 👇"
    "\n🕘 زمان: {time}"
)
NOTIFY_RENEWED = (
    "🔄 <b>تمدید پنل نمایندگی</b>\n\n"
    "🆔 اکانت: #{id}\n"
    "👤 کاربر: {user}\n"
    "📦 سرویس: {title}\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "📅 انقضای جدید: {expires}\n"
    "💰 مبلغ: {amount}\n"
    "🧾 کد پیگیری: <code>{code}</code>\n\n"
    "ℹ️ در صورت نیاز، اکانت را روی پنل هم تمدید یا فعال کنید."
)

# Why automatic delivery did not happen (shown to admins).
REASON_MANUAL = "تحویل این محصول دستی است"
REASON_NO_PANEL = "پنلی برای تحویل خودکار تعیین نشده است"
REASON_PANEL_INACTIVE = "پنل «{panel}» غیرفعال است"
REASON_NOT_SUPPORTED = "پنل «{panel}» امکان ساخت اکانت ادمین از طریق API را ندارد"
REASON_USER_EXISTS = "نام کاربری روی پنل تکراری بود (حتی پس از 2 تلاش با نام تصادفی)"
REASON_PANEL_ERROR = "خطای API پنل «{panel}»: <code>{error}</code>"
REASON_TIMEOUT = "پنل «{panel}» در زمان مقرر پاسخ نداد"
REASON_PRODUCT_GONE = "محصول این سفارش حذف شده است"
REASON_INTERNAL = "خطای داخلی هنگام ثبت اطلاعات؛ گزارش در لاگ ربات ثبت شد"

# ======================================================================= admin: deliver / retry / reject
RETRYING = "🔄 <b>در حال تلاش مجدد برای تحویل خودکار...</b>\n\nلطفاً چند لحظه صبر کنید."
RETRY_OK = "✅ <b>تحویل خودکار انجام شد</b>\n\nسفارش #{id} فعال شد و اطلاعات پنل برای کاربر ارسال گردید."
RETRY_FAILED = "⚠️ <b>تحویل خودکار دوباره ناموفق بود</b>\nعلت: {reason}\n\n"
NO_AUTO_PANEL = "❗️ برای این سفارش پنلی جهت تحویل خودکار وجود ندارد."
ALREADY_DELIVERED = "ℹ️ این سفارش قبلاً تحویل داده شده است."
NOT_PENDING = "ℹ️ این سفارش دیگر در انتظار تحویل نیست."
DELIVERY_BUSY = "⏳ تحویل خودکار این سفارش در حال انجام است؛ چند لحظه بعد دوباره امتحان کنید."
FORM_EXPIRED = "❗️ این فرم منقضی شده است؛ لطفاً دوباره شروع کنید."
USER_NOT_NOTIFIED = "\n\n⚠️ ارسال پیام به کاربر ممکن نشد (احتمالاً ربات را مسدود کرده است)."

DELIVER_HEADER = "💎 <b>تحویل پنل نمایندگی</b> — سفارش #{id}\n<i>مرحله {step} از 4</i>\n\n"
EDIT_CRED_HEADER = "✏️ <b>ویرایش اطلاعات ورود</b> — اکانت #{id}\n<i>مرحله {step} از 4</i>\n\n"
DELIVER_URL = "🌐 آدرس ورود به پنل را ارسال کنید:\nمثال: <code>https://panel.example.com:8000/dashboard</code>"
DELIVER_USERNAME = "👤 نام کاربری اکانت ادمین (نماینده) را ارسال کنید:"
DELIVER_PASSWORD = "🔑 رمز عبور اکانت را ارسال کنید:\n🔒 پیام شما بلافاصله پس از دریافت حذف می‌شود."
DELIVER_NOTES = "📝 توضیحات برای کاربر را ارسال کنید (اختیاری)؛\nمثلاً راهنمای ورود یا محدودیت‌های پنل."
SUGGESTED_VALUE = "\n\n💡 مقدار پیشنهادی: <code>{value}</code>"
REQUESTED_USERNAME = "\n\n💡 نام کاربری درخواستی کاربر: <code>{value}</code>"
CURRENT_VALUE = "\n\nمقدار فعلی: <code>{value}</code>\nبرای حفظ مقدار فعلی، «بدون تغییر» را بزنید."
KEEP_HINT = "\n\nبرای حفظ مقدار فعلی، «بدون تغییر» را بزنید."
DELIVER_CONFIRM = (
    "🧾 <b>{title}</b> — #{id}\n\n"
    "👤 کاربر: {user}\n"
    "📦 محصول: {product}\n"
    "🌐 آدرس پنل: <code>{url}</code>\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "🔑 رمز عبور: <tg-spoiler><code>{password}</code></tg-spoiler>\n"
    "📝 توضیحات: {notes}\n\n"
    "{footer}"
)
DELIVER_CONFIRM_TITLE = "تایید تحویل پنل"
EDIT_CONFIRM_TITLE = "تایید ویرایش اطلاعات ورود"
DELIVER_CONFIRM_FOOTER = "با تایید، اطلاعات برای کاربر ارسال و سرویس فعال می‌شود."
EDIT_CONFIRM_FOOTER = "با تایید، اطلاعات جدید ذخیره و برای کاربر ارسال می‌شود."
DELIVERED_OK = "✅ <b>پنل با موفقیت تحویل داده شد</b>\n\nسفارش #{id} فعال شد و اطلاعات برای کاربر ارسال گردید."
CREDENTIALS_SAVED = "✅ <b>اطلاعات ورود به‌روزرسانی شد</b>\n\nاطلاعات جدید اکانت #{id} برای کاربر ارسال گردید."
ERR_URL = "❗️ آدرس معتبر نیست؛ آدرس باید با http:// یا https:// شروع شود و فاصله نداشته باشد."
ERR_ADMIN_USERNAME = "❗️ نام کاربری باید بین 2 تا 64 کاراکتر و بدون فاصله باشد."
ERR_PASSWORD = "❗️ رمز عبور باید بین 4 تا 128 کاراکتر، بدون فاصله و در یک خط باشد."
ERR_NOTES = "❗️ توضیحات حداکثر می‌تواند 1000 کاراکتر باشد."

REJECT_REASON = (
    "↩️ <b>رد سفارش و بازگشت وجه</b> — سفارش #{id}\n\n"
    "📦 محصول: {title}\n"
    "💰 مبلغ قابل بازگشت: {amount}\n\n"
    "📝 علت رد سفارش را بنویسید (برای کاربر ارسال می‌شود):"
)
REJECT_CONFIRM = (
    "🧾 <b>تایید رد سفارش</b> — #{id}\n\n"
    "👤 کاربر: {user}\n"
    "📦 محصول: {title}\n"
    "💰 مبلغ بازگشتی: <b>{amount}</b>\n"
    "📝 علت: {reason}\n\n"
    "با تایید، سفارش لغو و مبلغ به کیف پول کاربر بازگردانده می‌شود."
)
REJECTED_OK = "✅ <b>سفارش #{id} لغو شد</b>\n\nمبلغ {amount} به کیف پول کاربر بازگردانده شد."
ERR_REASON = "❗️ علت باید بین 3 تا 500 کاراکتر باشد."

# ======================================================================= admin: product form
FORM_HEADER = "➕ <b>افزودن محصول نمایندگی</b>\n<i>مرحله {step} از 8</i>\n\n"
EDIT_HEADER = "✏️ <b>ویرایش محصول</b>\n📦 {title}\n\n"
PRODUCT_CURRENT_VALUE = "\n\n📌 مقدار فعلی: {value}"
FORM_TITLE = "📦 نام محصول را ارسال کنید:\nمثال: <code>پنل نمایندگی 500 گیگ</code>"
FORM_TRAFFIC = (
    "📊 حجم کل قابل فروش نماینده را به گیگابایت ارسال کنید (مثلاً 500).\n"
    "برای حجم نامحدود، دکمه‌ی «نامحدود» را بزنید."
)
FORM_USERS = (
    "👥 حداکثر تعداد کاربری که نماینده می‌تواند بسازد را ارسال کنید (مثلاً 100).\n"
    "برای تعداد نامحدود، دکمه‌ی «نامحدود» را بزنید."
)
FORM_DELIVERY = (
    "🚚 نحوه‌ی تحویل را انتخاب کنید:\n\n"
    "⚡ <b>خودکار:</b> اکانت ادمین بلافاصله پس از خرید، از طریق API پنل ساخته و تحویل داده می‌شود.\n"
    "✋ <b>دستی:</b> پس از خرید، یکی از ادمین‌ها اطلاعات پنل را برای کاربر ارسال می‌کند."
)
FORM_DELIVERY_NO_PANELS = (
    "\n\n⚠️ هیچ پنل Marzban، Pasarguard، HMPanel یا Nova فعالی ثبت نشده است؛ فعلاً فقط تحویل دستی امکان‌پذیر است."
)
FORM_PANEL_TYPE = "🖥 نوع پنل را بنویسید (به کاربر نمایش داده می‌شود):\nمثال: <code>Marzban</code>"
FORM_DAYS = (
    "⏳ مدت اعتبار را به روز ارسال کنید (مثلاً 30).\n"
    "برای مدت نامحدود، دکمه‌ی «نامحدود» را بزنید."
)
FORM_PRICE = "💰 قیمت را ارسال کنید (تومانی مثلاً 700000)." + "\n\n💵 <b>قیمت دلاری:</b> عدد را با علامت $ بفرستید (مثلاً <code>12.5$</code>)؛ قیمت تومانی خودکار با نرخ لحظه‌ای دلار حساب و به‌روز می‌شود.\n🇮🇷 <b>قیمت تومانی ثابت:</b> فقط عدد بفرستید."
FORM_DESCRIPTION = (
    "📝 توضیحات محصول را ارسال کنید (اختیاری).\n"
    "این متن در صفحه‌ی جزئیات محصول به کاربر نمایش داده می‌شود و قالب‌بندی آن حفظ می‌شود."
)
FORM_CONFIRM = (
    "🧾 <b>خلاصه‌ی محصول جدید</b>\n\n"
    "📦 نام: <b>{title}</b>\n"
    "📊 حجم: {traffic}\n"
    "👥 تعداد کاربر: {users}\n"
    "🚚 تحویل: {delivery}\n"
    "🖥 نوع پنل: {panel_type}\n"
    "⏳ مدت: {days}\n"
    "💰 قیمت: {price}\n"
    "📝 توضیحات: {description}\n\n"
    "در صورت صحت اطلاعات، محصول را ثبت کنید."
)
ERR_TITLE = "❗️ نام محصول باید بین 2 تا 64 کاراکتر باشد."
ERR_NUMBER = "❗️ لطفاً یک عدد صحیح بین {min} و {max} ارسال کنید."
ERR_PRICE = "❗️ قیمت باید عددی بین 1,000 و 1,000,000,000 تومان باشد."
ERR_PANEL_TYPE = "❗️ نوع پنل باید بین 2 تا 32 کاراکتر باشد."
ERR_DESCRIPTION = "❗️ توضیحات حداکثر می‌تواند 1000 کاراکتر باشد."
ERR_PANEL_GONE = "❗️ این پنل دیگر در دسترس نیست؛ گزینه‌ی دیگری انتخاب کنید."
ERR_CHOOSE_BUTTON = "❗️ لطفاً یکی از گزینه‌های زیر را انتخاب کنید."

# ======================================================================= admin: description text
ADMIN_INFO = (
    "📝 <b>ویرایش متن توضیحات</b>\n\n"
    "متن فعلی:\n\n{text}\n\n"
    "➖➖➖➖➖➖\n"
    "متن جدید را ارسال کنید. قالب‌بندی (بولد، لینک و ...) حفظ می‌شود."
)
INFO_SAVED = "✅ متن توضیحات پنل نمایندگی ذخیره شد."
ERR_INFO = "❗️ متن باید بین 10 تا 3500 کاراکتر باشد."

# ======================================================================= live usage (reseller)
USAGE = (
    "📊 <b>وضعیت پنل نمایندگی</b>\n\n"
    "📦 {title}\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "{state}\n"
    "<b>💾 حجم</b>\n"
    "{traffic}\n"
    "<b>👥 کاربران</b>\n"
    "{users}"
    "{expires}"
    "\n🕘 به‌روزرسانی: {time}"
)
USAGE_STATE_ACTIVE = "🟢 وضعیت: فعال\n"
USAGE_STATE_DISABLED = "🔴 وضعیت: غیرفعال روی پنل\n"
USAGE_TRAFFIC_LIMITED = (
    "• حجم کل: <b>{total}</b>\n"
    "• مصرف‌شده: <b>{used}</b>\n"
    "• باقی‌مانده: <b>{left}</b>\n"
    "{bar} {percent}٪ مصرف شده\n\n"
)
USAGE_TRAFFIC_UNLIMITED = "• حجم کل: <b>نامحدود</b>\n• مصرف‌شده: <b>{used}</b>\n\n"
USAGE_TRAFFIC_UNKNOWN = "• حجم کل: <b>{total}</b>\n• مصرف: پنل اطلاعات مصرف را گزارش نمی‌کند\n\n"
USAGE_USERS_LIMITED = (
    "• ساخته‌شده: <b>{total}</b> از {limit}\n"
    "{active}"
    "• قابل ساخت: <b>{left}</b> کاربر دیگر\n"
)
USAGE_USERS_UNLIMITED = "• ساخته‌شده: <b>{total}</b> (بدون محدودیت)\n{active}"
USAGE_USERS_ACTIVE = "• فعال: <b>{active}</b>\n"
USAGE_USERS_UNKNOWN = "• پنل تعداد کاربران را گزارش نمی‌کند\n"
USAGE_EXPIRES = "\n⏳ انقضا: {date}\n"
USAGE_PLAN_NOTE = "<i>سقف حجم و کاربر طبق پلن خریداری‌شده است.</i>\n"
USAGE_UNAVAILABLE = (
    "📊 <b>وضعیت پنل نمایندگی</b>\n\n"
    "⚠️ در حال حاضر اطلاعات از پنل دریافت نشد؛ چند دقیقه دیگر دوباره امتحان کنید.\n"
    "اگر مشکل ادامه داشت با پشتیبانی تماس بگیرید."
)
USAGE_NOT_FOUND = (
    "📊 <b>وضعیت پنل نمایندگی</b>\n\n"
    "⚠️ اکانت شما روی پنل پیدا نشد؛ لطفاً با پشتیبانی تماس بگیرید."
)
USAGE_NOT_READY = "وضعیت مصرف فقط برای پنل‌هایی که خودکار تحویل شده‌اند نمایش داده می‌شود."
USAGE_LOADING = "⏳ در حال دریافت اطلاعات از پنل..."

# ---- panel ownership transfer (app/handlers/service_transfer.py) ----
BTN_TRANSFER = "🔁 انتقال پنل به کاربر دیگر"
BTN_TRANSFER_CANCEL = "لغو انتقال ✖️"
BTN_TRANSFER_ACCEPT = "بله، تحویل می‌گیرم ✅"
BTN_TRANSFER_DECLINE = "خیر ✖️"
BTN_TRANSFER_VIEW = "مشاهده پنل 👁"
TRANSFER_START = (
    "🔁 <b>انتقال پنل نمایندگی</b>\n\n"
    "📦 {title}\n\n"
    "این کد یک‌بارمصرف را به کاربری که می‌خواهی پنل را دریافت کند بده (۳۰ دقیقه معتبر):\n\n"
    "<code>{code}</code>\n\n"
    "او باید همین ربات را باز کند و این کد را بفرستد. بعد از تأیید او، پنل به سرویس‌های او منتقل می‌شود "
    "و از لیست سرویس‌های شما حذف می‌شود.\n\n"
    "⚠️ تا وقتی او تأیید نکرده، چیزی تغییر نمی‌کند."
)
TRANSFER_CANCELLED = "✖️ انتقال پنل لغو شد."
TRANSFER_CLAIM_CONFIRM = (
    "🔁 <b>دریافت پنل نمایندگی</b>\n\n"
    "یک پنل نمایندگی به شما منتقل می‌شود و در «سرویس‌های من» ثبت خواهد شد.\n\n"
    "تحویل می‌گیری؟"
)
TRANSFER_DONE_NEW = "✅ پنل نمایندگی به شما منتقل شد و در «سرویس‌های من» ثبت شد."
TRANSFER_DONE_OLD = "ℹ️ پنل نمایندگی شما به کاربر دیگری منتقل شد و دیگر در سرویس‌های شما نیست."
TRANSFER_EXPIRED = "⌛️ این کد انتقال نامعتبر یا منقضی شده است. از صاحب پنل بخواه کد تازه بسازد."
TRANSFER_NOT_OWNER = "❗️ این پنل متعلق به شما نیست."
