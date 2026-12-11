"""Texts of the shared-host management panel («مدیریت هاست و وب‌هوک»)."""

from __future__ import annotations

BTN_SYNC_WH = "همگام‌سازی وب‌هوک 🔗"
BTN_SET_DOMAIN = "تغییر دامنه 🌐"
BTN_RUN_CRON = "اجرای دستی Cron ⏱"
BTN_CRON_CMD = "دستور Cron هاست 📋"
BTN_RELOAD_PASSENGER = "ریلود هاست ♻️"
BTN_DEL_WH = "حذف وب‌هوک (انتقال لینوکس) 🗑"
BTN_DEL_WH_OK = "بله، وب‌هوک حذف شود 🗑"
BTN_GO_UPDATER = "آپدیت مستقیم گیت‌هاب ⬆️"
BTN_GO_UPDATER_PKG = "آپدیت خودکار از سازنده ⬆️"
BTN_GO_MIGRATE = "مهاجرت و بکاپ 🔄"
HOST_NOTE_VENDOR = "آپدیت‌های گیت‌هاب از طریق HTTPS مستقیم انجام می‌شوند."
HOST_NOTE_CUSTOMER = "آپدیت‌های ربات به‌صورت خودکار و یک‌کلیکی از سرور سازنده انجام می‌شوند."

SUPER_ONLY = "⛔️ مدیریت هاست و وب‌هوک فقط برای مدیران اصلی (ADMIN_IDS) مجاز است."

SECTION = (
    "🌐 <b>مدیریت هاست و وب‌هوک</b>\n\n"
    "🖥 حالت اجرا: <b>هاست اشتراکی (Webhook + Passenger)</b>\n"
    "💾 دیتابیس فعال: <b>{db_backend}</b>\n"
    "⚡️ سیستم کش و FSM: <b>{redis_backend}</b>\n"
    "🔗 دامنه وب‌هوک: <code>{webhook_base}</code>\n"
    "📡 وضعیت وب‌هوک تلگرام: {webhook_status}\n"
    "⏱ وضعیت Cron یک‌دقیقه‌ای: {cron_status}\n"
    "🔒 قفل نصب (<code>/setup</code>): <b>{setup_lock}</b>\n\n"
    "<i>در هاست اشتراکی همه‌ی کارهای پس‌زمینه از طریق Cron یک‌دقیقه‌ای و {update_note}</i>"
)

WH_OK = "✅ متصل (<code>{url}</code> · صف: {pending})"
WH_MISMATCH = "⚠️ آدرس متفاوت است: <code>{url}</code>"
WH_EMPTY = "⚠️ ثبت نشده است"
WH_ERR = "⚠️ خطا در بررسی ({error})"

CRON_NONE = "⏳ هنوز اجرا نشده (حتماً Cron را در cPanel تنظیم کنید)"
CRON_STATUS = "✅ آخرین اجرا: {at} · اجراشده: {ran} تسک · زمان: {ms}ms"

SYNC_NO_DOMAIN = "❗️ ابتدا دامنه وب‌هوک را با «تغییر دامنه 🌐» ثبت کنید."
SYNC_OK = "✅ وب‌هوک تلگرام با موفقیت روی <code>{url}</code> تنظیم شد."
SYNC_FAIL = "❌ تنظیم وب‌هوک ناموفق بود: <code>{error}</code>"

ASK_DOMAIN = (
    "🌐 <b>دامنه وب‌هوک ربات را بفرستید</b>\n\n"
    "آدرس باید با <code>https://</code> شروع شود و بدون مسیر اضافه باشد:\n"
    "مثال: <code>https://bot.example.com</code>\n\n"
    "دامنه فعلی: <code>{current}</code>"
)
DOMAIN_INVALID = "❗️ دامنه نامعتبر است؛ باید با <code>https://</code> شروع شود (مثال: <code>https://bot.example.com</code>)."
DOMAIN_SAVED = "✅ دامنه وب‌هوک به <code>{domain}</code> تغییر یافت{webhook_note}"

CRON_RUNNING = "⏳ در حال اجرای دستی تسک‌های پس‌زمینه…"
CRON_RAN = (
    "✅ <b>تسک‌های پس‌زمینه اجرا شدند</b>\n"
    "• تعداد تسک‌های اجراشده: <b>{count}</b> ({names})\n"
    "• مدت اجرا: <b>{ms}</b> میلی‌ثانیه"
)
CRON_BUSY = "⏳ یک Cron در حال اجراست؛ چند ثانیه بعد دوباره امتحان کنید."

CRON_CMD_SCREEN = (
    "📋 <b>تنظیم Cron Job یک‌دقیقه‌ای در cPanel / DirectAdmin</b>\n\n"
    "<b>مراحل دقیق در cPanel:</b>\n"
    "۱) در صفحه اصلی cPanel (قسمت <b>Tools</b>) پایین بیایید تا بخش <b>Advanced</b> و روی <b>Cron Jobs</b> کلیک کنید.\n"
    "۲) زیر بخش <b>Add New Cron Job</b> منوی <b>Common Settings</b> را روی <code>Once Per Minute (* * * * *)</code> بگذارید "
    "<i>(یعنی همه ۵ کادر Minute / Hour / Day / Month / Weekday روی <code>*</code> باشد)</i>.\n"
    "۳) در کادر <b>Command</b> دستور زیر را Paste کنید و دکمه <b>Add New Cron Job</b> را بزنید:\n\n"
    "<code>{cmd}</code>\n\n"
    "🔗 آدرس مستقیم HTTP Cron:\n"
    "<code>{url}</code>\n\n"
    "<i>اگر Cron فعال باشد، چک جوین اجباری، منقضی‌شدن فاکتورها، بکاپ خودکار و چک لایسنس به‌صورت منظم انجام می‌شوند.</i>"
)

RELOADED = "✅ دستور ریلود (<code>tmp/restart.txt</code>) ثبت شد؛ Passenger در درخواست بعدی ربات را با کد جدید بارگذاری می‌کند."
RELOAD_FAIL = "⚠️ نوشتن فایل <code>tmp/restart.txt</code> ممکن نشد؛ دسترسی پوشه را بررسی کنید."

DEL_WH_CONFIRM = (
    "🗑 <b>حذف وب‌هوک برای انتقال به سرور لینوکس</b>\n\n"
    "اگر ربات را به سرور لینوکس (حالت Polling) منتقل کرده‌اید، باید وب‌هوک را از این ربات پاک کنید تا سرور جدید پیام‌ها را دریافت کند.\n\n"
    "آیا مطمئن هستید؟"
)
DEL_WH_DONE = "✅ وب‌هوک تلگرام پاک شد. اکنون می‌توانید ربات را روی سرور لینوکس (Polling) روشن کنید."
DEL_WH_FAIL = "❌ حذف وب‌هوک ناموفق بود: <code>{error}</code>"
