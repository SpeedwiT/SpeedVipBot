"""VPN shop texts (Persian): buy flow, custom plan, test account, service view, renewals, jobs.

Every static button label is a BTN_* constant (the admin can re-theme each one).
"""

from __future__ import annotations

# ---------------------------------------------------------------- buttons
BTN_CUSTOM_PLAN = "پلن دلخواه ⚙️"
BTN_BUY = "خرید 🛒"
BTN_GIFT = "هدیه به دیگری 🎁"
BTN_GIFT_CHANGE = "تغییر گیرنده هدیه 🎁"
BTN_GIFT_SELF = "خرید برای خودم 👤"
BTN_RANDOM_NAME = "اسم رندوم 🎲"
BTN_PAY = "تایید و پرداخت ✅"
BTN_VIEW_SERVICE = "مشاهده سرویس 🔍"
BTN_TUTORIAL = "آموزش اتصال 📚"
BTN_QR = "QR کد 📷"
BTN_REFRESH = "بروزرسانی 🔄"
BTN_RENEW = "تمدید ⏳"
BTN_LINKS = "لینک‌های اتصال 🔗"
BTN_OTHER_PLAN = "انتخاب پلن دیگر 🔀"
BTN_COPY_SUB = "کپی لینک اشتراک 📋"
BTN_MY_SERVICES = "سرویس‌های من 🌍"
BTN_BUY_SUBSCRIPTION = "خرید اشتراک 🛒"
BTN_SUPPORT = "پشتیبانی ☎️"
BTN_HOME = "منوی اصلی 🏠"
BTN_CANCEL = "لغو ❌"
BTN_BACK = "بازگشت ⏮"
BTN_SEE_PRODUCTS = "مشاهده محصولات 🛍"

# ---------------------------------------------------------------- generic values
UNLIMITED = "∞"
GB = "{n} گیگ"
DAYS = "{n} روز"
USERS = "{n} کاربره"

APPS_HINT = (
    "📱 <b>نرم‌افزارهای پیشنهادی:</b>\n"
    "• اندروید: v2rayNG / Hiddify\n"
    "• آیفون (iOS): Streisand / V2Box\n"
    "• ویندوز: v2rayN"
)

# ---------------------------------------------------------------- buy: categories / plans / details
BUY_CATEGORIES = "🛒 <b>خرید اشتراک</b>\n\nیک دسته‌بندی انتخاب کنید:"
BUY_EMPTY = (
    "🛒 <b>خرید اشتراک</b>\n\n"
    "📭 در حال حاضر پلنی برای فروش موجود نیست.\n"
    "لطفاً کمی بعد دوباره سر بزنید یا با پشتیبانی در تماس باشید."
)
BUY_EMPTY_CUSTOM = (
    "🛒 <b>خرید اشتراک</b>\n\n"
    "در حال حاضر پلن آماده‌ای موجود نیست، اما می‌توانید پلن دلخواه خود را بسازید 👇"
)
PLANS = "🛒 <b>انتخاب محصول</b>\n\nدسته‌بندی: {category}{description}\n\nیکی از پلن‌های زیر را انتخاب کنید:"
PLANS_EMPTY = (
    "🛒 <b>انتخاب محصول</b>\n\n"
    "دسته‌بندی: {category}\n\n"
    "📭 در حال حاضر پلنی در این دسته‌بندی موجود نیست.\n"
    "لطفاً دسته‌بندی دیگری را انتخاب کنید."
)
OTHER_KIND_CATEGORY = "🛍 <b>{category}</b>\n\nمحصولات این دسته‌بندی را از بخش مربوط به آن مشاهده کنید 👇"

PRODUCT_DETAILS = (
    "📁 <b>جزئیات محصول</b>\n\n"
    "نام: {title}\n"
    "دسته‌بندی: {category}\n"
    "حجم: {volume}\n"
    "مدت: {duration}\n"
    "کاربران: {users}\n"
    "{price}"
    "{description}"
)
PRICE = "قیمت: <b>{price}</b>"
PRICE_DISCOUNTED = "قیمت: <s>{price}</s>\nتخفیف ({code}): {discount}\nقیمت نهایی: <b>{final}</b>"
NO_CATEGORY = "—"

