"""FSM states of the virtual services shop."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class VirtualBuy(StatesGroup):
    discount = State()
    customer_input = State()
    search = State()  # country search in a number category


class VirtualAdmin(StatesGroup):
    cat_title = State()
    cat_icon = State()
    cat_desc = State()
    cat_confirm = State()
    prod_title = State()
    prod_price = State()
    prod_days = State()
    prod_prompt = State()
    prod_desc = State()
    prod_photo = State()
    prod_confirm = State()
    edit = State()
    deliver = State()
    reject = State()
    code = State()  # a virtual number's login code
    delivery_file = State()  # instant delivery attachment (any Telegram media)
