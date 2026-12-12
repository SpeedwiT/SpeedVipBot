"""Referral (زیرمجموعه گیری): invite link, stats, earnings. Entry point: MenuCB(action='referral').

Owner: feature A. (Attaching the inviter on /start is done by the foundation; the commission is paid by
`purchase.checkout`.)
"""

from __future__ import annotations

import contextlib

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import User
from app.filters import IsPrivate
from app.keyboards import wallet as kb
from app.keyboards.common import MenuCB
from app.services.settings import K
from app.texts import wallet as texts
from app.ui import rich as rich_ui
from app.ui.screen import render
from app.utils.text import esc, money

router = Router(name="user.referral")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())


def referral_link(bot_username: str, user_id: int) -> str:
    return f"https://t.me/{bot_username}?start=ref_{user_id}"


@router.callback_query(MenuCB.filter(F.action == "referral"))
async def cb_referral(
    call: CallbackQuery, app: App, session: AsyncSession, user: User, state: FSMContext, bot: Bot
) -> None:
    await state.clear()
    if not await app.settings.get(K.REFERRAL_ENABLED):
        with contextlib.suppress(TelegramBadRequest):
            await call.answer(texts.REFERRAL_DISABLED, show_alert=True)
        return
    me = await bot.me()
    link = referral_link(me.username or "", user.id)
    invited = (await session.execute(select(func.count()).select_from(User).where(User.referred_by == user.id))).scalar_one()
    percent = int(await app.settings.get(K.REFERRAL_PERCENT) or 0)
    if await app.settings.get(K.RICH_UI_ENABLED):
        text = "\n\n".join([
            rich_ui.heading("👥 زیرمجموعه‌گیری و کسب درآمد"),
            rich_ui.kv_table([
                ("💯 درصد پورسانت", f"<b>{percent}٪</b>"),
                ("👤 تعداد زیرمجموعه‌ها", f"<b>{invited}</b> نفر"),
                ("💰 مجموع پورسانت دریافتی", f"<b>{money(user.referral_earned)}</b>"),
            ]),
            f"🔗 لینک اختصاصی شما:\n<code>{esc(link)}</code>",
            rich_ui.quote("با دعوت دوستان از طریق لینک اختصاصی بالا، از هر خرید آن‌ها پورسانت آنی دریافت کنید 👇"),
        ])
    else:
        text = texts.REFERRAL.format(percent=percent, link=esc(link), count=invited, earned=money(user.referral_earned))
    share_text = texts.REFERRAL_SHARE_TEXT.format(shop=await app.settings.get(K.SHOP_NAME))
    await render(call, app, text, kb.referral(link, share_text))


__all__ = ["referral_link", "router"]
