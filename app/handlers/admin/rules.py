"""Admin: Bot Rules & Terms management (AdminCB section='rules')."""

from __future__ import annotations

from html import escape as esc

from aiogram import F, Router
from aiogram.filters.callback_data import CallbackData
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from app.core.context import App
from app.filters import IsAdmin, IsPrivate
from app.keyboards.common import AdminCB
from app.services import custom_buttons as cb_svc
from app.services import rules as rules_svc
from app.services.settings import K
from app.ui.buttons import Kb, blue, green, red
from app.ui.screen import render
from app.utils.text import fit

router = Router(name="admin.rules")
router.callback_query.filter(IsAdmin(), IsPrivate())
router.message.filter(IsAdmin(), IsPrivate())

NOT_COMMAND = ~F.text.startswith("/")


class AdminRulesCB(CallbackData, prefix="arules"):
    action: str  # home | toggle | force | color | edit_text | edit_btn | edit_emoji | clear_emoji | reset
    id: int = 0


class RulesAdminStates(StatesGroup):
    text = State()
    btn_text = State()
    btn_emoji = State()


async def show_rules_admin(event: CallbackQuery | Message, app: App, note: str = "") -> None:
    enabled = await rules_svc.is_enabled(app)
    forced = await rules_svc.is_forced(app)
    r_text = await rules_svc.rules_text(app)
    btn_text = str(await app.settings.get(K.RULES_BTN_TEXT) or "قوانین را مطالعه و تایید می‌کنم")
    color_key = str(await app.settings.get(K.RULES_BTN_COLOR) or "green")
    color_name = rules_svc.COLORS.get(color_key, ("🟢 سبز",))[0]
    ceid = str(await app.settings.get(K.RULES_BTN_CUSTOM_EMOJI) or "").strip()
    emoji = str(await app.settings.get(K.RULES_BTN_EMOJI) or "").strip()
    emoji_info = "✨ ایموجی پریمیوم (فعال)" if ceid else (esc(emoji) if emoji else "ندارد")
    accepted_cnt = len(await rules_svc.accepted_users(app))

    body = (
        f"📜 <b>مدیریت قوانین ربات</b>\n\n"
        f"• وضعیت قوانین: {'✅ <b>روشن</b>' if enabled else '⏸ <b>خاموش</b>'}\n"
        f"• حالت اجباری (مسدودسازی دکمه‌ها تا تایید): {'🔒 <b>روشن (اجباری)</b>' if forced else '🔓 <b>خاموش (اختیاری)</b>'}\n"
        f"• متن دکمه تایید: <code>{esc(fit(btn_text, 40))}</code>\n"
        f"• رنگ دکمه تایید: {color_name}\n"
        f"• ایموجی دکمه تایید: {emoji_info}\n"
        f"• تعداد تاییدکنندگان: <b>{accepted_cnt:,}</b> کاربر\n\n"
        f"📝 <b>متن فعلی قوانین:</b>\n<blockquote>{fit(r_text, 500)}</blockquote>"
    )
    if note:
        body = f"{note}\n\n{body}"

    kb = (
        Kb()
        .row(
            (green if enabled else red)(
                f"قوانین: {'روشن ✅' if enabled else 'خاموش ⏸'}", AdminRulesCB(action="toggle")
            ),
            (green if forced else blue)(
                f"اجباری: {'روشن 🔒' if forced else 'خاموش 🔓'}", AdminRulesCB(action="force")
            ),
        )
        .row(
            blue("✏️ ویرایش متن قوانین", AdminRulesCB(action="edit_text")),
            blue("📝 متن دکمه تایید", AdminRulesCB(action="edit_btn")),
        )
        .row(
            blue(f"🎨 رنگ دکمه: {color_name}", AdminRulesCB(action="color")),
            blue("✨ ایموجی / پریمیوم دکمه", AdminRulesCB(action="edit_emoji")),
        )
        .row(red("🔄 ریست تایید همه کاربران", AdminRulesCB(action="reset")))
        .back(AdminCB(section="home"))
    )
    await render(event, app, body, kb.markup())


