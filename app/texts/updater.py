"""Texts of the in-bot updater («آپدیت ربات»)."""

from __future__ import annotations

BTN_UP_OPEN = "بخش آپدیت ⬆️"
BTN_UP_CHECK = "بررسی آپدیت جدید 🔍"
BTN_UP_INSTALL = "نصب آپدیت ⬆️"
BTN_UP_CONFIRM = "بله، آپدیت شود ✅"
BTN_UP_SERVER = "آدرس سرور لایسنس 🌐"
BTN_UP_AUTO_ON = "آپدیت خودکار: روشن ✅"
BTN_UP_AUTO_OFF = "آپدیت خودکار: خاموش ⛔️"
AUTO_ON = "✅ آپدیت خودکار روشن شد؛ نسخه‌های جدید خودکار نصب می‌شوند."
AUTO_OFF = "⛔️ آپدیت خودکار خاموش شد؛ فقط اطلاع داده می‌شود."
BTN_UP_REFRESH = "تازه‌سازی 🔄"

SECTION = (
    "🔄 <b>آپدیت ربات</b>\n\n"
    "📦 نسخه: <b>{version}</b> · بیلد: <code>{build}</code>\n"
    "🧭 منبع آپدیت: {source}\n"
    "🛠 سرویس آپدیت روی سرور: {agent}\n"
    "{last}"
    "\n<i>آپدیت کامل و امن است: قبل از آپدیت بکاپ گرفته می‌شود، ربات دوباره ساخته می‌شود و اگر نسخه‌ی جدید بالا "
    "نیاید، خودکار به نسخه‌ی قبل برمی‌گردد. تنظیمات و اطلاعات دست نمی‌خورند.</i>"
)
SOURCE_GIT = "گیت‌هاب (نسخه‌ی سازنده)"
SOURCE_PACKAGE = "سرور لایسنس فروشنده"
SOURCE_GH_PRIVATE_CUSTOMER = "گیت‌هاب پرایوت سازنده 🔐"
SOURCE_GH_PUBLIC_CUSTOMER = "گیت‌هاب سازنده 🌍"
AGENT_OK = "✅ فعال"
AGENT_MISSING = "⚠️ نصب نشده — روی سرور یک‌بار <code>sudo SpeediT agent setup</code> (یا <code>sudo SpeediT restart</code>) را بزنید؛ بعد دوباره امتحان کنید"
LAST_NONE = ""
LAST_CHECK_NEW = (
    "\n🆕 <b>آپدیت جدید موجود است</b> ({at})\n"
    "بیلد فعلی <code>{current}</code> ← بیلد جدید <code>{latest}</code>\n"
    "{changes}"
)
LAST_CHECK_SAME = "\n✅ ربات به‌روز است (بررسی: {at})\n"
LAST_FAILED = "\n⚠️ آخرین درخواست ناموفق بود ({at}):\n<pre>{message}</pre>\n"
LAST_RUNNING = "\n⏳ درخواست در حال انجام است ({at}) …\n"
CHANGES_TITLE = "📝 تغییرات:\n"
CHANGE_LINE = "• {line}\n"
CHECKING = "🔍 در حال بررسی آپدیت … (چند ثانیه)"
NO_ANSWER = (
    "⏳ سرویس آپدیت روی سرور هنوز جواب نداده است. چند لحظه بعد «تازه‌سازی» را بزنید.\n"
    "اگر جوابی نیامد، روی سرور <code>SpeediT agent setup</code> را اجرا کنید."
)
CONFIRM = (
    "⬆️ <b>نصب آپدیت</b>\n\n"
    "بیلد <code>{current}</code> ← <code>{latest}</code>\n\n"
    "ربات چند دقیقه (معمولاً ۲ تا ۵ دقیقه) در دسترس نیست. قبل از آپدیت بکاپ گرفته می‌شود و نتیجه برایتان "
    "ارسال می‌شود. ادامه می‌دهید؟"
)
STARTED = (
    "🚀 <b>آپدیت شروع شد.</b>\n\n"
    "ربات چند دقیقه قطع می‌شود؛ بعد از پایان، نتیجه همین‌جا برایتان ارسال می‌شود."
)
BUSY = "⏳ یک درخواست دیگر در حال انجام است؛ کمی صبر کنید."
NOT_ALLOWED = "⛔️ آپدیت ربات فقط برای ادمین‌های اصلی (ADMIN_IDS) و سازنده است."
WRITE_FAILED = "⚠️ نوشتن درخواست ممکن نشد (پوشه‌ی control). روی سرور یک بار <code>SpeediT update</code> را بزنید."
DONE = "✅ <b>ربات با موفقیت آپدیت شد.</b>\n\nبیلد فعلی: <code>{build}</code>"
FAILED = (
    "❌ <b>آپدیت انجام نشد</b> و ربات روی نسخه‌ی قبل باقی ماند.\n\n<pre>{message}</pre>\n"
    "جزئیات کامل: فایل control/update.log روی سرور."
)
TIMEOUT = "⚠️ از سرویس آپدیت سرور جوابی نیامد. روی سرور <code>SpeediT agent setup</code> و سپس <code>SpeediT update</code> را بزنید."

