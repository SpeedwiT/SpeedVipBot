"""Feature E: support menu and tickets (priority, threaded replies, admin panel, limits, ownership)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aiogram.methods import CopyMessage, SendMessage
from aiogram.types import Contact
from sqlalchemy import func, select

from app.db.enums import Sender, TicketPriority, TicketStatus
from app.db.models import Ticket, TicketLink, TicketMessage
from app.keyboards.common import AdminCB, MenuCB
from app.keyboards.support import AtCB, TkCB
from app.services import tickets as svc
from app.services.settings import K
from app.texts import common
from app.texts import support as texts
from app.ui.buttons import MAX_LABEL
from tests.factories import make_user
from tests.tg import TEXT_METHODS, msg_text

GROUP = -1001234567
ADMIN = 1000


async def open_tickets_menu(tg) -> None:
    await tg.send("/start")
    await tg.click(common.BTN_SUPPORT)
    await tg.click(texts.BTN_TICKETS)


async def create_ticket(
    tg,
    subject="قطعی سرویس",
    body="سلام، سرویسم وصل نمیشه",
    priority=texts.BTN_PRIO_URGENT,
    department=texts.BTN_DEPT_GENERAL,
):
    await open_tickets_menu(tg)
    await tg.click(texts.BTN_NEW_TICKET)
    await tg.click(department)
    await tg.click(priority)
    await tg.send(subject)
    await tg.send(body)


async def get_ticket(session, ticket_id: int = 1) -> Ticket:
    ticket = await session.get(Ticket, ticket_id, populate_existing=True)
    assert ticket is not None
    return ticket


async def messages_of(session, ticket_id: int = 1) -> list[TicketMessage]:
    return list(
        (await session.execute(select(TicketMessage).where(TicketMessage.ticket_id == ticket_id).order_by(TicketMessage.id)))
        .scalars()
        .all()
    )


def last_with(tg, needle: str, chat_id: int):
    for sent in reversed(tg.session.chat_messages(chat_id)):
        if needle in (sent.text or ""):
            return sent
    raise AssertionError(f"no message containing {needle!r} in chat {chat_id}: {tg.texts(chat_id)}")


# ------------------------------------------------------------------------------------------- menus


async def test_support_menu(tg, app):
    await app.settings.set(K.SUPPORT_USERNAME, "@help_desk")
    await tg.send("/start")
    await tg.click(common.BTN_SUPPORT)
    screen = tg.screen()
    assert "پشتیبانی" in screen.text and "@help_desk" in screen.text
    styles = {b.text: b.style for b in screen.buttons()}
    assert styles[texts.BTN_TICKETS] == "success"
    assert styles[texts.BTN_AI] == "success"
    assert styles[common.BTN_BACK] == "danger"
    await tg.click(texts.BTN_TICKETS)
    styles = {b.text: b.style for b in tg.screen().buttons()}
    assert styles[texts.BTN_NEW_TICKET] == "success"
    assert styles[texts.BTN_MY_TICKETS] == "primary"
    assert len(tg.texts()) == 1  # every navigation edited the same message


def test_button_labels_fit():
    assert texts.BTN_DEPT_GENERAL == "سایر 💬"
    for name in dir(texts):
        if name.startswith("BTN_"):
            assert len(getattr(texts, name)) <= MAX_LABEL, name


async def test_priority_buttons_styles(tg):
    await open_tickets_menu(tg)
    await tg.click(texts.BTN_NEW_TICKET)
    await tg.click(texts.BTN_DEPT_GENERAL)
    styles = {b.text: b.style for b in tg.screen().buttons()}
    assert styles[texts.BTN_PRIO_URGENT] == "danger"
    for label in (texts.BTN_PRIO_HIGH, texts.BTN_PRIO_MEDIUM, texts.BTN_PRIO_LOW):
        assert styles[label] == "primary"
    assert styles[common.BTN_CANCEL] == "danger"


# ------------------------------------------------------------------------------------------- create


async def test_create_ticket_notifies_admin_pm_and_links(tg, session):
    await create_ticket(tg, subject="قطعی <b>سرویس</b> & تست")
    ticket = await get_ticket(session)
    assert ticket.user_id == tg.user_id
    assert ticket.priority == TicketPriority.URGENT.value
    assert ticket.status == TicketStatus.OPEN.value
    assert ticket.subject == "قطعی <b>سرویس</b> & تست"
    msgs = await messages_of(session)
    assert [(m.sender, m.text) for m in msgs] == [(Sender.USER.value, "سلام، سرویسم وصل نمیشه")]
    screen = tg.screen()
    assert "تیکت #1 ثبت شد" in screen.text
    assert "&lt;b&gt;سرویس&lt;/b&gt; &amp; تست" in screen.text
    # admin PM (no support group configured)
    note = last_with(tg, "تیکت جدید #1", ADMIN)
    assert "فوری" in note.text and "5001" in note.text and "&lt;b&gt;" in note.text
    assert "سلام، سرویسم وصل نمیشه" in note.text
    labels = note.labels()
    assert texts.BTN_ADMIN_REPLY in labels and texts.BTN_ADMIN_CLOSE in labels
    links = (await session.execute(select(TicketLink))).scalars().all()
    assert (ADMIN, note.message_id) in {(link.chat_id, link.message_id) for link in links}
    assert all(link.ticket_id == 1 for link in links)


async def test_create_ticket_form_validation_and_cancel(tg, session):
    await open_tickets_menu(tg)
    await tg.click(texts.BTN_NEW_TICKET)
    await tg.send("عمومی")  # typed instead of a department button
    assert texts.TICKET_DEPT_INVALID in tg.screen().text
    await tg.click(texts.BTN_DEPT_GENERAL)
    await tg.send("فوری")  # typed instead of a button
    assert texts.TICKET_PRIORITY_INVALID in tg.screen().text
    assert common.BTN_CANCEL in tg.screen().labels()
    await tg.click(texts.BTN_PRIO_LOW)
    await tg.send("x" * 101)
    assert "حداکثر می‌تواند 100" in tg.screen().text
    assert common.BTN_CANCEL in tg.screen().labels()
    await tg.send_photo()
    assert common.SEND_TEXT in tg.screen().text
    await tg.send("مشکل پرداخت")
    assert "مرحله 4 از 4" in tg.screen().text
    await tg.send_message_object(contact=Contact(phone_number="+100", first_name="x"))
    assert texts.TICKET_MESSAGE_INVALID in tg.screen().text
    await tg.click(common.BTN_CANCEL)
    assert texts.TICKETS_MENU in tg.screen().text
    assert (await session.execute(select(func.count()).select_from(Ticket))).scalar_one() == 0
    await tg.send("سلام")  # after cancel the text is not a ticket message
    assert (await session.execute(select(func.count()).select_from(Ticket))).scalar_one() == 0


async def test_create_ticket_with_photo_in_support_group(tg, app, session):
    await app.settings.set(K.SUPPORT_CHAT_ID, GROUP)
    await open_tickets_menu(tg)
    await tg.click(texts.BTN_NEW_TICKET)
    await tg.click(texts.BTN_DEPT_WALLET)
    await tg.click(texts.BTN_PRIO_HIGH)
    await tg.send("رسید پرداخت")
    await tg.send_photo("receipt-1", caption="این رسید من است")
    ticket = await get_ticket(session)
    assert ticket.priority == TicketPriority.HIGH.value
    assert ticket.department == "wallet"
    msg = (await messages_of(session))[0]
    assert msg.media_type == "photo" and msg.file_id == "receipt-1" and msg.text == "این رسید من است"
    copies = tg.sent(CopyMessage, chat_id=GROUP)
    assert len(copies) == 1
    assert "تیکت جدید #1" in copies[0].caption and "این رسید من است" in copies[0].caption
    assert copies[0].from_chat_id == tg.user_id
    assert not tg.sent(TEXT_METHODS, chat_id=ADMIN)  # the group replaces the admins' PMs


# ------------------------------------------------------------------------------------------- threads


async def test_threaded_conversation_in_support_group(tg, admin, app, session):
    await app.settings.set(K.SUPPORT_CHAT_ID, GROUP)
    await create_ticket(tg)
    notification = last_with(tg, "تیکت جدید #1", GROUP)

    # admin replies (Telegram Reply) in the support group
    await admin.send("لطفاً اپلیکیشن را آپدیت کنید <ok>", chat_id=GROUP, reply_to=notification)
    ticket = await get_ticket(session)
    assert ticket.status == TicketStatus.ANSWERED.value
    delivered = last_with(tg, "پاسخ پشتیبانی — تیکت #1", tg.user_id)
    assert "لطفاً اپلیکیشن را آپدیت کنید &lt;ok&gt;" in delivered.text
    assert texts.BTN_TICKET_ANSWER in delivered.labels()
    assert "پاسخ برای کاربر ارسال شد" in tg.texts(GROUP)[-1]
    msgs = await messages_of(session)
    assert msgs[-1].sender == Sender.ADMIN.value and msgs[-1].sender_id == ADMIN

    # the user replies to the delivered answer -> appended, reopened, forwarded as a reply in the group
    before = len(tg.sent(TEXT_METHODS, chat_id=GROUP))
    await tg.send("هنوز وصل نمیشه", reply_to=delivered)
    ticket = await get_ticket(session)
    assert ticket.status == TicketStatus.OPEN.value
    msgs = await messages_of(session)
    assert msgs[-1].sender == Sender.USER.value and msgs[-1].text == "هنوز وصل نمیشه"
    forwarded = tg.sent(TEXT_METHODS, chat_id=GROUP)[before:]
    assert len(forwarded) == 1
    assert "پیام جدید کاربر — تیکت #1" in msg_text(forwarded[0]) and "هنوز وصل نمیشه" in msg_text(forwarded[0])
    assert forwarded[0].reply_parameters is not None  # threaded under the previous admin-side message
    assert "تیکت #1" in tg.texts()[-1]  # short confirmation to the user

    # the admin can reply to the follow-up too (any linked message)
    followup = last_with(tg, "پیام جدید کاربر", GROUP)
    await admin.send("بررسی شد ✅", chat_id=GROUP, reply_to=followup)
    assert "بررسی شد" in tg.texts()[-1]
    assert (await get_ticket(session)).status == TicketStatus.ANSWERED.value


async def test_threaded_reply_goes_to_the_right_ticket_only(tg, admin, app, session):
    await app.settings.set(K.SUPPORT_CHAT_ID, GROUP)
    other = tg.as_user(5002, first_name="Sara", username="sara")
    await create_ticket(tg, subject="تیکت علی")
    await create_ticket(other, subject="تیکت سارا", body="سلام از سارا")
    note_sara = last_with(tg, "تیکت سارا", GROUP)
    await admin.send("جواب سارا", chat_id=GROUP, reply_to=note_sara)
    assert any("جواب سارا" in t for t in tg.texts(5002))
    assert not any("جواب سارا" in t for t in tg.texts(tg.user_id))
    assert [m.text for m in await messages_of(session, 1)] == ["سلام، سرویسم وصل نمیشه"]
    assert [m.text for m in await messages_of(session, 2)][-1] == "جواب سارا"

    # Ali replies to a message id that belongs to Sara's chat: not linked in Ali's chat -> ignored
    delivered_to_sara = last_with(tg, "جواب سارا", 5002)
    await tg.send("نفوذ", reply_to=delivered_to_sara)
    assert all(m.text != "نفوذ" for m in await messages_of(session, 1) + await messages_of(session, 2))

    # a normal admin chat message (not a reply) is ignored, no catch-all in the group
    count = (await session.execute(select(func.count()).select_from(TicketMessage))).scalar_one()
    await admin.send("سلام بچه‌ها", chat_id=GROUP)
    assert (await session.execute(select(func.count()).select_from(TicketMessage))).scalar_one() == count


async def test_non_admin_in_group_cannot_reply(tg, app, session):
    await app.settings.set(K.SUPPORT_CHAT_ID, GROUP)
    await create_ticket(tg)
    notification = last_with(tg, "تیکت جدید #1", GROUP)
    stranger = tg.as_user(7777, first_name="Mallory")
    await stranger.send("من ادمین نیستم", chat_id=GROUP, reply_to=notification)
    assert len(await messages_of(session)) == 1
    assert not any("من ادمین نیستم" in t for t in tg.texts())


async def test_admin_media_reply_is_copied(tg, admin, app, session):
    await app.settings.set(K.SUPPORT_CHAT_ID, GROUP)
    await create_ticket(tg)
    notification = last_with(tg, "تیکت جدید #1", GROUP)
    await admin.send_photo("guide-photo", caption="این تنظیمات را انجام دهید", chat_id=GROUP, reply_to=notification)
    copies = tg.sent(CopyMessage, chat_id=tg.user_id)
    assert len(copies) == 1
    assert copies[0].from_chat_id == GROUP
    assert "پاسخ پشتیبانی — تیکت #1" in copies[0].caption and "این تنظیمات" in copies[0].caption
    msg = (await messages_of(session))[-1]
    assert msg.media_type == "photo" and msg.file_id == "guide-photo"
    # the copied message is linked in the user's chat: the user can reply to it
    copied = tg.session.chat_messages(tg.user_id)[-1]
    link = await session.get(TicketLink, (tg.user_id, copied.message_id))
    assert link is not None and link.ticket_id == 1


async def test_button_reply_from_group_notification(tg, admin, app, session):
    await app.settings.set(K.SUPPORT_CHAT_ID, GROUP)
    await create_ticket(tg)
    await admin.click(texts.BTN_ADMIN_REPLY, chat_id=GROUP)
    prompt = last_with(tg, "پاسخ به تیکت #1", GROUP)
    assert common.BTN_CANCEL in prompt.labels()
    await admin.send("سلام، مشکل برطرف شد", chat_id=GROUP)
    assert prompt.deleted
    assert "سلام، مشکل برطرف شد" in tg.texts()[-1]
    assert (await get_ticket(session)).status == TicketStatus.ANSWERED.value
    # state cleared: the next group message is not a ticket reply
    await admin.send("پیام عادی", chat_id=GROUP)
    assert not any("پیام عادی" in t for t in tg.texts())


async def test_button_reply_cancel(tg, admin, app, session):
    await app.settings.set(K.SUPPORT_CHAT_ID, GROUP)
    await create_ticket(tg)
    await admin.click(texts.BTN_ADMIN_REPLY, chat_id=GROUP)
    prompt = last_with(tg, "پاسخ به تیکت #1", GROUP)
    await admin.click(common.BTN_CANCEL, chat_id=GROUP)
    assert prompt.deleted
    await admin.send("بعد از لغو", chat_id=GROUP)
    assert len(await messages_of(session)) == 1


async def test_close_from_notification_and_reopen(tg, admin, app, session):
    await app.settings.set(K.SUPPORT_CHAT_ID, GROUP)
    await create_ticket(tg)
    notification = last_with(tg, "تیکت جدید #1", GROUP)
    await admin.click(texts.BTN_ADMIN_CLOSE, chat_id=GROUP)
    ticket = await get_ticket(session)
    assert ticket.status == TicketStatus.CLOSED.value and ticket.closed_at is not None
    assert texts.BTN_ADMIN_REOPEN in notification.labels()
    assert any("توسط پشتیبانی بسته شد" in t for t in tg.texts())
    # double click on an old close button
    await admin.click_data(AtCB(action="close", id=1, src="n"), message=notification, chat_id=GROUP)
    assert texts.TICKET_ALREADY_CLOSED in admin.alerts()
    # replying to a closed ticket is refused
    await admin.send("جواب دیرهنگام", chat_id=GROUP, reply_to=notification)
    assert "بسته است" in tg.texts(GROUP)[-1]
    assert not any("جواب دیرهنگام" in t for t in tg.texts())
    # reopen
    await admin.click(texts.BTN_ADMIN_REOPEN, chat_id=GROUP)
    assert (await get_ticket(session)).status == TicketStatus.OPEN.value
    assert any("دوباره باز شد" in t for t in tg.texts())


# ------------------------------------------------------------------------------------------- user screens


async def test_user_list_view_message_and_close(tg, admin, session):
    await create_ticket(tg)
    await open_tickets_menu(tg)
    await tg.click(texts.BTN_MY_TICKETS)
    assert texts.TICKETS_LIST in tg.screen().text
    await tg.click("#1")
    view = tg.screen().text
    assert "تیکت #1" in view and "فوری" in view and "در انتظار پاسخ" in view
    assert "سلام، سرویسم وصل نمیشه" in view and texts.SENDER_USER_SELF in view

    # follow-up through the form
    await tg.click(texts.BTN_TICKET_SEND)
    assert common.BTN_CANCEL in tg.screen().labels()
    await tg.send("توضیح بیشتر")
    assert "پیام شما ثبت شد" in tg.screen().text
    assert (await messages_of(session))[-1].text == "توضیح بیشتر"
    assert any("پیام جدید کاربر — تیکت #1" in t for t in tg.texts(ADMIN))

    # close with confirmation
    await tg.click(texts.BTN_TICKET_VIEW)
    await tg.click(texts.BTN_TICKET_CLOSE)
    assert "مطمئن" in tg.screen().text
    await tg.click(texts.BTN_TICKET_CLOSE_CONFIRM)
    assert (await get_ticket(session)).status == TicketStatus.CLOSED.value
    assert "بسته شد" in tg.screen().text
    assert any("کاربر تیکت #1 را بست" in t for t in tg.texts(ADMIN))
    msgs = await messages_of(session)
    assert msgs[-1].sender == Sender.SYSTEM.value
    # second confirmation click (double click) does nothing more
    await tg.click_data(TkCB(action="close_ok", id=1))
    assert texts.TICKET_ALREADY_CLOSED in tg.alerts()


async def test_user_reply_to_closed_ticket_is_refused(tg, admin, session):
    await create_ticket(tg)
    note = last_with(tg, "تیکت جدید #1", ADMIN)
    await admin.send("جواب", chat_id=ADMIN, reply_to=note)
    delivered = last_with(tg, "پاسخ پشتیبانی", tg.user_id)
    await svc.close_ticket(session, 1, by_user=False)
    await session.commit()
    await tg.send("سلام دوباره", reply_to=delivered)
    assert "بسته شده" in tg.texts()[-1]
    assert texts.BTN_NEW_TICKET in tg.screen().labels()
    assert all(m.text != "سلام دوباره" for m in await messages_of(session))


async def test_delivered_answer_buttons_keep_the_thread_message(tg, admin, session):
    await create_ticket(tg)
    note = last_with(tg, "تیکت جدید #1", ADMIN)
    await admin.send("پاسخ اول", chat_id=ADMIN, reply_to=note)
    delivered = last_with(tg, "پاسخ اول", tg.user_id)
    await tg.click(texts.BTN_TICKET_VIEW)
    assert not delivered.deleted and "پاسخ اول" in delivered.text
    assert "تیکت #1" in tg.screen().text and tg.screen().message_id != delivered.message_id
    await tg.click(texts.BTN_TICKET_ANSWER)
    await tg.send("پیام از طریق دکمه")
    assert (await messages_of(session))[-1].text == "پیام از طریق دکمه"


async def test_open_ticket_limit(tg, session):
    await make_user(session, tg.user_id)
    for i in range(3):
        await svc.create_ticket(
            session, user_id=tg.user_id, subject=f"t{i}", priority="low", content=svc.content_from_text("x")
        )
    await session.commit()
    await open_tickets_menu(tg)
    await tg.click(texts.BTN_NEW_TICKET)
    assert "سقف تیکت‌های باز" in tg.screen().text
    # closing one frees a slot
    await svc.close_ticket(session, 1, by_user=True)
    await session.commit()
    await tg.click(common.BTN_BACK)
    await tg.click(texts.BTN_NEW_TICKET)
    assert "مرحله 1 از 4" in tg.screen().text


async def test_ownership_checks(tg, session):
    await create_ticket(tg)
    other = tg.as_user(5002, first_name="Eve")
    await other.send("/start")
    await other.click_data(TkCB(action="view", id=1))
    await other.click_data(TkCB(action="msg", id=1))
    await other.click_data(TkCB(action="close_ok", id=1))
    assert other.alerts().count(texts.TICKET_NOT_FOUND) == 3
    assert (await get_ticket(session)).status == TicketStatus.OPEN.value
    assert "تیکت #1" not in other.screen().text
    # a regular user cannot open the admin ticket panel
    await other.click_data(AdminCB(section="tickets"))
    assert "مدیریت تیکت‌ها" not in (other.screen().text or "")
    await other.click_data(AtCB(action="close", id=1))
    assert (await get_ticket(session)).status == TicketStatus.OPEN.value


# ------------------------------------------------------------------------------------------- admin panel


async def test_admin_panel_lists_by_priority_and_age(admin, session):
    await make_user(session, 5001)
    now = datetime.now(timezone.utc)
    for subject, priority, age in (("کم قدیمی", "low", 50), ("فوری جدید", "urgent", 1), ("متوسط", "medium", 10), ("فوری قدیمی", "urgent", 20)):
        ticket, _ = await svc.create_ticket(
            session, user_id=5001, subject=subject, priority=priority, content=svc.content_from_text("x"), limit=None
        )
        ticket.created_at = now - timedelta(minutes=age)
    answered, _ = await svc.create_ticket(session, user_id=5001, subject="پاسخ‌داده", priority="high", content=svc.content_from_text("y"), limit=None)
    answered.status = TicketStatus.ANSWERED.value
    await session.commit()

    await admin.send("/start")
    await admin.click_data(AdminCB(section="tickets"))
    screen = admin.screen()
    assert "در انتظار پاسخ: <b>4</b>" in screen.text and "پاسخ داده شده: <b>1</b>" in screen.text
    ticket_labels = [label for label in screen.labels() if "#" in label]
    assert [label.split("• ")[1] for label in ticket_labels] == ["فوری قدیمی", "فوری جدید", "متوسط", "کم قدیمی"]
    await admin.click(texts.BTN_FILTER_ANSWERED)
    assert any("پاسخ‌داده" in label for label in admin.screen().labels())
    await admin.click(texts.BTN_FILTER_CLOSED)
    assert texts.ADMIN_TICKETS_EMPTY.strip() in admin.screen().text


async def test_admin_panel_reply_close_reopen(tg, admin, session):
    await create_ticket(tg)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="tickets"))
    await admin.click("#1")
    view = admin.screen().text
    assert "تیکت #1" in view and "سلام، سرویسم وصل نمیشه" in view and "Ali" in view
    await admin.click(texts.BTN_ADMIN_REPLY)
    assert common.BTN_CANCEL in admin.screen().labels()
    await admin.send_message_object(sticker=None, contact=Contact(phone_number="1", first_name="x"))
    assert texts.ADMIN_UNSUPPORTED in admin.screen().text
    await admin.send("پاسخ از پنل")
    assert texts.ADMIN_NOTICE_SENT.strip() in admin.screen().text
    assert "پاسخ از پنل" in tg.texts()[-1]
    assert (await get_ticket(session)).status == TicketStatus.ANSWERED.value
    await admin.click(texts.BTN_ADMIN_CLOSE)
    assert (await get_ticket(session)).status == TicketStatus.CLOSED.value
    assert texts.BTN_ADMIN_REOPEN in admin.screen().labels()
    assert any("توسط پشتیبانی بسته شد" in t for t in tg.texts())
    await admin.click(texts.BTN_ADMIN_REOPEN)
    assert (await get_ticket(session)).status == TicketStatus.OPEN.value
    assert texts.BTN_ADMIN_REPLY in admin.screen().labels()


async def test_admin_panel_reply_cancel(tg, admin, session):
    await create_ticket(tg)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="tickets"))
    await admin.click("#1")
    await admin.click(texts.BTN_ADMIN_REPLY)
    await admin.click(common.BTN_CANCEL)
    assert "تیکت #1" in admin.screen().text
    await admin.send("این نباید ارسال شود")
    assert len(await messages_of(session)) == 1


async def test_long_message_is_split_for_admins(tg, session):
    await open_tickets_menu(tg)
    await tg.click(texts.BTN_NEW_TICKET)
    await tg.click(texts.BTN_DEPT_GENERAL)
    await tg.click(texts.BTN_PRIO_MEDIUM)
    await tg.send("پیام طولانی")
    await tg.send("الف " * 1500)  # 6000 characters
    sent = tg.sent(TEXT_METHODS, chat_id=ADMIN)
    assert len(sent) >= 3  # header + body chunks
    assert all(len(msg_text(m)) <= 4096 for m in sent)
    links = (await session.execute(select(func.count()).select_from(TicketLink).where(TicketLink.chat_id == ADMIN))).scalar_one()
    assert links == len(sent)


async def test_menu_entry_points(tg):
    await tg.click_data(MenuCB(action="support"))
    assert texts.BTN_TICKETS in tg.screen().labels()
    assert texts.BTN_AI in tg.screen().labels()


async def test_departments_follow_active_bot_sections_and_show_in_ticket(tg, admin, app, session):
    from app.db.enums import ProductKind
    from tests.factories import make_category, make_product

    # Turn off VPN, test, VPS, reseller and domain; leave wallet/referral/general on and add virtual product
    await app.settings.set(K.MENU_DISABLED, ["vpn", "test", "vps", "reseller"])
    await app.settings.set(K.DOMAIN_ENABLED, False)
    cat = await make_category(session, ProductKind.VIRTUAL, title="هوش مصنوعی")
    await make_product(session, ProductKind.VIRTUAL, title="Plus", price=200_000, category_id=cat.id)
    await session.commit()

    await open_tickets_menu(tg)
    await tg.click(texts.BTN_NEW_TICKET)
    labels = tg.screen().labels()
    assert texts.BTN_DEPT_VPN not in labels
    assert texts.BTN_DEPT_VPS not in labels
    assert texts.BTN_DEPT_RESELLER not in labels
    assert texts.BTN_DEPT_DOMAIN not in labels
    assert texts.BTN_DEPT_VIRTUAL in labels
    assert texts.BTN_DEPT_WALLET in labels
    assert texts.BTN_DEPT_GENERAL in labels

    # Stale/disabled department callback is rejected
    await tg.click_data(TkCB(action="dept", arg="vpn"))
    assert texts.TICKET_DEPT_INVALID in tg.screen().text

    # Select virtual services department and complete the ticket
    await tg.click(texts.BTN_DEPT_VIRTUAL)
    assert texts.BTN_DEPT_VIRTUAL in tg.screen().text
    await tg.click(texts.BTN_PRIO_HIGH)
    await tg.send("سوال درباره خدمات مجازی")
    await tg.send("کی فعال میشه؟")

    ticket = await get_ticket(session)
    assert ticket.department == "virtual"
    assert texts.BTN_DEPT_VIRTUAL in tg.screen().text

    # User view, admin notification, and admin view all show the department
    note = last_with(tg, "تیکت جدید #1", ADMIN)
    assert texts.BTN_DEPT_VIRTUAL in note.text

    await tg.click(texts.BTN_TICKET_VIEW)
    assert texts.BTN_DEPT_VIRTUAL in tg.screen().text

    await admin.send("/start")
    await admin.click_data(AdminCB(section="tickets"))
    await admin.click("#1")
    assert texts.BTN_DEPT_VIRTUAL in admin.screen().text
