"""In-app notifications for KARA + the optional SMS that goes with them.

Every user-visible event (a purchase, a payment confirmation, a ticket reply,
an ad approval, a booking) writes one `kara_notifications` row. The app shows
them in the «اعلان‌ها» screen; the Telegram bot and the website can show the
same history. When the operator enables SMS for that event in the admin panel,
the matching text message goes out as well.

`notify()` never raises: a failed notification must not break the purchase or
the ticket that triggered it.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import KaraNotification
from app.services.kara.sms import send_event_sms

logger = logging.getLogger(__name__)

# Event -> (title, SMS body template). The SMS body is formatted with the
# event-specific values the caller passes in `extra`.
EVENTS: dict[str, tuple[str, str]] = {
    "purchase": ("خرید سرویس انجام شد", "کارا: خرید سرویس شما با موفقیت انجام شد."),
    "renewal": ("تمدید سرویس انجام شد", "کارا: سرویس شما تمدید شد."),
    "payment_ok": ("پرداخت با موفقیت انجام شد", "کارا: پرداخت شما تأیید شد."),
    "payment_fail": ("پرداخت ناموفق بود", "کارا: پرداخت شما ناموفق بود."),
    "topup": ("شارژ کیف‌پول انجام شد", "کارا: کیف‌پول شما شارژ شد."),
    "ticket_new": ("تیکت جدید ثبت شد", "کارا: تیکت شما ثبت شد."),
    "ticket_reply": ("پاسخ پشتیبانی", "کارا: پاسخ پشتیبانی برای تیکت شما ارسال شد."),
    "ad_new": ("آگهی شما ثبت شد", "کارا: آگهی شما ثبت شد و در انتظار بررسی است."),
    "ad_approved": ("آگهی شما تأیید شد", "کارا: آگهی شما تأیید و منتشر شد."),
    "ad_rejected": ("آگهی شما تأیید نشد", "کارا: آگهی شما تأیید نشد."),
    "booking": ("رزرو اقامت ثبت شد", "کارا: رزرو اقامت شما ثبت شد."),
    "login": ("ورود به حساب", "کارا: ورود به حساب کاربری شما ثبت شد."),
}


async def notify(
    session: AsyncSession,
    *,
    user_id: int,
    event: str,
    body: str = "",
    title: str | None = None,
    extra: dict[str, object] | None = None,
    send_sms: bool = True,
) -> KaraNotification | None:
    """Record one in-app notification (and optionally send the matching SMS).

    Returns the stored row, or None when the notification could not be stored.
    """
    default_title, default_body = EVENTS.get(event, ("اعلان جدید", "کارا: یک اعلان جدید برای شما ثبت شد."))
    row = KaraNotification(
        user_id=user_id,
        event=event,
        title=(title or default_title)[:160],
        body=body or default_body,
        channel="both" if send_sms else "push",
        status="queued",
    )
    try:
        # A savepoint, so a failure here rolls back the notification only and never the
        # caller's own pending work (the purchase / ticket / invoice being written).
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except Exception as exc:
        logger.warning("[kara-notify] could not store %s for user %s: %s", event, user_id, exc)
        return None

    if send_sms:
        try:
            phone = await user_phone(session, user_id)
            if phone:
                sent = await send_event_sms(
                    session, _app(session), phone=phone, event=event,
                    body=default_body.format(**(extra or {})) if extra else default_body,
                )
                row.status = "sent" if sent else "queued"
                row.sent_at = datetime.now(timezone.utc) if sent else None
                row.channel = "both" if sent else "push"
                await session.flush()
        except Exception as exc:
            logger.warning("[kara-notify] sms for %s failed: %s", event, exc)
    return row


async def user_phone(session: AsyncSession, user_id: int) -> str:
    """The phone number the user signed up with (phone login first, then Google)."""
    from sqlalchemy import select

    from app.db.models import MobileIdentity

    row = (
        await session.execute(
            select(MobileIdentity.phone)
            .where(MobileIdentity.user_id == user_id, MobileIdentity.provider == "phone")
            .order_by(MobileIdentity.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    return str(row or "")


async def mark_read(session: AsyncSession, *, user_id: int, notification_id: int) -> bool:
    """Mark one notification as read (only the owner's own notifications)."""
    from sqlalchemy import select

    row = (
        await session.execute(
            select(KaraNotification).where(
                KaraNotification.id == notification_id,
                KaraNotification.user_id == user_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    if row.read_at is None:
        row.read_at = datetime.now(timezone.utc)
        await session.flush()
    return True


def _app(session: AsyncSession):
    """The bot `App` that owns the settings service (same one the web uses)."""
    from web.runtime import get_app

    return get_app()
