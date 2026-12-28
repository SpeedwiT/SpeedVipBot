"""FSM states of the wallet feature (user top-up) and its admin forms (payments, discounts, referral)."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class TopupStates(StatesGroup):
    amount = State()  # data: method
    purpose = State()  # data: method, amount
    note = State()  # data: method, amount, purpose
    receipt = State()  # data: invoice_id


class CardForm(StatesGroup):
    number = State()
    luhn = State()  # data: number (failed the Luhn check, waiting for "I'm sure")
    holder = State()
    bank = State()
    confirm = State()
    edit_holder = State()  # data: card_id
    edit_sheba = State()  # data: card_id


class PaymentSettingsForm(StatesGroup):
    limit_min = State()
    limit_max = State()  # data: min
    limit_confirm = State()  # data: min, max
    preset = State()
    ttl = State()
    merchant = State()
    cubepay_token = State()
    api_key = State()
    usd_rate = State()
    coin = State()


class InvoiceAdminForm(StatesGroup):
    search = State()
    reject_reason = State()  # data: invoice_id, src, chat_id, message_id


class DiscountForm(StatesGroup):
    code = State()
    type = State()
    value = State()
    max_uses = State()
    per_user = State()
    kind = State()
    days = State()
    confirm = State()


class FestivalForm(StatesGroup):
    title = State()
    value = State()
    days = State()
    range_start = State()
    range_end = State()


class FirstOfferForm(StatesGroup):
    title = State()
    value = State()


class ReferralForm(StatesGroup):
    percent = State()


class KycForm(StatesGroup):
    """User: card verification (phone -> card number -> card photo -> confirm)."""

    phone = State()
    card = State()
    photo = State()
    confirm = State()


class AdminKycForm(StatesGroup):
    reason = State()
    threshold = State()
    recheck_reason = State()  # optional note sent with a "verify your card again" request
