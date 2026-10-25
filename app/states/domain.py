"""FSM states of the domain feature (user search/purchase/nameservers/renewal and the admin section)."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class DomainSearch(StatesGroup):
    domain = State()  # waiting for a domain name
    offer = State()  # result/details shown; a typed domain starts a new search
    discount = State()  # waiting for a discount code


class DomainNs(StatesGroup):
    ns = State()  # collecting NS1..NS4 (one per message)
    confirm = State()


class DomainRenew(StatesGroup):
    discount = State()


class AdminDomainTld(StatesGroup):
    name = State()
    register_price = State()
    renew_price = State()
    confirm = State()
    edit_value = State()


class AdminDomainOrder(StatesGroup):
    reason = State()  # reject reason for an order or a nameserver request
    ns = State()  # admin edits nameservers step by step
    ns_confirm = State()
    search = State()
