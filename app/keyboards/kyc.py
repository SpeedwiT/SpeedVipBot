"""Keyboards of the card verification (KYC)."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

from app.db.models import CardVerification
from app.keyboards.common import AdminCB, MenuCB
from app.texts import common
from app.texts import kyc as texts
from app.ui.buttons import Kb, Style, blue, green, red


class KycCB(CallbackData, prefix="ky"):
    """User: home | start | submit | cancel."""

    action: str


class AdminKycCB(CallbackData, prefix="aky"):
    """Admin: home | list | view | ok | no | toggle | limit. `id` = verification id."""

    action: str
    id: int = 0


def user_home(can_start: bool, restart: bool = False) -> InlineKeyboardMarkup:
    kb = Kb()
    if can_start:
        kb.row(green(texts.BTN_KYC_RESTART if restart else texts.BTN_KYC_START, KycCB(action="start")))
    return kb.back(MenuCB(action="wallet")).markup()


def required(can_start: bool, amount: int, crypto: bool) -> InlineKeyboardMarkup:
    """Large card top-up without a verified card: verify, pay the same amount with crypto, or cancel."""
    from app.db.enums import PaymentMethod
    from app.keyboards.wallet import TopupMethodCB

    kb = Kb()
    if can_start:
        kb.row(green(texts.BTN_KYC_START, KycCB(action="start")))
    if crypto:
        kb.row(blue(texts.BTN_KYC_CRYPTO, TopupMethodCB(method=PaymentMethod.NOWPAYMENTS.value, amount=amount)))
    return kb.row(red(texts.BTN_KYC_CANCEL, MenuCB(action="wallet"))).markup()


def phone_request() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=texts.BTN_KYC_SEND_PHONE, request_contact=True, style=Style.GREEN.value)],
            [KeyboardButton(text=texts.BTN_KYC_CANCEL, style=Style.RED.value)],
        ],
        resize_keyboard=True,
        one_time_keyboard=True,
    )


def cancel() -> InlineKeyboardMarkup:
    return Kb().cancel(KycCB(action="cancel")).markup()


def confirm() -> InlineKeyboardMarkup:
    return Kb().row(green(texts.BTN_KYC_SUBMIT, KycCB(action="submit"))).cancel(KycCB(action="cancel")).markup()


def review(verification_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(
            green(texts.BTN_ADM_KYC_APPROVE, AdminKycCB(action="ok", id=verification_id)),
            red(texts.BTN_ADM_KYC_REJECT, AdminKycCB(action="no", id=verification_id)),
        )
        .markup()
    )


def admin_home(enabled: bool, pending: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_ADM_KYC_PENDING.format(count=pending), AdminKycCB(action="list")))
        .row(blue(texts.BTN_ADM_KYC_THRESHOLD, AdminKycCB(action="limit")))
        .row(
            red(texts.BTN_ADM_KYC_OFF, AdminKycCB(action="toggle"))
            if enabled
            else green(texts.BTN_ADM_KYC_ON, AdminKycCB(action="toggle"))
        )
        .back(AdminCB(section="payments"))
        .markup()
    )


def admin_list(items: list[CardVerification]) -> InlineKeyboardMarkup:
    kb = Kb().rows(
        [blue(f"#{i.id} · {i.user_id} · {i.card_last4}", AdminKycCB(action="view", id=i.id)) for i in items], width=2
    )
    return kb.back(AdminKycCB(action="home"), texts.BTN_ADM_KYC_BACK).markup()


def user_cards(user_id: int, items: list[CardVerification], *, can_recheck: bool = False) -> InlineKeyboardMarkup:
    from app.keyboards.common import AdminListCB

    kb = Kb().rows([blue(texts.BTN_ADM_KYC_PHOTO.format(id=i.id), AdminKycCB(action="photo", id=i.id)) for i in items[:10]], width=2)
    if can_recheck:
        kb.row(red(texts.BTN_ADM_KYC_RECHECK, AdminKycCB(action="recheck", id=user_id)))
    return kb.back(AdminListCB(what="user", id=user_id), texts.BTN_ADM_KYC_USER_BACK).markup()


def recheck_confirm(user_id: int) -> InlineKeyboardMarkup:
    """Send the request as it is, or type a reason first (handled by the FSM)."""
    return (
        Kb()
        .row(green(texts.BTN_ADM_KYC_RECHECK_OK, AdminKycCB(action="recheckok", id=user_id)))
        .cancel(AdminKycCB(action="user", id=user_id))
        .markup()
    )


def recheck_notice() -> InlineKeyboardMarkup:
    """What the user gets with the request: straight into the verification screen."""
    return Kb().row(green(texts.BTN_KYC_RECHECK, KycCB(action="home"))).markup()


def admin_cancel() -> InlineKeyboardMarkup:
    return Kb().cancel(AdminKycCB(action="home"), common.BTN_CANCEL).markup()
