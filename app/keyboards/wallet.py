"""Wallet / payments / referral / discount keyboards and callback data (feature A).

Prefixes: w, wm, wa, wc, wi (user) and aw, awn, awi, awf, awd, awr (admin). Every packed value stays
far below Telegram's 64-byte limit.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod
from app.db.models import DiscountCode, Invoice, PaymentCard, WalletTransaction
from app.keyboards.common import AdminCB, AdminListCB, MenuCB
from app.texts import common
from app.texts import kyc as kyc_texts
from app.texts import wallet as texts
from app.ui.buttons import Kb, blue, green, red
from app.utils.jalali import to_jalali
from app.utils.text import card_format, fit, money

# =====================================================================================
# User callback data
# =====================================================================================


class WalletCB(CallbackData, prefix="w"):
    """action: topup | invoices"""

    action: str


class TopupMethodCB(CallbackData, prefix="wm"):
    """A payment method was chosen; `amount` > 0 when the amount is already known (TopupCB shortcut)."""

    method: str
    amount: int = 0


class TopupAmountCB(CallbackData, prefix="wa"):
    """An amount was chosen for `method`; amount 0 = type a custom amount."""

    method: str
    amount: int = 0


class CoinCB(CallbackData, prefix="wc"):
    """NowPayments: pay `amount` Toman with `coin`."""

    amount: int
    coin: str


class InvoiceCB(CallbackData, prefix="wi"):
    """A user's own top-up invoice. action: view | receipt | keep | close | check"""

    id: int
    action: str = "view"


# =====================================================================================
# Admin callback data
# =====================================================================================


class PayAdminCB(CallbackData, prefix="aw"):
    """Payments admin screens/actions. `id` is a card id, a preset amount or a page number."""

    action: str
    id: int = 0


class CoinAdminCB(CallbackData, prefix="awn"):
    action: str  # del
    coin: str


class ReceiptCB(CallbackData, prefix="awi"):
    """Review of an invoice. action: view | approve | reject | noreason | rcancel | file.
    src: n = admin notification message, r = receipts list, s = search result."""

    id: int
    action: str = "view"
    src: str = "r"


class FormCB(CallbackData, prefix="awf"):
    """Buttons inside admin FSM forms (skip, choices, confirm, cancel)."""

    action: str
    value: str = ""


class DiscountAdminCB(CallbackData, prefix="awd"):
    """action: list | view | toggle | del | del_ok | new. `id` = code id (or page for list)."""

    action: str
    id: int = 0


class ReferralAdminCB(CallbackData, prefix="awr"):
    """action: toggle | percent"""

    action: str


# =====================================================================================
# Helpers
# =====================================================================================

GATEWAY_METHODS = (PaymentMethod.ZARINPAL.value, PaymentMethod.NOWPAYMENTS.value, PaymentMethod.CUBEPAY.value)
METHOD_BUTTONS = {
    PaymentMethod.CARD.value: texts.BTN_METHOD_CARD,
    PaymentMethod.CUBEPAY.value: texts.BTN_METHOD_CUBEPAY,
    PaymentMethod.ZARINPAL.value: texts.BTN_METHOD_ZARINPAL,
    PaymentMethod.NOWPAYMENTS.value: texts.BTN_METHOD_CRYPTO,
    PaymentMethod.TG_WALLET.value: texts.BTN_METHOD_TG_WALLET,
}


def coin_name(coin: str) -> str:
    return texts.COIN_NAMES.get(coin, coin.upper())


def short_money(amount: int) -> str:
    return money(amount)


def invoice_label(invoice: Invoice, tz: ZoneInfo) -> str:
    status = texts.INVOICE_LABEL_STATUS.get(invoice.status, invoice.status)
    when = to_jalali(invoice.created_at, tz).strftime("%Y/%m/%d %H:%M")
    icon = {"paid": "✅", "pending": "⏳", "review": "⏳"}.get(invoice.status, "❌")
    return fit(f"{status} - {when} {icon}", 32)


def invoice_button(invoice: Invoice, tz: ZoneInfo) -> InlineKeyboardButton:
    label = invoice_label(invoice, tz)
    cb = InvoiceCB(id=invoice.id)
    if invoice.status == InvoiceStatus.PAID:
        return green(label, cb)
    if invoice.status in (InvoiceStatus.PENDING, InvoiceStatus.REVIEW):
        return blue(label, cb)
    return red(label, cb)


# =====================================================================================
# User keyboards
# =====================================================================================


def wallet_home() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_TOPUP, WalletCB(action="topup")))
        .row(blue(texts.BTN_INVOICES, WalletCB(action="invoices")))
        .row(red(common.BTN_BACK, MenuCB(action="home")))
        .markup()
    )


def methods(available: Sequence[str], amount: int = 0) -> InlineKeyboardMarkup:
    kb = Kb()
    for method in available:
        kb.row(green(METHOD_BUTTONS[method], TopupMethodCB(method=method, amount=amount)))
    kb.row(red(texts.BTN_BACK_TO_WALLET, MenuCB(action="wallet")))
    return kb.markup()


