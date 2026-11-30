"""Texts of the virtual services shop (Telegram Premium, AI subscriptions, ...) and its admin section."""

from __future__ import annotations

# ---- buttons (themable)
from app.texts.common import BTN_VIRTUAL  # single source of truth (main-menu button)
BTN_VS_BUY = "خرید ✅"
BTN_VS_DISCOUNT = "کد تخفیف 🏷"
BTN_VS_PAY = "پرداخت از کیف پول ✅"
BTN_VS_VIEW_ORDER = "مشاهده سفارش 🔍"
BTN_VS_SUPPORT = "پشتیبانی ☎️"
BTN_VS_GET_FILE = "دریافت مجدد فایل 📄"
FILE_RESENT = "📄 فایل دوباره ارسال شد."
FILE_NONE = "برای این سفارش فایلی ثبت نشده است."

BTN_AVS_CATEGORIES = "دسته‌بندی‌ها و محصولات 🗂"
BTN_AVS_PENDING = "سفارش‌های در انتظار ({count}) ⏳"
BTN_AVS_ALL_ORDERS = "همه سفارش‌ها 📋"
BTN_AVS_ADD_CATEGORY = "افزودن دسته‌بندی ➕"
BTN_AVS_ADD_PRODUCT = "افزودن محصول ➕"
BTN_AVS_EDIT_TITLE = "ویرایش نام ✏️"
BTN_AVS_EDIT_ICON = "ویرایش آیکون 😀"
BTN_AVS_EDIT_DESC = "ویرایش توضیحات 📝"
BTN_AVS_EDIT_PRICE = "ویرایش قیمت 💰"
BTN_AVS_EDIT_DAYS = "ویرایش مدت ⏳"
BTN_AVS_EDIT_PROMPT = "اطلاعات دریافتی از خریدار ❓"
BTN_AVS_EDIT_PHOTO = "عکس محصول 🖼"
BTN_AVS_EDIT_STOCK = "موجودی 📦"
BTN_AVS_PRODUCTS = "محصولات این دسته 🛍"
BTN_AVS_ACTIVATE = "فعال کردن ✅"
BTN_AVS_DEACTIVATE = "غیرفعال کردن ⏸"
BTN_AVS_DELETE = "حذف 🗑"
BTN_AVS_DELETE_OK = "بله، حذف شود 🗑"
BTN_AVS_CONFIRM = "تایید و ذخیره ✅"
BTN_AVS_SKIP = "رد کردن ⏭"
BTN_AVS_CLEAR = "حذف مقدار 🧹"
BTN_AVS_DELIVER = "تحویل سفارش ✅"
BTN_AVS_REJECT = "رد و بازگشت وجه ❌"
BTN_AVS_EDIT_DELIVERY = "ویرایش اطلاعات تحویل ✏️"
BTN_AVS_USER = "کارت کاربر 👤"
BTN_AVS_BACK_SECTION = "بازگشت به خدمات مجازی ⏮"

