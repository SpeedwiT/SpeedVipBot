"""FSM states of the bot license, the creator login and the seller panel/shop."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class BotLicenseForm(StatesGroup):
    code = State()
    creator = State()
    lock_reason = State()
    server = State()  # a new address of the seller's license server


class VendorForm(StatesGroup):
    bot_id = State()
    days = State()
    deadline = State()
    note = State()
    confirm = State()
    token_bot = State()
    plan_title = State()
    plan_days = State()
    plan_price = State()
    plan_confirm = State()
    revoke_reason = State()
    extend_days = State()
    shop_info = State()
    address = State()  # license server domain / address


class HostForm(StatesGroup):
    token = State()  # customer asks the seller to host this bot: paste the bot token


class WebsiteForm(StatesGroup):
    """Admin «وب‌سایت» section."""

    price = State()  # website license price (seller)
    info = State()   # website license description / install guide (seller)
    admin_code = State()  # secret code for the web admin entry route
    url = State()  # public website address
    domain = State()  # website domain (HTTPS via automatic certificate)
    port = State()  # website exposed port
    tunnel = State()  # cloudflare tunnel token
    cf_domain = State()  # automatic cloudflare: domain
    managed_domain = State()  # hosted tenant: website domain on the provider's server
    dns_domain = State()   # DNS-01 (busy ports): domain
    dns_token = State()    # DNS-01: cloudflare api token
    dns_port = State()     # DNS-01: alternate https port
    cf_token = State()  # automatic cloudflare: API token
    google_id = State()  # google oauth client id
    google_secret = State()  # google oauth client secret