def no_methods() -> InlineKeyboardMarkup:
    return Kb().row(red(texts.BTN_BACK_TO_WALLET, MenuCB(action="wallet"))).markup()


def amounts(method: str, presets: Sequence[int]) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.rows([green(money(p), TopupAmountCB(method=method, amount=p)) for p in presets], width=2)
    kb.row(blue(texts.BTN_CUSTOM_AMOUNT, TopupAmountCB(method=method, amount=0)))
    kb.row(red(common.BTN_BACK, WalletCB(action="topup")))
    return kb.markup()


def custom_amount(method: str) -> InlineKeyboardMarkup:
    return Kb().row(red(common.BTN_CANCEL, TopupMethodCB(method=method))).markup()


TOPUP_PURPOSES: list[tuple[str, str]] = [
    ("vpn", "🛡 قندشکن / VPN"),
    ("virtual", "✨ محصولات مجازی"),
    ("media", "🎬 مولتی‌مدیا"),
    ("downloader", "📥 دانلودر"),
    ("karapay", "🛍 کارا پی / فروشگاه"),
    ("stay", "🏡 اقامتگاه‌ها"),
    ("ads", "📢 آگهی‌ها"),
    ("custom", "🎨 سفارش شخصی"),
    ("other", "📦 سایر موارد"),
]
TOPUP_PURPOSE_MAP: dict[str, str] = {k: v for k, v in TOPUP_PURPOSES}


class TopupPurposeCB(CallbackData, prefix="tpurp"):
    method: str
    amount: int
    purpose: str


def topup_purposes(method: str, amount: int) -> InlineKeyboardMarkup:
    kb = Kb()
    for i in range(0, len(TOPUP_PURPOSES), 2):
        row_items = [blue(lbl, TopupPurposeCB(method=method, amount=amount, purpose=key)) for key, lbl in TOPUP_PURPOSES[i:i+2]]
        kb.row(*row_items)
    kb.row(red(texts.BTN_BACK_TO_WALLET, MenuCB(action="wallet")))
    return kb.markup()


def topup_note(method: str, amount: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_SKIP_NOTE, TopupPurposeCB(method=method, amount=amount, purpose="__skip__")))
        .row(red(texts.BTN_BACK_TO_WALLET, MenuCB(action="wallet")))
        .markup()
    )


def card_invoice(invoice: Invoice, card: PaymentCard, *, sheba: str = "") -> InlineKeyboardMarkup:
    kb = Kb().row(blue(texts.BTN_COPY_CARD, copy_text=card_format(card.card_number).replace("-", "")))
    if sheba:
        kb.row(blue(texts.BTN_COPY_SHEBA, copy_text=sheba))
    return (
        kb
        .row(blue(texts.BTN_KEEP_PENDING, InvoiceCB(id=invoice.id, action="keep")))
        .row(red(texts.BTN_CLOSE_INVOICE, InvoiceCB(id=invoice.id, action="close")))
        .markup()
    )


def after_receipt() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_INVOICES, WalletCB(action="invoices")))
        .row(red(texts.BTN_BACK_TO_WALLET, MenuCB(action="wallet")))
        .markup()
    )


def cubepay_invoice(invoice: Invoice, *, show_card: bool, back_to_list: bool = False) -> InlineKeyboardMarkup:
    data = invoice.gateway_data or {}
    kb = Kb()
    if show_card and data.get("card_number"):
        kb.row(
            blue(texts.BTN_COPY_CARD, copy_text=str(data["card_number"])),
            blue(texts.BTN_COPY_EXACT_AMOUNT, copy_text=str(data.get("pay_amount_toman") or invoice.amount)),
        )
    if data.get("pay_url"):
        kb.row(green(texts.BTN_PAY_PAGE, url=str(data["pay_url"])))
    kb.row(blue(texts.BTN_CHECK_PAYMENT, InvoiceCB(id=invoice.id, action="check")))
    kb.row(red(texts.BTN_CLOSE_INVOICE, InvoiceCB(id=invoice.id, action="close")))
    if back_to_list:
        kb.row(red(texts.BTN_BACK_TO_INVOICES, WalletCB(action="invoices")))
    return kb.markup()


def zarinpal_invoice(invoice: Invoice, pay_url: str | None, *, back_to_list: bool = False) -> InlineKeyboardMarkup:
    kb = Kb()
    if pay_url:
        kb.row(green(texts.BTN_PAY_ONLINE, url=pay_url))
    kb.row(blue(texts.BTN_CHECK_PAYMENT, InvoiceCB(id=invoice.id, action="check")))
    kb.row(red(texts.BTN_CLOSE_INVOICE, InvoiceCB(id=invoice.id, action="close")))
    if back_to_list:
        kb.row(red(texts.BTN_BACK_TO_INVOICES, WalletCB(action="invoices")))
    return kb.markup()