PRODUCT_UNAVAILABLE = "❗️ این پلن دیگر در دسترس نیست."
OUT_OF_STOCK = "❗️ موجودی این پلن به پایان رسیده است."
ORDER_EXPIRED = "⌛️ این سفارش منقضی شده است؛ لطفاً دوباره از منو اقدام کنید."
PROCESSING_ALERT = "⏳ درخواست شما در حال پردازش است…"

# ---------------------------------------------------------------- discount
DISCOUNT_NOT_NEEDED = "این سفارش رایگان است و به کد تخفیف نیازی ندارد."

# ---------------------------------------------------------------- username step
USERNAME_HEADER_BUY = "👤 <b>انتخاب نام کاربری</b>\n\nپلن: {plan}"
USERNAME_HEADER_CUSTOM = "⚙️ <b>پلن دلخواه</b>\n\n{breakdown}"
USERNAME_HEADER_TEST = "🔑 <b>اکانت تست</b>\n\nدسته‌بندی: {category}\nحجم: {volume} · مدت: {duration}"
USERNAME_RULES = (
    "یک نام کاربری دلخواه برای سرویس ارسال کنید:\n\n"
    "⚠️ نام کاربری فقط شامل حروف انگلیسی و عدد باشد و با حرف شروع شود.\n"
    "⚠️ از @، فاصله و خط تیره استفاده نکنید؛ زیرخط ( _ ) فقط در وسط نام مجاز است.\n\n"
    "✅ نام‌های کاربری صحیح:\n"
    "<code>ali12 | mahdi | ws1_ksdf</code>\n\n"
    "❌ نام‌های کاربری نادرست:\n"
    "<code>ali_ | tele@ | _mahdi | محسن</code>\n\n"
    "یا روی «اسم رندوم 🎲» بزنید تا یک نام مناسب ساخته شود."
)
USERNAME_INVALID = "❗️ نام کاربری «{value}» معتبر نیست؛ لطفاً طبق قوانین زیر نام دیگری ارسال کنید."
USERNAME_TAKEN = "❗️ نام کاربری <code>{value}</code> قبلاً ثبت شده است؛ لطفاً نام دیگری انتخاب کنید."
USERNAME_TAKEN_ALERT = "❗️ این نام کاربری همین حالا ثبت شد؛ لطفاً نام دیگری انتخاب کنید."
DELIVERY_NAME_TAKEN_REFUNDED = (
    "❗️ <b>نام کاربری تکراری است</b>\n\n"
    "نام <code>{username}</code> در لحظهٔ ساخت روی پنل موجود بود و سرویس ایجاد نشد.\n\n"
    "💰 مبلغ <b>{amount} تومان</b> به کیف پول شما بازگشت.\n\n"
    "لطفاً دوباره خرید کنید و نام کاربری دیگری انتخاب کنید."
)

# ---------------------------------------------------------------- custom plan
CUSTOM_DISABLED = "⛔️ پلن دلخواه در حال حاضر فعال نیست."
CUSTOM_GB = (
    "⚙️ <b>پلن دلخواه</b>\n\n"
    "حجم مورد نظر خود را به گیگابایت ارسال کنید یا یکی از گزینه‌ها را انتخاب کنید:\n\n"
    "📏 محدوده‌ی مجاز: {min} تا {max} گیگ\n"
    "💰 قیمت هر گیگ: {per_gb}"
)
CUSTOM_DAYS = (
    "⚙️ <b>پلن دلخواه</b>\n\n"
    "حجم انتخابی: <b>{gb}</b>\n\n"
    "مدت زمان سرویس را به روز ارسال کنید یا یکی از گزینه‌ها را انتخاب کنید:\n\n"
    "📏 محدوده‌ی مجاز: {min} تا {max} روز\n"
    "💰 قیمت هر روز: {per_day}"
)
CUSTOM_RANGE_ERROR = "❗️ عدد باید بین {min} و {max} باشد."
CUSTOM_BREAKDOWN = (
    "🧮 <b>محاسبه‌ی قیمت</b>\n"
    "حجم: {gb} × {per_gb} = {gb_price}\n"
    "مدت: {days} × {per_day} = {days_price}\n"
    "جمع کل: <b>{total}</b>"
)
CUSTOM_PLAN_TITLE = "پلن دلخواه {gb} · {days}"
CUSTOM_CATEGORY = "پلن دلخواه"
TEST_PLAN_TITLE = "اکانت تست"

