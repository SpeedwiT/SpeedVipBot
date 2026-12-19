"""Callback data and keyboards of the support feature (feature E).

Prefixes: tk (user tickets), q (AI chat), u (tutorials), at / att / ata / atu (admin tickets,
admin ticket lists, admin AI, admin tutorials).
"""

from __future__ import annotations

from collections.abc import Sequence

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.db.enums import TicketPriority, TicketStatus
from app.db.models import AiChat, Category, Ticket, Tutorial
from app.keyboards.common import AdminCB, MenuCB
from app.texts import common
from app.texts import support as texts
from app.ui.buttons import Kb, blue, green, red
from app.utils.text import fit

LABEL_MAX = 32


class TkCB(CallbackData, prefix="tk"):
    """User tickets. action: home | new | dept | prio | list | view | msg | close | close_ok | cancel.
    `m=1` marks a button on a conversational message (a delivered reply): the handler answers with a
    new screen and keeps that message (it belongs to the ticket thread)."""

    action: str
    id: int = 0
    arg: str = ""
    m: int = 0


class QCB(CallbackData, prefix="q"):
    """AI chat. action: home | new | end | esc | chats | view | resume."""

    action: str
    id: int = 0


class UCB(CallbackData, prefix="u"):
    """Tutorials. action: list | view."""

    action: str
    id: int = 0


class AtCB(CallbackData, prefix="at"):
    """Admin ticket actions. action: view | reply | close | reopen | cancel.
    src: "p" = admin panel screen, "n" = notification message in the support group / admin PM.
    f/p: the list filter and page to return to."""

    action: str
    id: int = 0
    src: str = "p"
    f: str = "open"
    p: int = 0


class AttCB(CallbackData, prefix="att"):
    """Admin ticket lists by status."""

    status: str = "open"
    page: int = 0


class AtaCB(CallbackData, prefix="ata"):
    """Admin AI. action: home | toggle | limit | extra | extra_clear | test | test_end | kb | kb_file."""

    action: str


class AtuCB(CallbackData, prefix="atu"):
    """Admin tutorials. action: home | view | add | save | up | down | toggle | del | del_ok | preview |
    channel | channel_clear | builder | btnadd | btncolor | btntarget | btnclear | btnedit (arg = colour/target)."""

    action: str
    id: int = 0
    arg: str = ""


class FbCB(CallbackData, prefix="fb"):
    """User suggestions & criticisms. action: home | new | dept | track | view | cancel."""

    action: str
    id: int = 0
    arg: str = ""


class AfbCB(CallbackData, prefix="afb"):
    """Admin suggestions & criticisms. action: list | view | status."""

    action: str
    id: int = 0
    arg: str = "pending"


PRIORITY_BUTTONS = {
    TicketPriority.URGENT.value: texts.BTN_PRIO_URGENT,
    TicketPriority.HIGH.value: texts.BTN_PRIO_HIGH,
    TicketPriority.MEDIUM.value: texts.BTN_PRIO_MEDIUM,
    TicketPriority.LOW.value: texts.BTN_PRIO_LOW,
}


def priority_badge(priority: str) -> str:
    return texts.PRIORITY_BADGES.get(priority, "⚪️")


def status_icon(status: str) -> str:
    return texts.STATUS_ICONS.get(status, "⚪️")


# ------------------------------------------------------------------------------------------- support


def support_menu() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_TICKETS, TkCB(action="home")), blue("💡 پیشنهاد و انتقاد", FbCB(action="home")))
        .row(green(texts.BTN_AI, QCB(action="home")))
        .back(MenuCB(action="home"))
        .markup()
    )


def feedback_home() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green("💡 ثبت پیشنهاد", FbCB(action="new", arg="suggestion")), blue("📝 ثبت انتقاد", FbCB(action="new", arg="criticism")))
        .row(blue("🔎 پیگیری پیشنهاد و انتقاد", FbCB(action="track")))
        .back(MenuCB(action="support"))
        .markup()
    )


def feedback_departments(departments: Sequence[Any]) -> InlineKeyboardMarkup:
    buttons = [blue(dept.label, FbCB(action="dept", arg=dept.key)) for dept in departments]
    return Kb().rows(buttons, width=2).cancel(FbCB(action="cancel")).markup()


def feedback_track_list(items: list[dict], *, status_labels: dict[str, str]) -> InlineKeyboardMarkup:
    kb = Kb()
    for it in items[:15]:
        icon = "💡" if it.get("kind") == "suggestion" else "📝"
        st = status_labels.get(str(it.get("status") or "pending"), "⏳")
        st_short = st.split()[0] if st else "•"
        kb.row(blue(fit(f"{icon} #{it['id']} · {it.get('dept_label', '')} ({st_short})", 36), FbCB(action="view", id=int(it["id"]))))
    return kb.back(FbCB(action="home")).markup()


