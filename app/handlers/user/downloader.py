"""User-facing YouTube & Instagram media downloader, quality picker, volume plans, and test claim."""

from __future__ import annotations

import contextlib
import secrets
from html import escape as esc
from typing import Any

from aiogram import Bot, F, Router
from aiogram.filters import StateFilter
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import User
from app.filters import IsPrivate
from app.keyboards.common import MenuCB, insufficient_balance
from app.keyboards.wallet import WalletCB
from app.services import downloader as dl_svc
from app.services.settings import K
from app.services.wallet import InsufficientBalance, change_balance
from app.texts import common
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.text import fit, money

router = Router(name="user.downloader")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

_CACHE: dict[str, dict[str, Any]] = {}  # token -> {"url": ..., "platform": ..., "info": MediaInfo}


class DlCB(CallbackData, prefix="udl"):
    """action: home | send_link | pick | plans | plan | buy | test"""

    action: str
    tok: str = ""
    key: str = ""
    id: int = 0


class DlStates(StatesGroup):
    wait_link = State()


def _home_kb(quota: dict[str, Any], *, test_enabled: bool, test_mb: int) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(green("🔗 ارسال لینک دانلود", DlCB(action="send_link")))
    if test_enabled and not quota.get("test_claimed") and test_mb > 0:
        kb.row(
            blue("💳 خرید حجم", DlCB(action="plans")),
            blue(f"🧪 تست ({test_mb} MB)", DlCB(action="test")),
        )
    else:
        kb.row(blue("💳 خرید حجم دانلودر", DlCB(action="plans")))
    kb.back(MenuCB(action="home"))
    return kb.markup()


async def show_downloader_home(event: CallbackQuery | Message, app: App, user: User, note: str = "") -> None:
    if not await app.settings.get(K.DL_ENABLED):
        if isinstance(event, CallbackQuery):
            await event.answer("⛔️ بخش دانلودر در حال حاضر غیرفعال است.", show_alert=True)
        return
    quota = await dl_svc.get_user_quota(app, user.id)
    test_enabled = bool(await app.settings.get(K.DL_TEST_ENABLED))
    test_mb = int(await app.settings.get(K.DL_TEST_MB) or 0)
    free_line = (
        f"\n• 🎁 دانلود رایگان: <b>{quota['free_remaining']}</b> از {quota['free_limit']} عدد"
        if quota.get("free_enabled")
        else ""
    )
    text = (
        "📥 <b>دانلودر هوشمند یوتیوب و اینستاگرام</b>\n\n"
        "لینک ویدیو، ریلز، پست یا استوری خود را همینجا ارسال کنید تا با کیفیت دلخواه دانلود و برایتان ارسال شود.\n\n"
        f"• 📦 حجم کل شما: <b>{dl_svc.fmt_mb(quota['limit_mb'])}</b>\n"
        f"• 📊 حجم مصرف‌شده: <b>{dl_svc.fmt_mb(quota['used_mb'])}</b>\n"
        f"• ✅ حجم باقیمانده: <b>{dl_svc.fmt_mb(quota['remaining_mb'])}</b>"
        f"{free_line}"
    )
    if note:
        text = f"{note}\n\n{text}"
    await render(event, app, text, _home_kb(quota, test_enabled=test_enabled, test_mb=test_mb))


@router.callback_query(MenuCB.filter(F.action == "downloader"))
async def cb_home(call: CallbackQuery, state: FSMContext, app: App, user: User) -> None:
    await state.clear()
    await show_downloader_home(call, app, user)


@router.callback_query(DlCB.filter(F.action == "home"))
async def cb_dl_home(call: CallbackQuery, state: FSMContext, app: App, user: User) -> None:
    await state.clear()
    await show_downloader_home(call, app, user)


@router.callback_query(DlCB.filter(F.action == "send_link"))
async def cb_send_link(call: CallbackQuery, state: FSMContext, app: App) -> None:
    if not await app.settings.get(K.DL_ENABLED):
        await call.answer("⛔️ بخش دانلودر غیرفعال است.", show_alert=True)
        return
    await state.set_state(DlStates.wait_link)
    await render(
        call,
        app,
        "🔗 <b>ارسال لینک دانلود</b>\n\nلینک یوتیوب (ویدیو/شورتس) یا اینستاگرام (پست/ریلز/استوری) را ارسال کنید:",
        Kb().cancel(DlCB(action="home")).markup(),
    )