# ---------------------------------------------------------------- confirm / pay
CONFIRM = "{title}\n\n{lines}\n\n💰 موجودی کیف پول: {balance}{low}\n\n{note}"
CONFIRM_TITLE = "🧾 <b>تایید و پرداخت</b>"
CONFIRM_NOTE = "با تایید، مبلغ از کیف پول شما کسر و سرویس بلافاصله ساخته می‌شود."
CONFIRM_NOTE_RENEW = (
    "⚠️ با تمدید، حجم مصرفی صفر می‌شود و مدت سرویس از همین امروز محاسبه می‌شود.\n"
    "با تایید، مبلغ از کیف پول شما کسر می‌شود."
)
CONFIRM_NOTE_GIFT = "با تایید، مبلغ از کیف پول شما کسر شده و سرویس بلافاصله ساخته و برای گیرنده هدیه ارسال می‌شود."
CONFIRM_LOW_BALANCE = "\n⚠️ موجودی کافی نیست؛ کسری: <b>{missing}</b>"
CONFIRM_USE_BUTTONS = "👇 برای ادامه از دکمه‌های زیر استفاده کنید."
LINE_PLAN = "پلن: {plan}"
LINE_GIFT_TO = "🎁 گیرنده هدیه: <b>{recipient}</b> (<code>{user_id}</code>)"
LINE_CATEGORY = "دسته‌بندی: {category}"
LINE_SERVICE = "سرویس: <code>{username}</code>"
LINE_USERNAME = "نام کاربری: <code>{username}</code>"
LINE_VOLUME = "حجم: {volume}"
LINE_DURATION = "مدت: {duration}"
LINE_USERS = "کاربران: {users}"
LINE_PRICE = "قیمت: {price}"
LINE_DISCOUNT = "تخفیف ({code}): {amount}"
LINE_PAYABLE = "مبلغ قابل پرداخت: <b>{amount}</b>"

PROCESSING = "⏳ <b>در حال ساخت سرویس…</b>\n\nلطفاً چند لحظه صبر کنید."
PROCESSING_RENEW = "⏳ <b>در حال تمدید سرویس…</b>\n\nلطفاً چند لحظه صبر کنید."

REFERRAL_REWARD = (
    "🎉 <b>پورسانت جدید</b>\n\n"
    "مبلغ <b>{amount}</b> بابت خرید زیرمجموعه‌ی شما به کیف پولتان اضافه شد."
)

# ---------------------------------------------------------------- delivery
DELIVERY = (
    "✅ <b>{title}</b>\n\n"
    "نام سرویس: <code>{username}</code>\n"
    "پلن: {plan}\n"
    "حجم: {volume}\n"
    "مدت: {duration}\n"
    "انقضا: {expiry}\n"
    "{extra}"
    "{link_block}"
    "{apps}"
)
DELIVERY_TITLE = "سرویس شما آماده است"
DELIVERY_TITLE_TEST = "اکانت تست شما آماده است"
DELIVERY_LINK = "\n🔗 لینک اشتراک (برای کپی لمس کنید):\n<code>{link}</code>\n\n"
DELIVERY_NO_LINK = "\n🔗 لینک اتصال به‌زودی از بخش «سرویس‌های من» در دسترس خواهد بود.\n\n"
DELIVERY_OPENVPN_FILE = "📎 فایل اتصال OpenVPN سرویس شما."
DELIVERY_WIREGUARD_FILE = "📎 فایل اتصال WireGuard سرویس شما."