def coins(amount: int, coin_list: Sequence[str]) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.rows([blue(f"{coin_name(c)} 🪙", CoinCB(amount=amount, coin=c)) for c in coin_list], width=2)
    kb.row(red(common.BTN_BACK, WalletCB(action="topup")))
    return kb.markup()


def crypto_invoice(invoice: Invoice, *, back_to_list: bool = False) -> InlineKeyboardMarkup:
    data = invoice.gateway_data or {}
    kb = Kb()
    if data.get("pay_address"):
        kb.row(blue(texts.BTN_COPY_ADDRESS, copy_text=str(data["pay_address"])))
    if data.get("pay_amount"):
        kb.row(blue(texts.BTN_COPY_PAY_AMOUNT, copy_text=str(data["pay_amount"])))
    if data.get("extra_id"):
        kb.row(blue(texts.BTN_COPY_MEMO, copy_text=str(data["extra_id"])))
    kb.row(blue(texts.BTN_CHECK_PAYMENT, InvoiceCB(id=invoice.id, action="check")))
    kb.row(red(texts.BTN_CLOSE_INVOICE, InvoiceCB(id=invoice.id, action="close")))
    if back_to_list:
        kb.row(red(texts.BTN_BACK_TO_INVOICES, WalletCB(action="invoices")))
    return kb.markup()


def paid() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_OPEN_WALLET, MenuCB(action="wallet")))
        .row(red(common.BTN_HOME, MenuCB(action="home")))
        .markup()
    )


def retry_topup() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_NEW_TOPUP, WalletCB(action="topup")))
        .row(red(texts.BTN_BACK_TO_WALLET, MenuCB(action="wallet")))
        .markup()
    )


def invoices_list(items: Sequence[Invoice], tz: ZoneInfo) -> InlineKeyboardMarkup:
    kb = Kb()
    for invoice in items:
        kb.row(invoice_button(invoice, tz))
    if not items:
        kb.row(green(texts.BTN_TOPUP, WalletCB(action="topup")))
    kb.row(red(texts.BTN_BACK_TO_WALLET, MenuCB(action="wallet")))
    return kb.markup()


def invoice_details(invoice: Invoice, pay_url: str | None = None, *, late: bool = False) -> InlineKeyboardMarkup:
    """`late`: an expired invoice that may still have been paid (receipt / payment check still possible)."""
    kb = Kb()
    if invoice.status == InvoiceStatus.EXPIRED and late:
        if invoice.method == PaymentMethod.CARD:
            kb.row(green(texts.BTN_SEND_RECEIPT, InvoiceCB(id=invoice.id, action="receipt")))
        elif invoice.method in GATEWAY_METHODS:
            kb.row(blue(texts.BTN_CHECK_PAYMENT, InvoiceCB(id=invoice.id, action="check")))
    if invoice.status == InvoiceStatus.PENDING:
        if invoice.method == PaymentMethod.CARD:
            kb.row(green(texts.BTN_SEND_RECEIPT, InvoiceCB(id=invoice.id, action="receipt")))
        elif invoice.method in GATEWAY_METHODS:
            if pay_url:
                kb.row(green(texts.BTN_PAY_ONLINE, url=pay_url))
            kb.row(blue(texts.BTN_CHECK_PAYMENT, InvoiceCB(id=invoice.id, action="check")))
        kb.row(red(texts.BTN_CLOSE_INVOICE, InvoiceCB(id=invoice.id, action="close")))
    kb.row(red(texts.BTN_BACK_TO_INVOICES, WalletCB(action="invoices")))
    return kb.markup()


def back_to_invoices() -> InlineKeyboardMarkup:
    return Kb().row(red(texts.BTN_BACK_TO_INVOICES, WalletCB(action="invoices"))).markup()


def referral(link: str, share_text: str) -> InlineKeyboardMarkup:
    share_url = f"https://t.me/share/url?url={quote(link, safe='')}&text={quote(share_text, safe='')}"
    return (
        Kb()
        .row(blue(texts.BTN_COPY_REF_LINK, copy_text=link))
        .row(green(texts.BTN_SHARE_REF_LINK, url=share_url))
        .row(red(common.BTN_BACK, MenuCB(action="home")))
        .markup()
    )


# =====================================================================================
# Admin keyboards
# =====================================================================================


def toggle(on: bool, enable_label: str, disable_label: str, callback: CallbackData) -> InlineKeyboardButton:
    """Green "turn on" when off, red "turn off" when on."""
    return red(disable_label, callback) if on else green(enable_label, callback)


def tg_wallet_invoice(invoice: Invoice, tk_url: str, address: str, comment: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(
            green("📱 ولت تلگرام (@wallet)", url="https://t.me/wallet"),
            green("💎 Tonkeeper", url=tk_url),
        )
        .row(blue("📋 کپی آدرس ولت", copy_text=address), blue("📋 کپی کد یادداشت", copy_text=comment))
        .row(green("🔍 بررسی و تایید پرداخت", InvoiceCB(id=invoice.id, action="check")))
        .row(red(texts.BTN_CLOSE_INVOICE, InvoiceCB(id=invoice.id, action="close")))
        .markup()
    )