# ---- user
HOME = "✨ <b>خدمات مجازی</b>\n\nتلگرام پریمیوم، اشتراک هوش مصنوعی و سایر خدمات 👇\nیک دسته را انتخاب کنید:"
HOME_EMPTY = "✨ <b>خدمات مجازی</b>\n\nدر حال حاضر محصولی در این بخش موجود نیست."
CATEGORY = "{icon} <b>{title}</b>\n\n{summary}{description}یکی از گزینه‌ها را انتخاب کنید 👇"
CATEGORY_EMPTY = "{icon} <b>{title}</b>\n\nدر حال حاضر محصولی در این دسته موجود نیست."
BTN_VS_CHEAPEST = "ارزان‌ترین 💰"
BTN_VS_PRICIEST = "گران‌ترین 💎"
BTN_VS_SEARCH = "جست‌وجوی کشور 🔍"
BTN_VS_SEARCH_CLEAR = "نمایش همه 🗂"
VS_PAGE = "{page}/{pages}"
# ---- 3-column table (country · price · status), like a professional virtual-number panel
VS_SUMMARY = "🌍 {total} مورد · 🟢 {available} موجود\n\n"
VS_COL_COUNTRY = "🌍 کشور"
VS_COL_PRICE = "💰 قیمت"
VS_COL_STATUS = "📶 وضعیت"
VS_CELL_IN = "موجود ✅"
VS_CELL_OUT = "ناموجود 🔴"
VS_ASK_SEARCH = "🔍 نام کشور (یا بخشی از آن) را بفرستید:"
VS_SEARCH_EMPTY = "❗️ کشوری با این نام پیدا نشد؛ نام دیگری بفرستید یا «نمایش همه» را بزنید."
VS_SEARCH_RESULT = "🔍 نتایج برای «{query}»:"
PRODUCT_BUTTON = "{title} - {price}"
PRODUCT = (
    "✨ <b>{title}</b>\n\n"
    "💰 قیمت: <b>{price}</b>{usd_line}\n"
    "⏳ مدت: {days}\n"
    "📦 موجودی: {stock}\n"
    "{delivery}"
    "{description}"
    "{discount}"
)
DELIVERY_DEFAULT = "🚚 تحویل: توسط پشتیبانی پس از پرداخت"
DESCRIPTION_BLOCK = "\n\n📝 {description}"
USD_LINE = " ({usd}، با نرخ لحظه‌ای دلار)"
PRICE_AFTER_DISCOUNT = "\n\n{applied}\n💳 مبلغ نهایی: <b>{final}</b>"
DAYS_NONE = "یک‌بار مصرف / بدون انقضا"
DAYS_VALUE = "{days} روز"
STOCK_UNLIMITED = "موجود ✅"
STOCK_VALUE = "{stock} عدد"
STOCK_EMPTY = "ناموجود ❌"
UNAVAILABLE = "❗️ این محصول در حال حاضر قابل خرید نیست."
SOLD_OUT = "❗️ موجودی این محصول تمام شده است."
ASK_INPUT = "✏️ <b>{title}</b>\n\n{prompt}\n\n<i>(حداکثر 300 کاراکتر)</i>"
ERR_INPUT = "❗️ لطفاً پاسخ را به صورت متن و حداکثر 300 کاراکتر ارسال کنید."
CONFIRM = (
    "🧾 <b>پیش‌فاکتور</b>\n\n"
    "✨ محصول: <b>{title}</b>\n"
    "{input_line}"
    "💰 قیمت: {price}\n"
    "{discount_line}"
    "💳 مبلغ قابل پرداخت: <b>{final}</b>\n"
    "👛 موجودی کیف پول: {balance}\n\n"
    "پس از پرداخت، سفارش شما توسط پشتیبانی بررسی و تحویل داده می‌شود."
)
CONFIRM_INPUT_LINE = "📝 اطلاعات شما: <code>{value}</code>\n"
CONFIRM_DISCOUNT_LINE = "🏷 تخفیف ({code}): {amount}\n"
ORDER_EXPIRED = "❗️ این پیش‌فاکتور منقضی شده است؛ لطفاً دوباره اقدام کنید."
PROCESSING = "⏳ درخواست قبلی شما در حال پردازش است؛ لطفاً چند لحظه صبر کنید."
ORDER_REGISTERED = (
    "✅ <b>سفارش شما ثبت شد</b>\n\n"
    "✨ محصول: {title}\n"
    "💰 مبلغ پرداختی: {amount}\n"
    "🧾 شماره فاکتور: <code>{code}</code>\n\n"
    "⏳ سفارش شما در صف تحویل است و پس از تحویل، اطلاعات آن برای شما ارسال می‌شود."
)
ORDER = (
    "✨ <b>{title}</b>\n\n"
    "📌 وضعیت: {status}\n"
    "💰 مبلغ: {price}\n"
    "📅 تاریخ سفارش: {created}\n"
    "{input_line}"
    "{expires_line}"
    "{delivery}"
)
ORDER_INPUT_LINE = "📝 اطلاعات ارسالی: <code>{value}</code>\n"
ORDER_EXPIRES_LINE = "⏳ اعتبار تا: {date}\n"
ORDER_DELIVERY = "\n📦 <b>اطلاعات تحویل:</b>\n{text}"
ORDER_REJECTED = "\n❌ <b>دلیل رد سفارش:</b> {reason}\nمبلغ سفارش به کیف پول شما برگشت داده شد."
ORDER_WAITING = "\n⏳ سفارش شما در صف تحویل است."
NOT_YOURS = "❗️ این سفارش پیدا نشد."
DELIVERED_USER = (
    "🎉 <b>سفارش شما تحویل داده شد</b>\n\n"
    "✨ محصول: {title}\n"
    "{expires_line}"
    "\n📦 <b>اطلاعات تحویل:</b>\n{text}"
)
DELIVERY_UPDATED_USER = "✏️ <b>اطلاعات سفارش «{title}» به‌روز شد</b>\n\n{text}"
REJECTED_USER = (
    "❌ <b>سفارش «{title}» رد شد</b>\n\n"
    "📝 دلیل: {reason}\n"
    "💰 مبلغ {amount} به کیف پول شما برگشت داده شد."
)

