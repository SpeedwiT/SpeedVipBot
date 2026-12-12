"""FSM states of the admin panel shell (feature F).

All groups are nested in `AdminShell` so their state names ("AdminShell.Balance:amount") can never
collide with another feature's state groups.
"""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class AdminShell(StatesGroup):
    class UserSearch(StatesGroup):
        query = State()

    class Balance(StatesGroup):
        amount = State()
        reason = State()
        confirm = State()

    class Bill(StatesGroup):   # issue a manual invoice (payment request) to a user
        amount = State()
        description = State()

    class UserMessage(StatesGroup):
        content = State()
        button_label = State()
        button_icon = State()
        button_target = State()
        button_url = State()
        confirm = State()

    class Broadcast(StatesGroup):
        content = State()
        button_label = State()
        button_target = State()
        button_url = State()
        confirm = State()

    class ChannelPost(StatesGroup):   # compose and send a post (text/photo + inline buttons) to a channel
        channel = State()
        content = State()
        button_label = State()
        button_target = State()
        button_url = State()

    class ShopName(StatesGroup):
        name = State()
        confirm = State()

    class Welcome(StatesGroup):
        text = State()
        confirm = State()

    class SupportGroup(StatesGroup):
        chat_id = State()
        confirm = State()

    class SupportUsername(StatesGroup):
        username = State()
        confirm = State()

    class Reminder(StatesGroup):
        days = State()
        confirm = State()

    class Emoji(StatesGroup):
        normal = State()
        premium = State()
        confirm = State()

    class ThemeLabel(StatesGroup):
        label = State()
        confirm = State()

    class ThemeIcon(StatesGroup):
        icon = State()
        confirm = State()

    class LoadingEmoji(StatesGroup):
        emoji = State()

    class ChannelWelcome(StatesGroup):
        text = State()

    class QrBrand(StatesGroup):
        name = State()
        confirm = State()

    class QrSubtitle(StatesGroup):
        text = State()
        confirm = State()

    class QrBackground(StatesGroup):
        photo = State()
        confirm = State()

    class ForceJoin(StatesGroup):
        chat = State()
        title = State()
        link = State()
        confirm = State()

    class AddAdmin(StatesGroup):
        user = State()
        confirm = State()


class DiagForm(StatesGroup):
    user = State()


class ManagedForm(StatesGroup):
    capacity = State()
    token = State()
    admin = State()