def payments_home() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_ADM_CARDS, PayAdminCB(action="cards")), blue(texts.BTN_ADM_CARD_METHOD, PayAdminCB(action="cardm")))
        .row(blue(texts.BTN_ADM_LIMITS, PayAdminCB(action="limits")), blue(texts.BTN_ADM_PRESETS, PayAdminCB(action="presets")))
        .row(blue(texts.BTN_ADM_CUBEPAY, PayAdminCB(action="cp")), blue("💎 ولت تلگرام (Gram)", PayAdminCB(action="tgw")))
        .row(blue(texts.BTN_ADM_ZARINPAL, PayAdminCB(action="zp")), blue(texts.BTN_ADM_NOWPAYMENTS, PayAdminCB(action="np")))
        .row(blue(texts.BTN_ADM_RECEIPTS, PayAdminCB(action="receipts")), blue(texts.BTN_ADM_GATEWAY_PENDING, PayAdminCB(action="gpend")))
        .row(blue(kyc_texts.BTN_ADM_KYC, AdminCB(section="kyc")))
        .row(blue(texts.BTN_ADM_ALL_INVOICES, AdminListCB(what="invoices")), blue(texts.BTN_ADM_LEDGER, AdminListCB(what="tx")))
        .row(blue(texts.BTN_ADM_SEARCH, PayAdminCB(action="search")))
        .row(red(common.BTN_BACK, AdminCB(section="home")))
        .markup()
    )


def back_to_payments() -> InlineKeyboardMarkup:
    return Kb().row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments"))).markup()


def form_cancel(target: str) -> InlineKeyboardMarkup:
    return Kb().row(red(common.BTN_CANCEL, FormCB(action="cancel", value=target))).markup()


def card_label(card: PaymentCard) -> str:
    number = card_format(card.card_number)
    masked = f"{number[:4]}…{number[-4:]}"
    icon = "✅" if card.is_active else "⏸"
    return fit(f"{masked} - {card.holder_name}", 30) + f" {icon}"


def cards_list(cards: Sequence[PaymentCard]) -> InlineKeyboardMarkup:
    kb = Kb()
    for card in cards:
        kb.row(blue(card_label(card), PayAdminCB(action="card", id=card.id)))
    kb.row(green(texts.BTN_ADD_CARD, PayAdminCB(action="card_add")))
    kb.row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments")))
    return kb.markup()


def card_details(card: PaymentCard) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(toggle(card.is_active, texts.BTN_CARD_ENABLE, texts.BTN_CARD_DISABLE, PayAdminCB(action="card_tg", id=card.id)))
        .row(blue(texts.BTN_CARD_EDIT_HOLDER, PayAdminCB(action="card_holder", id=card.id)))
        .row(blue(texts.BTN_CARD_EDIT_SHEBA, PayAdminCB(action="card_shb", id=card.id)))
        .row(red(texts.BTN_CARD_DELETE, PayAdminCB(action="card_del", id=card.id)))
        .row(red(texts.BTN_ADM_BACK_CARDS, PayAdminCB(action="cards")))
        .markup()
    )


def card_delete_confirm(card: PaymentCard) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_YES_DELETE, PayAdminCB(action="card_del_ok", id=card.id)))
        .row(red(common.BTN_CANCEL, PayAdminCB(action="card", id=card.id)))
        .markup()
    )


def luhn_confirm() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_LUHN_CONTINUE, FormCB(action="luhn_ok")))
        .row(red(common.BTN_CANCEL, FormCB(action="cancel", value="cards")))
        .markup()
    )


def bank_step(detected: str | None) -> InlineKeyboardMarkup:
    kb = Kb()
    if detected:
        kb.row(green(f"{detected} ✅", FormCB(action="bank_auto")))
    kb.row(blue(common.BTN_SKIP, FormCB(action="bank_skip")))
    kb.row(red(common.BTN_CANCEL, FormCB(action="cancel", value="cards")))
    return kb.markup()


def card_confirm() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_SAVE_CARD, FormCB(action="card_save")))
        .row(red(common.BTN_CANCEL, FormCB(action="cancel", value="cards")))
        .markup()
    )


def card_method(enabled: bool) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(toggle(enabled, texts.BTN_CARD_METHOD_ENABLE, texts.BTN_CARD_METHOD_DISABLE, PayAdminCB(action="cardm_tg")))
        .row(blue(texts.BTN_SET_TTL, PayAdminCB(action="ttl")))
        .row(blue(texts.BTN_ADM_CARDS, PayAdminCB(action="cards")))
        .row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments")))
        .markup()
    )


def limits_confirm() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_SAVE, FormCB(action="limits_save")))
        .row(red(common.BTN_CANCEL, FormCB(action="cancel", value="payments")))
        .markup()
    )


