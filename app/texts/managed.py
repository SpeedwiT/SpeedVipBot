"""Texts for the managed-hosting admin section (hosting customers' bots on the seller's server)."""

from __future__ import annotations

# ---- entry / buttons
BTN_MANAGED = "میزبانی ربات‌ها ☁️"
BTN_TOGGLE_ON = "فروش میزبانی: روشن ✅"
BTN_TOGGLE_OFF = "فروش میزبانی: خاموش ❌"
BTN_CAPACITY = "ظرفیت: {cap}"
BTN_REFRESH = "بروزرسانی وضعیت 🔄"
BTN_NEW = "افزودن ربات دستی ➕"

BTN_START = "روشن کردن ▶️"
BTN_STOP = "خاموش کردن ⏸"
BTN_RESTART = "ری‌استارت 🔄"
BTN_REBUILD = "بازسازی و اعمال آپدیت ♻️"
BTN_LOGS = "لاگ‌ها 📄"
BTN_REMOVE = "حذف کامل 🗑"
BTN_REMOVE_YES = "بله، حذف کن 🗑"
BTN_BACK = "بازگشت به میزبانی ⏮"

# ---- section
SECTION = (
    "☁️ <b>میزبانی ربات‌ها روی سرور شما</b>\n\n"
    "فروش میزبانی: <b>{state}</b>\n"
    "ظرفیت: <b>{cap}</b>  ·  ربات‌های فعال: <b>{live}</b>\n"
    "هاست‌ایجنت: {agent}\n\n"
    "هر ربات مشتری در یک کانتینر و دیتابیسِ جدا روی سرور شما اجرا می‌شود. یک ربات را برای مدیریت انتخاب کن 👇"
)
SECTION_EMPTY = "هنوز رباتی میزبانی نشده است."
AGENT_OK = "نصب و آماده ✅"
AGENT_MISSING = "نصب نیست ❗️ (روی سرور: <code>sudo SpeediT agent setup</code>)"

ROW = "{dot} {name} — {status}"
STATUS_FA = {
    "pending": "در صف", "provisioning": "در حال راه‌اندازی", "running": "آنلاین",
    "stopped": "خاموش", "error": "خطا", "removing": "در حال حذف", "removed": "حذف‌شده",
}

# ---- one bot
VIEW = (
    "☁️ <b>{name}</b>\n"
    "وضعیت: <b>{status}</b>{err}\n"
    "یوزرنیم: {username}\n"
    "شناسه ربات: <code>{bot_id}</code>\n"
    "ادمین ربات: <code>{admin}</code>\n"
    "دیتابیس: <code>{db}</code>\n"
    "مالک: {owner}\n"
    "ساخته‌شده: {created}\n"
    "{seen}"
)
ERR_LINE = "\n⚠️ خطا: <code>{err}</code>"
SEEN_LINE = "آخرین فعالیت: {seen}"
NO_SEEN = "هنوز گزارشی از ربات نرسیده است."

QUEUED = "✅ دستور ثبت شد؛ هاست‌ایجنت طی چند لحظه اعمال می‌کند."
AGENT_NOT_READY = "❗️ هاست‌ایجنت روی سرور نصب/در دسترس نیست. ابتدا روی سرور دستور نصب ایجنت را اجرا کن."
REMOVE_CONFIRM = "⚠️ حذف کامل «{name}» شامل کانتینر و دیتابیس آن است و برگشت‌پذیر نیست. مطمئنی؟"
LOGS_TITLE = "📄 لاگ‌های «{name}» (آخرین خطوط):"
LOGS_NONE = "لاگی موجود نیست (هنوز اجرا نشده یا ایجنت هنوز پاسخ نداده)."

# ---- add a bot manually
NEW_TOKEN = (
    "☁️ <b>افزودن ربات برای میزبانی</b>\n\n"
    "توکن ربات مشتری را بفرست (از @BotFather). ربات روی سرور شما با توکن و دیتابیس جدا اجرا می‌شود."
)
NEW_TOKEN_BAD = "❗️ توکن معتبر نیست یا با getMe تأیید نشد. دوباره بفرست."
NEW_ADMIN = "✅ ربات <b>@{username}</b> شناسایی شد.\nحالا شناسهٔ عددی ادمینِ این ربات (آیدی تلگرام مشتری) را بفرست."
NEW_ADMIN_BAD = "❗️ یک شناسهٔ عددی تلگرام بفرست."
NEW_CAP_FULL = "❗️ به سقف ظرفیت میزبانی رسیده‌ای. ابتدا ظرفیت را بیشتر کن یا یک ربات را حذف کن."
NEW_DONE = "✅ ربات ساخته شد و دستور راه‌اندازی برای هاست‌ایجنت ثبت شد."

# ---- capacity edit
CAP_PROMPT = "عدد ظرفیت (حداکثر تعداد ربات میزبانی‌شده) را بفرست. <b>۰</b> یعنی نامحدود."
CAP_BAD = "یک عدد صحیح ۰ تا ۵۰۰ بفرست."
CAP_SAVED = "✅ ظرفیت ذخیره شد: {cap}"
CAP_UNLIMITED = "نامحدود"

# ---- update all hosted bots ----
BTN_UPDATE_ALL = "🔄 به‌روزرسانی همهٔ ربات‌ها"
UPDATE_ALL_DONE = "🔄 درخواست به‌روزرسانی برای {n} ربات میزبان ثبت شد؛ هر کدام با آخرین نسخه بازسازی و ری‌استارت می‌شوند."
UPDATE_ALL_NONE = "ℹ️ رباتی برای به‌روزرسانی نیست."