@router.callback_query(DlCB.filter(F.action == "test"))
async def cb_claim_test(call: CallbackQuery, app: App, user: User) -> None:
    if not await app.settings.get(K.DL_ENABLED) or not await app.settings.get(K.DL_TEST_ENABLED):
        await call.answer("⛔️ تست دانلودر در حال حاضر غیرفعال است.", show_alert=True)
        return
    quota = await dl_svc.get_user_quota(app, user.id)
    if quota.get("test_claimed"):
        await call.answer("❗️ شما قبلاً تست رایگان دانلودر را دریافت کرده‌اید.", show_alert=True)
        return
    test_mb = int(await app.settings.get(K.DL_TEST_MB) or 0)
    if test_mb <= 0:
        await call.answer("❗️ حجم تست دانلودر تنظیم نشده است.", show_alert=True)
        return
    await dl_svc.add_user_quota(app, user.id, test_mb, mark_test=True)
    await call.answer(f"✅ {test_mb} مگابایت حجم تست دانلودر فعال شد!", show_alert=True)
    await show_downloader_home(call, app, user, f"🧪 <b>{test_mb} MB</b> حجم تست رایگان به حساب شما اضافه شد!")


@router.callback_query(DlCB.filter(F.action == "plans"))
async def cb_plans(call: CallbackQuery, app: App, user: User) -> None:
    plans = await dl_svc.list_plans(app)
    quota = await dl_svc.get_user_quota(app, user.id)
    kb = Kb()
    lines = [
        "💳 <b>فروش حجم دانلودر یوتیوب و اینستاگرام</b>\n",
        f"• ✅ حجم باقیمانده فعلی: <b>{dl_svc.fmt_mb(quota['remaining_mb'])}</b>",
        f"• 👛 موجودی کیف پول: <b>{money(user.balance)}</b>\n",
    ]
    if not plans:
        lines.append("❗️ در حال حاضر پلنی ثبت نشده است.")
    else:
        for p in plans:
            pid = int(p["id"])
            mb = int(p.get("mb") or 0)
            price = int(p.get("price") or 0)
            desc = str(p.get("desc") or "").strip()
            lines.append(f"📦 <b>{esc(p['title'])}</b> — {dl_svc.fmt_mb(mb)} · <b>{money(price)}</b>")
            if desc:
                lines.append(f"   <i>{esc(desc)}</i>")
            kb.row(green(fit(f"📦 {p['title']}", 26), DlCB(action="plan", id=pid)))
    kb.back(DlCB(action="home"))
    await render(call, app, "\n".join(lines), kb.markup())


@router.callback_query(DlCB.filter(F.action == "plan"))
async def cb_plan_preview(call: CallbackQuery, callback_data: DlCB, app: App, user: User) -> None:
    plans = await dl_svc.list_plans(app)
    plan = next((p for p in plans if int(p.get("id") or 0) == int(callback_data.id)), None)
    if plan is None:
        await call.answer("❗️ پلن مورد نظر پیدا نشد.", show_alert=True)
        return
    pid = int(plan["id"])
    price = int(plan.get("price") or 0)
    mb = int(plan.get("mb") or 0)
    desc = str(plan.get("desc") or "").strip()
    text = (
        f"📦 <b>{esc(plan['title'])}</b>\n\n"
        f"• 📊 حجم: <b>{dl_svc.fmt_mb(mb)}</b>\n"
        f"• 💰 مبلغ قابل پرداخت: <b>{money(price)}</b>\n"
        f"• 👛 موجودی کیف پول شما: <b>{money(user.balance)}</b>\n"
        + (f"• 📄 توضیحات: <i>{esc(desc)}</i>\n" if desc else "")
        + "\nروش پرداخت را انتخاب کنید:"
    )
    kb = (
        Kb()
        .row(
            green("💳 پرداخت از کیف پول", DlCB(action="buy", id=pid)),
            blue("💰 شارژ مستقیم", WalletCB(action="topup")),
        )
        .back(DlCB(action="plans"))
    )
    await render(call, app, text, kb.markup())