def admin_feedback_list(items: list[dict], *, active_status: str) -> InlineKeyboardMarkup:
    kb = Kb().row(
        (green if active_status == "pending" else blue)("⏳ در انتظار", AfbCB(action="list", arg="pending")),
        (green if active_status == "reviewing" else blue)("🔍 بررسی", AfbCB(action="list", arg="reviewing")),
        (green if active_status == "in_progress" else blue)("🛠 در حال انجام", AfbCB(action="list", arg="in_progress")),
    ).row(
        (green if active_status == "approved" else blue)("✅ انجام شده", AfbCB(action="list", arg="approved")),
        (green if active_status == "rejected" else blue)("❌ رد شده", AfbCB(action="list", arg="rejected")),
        (green if active_status == "all" else blue)("📋 همه", AfbCB(action="list", arg="all")),
    )
    for it in items[:12]:
        icon = "💡" if it.get("kind") == "suggestion" else "📝"
        kb.row(blue(fit(f"{icon} #{it['id']} · {it.get('full_name', '')} ({it.get('dept_label', '')})", 38), AfbCB(action="view", id=int(it["id"]), arg=active_status)))
    return kb.back(AdminCB(section="home")).markup()


def admin_feedback_view(item_id: int, *, back_status: str = "pending") -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(
            blue("🔍 در حال بررسی", AfbCB(action="status", id=item_id, arg="reviewing")),
            blue("🛠 در حال انجام", AfbCB(action="status", id=item_id, arg="in_progress")),
        )
        .row(
            green("✅ تایید و انجام شد", AfbCB(action="status", id=item_id, arg="approved")),
            red("❌ رد شد", AfbCB(action="status", id=item_id, arg="rejected")),
        )
        .back(AfbCB(action="list", arg=back_status))
        .markup()
    )


def tickets_menu() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_NEW_TICKET, TkCB(action="new")))
        .row(blue(texts.BTN_MY_TICKETS, TkCB(action="list")))
        .back(MenuCB(action="support"))
        .markup()
    )


def department_choice(departments: Sequence[Any]) -> InlineKeyboardMarkup:
    buttons = [blue(dept.label, TkCB(action="dept", arg=dept.key)) for dept in departments]
    return Kb().rows(buttons, width=2).cancel(TkCB(action="cancel")).markup()


def priority_choice() -> InlineKeyboardMarkup:
    buttons = []
    for value, label in PRIORITY_BUTTONS.items():
        make = red if value == TicketPriority.URGENT.value else blue
        buttons.append(make(label, TkCB(action="prio", arg=value)))
    return Kb().rows(buttons, width=2).cancel(TkCB(action="cancel")).markup()


def form_cancel(callback: CallbackData | str) -> InlineKeyboardMarkup:
    return Kb().cancel(callback).markup()


def limit_reached() -> InlineKeyboardMarkup:
    return Kb().row(blue(texts.BTN_MY_TICKETS, TkCB(action="list"))).back(TkCB(action="home")).markup()


def ticket_created(ticket_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_TICKET_VIEW, TkCB(action="view", id=ticket_id)))
        .back(TkCB(action="home"), texts.BTN_BACK_TO_TICKETS)
        .markup()
    )


def ticket_label(ticket: Ticket) -> str:
    return fit(f"{status_icon(ticket.status)} #{ticket.id} • {ticket.subject}", LABEL_MAX)


def tickets_list(tickets: Sequence[Ticket]) -> InlineKeyboardMarkup:
    kb = Kb()
    for ticket in tickets:
        kb.row(blue(ticket_label(ticket), TkCB(action="view", id=ticket.id)))
    if not tickets:
        kb.row(green(texts.BTN_NEW_TICKET, TkCB(action="new")))
    return kb.back(TkCB(action="home")).markup()


def ticket_view(ticket: Ticket) -> InlineKeyboardMarkup:
    kb = Kb()
    if ticket.status != TicketStatus.CLOSED.value:
        kb.row(green(texts.BTN_TICKET_SEND, TkCB(action="msg", id=ticket.id)))
        kb.row(red(texts.BTN_TICKET_CLOSE, TkCB(action="close", id=ticket.id)))
    else:
        kb.row(green(texts.BTN_NEW_TICKET, TkCB(action="new")))
    return kb.back(TkCB(action="list")).markup()