# ---- gift flow
GIFT_ASK_RECIPIENT = (
    "🎁 <b>خرید هدیه اشتراک VPN</b>\n\n"
    "پلن: <b>{plan}</b>\n\n"
    "شناسه عددی تلگرام، <code>@username</code> یا یک پیام فورواردی از شخصی که می‌خواهید سرویس به او هدیه داده شود را بفرستید:\n\n"
    "<i>ℹ️ گیرنده باید قبلاً حداقل یک بار ربات را /start کرده باشد تا اطلاعات سرویس برایش ارسال شود.</i>"
)
GIFT_RECIPIENT_INVALID = "❗️ ورودی نامعتبر است. لطفاً شناسه عددی، @username یا یک پیام فورواردشده از کاربر را ارسال کنید."
GIFT_RECIPIENT_HIDDEN = "❗️ این پیام از کاربری با حریم خصوصی بسته فوروارد شده است؛ لطفاً شناسه عددی یا @username او را بفرستید."
GIFT_RECIPIENT_NOT_FOUND = (
    "❗️ این کاربر در ربات یافت نشد (هنوز ربات را /start نکرده است).\n"
    "از او بخواهید یک بار ربات را /start کند و سپس دوباره شناسه یا @username او را ارسال کنید."
)
GIFT_SELF_NOT_ALLOWED = "❗️ نمی‌توانید برای خودتان هدیه ارسال کنید؛ برای خرید عادی از «خرید 🛒» استفاده کنید."
GIFT_BANNED_RECIPIENT = "⛔️ حساب کاربر گیرنده در ربات مسدود است و امکان ارسال هدیه به او وجود ندارد."
GIFT_BANNER = "🎁 <b>یک اشتراک VPN به شما هدیه داده شد!</b>\n👤 فرستنده هدیه: <b>{sender}</b>\n\n"
GIFT_SENT_BUYER = (
    "🎁 <b>هدیه شما با موفقیت ارسال شد!</b>\n\n"
    "👤 گیرنده: <b>{recipient}</b> (<code>{recipient_id}</code>)\n"
    "📦 پلن: {plan}\n"
    "🔐 نام سرویس: <code>{username}</code>\n"
    "📊 حجم: {volume} · ⏳ مدت: {duration}\n"
    "🧾 کد پیگیری: <code>{code}</code>\n\n"
    "✅ مشخصات کامل و لینک اتصال سرویس به‌طور خودکار برای گیرنده ارسال شد."
)
GIFT_SENT_BLOCKED_NOTE = (
    "\n\n⚠️ سرویس در پنل ساخته و در حساب گیرنده ثبت شد، اما ارسال پیام به او ممکن نشد (احتمالاً ربات را مسدود کرده است)."
)
GIFT_QUEUED_BUYER = (
    "⏳ <b>سفارش هدیه ثبت شد</b>\n\n"
    "👤 گیرنده: <b>{recipient}</b> (<code>{recipient_id}</code>)\n"
    "🔐 سرویس: <code>{username}</code>\n"
    "🧾 کد پیگیری: <code>{code}</code>\n\n"
    "سرور در این لحظه پاسخ نداد؛ تلاش مجدد خودکار در صف است و به محض آماده شدن برای گیرنده ارسال می‌شود."
)
GIFT_MANUAL_BUYER = (
    "✅ <b>سفارش هدیه ثبت شد</b>\n\n"
    "👤 گیرنده: <b>{recipient}</b> (<code>{recipient_id}</code>)\n"
    "🔐 سرویس: <code>{username}</code>\n"
    "🧾 کد پیگیری: <code>{code}</code>\n\n"
    "سفارش برای آماده‌سازی به پشتیبانی ارسال شد و پس از تحویل در حساب گیرنده قرار می‌گیرد."
)
GIFT_RETRY_DELIVERED_BUYER = (
    "🎁 سرویس هدیه <code>{username}</code> آماده شد و برای گیرنده ارسال گردید."
)
ADMIN_SALE_GIFT = "\n🎁 هدیه به: {recipient} (<code>{recipient_id}</code>)"

# ---- Nova OpenVPN rich delivery ---------------------------------------------------
# Kept short enough to ride as the caption of the .ovpn file (Telegram caption limit: 1024 chars).
DELIVERY_NOVA_OVPN = (
    "🔑 <b>سرویس OpenVPN شما آماده است</b>\n\n"
    "📊 وضعیت: ✅ فعال\n"
    "📦 حجم کل: <b>{volume}</b>\n"
    "💾 مصرف‌شده: {used}\n"
    "🔋 باقی‌مانده: {remaining}\n"
    "📅 اعتبار تا: {expiry}\n"
    "━━━━━━━━━━━━━━━━━━\n"
    "🔹 کاربر: <code>{username}</code>\n"
    "🔸 سرویس فعال: {plan}\n"
    "📍 موقعیت سرور: {location}\n"
    "⏳ اعتبار: {duration}\n"
    "━━━━━━━━━━━━━━━━━━\n"
    "🔗 <b>اطلاعات اتصال</b>\n"
    "🌐 سرور: <code>{server}</code>\n"
    "🔌 پورت: <code>{port}</code>\n"
    "📡 پروتکل: <code>{proto}</code>\n"
    "👤 نام کاربری: <code>{username}</code>\n"
    "🔑 رمز عبور: <code>{password}</code>\n"
    "{link_block}"
    "\n📥 فایل .ovpn را در برنامهٔ <b>OpenVPN Connect</b> وارد کنید."
)