# ---- admin notifications
NEW_ORDER = (
    "✨ <b>سفارش جدید خدمات مجازی</b> #{id}\n\n"
    "👤 کاربر: {user}\n"
    "🛍 محصول: {title}\n"
    "{input_line}"
    "💰 مبلغ: {amount}\n"
    "🧾 فاکتور: <code>{code}</code>\n"
    "🕘 زمان: {time}"
)

# ---- admin
SECTION = (
    "✨ <b>خدمات مجازی</b>\n\n"
    "فروش تلگرام پریمیوم، اشتراک هوش مصنوعی و هر خدمت دیگری که پس از پرداخت توسط شما تحویل داده می‌شود.\n\n"
    "🗂 دسته‌بندی‌ها: <b>{categories}</b> · 🛍 محصولات فعال: <b>{products}</b>\n"
    "⏳ سفارش‌های در انتظار: <b>{pending}</b> · ✅ تحویل‌شده: <b>{delivered}</b>\n\n"
    "📱 <b>فروش شماره مجازی تلگرام:</b> یک محصول بسازید (مثلاً «شماره مجازی تلگرام» در یک دسته)، سپس در صفحه‌ی "
    "همان محصول دکمه‌ی «📱 شماره مجازی تلگرام» را روشن کنید؛ خریدار بعد از تحویل شماره، کد ورود را از ربات "
    "درخواست می‌کند و شما کد را می‌فرستید."
)
CATEGORIES = "🗂 <b>دسته‌بندی‌های خدمات مجازی</b>\n\nبرای مدیریت هر دسته روی آن بزنید 👇"
CATEGORIES_EMPTY = "🗂 <b>دسته‌بندی‌های خدمات مجازی</b>\n\nهنوز دسته‌ای ساخته نشده است (مثلاً «تلگرام پریمیوم» یا «هوش مصنوعی»)."
CATEGORY_BUTTON = "{mark}{icon} {title} ({count})"
CATEGORY_CARD = (
    "🗂 <b>{icon} {title}</b>\n\n"
    "📌 وضعیت: {state}\n"
    "🛍 محصولات: {count}\n"
    "📝 توضیحات: {description}"
)
PRODUCTS = "🛍 <b>محصولات «{title}»</b>\n\nبرای مدیریت هر محصول روی آن بزنید 👇"
PRODUCTS_EMPTY = "🛍 <b>محصولات «{title}»</b>\n\nهنوز محصولی در این دسته ثبت نشده است."
PRODUCT_ADMIN_BUTTON = "{mark}{title} · {price}"
PRODUCT_CARD = (
    "🛍 <b>{title}</b>\n\n"
    "🗂 دسته: {category}\n"
    "📌 وضعیت: {state}\n"
    "💰 قیمت: {price}\n"
    "⏳ مدت: {days}\n"
    "📦 موجودی: {stock}\n"
    "{number_type}"
    "❓ اطلاعات دریافتی از خریدار: {prompt}\n"
    "📝 توضیحات: {description}\n"
    "🧾 فروش: {sold} عدد"
)
STATE_ACTIVE = "✅ فعال"
STATE_INACTIVE = "⏸ غیرفعال"
NONE = "—"

