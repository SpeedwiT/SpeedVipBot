"""Admin management for YouTube & Instagram Downloader: master toggle, direct admin download,
user default quota, editable volume plans, and test downloader quota settings."""

from __future__ import annotations

import contextlib
import secrets
from html import escape as esc

from aiogram import Bot, F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardMarkup, InputMediaPhoto, Message

from app.core.context import App
from app.filters import IsAdmin, IsPrivate
from app.keyboards.common import AdminCB
from app.services import downloader as dl_svc
from app.services import filehost
from app.services.settings import K
from app.ui.buttons import Kb, blue, button, green, red
from app.ui.screen import render
from app.utils.text import fit, money, parse_int

router = Router(name="admin.downloader")
router.message.filter(IsAdmin(), IsPrivate())
router.callback_query.filter(IsAdmin(), IsPrivate())

_ADMIN_CACHE: dict[str, dl_svc.MediaInfo] = {}


class AdlCB(CallbackData, prefix="adl"):
    """action: home | toggle | dl_start | dl_pick | quota | test_menu | test_toggle | test_mb |
    plans | plan_add | plan_view | plan_edit | plan_del"""

    action: str
    id: int = 0
    arg: str = ""
    tok: str = ""


class AdlStates(StatesGroup):
    dl_link = State()
    set_quota = State()
    set_test_mb = State()
    set_free_count = State()
    set_ig_cookies = State()
    ig_login_user = State()
    ig_login_pass = State()
    ig_login_code = State()
    plan_title = State()
    plan_mb = State()
    plan_price = State()
    plan_desc = State()
    plan_edit_val = State()


async def show_home(event: CallbackQuery | Message, app: App, note: str = "") -> None:
    enabled = bool(await app.settings.get(K.DL_ENABLED))
    def_mb = int(await app.settings.get(K.DL_DEFAULT_QUOTA_MB) or 0)
    test_on = bool(await app.settings.get(K.DL_TEST_ENABLED))
    test_mb = int(await app.settings.get(K.DL_TEST_MB) or 0)
    free_on = bool(await app.settings.get(K.DL_FREE_ENABLED))
    free_cnt = int(await app.settings.get(K.DL_FREE_COUNT) or 0)
    ig_ok = bool(str(await app.settings.get(K.DL_IG_COOKIES) or "").strip())
    plans = await dl_svc.list_plans(app)
    text = (
        "📥 <b>مدیریت دانلودر یوتیوب و اینستاگرام</b>\n\n"
        f"• وضعیت کلی: <b>{'✅ روشن' if enabled else '⛔️ خاموش'}</b>\n"
        f"• سقف حجم پیش‌فرض کاربران: <b>{dl_svc.fmt_mb(def_mb)}</b>\n"
        f"• تست دانلودر: <b>{'✅ روشن' if test_on else '⛔️ خاموش'}</b> ({test_mb} MB)\n"
        f"• دانلود رایگان تعدادی: <b>{'✅ روشن' if free_on else '⛔️ خاموش'}</b> ({free_cnt} عدد)\n"
        f"• کوکی استوری اینستا: <b>{'✅ ثبت شده' if ig_ok else '⚠️ تنظیم نشده'}</b>\n"
        f"• تعداد پلن‌های فروش حجم: <b>{len(plans)}</b> پلن"
    )
    if note:
        text = f"{note}\n\n{text}"
    kb = (
        Kb()
        .row(
            red("⛔️ خاموش کردن", AdlCB(action="toggle")) if enabled else green("✅ روشن کردن", AdlCB(action="toggle")),
            green("📥 دانلود مستقیم", AdlCB(action="dl_start")),
        )
        .row(
            blue("📊 سقف پیش‌فرض", AdlCB(action="quota")),
            blue(f"📦 پلن‌ها ({len(plans)})", AdlCB(action="plans")),
        )
        .row(
            blue("🧪 تنظیمات تست", AdlCB(action="test_menu")),
            blue("🎁 دانلود رایگان", AdlCB(action="free_menu")),
        )
        .row(blue("🍪 کوکی استوری اینستا", AdlCB(action="ig_cookies")))
        .back(AdminCB(section="home"))
    )
    await render(event, app, text, kb.markup())