# ---- Nova WireGuard rich delivery -----------------------------------------------
DELIVERY_NOVA_WG = (
    "🛡 <b>سرویس WireGuard شما آماده است</b>\n\n"
    "📊 وضعیت: ✅ فعال\n"
    "📦 حجم کل: <b>{volume}</b>\n"
    "💾 مصرف‌شده: {used}\n"
    "🔋 باقی‌مانده: {remaining}\n"
    "📅 اعتبار تا: {expiry}\n"
    "━━━━━━━━━━━━━━━━━━\n"
    "🔹 کاربر: <code>{username}</code>\n"
    "🔸 سرویس فعال: {plan}\n"
    "📍 موقعیت سرور: {location}\n"
    "⏳ اعتبار: {duration}\n"
    "━━━━━━━━━━━━━━━━━━\n"
    "{link_block}"
    "📥 فایل .conf را در برنامهٔ <b>WireGuard</b> وارد کنید.\n"
    "🔐 فایل اتصال شخصی است؛ آن را در اختیار دیگران نگذارید."
)
WG_PANEL_REF_PREFIX = "wg:"  # mirrors nova.OVPN_PANEL_REF_PREFIX; marks the delivery template to pick
DELIVERY_RENAMED = "ℹ️ نام «{old}» روی سرور موجود بود؛ سرویس با نام <code>{new}</code> ساخته شد.\n"
DELIVERY_PAID = "کد پیگیری: <code>{code}</code>\n"
QR_LINE_SERVICE = "سرویس: {username} · {category}"
QR_LINE_LIMITS = "حجم: {volume} · مدت: {duration}"
QR_LINE_EXPIRY = "انقضا: {expiry}"

DELIVERY_QUEUED = (
    "⏳ <b>سفارش شما ثبت شد</b>\n\n"
    "پرداخت با موفقیت انجام شد، اما سرور در این لحظه پاسخ نداد.\n"
    "ساخت سرویس به‌طور خودکار چند بار دیگر تکرار می‌شود و به محض آماده شدن، اطلاعات آن برایتان ارسال می‌شود.\n"
    "اگر ساخت سرویس ممکن نشود، مبلغ به‌طور کامل به کیف پول شما برمی‌گردد.\n\n"
    "سرویس: <code>{username}</code>\n"
    "کد پیگیری: <code>{code}</code>"
)
DELIVERY_MANUAL = (
    "✅ <b>سفارش شما ثبت شد</b>\n\n"
    "پرداخت با موفقیت انجام شد و سفارش برای آماده‌سازی به پشتیبانی ارسال شد.\n"
    "به محض تحویل، اطلاعات سرویس برایتان ارسال می‌شود.\n\n"
    "سرویس: <code>{username}</code>\n"
    "کد پیگیری: <code>{code}</code>"
)
DELIVERY_FAILED_REFUNDED = (
    "❌ <b>ساخت سرویس انجام نشد</b>\n\n"
    "متأسفانه ساخت سرویس <code>{username}</code> روی سرور ممکن نشد و مبلغ <b>{amount}</b> "
    "به‌طور کامل به کیف پول شما بازگشت داده شد.\n"
    "می‌توانید دوباره خرید کنید یا برای راهنمایی با پشتیبانی در تماس باشید."
)

