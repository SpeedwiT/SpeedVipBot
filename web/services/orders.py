"""Notify the bot owner about orders placed on the website (product/delivery bridge)."""

from __future__ import annotations

from datetime import datetime, timezone

from app.utils.jalali import jdatetime_str

from web.runtime import get_app
from web.services.notify import notify_admins


async def notify_purchase(*, kind: str, title: str, price: str, user_name: str, user_id: int,
                          service_id: int | None = None) -> None:
    app = get_app()
    when = jdatetime_str(datetime.now(timezone.utc), app.config.tz)
    ref = f"\nسرویس #{service_id}" if service_id else ""
    await notify_admins(
        f"🛍 <b>خرید جدید از وب‌سایت</b>\n"
        f"محصول: {title} ({kind})\n"
        f"مبلغ: {price}\n"
        f"کاربر: {user_name} (کد {user_id})\n"
        f"زمان: {when}{ref}\n\n"
        f"سرویس در پنل ساخته شد؛ در صورت نیاز از بخش سرویس‌ها در ربات قابل مدیریت است."
    )