def presets(items: Sequence[int]) -> InlineKeyboardMarkup:
    kb = Kb()
    for amount in items:
        kb.row(red(texts.PRESET_DELETE_LABEL.format(amount=money(amount)), PayAdminCB(action="preset_del", id=amount)))
    kb.row(green(texts.BTN_ADD_PRESET, PayAdminCB(action="preset_add")))
    kb.row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments")))
    return kb.markup()


def cubepay(enabled: bool, show_card: bool) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(toggle(enabled, texts.BTN_CP_ENABLE, texts.BTN_CP_DISABLE, PayAdminCB(action="cp_tg")))
        .row(blue(texts.BTN_CP_TOKEN, PayAdminCB(action="cp_token")))
        .row(blue(texts.BTN_CP_SHOW_CARD_ON if show_card else texts.BTN_CP_SHOW_CARD_OFF, PayAdminCB(action="cp_card")))
        .row(green(texts.BTN_CP_GUIDE, PayAdminCB(action="cp_guide", id=1)))
        .row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments")))
        .markup()
    )


CUBEPAY_BOT_URL = "https://t.me/cubepy_bot"
CUBEPAY_APK_URL = "https://github.com/cubepy/cubepay-doc/releases/download/android-latest/CubePay.apk"
CUBEPAY_DOCS_URL = "https://github.com/cubepy/cubepay-doc"


def cubepay_guide(page: int) -> InlineKeyboardMarkup:
    kb = Kb()
    if page == 1:
        kb.row(blue(texts.BTN_CP_OPEN_BOT, url=CUBEPAY_BOT_URL))
        kb.row(green(texts.BTN_CP_GUIDE_NEXT, PayAdminCB(action="cp_guide", id=2)))
    elif page == 2:
        kb.row(blue(texts.BTN_CP_DOWNLOAD_APK, url=CUBEPAY_APK_URL), blue(texts.BTN_CP_DOCS, url=CUBEPAY_DOCS_URL))
        kb.row(
            blue(texts.BTN_CP_GUIDE_PREV, PayAdminCB(action="cp_guide", id=1)),
            blue(texts.BTN_CP_GUIDE_TROUBLE, PayAdminCB(action="cp_guide", id=3)),
        )
    else:
        kb.row(blue(texts.BTN_CP_GUIDE_PREV, PayAdminCB(action="cp_guide", id=2)))
    return kb.row(red(texts.BTN_CP_BACK, PayAdminCB(action="cp"))).markup()


def zarinpal(enabled: bool, sandbox: bool) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(toggle(enabled, texts.BTN_ZP_ENABLE, texts.BTN_ZP_DISABLE, PayAdminCB(action="zp_tg")))
        .row(blue(texts.BTN_ZP_MERCHANT, PayAdminCB(action="zp_merchant")))
        .row(blue(texts.BTN_ZP_SANDBOX_OFF if sandbox else texts.BTN_ZP_SANDBOX_ON, PayAdminCB(action="zp_sandbox")))
        .row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments")))
        .markup()
    )


def nowpayments(enabled: bool) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(toggle(enabled, texts.BTN_NP_ENABLE, texts.BTN_NP_DISABLE, PayAdminCB(action="np_tg")))
        .row(blue(texts.BTN_NP_KEY, PayAdminCB(action="np_key")), blue(texts.BTN_NP_RATE, PayAdminCB(action="np_rate")))
        .row(blue(texts.BTN_NP_COINS, PayAdminCB(action="coins")), blue(texts.BTN_NP_LIMITS, PayAdminCB(action="np_limits")))
        .row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments")))
        .markup()
    )


def coins_admin(items: Sequence[str]) -> InlineKeyboardMarkup:
    kb = Kb()
    for coin in items:
        kb.row(red(texts.COIN_DELETE_LABEL.format(name=coin_name(coin)), CoinAdminCB(action="del", coin=coin)))
    kb.row(green(texts.BTN_ADD_COIN, PayAdminCB(action="coin_add")))
    kb.row(red(texts.BTN_ADM_BACK_NOWPAYMENTS, PayAdminCB(action="np")))
    return kb.markup()


def receipt_label(invoice: Invoice, name: str) -> str:
    return fit(f"{money(invoice.amount)} - {name}", 30) + " 🧾"