# ---------------------------------------------------------------- test account
TEST_DISABLED = "⛔️ اکانت تست در حال حاضر فعال نیست."
TEST_USED = "❗️ شما قبلاً از اکانت تست استفاده کرده‌اید."
TEST_CATEGORIES = "🔑 <b>اکانت تست</b>\n\nحجم: {volume} · مدت: {duration}\n\nیک دسته‌بندی انتخاب کنید:"
TEST_PICK_MODE = (
    "🧭 <b>پروتکل اکانت تست</b>\n\n"
    "این دسته‌بندی روی پنل نوا ارائه می‌شود. لطفاً پروتکلی را که می‌خواهید اکانت تست روی آن ساخته شود انتخاب کنید:\n\n"
    "• <b>V2Ray / Xray</b> — VLESS / VMess / Trojan / Shadowsocks با لینک ساب و QR\n"
    "• <b>OpenVPN</b> — فایل <code>.ovpn</code> با یوزرنیم و پسوورد اختصاصی\n"
    "• <b>WireGuard</b> — فایل <code>.conf</code> آماده برای نرم‌افزار WireGuard"
)
TEST_UNAVAILABLE = (
    "🔑 <b>اکانت تست</b>\n\n"
    "📭 در حال حاضر اکانت تست برای هیچ دسته‌بندی در دسترس نیست.\n"
    "لطفاً کمی بعد دوباره سر بزنید."
)
TEST_CATEGORY_UNAVAILABLE = "❗️ اکانت تست برای این دسته‌بندی در دسترس نیست."
TEST_FAILED = (
    "⚠️ <b>ساخت اکانت تست انجام نشد</b>\n\n"
    "ارتباط با سرور برقرار نشد. لطفاً چند دقیقه دیگر دوباره تلاش کنید.\n"
    "اکانت تست شما همچنان محفوظ است."
)

# ---------------------------------------------------------------- service view
SERVICE_VIEW = (
    "🔐 <b>جزئیات سرویس</b>\n\n"
    "نام سرویس: <code>{username}</code>\n"
    "پلن: {plan}\n"
    "وضعیت: {status}\n"
    "مصرف: {usage}\n"
    "{bar}"
    "زمان باقی‌مانده: {remaining}\n"
    "انقضا: {expiry}\n"
    "{extra}"
    "{link}"
    "\n🕒 آخرین بروزرسانی: {synced}"
    "{note}"
)
VIEW_TEST_BADGE = "🔑 اکانت تست\n"
VIEW_USERS = "کاربران: {users}\n"
VIEW_ONLINE = "آخرین اتصال: {online}\n"
VIEW_LINK = "\n🔗 لینک اشتراک:\n<code>{link}</code>\n"
BTN_CONFIG_FILE = "دریافت فایل کانفیگ 📄"
VIEW_FILE_HINT = "\n📄 فایل کانفیگ این سرویس با دکمه‌ی زیر دوباره ارسال می‌شود.\n"
CONFIG_FILE_SENT = "فایل کانفیگ ارسال شد 📄"
CONFIG_FILE_NONE = "برای این سرویس فایل کانفیگی ذخیره نشده است."
VIEW_OPENVPN = (
    "\n🖥 سرور: <code>{server}</code>\n"
    "🔌 پورت: <code>{port}</code> ({proto})\n"
    "👤 نام کاربری: <code>{user}</code>\n"
    "🔑 رمز عبور: <code>{password}</code>\n"
)
VIEW_WIREGUARD = "\n🔐 نوع اتصال: WireGuard\n"
VIEW_USAGE = "{used} از {total}"
VIEW_USAGE_PERCENT = "{used} از {total} ({percent}٪)"
VIEW_PANEL_DOWN = "\n\n⚠️ ارتباط با سرور برقرار نشد؛ آخرین اطلاعات ذخیره‌شده نمایش داده شده است."
VIEW_NOT_FOUND_ON_PANEL = "\n\n⚠️ این سرویس روی سرور پیدا نشد؛ لطفاً با پشتیبانی در تماس باشید."
VIEW_NEVER = "—"
REMAINING_DAYS = "{n} روز"
REMAINING_EXPIRED = "به پایان رسیده"
SERVICE_PENDING = (
    "⏳ <b>سرویس در حال آماده‌سازی است</b>\n\n"
    "نام سرویس: <code>{username}</code>\n"
    "پلن: {plan}\n\n"
    "به محض آماده شدن، اطلاعات سرویس برایتان ارسال می‌شود."
)
SERVICE_FAILED = (
    "⚠️ <b>ساخت این سرویس انجام نشد</b>\n\n"
    "نام سرویس: <code>{username}</code>\n"
    "مبلغ پرداختی به کیف پول شما بازگشت داده شده است."
)
REFRESHED = "✅ اطلاعات سرویس بروزرسانی شد."
REFRESH_FAILED = "⚠️ ارتباط با سرور برقرار نشد."
QR_CAPTION = (
    "📷 <b>QR کد اشتراک</b>\n\n"
    "سرویس: <code>{username}</code>\n"
    "<code>{link}</code>\n\n"
    "این کد را در نرم‌افزار خود اسکن کنید تا اشتراک به‌طور خودکار اضافه شود."
)
NO_LINK = "❗️ لینکی برای این سرویس ثبت نشده است."
LINKS = "🔗 <b>لینک‌های اتصال</b>\n\nسرویس: <code>{username}</code>\n\n{links}\n\nبرای کپی، روی هر لینک لمس کنید."
LINKS_MORE = "… و {n} لینک دیگر (از لینک اشتراک استفاده کنید)"

