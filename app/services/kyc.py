"""Card verification (KYC) for large card-to-card top-ups.

Against phishing and stolen cards, a card-to-card top-up above `K.KYC_THRESHOLD` needs the user's card to
be verified first: the user shares their own phone number (Telegram contact), types the card number and
sends a photo of the card with the expiry date and CVV2 covered. An admin compares the photo with the
number and approves or rejects it. From then on large top-ups must be paid from that card: the invoice
says so and the admin who reviews the receipt sees the verified card next to it. Only card-to-card
payments are affected (gateways verify the payer themselves).
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
UTC = timezone.utc

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import CardVerification
from app.services.settings import K
from app.utils.text import to_en_digits

PENDING, APPROVED, REJECTED = "pending", "approved", "rejected"
# An admin asked the user to verify again: the card stops counting as verified (so large
# card-to-card top-ups from it are refused) but is not marked "rejected", which would claim the
# user did something wrong and lose the fact that it was once approved.
REVOKED = "revoked"
# Every card-to-card payment method (manual receipt and automatic confirmation): the verification rule
# applies to all of them. Add new card-to-card gateways here.
CARD_TO_CARD_METHODS = frozenset({"card", "cubepay"})


def normalize_card(text: str | None) -> str | None:
    """16-digit card number (Persian digits, spaces and dashes accepted) passing the Luhn check, else None."""
    digits = re.sub(r"\D", "", to_en_digits(text or ""))
    if len(digits) != 16:
        return None
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        total += n
    return digits if total % 10 == 0 else None


def normalize_phone(text: str | None) -> str:
    """'+98 912 ...' / '98912...' / '0912...' -> '09121234567' for Iranian numbers; others keep a leading '+'."""
    digits = re.sub(r"\D", "", to_en_digits(text or ""))
    if digits.startswith("98") and len(digits) == 12:
        return "0" + digits[2:]
    if digits.startswith("9") and len(digits) == 10:
        return "0" + digits
    return digits if digits.startswith("0") else f"+{digits}"


def masked(last4: str) -> str:
    return f"****-****-****-{last4}"


async def threshold(app: App) -> int | None:
    """Top-ups above this amount need a verified card (None = verification switched off)."""
    if not await app.settings.get(K.KYC_ENABLED):
        return None
    return max(0, int(await app.settings.get(K.KYC_THRESHOLD) or 0))


async def required(app: App, amount: int) -> bool:
    limit = await threshold(app)
    return limit is not None and amount > limit


async def latest(session: AsyncSession, user_id: int, status: str | None = None) -> CardVerification | None:
    query = select(CardVerification).where(CardVerification.user_id == user_id)
    if status is not None:
        query = query.where(CardVerification.status == status)
    query = query.order_by(CardVerification.id.desc()).limit(1)
    return (await session.execute(query)).scalar_one_or_none()


async def approved(session: AsyncSession, user_id: int) -> CardVerification | None:
    """The user's verified card (the most recently approved one)."""
    return await latest(session, user_id, APPROVED)


async def pending(session: AsyncSession, user_id: int) -> CardVerification | None:
    return await latest(session, user_id, PENDING)


async def user_cards(session: AsyncSession, user_id: int) -> list[CardVerification]:
    """Every card the user ever submitted (approved, pending and rejected), newest first."""
    query = select(CardVerification).where(CardVerification.user_id == user_id).order_by(CardVerification.id.desc())
    return list((await session.execute(query)).scalars())


async def gateway_cards(session: AsyncSession, user_id: int) -> list[str]:
    """Masked card numbers the user paid with through Zarinpal (as the bank reported them), newest first."""
    from app.db.enums import InvoiceStatus, PaymentMethod
    from app.db.models import Invoice

    query = (
        select(Invoice.gateway_data)
        .where(
            Invoice.user_id == user_id,
            Invoice.method == PaymentMethod.ZARINPAL.value,
            Invoice.status == InvoiceStatus.PAID.value,
        )
        .order_by(Invoice.id.desc())
        .limit(200)
    )
    seen: list[str] = []
    for data in (await session.execute(query)).scalars():
        pan = str((data or {}).get("card_pan") or "").strip()
        if pan and pan not in seen:
            seen.append(pan)
    return seen