def close_confirm(ticket_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_TICKET_CLOSE_CONFIRM, TkCB(action="close_ok", id=ticket_id)))
        .cancel(TkCB(action="view", id=ticket_id))
        .markup()
    )


def after_user_message(ticket_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_TICKET_VIEW, TkCB(action="view", id=ticket_id)))
        .back(TkCB(action="home"), texts.BTN_BACK_TO_TICKETS)
        .markup()
    )


def delivered_reply(ticket_id: int) -> InlineKeyboardMarkup:
    """Under a support answer in the user's chat (a thread message: never edited into a screen)."""
    return (
        Kb()
        .row(
            green(texts.BTN_TICKET_ANSWER, TkCB(action="msg", id=ticket_id, m=1)),
            blue(texts.BTN_TICKET_VIEW, TkCB(action="view", id=ticket_id, m=1)),
        )
        .markup()
    )


def new_ticket_shortcut() -> InlineKeyboardMarkup:
    return Kb().row(green(texts.BTN_NEW_TICKET, TkCB(action="new", m=1))).markup()


# ------------------------------------------------------------------------------------------- admin tickets


def admin_notification(ticket_id: int, *, closed: bool = False) -> InlineKeyboardMarkup:
    if closed:
        return Kb().row(blue(texts.BTN_ADMIN_REOPEN, AtCB(action="reopen", id=ticket_id, src="n"))).markup()
    return (
        Kb()
        .row(
            green(texts.BTN_ADMIN_REPLY, AtCB(action="reply", id=ticket_id, src="n")),
            red(texts.BTN_ADMIN_CLOSE, AtCB(action="close", id=ticket_id, src="n")),
        )
        .markup()
    )


def admin_reply_cancel(ticket_id: int, src: str, f: str = "open", p: int = 0) -> InlineKeyboardMarkup:
    return Kb().cancel(AtCB(action="cancel", id=ticket_id, src=src, f=f, p=p)).markup()


def admin_ticket_label(ticket: Ticket) -> str:
    return fit(f"{priority_badge(ticket.priority)} #{ticket.id} • {ticket.subject}", LABEL_MAX)


FILTER_BUTTONS = {
    TicketStatus.OPEN.value: texts.BTN_FILTER_OPEN,
    TicketStatus.ANSWERED.value: texts.BTN_FILTER_ANSWERED,
    TicketStatus.CLOSED.value: texts.BTN_FILTER_CLOSED,
}


def admin_tickets(tickets: Sequence[Ticket], status: str, page: int, has_next: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    for ticket in tickets:
        kb.row(blue(admin_ticket_label(ticket), AtCB(action="view", id=ticket.id, f=status, p=page)))
    kb.row(
        blue(common.BTN_PREV, AttCB(status=status, page=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, AttCB(status=status, page=page + 1)) if has_next else None,
    )
    kb.rows([blue(label, AttCB(status=value)) for value, label in FILTER_BUTTONS.items() if value != status], width=2)
    kb.row(blue(texts.BTN_REFRESH, AttCB(status=status, page=page)))
    return kb.back(AdminCB(section="home")).markup()


def admin_ticket_view(ticket: Ticket, f: str, p: int) -> InlineKeyboardMarkup:
    kb = Kb()
    if ticket.status != TicketStatus.CLOSED.value:
        kb.row(
            green(texts.BTN_ADMIN_REPLY, AtCB(action="reply", id=ticket.id, f=f, p=p)),
            red(texts.BTN_ADMIN_CLOSE, AtCB(action="close", id=ticket.id, f=f, p=p)),
        )
    else:
        kb.row(blue(texts.BTN_ADMIN_REOPEN, AtCB(action="reopen", id=ticket.id, f=f, p=p)))
    return kb.back(AttCB(status=f, page=p)).markup()


# ------------------------------------------------------------------------------------------- AI (user)


def ai_home() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_AI_NEW, QCB(action="new")))
        .row(blue(texts.BTN_AI_HISTORY, QCB(action="chats")))
        .back(MenuCB(action="support"))
        .markup()
    )


def ai_disabled() -> InlineKeyboardMarkup:
    return Kb().row(green(texts.BTN_TICKETS, TkCB(action="home"))).back(MenuCB(action="support")).markup()


def ai_prompt() -> InlineKeyboardMarkup:
    return Kb().row(red(texts.BTN_AI_END, QCB(action="end"))).markup()


def ai_answer(chat_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_AI_HUMAN, QCB(action="esc", id=chat_id)))
        .row(red(texts.BTN_AI_END, QCB(action="end", id=chat_id)))
        .markup()
    )