def receipts_list(items: Sequence[tuple[Invoice, str]], page: int, has_more: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    for invoice, name in items:
        kb.row(blue(receipt_label(invoice, name), ReceiptCB(id=invoice.id, action="view", src="r")))
    kb.row(
        blue(common.BTN_PREV, PayAdminCB(action="receipts", id=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, PayAdminCB(action="receipts", id=page + 1)) if has_more else None,
    )
    kb.row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments")))
    return kb.markup()


def gateway_pending_list(items: Sequence[tuple[Invoice, str]], page: int, has_more: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    for invoice, name in items:
        kb.row(blue(receipt_label(invoice, name), ReceiptCB(id=invoice.id, action="view", src="g")))
    kb.row(
        blue(common.BTN_PREV, PayAdminCB(action="gpend", id=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, PayAdminCB(action="gpend", id=page + 1)) if has_more else None,
    )
    kb.row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments")))
    return kb.markup()


def review_buttons(invoice_id: int, src: str) -> list[InlineKeyboardButton]:
    return [
        green(texts.BTN_APPROVE, ReceiptCB(id=invoice_id, action="approve", src=src)),
        red(texts.BTN_REJECT, ReceiptCB(id=invoice_id, action="reject", src=src)),
    ]


def receipt_notification(invoice_id: int) -> InlineKeyboardMarkup:
    return Kb().row(*review_buttons(invoice_id, "n")).markup()


def reject_reason(invoice_id: int, src: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_NO_REASON, ReceiptCB(id=invoice_id, action="noreason", src=src)))
        .row(red(common.BTN_CANCEL, ReceiptCB(id=invoice_id, action="rcancel", src=src)))
        .markup()
    )


def admin_invoice(
    invoice: Invoice, src: str, *, has_document: bool = False, photo_button: bool = False
) -> InlineKeyboardMarkup:
    """Full invoice card. src: r = receipts list, s = search result, l… = data browser (BrowseCtx)."""
    kb = Kb()
    manual = invoice.kind == InvoiceKind.TOPUP and (
        invoice.status == InvoiceStatus.REVIEW.value
        or (invoice.status == InvoiceStatus.PENDING.value and invoice.method in GATEWAY_METHODS)
    )
    if manual:
        kb.row(*review_buttons(invoice.id, src))
    if photo_button:
        kb.row(blue(texts.BTN_ADM_RECEIPT_PHOTO, ReceiptCB(id=invoice.id, action="photo", src=src)))
    if has_document:
        kb.row(blue(texts.BTN_RECEIPT_FILE, ReceiptCB(id=invoice.id, action="file", src=src)))
    kb.row(
        blue(texts.BTN_ADM_USER_CARD, AdminListCB(what="user", id=invoice.user_id)),
        blue(texts.BTN_ADM_ORDER_CARD, AdminListCB(what="order", id=invoice.service_id)) if invoice.service_id else None,
    )
    ctx = BrowseCtx.from_src(src)
    if ctx is not None:
        kb.row(red(texts.BTN_ADM_BACK_LIST, ctx.back()))
    elif src == "s":
        kb.row(blue(texts.BTN_ADM_SEARCH_AGAIN, PayAdminCB(action="search")))
        kb.row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments")))
    elif src == "g":
        kb.row(red(texts.BTN_ADM_BACK_PAYMENTS, PayAdminCB(action="gpend")))
    else:
        kb.row(red(texts.BTN_ADM_BACK_RECEIPTS, PayAdminCB(action="receipts")))
    return kb.markup()


# ---- admin data browser (AdminListCB what=invoices / invoice / tx) ----

STATUS_VALUES = frozenset(s.value for s in InvoiceStatus)
KIND_VALUES = frozenset(k.value for k in InvoiceKind)
DIRECTIONS = frozenset({"in", "out"})
STATUS_FILTERS = (
    ("", texts.BTN_FS_ALL),
    (InvoiceStatus.PAID.value, texts.BTN_FS_PAID),
    (InvoiceStatus.PENDING.value, texts.BTN_FS_PENDING),
    (InvoiceStatus.REVIEW.value, texts.BTN_FS_REVIEW),
    (InvoiceStatus.REJECTED.value, texts.BTN_FS_REJECTED),
    (InvoiceStatus.EXPIRED.value, texts.BTN_FS_EXPIRED),
    (InvoiceStatus.CANCELLED.value, texts.BTN_FS_CANCELLED),
)
KIND_FILTERS = (
    ("", texts.BTN_FK_ALL),
    (InvoiceKind.TOPUP.value, texts.BTN_FK_TOPUP),
    (InvoiceKind.PURCHASE.value, texts.BTN_FK_PURCHASE),
    (InvoiceKind.RENEWAL.value, texts.BTN_FK_RENEWAL),
    (InvoiceKind.REFUND.value, texts.BTN_FK_REFUND),
    (InvoiceKind.ADMIN.value, texts.BTN_FK_ADMIN),
    (InvoiceKind.REFERRAL.value, texts.BTN_FK_REFERRAL),
)
DIRECTION_FILTERS = (("", texts.BTN_FT_ALL), ("in", texts.BTN_FT_IN), ("out", texts.BTN_FT_OUT))


@dataclass(frozen=True)
class BrowseCtx:
    """Where an invoice card was opened from, so its back button returns to the same list page/filters.

    Encoded in AdminListCB(what="invoice").f as "i.<status>.<kind>.<uid>" (invoices list) or
    "t.<direction>.<uid>" (ledger) plus `page`, and in ReceiptCB.src as "l<token>.<page>"."""

    list: str = "i"  # i = invoices, t = ledger
    status: str = ""
    kind: str = ""
    direction: str = ""
    user_id: int = 0
    page: int = 0

    @classmethod
    def invoices(cls, f: str, user_id: int, page: int) -> BrowseCtx:
        status, _, kind = (f or "").partition(".")
        return cls(
            "i",
            status if status in STATUS_VALUES else "",
            kind if kind in KIND_VALUES else "",
            "",
            max(user_id, 0),
            max(page, 0),
        )

    @classmethod
    def ledger(cls, f: str, user_id: int, page: int) -> BrowseCtx:
        return cls("t", direction=f if f in DIRECTIONS else "", user_id=max(user_id, 0), page=max(page, 0))

    @property
    def f(self) -> str:
        return self.direction if self.list == "t" else f"{self.status}.{self.kind}" if (self.status or self.kind) else ""

    def token(self) -> str:
        if self.list == "t":
            return f"t.{self.direction}.{self.user_id}"
        return f"i.{self.status}.{self.kind}.{self.user_id}"

    @classmethod
    def parse(cls, token: str, page: int = 0) -> BrowseCtx:
        parts = (token or "").split(".")
        try:
            if parts[0] == "t" and len(parts) == 3:
                return cls.ledger(parts[1], int(parts[2] or 0), page)
            if parts[0] == "i" and len(parts) == 4:
                return cls.invoices(f"{parts[1]}.{parts[2]}", int(parts[3] or 0), page)
        except ValueError:
            pass
        return cls()

    def src(self) -> str:
        return f"l{self.token()}.{self.page}"

    @classmethod
    def from_src(cls, src: str) -> BrowseCtx | None:
        if not src.startswith("l"):
            return None
        token, _, page = src[1:].rpartition(".")
        return cls.parse(token, int(page) if page.isdigit() else 0)

    def back(self) -> AdminListCB:
        what = "tx" if self.list == "t" else "invoices"
        return AdminListCB(what=what, id=self.user_id, f=self.f, page=self.page)

    def with_(self, **changes: object) -> BrowseCtx:
        return replace(self, **changes)  # type: ignore[arg-type]


def _filter_button(label: str, selected: bool, callback: CallbackData) -> InlineKeyboardButton:
    return green(label + texts.FILTER_SELECTED, callback) if selected else blue(label, callback)


def _pager(ctx: BrowseCtx, pages: int) -> list[InlineKeyboardButton | None]:
    return [
        blue(common.BTN_PREV, ctx.with_(page=ctx.page - 1).back()) if ctx.page > 0 else None,
        blue(common.BTN_NEXT, ctx.with_(page=ctx.page + 1).back()) if ctx.page + 1 < pages else None,
    ]


def invoice_browser_label(invoice: Invoice) -> str:
    icon = texts.STATUS_ICONS.get(invoice.status, "•")
    return fit(f"{invoice.code} · {invoice.amount:,}", 30) + f" {icon}"


def invoices_browser(items: Sequence[Invoice], ctx: BrowseCtx, pages: int) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.rows(
        [_filter_button(label, ctx.status == value, ctx.with_(status=value, page=0).back()) for value, label in STATUS_FILTERS],
        width=4,
    )
    kb.rows(
        [_filter_button(label, ctx.kind == value, ctx.with_(kind=value, page=0).back()) for value, label in KIND_FILTERS],
        width=4,
    )
    for invoice in items:
        kb.row(blue(invoice_browser_label(invoice), AdminListCB(what="invoice", id=invoice.id, f=ctx.token(), page=ctx.page)))
    kb.row(*_pager(ctx, pages))
    kb.row(blue(texts.BTN_ADM_TXN_SEARCH, PayAdminCB(action="search")))
    if ctx.user_id:
        kb.row(
            blue(texts.BTN_ADM_USER_CARD, AdminListCB(what="user", id=ctx.user_id)),
            blue(texts.BTN_ADM_USER_LEDGER, AdminListCB(what="tx", id=ctx.user_id)),
        )
    kb.row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments")))
    return kb.markup()


def ledger_label(tx: WalletTransaction, code: str) -> str:
    return fit(f"{tx.amount:+,} · {code}", 32)


def ledger_browser(items: Sequence[tuple[WalletTransaction, str | None]], ctx: BrowseCtx, pages: int) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.rows(
        [_filter_button(label, ctx.direction == value, ctx.with_(direction=value, page=0).back()) for value, label in DIRECTION_FILTERS],
        width=3,
    )
    for tx, code in items:
        if tx.invoice_id and code:
            kb.row(blue(ledger_label(tx, code), AdminListCB(what="invoice", id=tx.invoice_id, f=ctx.token(), page=ctx.page)))
    kb.row(*_pager(ctx, pages))
    if ctx.user_id:
        kb.row(
            blue(texts.BTN_ADM_USER_CARD, AdminListCB(what="user", id=ctx.user_id)),
            blue(texts.BTN_ADM_USER_INVOICES, AdminListCB(what="invoices", id=ctx.user_id)),
        )
    kb.row(red(texts.BTN_ADM_BACK_PAYMENTS, AdminCB(section="payments")))
    return kb.markup()


# ---- discounts ----


def discount_label(code: DiscountCode, now: datetime) -> str:
    value = f"{code.percent}٪" if code.percent else f"{code.amount:,}ت"
    usage = f"{code.used_count}/{code.max_uses if code.max_uses is not None else '∞'}"
    expired = code.expires_at is not None and code.expires_at <= now
    icon = "✅" if code.is_active and not expired else "⏸"
    return fit(f"{code.code} | {value} | {usage}", 30) + f" {icon}"


def discounts_list(codes: Sequence[DiscountCode], now: datetime, page: int, has_more: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    for code in codes:
        kb.row(blue(discount_label(code, now), DiscountAdminCB(action="view", id=code.id)))
    kb.row(
        blue(common.BTN_PREV, DiscountAdminCB(action="list", id=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, DiscountAdminCB(action="list", id=page + 1)) if has_more else None,
    )
    kb.row(green(texts.BTN_DSC_CREATE, DiscountAdminCB(action="new")))
    kb.row(blue("🎉 جشنواره تخفیف مدت‌دار", DiscountAdminCB(action="festival")))
    kb.row(blue("🎁 پیشنهاد ویژه اولین خرید VPN", DiscountAdminCB(action="first_offer")))
    kb.row(red(common.BTN_BACK, AdminCB(section="home")))
    return kb.markup()


def discount_details(code: DiscountCode) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(toggle(code.is_active, texts.BTN_DSC_ENABLE, texts.BTN_DSC_DISABLE, DiscountAdminCB(action="toggle", id=code.id)))
        .row(red(texts.BTN_DSC_DELETE, DiscountAdminCB(action="del", id=code.id)))
        .row(red(texts.BTN_DSC_BACK, AdminCB(section="discounts")))
        .markup()
    )


def discount_delete_confirm(code: DiscountCode) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_YES_DELETE, DiscountAdminCB(action="del_ok", id=code.id)))
        .row(red(common.BTN_CANCEL, DiscountAdminCB(action="view", id=code.id)))
        .markup()
    )