@router.callback_query(DlCB.filter(F.action == "buy"))
async def cb_buy_plan(
    call: CallbackQuery, callback_data: DlCB, app: App, session: AsyncSession, user: User
) -> None:
    plans = await dl_svc.list_plans(app)
    plan = next((p for p in plans if int(p.get("id") or 0) == int(callback_data.id)), None)
    if plan is None:
        await call.answer("❗️ پلن مورد نظر پیدا نشد.", show_alert=True)
        return
    price = int(plan.get("price") or 0)
    mb = int(plan.get("mb") or 0)
    if price > 0:
        try:
            await change_balance(
                session,
                user.id,
                -price,
                reason="downloader",
                description=f"خرید حجم دانلودر: {plan['title']} ({mb} MB)",
            )
            await session.commit()
        except InsufficientBalance as exc:
            text = common.INSUFFICIENT_BALANCE.format(
                balance=money(exc.balance), price=money(exc.required), missing=money(exc.missing)
            )
            await render(call, app, text, insufficient_balance(exc.missing, DlCB(action="plans")))
            return
    await dl_svc.add_user_quota(app, user.id, mb)
    await session.refresh(user)
    await call.answer(f"✅ {dl_svc.fmt_mb(mb)} حجم دانلودر فعال شد!", show_alert=True)
    note = (
        f"✅ پکیج <b>{esc(plan['title'])}</b> ({dl_svc.fmt_mb(mb)}) با موفقیت فعال شد!\n"
        f"• 💳 کسر از کیف پول: <b>{money(price)}</b>\n"
        f"• 👛 موجودی فعلی کیف پول: <b>{money(user.balance)}</b>"
    )
    await show_downloader_home(call, app, user, note)


async def _present_media_options(message: Message, app: App, platform: str, url: str) -> None:
    wait_msg = await message.answer("⏳ در حال بررسی لینک و دریافت کیفیت‌ها...")
    try:
        info = await dl_svc.fetch_info(app, platform, url)
    except Exception as exc:
        with contextlib.suppress(Exception):
            await wait_msg.edit_text(f"❗️ خطا در دریافت اطلاعات لینک:\n<code>{esc(str(exc)[:180])}</code>")
        return

    tok = secrets.token_hex(5)
    _CACHE[tok] = {"url": url, "platform": platform, "info": info}
    if len(_CACHE) > 200:
        _CACHE.pop(next(iter(_CACHE)))

    kb = Kb()
    video_fmts = [f for f in info.formats if not f.is_audio]
    audio_fmts = [f for f in info.formats if f.is_audio]
    for f in video_fmts:
        kb.row(blue(f.label, DlCB(action="pick", tok=tok, key=f.key)))
    if audio_fmts:
        kb.row(*[blue(f.label, DlCB(action="pick", tok=tok, key=f.key)) for f in audio_fmts[:2]])
    kb.back(DlCB(action="home"))

    dur_line = f"\nزمان: {dl_svc.fmt_duration_fa(info.duration_sec)}" if info.duration_sec else ""
    caption = f"<b>{esc(info.title)}</b>{dur_line}\n\nکدوم کیفیت رو میخوای؟ روش کلیک کن👇"

    with contextlib.suppress(Exception):
        await wait_msg.delete()

    if info.thumbnail:
        try:
            await message.answer_photo(info.thumbnail, caption=caption[:1024], reply_markup=kb.markup())
            return
        except Exception:
            pass
    await message.answer(caption, reply_markup=kb.markup())


@router.message(DlStates.wait_link, F.text)
async def msg_wait_link(message: Message, state: FSMContext, app: App) -> None:
    found = dl_svc.extract_supported_url(message.text)
    if not found:
        await render(
            message,
            app,
            "❗️ لطفاً یک لینک معتبر یوتیوب یا اینستاگرام ارسال کنید:",
            Kb().cancel(DlCB(action="home")).markup(),
        )
        return
    await state.clear()
    await _present_media_options(message, app, found[0], found[1])