# ---------------------------------------------------------------- renew
RENEW_LIST = "⏳ <b>تمدید سرویس</b>\n\nسرویسی را که می‌خواهید تمدید کنید انتخاب کنید:"
RENEW_EMPTY = (
    "⏳ <b>تمدید سرویس</b>\n\n"
    "📂 سرویس قابل تمدیدی ندارید.\n"
    "🛒 برای شروع، یک اشتراک تهیه کنید."
)
RENEW_TEST = "❗️ اکانت تست قابل تمدید نیست؛ برای ادامه یک اشتراک تهیه کنید."
RENEW_NOT_ALLOWED = "❗️ این سرویس در وضعیت فعلی قابل تمدید نیست."
RENEW_MANUAL = (
    "⏳ <b>تمدید سرویس</b>\n\n"
    "تمدید خودکار این سرویس امکان‌پذیر نیست.\n"
    "لطفاً برای تمدید با پشتیبانی در تماس باشید."
)
RENEW_NO_PLANS = (
    "⏳ <b>تمدید سرویس</b>\n\n"
    "پلن این سرویس دیگر فروخته نمی‌شود و پلن دیگری برای تمدید آن موجود نیست.\n"
    "لطفاً با پشتیبانی در تماس باشید."
)
RENEW_PLANS = "🔀 <b>انتخاب پلن تمدید</b>\n\nسرویس: <code>{username}</code>\n\nپلن جدید را انتخاب کنید:"
RENEW_TITLE = "⏳ <b>تمدید سرویس</b>"
RENEW_DONE = (
    "✅ <b>سرویس با موفقیت تمدید شد</b>\n\n"
    "نام سرویس: <code>{username}</code>\n"
    "پلن: {plan}\n"
    "حجم: {volume}\n"
    "مدت: {duration}\n"
    "انقضای جدید: {expiry}\n"
    "مبلغ پرداختی: {amount}\n"
    "کد پیگیری: <code>{code}</code>"
)
RENEW_FAILED = (
    "❌ <b>تمدید انجام نشد</b>\n\n"
    "ارتباط با سرور برقرار نشد و مبلغ <b>{amount}</b> به کیف پول شما بازگشت داده شد.\n"
    "لطفاً چند دقیقه دیگر دوباره تلاش کنید یا با پشتیبانی در تماس باشید."
)
INVOICE_RENEW_TITLE = "تمدید سرویس {username}"