@router.callback_query(AdminCB.filter(F.section == "downloader"))
async def cb_section(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_home(call, app)


@router.callback_query(AdlCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await show_home(call, app)


@router.callback_query(AdlCB.filter(F.action == "toggle"))
async def cb_toggle(call: CallbackQuery, app: App) -> None:
    cur = bool(await app.settings.get(K.DL_ENABLED))
    await app.settings.set(K.DL_ENABLED, not cur)
    await show_home(call, app, "✅ دانلودر روشن شد." if not cur else "⛔️ دانلودر خاموش شد.")


# ---- Admin Direct Download ----


@router.callback_query(AdlCB.filter(F.action == "dl_start"))
async def cb_dl_start(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdlStates.dl_link)
    await render(
        call,
        app,
        "📥 <b>دانلود مستقیم ادمین (بدون محدودیت حجم)</b>\n\nلینک یوتیوب یا اینستاگرام را ارسال کنید:",
        Kb().cancel(AdlCB(action="home")).markup(),
    )


def _admin_ig_slide_view(info: dl_svc.MediaInfo, tok: str, idx: int) -> tuple[str | None, str, InlineKeyboardMarkup]:
    total = len(info.slides)
    idx = idx % total
    slide = info.slides[idx]
    kind_lbl = "🎬 ویدیو" if slide["media_type"] == "video" else "🖼 تصویر"
    kb = Kb()
    kb.row(
        blue("⏮ قبلی", AdlCB(action="ig_nav", tok=tok, id=(idx - 1) % total)),
        blue(f"{idx + 1} / {total}", AdlCB(action="noop")),
        blue("⏭ بعدی", AdlCB(action="ig_nav", tok=tok, id=(idx + 1) % total)),
    )
    kb.row(green("📥 دانلود همین اسلاید", AdlCB(action="ig_one", tok=tok, id=idx)))
    kb.row(blue(f"📦 دانلود همه ({total} فایل)", AdlCB(action="dl_pick", tok=tok, arg="ig_best")))
    kb.back(AdlCB(action="home"))
    cap = f"<b>{esc(fit(info.title, 100))}</b>\n\n📸 اسلاید <b>{idx + 1}</b> از <b>{total}</b> ({kind_lbl})"
    return (slide.get("thumb") or info.thumbnail), cap, kb.markup()


@router.message(AdlStates.dl_link, F.text)
async def msg_admin_dl_link(message: Message, state: FSMContext, app: App) -> None:
    found = dl_svc.extract_supported_url(message.text)
    if not found:
        await render(message, app, "❗️ لینک معتبر یوتیوب یا اینستاگرام ارسال کنید:", Kb().cancel(AdlCB(action="home")).markup())
        return
    await state.clear()
    wait_msg = await message.answer("⏳ در حال دریافت اطلاعات...")
    try:
        info = await dl_svc.fetch_info(app, found[0], found[1])
    except Exception as exc:
        with contextlib.suppress(Exception):
            await wait_msg.edit_text(f"❗️ خطا:\n<code>{esc(str(exc)[:180])}</code>")
        return
    tok = secrets.token_hex(5)
    _ADMIN_CACHE[tok] = info
    with contextlib.suppress(Exception):
        await wait_msg.delete()

    if found[0] == "instagram" and len(info.slides) > 1:
        photo_url, cap, markup = _admin_ig_slide_view(info, tok, 0)
        if photo_url:
            try:
                await message.answer_photo(photo_url, caption=cap[:1024], reply_markup=markup)
                return
            except Exception:
                pass
        await message.answer(cap, reply_markup=markup)
        return

    kb = Kb()
    v_fmts = [f for f in info.formats if not f.is_audio]
    a_fmts = [f for f in info.formats if f.is_audio]
    for f in v_fmts:
        kb.row(blue(f.label, AdlCB(action="dl_pick", tok=tok, arg=f.key)))
    if a_fmts:
        kb.row(*[blue(f.label, AdlCB(action="dl_pick", tok=tok, arg=f.key)) for f in a_fmts[:2]])
    kb.back(AdlCB(action="home"))
    dur = f"\nزمان: {dl_svc.fmt_duration_fa(info.duration_sec)}" if info.duration_sec else ""
    if found[0] == "instagram":
        cap = f"<b>{esc(fit(info.title, 100))}</b>{dur}\n\nپست اینستاگرام آماده دانلود است 👇"
    else:
        cap = f"<b>{esc(fit(info.title, 100))}</b>{dur}\n\nکدوم کیفیت رو میخوای؟ روش کلیک کن👇"
    if info.thumbnail:
        try:
            await message.answer_photo(info.thumbnail, caption=cap[:1024], reply_markup=kb.markup())
            return
        except Exception:
            pass
    await message.answer(cap, reply_markup=kb.markup())


@router.callback_query(AdlCB.filter(F.action == "noop"))
async def cb_admin_noop(call: CallbackQuery) -> None:
    await call.answer()


@router.callback_query(AdlCB.filter(F.action == "ig_nav"))
async def cb_admin_ig_nav(call: CallbackQuery, callback_data: AdlCB) -> None:
    info = _ADMIN_CACHE.get(callback_data.tok)
    if info is None:
        await call.answer("❗️ لینک منقضی شده؛ دوباره ارسال کنید.", show_alert=True)
        return
    if not info.slides:
        await call.answer()
        return
    await call.answer()
    photo_url, cap, markup = _admin_ig_slide_view(info, callback_data.tok, int(callback_data.id or 0))
    if isinstance(call.message, Message):
        if photo_url:
            try:
                await call.message.edit_media(InputMediaPhoto(media=photo_url, caption=cap[:1024]), reply_markup=markup)
                return
            except Exception:
                pass
        with contextlib.suppress(Exception):
            await call.message.edit_caption(caption=cap[:1024], reply_markup=markup)


@router.callback_query(AdlCB.filter(F.action == "ig_one"))
async def cb_admin_ig_one(call: CallbackQuery, callback_data: AdlCB, app: App, bot: Bot) -> None:
    info = _ADMIN_CACHE.get(callback_data.tok)
    if info is None:
        await call.answer("❗️ لینک منقضی شده؛ دوباره ارسال کنید.", show_alert=True)
        return
    if not info.slides:
        await call.answer("❗️ اسلاید پیدا نشد.", show_alert=True)
        return
    idx = int(callback_data.id or 0) % len(info.slides)
    slide = info.slides[idx]
    fmt = dl_svc.FormatOption(
        key="ig_one",
        label=f"اسلاید {idx + 1} از {len(info.slides)}",
        format_id="ig_slides",
        est_mb=1.5,
    )
    await _admin_execute_download(call, app, bot, info, fmt, ig_slides=[slide])


@router.callback_query(AdlCB.filter(F.action == "dl_pick"))
async def cb_admin_dl_pick(call: CallbackQuery, callback_data: AdlCB, app: App, bot: Bot) -> None:
    info = _ADMIN_CACHE.get(callback_data.tok)
    if info is None:
        await call.answer("❗️ لینک منقضی شده؛ دوباره ارسال کنید.", show_alert=True)
        return
    fmt = next((f for f in info.formats if f.key == callback_data.arg), None)
    if fmt is None:
        await call.answer("❗️ کیفیت پیدا نشد.", show_alert=True)
        return
    slides_arg = info.slides if (fmt.format_id == "ig_slides" and info.slides) else None
    await _admin_execute_download(call, app, bot, info, fmt, ig_slides=slides_arg)


async def _admin_execute_download(
    call: CallbackQuery,
    app: App,
    bot: Bot,
    info: dl_svc.MediaInfo,
    fmt: dl_svc.FormatOption,
    *,
    ig_slides: list[dict] | None = None,
) -> None:
    await call.answer("⏳ در حال دانلود...")
    uid = call.from_user.id
    header = f"⏬ در حال دانلود <b>{esc(fit(info.title, 45))}</b> ({esc(fmt.label)})"
    st = await bot.send_message(uid, f"{header}\n{dl_svc.format_progress_bar(0, 0, fmt.est_mb)}")
    media_list: list[dl_svc.DownloadedMedia] = []

    async def _on_progress(pct: float, dl_mb: float, tot_mb: float, stage: str) -> None:
        with contextlib.suppress(Exception):
            await st.edit_text(f"{header}\n{dl_svc.format_progress_bar(pct, dl_mb, tot_mb, stage)}")

    try:
        media_list = await dl_svc.download_media_list(
            app, info.url, fmt.format_id, is_audio=fmt.is_audio, bitrate=fmt.bitrate, on_progress=_on_progress, ig_slides=ig_slides
        )
        uname = str(await app.settings.get(K.BOT_USERNAME) or "").strip().lstrip("@")
        tag = f"\n🤖 @{uname}" if uname else ""
        for idx_m, m in enumerate(media_list, 1):
            part = f" ({idx_m}/{len(media_list)})" if len(media_list) > 1 else ""
            cap = f"📥 <b>{esc(m.title)}</b>{part}\n📦 حجم: <b>{m.size_mb:.1f} MB</b>{tag}"
            if m.size_mb > dl_svc.TG_MAX_UPLOAD_MB:
                with contextlib.suppress(Exception):
                    await st.edit_text(
                        f"☁️ حجم فایل (<b>{m.size_mb:.1f} MB</b>) بیش از ۵۰ مگابایت است؛ در حال ساخت لینک دانلود مستقیم..."
                    )
                dl_url, _ = await filehost.upload_bytes(app.http, m.path.name, m.path.read_bytes())
                if not dl_url:
                    await st.edit_text(
                        f"⚠️ حجم فایل (<b>{m.size_mb:.1f} MB</b>) بیشتر از سقف ۵۰ مگابایت تلگرام است و آپلود لینک ناموفق بود؛ کیفیت پایین‌تری انتخاب کنید."
                    )
                    return
                link_cap = f"🔗 <b>لینک دانلود مستقیم آماده شد!</b>\n\n{cap}"
                link_kb = Kb().row(
                    button(f"⬇️ دانلود مستقیم ({m.size_mb:.1f} MB)", url=dl_url),
                ).markup()
                sent_link = False
                if info.thumbnail:
                    try:
                        await bot.send_photo(uid, info.thumbnail, caption=link_cap[:1024], reply_markup=link_kb)
                        sent_link = True
                    except Exception:
                        pass
                if not sent_link:
                    await bot.send_message(uid, link_cap, reply_markup=link_kb)
                continue
            inp = FSInputFile(m.path)
            if m.media_type == "audio":
                await bot.send_audio(uid, inp, caption=cap[:1024])
            elif m.media_type == "photo":
                await bot.send_photo(uid, inp, caption=cap[:1024])
            else:
                await bot.send_video(uid, inp, caption=cap[:1024], supports_streaming=True)
        with contextlib.suppress(Exception):
            await st.delete()
    except Exception as exc:
        err_txt = str(exc)
        if "Entity Too Large" in err_txt:
            err_txt = "حجم فایل از سقف مجاز ۵۰ مگابایت تلگرام بیشتر است؛ کیفیت پایین‌تری انتخاب کنید."
        with contextlib.suppress(Exception):
            await st.edit_text(f"❗️ خطا در دانلود:\n<code>{esc(err_txt[:180])}</code>")
    finally:
        dl_svc.cleanup_media(media_list)


# ---- Default Quota ----


@router.callback_query(AdlCB.filter(F.action == "quota"))
async def cb_quota(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdlStates.set_quota)
    cur = int(await app.settings.get(K.DL_DEFAULT_QUOTA_MB) or 0)
    await render(
        call,
        app,
        f"📊 <b>سقف حجم پیش‌فرض دانلودر برای کاربران</b>\n\nمقدار فعلی: <b>{cur} MB</b>\nمقدار جدید را به مگابایت ارسال کنید (مثلاً <code>200</code> یا <code>0</code> برای بدون سهمیه رایگان):",
        Kb().cancel(AdlCB(action="home")).markup(),
    )


@router.message(AdlStates.set_quota, F.text)
async def msg_quota(message: Message, state: FSMContext, app: App) -> None:
    val = parse_int((message.text or "").strip())
    if val is None or val < 0 or val > 1_000_000:
        await render(message, app, "❗️ عدد معتبر به مگابایت وارد کنید (۰ تا ۱,۰۰۰,۰۰۰):", Kb().cancel(AdlCB(action="home")).markup())
        return
    await state.clear()
    await app.settings.set(K.DL_DEFAULT_QUOTA_MB, val)
    await show_home(message, app, f"✅ سقف حجم پیش‌فرض روی <b>{val} MB</b> تنظیم شد.")


# ---- Test Settings ----


async def _show_test_settings(event: CallbackQuery | Message, app: App, note: str = "") -> None:
    on = bool(await app.settings.get(K.DL_TEST_ENABLED))
    mb = int(await app.settings.get(K.DL_TEST_MB) or 0)
    text = (
        "🧪 <b>تنظیمات تست دانلودر</b>\n\n"
        f"• وضعیت تست دانلودر: <b>{'✅ فعال' if on else '⛔️ غیرفعال'}</b>\n"
        f"• حجم تست رایگان: <b>{mb} MB</b>"
    )
    if note:
        text = f"{note}\n\n{text}"
    kb = (
        Kb()
        .row(
            red("⛔️ خاموش کردن", AdlCB(action="test_toggle")) if on else green("✅ روشن کردن", AdlCB(action="test_toggle")),
            blue(f"📦 حجم ({mb} MB)", AdlCB(action="test_mb")),
        )
        .back(AdlCB(action="home"))
    )
    await render(event, app, text, kb.markup())


@router.callback_query(AdlCB.filter(F.action == "test_menu"))
async def cb_test_menu(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await _show_test_settings(call, app)


@router.callback_query(AdlCB.filter(F.action == "test_toggle"))
async def cb_test_toggle(call: CallbackQuery, app: App) -> None:
    cur = bool(await app.settings.get(K.DL_TEST_ENABLED))
    await app.settings.set(K.DL_TEST_ENABLED, not cur)
    await _show_test_settings(call, app, "✅ تست دانلودر فعال شد." if not cur else "⛔️ تست دانلودر غیرفعال شد.")


@router.callback_query(AdlCB.filter(F.action == "test_mb"))
async def cb_test_mb(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdlStates.set_test_mb)
    await render(call, app, "🧪 حجم تست دانلودر را به <b>مگابایت</b> وارد کنید (مثلاً <code>100</code>):", Kb().cancel(AdlCB(action="test_menu")).markup())


@router.message(AdlStates.set_test_mb, F.text)
async def msg_test_mb(message: Message, state: FSMContext, app: App) -> None:
    val = parse_int((message.text or "").strip())
    if val is None or val <= 0 or val > 100_000:
        await render(message, app, "❗️ عدد معتبر وارد کنید (۱ تا ۱۰۰,۰۰۰ مگابایت):", Kb().cancel(AdlCB(action="test_menu")).markup())
        return
    await state.clear()
    await app.settings.set(K.DL_TEST_MB, val)
    await _show_test_settings(message, app, f"✅ حجم تست دانلودر روی <b>{val} MB</b> تنظیم شد.")


# ---- Free Download Count Settings ----


async def _show_free_settings(event: CallbackQuery | Message, app: App, note: str = "") -> None:
    on = bool(await app.settings.get(K.DL_FREE_ENABLED))
    cnt = int(await app.settings.get(K.DL_FREE_COUNT) or 0)
    text = (
        "🎁 <b>تنظیمات دانلود رایگان تعدادی</b>\n\n"
        f"• وضعیت: <b>{'✅ فعال' if on else '⛔️ غیرفعال'}</b>\n"
        f"• تعداد مجاز برای هر کاربر: <b>{cnt} عدد</b>"
    )
    if note:
        text = f"{note}\n\n{text}"
    kb = (
        Kb()
        .row(
            red("⛔️ خاموش کردن", AdlCB(action="free_toggle")) if on else green("✅ روشن کردن", AdlCB(action="free_toggle")),
            blue(f"🔢 تعداد ({cnt})", AdlCB(action="free_count")),
        )
        .back(AdlCB(action="home"))
    )
    await render(event, app, text, kb.markup())


@router.callback_query(AdlCB.filter(F.action == "free_menu"))
async def cb_free_menu(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await _show_free_settings(call, app)


@router.callback_query(AdlCB.filter(F.action == "free_toggle"))
async def cb_free_toggle(call: CallbackQuery, app: App) -> None:
    cur = bool(await app.settings.get(K.DL_FREE_ENABLED))
    await app.settings.set(K.DL_FREE_ENABLED, not cur)
    await _show_free_settings(call, app, "✅ دانلود رایگان تعدادی فعال شد." if not cur else "⛔️ دانلود رایگان تعدادی غیرفعال شد.")


@router.callback_query(AdlCB.filter(F.action == "free_count"))
async def cb_free_count(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdlStates.set_free_count)
    await render(call, app, "🔢 تعداد دانلود رایگان مجاز برای هر کاربر را وارد کنید (مثلاً <code>3</code>):", Kb().cancel(AdlCB(action="free_menu")).markup())


@router.message(AdlStates.set_free_count, F.text)
async def msg_free_count(message: Message, state: FSMContext, app: App) -> None:
    val = parse_int((message.text or "").strip())
    if val is None or val <= 0 or val > 1000:
        await render(message, app, "❗️ عدد معتبر وارد کنید (۱ تا ۱۰۰۰):", Kb().cancel(AdlCB(action="free_menu")).markup())
        return
    await state.clear()
    await app.settings.set(K.DL_FREE_COUNT, val)
    await _show_free_settings(message, app, f"✅ تعداد دانلود رایگان روی <b>{val} عدد</b> تنظیم شد.")


# ---- Instagram Cookies for Stories ----


@router.callback_query(AdlCB.filter(F.action == "ig_cookies"))
async def cb_ig_cookies(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdlStates.set_ig_cookies)
    has_c = bool(str(await app.settings.get(K.DL_IG_COOKIES) or "").strip())
    kb = Kb().row(green("🔐 ورود با یوزر و پسوورد", AdlCB(action="ig_login")))
    if has_c:
        kb.row(red("🗑 حذف کوکی فعلی", AdlCB(action="ig_cookies_clear")))
    kb.cancel(AdlCB(action="home"))
    await render(
        call,
        app,
        "🍪 <b>تنظیم کوکی اینستاگرام (برای دانلود استوری)</b>\n\n"
        "استوری‌های اینستاگرام بدون لاگین قابل دانلود نیستند. می‌توانید یکی از روش‌های زیر را انجام دهید:\n\n"
        "<b>روش ۱ — ورود مستقیم:</b>\n"
        "دکمه <b>«🔐 ورود با یوزر و پسوورد»</b> را بزنید (با پشتیبانی از کد تایید پیامک/ایمیل/2FA).\n\n"
        "<b>روش ۲ — دریافت و ارسال <code>sessionid</code>:</b>\n"
        "۱. در مرورگر کامپیوتر وارد <code>instagram.com</code> شوید.\n"
        "۲. کلید <code>F12</code> را بزنید ← تب <b>Application</b> ← بخش <b>Cookies</b> ← <code>instagram.com</code>.\n"
        "۳. مقدار روبه‌روی <code>sessionid</code> را کپی کرده و همینجا ارسال کنید (یا فایل <code>cookies.txt</code> بفرستید):",
        kb.markup(),
    )


@router.callback_query(AdlCB.filter(F.action == "ig_login"))
async def cb_ig_login(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdlStates.ig_login_user)
    await render(
        call,
        app,
        "👤 <b>ورود به اکانت اینستاگرام</b>\n\nنام کاربری (Username) اینستاگرام را ارسال کنید:\n<i>(توصیه می‌شود از یک اکانت فرعی استفاده کنید.)</i>",
        Kb().cancel(AdlCB(action="ig_cookies")).markup(),
    )


@router.message(AdlStates.ig_login_user, F.text)
async def msg_ig_login_user(message: Message, state: FSMContext, app: App) -> None:
    uname = (message.text or "").strip().lstrip("@")
    if not uname or len(uname) > 60:
        await render(message, app, "❗️ نام کاربری معتبر ارسال کنید:", Kb().cancel(AdlCB(action="ig_cookies")).markup())
        return
    await state.update_data(ig_user=uname)
    await state.set_state(AdlStates.ig_login_pass)
    await render(
        message,
        app,
        f"🔑 رمز عبور اکانت <code>{esc(uname)}</code> را ارسال کنید:",
        Kb().cancel(AdlCB(action="ig_cookies")).markup(),
    )


@router.message(AdlStates.ig_login_pass, F.text)
async def msg_ig_login_pass(message: Message, state: FSMContext, app: App, bot: Bot) -> None:
    data = await state.get_data()
    uname = str(data.get("ig_user") or "")
    pwd = (message.text or "").strip()
    with contextlib.suppress(Exception):
        await message.delete()
    if not pwd:
        await render(message, app, "❗️ رمز عبور معتبر ارسال کنید:", Kb().cancel(AdlCB(action="ig_cookies")).markup())
        return

    admin_id = message.from_user.id
    wait_msg = await bot.send_message(admin_id, "⏳ در حال اتصال به اینستاگرام...")

    async def _on_need_code(channel: str) -> None:
        await state.set_state(AdlStates.ig_login_code)
        with contextlib.suppress(Exception):
            await wait_msg.edit_text(
                f"📲 <b>کد تایید ({esc(channel)})</b>\n\nاینستاگرام یک کد تایید به <b>{esc(channel)}</b> ارسال کرد.\nلطفاً کد ۶ رقمی را همینجا بفرستید:",
                reply_markup=Kb().cancel(AdlCB(action="ig_cookies")).markup(),
            )

    status, payload = await dl_svc.ig_login_attempt(admin_id, uname, pwd, _on_need_code)
    if status == "ok":
        await state.clear()
        await app.settings.set(K.DL_IG_COOKIES, payload)
        with contextlib.suppress(Exception):
            await wait_msg.delete()
        await show_home(message, app, f"✅ لاگین به <code>{esc(uname)}</code> موفق بود و کوکی استوری ذخیره شد!")
    elif status == "2fa":
        await state.set_state(AdlStates.ig_login_code)
        with contextlib.suppress(Exception):
            await wait_msg.edit_text(
                "🔐 <b>تایید دو مرحله‌ای (2FA)</b>\n\nکد ۶ رقمی تایید دو مرحله‌ای (پیامک یا اپلیکیشن Authenticator) را ارسال کنید:",
                reply_markup=Kb().cancel(AdlCB(action="ig_cookies")).markup(),
            )
    else:
        await state.clear()
        with contextlib.suppress(Exception):
            await wait_msg.delete()
        await show_home(message, app, f"❗️ خطا در ورود به اینستاگرام:\n<code>{esc(payload[:220])}</code>")


@router.message(AdlStates.ig_login_code, F.text)
async def msg_ig_login_code(message: Message, state: FSMContext, app: App, bot: Bot) -> None:
    code = (message.text or "").strip().replace(" ", "")
    admin_id = message.from_user.id
    mode = dl_svc.ig_submit_challenge_code(admin_id, code)
    if mode == "challenge":
        await state.clear()
        await bot.send_message(admin_id, "⏳ کد ارسال شد، در حال تکمیل ورود...")
        return
    if mode == "2fa":
        creds = dl_svc.ig_pending_creds(admin_id)
        if not creds:
            await state.clear()
            await show_home(message, app, "❗️ نشست ورود منقضی شد؛ دوباره تلاش کنید.")
            return
        wait_msg = await bot.send_message(admin_id, "⏳ در حال بررسی کد 2FA...")

        async def _noop(ch: str) -> None:
            pass

        status, payload = await dl_svc.ig_login_attempt(admin_id, creds[0], creds[1], _noop, twofa_code=code)
        await state.clear()
        with contextlib.suppress(Exception):
            await wait_msg.delete()
        if status == "ok":
            await app.settings.set(K.DL_IG_COOKIES, payload)
            await show_home(message, app, "✅ تایید دو مرحله‌ای موفق بود و کوکی استوری ذخیره شد!")
        else:
            await show_home(message, app, f"❗️ خطا در کد 2FA:\n<code>{esc(payload[:220])}</code>")
        return
    await state.clear()
    await show_home(message, app, "❗️ نشست ورود پیدا نشد؛ دوباره تلاش کنید.")


@router.callback_query(AdlCB.filter(F.action == "ig_cookies_clear"))
async def cb_ig_cookies_clear(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await app.settings.set(K.DL_IG_COOKIES, "")
    await show_home(call, app, "🗑 کوکی اینستاگرام حذف شد.")


@router.message(AdlStates.set_ig_cookies, F.document)
async def msg_ig_cookies_doc(message: Message, state: FSMContext, app: App, bot: Bot) -> None:
    doc = message.document
    if doc is None or (doc.file_size or 0) > 256_000:
        await render(message, app, "❗️ فایل معتبر نیست (حداکثر ۲۵۶ کیلوبایت).", Kb().cancel(AdlCB(action="home")).markup())
        return
    buf = await bot.download(doc)
    raw = buf.read().decode("utf-8", errors="ignore") if buf else ""
    if not raw.strip():
        await render(message, app, "❗️ فایل خالی است.", Kb().cancel(AdlCB(action="home")).markup())
        return
    await state.clear()
    await app.settings.set(K.DL_IG_COOKIES, raw.strip())
    await show_home(message, app, "✅ فایل کوکی اینستاگرام ذخیره شد! استوری‌ها آماده دانلود هستند.")


@router.message(AdlStates.set_ig_cookies, F.text)
async def msg_ig_cookies_text(message: Message, state: FSMContext, app: App) -> None:
    raw = (message.text or "").strip()
    if len(raw) < 10:
        await render(message, app, "❗️ مقدار کوکی یا sessionid معتبر نیست.", Kb().cancel(AdlCB(action="home")).markup())
        return
    await state.clear()
    await app.settings.set(K.DL_IG_COOKIES, raw)
    await show_home(message, app, "✅ کوکی / sessionid اینستاگرام ذخیره شد! استوری‌ها آماده دانلود هستند.")


# ---- Volume Plans CRUD ----


async def _show_plans(event: CallbackQuery | Message, app: App, note: str = "") -> None:
    plans = await dl_svc.list_plans(app)
    kb = Kb()
    for p in plans:
        kb.row(blue(fit(f"📦 {p['title']} ({dl_svc.fmt_mb(p['mb'])})", 32), AdlCB(action="plan_view", id=int(p["id"]))))
    kb.row(green("➕ افزودن پلن جدید", AdlCB(action="plan_add")))
    kb.back(AdlCB(action="home"))
    text = "📦 <b>مدیریت پلن‌های فروش حجم دانلودر</b>"
    if note:
        text = f"{note}\n\n{text}"
    await render(event, app, text, kb.markup())


@router.callback_query(AdlCB.filter(F.action == "plans"))
async def cb_plans(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.clear()
    await _show_plans(call, app)


@router.callback_query(AdlCB.filter(F.action == "plan_add"))
async def cb_plan_add(call: CallbackQuery, state: FSMContext, app: App) -> None:
    await state.set_state(AdlStates.plan_title)
    await render(call, app, "📝 نام پلن جدید را وارد کنید (مثلاً <code>پکیج ۲ گیگابایت</code>):", Kb().cancel(AdlCB(action="plans")).markup())


@router.message(AdlStates.plan_title, F.text)
async def msg_plan_title(message: Message, state: FSMContext, app: App) -> None:
    title = (message.text or "").strip()[:40]
    if not title:
        await render(message, app, "❗️ نام نامعتبر است:", Kb().cancel(AdlCB(action="plans")).markup())
        return
    await state.update_data(p_title=title)
    await state.set_state(AdlStates.plan_mb)
    await render(message, app, "📊 حجم پلن را به <b>مگابایت</b> وارد کنید (مثلاً <code>1024</code> برای ۱ گیگابایت):", Kb().cancel(AdlCB(action="plans")).markup())


@router.message(AdlStates.plan_mb, F.text)
async def msg_plan_mb(message: Message, state: FSMContext, app: App) -> None:
    mb = parse_int((message.text or "").strip())
    if mb is None or mb <= 0:
        await render(message, app, "❗️ حجم معتبر به مگابایت وارد کنید:", Kb().cancel(AdlCB(action="plans")).markup())
        return
    await state.update_data(p_mb=mb)
    await state.set_state(AdlStates.plan_price)
    await render(message, app, "💰 قیمت پلن را به <b>تومان</b> وارد کنید (مثلاً <code>50000</code>):", Kb().cancel(AdlCB(action="plans")).markup())


@router.message(AdlStates.plan_price, F.text)
async def msg_plan_price(message: Message, state: FSMContext, app: App) -> None:
    price = parse_int((message.text or "").strip())
    if price is None or price < 0:
        await render(message, app, "❗️ قیمت معتبر به تومان وارد کنید:", Kb().cancel(AdlCB(action="plans")).markup())
        return
    await state.update_data(p_price=price)
    await state.set_state(AdlStates.plan_desc)
    await render(message, app, "📄 توضیحات پلن را وارد کنید (یا <code>-</code> برای بدون توضیح):", Kb().cancel(AdlCB(action="plans")).markup())


@router.message(AdlStates.plan_desc, F.text)
async def msg_plan_desc(message: Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    desc = (message.text or "").strip()
    if desc == "-":
        desc = ""
    await state.clear()
    await dl_svc.add_plan(app, title=data["p_title"], mb=int(data["p_mb"]), price=int(data["p_price"]), desc=desc)
    await _show_plans(message, app, "✅ پلن جدید با موفقیت اضافه شد.")


async def _show_plan_card(event: CallbackQuery | Message, app: App, pid: int, note: str = "") -> None:
    plans = await dl_svc.list_plans(app)
    p = next((x for x in plans if int(x["id"]) == pid), None)
    if p is None:
        await _show_plans(event, app, "❗️ پلن پیدا نشد.")
        return
    text = (
        f"📦 <b>{esc(p['title'])}</b>\n\n"
        f"• حجم: <b>{dl_svc.fmt_mb(p['mb'])}</b> ({p['mb']} MB)\n"
        f"• قیمت: <b>{money(p['price'])}</b>\n"
        f"• توضیحات: {esc(p.get('desc') or '—')}"
    )
    if note:
        text = f"{note}\n\n{text}"
    kb = (
        Kb()
        .row(
            blue("✏️ نام", AdlCB(action="plan_edit", id=pid, arg="title")),
            blue("📊 حجم (MB)", AdlCB(action="plan_edit", id=pid, arg="mb")),
        )
        .row(
            blue("💰 قیمت", AdlCB(action="plan_edit", id=pid, arg="price")),
            blue("📄 توضیحات", AdlCB(action="plan_edit", id=pid, arg="desc")),
        )
        .row(red("🗑 حذف پلن", AdlCB(action="plan_del", id=pid)))
        .back(AdlCB(action="plans"))
    )
    await render(event, app, text, kb.markup())


@router.callback_query(AdlCB.filter(F.action == "plan_view"))
async def cb_plan_view(call: CallbackQuery, callback_data: AdlCB, state: FSMContext, app: App) -> None:
    await state.clear()
    await _show_plan_card(call, app, callback_data.id)


@router.callback_query(AdlCB.filter(F.action == "plan_del"))
async def cb_plan_del(call: CallbackQuery, callback_data: AdlCB, app: App) -> None:
    await dl_svc.delete_plan(app, callback_data.id)
    await _show_plans(call, app, "✅ پلن حذف شد.")


@router.callback_query(AdlCB.filter(F.action == "plan_edit"))
async def cb_plan_edit(call: CallbackQuery, callback_data: AdlCB, state: FSMContext, app: App) -> None:
    await state.set_state(AdlStates.plan_edit_val)
    await state.update_data(pe_id=callback_data.id, pe_field=callback_data.arg)
    prompts = {"title": "✏️ نام جدید پلن:", "mb": "📊 حجم جدید (مگابایت):", "price": "💰 قیمت جدید (تومان):", "desc": "📄 توضیحات جدید:"}
    await render(call, app, prompts.get(callback_data.arg, "مقدار جدید:"), Kb().cancel(AdlCB(action="plan_view", id=callback_data.id)).markup())


@router.message(AdlStates.plan_edit_val, F.text)
async def msg_plan_edit_val(message: Message, state: FSMContext, app: App) -> None:
    data = await state.get_data()
    pid = int(data.get("pe_id") or 0)
    field = str(data.get("pe_field") or "title")
    raw = (message.text or "").strip()
    if field in ("mb", "price"):
        val = parse_int(raw)
        if val is None or val < (1 if field == "mb" else 0):
            await render(message, app, "❗️ عدد معتبر وارد کنید:", Kb().cancel(AdlCB(action="plan_view", id=pid)).markup())
            return
        await dl_svc.update_plan(app, pid, **{field: val})
    else:
        await dl_svc.update_plan(app, pid, **{field: raw[:300 if field == "desc" else 40]})
    await state.clear()
    await _show_plan_card(message, app, pid, "✅ بروزرسانی شد.")