@router.message(StateFilter(None), F.text.regexp(r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com|youtu\.be|instagram\.com)/"))
async def msg_auto_link(message: Message, app: App) -> None:
    if not await app.settings.get(K.DL_ENABLED):
        return
    found = dl_svc.extract_supported_url(message.text)
    if not found:
        return
    await _present_media_options(message, app, found[0], found[1])


@router.callback_query(DlCB.filter(F.action == "pick"))
async def cb_pick_quality(call: CallbackQuery, callback_data: DlCB, app: App, bot: Bot, user: User) -> None:
    if not await app.settings.get(K.DL_ENABLED):
        await call.answer("⛔️ بخش دانلودر غیرفعال است.", show_alert=True)
        return
    cached = _CACHE.get(callback_data.tok)
    if not cached:
        await call.answer("❗️ زمان این لینک منقضی شده است؛ دوباره لینک را ارسال کنید.", show_alert=True)
        return
    info: dl_svc.MediaInfo = cached["info"]
    fmt = next((f for f in info.formats if f.key == callback_data.key), None)
    if fmt is None:
        await call.answer("❗️ کیفیت مورد نظر پیدا نشد.", show_alert=True)
        return

    quota = await dl_svc.get_user_quota(app, user.id)
    use_free = bool(quota.get("free_enabled") and quota.get("free_remaining", 0) > 0)
    if not use_free and quota["remaining_mb"] < max(0.5, fmt.est_mb * 0.85):
        test_on = bool(await app.settings.get(K.DL_TEST_ENABLED)) and not quota.get("test_claimed")
        test_mb = int(await app.settings.get(K.DL_TEST_MB) or 0)
        kb = Kb()
        if test_on and test_mb > 0:
            kb.row(
                green("💳 خرید حجم", DlCB(action="plans")),
                blue(f"🧪 تست ({test_mb} MB)", DlCB(action="test")),
            )
        else:
            kb.row(green("💳 خرید حجم", DlCB(action="plans")))
        kb.back(DlCB(action="home"))
        await render(
            call,
            app,
            f"⚠️ <b>حجم دانلودر شما کافی نیست!</b>\n\n"
            f"• 📦 حجم فایل انتخابی: حدود <b>{dl_svc.fmt_mb(fmt.est_mb)}</b>\n"
            f"• ✅ حجم باقیمانده شما: <b>{dl_svc.fmt_mb(quota['remaining_mb'])}</b>\n\n"
            f"برای دانلود، تست بگیرید یا حجم دانلودر خریداری کنید:",
            kb.markup(),
        )
        return

    await call.answer("⏳ در حال دانلود و آماده‌سازی فایل...")
    header = f"⏬ در حال دانلود <b>{esc(fit(info.title, 45))}</b> ({esc(fmt.label)})"
    status_msg = await bot.send_message(user.id, f"{header}\n{dl_svc.format_progress_bar(0, 0, fmt.est_mb)}")
    media: dl_svc.DownloadedMedia | None = None

    async def _on_progress(pct: float, dl_mb: float, tot_mb: float, stage: str) -> None:
        with contextlib.suppress(Exception):
            await status_msg.edit_text(f"{header}\n{dl_svc.format_progress_bar(pct, dl_mb, tot_mb, stage)}")

    try:
        media = await dl_svc.download_media(
            app, info.url, fmt.format_id, is_audio=fmt.is_audio, bitrate=fmt.bitrate, on_progress=_on_progress
        )
        max_mb = int(await app.settings.get(K.DL_MAX_FILE_MB) or 50)
        if media.size_mb > max_mb:
            await status_msg.edit_text(
                f"⚠️ حجم فایل دانلودشده (<b>{media.size_mb:.1f} MB</b>) بیشتر از سقف مجاز تلگرام ({max_mb} MB) است. لطفاً کیفیت پایین‌تری انتخاب کنید."
            )
            return
        if not use_free:
            quota = await dl_svc.get_user_quota(app, user.id)
            if quota["remaining_mb"] < media.size_mb:
                await status_msg.edit_text(
                    f"⚠️ حجم واقعی فایل (<b>{media.size_mb:.1f} MB</b>) بیشتر از حجم باقیمانده شما (<b>{quota['remaining_mb']:.1f} MB</b>) است."
                )
                return

        inp = FSInputFile(media.path)
        cap = f"📥 <b>{esc(media.title)}</b>\n📦 حجم: <b>{media.size_mb:.1f} MB</b>"
        if media.media_type == "audio":
            await bot.send_audio(user.id, inp, caption=cap[:1024])
        elif media.media_type == "photo":
            await bot.send_photo(user.id, inp, caption=cap[:1024])
        else:
            await bot.send_video(user.id, inp, caption=cap[:1024], supports_streaming=True)

        if use_free:
            new_q = await dl_svc.consume_free_download(app, user.id)
            await status_msg.edit_text(
                f"✅ ارسال شد! (از سهمیه دانلود رایگان کسر شد · باقیمانده: <b>{new_q['free_remaining']}</b> عدد)"
            )
        else:
            new_q = await dl_svc.consume_quota(app, user.id, media.size_mb)
            await status_msg.edit_text(
                f"✅ ارسال شد! ({media.size_mb:.1f} MB از حجم شما کسر شد · باقیمانده: <b>{dl_svc.fmt_mb(new_q['remaining_mb'])}</b>)"
            )
    except Exception as exc:
        with contextlib.suppress(Exception):
            await status_msg.edit_text(f"❗️ خطا در دانلود فایل:\n<code>{esc(str(exc)[:180])}</code>")
    finally:
        dl_svc.cleanup_media(media)
