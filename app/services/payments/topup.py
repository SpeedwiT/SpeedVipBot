"""Wallet top-up orchestration shared by the wallet handlers, the admin payments panel and the worker.

* payment methods available to users, amount limits and presets;
* invoice creation for card-to-card, Zarinpal and NowPayments;
* gateway verification (`check_invoice`) with idempotent crediting under a row lock;
* card-to-card receipts: submission, admin notification and review (approve / reject);
* worker helpers: verify pending gateway invoices, expire stale invoices.

Rules: functions work in the caller's session. Anything that talks to a gateway commits first, so no
transaction or row lock is held while waiting on the network. Money moves only via `app.services.wallet`.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
from dataclasses import dataclass, field
from decimal import ROUND_CEILING, Decimal
from datetime import datetime, timedelta, timezone
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import User as TgUser
from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod
from app.db.models import Invoice, PaymentCard, User
from app.keyboards import wallet as kb
from app.services import wallet
from app.services.notify import notify_admins, safe_send
from app.services.payments.nowpayments import (
    FAILED_STATUSES,
    PAID_STATUSES,
    PARTIAL_STATUSES,
    PROGRESS_STATUSES,
    NowPaymentsClient,
    NowPaymentsError,
    usd_from_toman,
)
from app.services.payments.cubepay import CubePayClient, CubePayError
from app.services.payments.zarinpal import ZarinpalClient, ZarinpalError
from app.services.settings import K
from app.texts import wallet as texts
from app.utils.jalali import jdatetime_str
from app.utils.text import card_format, esc, money

logger = logging.getLogger(__name__)

MAX_OPEN_INVOICES = 5  # unpaid top-up invoices a user may have at once
GATEWAY_GRACE = timedelta(hours=24)  # keep checking slow (confirming) crypto payments this long after expiry
# A payment made close to the deadline must never be lost: card receipts are still accepted and gateway
# payments still verified (and credited) this long after an invoice expired.
LATE_PAYMENT_WINDOW = timedelta(hours=48)
AMOUNT_STEP = 1_000
GATEWAY_METHODS = (
    PaymentMethod.ZARINPAL.value,
    PaymentMethod.NOWPAYMENTS.value,
    PaymentMethod.CUBEPAY.value,
    PaymentMethod.TG_WALLET.value,
)
CARD_ROTATION_KEY = "vipbot:wallet:card_rr"


class GatewayUnavailable(Exception):
    """The payment method is disabled or not configured."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


async def resolve_bot_username(app: App, bot: Bot | None) -> str:
    """The bot @username for gateway callback deep-links. Uses getMe when a Bot is available
    (inside the bot process), else the username the bot cached at startup (K.BOT_USERNAME) —
    so the website, which has no aiogram Bot, can start the very same gateway payments."""
    if bot is not None:
        try:
            return (await bot.me()).username or ""
        except TelegramAPIError:
            pass
    return str(await app.settings.get(K.BOT_USERNAME) or "")