ASK_CAT_TITLE = "🗂 نام دسته‌بندی را بنویسید (حداکثر 40 کاراکتر)، مثلاً «تلگرام پریمیوم»:"
ASK_CAT_ICON = "😀 یک ایموجی برای دسته بفرستید (مثلاً ⭐️ یا 🤖) یا «رد کردن» را بزنید:"
ASK_CAT_DESC = "📝 توضیحات دسته را بنویسید (حداکثر 500 کاراکتر) یا «رد کردن» را بزنید:"
CAT_SUMMARY = "🧾 <b>تایید دسته‌بندی</b>\n\n🗂 نام: {icon} {title}\n📝 توضیحات: {description}"
CAT_SAVED = "✅ دسته‌بندی ذخیره شد."
CAT_DELETE_ASK = "🗑 دسته «{title}» حذف شود؟"
CAT_HAS_PRODUCTS = "❗️ این دسته محصول دارد؛ ابتدا محصولاتش را حذف کنید یا دسته را غیرفعال کنید."
CAT_DELETED = "🗑 دسته‌بندی حذف شد."

ASK_PROD_TITLE = "🛍 <b>محصول جدید</b> · مرحله 1 از 5\n\nنام محصول را بنویسید (حداکثر 60 کاراکتر)، مثلاً «تلگرام پریمیوم 3 ماهه»:"
ASK_PROD_PRICE = (
    "🛍 <b>محصول جدید</b> · مرحله 2 از 5\n\n"
    "قیمت را بنویسید:\n"
    "• <b>تومانی ثابت:</b> فقط عدد، مثلاً <code>350000</code>\n"
    "• <b>دلاری (با نرخ لحظه‌ای):</b> با علامت $، مثلاً <code>4.99$</code> — قیمت تومانی خودکار با نرخ دلار به‌روز می‌شود"
)
PRICE_USD = "{usd} (≈ {price} با نرخ لحظه‌ای)"
ASK_PROD_DAYS = (
    "🛍 <b>محصول جدید</b> · مرحله 3 از 5\n\n"
    "مدت اعتبار سرویس را به روز بنویسید (مثلاً 30، 90، 365).\n"
    "برای خدمات یک‌بار مصرف یا بدون انقضا عدد 0 را بفرستید:"
)
ASK_PROD_PROMPT = (
    "🛍 <b>محصول جدید</b> · مرحله 4 از 5\n\n"
    "چه اطلاعاتی باید از خریدار گرفته شود؟ این متن هنگام خرید به خریدار نمایش داده می‌شود.\n"
    "مثلاً: «یوزرنیم تلگرام خود را (با @) ارسال کنید» یا «ایمیل حساب ChatGPT خود را ارسال کنید».\n\n"
    "اگر اطلاعاتی لازم نیست «رد کردن» را بزنید:"
)
ASK_PROD_DESC = "🛍 <b>محصول جدید</b> · مرحله 5 از 6\n\nتوضیحات محصول را بنویسید (حداکثر 1000 کاراکتر) یا «رد کردن» را بزنید:"
ASK_PROD_PHOTO = "🛍 <b>محصول جدید</b> · مرحله 6 از 6\n\nدر صورت نیاز عکس محصول را ارسال کنید یا «رد کردن» را بزنید:"
ERR_PHOTO = "❗️ لطفاً فقط یک عکس ارسال کنید."
PROD_SUMMARY = (
    "🧾 <b>تایید محصول</b>\n\n"
    "🛍 نام: {title}\n"
    "💰 قیمت: {price}\n"
    "⏳ مدت: {days}\n"
    "❓ اطلاعات دریافتی: {prompt}\n"
    "📝 توضیحات: {description}"
)
PROD_SAVED = "✅ محصول ذخیره شد."
PROD_DELETE_ASK = "🗑 محصول «{title}» حذف شود؟ سفارش‌های قبلی باقی می‌مانند."
PROD_DELETED = "🗑 محصول حذف شد."
ASK_EDIT = {
    "title": "✏️ نام جدید محصول را بنویسید (حداکثر 60 کاراکتر):",
    "price": "💰 قیمت جدید را بنویسید: عدد = تومانی ثابت، با $ (مثلاً 4.99$) = دلاری با نرخ لحظه‌ای:",
    "days": "⏳ مدت جدید را به روز بنویسید (0 = بدون انقضا):",
    "prompt": "❓ متن درخواست اطلاعات از خریدار را بنویسید یا «حذف مقدار» را بزنید:",
    "photo": "🖼 عکس جدید محصول را ارسال کنید یا «حذف مقدار» را بزنید:",
    "desc": "📝 توضیحات جدید را بنویسید (حداکثر 1000 کاراکتر) یا «حذف مقدار» را بزنید:",
    "stock": "📦 موجودی را به عدد بنویسید یا «حذف مقدار» را بزنید تا نامحدود شود:",
    "ctitle": "✏️ نام جدید دسته را بنویسید (حداکثر 40 کاراکتر):",
    "cicon": "😀 ایموجی جدید دسته را بفرستید یا «حذف مقدار» را بزنید:",
    "cdesc": "📝 توضیحات جدید دسته را بنویسید (حداکثر 500 کاراکتر) یا «حذف مقدار» را بزنید:",
}
SAVED = "✅ ذخیره شد."
ERR_TITLE = "❗️ نام باید یک‌خطی و حداکثر {max} کاراکتر باشد."
ERR_ICON = "❗️ آیکون باید حداکثر 8 کاراکتر باشد (یک ایموجی)."
ERR_PRICE = "❗️ قیمت باید عددی بین 1,000 تا 1,000,000,000 تومان باشد."
ERR_DAYS = "❗️ مدت باید عددی بین 0 تا 3650 روز باشد."
ERR_STOCK = "❗️ موجودی باید عددی بین 0 تا 1,000,000 باشد."
ERR_LONG = "❗️ متن حداکثر {max} کاراکتر است."
ERR_TEXT = "❗️ لطفاً پاسخ را به صورت متن ارسال کنید."

