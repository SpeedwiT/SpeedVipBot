"""FSM states of the support feature: tickets, AI chat, tutorials and their admin forms (feature E)."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class TicketForm(StatesGroup):
    """User: new ticket (department -> priority -> subject -> message) and follow-up message to a ticket."""

    department = State()
    priority = State()
    subject = State()
    message = State()
    reply = State()  # data: ticket_id


class AiStates(StatesGroup):
    chatting = State()  # data: ai_chat_id, last_kb (message id of the last answer with buttons)


class AdminTicketForm(StatesGroup):
    reply = State()  # data: ticket_id, src ("p" panel | "n" notification), prompt_chat, prompt_id, f, page


class AdminAiForm(StatesGroup):
    limit = State()
    extra = State()
    test = State()
    api_key = State()
    model = State()
    base_url = State()


class AdminTutorialForm(StatesGroup):
    title = State()
    content = State()
    confirm = State()
    button_label = State()
    button_target = State()
    button_url = State()
    channel = State()
    cat_title = State()
    cat_icon = State()