async def card_summary(app: App, session: AsyncSession, user_id: int) -> str:
    """One line for the admin's user screen."""
    from app.texts import kyc as texts
    from app.utils.text import card_format

    done = await approved(session, user_id)
    if done is not None:
        number = card_number(app, done)
        return texts.SUMMARY_APPROVED.format(card=card_format(number) if number else masked(done.card_last4))
    last = await latest(session, user_id)
    if last is None:
        return texts.SUMMARY_NONE
    if last.status == PENDING:
        return texts.SUMMARY_PENDING
    return texts.SUMMARY_REVOKED if last.status == REVOKED else texts.SUMMARY_REJECTED


async def pending_count(session: AsyncSession) -> int:
    query = select(func.count()).select_from(CardVerification).where(CardVerification.status == PENDING)
    return int((await session.execute(query)).scalar_one())


async def pending_list(session: AsyncSession, limit: int = 20) -> list[CardVerification]:
    query = (
        select(CardVerification)
        .where(CardVerification.status == PENDING)
        .order_by(CardVerification.id)
        .limit(limit)
    )
    return list((await session.execute(query)).scalars())


async def submit(
    app: App, session: AsyncSession, *, user_id: int, phone: str, card_number: str, photo_file_id: str
) -> CardVerification:
    """A new request (an older pending one of the user is replaced). Flushes, does not commit."""
    old = await pending(session, user_id)
    if old is not None:
        old.status = REJECTED
        old.reject_reason = "جایگزین با درخواست جدید"
    item = CardVerification(
        user_id=user_id,
        phone=phone[:20],
        card_number_enc=app.cipher.encrypt(card_number),
        card_last4=card_number[-4:],
        photo_file_id=photo_file_id[:256],
        status=PENDING,
    )
    session.add(item)
    await session.flush()
    return item


def card_number(app: App, item: CardVerification) -> str | None:
    try:
        return app.cipher.decrypt(item.card_number_enc)
    except Exception:
        return None


async def request_recheck(
    session: AsyncSession, user_id: int, *, admin_id: int, reason: str | None = None
) -> CardVerification | None:
    """Ask the user to verify their card again: revoke the approved one under a row lock.

    Returns the revoked verification, or None when the user has no approved card (nothing to
    re-check — they can simply start a verification). A pending request is left alone: it is
    already on its way to an admin."""
    query = (
        select(CardVerification)
        .where(CardVerification.user_id == user_id, CardVerification.status == APPROVED)
        .order_by(CardVerification.id.desc())
        .limit(1)
        .with_for_update()
    )
    item = (await session.execute(query.execution_options(populate_existing=True))).scalar_one_or_none()
    if item is None:
        return None
    item.status = REVOKED
    item.reject_reason = reason or None
    item.reviewed_by = admin_id
    item.reviewed_at = datetime.now(UTC)
    await session.flush()
    return item


async def review(
    session: AsyncSession, verification_id: int, *, admin_id: int, approve: bool, reason: str | None = None
) -> tuple[CardVerification | None, bool]:
    """Approve or reject under a row lock. (item, True) when this call decided it; (item, False) when it was
    already reviewed (another admin, double click)."""
    query = select(CardVerification).where(CardVerification.id == verification_id).with_for_update()
    item = (await session.execute(query.execution_options(populate_existing=True))).scalar_one_or_none()
    if item is None or item.status != PENDING:
        return item, False
    item.status = APPROVED if approve else REJECTED
    item.reject_reason = None if approve else (reason or None)
    item.reviewed_by = admin_id
    item.reviewed_at = datetime.now(UTC)
    await session.flush()
    return item, True