PENDING = "⏳ <b>سفارش‌های در انتظار تحویل</b>\n\nتعداد: <b>{count}</b>"
PENDING_EMPTY = "⏳ <b>سفارش‌های در انتظار تحویل</b>\n\nسفارشی در انتظار نیست 👌"
ORDER_BUTTON = "#{id} · {title}"
ORDER_CARD = (
    "✨ <b>سفارش خدمات مجازی</b> #{id}\n\n"
    "👤 کاربر: {user}\n"
    "🛍 محصول: {title}\n"
    "📌 وضعیت: {status}\n"
    "💰 مبلغ: {price}\n"
    "🧾 فاکتور: {invoice}\n"
    "📅 ثبت: {created}\n"
    "{input_line}"
    "{expires_line}"
    "{delivery}"
)
ADMIN_DELIVERY = "\n📦 <b>اطلاعات تحویل:</b>\n{text}\n🕘 تحویل: {date}"
ADMIN_REJECTED = "\n❌ <b>رد شده:</b> {reason}"
ASK_DELIVERY = (
    "📦 <b>تحویل سفارش #{id}</b>\n\n"
    "اطلاعات تحویل را بنویسید (مثلاً «پریمیوم روی اکانت شما فعال شد» یا اطلاعات ورود حساب؛ حداکثر 2000 کاراکتر).\n"
    "این متن عیناً برای خریدار ارسال می‌شود.\n\n"
    "📎 در صورت نیاز می‌توانید عکس یا فایل پیوست کنید؛ کافیست همان عکس/فایل را اینجا ارسال کنید "
    "و توضیحات را در «کپشن» آن بنویسید."
)
DELIVERY_FILE_ONLY = "📎 فایل پیوست"
ADMIN_DELIVERY_FILE = "\n📎 فایل پیوست: {kind}"
DELIVERY_FILE_KIND_PHOTO = "📷 عکس"
DELIVERY_FILE_KIND_DOCUMENT = "📄 فایل"
ASK_REJECT = "❌ <b>رد سفارش #{id}</b>\n\nدلیل رد را بنویسید (حداکثر 300 کاراکتر). مبلغ سفارش به کیف پول خریدار برمی‌گردد."
DELIVERED = "✅ سفارش تحویل داده شد و برای خریدار ارسال شد."
DELIVERY_UPDATED = "✅ اطلاعات تحویل به‌روز شد و برای خریدار ارسال شد."
REJECTED = "❌ سفارش رد شد و مبلغ به کیف پول خریدار برگشت."
ALREADY_HANDLED = "ℹ️ این سفارش قبلاً رسیدگی شده است."
ORDER_NOT_FOUND = "❗️ سفارش پیدا نشد."