def round_up(amount: int, step: int = AMOUNT_STEP) -> int:
    return -(-amount // step) * step


def is_expired(invoice: Invoice, at: datetime | None = None) -> bool:
    return invoice.expires_at is not None and invoice.expires_at <= (at or utcnow())


def late_payment_allowed(invoice: Invoice, at: datetime | None = None) -> bool:
    """An expired (unpaid) invoice that can still receive its payment: the user may have paid in time."""
    if invoice.status not in (InvoiceStatus.PENDING, InvoiceStatus.EXPIRED):
        return False
    if invoice.expires_at is None:
        return invoice.status == InvoiceStatus.PENDING
    return (at or utcnow()) <= invoice.expires_at + LATE_PAYMENT_WINDOW


def mention(user: User | None) -> str:
    if user is None:
        return "—"
    return f"@{user.username}" if user.username else "بدون نام کاربری"


def admin_display(user: TgUser) -> str:
    name = user.full_name or str(user.id)
    return f"{name} (@{user.username})" if user.username else name


# =====================================================================================
# Settings-derived values
# =====================================================================================


async def limits(app: App, method: str | None = None) -> tuple[int, int]:
    """(min, max) Toman of a top-up; crypto payments have their own limits (K.CRYPTO_MIN / CRYPTO_MAX)."""
    crypto = method == PaymentMethod.NOWPAYMENTS.value
    low = int(await app.settings.get(K.CRYPTO_MIN if crypto else K.TOPUP_MIN) or 0)
    high = int(await app.settings.get(K.CRYPTO_MAX if crypto else K.TOPUP_MAX) or 0)
    low = max(low, 1)
    return low, max(high, low)


async def preset_amounts(app: App, method: str | None = None) -> list[int]:
    low, high = await limits(app, method)
    raw = await app.settings.get(K.TOPUP_PRESETS) or []
    values = {int(p) for p in raw if isinstance(p, (int, float)) and not isinstance(p, bool)}
    return sorted(p for p in values if low <= p <= high)


async def invoice_ttl(app: App) -> timedelta:
    minutes = int(await app.settings.get(K.INVOICE_TTL_MINUTES) or 60)
    return timedelta(minutes=max(1, minutes))


async def coins(app: App) -> list[str]:
    raw = await app.settings.get(K.NOWPAYMENTS_CURRENCIES) or []
    return [str(c).lower() for c in raw if str(c).strip()]


async def cubepay_ready(app: App) -> bool:
    return bool(await app.settings.get(K.CUBEPAY_ENABLED)) and bool(await app.settings.get(K.CUBEPAY_TOKEN))


async def zarinpal_ready(app: App) -> bool:
    return bool(await app.settings.get(K.ZARINPAL_ENABLED)) and bool(await app.settings.get(K.ZARINPAL_MERCHANT))


async def nowpayments_ready(app: App) -> bool:
    return (
        bool(await app.settings.get(K.NOWPAYMENTS_ENABLED))
        and bool(await app.settings.get(K.NOWPAYMENTS_API_KEY))
        and int(await app.settings.get(K.USD_RATE) or 0) > 0
        and bool(await coins(app))
    )


async def active_cards(session: AsyncSession) -> list[PaymentCard]:
    query = select(PaymentCard).where(PaymentCard.is_active.is_(True)).order_by(PaymentCard.sort_order, PaymentCard.id)
    return list((await session.execute(query)).scalars().all())


async def card_method_ready(app: App, session: AsyncSession) -> bool:
    return bool(await app.settings.get(K.CARD_ENABLED)) and bool(await active_cards(session))


async def tg_wallet_ready(app: App) -> bool:
    from app.services.payments import tg_wallet

    return (
        bool(await app.settings.get(K.TG_WALLET_ENABLED))
        and tg_wallet.is_valid_ton_address(str(await app.settings.get(K.TG_WALLET_ADDRESS) or ""))
    )


async def available_methods(app: App, session: AsyncSession) -> list[str]:
    methods: list[str] = []
    if await card_method_ready(app, session):
        methods.append(PaymentMethod.CARD.value)
    if await cubepay_ready(app):
        methods.append(PaymentMethod.CUBEPAY.value)
    if await zarinpal_ready(app):
        methods.append(PaymentMethod.ZARINPAL.value)
    if await nowpayments_ready(app):
        methods.append(PaymentMethod.NOWPAYMENTS.value)
    if await tg_wallet_ready(app):
        methods.append(PaymentMethod.TG_WALLET.value)
    return methods


async def pick_card(app: App, session: AsyncSession) -> PaymentCard | None:
    """Rotate between active cards (round robin through Redis; random if Redis is unavailable)."""
    cards = await active_cards(session)
    if not cards:
        return None
    try:
        counter = int(await app.redis.incr(CARD_ROTATION_KEY))
        return cards[counter % len(cards)]
    except Exception:
        return random.choice(cards)


async def open_invoice_count(session: AsyncSession, user_id: int) -> int:
    query = (
        select(func.count())
        .select_from(Invoice)
        .where(
            Invoice.user_id == user_id,
            Invoice.kind == InvoiceKind.TOPUP.value,
            Invoice.status == InvoiceStatus.PENDING.value,
            or_(Invoice.expires_at.is_(None), Invoice.expires_at > utcnow()),
        )
    )
    return int((await session.execute(query)).scalar_one())


async def lock_invoice(session: AsyncSession, invoice_id: int) -> Invoice | None:
    query = select(Invoice).where(Invoice.id == invoice_id).with_for_update().execution_options(populate_existing=True)
    return (await session.execute(query)).scalar_one_or_none()


async def close_invoice(
    session: AsyncSession,
    invoice_id: int,
    status: InvoiceStatus,
    *,
    note: str | None = None,
    from_statuses: tuple[str, ...] = (InvoiceStatus.PENDING.value,),
) -> bool:
    """Conditional state change (only from `from_statuses`); True if this call changed the row."""
    values: dict[str, Any] = {"status": status.value}
    if note is not None:
        values["admin_note"] = note
    result = await session.execute(
        update(Invoice)
        .where(Invoice.id == invoice_id, Invoice.status.in_(from_statuses))
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    changed = bool(result.rowcount)
    if changed:
        cached = await session.get(Invoice, invoice_id)
        if cached is not None:
            await session.refresh(cached)
    return changed


# =====================================================================================
# Card to card
# =====================================================================================


async def create_card_invoice(app: App, session: AsyncSession, *, user_id: int, amount: int) -> Invoice | None:
    """None when no active card exists."""
    card = await pick_card(app, session)
    if card is None:
        return None
    return await wallet.create_invoice(
        session,
        user_id=user_id,
        kind=InvoiceKind.TOPUP,
        method=PaymentMethod.CARD,
        amount=amount,
        card_id=card.id,
        expires_at=utcnow() + await invoice_ttl(app),
        description="شارژ کیف پول (کارت به کارت)",
        gateway_data={},
    )


async def invoice_card(app: App, session: AsyncSession, invoice: Invoice) -> PaymentCard | None:
    """The card of a pending card invoice; re-assigned when the admin removed or disabled it."""
    card = await session.get(PaymentCard, invoice.card_id) if invoice.card_id else None
    if card is None or not card.is_active:
        replacement = await pick_card(app, session)
        if replacement is not None:
            invoice.card_id = replacement.id
            return replacement
    return card


async def submit_receipt(
    session: AsyncSession, *, invoice_id: int, user_id: int, file_id: str, file_type: str
) -> tuple[str, Invoice | None]:
    """Attach a receipt. Result: ok | not_found | state | expired.

    A receipt for an invoice that expired a short while ago is still accepted (the transfer may have been
    made in time); the admin sees that it came late."""
    invoice = await lock_invoice(session, invoice_id)
    if (
        invoice is None
        or invoice.user_id != user_id
        or invoice.kind != InvoiceKind.TOPUP
        or invoice.method != PaymentMethod.CARD
    ):
        return "not_found", None
    if invoice.status not in (InvoiceStatus.PENDING, InvoiceStatus.EXPIRED):
        return "state", invoice
    if is_expired(invoice) and not late_payment_allowed(invoice):
        invoice.status = InvoiceStatus.EXPIRED.value
        return "expired", invoice
    if is_expired(invoice):
        invoice.admin_note = "رسید پس از پایان مهلت فاکتور ارسال شد"
    invoice.status = InvoiceStatus.REVIEW.value
    invoice.receipt_file_id = file_id
    invoice.gateway_data = {
        **(invoice.gateway_data or {}),
        "receipt_type": file_type,
        "receipt_at": utcnow().isoformat(),
    }
    await session.flush()
    return "ok", invoice


async def receipt_caption(app: App, session: AsyncSession, invoice: Invoice, extra: str = "") -> str:
    user = await session.get(User, invoice.user_id)
    card = await session.get(PaymentCard, invoice.card_id) if invoice.card_id else None
    data = invoice.gateway_data or {}
    try:
        at = datetime.fromisoformat(data["receipt_at"]) if data.get("receipt_at") else invoice.created_at
    except (TypeError, ValueError):
        at = invoice.created_at
    return texts.ADMIN_RECEIPT.format(
        name=esc(user.full_name if user and user.full_name else invoice.user_id),
        mention=esc(mention(user)),
        user_id=invoice.user_id,
        amount=money(invoice.amount),
        code=invoice.code,
        card=card_format(card.card_number) if card else "—",
        holder=esc(card.holder_name) if card else "—",
        time=jdatetime_str(at, app.config.tz),
    ) + await _verified_card_line(app, session, invoice) + extra


async def _verified_card_line(app: App, session: AsyncSession, invoice: Invoice) -> str:
    """Receipt review: the user's verified card (the transfer must come from it) when verification is on."""
    from app.services import kyc
    from app.texts import kyc as kyc_texts

    if invoice.method != PaymentMethod.CARD or await kyc.threshold(app) is None:
        return ""
    verified = await kyc.approved(session, invoice.user_id)
    if verified is None:
        return kyc_texts.RECEIPT_NOT_VERIFIED if await kyc.required(app, invoice.amount) else ""
    number = kyc.card_number(app, verified)
    return kyc_texts.RECEIPT_VERIFIED_CARD.format(card=card_format(number) if number else kyc.masked(verified.card_last4))


async def notify_receipt(app: App, bot: Bot, session: AsyncSession, invoice: Invoice) -> int:
    """Send the receipt to the admins with approve/reject buttons; remember the messages to update later.

    Call after committing the REVIEW status (admins may click immediately)."""
    caption = await receipt_caption(app, session, invoice)
    markup = kb.receipt_notification(invoice.id)
    is_document = (invoice.gateway_data or {}).get("receipt_type") == "document"
    messages = await notify_admins(
        bot,
        app,
        caption,
        markup,
        photo=None if is_document else invoice.receipt_file_id,
        document=invoice.receipt_file_id if is_document else None,
    )
    locked = await lock_invoice(session, invoice.id)
    if locked is not None and messages:
        locked.gateway_data = {
            **(locked.gateway_data or {}),
            "notify": [[m.chat.id, m.message_id] for m in messages],
        }
        await session.flush()
    return len(messages)


async def review_receipt(
    session: AsyncSession, invoice_id: int, *, admin_id: int, approve: bool, reason: str | None = None
) -> tuple[Invoice | None, bool]:
    """Approve (credit the wallet) or reject a receipt under a row lock.

    Returns (invoice, True) if this call handled it, (invoice, False) if it was not waiting for review
    (already handled by another admin, double click, ...)."""
    invoice = await lock_invoice(session, invoice_id)
    if invoice is None or invoice.kind != InvoiceKind.TOPUP:
        return None, False
    # waiting for a receipt review, OR an online (gateway) invoice still pending that the admin confirms by
    # hand (e.g. CubePay when the bank SMS never arrived but the money did)
    pending_gateway = invoice.status == InvoiceStatus.PENDING.value and invoice.method in GATEWAY_METHODS
    if invoice.status != InvoiceStatus.REVIEW.value and not pending_gateway:
        return invoice, False
    if approve:
        await wallet.mark_invoice_paid(session, invoice, reviewed_by=admin_id)
    else:
        invoice.status = InvoiceStatus.REJECTED.value
        invoice.admin_note = reason
        invoice.reviewed_by = admin_id
    await session.flush()
    return invoice, True


async def result_line(app: App, session: AsyncSession, invoice: Invoice, admin_name: str | None = None) -> str:
    """'✅ تایید شد توسط …' / '❌ رد شد توسط …' for a handled receipt."""
    if admin_name is None:
        admin_name = await reviewer_name(session, invoice.reviewed_by)
    when = jdatetime_str(invoice.paid_at or utcnow(), app.config.tz)
    if invoice.status == InvoiceStatus.PAID:
        return texts.ADMIN_RECEIPT_APPROVED.format(admin=esc(admin_name), time=when)
    if invoice.status == InvoiceStatus.REJECTED:
        return texts.ADMIN_RECEIPT_REJECTED.format(
            admin=esc(admin_name), time=jdatetime_str(utcnow(), app.config.tz), reason=esc(invoice.admin_note or texts.NO_REASON)
        )
    return "\n\n" + texts.INVOICE_STATUS.get(invoice.status, invoice.status)


async def reviewer_name(session: AsyncSession, admin_id: int | None) -> str:
    if admin_id is None:
        return "—"
    admin = await session.get(User, admin_id)
    if admin is None:
        return str(admin_id)
    return f"{admin.full_name or admin.id} (@{admin.username})" if admin.username else (admin.full_name or str(admin.id))


async def update_receipt_messages(
    app: App, bot: Bot, session: AsyncSession, invoice: Invoice, admin_name: str | None = None
) -> None:
    """Show the review result on every admin notification of this receipt (and remove the buttons)."""
    caption = await receipt_caption(app, session, invoice, await result_line(app, session, invoice, admin_name))
    for chat_id, message_id in (invoice.gateway_data or {}).get("notify", []):
        with contextlib.suppress(TelegramAPIError):
            await bot.edit_message_caption(chat_id=chat_id, message_id=message_id, caption=caption, reply_markup=None)


async def tell_user_reviewed(bot: Bot, session: AsyncSession, invoice: Invoice) -> None:
    if invoice.status == InvoiceStatus.PAID:
        user = await session.get(User, invoice.user_id)
        text = texts.TOPUP_APPROVED.format(
            amount=money(invoice.amount), code=invoice.code, balance=money(user.balance if user else 0)
        )
    else:
        text = texts.TOPUP_REJECTED.format(
            code=invoice.code, amount=money(invoice.amount), reason=esc(invoice.admin_note or texts.NO_REASON)
        )
    await safe_send(bot, invoice.user_id, text, kb.paid() if invoice.status == InvoiceStatus.PAID else kb.retry_topup())


# =====================================================================================
# Gateways: start
# =====================================================================================


async def start_cubepay(app: App, bot: Bot | None, session: AsyncSession, *, user_id: int, amount: int) -> Invoice:
    """Create the invoice and the CubePay payment (card-to-card confirmed automatically from the bank SMS).

    The callback URL is the bot's own deep link (the bot polls verify-payment, the callback is only a hint).
    `bot` may be None (website): the @username then comes from the cached setting.
    Raises GatewayUnavailable or CubePayError (the invoice is removed again on failure)."""
    if not await cubepay_ready(app):
        raise GatewayUnavailable("cubepay")
    token = str(await app.settings.get(K.CUBEPAY_TOKEN))
    bot_username = await resolve_bot_username(app, bot)
    if not bot_username:
        raise CubePayError(None, "could not resolve bot username")
    user = await session.get(User, user_id)
    invoice = await wallet.create_invoice(
        session,
        user_id=user_id,
        kind=InvoiceKind.TOPUP,
        method=PaymentMethod.CUBEPAY,
        amount=amount,
        expires_at=utcnow() + await invoice_ttl(app),
        description="شارژ کیف پول (کارت‌به‌کارت خودکار)",
        gateway_data={"amount_rial": amount * 10},
    )
    await session.commit()  # never hold a transaction while waiting on the gateway
    try:
        payment = await CubePayClient(app.http, token).create_payment(
            amount_rial=amount * 10,
            order_id=invoice.code,
            callback_url=f"https://t.me/{bot_username}?start=pay_{invoice.code}",
            customer_user_id=user_id,
            customer_username=user.username if user is not None else None,
            description=texts.ZARINPAL_DESCRIPTION.format(code=invoice.code),
        )
    except CubePayError:
        await session.delete(invoice)
        await session.commit()
        raise
    invoice.gateway_ref = payment.authority
    # CubePay's invoice lives 30 minutes: ours never outlives it
    invoice.expires_at = min(invoice.expires_at, payment.expires_at) if invoice.expires_at else payment.expires_at
    invoice.gateway_data = {
        **(invoice.gateway_data or {}),
        "pay_url": payment.payment_link,
        "pay_amount_toman": payment.pay_amount_toman,
        "card_number": payment.card_number,
        "card_holder": payment.card_holder,
        "show_card": payment.show_card_in_bot,
    }
    await session.commit()
    return invoice


def cubepay_error_text(error: CubePayError) -> str:
    return "⚠️ " + texts.CUBEPAY_ERRORS.get(error.status or 0, texts.GATEWAY_ERROR.removeprefix("⚠️ "))


async def start_zarinpal(app: App, bot: Bot | None, session: AsyncSession, *, user_id: int, amount: int) -> tuple[Invoice, str]:
    """Create the invoice and the Zarinpal payment; returns (invoice, pay_url).

    `bot` may be None (website): the @username then comes from the cached setting.
    Raises GatewayUnavailable or ZarinpalError (the invoice is removed again on failure)."""
    if not await zarinpal_ready(app):
        raise GatewayUnavailable("zarinpal")
    merchant = str(await app.settings.get(K.ZARINPAL_MERCHANT))
    sandbox = bool(await app.settings.get(K.ZARINPAL_SANDBOX))
    bot_username = await resolve_bot_username(app, bot)
    if not bot_username:
        raise ZarinpalError(None, "could not resolve bot username")
    invoice = await wallet.create_invoice(
        session,
        user_id=user_id,
        kind=InvoiceKind.TOPUP,
        method=PaymentMethod.ZARINPAL,
        amount=amount,
        expires_at=utcnow() + await invoice_ttl(app),
        description="شارژ کیف پول (زرین‌پال)",
        gateway_data={"sandbox": sandbox, "amount_rial": amount * 10},
    )
    await session.commit()  # never hold a transaction while waiting on the gateway
    client = ZarinpalClient(app.http, merchant, sandbox=sandbox)
    try:
        request = await client.request(
            amount_rial=amount * 10,
            description=texts.ZARINPAL_DESCRIPTION.format(code=invoice.code),
            callback_url=f"https://t.me/{bot_username}?start=pay_{invoice.code}",
            order_id=invoice.code,
        )
    except ZarinpalError:
        await session.delete(invoice)
        await session.commit()
        raise
    invoice.gateway_ref = request.authority
    invoice.gateway_data = {**(invoice.gateway_data or {}), "pay_url": request.pay_url}
    await session.commit()
    return invoice, request.pay_url


async def coin_estimates(app: App, usd: Decimal, coin_list: list[str]) -> dict[str, str]:
    """{coin: amount} for the coin-choice screen (coins NowPayments could not price are left out)."""
    if not await nowpayments_ready(app):
        return {}
    client = NowPaymentsClient(app.http, str(await app.settings.get(K.NOWPAYMENTS_API_KEY)).strip())
    try:
        values = await asyncio.wait_for(asyncio.gather(*(client.estimate(usd, c) for c in coin_list)), timeout=15)
    except asyncio.TimeoutError:
        return {}
    return {coin: value for coin, value in zip(coin_list, values) if value}


async def coin_minimums(app: App, coin_list: list[str]) -> dict[str, int]:
    """{coin: smallest Toman amount NowPayments accepts with it} (coins without a known minimum left out)."""
    if not await nowpayments_ready(app):
        return {}
    rate = int(await app.settings.get(K.USD_RATE) or 0)
    if rate <= 0:
        return {}
    cache_key = "vipbot:np:min:" + ",".join(sorted(coin_list))
    try:
        cached = await app.redis.get(cache_key)
        if cached:
            return {c: int(v) for c, v in json.loads(cached).items()}
    except Exception:
        logger.debug("coin minimum cache unavailable", exc_info=True)
    client = NowPaymentsClient(app.http, str(await app.settings.get(K.NOWPAYMENTS_API_KEY)).strip())
    try:
        values = await asyncio.wait_for(asyncio.gather(*(client.min_amount_usd(c) for c in coin_list)), timeout=15)
    except asyncio.TimeoutError:
        return {}
    result = {coin: min_toman(value, rate) for coin, value in zip(coin_list, values) if value}
    try:
        await app.redis.set(cache_key, json.dumps(result), ex=600)
    except Exception:
        logger.debug("coin minimum cache unavailable", exc_info=True)
    return result


async def start_tg_wallet(app: App, session: AsyncSession, *, user_id: int, amount: int) -> Invoice:
    from app.services.payments import tg_wallet

    if not await tg_wallet_ready(app):
        raise GatewayUnavailable("tg_wallet")
    address = str(await app.settings.get(K.TG_WALLET_ADDRESS) or "").strip()
    ton, nanoton, ton_usd, usd_rate = await tg_wallet.calculate_ton_amount(app, amount)
    ttl = int(await app.settings.get(K.INVOICE_TTL_MINUTES) or 30)
    invoice = await wallet.create_invoice(
        session,
        user_id=user_id,
        kind=InvoiceKind.TOPUP,
        method=PaymentMethod.TG_WALLET,
        amount=amount,
        expires_at=utcnow() + timedelta(minutes=ttl),
        description=f"Wallet top-up ({amount:,} Toman via Telegram Wallet TON)",
    )
    comment = f"SVB-{invoice.id}"
    ton_url, tk_url = tg_wallet.build_transfer_urls(address, nanoton, comment)
    invoice.gateway_ref = comment
    invoice.gateway_data = {
        "address": address,
        "comment": comment,
        "ton": ton,
        "nanoton": nanoton,
        "ton_usd": ton_usd,
        "usd_rate": usd_rate,
        "ton_url": ton_url,
        "tk_url": tk_url,
    }
    await session.flush()
    return invoice


async def start_nowpayments(app: App, session: AsyncSession, *, user_id: int, amount: int, coin: str) -> Invoice:
    """Create the invoice and the NowPayments payment. Raises GatewayUnavailable or NowPaymentsError."""
    if not await nowpayments_ready(app) or coin not in await coins(app):
        raise GatewayUnavailable("nowpayments")
    api_key = str(await app.settings.get(K.NOWPAYMENTS_API_KEY)).strip()
    rate = int(await app.settings.get(K.USD_RATE))
    usd = usd_from_toman(amount, rate)
    client = NowPaymentsClient(app.http, api_key)
    # NowPayments refuses payments below a per-coin minimum (network fees): tell the user the real minimum
    # instead of creating an invoice that fails.
    minimum = await client.min_amount_usd(coin)
    if minimum is not None and usd < minimum:
        error = NowPaymentsError("AMOUNT_MINIMAL_ERROR", f"minimum {minimum} USD", 400)
        error.min_usd = minimum
        raise error
    invoice = await wallet.create_invoice(
        session,
        user_id=user_id,
        kind=InvoiceKind.TOPUP,
        method=PaymentMethod.NOWPAYMENTS,
        amount=amount,
        expires_at=utcnow() + await invoice_ttl(app),
        description="شارژ کیف پول (ارز دیجیتال)",
        gateway_data={"price_usd": str(usd), "coin": coin},
    )
    await session.commit()
    try:
        payment = await client.create_payment(
            price_usd=usd, pay_currency=coin, order_id=invoice.code, description=f"Wallet top-up {invoice.code}"
        )
    except NowPaymentsError:
        await session.delete(invoice)
        await session.commit()
        raise
    invoice.gateway_ref = payment.payment_id
    invoice.gateway_data = {
        **(invoice.gateway_data or {}),
        "pay_address": payment.pay_address,
        "pay_amount": payment.pay_amount,
        "pay_currency": payment.pay_currency or coin,
        "network": payment.network,
        "extra_id": payment.extra_id,
        "np_status": payment.status,
    }
    await session.commit()
    return invoice


# =====================================================================================
# Gateways: verification
# =====================================================================================


def zarinpal_error_text(code: int | None) -> str:
    if code is None:
        return texts.GATEWAY_ERROR
    return "⚠️ " + texts.ZARINPAL_ERRORS.get(code, texts.GATEWAY_ERROR.removeprefix("⚠️ "))


async def alert_admins_gateway_error(app: App, bot: Bot, gateway: str, code: str | None, message: str) -> None:
    """Tell the admins (at most once an hour per gateway/code) that a gateway refuses to create payments."""
    key = f"vipbot:gateway-alert:{gateway}:{code}"
    try:
        if not await app.redis.set(key, 1, nx=True, ex=3600):
            return
    except Exception:  # Redis hiccup: still tell the admins
        logger.warning("Could not throttle the gateway alert", exc_info=True)
    await notify_admins(
        bot, app, texts.ADMIN_GATEWAY_ERROR.format(gateway=esc(gateway), code=esc(code or "?"), message=esc(message[:300]))
    )


def min_toman(min_usd: Decimal, usd_rate: int) -> int:
    """USD minimum -> Toman, rounded up to a whole thousand (plus 2% so the rate wobble never refuses it)."""
    value = int((min_usd * Decimal(usd_rate) * Decimal("1.02")).to_integral_value(rounding=ROUND_CEILING))
    return -(-value // 1000) * 1000


def nowpayments_error_text(code: str | None, *, minimum: int | None = None) -> str:
    if code == "AMOUNT_MINIMAL_ERROR" and minimum:
        return "⚠️ " + texts.NOWPAYMENTS_MINIMUM.format(minimum=money(minimum))
    if code in texts.NOWPAYMENTS_ERRORS:
        return "⚠️ " + texts.NOWPAYMENTS_ERRORS[code]  # type: ignore[index]
    if code and code not in ("network", "invalid_response"):
        return texts.GATEWAY_ERROR + texts.GATEWAY_ERROR_CODE.format(code=esc(code))
    return texts.GATEWAY_ERROR


@dataclass
class GatewayCheck:
    outcome: str  # paid | waiting | progress | partial | failed | error
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None  # Persian reason (for "error")
    permanent: bool = False  # the error will not go away by retrying


async def query_gateway(app: App, invoice: Invoice) -> GatewayCheck:
    """Ask the gateway about an invoice (no database access)."""
    data = invoice.gateway_data or {}
    if not invoice.gateway_ref:
        return GatewayCheck("failed", permanent=True)
    if invoice.method == PaymentMethod.ZARINPAL:
        merchant = await app.settings.get(K.ZARINPAL_MERCHANT)
        if not merchant:
            return GatewayCheck("error", error=texts.GATEWAY_ERROR)
        client = ZarinpalClient(app.http, str(merchant), sandbox=bool(data.get("sandbox", False)))
        try:
            result = await client.verify(
                amount_rial=int(data.get("amount_rial") or invoice.amount * 10), authority=invoice.gateway_ref
            )
        except ZarinpalError as exc:
            return GatewayCheck("error", error=zarinpal_error_text(exc.code), permanent=exc.code not in (None, -12))
        if result.paid:
            return GatewayCheck("paid", {"ref_id": result.ref_id, "card_pan": result.card_pan, "zp_code": result.code})
        return GatewayCheck("waiting")
    if invoice.method == PaymentMethod.CUBEPAY:
        token = await app.settings.get(K.CUBEPAY_TOKEN)
        if not token:
            return GatewayCheck("error", error=texts.GATEWAY_ERROR)
        try:
            result = await CubePayClient(app.http, str(token)).verify(invoice.gateway_ref)
        except CubePayError as exc:
            return GatewayCheck("error", error=cubepay_error_text(exc), permanent=exc.status == 401)
        if result.paid:
            if result.order_id and result.order_id != invoice.code:
                logger.error("CubePay authority %s belongs to order %s, not %s", invoice.gateway_ref, result.order_id, invoice.code)
                return GatewayCheck("error", error=texts.GATEWAY_ERROR, permanent=True)
            return GatewayCheck("paid", {"cube_status": result.outcome, "cube_amount_rial": result.amount_rial})
        if result.outcome == "waiting":
            return GatewayCheck("waiting")
        if result.outcome == "unknown":
            return GatewayCheck("error", error=texts.GATEWAY_ERROR, permanent=True)
        return GatewayCheck("failed")
    if invoice.method == PaymentMethod.NOWPAYMENTS:
        api_key = await app.settings.get(K.NOWPAYMENTS_API_KEY)
        if not api_key:
            return GatewayCheck("error", error=texts.GATEWAY_ERROR)
        try:
            payment = await NowPaymentsClient(app.http, str(api_key)).get_payment(invoice.gateway_ref)
        except NowPaymentsError as exc:
            return GatewayCheck("error", error=nowpayments_error_text(exc.code), permanent=exc.status == 404)
        info = {"np_status": payment.status, "actually_paid": payment.actually_paid}
        if payment.status in PAID_STATUSES:
            return GatewayCheck("paid", info)
        if payment.status in PROGRESS_STATUSES:
            return GatewayCheck("progress", info)
        if payment.status in PARTIAL_STATUSES:
            return GatewayCheck("partial", info)
        if payment.status == "expired":
            # NowPayments' own payment window is over, but coins sent late still arrive: keep checking until
            # our deadline (the late-payment recheck credits them after that too)
            return GatewayCheck("waiting", info)
        if payment.status in FAILED_STATUSES:
            return GatewayCheck("failed", info)
        return GatewayCheck("waiting", info)
    if invoice.method == PaymentMethod.TG_WALLET:
        from app.services.payments import tg_wallet

        address = str(data.get("address") or await app.settings.get(K.TG_WALLET_ADDRESS) or "").strip()
        nanoton = int(data.get("nanoton") or 0)
        comment = str(data.get("comment") or invoice.gateway_ref or "")
        if not address or nanoton <= 0 or not comment:
            return GatewayCheck("error", error=texts.GATEWAY_ERROR, permanent=True)
        paid, tx_hash = await tg_wallet.verify_ton_payment(
            app, address=address, expected_nanoton=nanoton, comment=comment
        )
        if paid:
            return GatewayCheck("paid", {"tx_hash": tx_hash, "ton": data.get("ton")})
        return GatewayCheck("waiting")
    return GatewayCheck("error", error=texts.GATEWAY_ERROR, permanent=True)


async def settle_paid(
    session: AsyncSession,
    invoice_id: int,
    *,
    data: dict[str, Any] | None = None,
    reviewed_by: int | None = None,
    reopen: bool = False,
) -> tuple[Invoice, bool]:
    """Credit a confirmed payment exactly once (row lock). Returns (invoice, newly_paid).

    `reopen=True` also credits an invoice that was closed (expired/cancelled) before the payment was
    confirmed, e.g. the user paid at the last minute and came back through the deep link."""
    invoice = await lock_invoice(session, invoice_id)
    if invoice is None:
        raise LookupError(invoice_id)
    if invoice.status == InvoiceStatus.PAID:
        return invoice, False
    if reopen and invoice.status in (InvoiceStatus.EXPIRED, InvoiceStatus.CANCELLED):
        invoice.status = InvoiceStatus.PENDING.value
        invoice.admin_note = "پرداخت پس از بسته شدن فاکتور تایید شد"
    if invoice.status not in (InvoiceStatus.PENDING, InvoiceStatus.REVIEW):
        return invoice, False
    if data:
        invoice.gateway_data = {**(invoice.gateway_data or {}), **{k: v for k, v in data.items() if v is not None}}
    await wallet.mark_invoice_paid(session, invoice, reviewed_by=reviewed_by)
    return invoice, True


@dataclass
class CheckResult:
    outcome: str  # paid | waiting | progress | partial | failed | error | closed
    invoice: Invoice
    newly_paid: bool = False
    balance: int | None = None
    error: str | None = None


async def announce_paid(app: App, bot: Bot, session: AsyncSession, invoice: Invoice, *, notify_user: bool) -> None:
    user = await session.get(User, invoice.user_id)
    if notify_user:
        await safe_send(
            bot,
            invoice.user_id,
            texts.TOPUP_PAID_NOTICE.format(
                amount=money(invoice.amount), code=invoice.code, balance=money(user.balance if user else 0)
            ),
            kb.paid(),
        )
    admin_text = texts.ADMIN_GATEWAY_PAID.format(
        name=esc(user.full_name if user and user.full_name else invoice.user_id),
        mention=esc(mention(user)),
        user_id=invoice.user_id,
        amount=money(invoice.amount),
        method=texts.METHOD_NAMES.get(invoice.method, invoice.method),
        code=invoice.code,
    )
    if invoice.method == PaymentMethod.TG_WALLET:
        gdata = invoice.gateway_data or {}
        if gdata.get("ton"):
            admin_text += f"\n💎 مبلغ واریزی: <code>{esc(str(gdata['ton']))} TON</code>"
        if gdata.get("tx_hash"):
            admin_text += f"\n🔗 تراکنش: <code>{esc(str(gdata['tx_hash'])[:24])}</code>"
    await notify_admins(bot, app, admin_text)
    from app.services import botlicense as _bl
    from app.services.notify import admin_targets

    already = set(await admin_targets(app))
    for cid in await _bl.creator_ids(app):
        if cid not in already:
            await safe_send(bot, cid, admin_text)
    if user is not None:
        await _try_auto_complete_vpn_order(app, bot, session, user)


async def _try_auto_complete_vpn_order(app: App, bot: Bot, session: AsyncSession, user: User) -> None:
    """If the user just topped up because of insufficient balance on a VPN order, auto-checkout & deliver."""
    import json as _json
    key = f"vipbot:pending_auto_buy:{user.id}"
    try:
        raw = await app.redis.get(key)
        if not raw:
            return
        data = _json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        required = int(data.get("required") or 0)
        if user.balance < required:
            return
        await app.redis.delete(key)
    except Exception:
        return

    try:
        from app.db.enums import ProductKind
        from app.keyboards import vpn as vpn_kb
        from app.services import purchase, vpn
        from app.texts import vpn as vpn_texts

        order = await vpn.load_order(app, session, user.id, data)
        quote = await purchase.quote_price(
            session, user_id=user.id, kind=ProductKind.VPN, base_price=order.base_price, code=order.code, app=app
        )
        placed = await vpn.place_order(app, session, user.id, order, quote)
        await session.commit()
        outcome = await vpn.provision(app, session, placed.service)
        if outcome.ok:
            await session.commit()
            delivery = await vpn.build_delivery(
                app, bot, session, placed.service, placed.account, order,
                placed.invoice.code if placed.invoice else "—",
            )
            await safe_send(
                bot,
                user.id,
                f"🎉 <b>شارژ انجام شد و سفارش VPN شما خودکار تحویل داده شد!</b>\n\n{delivery.text}",
                vpn_kb.after_order(),
            )
        elif await vpn.enqueue_retry(app, placed.service.id, 1):
            await session.commit()
            await safe_send(
                bot,
                user.id,
                vpn_texts.DELIVERY_QUEUED.format(
                    username=esc(placed.account.username),
                    code=esc(placed.invoice.code if placed.invoice else "—"),
                ),
                vpn_kb.after_order(),
            )
    except Exception:
        logger.warning("Auto-checkout after topup failed for user %s", user.id, exc_info=True)


async def _handle_partial(app: App, bot: Bot, session: AsyncSession, invoice_id: int, check: GatewayCheck) -> Invoice:
    invoice = await lock_invoice(session, invoice_id)
    assert invoice is not None
    data = invoice.gateway_data or {}
    if data.get("partial_notified") or invoice.status != InvoiceStatus.PENDING:
        await session.commit()
        return invoice
    invoice.gateway_data = {**data, **{k: v for k, v in check.data.items() if v is not None}, "partial_notified": True}
    await session.commit()
    user = await session.get(User, invoice.user_id)
    ticker = str(data.get("pay_currency") or data.get("coin") or "").upper()
    paid = str(check.data.get("actually_paid") or "0")
    expected = str(data.get("pay_amount") or "—")
    await safe_send(
        bot,
        invoice.user_id,
        texts.PAYMENT_PARTIAL.format(code=invoice.code, paid=esc(paid), expected=esc(expected), ticker=esc(ticker)),
    )
    await notify_admins(
        bot,
        app,
        texts.ADMIN_PARTIAL.format(
            name=esc(user.full_name if user and user.full_name else invoice.user_id),
            mention=esc(mention(user)),
            user_id=invoice.user_id,
            code=invoice.code,
            amount=money(invoice.amount),
            paid=esc(paid),
            expected=esc(expected),
            ticker=esc(ticker),
            payment_id=esc(invoice.gateway_ref or "—"),
        ),
    )
    return invoice


async def check_invoice(
    app: App,
    bot: Bot,
    session: AsyncSession,
    invoice_id: int,
    *,
    final: bool = False,
    notify_user: bool = False,
    reopen: bool = False,
) -> CheckResult:
    """Verify a gateway invoice and credit it if paid (idempotent; safe against concurrent checks).

    * final=True (expiry): an unpaid invoice becomes EXPIRED (slow crypto confirmations get a grace period).
    * notify_user=True: the user gets a chat message when the wallet is credited (jobs); handlers show a
      screen instead.
    * reopen=True: also verify an expired/cancelled invoice (late payment via the return link).
    """
    invoice = await session.get(Invoice, invoice_id, populate_existing=True)
    if invoice is None:
        raise LookupError(invoice_id)
    if invoice.status == InvoiceStatus.PAID:
        user = await session.get(User, invoice.user_id)
        return CheckResult("paid", invoice, balance=user.balance if user else None)
    checkable = invoice.status == InvoiceStatus.PENDING or (
        reopen and invoice.status in (InvoiceStatus.EXPIRED, InvoiceStatus.CANCELLED)
    )
    if invoice.method not in GATEWAY_METHODS or not checkable:
        return CheckResult("closed", invoice)

    await session.commit()  # release the transaction before the network call
    check = await query_gateway(app, invoice)

    if check.outcome == "paid":
        invoice, newly = await settle_paid(session, invoice_id, data=check.data, reopen=reopen)
        user = await session.get(User, invoice.user_id)
        balance = user.balance if user else None
        await session.commit()
        if newly:
            logger.info("Top-up %s paid via %s", invoice.code, invoice.method)
            await announce_paid(app, bot, session, invoice, notify_user=notify_user)
        return CheckResult("paid", invoice, newly_paid=newly, balance=balance)

    if check.outcome == "partial":
        invoice = await _handle_partial(app, bot, session, invoice_id, check)
        if final and invoice.expires_at is not None and utcnow() > invoice.expires_at + GATEWAY_GRACE:
            await close_invoice(session, invoice_id, InvoiceStatus.EXPIRED, note="پرداخت ناقص ارز دیجیتال")
            await session.commit()
            return CheckResult("failed", invoice)
        return CheckResult("partial", invoice)

    if check.outcome == "failed":
        await close_invoice(session, invoice_id, InvoiceStatus.EXPIRED)
        await session.commit()
        return CheckResult("failed", invoice)

    if final:
        past_grace = invoice.expires_at is None or utcnow() > invoice.expires_at + GATEWAY_GRACE
        if (
            check.outcome == "waiting"
            or (check.outcome == "error" and (check.permanent or past_grace))
            or (check.outcome == "progress" and past_grace)
        ):
            await close_invoice(session, invoice_id, InvoiceStatus.EXPIRED)
            await session.commit()
            return CheckResult("failed", invoice)
    return CheckResult(check.outcome, invoice, error=check.error)


# =====================================================================================
# Worker helpers
# =====================================================================================


async def check_pending_gateways(app: App, bot: Bot, *, limit: int = 100) -> int:
    """Verify pending gateway invoices, and expired ones whose payment may still arrive (late payments are
    credited too). Returns how many were credited now."""
    async with app.session_factory() as session:
        ids = (
            await session.execute(
                select(Invoice.id)
                .where(
                    Invoice.kind == InvoiceKind.TOPUP.value,
                    Invoice.status == InvoiceStatus.PENDING.value,
                    Invoice.method.in_(GATEWAY_METHODS),
                    Invoice.gateway_ref.is_not(None),
                    or_(Invoice.expires_at.is_(None), Invoice.expires_at > utcnow()),
                )
                .order_by(Invoice.id)
                .limit(limit)
            )
        ).scalars().all()
        late = (
            await session.execute(
                select(Invoice.id)
                .where(
                    Invoice.kind == InvoiceKind.TOPUP.value,
                    Invoice.status == InvoiceStatus.EXPIRED.value,
                    Invoice.method.in_(GATEWAY_METHODS),
                    Invoice.gateway_ref.is_not(None),
                    Invoice.expires_at > utcnow() - LATE_PAYMENT_WINDOW,
                )
                .order_by(Invoice.id)
                .limit(limit)
            )
        ).scalars().all()
    credited = 0
    for invoice_id, reopen in [(i, False) for i in ids] + [(i, True) for i in late]:
        try:
            async with app.session_factory() as session:
                result = await check_invoice(app, bot, session, invoice_id, notify_user=True, reopen=reopen)
                credited += int(result.newly_paid)
        except Exception:
            logger.exception("Checking invoice %s failed", invoice_id)
    return credited


async def expire_stale_invoices(app: App, bot: Bot, *, limit: int = 200) -> int:
    """PENDING top-ups past their deadline -> EXPIRED (gateway ones get a last verification first)."""
    async with app.session_factory() as session:
        rows = (
            await session.execute(
                select(Invoice.id, Invoice.method)
                .where(
                    Invoice.kind == InvoiceKind.TOPUP.value,
                    Invoice.status == InvoiceStatus.PENDING.value,
                    Invoice.expires_at.is_not(None),
                    Invoice.expires_at <= utcnow(),
                )
                .order_by(Invoice.id)
                .limit(limit)
            )
        ).all()
    expired = 0
    for invoice_id, method in rows:
        try:
            async with app.session_factory() as session:
                if method in GATEWAY_METHODS:
                    result = await check_invoice(app, bot, session, invoice_id, final=True, notify_user=True)
                    expired += int(result.outcome == "failed")
                else:
                    if await close_invoice(session, invoice_id, InvoiceStatus.EXPIRED):
                        expired += 1
                    await session.commit()
        except Exception:
            logger.exception("Expiring invoice %s failed", invoice_id)
    return expired


__all__ = [
    "CheckResult",
    "GatewayCheck",
    "GatewayUnavailable",
    "MAX_OPEN_INVOICES",
    "available_methods",
    "check_invoice",
    "check_pending_gateways",
    "close_invoice",
    "create_card_invoice",
    "expire_stale_invoices",
    "limits",
    "notify_receipt",
    "preset_amounts",
    "query_gateway",
    "review_receipt",
    "settle_paid",
    "start_nowpayments",
    "start_cubepay",
    "start_zarinpal",
    "submit_receipt",
]
