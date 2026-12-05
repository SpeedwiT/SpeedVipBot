"""The bot license, as the KARA app sees it.

The app (and the website) live in the same process as the bot's `App`, so they can read the license
state straight from the shared database — the Telegram bot does not even need to be running.

This module is a thin, app-facing layer over `app.services.botlicense`:

* `payload()` — everything the app shows on its «لایسنس» screen: active / expired, the expiry date,
  the remaining days, why the license is not active, and how to buy or renew one.
* `activate()` — enters a license code from inside the app (the same code path the bot uses).
* `seller_contact()` — how the customer reaches the seller to buy a new license.

Nothing here writes secrets; the contact details are ordinary business settings.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.core.vendor import VENDOR_BOT, VENDOR_SERVER
from app.services import botlicense as bl
from app.services.settings import K

logger = logging.getLogger(__name__)

# Persian explanations for every `Status.reason`, shown to the customer.
REASONS: dict[str, str] = {
    "vendor": "نسخهٔ فروشنده (بدون محدودیت لایسنس).",
    "locked": "ربات توسط مدیر قفل شده است.",
    "clock": "ساعت سرور تغییر کرده است؛ لایسنس قفل شد.",
    "revoked": "لایسنس توسط فروشنده لغو شده است.",
    "deleted": "کد لایسنس توسط فروشنده حذف شده است.",
    "used": "این کد لایسنس روی ربات دیگری فعال شده است.",
    "offline": "ارتباط با سرور لایسنس قطع شده است؛ برای فعال‌سازی مجدد به اینترنت نیاز دارید.",
    "expired": "لایسنس ربات شما به پایان رسیده است.",
    "missing": "هنوز لایسنسی برای این ربات فعال نشده است.",
    "none": "لایسنس فعال است.",
}

# Persian messages for the errors of `bl.BotLicenseError`.
ERRORS: dict[str, str] = {
    "invalid": "کد لایسنس معتبر نیست.",
    "unknown": "این کد لایسنس برای این ربات شناخته نشد.",
    "used": "این کد لایسنس قبلاً استفاده شده است.",
    "revoked": "این کد لایسنس توسط فروشنده لغو شده است.",
    "deleted": "این کد لایسنس حذف شده است.",
    "deadline": "مهلت فعال‌سازی این کد لایسنس تمام شده است.",
    "wrong_bot": "این کد لایسنس برای ربات دیگری ساخته شده است.",
    "server": "ارتباط با سرور لایسنس برقرار نشد؛ بعداً دوباره تلاش کنید.",
    "expired": "این کد لایسنس منقضی شده است.",
}


def _remaining_days(expires_at: datetime | None) -> int | None:
    """Days left until [expires_at] (0 = the last day)."""
    if expires_at is None:
        return None
    delta = expires_at - datetime.now(timezone.utc)
    return max(0, int(delta.total_seconds() // 86400))


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


async def seller_contact(app: App) -> dict[str, Any]:
    """How the customer reaches the seller to buy or renew a license.

    The learnable part (the seller's Telegram bot) comes from the signed answers of the license
    server; the rest is the seller's own setting, filled in the admin panel.
    """
    stored = await app.settings.get(K.LICENSE_SELLER_CONTACT)
    stored = stored if isinstance(stored, dict) else {}
    learned = await app.settings.get(K.LICENSE_SELLER_LEARNED)
    learned = learned if isinstance(learned, dict) else {}
    # The signed answers of the license server are the trusted source: they cannot be forged.
    telegram = str(learned.get("telegram") or "").strip().lstrip("@")
    if not telegram:
        telegram = (await bl.vendor_bot(app) or VENDOR_BOT or "").strip().lstrip("@")
    if not telegram:
        telegram = str(stored.get("telegram") or "").strip().lstrip("@")
    price = int(await app.settings.get(K.LICENSE_PRICE) or 0)
    days = int(await app.settings.get(K.LICENSE_DAYS) or 0)
    return {
        "telegram": telegram,
        "phone": str(stored.get("phone") or learned.get("phone") or "").strip(),
        "email": str(stored.get("email") or learned.get("email") or "").strip(),
        "site": str(stored.get("site") or learned.get("site") or "").strip(),
        "note": str(stored.get("note") or "").strip(),
        "price": price,
        "days": days,
        "license_server": (await bl.server_url(app) or VENDOR_SERVER or "").strip(),
    }


async def payload(app: App, status: bl.Status | None = None) -> dict[str, Any]:
    """The whole license state, as the app shows it."""
    status = status or await bl.status(app)
    reason = status.reason
    return {
        "active": bool(status.active),
        "permanent": bool(status.permanent),
        "reason": reason,
        "message": REASONS.get(reason, ""),
        "activated_at": _iso(status.activated_at),
        "expires_at": _iso(status.expires_at),
        "remaining_days": _remaining_days(status.expires_at),
        "activations": int(status.activations or 0),
        "locked": bool(status.locked),
        "lock_reason": str(status.lock_reason or ""),
        "clock_problem": bool(status.clock_problem),
        "offline": bool(status.offline),
        "void": str(status.void or ""),
        "void_note": str(status.void_note or ""),
        "verified_at": _iso(status.verified_at),
        "server": (await bl.server_url(app) or ""),
        "seller": await seller_contact(app),
    }


async def activate(app: App, session: AsyncSession, code: str) -> dict[str, Any]:
    """Enter and activate a license code from inside the app.

    Raises `bl.BotLicenseError` (its `reason` is in `ERRORS`) when the code is not usable.
    """
    text = (code or "").strip()
    if not text:
        raise bl.BotLicenseError("invalid")
    item = await bl.activate(app, session, text, user_id=None)
    await session.commit()
    logger.info("License code activated from the KARA app (nonce=%s)", item.nonce)
    return await payload(app, status=await bl.status(app, fresh=True))