def ai_after_escalation(ticket_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_TICKET_VIEW, TkCB(action="view", id=ticket_id)))
        .back(QCB(action="home"))
        .markup()
    )


def ai_limit_reached() -> InlineKeyboardMarkup:
    return Kb().row(green(texts.BTN_TICKETS, TkCB(action="home"))).back(QCB(action="home")).markup()


def ai_chat_label(chat: AiChat) -> str:
    return fit(f"💬 {chat.title or texts.AI_UNTITLED}", LABEL_MAX)


def ai_chats(chats: Sequence[AiChat]) -> InlineKeyboardMarkup:
    kb = Kb()
    for chat in chats:
        kb.row(blue(ai_chat_label(chat), QCB(action="view", id=chat.id)))
    if not chats:
        kb.row(blue(texts.BTN_AI_NEW, QCB(action="new")))
    return kb.back(QCB(action="home")).markup()


def ai_chat_view(chat: AiChat, can_continue: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    if can_continue:
        kb.row(green(texts.BTN_AI_CONTINUE, QCB(action="resume", id=chat.id)))
    if chat.ticket_id:
        kb.row(blue(texts.BTN_TICKET_VIEW, TkCB(action="view", id=chat.ticket_id)))
    return kb.back(QCB(action="chats")).markup()


# ------------------------------------------------------------------------------------------- tutorials (user)


def tutorial_label(tutorial: Tutorial) -> str:
    return fit(f"{tutorial.title}", LABEL_MAX - 2) + " 📖"


def tutorials(
    items: Sequence[Tutorial],
    channel_url: str | None,
    *,
    categories: Sequence[Category] = (),
    in_category: bool = False,
) -> InlineKeyboardMarkup:
    kb = Kb()
    for cat in categories:
        label = fit(texts.TUTORIAL_CAT_BTN.format(icon=cat.icon or "📁", title=cat.title), LABEL_MAX)
        kb.row(blue(label, UCB(action="cat", id=cat.id)))
    for tutorial in items:
        kb.row(blue(tutorial_label(tutorial), UCB(action="view", id=tutorial.id)))
    if channel_url:
        kb.row(blue(texts.BTN_TUTORIAL_CHANNEL, url=channel_url))
    back = UCB(action="list") if in_category else MenuCB(action="home")
    return kb.back(back).markup()


def tutorial_back(category_id: int | None = None) -> InlineKeyboardMarkup:
    cb = UCB(action="cat", id=category_id) if category_id else UCB(action="list")
    return Kb().back(cb, texts.BTN_BACK_TO_TUTORIALS).markup()


# ------------------------------------------------------------------------------------------- admin AI


def admin_ai_home(enabled: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    if enabled:
        kb.row(red(texts.BTN_AI_DISABLE, AtaCB(action="toggle")))
    else:
        kb.row(blue(texts.BTN_AI_ENABLE, AtaCB(action="toggle")))
    kb.row(blue(texts.BTN_AI_KEY, AtaCB(action="api_key")), blue(texts.BTN_AI_MODEL, AtaCB(action="model")))
    kb.row(blue(texts.BTN_AI_BASE_URL, AtaCB(action="base_url")))
    kb.row(blue(texts.BTN_AI_LIMIT, AtaCB(action="limit")), blue(texts.BTN_AI_EXTRA, AtaCB(action="extra")))
    kb.row(blue(texts.BTN_AI_TEST, AtaCB(action="test")))
    kb.row(blue(texts.BTN_AI_KB, AtaCB(action="kb")))
    return kb.back(AdminCB(section="home")).markup()


def admin_ai_setting(has_value: bool) -> InlineKeyboardMarkup:
    """Form for the API key / model / address: cancel, plus "back to the .env value" when one is set."""
    kb = Kb()
    if has_value:
        kb.row(red(texts.BTN_AI_SETTING_RESET, AtaCB(action="setting_reset")))
    return kb.cancel(AtaCB(action="home")).markup()


def admin_ai_extra(has_extra: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    if has_extra:
        kb.row(red(texts.BTN_AI_EXTRA_CLEAR, AtaCB(action="extra_clear")))
    return kb.cancel(AtaCB(action="home")).markup()


def admin_ai_test_answer() -> InlineKeyboardMarkup:
    return Kb().row(red(texts.BTN_AI_TEST_END, AtaCB(action="test_end"))).markup()


def admin_ai_kb() -> InlineKeyboardMarkup:
    return Kb().row(blue(texts.BTN_AI_KB_FILE, AtaCB(action="kb_file"))).back(AtaCB(action="home")).markup()


# ------------------------------------------------------------------------------------------- admin tutorials


def admin_tutorial_label(tutorial: Tutorial) -> str:
    mark = "✅" if tutorial.is_active else "⛔️"
    return fit(f"{mark} {tutorial.title}", LABEL_MAX)


def admin_tutorials(items: Sequence[Tutorial]) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(green(texts.BTN_TUT_ADD, AtuCB(action="add")), blue(texts.BTN_TUT_CHANNEL, AtuCB(action="channel")))
    kb.row(blue(texts.BTN_TUT_CATS, AtuCB(action="cats")))
    for tutorial in items:
        kb.row(blue(admin_tutorial_label(tutorial), AtuCB(action="view", id=tutorial.id)))
    return kb.back(AdminCB(section="home")).markup()


def admin_tutorial_view(tutorial: Tutorial, first: bool, last: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.row(blue(texts.BTN_TUT_PREVIEW, AtuCB(action="preview", id=tutorial.id)))
    kb.row(blue(texts.BTN_TUT_BUTTONS, AtuCB(action="btnedit", id=tutorial.id)), blue(texts.BTN_TUT_SETCAT, AtuCB(action="setcat", id=tutorial.id)))
    kb.row(
        blue(texts.BTN_TUT_UP, AtuCB(action="up", id=tutorial.id)) if not first else None,
        blue(texts.BTN_TUT_DOWN, AtuCB(action="down", id=tutorial.id)) if not last else None,
    )
    if tutorial.is_active:
        kb.row(red(texts.BTN_TUT_DISABLE, AtuCB(action="toggle", id=tutorial.id)))
    else:
        kb.row(green(texts.BTN_TUT_ENABLE, AtuCB(action="toggle", id=tutorial.id)))
    kb.row(red(texts.BTN_TUT_DELETE, AtuCB(action="del", id=tutorial.id)))
    return kb.back(AtuCB(action="home")).markup()


def admin_tut_cats(categories: Sequence[Category]) -> InlineKeyboardMarkup:
    kb = Kb().row(green(texts.BTN_TUT_CAT_ADD, AtuCB(action="cat_add")))
    for cat in categories:
        mark = "✅" if cat.is_active else "⛔️"
        kb.row(blue(fit(f"{mark} {cat.icon or '📁'} {cat.title}", LABEL_MAX), AtuCB(action="cat_view", id=cat.id)))
    return kb.back(AtuCB(action="home")).markup()


def admin_tut_cat_view(cat: Category) -> InlineKeyboardMarkup:
    toggle = (
        red(texts.BTN_TUT_DISABLE, AtuCB(action="cat_tog", id=cat.id))
        if cat.is_active
        else green(texts.BTN_TUT_ENABLE, AtuCB(action="cat_tog", id=cat.id))
    )
    return (
        Kb()
        .row(toggle)
        .row(red(texts.BTN_TUT_DELETE, AtuCB(action="cat_del", id=cat.id)))
        .back(AtuCB(action="cats"))
        .markup()
    )


def admin_tut_pick_cat(
    categories: Sequence[Category], *, action: str, target_id: int = 0, back_cb: AtuCB | None = None
) -> InlineKeyboardMarkup:
    kb = Kb()
    for cat in categories:
        kb.row(blue(fit(f"{cat.icon or '📁'} {cat.title}", LABEL_MAX), AtuCB(action=action, id=target_id, arg=str(cat.id))))
    kb.row(blue(texts.BTN_TUT_NO_CAT, AtuCB(action=action, id=target_id, arg="0")))
    return kb.back(back_cb or AtuCB(action="home")).markup()


def admin_tutorial_delete(tutorial_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(red(texts.BTN_TUT_DELETE_CONFIRM, AtuCB(action="del_ok", id=tutorial_id)))
        .cancel(AtuCB(action="view", id=tutorial_id))
        .markup()
    )


def admin_tutorial_preview_back(tutorial_id: int) -> InlineKeyboardMarkup:
    return Kb().back(AtuCB(action="view", id=tutorial_id)).markup()


def admin_tutorial_confirm() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_TUT_SAVE, AtuCB(action="save")))
        .row(blue(texts.BTN_TUT_BUTTONS, AtuCB(action="builder")))
        .cancel(AtuCB(action="home"))
        .markup()
    )


def admin_channel(has_channel: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    if has_channel:
        kb.row(red(texts.BTN_CHANNEL_CLEAR, AtuCB(action="channel_clear")))
    return kb.cancel(AtuCB(action="home")).markup()
