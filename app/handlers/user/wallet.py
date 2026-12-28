"""Wallet: balance, top-up (card-to-card receipt, Zarinpal, NowPayments), invoices list/details, payment return (/start pay_<TXN>). Entry points: MenuCB(action='wallet'), TopupCB.

Owner: feature A.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod
from app.db.models import Invoice, User
from app.filters import IsPrivate
from app.keyboards import wallet as kb
from app.keyboards.common import MenuCB, TopupCB
from app.handlers.admin.payments import get_card_sheba
from app.services import kyc
from app.services import wallet as wallet_service
from app.services.payments import topup
from app.services.payments.nowpayments import NowPaymentsError, usd_from_toman
from app.services.payments.cubepay import CubePayError
from app.services.payments.zarinpal import ZarinpalError
from app.services.settings import K
from app.states.wallet import TopupStates
from app.texts import common
from app.texts import kyc as kyc_texts
from app.texts import wallet as texts
from app.ui import rich as rich_ui
from app.ui.buttons import Kb, blue, red
from app.ui.screen import render
from app.utils.codes import normalize_txn
from app.utils.jalali import jdatetime_str
from app.utils.text import card_format, esc, money, parse_int

logger = logging.getLogger(__name__)

router = Router(name="user.wallet")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())

NOT_COMMAND = ~F.text.startswith("/")  # let /start, /menu ... through while a form is open
INVOICES_SHOWN = 10
BUSY_TTL = 30  # seconds; guards invoice creation against double clicks

Event = Message | CallbackQuery


async def _alert(event: Event, text: str) -> None:
    if isinstance(event, CallbackQuery):
        with contextlib.suppress(TelegramBadRequest):
            await event.answer(text, show_alert=True)


async def _acquire(app: App, user_id: int) -> bool:
    try:
        return bool(await app.redis.set(f"vipbot:wallet:busy:{user_id}", 1, nx=True, ex=BUSY_TTL))
    except Exception:
        return True


async def _release(app: App, user_id: int) -> None:
    with contextlib.suppress(Exception):
        await app.redis.delete(f"vipbot:wallet:busy:{user_id}")


async def _own_invoice(session: AsyncSession, invoice_id: int, user: User) -> Invoice | None:
    invoice = await session.get(Invoice, invoice_id, populate_existing=True)
    if invoice is None or invoice.user_id != user.id or invoice.kind != InvoiceKind.TOPUP:
        return None
    return invoice


# =====================================================================================
# Wallet home
# =====================================================================================


async def show_wallet(event: Event, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    await state.clear()
    open_count = await topup.open_invoice_count(session, user.id)
    if await app.settings.get(K.RICH_UI_ENABLED):
        text = "\n\n".join([
            rich_ui.heading("💳 کیف پول"),
            rich_ui.kv_table([
                ("💰 موجودی کیف پول", f"<b>{money(user.balance)}</b>"),
                ("⏳ فاکتورهای باز", f"{open_count} مورد" if open_count else "ندارید"),
                ("⚡ وضعیت شارژ", "آنی و آنلاین ✅"),
            ]),
            rich_ui.quote("برای افزایش موجودی یا مشاهده سوابق تراکنش از دکمه‌های زیر استفاده کنید 👇"),
        ])
    else:
        extra = texts.WALLET_OPEN_INVOICES.format(count=open_count) if open_count else ""
        text = texts.WALLET_HOME.format(balance=money(user.balance), extra=extra)
    await render(event, app, text, kb.wallet_home())


@router.callback_query(MenuCB.filter(F.action == "wallet"))
async def cb_wallet(call: CallbackQuery, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    await show_wallet(call, app, session, user, state)


# =====================================================================================
# Top-up: method -> amount -> invoice
# =====================================================================================


async def show_methods(
    event: Event, app: App, session: AsyncSession, user: User, *, amount: int = 0, note: str = ""
) -> None:
    methods = await topup.available_methods(app, session)
    if not methods:
        support = await app.settings.get(K.SUPPORT_USERNAME)
        text = texts.NO_METHODS.format(support=f" ({esc(support)})" if support else "")
        await render(event, app, text, kb.no_methods())
        return
    amount_line = texts.CHOSEN_AMOUNT_LINE.format(amount=money(amount)) if amount else ""
    if (
        amount
        and any(m in kyc.CARD_TO_CARD_METHODS for m in methods)
        and await kyc.required(app, amount)
        and await kyc.approved(session, user.id) is None
    ):
        from app.handlers.user.kyc import crypto_possible

        crypto = kyc_texts.METHODS_NOTE_CRYPTO if await crypto_possible(app, amount) else ""
        note += kyc_texts.METHODS_NOTE.format(threshold=money(await kyc.threshold(app) or 0), crypto=crypto)
    text = note + texts.CHOOSE_METHOD.format(balance=money(user.balance), amount_line=amount_line)
    await render(event, app, text, kb.methods(methods, amount))


@router.callback_query(kb.WalletCB.filter(F.action == "topup"))
async def cb_topup(call: CallbackQuery, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    await state.clear()
    await show_methods(call, app, session, user)


@router.callback_query(TopupCB.filter())
async def cb_topup_shortcut(
    call: CallbackQuery, callback_data: TopupCB, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    """"Top up the missing amount" from the insufficient-balance screens of every purchase flow."""
    await state.clear()
    amount, note = max(callback_data.amount, 0), ""
    if amount > 0:
        low, high = await topup.limits(app)
        amount = topup.round_up(max(amount, low))
        if amount > high:
            note = texts.AMOUNT_TOO_HIGH_NOTE.format(amount=money(amount))
            amount = 0
    await show_methods(call, app, session, user, amount=amount, note=note)


async def show_amounts(event: Event, app: App, method: str, note: str = "") -> None:
    low, high = await topup.limits(app, method)
    text = note + texts.CHOOSE_AMOUNT.format(
        method=texts.METHOD_NAMES.get(method, method), min=money(low), max=money(high)
    )
    await render(event, app, text, kb.amounts(method, await topup.preset_amounts(app, method)))


@router.callback_query(kb.TopupMethodCB.filter())
async def cb_method(
    call: CallbackQuery,
    callback_data: kb.TopupMethodCB,
    app: App,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
) -> None:
    await state.clear()
    method = callback_data.method
    if method not in await topup.available_methods(app, session):
        await _alert(call, texts.METHOD_UNAVAILABLE)
        await show_methods(call, app, session, user)
        return
    low, high = await topup.limits(app, method)
    if callback_data.amount > 0 and low <= callback_data.amount <= high:
        await start_topup(call, app, session, user, state, bot, method=method, amount=callback_data.amount)
        return
    await show_amounts(call, app, method)


@router.callback_query(kb.TopupAmountCB.filter())
async def cb_amount(
    call: CallbackQuery,
    callback_data: kb.TopupAmountCB,
    app: App,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
) -> None:
    method = callback_data.method
    if method not in await topup.available_methods(app, session):
        await state.clear()
        await _alert(call, texts.METHOD_UNAVAILABLE)
        await show_methods(call, app, session, user)
        return
    low, high = await topup.limits(app, method)
    if callback_data.amount == 0:
        await state.set_state(TopupStates.amount)
        await state.update_data(method=method)
        await render(call, app, texts.ENTER_AMOUNT.format(min=money(low), max=money(high)), kb.custom_amount(method))
        return
    if not low <= callback_data.amount <= high:  # the presets changed since the screen was shown
        await _alert(call, texts.AMOUNT_OUT_OF_RANGE.format(min=money(low), max=money(high)).replace("<b>", "").replace("</b>", ""))
        await show_amounts(call, app, method)
        return
    await ask_topup_purpose(call, app, state, method=method, amount=callback_data.amount)


@router.message(TopupStates.amount, F.text, NOT_COMMAND)
async def msg_custom_amount(
    message: Message, app: App, session: AsyncSession, user: User, state: FSMContext, bot: Bot
) -> None:
    method = (await state.get_data()).get("method")
    if method is None:
        await show_wallet(message, app, session, user, state)
        return
    low, high = await topup.limits(app, method)
    prompt = texts.ENTER_AMOUNT.format(min=money(low), max=money(high))
    value = parse_int(message.text)
    if value is None:
        await render(message, app, f"{common.INVALID_NUMBER}\n\n{prompt}", kb.custom_amount(method))
        return
    if not low <= value <= high:
        error = texts.AMOUNT_OUT_OF_RANGE.format(min=money(low), max=money(high))
        await render(message, app, f"{error}\n\n{prompt}", kb.custom_amount(method))
        return
    await ask_topup_purpose(message, app, state, method=method, amount=value)


@router.message(TopupStates.amount, NOT_COMMAND)
async def msg_custom_amount_wrong(message: Message, app: App, state: FSMContext) -> None:
    method = (await state.get_data()).get("method", PaymentMethod.CARD.value)
    low, high = await topup.limits(app, method)
    prompt = texts.ENTER_AMOUNT.format(min=money(low), max=money(high))
    await render(message, app, f"{common.SEND_TEXT}\n\n{prompt}", kb.custom_amount(method))


def _too_many_open_markup() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_INVOICES, kb.WalletCB(action="invoices")))
        .row(red(texts.BTN_BACK_TO_WALLET, MenuCB(action="wallet")))
        .markup()
    )


async def _guard_new_invoice(event: Event, app: App, session: AsyncSession, user: User) -> bool:
    open_count = await topup.open_invoice_count(session, user.id)
    if open_count >= topup.MAX_OPEN_INVOICES:
        await render(event, app, texts.TOO_MANY_OPEN.format(count=open_count), _too_many_open_markup())
        return False
    if not await _acquire(app, user.id):
        await _alert(event, texts.PROCESSING)
        return False
    return True


async def ask_topup_purpose(event: Event, app: App, state: FSMContext, *, method: str, amount: int) -> None:
    await state.set_state(TopupStates.purpose)
    await state.update_data(method=method, amount=amount)
    await render(event, app, texts.TOPUP_ASK_PURPOSE.format(amount=money(amount)), kb.topup_purposes(method, amount))


@router.callback_query(kb.TopupPurposeCB.filter())
async def cb_topup_purpose(
    call: CallbackQuery,
    callback_data: kb.TopupPurposeCB,
    app: App,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
) -> None:
    if callback_data.purpose == "__skip__":
        data = await state.get_data()
        purpose = str(data.get("purpose") or "")
        await state.clear()
        await start_topup(call, app, session, user, state, bot, method=callback_data.method, amount=callback_data.amount, purpose=purpose, user_note="")
        return
    purpose_lbl = kb.TOPUP_PURPOSE_MAP.get(callback_data.purpose, "سایر موارد")
    await state.set_state(TopupStates.note)
    await state.update_data(method=callback_data.method, amount=callback_data.amount, purpose=purpose_lbl)
    await render(
        call,
        app,
        texts.TOPUP_ASK_NOTE.format(amount=money(callback_data.amount), purpose=esc(purpose_lbl)),
        kb.topup_note(callback_data.method, callback_data.amount),
    )


@router.message(TopupStates.note, F.text, NOT_COMMAND)
async def msg_topup_note(
    message: Message, app: App, session: AsyncSession, user: User, state: FSMContext, bot: Bot
) -> None:
    data = await state.get_data()
    method = str(data.get("method") or PaymentMethod.CARD.value)
    amount = int(data.get("amount") or 0)
    purpose = str(data.get("purpose") or "")
    user_note = (message.text or "").strip()[:400]
    await state.clear()
    await start_topup(message, app, session, user, state, bot, method=method, amount=amount, purpose=purpose, user_note=user_note)


async def start_topup(
    event: Event,
    app: App,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
    *,
    method: str,
    amount: int,
    purpose: str = "",
    user_note: str = "",
) -> None:
    if method == PaymentMethod.NOWPAYMENTS:
        coin_list = await topup.coins(app)
        if not coin_list:
            await render(event, app, texts.NO_COINS, kb.retry_topup())
            return
        rate = int(await app.settings.get(K.USD_RATE))
        usd = usd_from_toman(amount, rate)
        minimums = await topup.coin_minimums(app, list(coin_list))
        # Coins whose network minimum is above this amount are not offered (they would only fail).
        usable = [c for c in coin_list if minimums.get(c, 0) <= amount]
        too_small = [c for c in coin_list if c not in usable]
        if not usable:
            lowest = min(minimums[c] for c in too_small)
            await render(event, app, texts.COINS_ALL_ABOVE_AMOUNT.format(amount=money(amount), minimum=money(lowest)),
                         kb.retry_topup())
            return
        estimates = await topup.coin_estimates(app, usd, usable)
        lines = "".join(
            texts.COIN_ESTIMATE_LINE.format(coin=esc(kb.coin_name(c)), amount=esc(estimates[c]))
            for c in usable if c in estimates
        )
        blocked = "".join(
            texts.COIN_MINIMUM_LINE.format(coin=esc(kb.coin_name(c)), minimum=money(minimums[c])) for c in too_small
        )
        text = texts.CHOOSE_COIN.format(
            amount=money(amount), usd=usd, rate=f"{rate:,}",
            estimates=(texts.COIN_ESTIMATE_TITLE + lines if lines else "")
            + (texts.COIN_MINIMUM_TITLE + blocked if blocked else ""),
        )
        await render(event, app, text, kb.coins(amount, usable))
        return
    if method in kyc.CARD_TO_CARD_METHODS and await _needs_verification(app, session, user, amount):
        # Large card-to-card top-ups only from a verified card (anti-phishing / stolen cards).
        from app.handlers.user.kyc import show_required

        await show_required(event, app, session, user, amount)
        return
    if not await _guard_new_invoice(event, app, session, user):
        return
    try:
        if method == PaymentMethod.CARD:
            invoice = await topup.create_card_invoice(app, session, user_id=user.id, amount=amount)
            if invoice is None:
                await render(event, app, texts.CARD_UNAVAILABLE, kb.retry_topup())
                return
            if purpose or user_note:
                gd = dict(invoice.gateway_data or {})
                if purpose:
                    gd["purpose"] = purpose
                    invoice.description = f"شارژ کیف‌پول — {purpose}"
                if user_note:
                    gd["user_note"] = user_note
                invoice.gateway_data = gd
            await session.commit()
            await show_card_invoice(event, app, session, state, invoice)
        elif method == PaymentMethod.CUBEPAY:
            try:
                invoice = await topup.start_cubepay(app, bot, session, user_id=user.id, amount=amount)
            except topup.GatewayUnavailable:
                await render(event, app, texts.METHOD_UNAVAILABLE, kb.retry_topup())
                return
            except CubePayError as exc:
                reason = topup.cubepay_error_text(exc)
                await render(event, app, texts.GATEWAY_START_FAILED.format(reason=reason), kb.retry_topup())
                if exc.status in (401, 402, 403):  # the merchant account needs attention
                    await topup.alert_admins_gateway_error(app, bot, "CubePay", str(exc.status), exc.message)
                return
            await show_cubepay_invoice(event, app, invoice)
        elif method == PaymentMethod.ZARINPAL:
            try:
                invoice, pay_url = await topup.start_zarinpal(app, bot, session, user_id=user.id, amount=amount)
            except topup.GatewayUnavailable:
                await render(event, app, texts.METHOD_UNAVAILABLE, kb.retry_topup())
                return
            except ZarinpalError as exc:
                reason = topup.zarinpal_error_text(exc.code)
                await render(event, app, texts.GATEWAY_START_FAILED.format(reason=reason), kb.retry_topup())
                return
            await show_zarinpal_invoice(event, app, invoice, pay_url)
        elif method == PaymentMethod.TG_WALLET:
            try:
                invoice = await topup.start_tg_wallet(app, session, user_id=user.id, amount=amount)
            except topup.GatewayUnavailable:
                await render(event, app, texts.METHOD_UNAVAILABLE, kb.retry_topup())
                return
            except ValueError as exc:
                await render(event, app, texts.GATEWAY_START_FAILED.format(reason=esc(str(exc))), kb.retry_topup())
                return
            await show_tg_wallet_invoice(event, app, invoice)
        else:
            await render(event, app, texts.METHOD_UNAVAILABLE, kb.retry_topup())
    finally:
        await _release(app, user.id)


@router.callback_query(kb.CoinCB.filter())
async def cb_coin(
    call: CallbackQuery, callback_data: kb.CoinCB, app: App, session: AsyncSession, user: User, state: FSMContext
) -> None:
    await state.clear()
    low, high = await topup.limits(app, PaymentMethod.NOWPAYMENTS.value)
    amount, coin = callback_data.amount, callback_data.coin
    if not low <= amount <= high or not await topup.nowpayments_ready(app) or coin not in await topup.coins(app):
        await _alert(call, texts.METHOD_UNAVAILABLE)
        await show_methods(call, app, session, user)
        return
    if not await _guard_new_invoice(call, app, session, user):
        return
    try:
        try:
            invoice = await topup.start_nowpayments(app, session, user_id=user.id, amount=amount, coin=coin)
        except topup.GatewayUnavailable:
            await render(call, app, texts.METHOD_UNAVAILABLE, kb.retry_topup())
            return
        except NowPaymentsError as exc:
            minimum = None
            if exc.min_usd is not None:
                minimum = topup.min_toman(exc.min_usd, int(await app.settings.get(K.USD_RATE) or 0))
            reason = topup.nowpayments_error_text(exc.code, minimum=minimum)
            await render(call, app, texts.GATEWAY_START_FAILED.format(reason=reason), kb.retry_topup())
            if exc.code not in ("AMOUNT_MINIMAL_ERROR", "network"):
                await topup.alert_admins_gateway_error(app, call.bot, "NowPayments", exc.code, exc.message)
            return
        await show_crypto_invoice(call, app, invoice)
    finally:
        await _release(app, user.id)


# =====================================================================================
# Invoice screens
# =====================================================================================


async def _needs_verification(app: App, session: AsyncSession, user: User, amount: int) -> bool:
    """A card top-up of `amount` needs a verified card the user does not have. Fails closed: if the check
    itself breaks (e.g. the database), a large amount is treated as unverified rather than let through."""
    user_id = user.id
    try:
        async with session.begin_nested():  # a failed lookup only rolls back this savepoint
            return await kyc.required(app, amount) and await kyc.approved(session, user_id) is None
    except Exception:
        logger.exception("Card verification check failed for user %s", user_id)
        return amount > 1_000_000


async def show_card_invoice(
    event: Event, app: App, session: AsyncSession, state: FSMContext, invoice: Invoice, *, error: str = ""
) -> None:
    if await kyc.required(app, invoice.amount) and await kyc.approved(session, invoice.user_id) is None:
        from app.handlers.user.kyc import show_required

        user = await session.get(User, invoice.user_id)
        if user is not None:
            await state.clear()
            await show_required(event, app, session, user, invoice.amount)
            return
    card = await topup.invoice_card(app, session, invoice)
    if card is None:
        await state.clear()
        await render(event, app, texts.CARD_UNAVAILABLE, kb.retry_topup())
        return
    await state.set_state(TopupStates.receipt)
    await state.update_data(invoice_id=invoice.id)
    sheba = await get_card_sheba(session, card.id)
    gd = invoice.gateway_data or {}
    purpose_val = str(gd.get("purpose") or "").strip()
    note_val = str(gd.get("user_note") or "").strip()
    text = error + texts.CARD_INVOICE.format(
        code=invoice.code,
        amount=money(invoice.amount),
        purpose_line=texts.DETAIL_PURPOSE.format(value=esc(purpose_val)) if purpose_val else "",
        user_note_line=texts.DETAIL_USER_NOTE.format(value=esc(note_val)) if note_val else "",
        card=card_format(card.card_number),
        holder=esc(card.holder_name),
        bank_line=texts.CARD_BANK_LINE.format(bank=esc(card.bank_name)) if card.bank_name else "",
        sheba_line=texts.CARD_SHEBA_LINE.format(sheba=sheba) if sheba else "",
        deadline=jdatetime_str(invoice.expires_at, app.config.tz),
    )
    verified = await kyc.approved(session, invoice.user_id) if await kyc.threshold(app) is not None else None
    if verified is not None:
        text += kyc_texts.INVOICE_CARD_RULE.format(card=kyc.masked(verified.card_last4))
    await render(event, app, text, kb.card_invoice(invoice, card, sheba=sheba))


async def show_cubepay_invoice(event: Event, app: App, invoice: Invoice, *, note: str = "", back_to_list: bool = False) -> None:
    if invoice.status == InvoiceStatus.PENDING:
        async with app.session_factory() as check:
            user = await check.get(User, invoice.user_id)
            if user is not None and await _needs_verification(app, check, user, invoice.amount):
                from app.handlers.user.kyc import show_required

                await show_required(event, app, check, user, invoice.amount)
                return
    data = invoice.gateway_data or {}
    exact = int(data.get("pay_amount_toman") or invoice.amount)
    show_card = bool(await app.settings.get(K.CUBEPAY_SHOW_CARD)) and bool(data.get("card_number"))
    if show_card:
        card_block = texts.CUBEPAY_CARD_BLOCK.format(
            card=card_format(str(data["card_number"])), holder=esc(data.get("card_holder") or "—"), exact=f"{exact:,}"
        )
    else:
        card_block = texts.CUBEPAY_PAGE_BLOCK.format(exact=f"{exact:,}")
    text = note + texts.CUBEPAY_INVOICE.format(
        code=invoice.code, amount=money(invoice.amount), card_block=card_block,
        deadline=jdatetime_str(invoice.expires_at, app.config.tz),
    )
    await render(event, app, text, kb.cubepay_invoice(invoice, show_card=show_card, back_to_list=back_to_list))


async def show_zarinpal_invoice(
    event: Event, app: App, invoice: Invoice, pay_url: str | None, *, note: str = "", back_to_list: bool = False
) -> None:
    text = note + texts.ZARINPAL_INVOICE.format(
        code=invoice.code, amount=money(invoice.amount), deadline=jdatetime_str(invoice.expires_at, app.config.tz)
    )
    await render(event, app, text, kb.zarinpal_invoice(invoice, pay_url, back_to_list=back_to_list))


def crypto_text(invoice: Invoice, tz_note: str = "") -> str:
    data = invoice.gateway_data or {}
    coin = str(data.get("coin") or data.get("pay_currency") or "")
    network = data.get("network")
    network_name = texts.COIN_NETWORKS.get(coin) or (str(network).upper() if network else coin.upper())
    text = texts.CRYPTO_INVOICE.format(
        code=invoice.code,
        amount=money(invoice.amount),
        usd=esc(data.get("price_usd", "")),
        coin=esc(kb.coin_name(coin)),
        pay_amount=esc(data.get("pay_amount", "")),
        ticker=esc(str(data.get("pay_currency") or coin).upper()),
        address=esc(data.get("pay_address", "")),
        memo_line=texts.CRYPTO_MEMO_LINE.format(memo=esc(data["extra_id"])) if data.get("extra_id") else "",
        network=esc(network_name),
    )
    status = data.get("np_status")
    if status and status != "waiting":
        text += texts.CRYPTO_STATUS_LINE.format(status=texts.NOWPAYMENTS_STATUS.get(status, esc(status)))
    return text + tz_note


async def _watch_tg_wallet_invoice(app: App, bot: Bot, invoice_id: int) -> None:
    """Fast 3-minute auto-watcher (every 10s) so Telegram Wallet payments confirm almost instantly."""
    for _ in range(18):
        await asyncio.sleep(10)
        try:
            async with app.session_factory() as session:
                res = await topup.check_invoice(app, bot, session, invoice_id, notify_user=True)
                if res.outcome in ("paid", "failed", "closed"):
                    return
        except Exception:
            return


async def show_tg_wallet_invoice(event: Event, app: App, invoice: Invoice) -> None:
    data = invoice.gateway_data or {}
    ton = data.get("ton", "0")
    address = str(data.get("address") or "")
    comment = str(data.get("comment") or invoice.gateway_ref or "")
    tk_url = str(data.get("tk_url") or "")
    ton_usd = data.get("ton_usd", "")
    usd_rate = data.get("usd_rate", "")
    ton_usd_str = f"{float(ton_usd):.2f}$" if isinstance(ton_usd, (int, float)) else str(ton_usd or "—")
    usd_rate_str = f"{int(usd_rate):,} ت" if isinstance(usd_rate, (int, float)) else str(usd_rate or "—")
    text = (
        f"💎 <b>پرداخت با ولت تلگرام (Gram)</b>\n\n"
        "<table>"
        f"<tr><th>🧾 شماره فاکتور</th><td><code>{esc(invoice.code)}</code></td></tr>"
        f"<tr><th>💳 مبلغ تومانی</th><td><b>{money(invoice.amount)}</b></td></tr>"
        f"<tr><th>💎 مبلغ دقیق Gram</th><td><code>{ton}</code> <b>Gram</b></td></tr>"
        f"<tr><th>📊 نرخ محاسبه</th><td>۱ Gram ≈ {ton_usd_str} · دلار {usd_rate_str}</td></tr>"
        f"<tr><th>📥 آدرس ولت مقصد</th><td><code>{esc(address)}</code></td></tr>"
        f"<tr><th>📝 کد یادداشت (الزامی)</th><td><code>{esc(comment)}</code></td></tr>"
        "</table>\n\n"
        "📌 می‌توانید از طریق دکمه <b>«📱 ولت تلگرام (@wallet)»</b> یا <b>«💎 Tonkeeper»</b> واریز را انجام دهید (کد یادداشت را حتماً وارد کنید). سیستم تراکنش را خودکار تایید می‌کند."
    )
    bot = event.bot
    if bot is not None:
        asyncio.create_task(_watch_tg_wallet_invoice(app, bot, invoice.id))
    await render(event, app, text, kb.tg_wallet_invoice(invoice, tk_url, address, comment))


async def show_crypto_invoice(event: Event, app: App, invoice: Invoice, *, back_to_list: bool = False) -> None:
    await render(event, app, crypto_text(invoice), kb.crypto_invoice(invoice, back_to_list=back_to_list))


async def show_paid(event: Event, app: App, invoice: Invoice, balance: int | None) -> None:
    ref = (invoice.gateway_data or {}).get("ref_id")
    text = texts.PAYMENT_SUCCESS.format(
        code=invoice.code,
        amount=money(invoice.amount),
        ref_line=texts.PAYMENT_REF_LINE.format(ref=esc(ref)) if ref else "",
        balance=money(balance or 0),
    )
    await render(event, app, text, kb.paid())


# =====================================================================================
# Receipts (card to card)
# =====================================================================================


@router.message(TopupStates.receipt, F.photo | F.document)
async def msg_receipt(
    message: Message, app: App, session: AsyncSession, user: User, state: FSMContext, bot: Bot
) -> None:
    invoice_id = (await state.get_data()).get("invoice_id")
    if message.photo:
        file_id, file_type = message.photo[-1].file_id, "photo"
    else:
        mime = (message.document.mime_type or "").lower() if message.document else ""
        if not (mime.startswith("image/") or mime == "application/pdf"):
            await msg_receipt_wrong(message, app, session, user, state)
            return
        file_id, file_type = message.document.file_id, "document"  # type: ignore[union-attr]
    if invoice_id is None:
        await show_wallet(message, app, session, user, state)
        return
    result, invoice = await topup.submit_receipt(
        session, invoice_id=int(invoice_id), user_id=user.id, file_id=file_id, file_type=file_type
    )
    await state.clear()
    if result == "not_found" or invoice is None:
        await render(message, app, texts.INVOICE_NOT_FOUND, kb.after_receipt())
        return
    if result == "state":
        status = texts.INVOICE_STATUS.get(invoice.status, invoice.status)
        await render(message, app, texts.INVOICE_NOT_OPEN.format(status=status), kb.after_receipt())
        return
    if result == "expired":
        await session.commit()
        await render(message, app, texts.INVOICE_EXPIRED.format(code=invoice.code), kb.retry_topup())
        return
    await session.commit()  # the admins may approve right after the notification arrives
    await render(message, app, texts.RECEIPT_SAVED.format(code=invoice.code, amount=money(invoice.amount)), kb.after_receipt())
    await topup.notify_receipt(app, bot, session, invoice)


@router.message(TopupStates.receipt, NOT_COMMAND)
async def msg_receipt_wrong(message: Message, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    invoice_id = (await state.get_data()).get("invoice_id")
    invoice = await _own_invoice(session, int(invoice_id), user) if invoice_id else None
    if invoice is None or invoice.status != InvoiceStatus.PENDING or invoice.method != PaymentMethod.CARD:
        await show_wallet(message, app, session, user, state)
        return
    await show_card_invoice(message, app, session, state, invoice, error=texts.SEND_RECEIPT_PHOTO)


# =====================================================================================
# Invoices list & actions
# =====================================================================================


@router.callback_query(kb.WalletCB.filter(F.action == "invoices"))
async def cb_invoices(call: CallbackQuery, app: App, session: AsyncSession, user: User, state: FSMContext) -> None:
    await state.clear()
    rows = (
        await session.execute(
            select(Invoice.status, func.count())
            .where(Invoice.user_id == user.id, Invoice.kind == InvoiceKind.TOPUP.value)
            .group_by(Invoice.status)
        )
    ).all()
    counts = {status: count for status, count in rows}
    total = sum(counts.values())
    items = (
        await session.execute(
            select(Invoice)
            .where(Invoice.user_id == user.id, Invoice.kind == InvoiceKind.TOPUP.value)
            .order_by(Invoice.id.desc())
            .limit(INVOICES_SHOWN)
        )
    ).scalars().all()
    if not total:
        await render(call, app, texts.INVOICES_EMPTY, kb.invoices_list([], app.config.tz))
        return
    text = texts.INVOICES.format(
        total=total,
        paid=counts.get(InvoiceStatus.PAID.value, 0),
        pending=counts.get(InvoiceStatus.PENDING.value, 0) + counts.get(InvoiceStatus.REVIEW.value, 0),
        closed=sum(
            counts.get(s.value, 0) for s in (InvoiceStatus.REJECTED, InvoiceStatus.CANCELLED, InvoiceStatus.EXPIRED)
        ),
    )
    await render(call, app, text, kb.invoices_list(items, app.config.tz))


async def show_invoice(event: Event, app: App, session: AsyncSession, invoice: Invoice) -> None:
    tz = app.config.tz
    data = invoice.gateway_data or {}
    if invoice.status == InvoiceStatus.PENDING and invoice.method == PaymentMethod.CARD and topup.is_expired(invoice):
        if await topup.close_invoice(session, invoice.id, InvoiceStatus.EXPIRED):
            await session.commit()
    if invoice.status == InvoiceStatus.PENDING and invoice.method == PaymentMethod.ZARINPAL:
        await show_zarinpal_invoice(event, app, invoice, data.get("pay_url"), back_to_list=True)
    elif invoice.method == PaymentMethod.TG_WALLET:
        await show_tg_wallet_invoice(event, app, invoice)
        return
    if invoice.status == InvoiceStatus.PENDING and invoice.method == PaymentMethod.CUBEPAY:
        await show_cubepay_invoice(event, app, invoice, back_to_list=True)
        return
    if invoice.status == InvoiceStatus.PENDING and invoice.method == PaymentMethod.NOWPAYMENTS:
        await show_crypto_invoice(event, app, invoice, back_to_list=True)
        return
    extra = ""
    if invoice.paid_at:
        extra += texts.DETAIL_PAID_AT.format(value=jdatetime_str(invoice.paid_at, tz))
    if invoice.status == InvoiceStatus.PENDING and invoice.expires_at:
        extra += texts.DETAIL_EXPIRES_AT.format(value=jdatetime_str(invoice.expires_at, tz))
    if data.get("purpose"):
        extra += "\n" + texts.DETAIL_PURPOSE.format(value=esc(str(data["purpose"]))).rstrip("\n")
    if data.get("user_note"):
        extra += "\n" + texts.DETAIL_USER_NOTE.format(value=esc(str(data["user_note"]))).rstrip("\n")
    if data.get("ref_id"):
        extra += texts.DETAIL_REF.format(value=esc(data["ref_id"]))
    if invoice.method == PaymentMethod.NOWPAYMENTS and data.get("coin"):
        extra += texts.DETAIL_COIN.format(value=esc(kb.coin_name(str(data["coin"]))))
    if invoice.admin_note and invoice.status == InvoiceStatus.REJECTED:
        extra += texts.DETAIL_NOTE.format(value=esc(invoice.admin_note))
    text = texts.INVOICE_DETAILS.format(
        code=invoice.code,
        amount=money(invoice.amount),
        method=texts.METHOD_NAMES.get(invoice.method, invoice.method),
        status=texts.INVOICE_STATUS.get(invoice.status, invoice.status),
        created=jdatetime_str(invoice.created_at, tz),
        extra=extra,
    )
    late = invoice.status == InvoiceStatus.EXPIRED and topup.late_payment_allowed(invoice)
    if late:
        text += texts.LATE_PAYMENT_HINT
    await render(event, app, text, kb.invoice_details(invoice, late=late))


@router.callback_query(kb.InvoiceCB.filter())
async def cb_invoice(
    call: CallbackQuery,
    callback_data: kb.InvoiceCB,
    app: App,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
) -> None:
    invoice = await _own_invoice(session, callback_data.id, user)
    if invoice is None:
        await _alert(call, texts.INVOICE_NOT_FOUND)
        return
    action = callback_data.action
    if action == "view":
        await state.clear()
        await show_invoice(call, app, session, invoice)
    elif action == "keep":
        await state.clear()
        await _alert(call, texts.INVOICE_KEPT)
        await show_wallet(call, app, session, user, state)
    elif action == "receipt":
        await _continue_card(call, app, session, state, invoice)
    elif action == "close":
        await _close(call, app, session, user, state, bot, invoice)
    elif action == "check":
        await _check(call, app, session, state, bot, invoice)
    else:
        await _alert(call, common.EXPIRED_BUTTON)


async def _continue_card(
    call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, invoice: Invoice
) -> None:
    late_ok = topup.late_payment_allowed(invoice)
    if invoice.method != PaymentMethod.CARD or (invoice.status != InvoiceStatus.PENDING and not late_ok):
        await state.clear()
        await _alert(call, texts.INVOICE_NOT_OPEN.format(status=texts.INVOICE_STATUS.get(invoice.status, invoice.status)))
        await show_invoice(call, app, session, invoice)
        return
    if topup.is_expired(invoice) and not late_ok:
        await state.clear()
        await topup.close_invoice(session, invoice.id, InvoiceStatus.EXPIRED)
        await render(call, app, texts.INVOICE_EXPIRED.format(code=invoice.code), kb.retry_topup())
        return
    await show_card_invoice(call, app, session, state, invoice)


async def _close(
    call: CallbackQuery, app: App, session: AsyncSession, user: User, state: FSMContext, bot: Bot, invoice: Invoice
) -> None:
    await state.clear()
    if invoice.status != InvoiceStatus.PENDING:
        await _alert(call, texts.INVOICE_NOT_OPEN.format(status=texts.INVOICE_STATUS.get(invoice.status, invoice.status)))
        await show_invoice(call, app, session, invoice)
        return
    if invoice.method in kb.GATEWAY_METHODS and invoice.gateway_ref:
        # The user may have paid and then pressed "close": verify once before closing.
        result = await topup.check_invoice(app, bot, session, invoice.id)
        if result.outcome == "paid":
            await show_paid(call, app, result.invoice, result.balance)
            return
    if await topup.close_invoice(session, invoice.id, InvoiceStatus.CANCELLED):
        await session.commit()
        await _alert(call, texts.INVOICE_CLOSED.format(code=invoice.code))
    else:
        await session.refresh(invoice)
        await _alert(call, texts.INVOICE_NOT_OPEN.format(status=texts.INVOICE_STATUS.get(invoice.status, invoice.status)))
    await session.refresh(user)
    await show_wallet(call, app, session, user, state)


async def _check(
    call: CallbackQuery, app: App, session: AsyncSession, state: FSMContext, bot: Bot, invoice: Invoice
) -> None:
    await state.clear()
    if invoice.method not in kb.GATEWAY_METHODS:
        await show_invoice(call, app, session, invoice)
        return
    result = await topup.check_invoice(app, bot, session, invoice.id, reopen=topup.late_payment_allowed(invoice))
    await _show_check_result(call, app, session, result)


async def _show_check_result(event: Event, app: App, session: AsyncSession, result: topup.CheckResult) -> None:
    invoice = result.invoice
    if result.outcome == "paid":
        await show_paid(event, app, invoice, result.balance)
    elif result.outcome == "partial":
        data = invoice.gateway_data or {}
        text = texts.PAYMENT_PARTIAL.format(
            code=invoice.code,
            paid=esc(data.get("actually_paid") or "0"),
            expected=esc(data.get("pay_amount") or "—"),
            ticker=esc(str(data.get("pay_currency") or data.get("coin") or "").upper()),
        )
        await render(event, app, text, kb.back_to_invoices())
    elif result.outcome == "failed":
        await render(event, app, texts.PAYMENT_FAILED.format(code=invoice.code), kb.retry_topup())
    elif result.outcome == "closed":
        status = texts.INVOICE_STATUS.get(invoice.status, invoice.status)
        if isinstance(event, CallbackQuery):
            await _alert(event, texts.INVOICE_NOT_OPEN.format(status=status))
            await show_invoice(event, app, session, invoice)
        else:
            await show_invoice(event, app, session, invoice)
    else:
        message = {
            "waiting": texts.PAYMENT_WAITING,
            "progress": texts.PAYMENT_PROGRESS,
        }.get(result.outcome, result.error or texts.GATEWAY_ERROR)
        if isinstance(event, CallbackQuery):
            await _alert(event, message)
            if invoice.method == PaymentMethod.NOWPAYMENTS:
                await session.refresh(invoice)
                await show_crypto_invoice(event, app, invoice, back_to_list=True)
        else:
            await _show_pending_after_return(event, app, invoice, message)


async def _show_pending_after_return(event: Event, app: App, invoice: Invoice, message: str) -> None:
    data = invoice.gateway_data or {}
    if invoice.status == InvoiceStatus.PENDING and invoice.method == PaymentMethod.ZARINPAL:
        note = texts.PAYMENT_NOT_DONE.format(code=invoice.code) if message == texts.PAYMENT_WAITING else message
        await render(event, app, note, kb.zarinpal_invoice(invoice, data.get("pay_url"), back_to_list=True))
    elif invoice.status == InvoiceStatus.PENDING and invoice.method == PaymentMethod.CUBEPAY:
        await show_cubepay_invoice(event, app, invoice, note=message + "\n\n", back_to_list=True)
    elif invoice.status == InvoiceStatus.PENDING and invoice.method == PaymentMethod.NOWPAYMENTS:
        await render(event, app, f"{message}\n\n{crypto_text(invoice)}", kb.crypto_invoice(invoice, back_to_list=True))
    else:
        await render(event, app, texts.PAYMENT_NOT_DONE.format(code=invoice.code), kb.retry_topup())


# =====================================================================================
# Payment gateway return: /start pay_<TXN>
# =====================================================================================


@router.message(CommandStart(deep_link=True, magic=F.args.startswith("pay_")))
async def deep_link_pay(
    message: Message,
    command: CommandObject,
    app: App,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
) -> None:
    await state.clear()
    code = normalize_txn((command.args or "").removeprefix("pay_"))
    invoice = await wallet_service.find_invoice(session, code) if code else None
    if (
        invoice is None
        or invoice.user_id != user.id
        or invoice.kind != InvoiceKind.TOPUP
        or invoice.method not in kb.GATEWAY_METHODS
    ):
        await render(message, app, texts.INVOICE_NOT_FOUND, kb.after_receipt())
        return
    result = await topup.check_invoice(app, bot, session, invoice.id, reopen=True)
    if result.outcome == "closed" and invoice.status != InvoiceStatus.PAID:
        await render(message, app, texts.PAYMENT_NOT_DONE.format(code=invoice.code), kb.retry_topup())
        return
    await _show_check_result(message, app, session, result)


__all__ = ["router", "show_wallet"]