# proactive notification after the bot restarts from an update
UPDATED_NOTIFY = (
    "✅ <b>ربات با موفقیت به‌روزرسانی شد</b>\n"
    "📦 نسخه: <code>{current}</code>{to}\n\n"
    "{body}"
)
UPDATED_SUMMARY_HEADER = "🧾 <b>خلاصهٔ این نسخه:</b>\n"
UPDATED_CHANGES_HEADER = "\n📝 <b>تغییرات فنی:</b>\n"
UPDATED_NO_CHANGES = "به‌روزرسانی انجام شد. فهرست دقیق تغییرات در این نسخه در دسترس نبود."
FAILED_NOTIFY = (
    "❌ <b>آپدیت ناموفق بود</b> و ربات روی نسخهٔ قبل باقی ماند.\n\n<pre>{message}</pre>\n"
    "جزئیات: فایل <code>control/update.log</code> روی سرور."
)

AUTO_UPDATE_STARTED = (
    "⬆️ <b>آپدیت خودکار شروع شد</b>\n\n"
    "📦 {current} ← 🆕 {latest}\n\n"
    "ربات در حال نصب نسخه‌ی جدید است؛ چند دقیقه ممکن است کند شود. اگر نسخه‌ی جدید بالا نیاید، خودکار به نسخه‌ی قبل برمی‌گردد."
)
UPDATE_AVAILABLE = (
    "⬆️ <b>نسخه‌ی جدید ربات منتشر شد</b>\n\n"
    "📦 نسخه‌ی فعلی: <code>{current}</code>\n"
    "🆕 نسخه‌ی جدید: <code>{latest}</code>\n"
    "{notes}"
    "\nبرای به‌روزرسانی، دکمه‌ی زیر را بزنید 👇"
)
UPDATE_AVAILABLE_NOTES = "\n🆕 <b>تغییرات این نسخه:</b>\n{notes}\n"
BTN_UP_NOW = "به‌روزرسانی ربات ⬆️"
BTN_UP_NOTES = "توضیحات نسخه جدید 📝"
NOTES_NONE = "—"
NOTES_ASK = (
    "📝 <b>توضیحات نسخه جدید</b>\n\n"
    "متنی که اینجا بنویسید، هنگام انتشار آپدیت برای همه‌ی مشتریان نمایش داده می‌شود "
    "(هر قابلیت را در یک خط بنویسید).\n\n"
    "متن فعلی:\n{current}\n\n"
    "متن جدید را بفرستید (برای پاک کردن «-» بفرستید):"
)
NOTES_SAVED = "✅ توضیحات نسخه ذخیره شد. از این پس در اعلان آپدیت برای مشتریان نمایش داده می‌شود."

# ---- hosted (managed) tenants: updates are done by the provider ----
MANAGED_SECTION = (
    "🔄 <b>به‌روزرسانی ربات</b>\n\n"
    "📦 نسخه: {version}\n"
    "☁️ این ربات روی سرور میزبان اجرا می‌شود؛ به‌روزرسانی توسط میزبان انجام می‌شود.\n\n"
    "با زدن دکمهٔ زیر، درخواست به‌روزرسانی برای میزبان ثبت می‌شود و ربات تا چند دقیقه دیگر به آخرین "
    "نسخه به‌روزرسانی و ری‌استارت می‌شود. تنظیمات و اطلاعات دست‌نخورده می‌مانند."
)
BTN_MANAGED_UPDATE = "🔄 درخواست آپدیت از میزبان"
MANAGED_REQUESTED = "✅ درخواست به‌روزرسانی ثبت شد. ربات تا چند دقیقه دیگر به‌روزرسانی و ری‌استارت می‌شود."
MANAGED_FAILED = "⚠️ ثبت درخواست به‌روزرسانی ناموفق بود. چند دقیقه بعد دوباره تلاش کنید."

# ---- shared host direct HTTPS + GitHub private/public repo settings ----
BTN_UP_GITHUB = "🐙 تنظیمات گیت‌هاب"
BTN_GH_REPO = "تغییر مخزن 📦"
BTN_GH_BRANCH = "تغییر شاخه 🌿"
BTN_GH_TOKEN = "ثبت توکن (PAT) 🔑"
BTN_GH_CLEAR_TOKEN = "حذف توکن 🗑"
GH_VENDOR_ONLY = "⛔️ تنظیمات گیت‌هاب فقط مخصوص نسخه سازنده است؛ آپدیت ربات شما خودکار از سرور سازنده انجام می‌شود."

