"""Contact-sharing handler for Telegram phone verification."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.types import Message, ReplyKeyboardRemove
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.filters import IsPrivate
from app.middlewares.phone_verify import contact_keyboard
from app.services import phone_verify
from app.services.settings import K
from app.utils.text import esc

router = Router(name="user.phone_verify")


@router.message(IsPrivate(), F.contact)
async def msg_contact_verify(message: Message, app: App, session: AsyncSession, is_admin: bool = False) -> None:
    if not await app.settings.get(K.PHONE_VERIFY_ENABLED):
        return
    contact = message.contact
    if contact is None or message.from_user is None:
        return
    if contact.user_id != message.from_user.id:
        await message.answer(
            "❗️ لطفاً فقط شماره تماس <b>اکانت خودتان</b> را با دکمه زیر ارسال کنید.",
            reply_markup=contact_keyboard(),
        )
        return

    norm = phone_verify.normalize_phone(contact.phone_number)
    if not norm:
        await message.answer(
            "❗️ شماره تماس نامعتبر است. لطفاً دوباره با دکمه زیر ارسال کنید.",
            reply_markup=contact_keyboard(),
        )
        return

    iran_only = bool(await app.settings.get(K.PHONE_VERIFY_IRAN_ONLY))
    if iran_only and not phone_verify.is_iran_phone(norm):
        await message.answer(
            "❗️ <b>شماره مجاز نیست</b>\n\n"
            "در حال حاضر ثبت‌نام در ربات فقط با <b>شماره ایران (+98)</b> امکان‌پذیر است.\n"
            "لطفاً با اکانت دارای شماره ایرانی دوباره امتحان کنید.",
            reply_markup=contact_keyboard(),
        )
        return

    saved = await phone_verify.save_phone(app, message.from_user.id, norm)
    await message.answer(
        "✅ <b>شماره تماس شما با موفقیت ثبت و تایید شد!</b>\n\n"
        f"📱 شماره ثبت‌شده: <code>{esc(saved)}</code>\n"
        "🎉 اکنون می‌توانید از تمامی امکانات ربات استفاده کنید 👇",
        reply_markup=ReplyKeyboardRemove(),
    )
    from app.handlers.user.start import show_main_menu

    await show_main_menu(message, app, session, is_admin)
