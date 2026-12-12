"""Feature F: admin home, statistics and the users section (list, card, balance, ban, test reset, message)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import CopyMessage, SendMessage

from tests.tg import TEXT_METHODS, msg_text
from aiogram.types import MessageOriginHiddenUser, MessageOriginUser, User as TgUser
from sqlalchemy import func, select

from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod, ProductKind, ServiceStatus, TicketStatus
from app.db.models import Admin, Invoice, Ticket, User, WalletTransaction
from app.keyboards.admin import StatsCB, UserCB
from app.keyboards.common import AdminCB, AdminListCB
from app.services import wallet
from app.texts import admin as t
from app.texts import common
from app.ui.buttons import MAX_LABEL
from app.ui.emoji import normalize_label
from tests.factories import make_service, make_user


async def _paid(session, user_id: int, kind: InvoiceKind, amount: int, **fields) -> Invoice:
    invoice = await wallet.create_invoice(
        session,
        user_id=user_id,
        kind=kind,
        method=PaymentMethod.WALLET if kind != InvoiceKind.TOPUP else PaymentMethod.CARD,
        amount=amount,
        status=InvoiceStatus.PAID,
        **fields,
    )
    await session.commit()
    return invoice


async def _refresh(session, obj):
    await session.refresh(obj)
    return obj


# ---------------------------------------------------------------- texts / keyboards sanity


def test_admin_button_labels_are_short_and_unique():
    seen: dict[str, str] = {}
    for name in dir(t):
        if not name.startswith("BTN_"):
            continue
        value = getattr(t, name)
        assert len(value) <= MAX_LABEL, name
        key = normalize_label(value)
        assert key and key not in seen, (name, seen.get(key))
        seen[key] = name
    for name in dir(common):
        if name.startswith("BTN_"):
            assert normalize_label(getattr(common, name)) not in seen, name


def test_callback_data_fits():
    from app.keyboards.admin import ThemeCB

    assert len(ThemeCB(action="qr_sub_default", key="0123456789", group="admin_reseller", page=99, style="primary").pack().encode()) <= 64
    assert len(AdminListCB(what="user", id=9_999_999_999, f="balance", page=999).pack().encode()) <= 64


# ---------------------------------------------------------------- home / access


async def test_admin_home_counters(admin, session):
    await make_user(session, 7001)
    await make_service(session, 7001, ProductKind.VPS, status=ServiceStatus.PENDING)
    await _paid(session, 7001, InvoiceKind.TOPUP, 70_000)
    await wallet.create_invoice(
        session, user_id=7001, kind=InvoiceKind.TOPUP, method=PaymentMethod.CARD, amount=10_000, status=InvoiceStatus.REVIEW
    )
    session.add(Ticket(user_id=7001, subject="مشکل", priority="high", status=TicketStatus.OPEN.value))
    await session.commit()
    await admin.send("/admin")
    screen = admin.screen()
    assert "پنل مدیریت SpeedVipBot" in screen.text
    assert "رسیدهای در انتظار بررسی: <b>1</b>" in screen.text
    assert "تیکت‌های باز: <b>1</b>" in screen.text
    assert "سفارش‌های در انتظار تحویل: <b>1</b>" in screen.text
    assert "70,000 تومان" in screen.text
    labels = screen.labels()
    for label in (t.BTN_STATS, t.BTN_USERS, t.BTN_DATA, t.BTN_BACKUP, t.BTN_THEME, t.BTN_ADMINS, t.BTN_BOT_MENU):
        assert label in labels
    data = {b.text: b.callback_data for b in screen.buttons()}
    assert data[t.BTN_DATA] == AdminCB(section="data").pack()
    assert data[t.BTN_BACKUP] == AdminCB(section="backup").pack()
    assert {b.style for b in screen.buttons() if b.text == t.BTN_BOT_MENU} == {"danger"}


async def test_admin_home_from_main_menu_and_back(admin):
    await admin.send("/start")
    await admin.click(common.BTN_ADMIN)
    assert "پنل مدیریت" in admin.screen().text
    await admin.click(t.BTN_BOT_MENU)
    assert common.BTN_WALLET in admin.screen().labels()


async def test_non_admin_is_refused(tg):
    await tg.send("/admin")
    assert common.BTN_WALLET in tg.screen().labels()  # fell through to the main menu
    assert not any("پنل مدیریت" in text for text in tg.texts())
    for data in (AdminCB(section="home"), AdminCB(section="users"), StatsCB(period="all"), AdminListCB(what="user", id=tg.user_id)):
        await tg.click_data(data)
        assert "پنل مدیریت" not in tg.screen().text and "اطلاعات کامل کاربر" not in tg.screen().text
        assert common.BTN_WALLET in tg.screen().labels()


# ---------------------------------------------------------------- stats


async def test_stats_periods(admin, session):
    await make_user(session, 7001)
    await make_user(session, 7002, referred_by=7001)
    old = await make_user(session, 7003, balance=5_000)
    old.created_at = datetime.now(timezone.utc) - timedelta(days=20)
    old.last_seen_at = old.created_at
    await session.commit()
    vpn = await make_service(session, 7001, ProductKind.VPN)
    await make_service(session, 7002, ProductKind.VPS)
    await _paid(session, 7001, InvoiceKind.TOPUP, 100_000)
    await _paid(session, 7001, InvoiceKind.PURCHASE, 80_000, service_id=vpn.id)
    await _paid(session, 7001, InvoiceKind.RENEWAL, 40_000, service_id=vpn.id)
    await _paid(session, 7001, InvoiceKind.REFERRAL, 8_000)
    old_invoice = await _paid(session, 7003, InvoiceKind.TOPUP, 500_000)
    old_invoice.paid_at = datetime.now(timezone.utc) - timedelta(days=20)
    await session.commit()

    await admin.send("/admin")
    await admin.click(t.BTN_STATS)
    text = admin.screen().text
    assert "آمار ربات — امروز" in text
    assert "100,000 تومان" in text and "500,000" not in text
    assert "VPN: خرید <b>1</b> (80,000 تومان) • تمدید <b>1</b> (40,000 تومان)" in text
    assert "جمع کل: <b>120,000 تومان</b>" in text
    assert "پورسانت زیرمجموعه‌ها: <b>1</b> مورد — 8,000 تومان" in text
    assert f"{t.BTN_PERIOD_TODAY} ✅" in admin.screen().labels()

    await admin.click(t.BTN_PERIOD_MONTH)
    text = admin.screen().text
    assert "30 روز اخیر" in text and "<b>2</b> مورد — 600,000 تومان" in text
    assert f"{t.BTN_PERIOD_MONTH} ✅" in admin.screen().labels()
    await admin.click(t.BTN_PERIOD_ALL)
    assert "از ابتدا تاکنون" in admin.screen().text
    assert "سرور مجازی: <b>1</b>" in admin.screen().text
    await admin.click(common.BTN_BACK)
    assert "پنل مدیریت" in admin.screen().text


# ---------------------------------------------------------------- users list / search / card


async def test_users_list_filters_and_pagination(admin, session):
    now = datetime.now(timezone.utc)
    for i in range(23):
        user = await make_user(session, 8000 + i, full_name=f"کاربر {i}")
        user.created_at = now - timedelta(days=30, minutes=i)
    await session.commit()
    rich = await make_user(session, 8100, balance=10_000, full_name="پولدار")
    banned = await make_user(session, 8101, is_banned=True, full_name="مسدود")
    buyer = await make_user(session, 8102, full_name="خریدار")
    await make_service(session, buyer.id)
    payer = await make_user(session, 8103, full_name="شارژکننده")
    await _paid(session, payer.id, InvoiceKind.TOPUP, 50_000)

    await admin.send("/admin")
    await admin.click(t.BTN_USERS)
    await admin.click(t.BTN_USER_LIST)
    screen = admin.screen()
    assert "همه: <b>28</b>" in screen.text  # 27 + the admin
    assert "خریدار: <b>2</b>" in screen.text
    assert "دارای موجودی: <b>1</b>" in screen.text
    assert "مسدود: <b>1</b>" in screen.text
    assert "صفحه 1 از 3" in screen.text
    assert f"{t.BTN_FILTER_ALL} ✅" in screen.labels()
    user_buttons = [b for b in screen.buttons() if b.callback_data.startswith("al:user:")]
    assert len(user_buttons) == 10
    await admin.click(common.BTN_NEXT)
    await admin.click(common.BTN_NEXT)
    assert "صفحه 3 از 3" in admin.screen().text
    assert common.BTN_NEXT not in admin.screen().labels()

    await admin.click(t.BTN_FILTER_BANNED)
    screen = admin.screen()
    assert f"{t.BTN_FILTER_BANNED} ✅" in screen.labels()
    assert [b.text for b in screen.buttons() if b.callback_data.startswith("al:user:")] == ["مسدود • 8101 ⛔️"]
    await admin.click(t.BTN_FILTER_BUYERS)
    ids = {b.callback_data for b in admin.screen().buttons() if b.callback_data.startswith("al:user:")}
    assert ids == {AdminListCB(what="user", id=8102, f="buyers").pack(), AdminListCB(what="user", id=8103, f="buyers").pack()}
    await admin.click(t.BTN_FILTER_BALANCE)
    assert "پولدار" in " ".join(admin.screen().labels())
    await admin.click(t.BTN_FILTER_TODAY)
    today_ids = [b.callback_data for b in admin.screen().buttons() if b.callback_data.startswith("al:user:")]
    assert len(today_ids) == 5  # rich, banned, buyer, payer + admin
    await admin.click(t.BTN_FILTER_WEEK)
    assert "عضوهای این هفته" in admin.screen().text

    # open a card from the filtered list; its back button returns to the same filter/page
    await admin.click(t.BTN_FILTER_BANNED)
    await admin.click("مسدود • 8101")
    assert "اطلاعات کامل کاربر" in admin.screen().text
    await admin.click(t.BTN_USERS_BACK)
    assert f"{t.BTN_FILTER_BANNED} ✅" in admin.screen().labels()
    assert rich.balance == 10_000 and banned.is_banned


async def test_user_card_is_complete_with_links(admin, session):
    await make_user(session, 7001, full_name="Inviter")
    target = await make_user(session, 7002, balance=25_000, referred_by=7001, username="target", test_used=True, referral_earned=3_000)
    await make_user(session, 7003, referred_by=7002)
    service = await make_service(session, 7002, ProductKind.VPN, status=ServiceStatus.ACTIVE)
    await make_service(session, 7002, ProductKind.VPS, status=ServiceStatus.PENDING)
    await _paid(session, 7002, InvoiceKind.TOPUP, 60_000)
    await _paid(session, 7002, InvoiceKind.PURCHASE, 35_000, service_id=service.id)
    session.add(Ticket(user_id=7002, subject="x", priority="low", status=TicketStatus.ANSWERED.value))
    session.add(Ticket(user_id=7002, subject="y", priority="low", status=TicketStatus.CLOSED.value))
    await session.commit()

    await admin.send("/admin")
    await admin.click_data(AdminListCB(what="user", id=target.id))
    text = admin.screen().text
    for part in (
        "<code>7002</code>",
        "@target",
        "25,000 تومان",
        "مجموع شارژ کیف پول: 60,000 تومان (1 مورد)",
        "مجموع خرید و تمدید: 35,000 تومان (1 مورد)",
        "Inviter",
        "تعداد زیرمجموعه‌ها: <b>1</b>",
        "3,000 تومان",
        "کل: 2",
        "✅ فعال: <b>1</b>",
        "⏳ در انتظار: <b>1</b>",
        "اکانت تست: استفاده شده",
        "تیکت‌های باز: <b>1</b>",
        t.USER_ROLE_USER,
    ):
        assert part in text, part
    data = {b.text: b.callback_data for b in admin.screen().buttons()}
    assert data[t.BTN_USER_ORDERS] == AdminListCB(what="orders", id=7002).pack()
    assert data[t.BTN_USER_INVOICES] == AdminListCB(what="invoices", id=7002).pack()
    assert data[t.BTN_USER_TX] == AdminListCB(what="tx", id=7002).pack()
    for label in (t.BTN_BALANCE_ADD, t.BTN_BALANCE_SUB, t.BTN_BAN, t.BTN_RESET_TEST, t.BTN_USER_MESSAGE):
        assert label in data

    await admin.click_data(AdminListCB(what="user", id=1000))
    assert t.USER_ROLE_SUPER in admin.screen().text
    await admin.click_data(AdminListCB(what="user", id=424242))
    assert common.NOT_FOUND in admin.alerts()


async def test_user_search_by_id_username_and_forward(admin, session):
    await make_user(session, 7002, username="Target_User", full_name="هدف")
    await admin.send("/admin")
    await admin.click(t.BTN_USERS)
    await admin.click(t.BTN_USER_SEARCH)
    await admin.send("abc def")
    assert t.USER_REF_INVALID in admin.screen().text
    await admin.send("999999")
    assert t.USER_NOT_FOUND in admin.screen().text
    await admin.send("7002")
    assert "اطلاعات کامل کاربر" in admin.screen().text and "هدف" in admin.screen().text

    await admin.click(t.BTN_USERS_BACK)
    await admin.click(t.BTN_USER_SEARCH)
    await admin.send("@target_user")
    assert "<code>7002</code>" in admin.screen().text

    await admin.click(t.BTN_USERS_BACK)
    await admin.click(t.BTN_USER_SEARCH)
    hidden = MessageOriginHiddenUser(date=datetime.now(timezone.utc), sender_user_name="Hidden")
    await admin.send_message_object(text="hi", forward_origin=hidden)
    assert t.USER_HIDDEN_FORWARD in admin.screen().text
    origin = MessageOriginUser(date=datetime.now(timezone.utc), sender_user=TgUser(id=7002, is_bot=False, first_name="T"))
    await admin.send_message_object(text="hello", forward_origin=origin)
    assert "<code>7002</code>" in admin.screen().text

    await admin.click(t.BTN_USERS_BACK)
    await admin.click(t.BTN_USER_SEARCH)
    await admin.click(common.BTN_CANCEL)
    assert common.CANCELLED in admin.alerts()
    assert "مدیریت کاربران" in admin.screen().text


# ---------------------------------------------------------------- balance +/-


async def test_balance_increase_flow(admin, session, mock_session):
    await make_user(session, 7002, balance=10_000)
    await admin.send("/admin")
    await admin.click_data(AdminListCB(what="user", id=7002))
    await admin.click(t.BTN_BALANCE_ADD)
    await admin.send("abc")
    assert t.AMOUNT_INVALID in admin.screen().text
    await admin.send("-5")
    assert t.AMOUNT_INVALID in admin.screen().text
    await admin.send("۵۰٬۰۰۰")
    assert "توضیحات (اختیاری)" in admin.screen().text
    await admin.send("جبران قطعی")
    screen = admin.screen()
    assert "موجودی پس از تغییر: <b>60,000 تومان</b>" in screen.text
    await admin.click(common.BTN_CONFIRM)
    assert "موجودی کاربر به‌روزرسانی شد" in admin.screen().text

    user = await _refresh(session, await session.get(User, 7002))
    assert user.balance == 60_000
    entry = (await session.execute(select(WalletTransaction).where(WalletTransaction.user_id == 7002))).scalar_one()
    assert entry.amount == 50_000 and entry.created_by == 1000 and entry.balance_after == 60_000
    invoice = (await session.execute(select(Invoice).where(Invoice.user_id == 7002))).scalar_one()
    assert invoice.kind == "admin" and invoice.method == "admin" and invoice.status == "paid" and invoice.reviewed_by == 1000
    notices = [msg_text(r) for r in admin.sent(TEXT_METHODS, chat_id=7002)]
    assert notices and "50,000 تومان" in notices[-1] and "جبران قطعی" in notices[-1] and invoice.code in notices[-1]

    # double click on the (already used) confirm button changes nothing
    confirm = UserCB(action="bal_ok", id=7002)
    await admin.click_data(confirm)
    assert t.FORM_EXPIRED in admin.alerts()
    user = await _refresh(session, user)
    assert user.balance == 60_000


async def test_balance_decrease_refuses_negative_and_skip_reason(admin, session):
    await make_user(session, 7002, balance=30_000)
    await admin.send("/admin")
    await admin.click_data(AdminListCB(what="user", id=7002))
    await admin.click(t.BTN_BALANCE_SUB)
    await admin.send("40000")
    assert "موجودی نمی‌تواند منفی شود" in admin.screen().text
    await admin.send("20000")
    await admin.click(common.BTN_SKIP)
    assert "موجودی پس از تغییر: <b>10,000 تومان</b>" in admin.screen().text
    # balance drops meanwhile -> refused at confirm time without changes
    user = await session.get(User, 7002)
    user.balance = 5_000
    await session.commit()
    await admin.click(common.BTN_CONFIRM)
    assert "کافی نیست" in admin.screen().text
    user = await _refresh(session, user)
    assert user.balance == 5_000
    assert (await session.execute(select(func.count()).select_from(Invoice))).scalar_one() == 0


async def test_balance_decrease_success_and_cancel(admin, session):
    await make_user(session, 7002, balance=30_000)
    await admin.send("/admin")
    await admin.click_data(AdminListCB(what="user", id=7002))
    await admin.click(t.BTN_BALANCE_SUB)
    await admin.click(common.BTN_CANCEL)
    assert "اطلاعات کامل کاربر" in admin.screen().text
    await admin.click(t.BTN_BALANCE_SUB)
    await admin.send("10000")
    await admin.click(common.BTN_SKIP)
    await admin.click(common.BTN_CONFIRM)
    user = await _refresh(session, await session.get(User, 7002))
    assert user.balance == 20_000
    entry = (await session.execute(select(WalletTransaction))).scalar_one()
    assert entry.amount == -10_000
    assert any("کسر شد" in msg_text(r) for r in admin.sent(TEXT_METHODS, chat_id=7002))


# ---------------------------------------------------------------- ban / test reset / message


async def test_ban_unban_and_admin_protection(admin, session, tg):
    await make_user(session, tg.user_id)
    await admin.send("/admin")
    await admin.click_data(AdminListCB(what="user", id=tg.user_id))
    await admin.click(t.BTN_BAN)
    assert "مسدود کردن کاربر" in admin.screen().text
    await admin.click(t.BTN_BAN_CONFIRM)
    assert t.USER_BANNED in admin.alerts()
    user = await _refresh(session, await session.get(User, tg.user_id))
    assert user.is_banned
    await tg.send("/start")
    assert common.BANNED in tg.texts()[-1]

    await admin.click(t.BTN_UNBAN)
    user = await _refresh(session, user)
    assert not user.is_banned
    assert any("دوباره فعال شد" in r.text for r in admin.sent(SendMessage, chat_id=tg.user_id))

    await make_user(session, 7777)
    session.add(Admin(user_id=7777))  # a panel admin cannot be banned either
    await session.commit()
    admin.dp["app"].invalidate_admins()
    await admin.click_data(UserCB(action="ban", id=7777))
    assert t.CANNOT_BAN_ADMIN in admin.alerts()
    await admin.click_data(UserCB(action="ban", id=1000))
    assert t.CANNOT_BAN_ADMIN in admin.alerts()
    await admin.click_data(UserCB(action="ban_ok", id=1000))
    me = await _refresh(session, await session.get(User, 1000))
    assert not me.is_banned


async def test_reset_test_account(admin, session):
    await make_user(session, 7002, test_used=False)
    await admin.send("/admin")
    await admin.click_data(AdminListCB(what="user", id=7002))
    await admin.click(t.BTN_RESET_TEST)
    assert t.TEST_NOT_USED in admin.alerts()
    user = await session.get(User, 7002)
    user.test_used = True
    await session.commit()
    await admin.click(t.BTN_RESET_TEST)
    assert t.TEST_RESET_DONE in admin.alerts()
    user = await _refresh(session, user)
    assert user.test_used is False


async def test_send_message_to_user(admin, session, mock_session):
    await make_user(session, 7002)
    await admin.send("/admin")
    await admin.click_data(AdminListCB(what="user", id=7002))
    await admin.click(t.BTN_USER_MESSAGE)
    await admin.send("سلام، سرویس شما تمدید شد")
    assert "پیش‌نمایش پیام" in admin.screen().text
    await admin.click(t.BTN_SEND)
    assert "پیام ارسال شد" in admin.screen().text
    sent = admin.sent(SendMessage, chat_id=7002)
    assert sent and sent[-1].text.startswith(t.USER_MSG_HEADER) and "تمدید شد" in sent[-1].text

    # media is copied with the header as caption
    await admin.click_data(AdminListCB(what="user", id=7002))
    await admin.click(t.BTN_USER_MESSAGE)
    await admin.send_photo("pic-1", caption="عکس")
    await admin.click(t.BTN_SEND)
    copies = admin.sent(CopyMessage, chat_id=7002)
    assert copies and copies[-1].caption.startswith(t.USER_MSG_HEADER)

    # a user who blocked the bot
    await admin.click_data(AdminListCB(what="user", id=7002))
    await admin.click(t.BTN_USER_MESSAGE)
    await admin.send("پیام دوم")
    mock_session.fail_with[SendMessage] = TelegramForbiddenError(method=None, message="Forbidden: bot was blocked by the user")
    await admin.click(t.BTN_SEND)
    assert t.USER_MSG_FAILED in admin.screen().text


async def test_forged_user_actions_need_admin(tg, session):
    await make_user(session, 7002, balance=1_000)
    await tg.send("/start")
    for action in ("add", "ban_ok", "reset_test", "msg_ok", "bal_ok"):
        await tg.click_data(UserCB(action=action, id=7002))
    user = await _refresh(session, await session.get(User, 7002))
    assert user.balance == 1_000 and not user.is_banned


# ---------------------------------------------------------------- manual invoice (bill a user)


async def test_bill_a_user_sends_a_payable_invoice(admin, session, tg, mock_session):
    """Admin issues a manual invoice; the user gets it with a pay button pre-filled with the amount."""
    from aiogram.methods import SendMessage
    from app.keyboards.common import TopupCB

    await make_user(session, 7002, balance=0)
    await admin.send("/admin")
    await admin.click_data(AdminListCB(what="user", id=7002))
    await admin.click(t.BTN_BILL)
    assert "صدور فاکتور" in admin.screen().text

    await admin.send("abc")
    assert t.BILL_BAD_AMOUNT in admin.screen().text
    await admin.send("250000")
    assert "توضیح" in admin.screen().text
    await admin.send("طراحی کانفیگ اختصاصی")

    # the admin is told it was sent
    assert "ارسال شد" in admin.texts()[-2] or "ارسال شد" in admin.texts()[-1]

    # the user received a message with the description and a pay button pre-filled with the amount
    to_user = [m for m in mock_session.requests if isinstance(m, TEXT_METHODS) and m.chat_id == 7002][-1]
    assert "طراحی کانفیگ اختصاصی" in msg_text(to_user) and "250,000" in msg_text(to_user)
    buttons = [b for row in to_user.reply_markup.inline_keyboard for b in row]
    paycb = TopupCB.unpack(buttons[0].callback_data)
    assert paycb.amount == 250000


async def test_bill_without_description_is_allowed(admin, session, mock_session):
    from aiogram.methods import SendMessage

    await make_user(session, 7002, balance=0)
    await admin.send("/admin")
    await admin.click_data(AdminListCB(what="user", id=7002))
    await admin.click(t.BTN_BILL)
    await admin.send("100000")
    await admin.send("-")   # skip the description
    to_user = [m for m in mock_session.requests if isinstance(m, TEXT_METHODS) and m.chat_id == 7002][-1]
    assert "100,000" in msg_text(to_user)
