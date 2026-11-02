"""Minimal SMTP mailer (stdlib only), used for password-reset emails.

Sending runs in a worker thread so it never blocks the event loop. If SMTP is not configured the caller
decides what to do (the reset flow then falls back to a support message).
"""

from __future__ import annotations

import asyncio
import logging
import smtplib
import ssl
from email.message import EmailMessage

from web.core.config import get_settings

logger = logging.getLogger("speedshop.mail")


def _send_sync(to: str, subject: str, html: str, text: str) -> None:
    s = get_settings()
    msg = EmailMessage()
    msg["From"] = s.smtp_from
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    if s.smtp_tls:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as server:
            server.starttls(context=ssl.create_default_context())
            if s.smtp_user:
                server.login(s.smtp_user, s.smtp_password)
            server.send_message(msg)
    else:
        with smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=20) as server:
            if s.smtp_user:
                server.login(s.smtp_user, s.smtp_password)
            server.send_message(msg)


async def send(to: str, subject: str, html: str, text: str) -> bool:
    """Send an email. Returns True on success, False if SMTP is not configured or sending failed."""
    s = get_settings()
    if not s.smtp_enabled:
        return False
    try:
        await asyncio.to_thread(_send_sync, to, subject, html, text)
        return True
    except Exception:
        logger.exception("could not send email to %s", to)
        return False