HOST_MODE_OK = "✅ هاست اشتراکی (آپدیت مستقیم HTTPS بدون ترمینال)"
SOURCE_GH_PUBLIC = "گیت‌هاب (پابلیک: <code>{repo}@{branch}</code>)"
SOURCE_GH_PRIVATE = "گیت‌هاب (پرایوت 🔐: <code>{repo}@{branch}</code>)"
HOST_UPDATING = (
    "⏳ <b>در حال نصب آپدیت مستقیم روی هاست…</b>\n\n"
    "• گرفتن بکاپ ایمنی از دیتابیس\n"
    "• دانلود و جایگزینی فایل‌های جدید (با حفظ تنظیمات و داده‌ها)\n"
    "• همگام‌سازی دیتابیس و ریلود سرویس\n\n"
    "لطفاً چند ثانیه صبر کنید…"
)
HOST_DONE = (
    "✅ <b>آپدیت مستقیم با موفقیت انجام شد!</b>\n\n"
    "📦 بیلد قبلی: <code>{prev}</code>\n"
    "🆕 بیلد جدید: <code>{new}</code>\n"
    "📁 تعداد فایل‌های به‌روزرسانی‌شده: <b>{files}</b>\n"
    "💾 بکاپ ایمنی: <code>{backup}</code>\n"
    "♻️ ریلود سرویس: <b>{reloaded}</b>\n"
    "{changelog}\n"
    "<i>فایل .env، دیتابیس و بکاپ‌های شما بدون تغییر حفظ شدند.</i>"
)
HOST_FAILED = "❌ <b>آپدیت ناموفق بود</b>\n\n<pre>{message}</pre>"

GH_SECTION = (
    "🐙 <b>تنظیمات مخزن گیت‌هاب</b>\n\n"
    "📦 مخزن (Repo): <code>{repo}</code>\n"
    "🌿 شاخه (Branch): <code>{branch}</code>\n"
    "🔐 نوع دسترسی: <b>{privacy}</b>\n"
    "🔑 توکن دسترسی (PAT): <code>{token}</code>\n\n"
    "<i>برای مخازن Private گیت‌هاب یک Fine-grained PAT یا Classic Token (با دسترسی Contents: Read) ثبت کنید. "
    "توکن به‌صورت رمزنگاری‌شده ذخیره می‌شود و پیام ارسالی شما حذف می‌گردد.</i>"
)
GH_PRIVACY_PRIVATE = "پرایوت (Private 🔐)"
GH_PRIVACY_PUBLIC = "پابلیک (Public 🌍)"
GH_NOT_SET = "تنظیم نشده"
GH_ASK_REPO = (
    "📦 <b>مخزن گیت‌هاب را بفرستید</b>\n\n"
    "می‌توانید به‌صورت <code>owner/repo</code> یا لینک کامل گیت‌هاب بفرستید\n"
    "(مثال: <code>SpeedwiT/SpeedVipBot</code> — برای پاک کردن <code>-</code> بفرستید):"
)
GH_ASK_BRANCH = (
    "🌿 <b>نام شاخه (Branch) را بفرستید</b>\n\n"
    "شاخه فعلی: <code>{current}</code>\n"
    "مثال: <code>main</code> یا <code>claude/telegram-smart-bot-8sgqi7</code>"
)
GH_ASK_TOKEN = (
    "🔑 <b>توکن گیت‌هاب (PAT) را بفرستید</b>\n\n"
    "فقط برای مخازن Private نیاز است. پس از دریافت، پیام شما بلافاصله از چت حذف و توکن رمزنگاری می‌شود.\n"
    "برای حذف توکن <code>-</code> بفرستید:"
)
GH_REPO_SAVED = "✅ مخزن گیت‌هاب ذخیره شد: <code>{value}</code>\n<i>این تنظیم خودکار برای ربات‌های مشتری نیز همگام‌سازی می‌شود.</i>"
GH_REPO_CLEARED = "🗑 مخزن گیت‌هاب پاک شد."
GH_REPO_INVALID = "❗️ {error}\n\nدوباره ارسال کنید یا از دکمه بازگشت استفاده کنید:"
GH_BRANCH_SAVED = "✅ شاخه گیت‌هاب ذخیره شد: <code>{value}</code>\n<i>این تنظیم خودکار برای ربات‌های مشتری نیز همگام‌سازی می‌شود.</i>"
GH_TOKEN_SAVED = "✅ توکن پرایوت گیت‌هاب رمزنگاری و ذخیره شد.\n<i>تمام ربات‌های مشتری به‌صورت خودکار و رمزنگاری‌شده این توکن را دریافت و مستقیم از گیت‌هاب آپدیت می‌کنند.</i>"
GH_TOKEN_CLEARED = "🗑 توکن گیت‌هاب حذف شد (حالت پابلیک)."
