"""Outgoing SMS for the KARA app: Kavenegar / NiazPak / Melipayamak / SMS.ir / console.

The provider is chosen in the admin panel (`K.KARA_SMS_PROVIDER`). With `console` the message is only
logged — useful on a fresh install, so the app is testable without a paid SMS account. Every attempt is
written to `sms_messages` so the admin panel can show a delivery log.
"""

from __future__ import annotations

import logging

import aiohttp
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import SmsMessage
from app.services.settings import K

logger = logging.getLogger(__name__)

TIMEOUT = 20


class SmsError(Exception):
    pass


async def _kavenegar(api_key: str, sender: str, phone: str, body: str) -> tuple[str, str]:
    url = f"https://api.kavenegar.com/v1/{api_key}/sms/send.json"
    payload = {
        "receptor": phone,
        "sender": sender,
        "message": body,
        "sendtype": "simple",
    }
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as session:
        async with session.post(url, data=payload) as resp:
            data = await resp.json(content_type=None)
    if not data.get("success"):
        raise SmsError(str(data.get("message") or "خطای کاوه نگار"))
    return str(data.get("messageid") or ""), "sent"


async def _niazpak(api_key: str, sender: str, phone: str, body: str) -> tuple[str, str]:
    url = "https://sms.niazpack.com/rest/api/Sms/SendSingleSms"
    payload = {
        "apiKey": api_key,
        "receiver": phone,
        "sender": sender,
        "message": body,
    }
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as session:
        async with session.post(url, data=payload) as resp:
            data = await resp.json(content_type=None)
    if str(data.get("Status", "")).lower() not in ("ok", "success", "200"):
        raise SmsError(str(data.get("Result") or data.get("Status") or "خطای نیازپک"))
    return str(data.get("MessageId") or data.get("Guid") or ""), "sent"


async def _melipayamak(api_key: str, sender: str, phone: str, body: str) -> tuple[str, str]:
    url = "https://rest.payamak-panel.com/api/SendSMS/SendSMS"
    payload = {
        "apiKey": api_key,
        "to": phone,
        "from": sender,
        "text": body,
        "isFlash": "false",
    }
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as session:
        async with session.post(url, data=payload) as resp:
            data = await resp.json(content_type=None)
    if int(data.get("RetVal", 1)) != 1:
        raise SmsError(str(data.get("Value") or "خطای ملی‌پیامک"))
    return str(data.get("Value") or ""), "sent"


async def _smsir(api_key: str, sender: str, phone: str, body: str) -> tuple[str, str]:
    """SMS.ir (sms.ir) — the sender is the line number and the API key goes in the header."""
    url = "https://api.sms.ir/v1/send/bulk"
    payload = {
        "lineNumber": sender,
        "messageText": body,
        "mobiles": [phone],
        "sendDateTime": None,
    }
    headers = {"X-API-KEY": api_key, "Content-Type": "application/json"}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as session:
        async with session.post(url, json=payload, headers=headers) as resp:
            data = await resp.json(content_type=None)
    if int(data.get("status", 0)) != 1:
        raise SmsError(str(data.get("message") or "خطای پنل اس‌ام‌اس"))
    ids = (data.get("data") or {}).get("messageIds") or []
    return (str(ids[0]) if ids else ""), "sent"


async def send_sms(
    session: AsyncSession,
    *,
    phone: str,
    body: str,
    provider: str,
    api_key: str,
    sender: str,
    event: str | None = None,
) -> SmsMessage:
    """Send one SMS and record the attempt. Raises SmsError when the provider refuses it."""
    provider = (provider or "console").strip().lower()
    ref = ""
    status = "sent"
    error: str | None = None
    try:
        if provider == "kavenegar":
            ref, status = await _kavenegar(api_key, sender, phone, body)
        elif provider == "niazpak":
            ref, status = await _niazpak(api_key, sender, phone, body)
        elif provider in ("melipayamak", "mendipayamak"):
            ref, status = await _melipayamak(api_key, sender, phone, body)
        elif provider in ("smsir", "sms.ir"):
            ref, status = await _smsir(api_key, sender, phone, body)
        else:  # console
            ref = f"console-{phone}"
            status = "logged"
            logger.info("[kara-sms] to=%s body=%s", phone, body)
    except Exception as exc:  # network or provider error
        status = "failed"
        error = str(exc)[:500]
        logger.warning("[kara-sms] failed to=%s: %s", phone, error)

    row = SmsMessage(phone=phone, body=body, event=event, provider=provider, status=status,
                     provider_ref=ref or None, error=error)
    session.add(row)
    await session.flush()
    if status == "failed":
        raise SmsError(error or "ارسال پیامک ناموفق بود.")
    return row


async def send_event_sms(session: AsyncSession, app, *, phone: str, event: str, body: str) -> bool:
    """Send an event SMS when the provider and the event are both enabled. Never raises."""
    try:
        if not await app.settings.get(K.KARA_SMS_ENABLED):
            return False
        events = await app.settings.get(K.KARA_SMS_EVENTS) or {}
        if not events.get(event, False):
            return False
        provider = await app.settings.get(K.KARA_SMS_PROVIDER)
        api_key = await app.settings.get(K.KARA_SMS_API_KEY)
        sender = await app.settings.get(K.KARA_SMS_SENDER)
        await send_sms(session, phone=phone, body=body, provider=provider or "console",
                       api_key=api_key or "", sender=sender or "KARA", event=event)
        return True
    except Exception as exc:
        logger.warning("[kara-sms] event %s failed: %s", event, exc)
        return False