@router.callback_query(AdminCB.filter(F.section == "rules"))
@router.callback_query(AdminRulesCB.filter(F.action == "home"))
async def cb_home(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await show_rules_admin(call, app)


@router.callback_query(AdminRulesCB.filter(F.action == "toggle"))
async def cb_toggle(call: CallbackQuery, app: App) -> None:
    cur = await rules_svc.is_enabled(app)
    await app.settings.set(K.RULES_ENABLED, not cur)
    await show_rules_admin(call, app, f"✅ بخش قوانین {'روشن' if not cur else 'خاموش'} شد.")


@router.callback_query(AdminRulesCB.filter(F.action == "force"))
async def cb_force(call: CallbackQuery, app: App) -> None:
    cur = await rules_svc.is_forced(app)
    await app.settings.set(K.RULES_FORCE, not cur)
    await show_rules_admin(call, app, f"✅ حالت اجباری {'روشن' if not cur else 'خاموش'} شد.")


@router.callback_query(AdminRulesCB.filter(F.action == "color"))
async def cb_color(call: CallbackQuery, app: App) -> None:
    cur = str(await app.settings.get(K.RULES_BTN_COLOR) or "green")
    idx = rules_svc.COLOR_ORDER.index(cur) if cur in rules_svc.COLOR_ORDER else 0
    nxt = rules_svc.COLOR_ORDER[(idx + 1) % len(rules_svc.COLOR_ORDER)]
    await app.settings.set(K.RULES_BTN_COLOR, nxt)
    await show_rules_admin(call, app, f"✅ رنگ دکمه به {rules_svc.COLORS[nxt][0]} تغییر یافت.")


@router.callback_query(AdminRulesCB.filter(F.action == "reset"))
async def cb_reset(call: CallbackQuery, app: App) -> None:
    await rules_svc.reset_all(app)
    await call.answer("🔄 لیست تایید همه کاربران پاک شد.", show_alert=True)
    await show_rules_admin(call, app, "✅ تایید همه کاربران ریست شد؛ کاربران هنگام ورود مجدد قوانین را تایید خواهند کرد.")


@router.callback_query(AdminRulesCB.filter(F.action == "edit_text"))
async def cb_edit_text(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(RulesAdminStates.text)
    await render(
        call,
        app,
        "📜 <b>ویرایش متن قوانین ربات</b>\n\nمتن جدید قوانین را ارسال کنید (پشتیبانی از HTML):",
        Kb().cancel(AdminRulesCB(action="home")).markup(),
    )


@router.message(RulesAdminStates.text, F.text, NOT_COMMAND)
async def msg_edit_text(message: Message, app: App, state: FSMContext) -> None:
    txt = (message.text or "").strip()
    if not txt or len(txt) > 3500:
        await render(message, app, "❗️ متن قوانین باید بین ۱ تا ۳۵۰۰ کاراکتر باشد.", Kb().cancel(AdminRulesCB(action="home")).markup())
        return
    await state.clear()
    await app.settings.set(K.RULES_TEXT, txt)
    await show_rules_admin(message, app, "✅ متن قوانین ربات بروزرسانی شد.")


@router.callback_query(AdminRulesCB.filter(F.action == "edit_btn"))
async def cb_edit_btn(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(RulesAdminStates.btn_text)
    await render(
        call,
        app,
        "📝 متن جدید دکمه تایید قوانین را ارسال کنید (حداکثر ۲۸ کاراکتر):",
        Kb().cancel(AdminRulesCB(action="home")).markup(),
    )


@router.message(RulesAdminStates.btn_text, F.text, NOT_COMMAND)
async def msg_edit_btn(message: Message, app: App, state: FSMContext) -> None:
    txt = (message.text or "").strip().replace("\n", " ")
    if not txt or len(txt) > 28:
        await render(message, app, "❗️ متن دکمه باید بین ۱ تا ۲۸ کاراکتر باشد.", Kb().cancel(AdminRulesCB(action="home")).markup())
        return
    await state.clear()
    await app.settings.set(K.RULES_BTN_TEXT, txt)
    await show_rules_admin(message, app, "✅ متن دکمه تایید بروزرسانی شد.")


@router.callback_query(AdminRulesCB.filter(F.action == "edit_emoji"))
async def cb_edit_emoji(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(RulesAdminStates.btn_emoji)
    kb = Kb().row(red("🧹 حذف ایموجی", AdminRulesCB(action="clear_emoji"))).cancel(AdminRulesCB(action="home"))
    await render(
        call,
        app,
        "✨ ایموجی معمولی یا <b>ایموجی پریمیوم تلگرام</b> را برای دکمه تایید قوانین ارسال کنید:",
        kb.markup(),
    )


@router.callback_query(AdminRulesCB.filter(F.action == "clear_emoji"))
async def cb_clear_emoji(call: CallbackQuery, app: App, state: FSMContext) -> None:
    await state.clear()
    await app.settings.set(K.RULES_BTN_EMOJI, "")
    await app.settings.set(K.RULES_BTN_CUSTOM_EMOJI, "")
    await show_rules_admin(call, app, "✅ ایموجی دکمه حذف شد.")


@router.message(RulesAdminStates.btn_emoji, F.text, NOT_COMMAND)
async def msg_edit_emoji(message: Message, app: App, state: FSMContext) -> None:
    emoji, ceid = cb_svc.extract_emoji_from_message(message)
    await state.clear()
    await app.settings.set(K.RULES_BTN_EMOJI, emoji)
    await app.settings.set(K.RULES_BTN_CUSTOM_EMOJI, ceid)
    await show_rules_admin(message, app, "✅ ایموجی دکمه تایید بروزرسانی شد.")