def dsc_code_step() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_DSC_RANDOM, FormCB(action="d_random")))
        .row(red(common.BTN_CANCEL, FormCB(action="cancel", value="discounts")))
        .markup()
    )


def dsc_type_step() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(
            blue(texts.BTN_DSC_PERCENT, FormCB(action="d_type", value="percent")),
            blue(texts.BTN_DSC_FIXED, FormCB(action="d_type", value="amount")),
        )
        .row(red(common.BTN_CANCEL, FormCB(action="cancel", value="discounts")))
        .markup()
    )


def dsc_max_uses_step() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_UNLIMITED, FormCB(action="d_max", value="inf")))
        .row(red(common.BTN_CANCEL, FormCB(action="cancel", value="discounts")))
        .markup()
    )


def dsc_per_user_step() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(
            blue(texts.BTN_DSC_ONCE, FormCB(action="d_per", value="1")),
            blue(texts.BTN_UNLIMITED, FormCB(action="d_per", value="0")),
        )
        .row(red(common.BTN_CANCEL, FormCB(action="cancel", value="discounts")))
        .markup()
    )


DISCOUNT_KIND_BUTTONS = (
    ("all", texts.BTN_DSC_ALL),
    ("vpn", texts.BTN_DSC_VPN),
    ("vps", texts.BTN_DSC_VPS),
    ("domain", texts.BTN_DSC_DOMAIN),
    ("reseller", texts.BTN_DSC_RESELLER),
    ("virtual", texts.BTN_DSC_VIRTUAL),
)


def dsc_kind_step() -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(blue(DISCOUNT_KIND_BUTTONS[0][1], FormCB(action="d_kind", value="all")))
    kb.rows([blue(label, FormCB(action="d_kind", value=value)) for value, label in DISCOUNT_KIND_BUTTONS[1:]], width=2)
    kb.row(red(common.BTN_CANCEL, FormCB(action="cancel", value="discounts")))
    return kb.markup()


def dsc_days_step() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_UNLIMITED, FormCB(action="d_days", value="inf")))
        .row(red(common.BTN_CANCEL, FormCB(action="cancel", value="discounts")))
        .markup()
    )


def dsc_confirm() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_DSC_SAVE, FormCB(action="d_save")))
        .row(red(common.BTN_CANCEL, FormCB(action="cancel", value="discounts")))
        .markup()
    )


# ---- referral ----


def admin_referral(enabled: bool) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(toggle(enabled, texts.BTN_REF_ENABLE, texts.BTN_REF_DISABLE, ReferralAdminCB(action="toggle")))
        .row(blue(texts.BTN_REF_PERCENT, ReferralAdminCB(action="percent")))
        .row(red(common.BTN_BACK, AdminCB(section="home")))
        .markup()
    )
