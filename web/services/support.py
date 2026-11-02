"""Website support: tickets shared with the bot.

A ticket opened on the site is a normal row in the bot's `tickets` table, so the owner can answer it from
Telegram and the user sees the reply on the site (and vice-versa). Website tickets are clearly marked as
coming from the website, with the user's details and the exact Iranian (Jalali) date and time, and the
owner is notified in Telegram. If a web admin is signed in on the site, they can answer there too.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import Sender, TicketStatus
from app.db.models import Ticket, TicketMessage, User
from app.services import tickets as svc
from app.services.settings import K

from web.runtime import get_app


async def my_tickets(session: AsyncSession, user_id: int) -> list[Ticket]:
    rows = await session.execute(
        select(Ticket).where(Ticket.user_id == user_id).order_by(Ticket.id.desc())
    )
    return list(rows.scalars().all())


async def thread(session: AsyncSession, ticket_id: int, user_id: int) -> tuple[Ticket | None, list[TicketMessage]]:
    ticket = await session.get(Ticket, ticket_id)
    if ticket is None or ticket.user_id != user_id:
        return None, []
    rows = await session.execute(
        select(TicketMessage).where(TicketMessage.ticket_id == ticket_id).order_by(TicketMessage.id)
    )
    return ticket, list(rows.scalars().all())


def _jnow() -> str:
    from datetime import datetime, timezone

    from app.utils.jalali import jdatetime_str

    app = get_app()
    return jdatetime_str(datetime.now(timezone.utc), app.config.tz)


async def _web_header(session: AsyncSession, user_id: int) -> str:
    user = await session.get(User, user_id)
    name = (user.full_name if user else "") or "—"
    return f"🌐 تیکت از وب‌سایت\n👤 {name} (کد {user_id})\n🕒 {_jnow()}\n\n"


async def create(session: AsyncSession, *, user_id: int, subject: str, message: str) -> Ticket:
    """Open a ticket from the website (first message carries the website header)."""
    header = await _web_header(session, user_id)
    content = svc.Content(text=header + message.strip(), html="")
    ticket, _ = await svc.create_ticket(
        session, user_id=user_id, subject=subject, priority="medium", content=content, sender=Sender.USER,
        sender_id=user_id,
    )
    return ticket


async def reply(session: AsyncSession, *, ticket_id: int, user_id: int, message: str) -> bool:
    ticket = await session.get(Ticket, ticket_id)
    if ticket is None or ticket.user_id != user_id:
        return False
    try:
        await svc.add_message(
            session, ticket_id, sender=Sender.USER, sender_id=user_id,
            content=svc.Content(text=message.strip(), html=""),
        )
    except Exception:
        return False
    return True


async def admin_reply(session: AsyncSession, *, ticket_id: int, admin_id: int | None, message: str) -> bool:
    """A web admin answers a ticket on the site; the user sees it like any support reply."""
    try:
        await svc.add_message(
            session, ticket_id, sender=Sender.ADMIN, sender_id=admin_id,
            content=svc.Content(text=message.strip(), html=""),
        )
    except Exception:
        return False
    return True


async def notify_owner_new(ticket: Ticket, *, user_name: str) -> None:
    from web.services.notify import notify_admins

    app = get_app()
    site = str(await app.settings.get(K.SITE_URL) or "")
    link = f"\n{site}/admin" if site else ""
    await notify_admins(
        f"🛍 <b>تیکت جدید از وب‌سایت</b>\n"
        f"موضوع: {ticket.subject}\n"
        f"کاربر: {user_name}\n"
        f"زمان: {_jnow()}\n"
        f"برای پاسخ، بخش «تیکت‌ها» در ربات را باز کنید.{link}"
    )


def is_open(ticket: Ticket) -> bool:
    return ticket.status != TicketStatus.CLOSED.value