# ---------------------------------------------------------------- worker notifications (users)
USAGE_WARNING = (
    "⚠️ <b>حجم سرویس رو به اتمام است</b>\n\n"
    "🔐 سرویس: <code>{username}</code>\n"
    "📊 مصرف: {used} از {total} ({percent}٪)\n"
    "💾 باقی‌مانده: {left}\n\n"
    "برای جلوگیری از قطع شدن اتصال، همین حالا سرویس را تمدید کنید 👇"
)
USAGE_WARNING_TEST = (
    "⚠️ <b>حجم اکانت تست رو به اتمام است</b>\n\n"
    "🔐 سرویس: <code>{username}</code>\n"
    "📊 مصرف: {used} از {total} ({percent}٪)\n\n"
    "اگر از کیفیت سرویس راضی بودید، همین حالا اشتراک تهیه کنید 👇"
)
TRAFFIC_FINISHED = (
    "⛔️ <b>حجم سرویس به پایان رسید</b>\n\n"
    "🔐 حجم سرویس <code>{username}</code> کامل مصرف شده و اتصال آن قطع شده است.\n"
    "برای ادامه‌ی استفاده، سرویس را تمدید کنید 👇"
)
TRAFFIC_FINISHED_TEST = (
    "⛔️ <b>اکانت تست به پایان رسید</b>\n\n"
    "🔐 حجم اکانت تست <code>{username}</code> کامل مصرف شد.\n"
    "برای ادامه، یک اشتراک تهیه کنید 👇"
)
PANEL_DISABLED = (
    "⛔️ <b>سرویس غیرفعال شد</b>\n\n"
    "🔐 سرویس <code>{username}</code> روی سرور غیرفعال شده است.\n"
    "برای اطلاعات بیشتر با پشتیبانی در تماس باشید."
)
PANEL_EXPIRED = (
    "⌛️ <b>سرویس شما منقضی شد</b>\n\n"
    "🔐 مهلت سرویس <code>{username}</code> به پایان رسیده است.\n"
    "برای ادامه‌ی استفاده، سرویس را تمدید کنید 👇"
)

# ---------------------------------------------------------------- admin notifications
ADMIN_SALE = (
    "🛒 <b>فروش جدید VPN</b>\n\n"
    "👤 کاربر: {user} (<code>{user_id}</code>)\n"
    "📦 پلن: {plan}\n"
    "🔐 سرویس: <code>{username}</code> (#{service_id})\n"
    "💰 مبلغ: {amount}\n"
    "🧾 کد پیگیری: <code>{code}</code>\n"
    "{status}"
    "\n🕘 زمان: {time}"
)
ADMIN_STATUS_OK = "✅ تحویل خودکار انجام شد."
ADMIN_STATUS_RETRY = "⏳ پنل پاسخ نداد؛ تلاش مجدد خودکار در صف است.\nخطا: <code>{error}</code>"
ADMIN_STATUS_MANUAL = "🛠 پنلی برای این پلن تنظیم نشده است؛ <b>تحویل دستی لازم است.</b>"
ADMIN_TEST = (
    "🔑 <b>اکانت تست جدید</b>\n\n"
    "👤 کاربر: {user} (<code>{user_id}</code>)\n"
    "🔐 سرویس: <code>{username}</code> · {category}"
)
ADMIN_RETRY_OK = "✅ سرویس <code>{username}</code> (#{service_id}) پس از تلاش مجدد با موفقیت تحویل شد."
ADMIN_MANUAL_NEEDED = (
    "🛠 <b>تحویل دستی لازم است</b>\n\n"
    "سرویس <code>{username}</code> (#{service_id}) کاربر <code>{user_id}</code> "
    "پنل فعالی ندارد و باید به‌صورت دستی تحویل داده شود."
)
ADMIN_DELIVERY_FAILED = (
    "⚠️ <b>تحویل خودکار VPN ناموفق بود</b>\n\n"
    "👤 کاربر: <code>{user_id}</code>\n"
    "🔐 سرویس: <code>{username}</code> (#{service_id})\n"
    "🖧 پنل: {panel}\n"
    "❗️ خطا: <code>{error}</code>\n\n"
    "مبلغ {amount} به کیف پول کاربر بازگشت داده شد."
)
ADMIN_RENEW = (
    "⏳ <b>تمدید سرویس VPN</b>\n\n"
    "👤 کاربر: {user} (<code>{user_id}</code>)\n"
    "🔐 سرویس: <code>{username}</code> (#{service_id})\n"
    "📦 پلن: {plan}\n"
    "💰 مبلغ: {amount}\n"
    "🧾 کد پیگیری: <code>{code}</code>"
    "\n🕘 زمان: {time}"
)
ADMIN_RENEW_FAILED = (
    "⚠️ <b>تمدید خودکار VPN ناموفق بود</b>\n\n"
    "👤 کاربر: <code>{user_id}</code>\n"
    "🔐 سرویس: <code>{username}</code> (#{service_id})\n"
    "❗️ خطا: <code>{error}</code>\n\n"
    "مبلغ {amount} به کیف پول کاربر بازگشت داده شد."
)
ADMIN_UNKNOWN_PANEL = "نامشخص"