# ---------------------------------------------------------------------------- virtual numbers
BTN_VS_GET_CODE = "📩 دریافت کد ورود"
BTN_AVS_NUMBER_ON = "📱 شماره مجازی تلگرام: روشن ✅"
BTN_AVS_NUMBER_OFF = "📱 شماره مجازی تلگرام: خاموش"
BTN_AVS_SEND_CODE = "🔑 ارسال کد ورود"
NUMBER_TYPE = "📱 نوع: <b>شماره مجازی {app}</b> (کد ورود توسط پشتیبانی ارسال می‌شود)\n"
NUMBER_TYPE_NONE = "خدمات عادی"
NUMBER_DELIVERY = "🚚 تحویل: شماره پس از پرداخت توسط پشتیبانی تحویل داده می‌شود و کد ورود {app} را هر زمان خواستید با دکمه‌ی «دریافت کد ورود» می‌گیرید"
NUMBER_GUIDE = (
    "\n\n📱 <b>راهنمای ورود به {app}:</b>\n"
    "1️⃣ {app} را باز کنید و شماره‌ی بالا را (با کد کشور) وارد کنید.\n"
    "2️⃣ وقتی {app} کد ورود خواست، دکمه‌ی «📩 دریافت کد ورود» را بزنید.\n"
    "3️⃣ پشتیبانی کد را در همین ربات برای شما می‌فرستد؛ آن را در {app} وارد کنید.\n"
    "⚠️ کد را به هیچ‌کس ندهید."
)
NUMBER_CODES_LINE = "\n\n🔑 آخرین کد ارسال‌شده: <code>{code}</code> ({time})"
NUMBER_CODE_WAITING = "\n\n⏳ درخواست کد ورود ثبت شده؛ کد به‌زودی ارسال می‌شود."
CODE_REQUESTED = "✅ درخواست کد ورود ثبت شد؛ کد به‌زودی در همین ربات برای شما ارسال می‌شود."
CODE_COOLDOWN = "⏳ درخواست قبلی شما ثبت شده است؛ لطفاً یک دقیقه صبر کنید."
CODE_NOT_READY = "❗️ دریافت کد فقط برای شماره‌های تحویل‌شده و فعال امکان‌پذیر است."
ADMIN_CODE_REQUEST = (
    "📩 <b>درخواست کد ورود {app}</b>\n\n"
    "🧾 سفارش #{id} — {title}\n"
    "👤 کاربر: {user}\n"
    "📱 شماره: <code>{number}</code>\n"
    "🕘 زمان: {time}\n\n"
    "کد ورود را از روی شماره بگیرید و با دکمه‌ی زیر برای کاربر بفرستید."
)
ASK_CODE = (
    "🔑 <b>ارسال کد ورود — سفارش #{id}</b>\n\n"
    "📱 شماره: <code>{number}</code>\n\n"
    "کد ورودی را که {app} برای این شماره فرستاده بنویسید (حداکثر 64 کاراکتر). عیناً برای خریدار ارسال می‌شود."
)
CODE_SENT = "✅ کد ورود برای خریدار ارسال شد."
LOGIN_CODE_USER = (
    "🔑 <b>کد ورود {app}</b>\n\n"
    "📱 شماره: <code>{number}</code>\n"
    "🔢 کد: <code>{code}</code>\n\n"
    "کد را در {app} وارد کنید. ⚠️ این کد را به هیچ‌کس ندهید."
)
ADMIN_CODES = "\n\n🔑 <b>کدهای ارسال‌شده:</b>\n{lines}"
ADMIN_CODE_LINE = "• <code>{code}</code> — {time}\n"
ADMIN_CODE_PENDING = "\n\n📩 <b>کاربر منتظر کد ورود است</b> (درخواست: {time})"
ASK_DELIVERY_NUMBER = (
    "📦 <b>تحویل شماره مجازی — سفارش #{id}</b>\n\n"
    "شماره را با کد کشور بفرستید (مثلاً <code>+12025550123</code>). در صورت نیاز توضیح یا رمز دومرحله‌ای را "
    "در خط‌های بعد بنویسید. این متن عیناً برای خریدار ارسال می‌شود."
)
