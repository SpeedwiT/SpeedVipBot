"""Admin VPN products (feature B3): categories, plans, custom plan settings, test account settings."""

from __future__ import annotations

from datetime import datetime, timezone

from aiogram.methods import SendMessage
from aiogram.types import Chat, MessageOriginHiddenUser, MessageOriginUser
from aiogram.types import User as TgUser
from sqlalchemy import select

from app.db.enums import PanelType, ProductKind, ServiceStatus
from app.db.models import Category, Product, User, VpnAccount
from app.handlers.admin.vpn import is_emoji
from app.keyboards.admin_vpn import AvCatCB, AvFormCB, AvPlanCB, AvVpnCB
from app.keyboards.common import AdminCB
from app.services.settings import K
from app.texts import admin_vpn as t
from app.texts import common
from tests.factories import make_category, make_panel, make_product, make_service, make_user


async def categories(session) -> list[Category]:
    session.expunge_all()
    return list((await session.execute(select(Category).order_by(Category.sort_order, Category.id))).scalars().all())


async def plans(session) -> list[Product]:
    session.expunge_all()
    return list((await session.execute(select(Product).order_by(Product.id))).scalars().all())


def test_is_emoji():
    for good in ("🚀", "🎮", "🇩🇪", "1️⃣", "👨‍💻", "⭐️"):
        assert is_emoji(good), good
    for bad in ("abc", "a🚀", "12", "!!", "", "🚀 🚀", "سلام"):
        assert not is_emoji(bad), bad


async def test_vpn_home(admin, session):
    await make_category(session, title="A")
    await make_category(session, title="B", is_active=False)
    await admin.click_data(AdminCB(section="vpn"))
    text = admin.screen().text
    assert "محصولات VPN" in text and "<b>2</b> (فعال: 1)" in text
    labels = admin.screen().labels()
    for label in (t.BTN_CATEGORIES, t.BTN_PLANS, t.BTN_CUSTOM, t.BTN_TEST_ACCOUNT, common.BTN_BACK):
        assert label in labels
    assert admin.screen().find(common.BTN_BACK).style == "danger"


# ---------------------------------------------------------------- categories


async def test_add_category_full_flow(admin, session, app):
    panel = await make_panel(session, app, name="Germany")
    await make_panel(session, app, name="Off", is_active=False)
    await admin.click_data(AdminCB(section="vpn"))
    await admin.click(t.BTN_CATEGORIES)
    assert "هنوز هیچ دسته‌بندی" in admin.screen().text
    await admin.click(t.BTN_CAT_ADD)
    assert "مرحله 1 از 6" in admin.screen().text and common.BTN_CANCEL in admin.screen().labels()
    await admin.send("x" * 33)
    assert t.ERR_CAT_TITLE in admin.screen().text
    await admin.send("ویژه تانل")
    await admin.send("abc")
    assert t.ERR_ICON in admin.screen().text
    await admin.send("🚀")
    assert common.BTN_SKIP in admin.screen().labels()
    await admin.click(common.BTN_SKIP)  # description
    labels = admin.screen().labels()
    assert any("Germany" in label for label in labels) and not any("Off" in label for label in labels)
    assert t.BTN_NO_PANEL in labels
    await admin.send("Germany")  # typed on a button step
    assert t.USE_BUTTONS in admin.screen().text
    await admin.click("Germany")
    await admin.click(common.BTN_YES)  # test accounts
    await admin.click(common.BTN_NO)  # featured
    summary = admin.screen().text
    assert "تأیید اطلاعات دسته‌بندی" in summary and "ویژه تانل" in summary and "Germany" in summary
    assert t.BTN_CAT_SAVE in admin.screen().labels()
    await admin.click(t.BTN_CAT_SAVE)
    assert "📂 <b>ویژه تانل</b>" in admin.screen().text
    [category] = await categories(session)
    assert (category.kind, category.title, category.icon, category.description) == ("vpn", "ویژه تانل", "🚀", "")
    assert category.panel_id == panel.id and category.test_enabled and not category.is_featured
    assert category.is_active and category.sort_order == 0

    # second category: no panel, featured; it goes to the end of the list
    await admin.click_data(AvCatCB(action="add"))
    await admin.send("ویژه تانل")
    assert t.ERR_CAT_TITLE_TAKEN in admin.screen().text
    await admin.send("گیمینگ")
    await admin.click(common.BTN_SKIP)
    await admin.send("برای بازی با پینگ پایین")
    await admin.click(t.BTN_NO_PANEL)
    await admin.click(common.BTN_YES)
    await admin.click(common.BTN_YES)
    assert t.CAT_WARN_TEST_NO_PANEL.strip() in admin.screen().text  # warning on the summary
    await admin.click(t.BTN_CAT_SAVE)
    rows = await categories(session)
    assert [c.title for c in rows] == ["ویژه تانل", "گیمینگ"]
    assert rows[1].panel_id is None and rows[1].is_featured and rows[1].icon is None
    assert rows[1].description == "برای بازی با پینگ پایین" and rows[1].sort_order == 1

    # double click on save does not create a duplicate
    await admin.click_data(AvFormCB(action="save"))
    assert len(await categories(session)) == 2


async def test_add_category_cancel(admin, session):
    await admin.click_data(AvCatCB(action="add"))
    await admin.send("Temp")
    await admin.click(common.BTN_CANCEL)
    assert common.CANCELLED in admin.alerts()
    assert t.CATS_TITLE in admin.screen().text
    assert await categories(session) == []


async def test_category_edit_toggle_move_delete(admin, session, app):
    panel = await make_panel(session, app, name="DE")
    first = await make_category(session, title="A", sort_order=0)
    second = await make_category(session, title="B", sort_order=1)
    await admin.click_data(AvCatCB(action="view", id=second.id))
    assert "ترتیب نمایش: 2 از 2" in admin.screen().text
    assert t.BTN_MOVE_DOWN not in admin.screen().labels()

    # edit title (same validation, duplicate refused) with confirmation
    await admin.click(t.BTN_EDIT_TITLE)
    assert "مقدار فعلی: B" in admin.screen().text
    await admin.send("a")
    assert t.ERR_CAT_TITLE_TAKEN in admin.screen().text
    await admin.send("B2")
    assert "مقدار جدید: <b>B2</b>" in admin.screen().text
    await admin.click(t.BTN_SAVE)
    assert t.SAVED in admin.alerts()

    # panel via buttons, icon clear
    await admin.click(t.BTN_EDIT_PANEL)
    await admin.click("DE")
    await admin.click(t.BTN_SAVE)
    await admin.click(t.BTN_EDIT_ICON)
    await admin.send("🎮")
    await admin.click(t.BTN_SAVE)
    rows = {c.id: c for c in await categories(session)}
    assert rows[second.id].title == "B2" and rows[second.id].panel_id == panel.id and rows[second.id].icon == "🎮"
    await admin.click(t.BTN_EDIT_ICON)
    await admin.click(t.BTN_CLEAR_VALUE)
    await admin.click(t.BTN_SAVE)

    # toggles
    await admin.click(t.BTN_CAT_TEST_OFF)
    await admin.click(t.BTN_CAT_FEATURED_OFF)
    await admin.click(t.BTN_DISABLE)
    rows = {c.id: c for c in await categories(session)}
    assert rows[second.id].test_enabled and rows[second.id].is_featured and not rows[second.id].is_active
    assert rows[second.id].icon is None
    assert t.BTN_ENABLE in admin.screen().labels()

    # move up
    await admin.click(t.BTN_MOVE_UP)
    assert [c.id for c in await categories(session)] == [second.id, first.id]
    await admin.click_data(AvCatCB(action="move", id=second.id, arg="up"))
    assert t.MOVE_EDGE in admin.alerts()

    # delete is refused while plans exist
    await make_product(session, category_id=first.id)
    await admin.click_data(AvCatCB(action="delete", id=first.id))
    assert "امکان حذف دسته‌بندی «A» وجود ندارد" in admin.screen().text
    await admin.click_data(AvCatCB(action="delete_ok", id=first.id))  # forged
    assert len(await categories(session)) == 2

    await admin.click_data(AvCatCB(action="delete", id=second.id))
    await admin.click(t.BTN_DELETE_CONFIRM)
    assert [c.id for c in await categories(session)] == [first.id]
    assert t.CATS_TITLE in admin.screen().text


async def test_category_wrong_kind_is_not_editable(admin, session):
    vps = await make_category(session, ProductKind.VPS, title="VPS")
    await admin.click_data(AvCatCB(action="view", id=vps.id))
    assert common.NOT_FOUND in admin.alerts()
    await admin.click_data(AvCatCB(action="delete_ok", id=vps.id))
    assert len(await categories(session)) == 1


# ---------------------------------------------------------------- plans


async def test_add_plan_with_unlimited_buttons(admin, session, app):
    panel = await make_panel(session, app, name="DE")
    other = await make_panel(session, app, name="NL", type=PanelType.XUI.value)
    category = await make_category(session, title="Tunnel", panel_id=panel.id)
    await admin.click_data(AdminCB(section="vpn"))
    await admin.click(t.BTN_PLANS)
    await admin.click("Tunnel")
    assert "هنوز پلنی ندارد" in admin.screen().text
    await admin.click(t.BTN_PLAN_ADD)
    assert "مرحله 1 از 8" in admin.screen().text and "20 گیگ" in admin.screen().text
    await admin.send("20 گیگ")
    assert t.BTN_UNLIMITED in admin.screen().labels()
    await admin.send("0")
    assert t.ERR_GB in admin.screen().text
    await admin.send("abc")
    assert t.ERR_GB in admin.screen().text
    await admin.send("۲۰")
    await admin.click(t.BTN_UNLIMITED)  # days
    await admin.send("2")  # users
    await admin.send("500")
    assert t.ERR_PRICE in admin.screen().text
    await admin.send("۸۰٬۰۰۰")
    assert "DE" in admin.screen().text  # category panel shown in the question
    labels = admin.screen().labels()
    assert t.BTN_CATEGORY_PANEL in labels and any("NL" in label for label in labels)
    await admin.click(t.BTN_CATEGORY_PANEL)
    await admin.click(common.BTN_SKIP)  # description
    await admin.send("-1")
    assert t.ERR_STOCK in admin.screen().text
    await admin.click(t.BTN_UNLIMITED)  # stock
    summary = admin.screen().text
    assert "20 گیگ" in summary and "80,000 تومان" in summary and "پنل دسته‌بندی (DE)" in summary
    await admin.click(t.BTN_PLAN_SAVE)
    [plan] = await plans(session)
    assert (plan.kind, plan.category_id, plan.title, plan.price) == ("vpn", category.id, "20 گیگ", 80_000)
    assert (plan.data_gb, plan.days, plan.user_limit, plan.panel_id, plan.stock) == (20, 0, 2, None, None)
    assert plan.is_active and plan.description == ""
    assert "📦 <b>20 گیگ</b>" in admin.screen().text

    # all unlimited + panel override + stock
    await admin.click_data(AvPlanCB(action="add", id=category.id))
    await admin.send("20 گیگ")
    assert t.ERR_PLAN_TITLE_TAKEN in admin.screen().text
    await admin.send("نامحدود")
    for _ in range(3):
        await admin.click(t.BTN_UNLIMITED)
    await admin.send("300000")
    await admin.click("NL")
    await admin.send("بدون محدودیت حجم")
    await admin.send("5")
    await admin.click(t.BTN_PLAN_SAVE)
    rows = await plans(session)
    assert (rows[1].data_gb, rows[1].days, rows[1].user_limit, rows[1].panel_id, rows[1].stock) == (0, 0, 0, other.id, 5)
    assert rows[1].description == "بدون محدودیت حجم" and rows[1].sort_order == 1


async def test_plan_edit_toggle_move_delete(admin, session, app):
    a = await make_category(session, title="A")
    b = await make_category(session, title="B")
    p1 = await make_product(session, category_id=a.id, title="P1", sort_order=0)
    p2 = await make_product(session, category_id=a.id, title="P2", sort_order=1, data_gb=10, days=30)
    await admin.click_data(AvPlanCB(action="list", id=a.id))
    assert any("P1 · 80,000" in label for label in admin.screen().labels())
    await admin.click("P2")
    text = admin.screen().text
    assert "10 گیگ" in text and "30 روز" in text and "پنل دسته‌بندی" in text

    await admin.click(t.BTN_EDIT_PRICE)
    await admin.send("abc")
    assert t.ERR_PRICE in admin.screen().text
    await admin.send("120,000")
    assert "80,000 تومان" in admin.screen().text and "120,000 تومان" in admin.screen().text
    await admin.click(t.BTN_SAVE)
    await admin.click(t.BTN_EDIT_GB)
    await admin.click(t.BTN_UNLIMITED)
    await admin.click(t.BTN_SAVE)
    await admin.click(t.BTN_EDIT_STOCK)
    await admin.send("0")
    await admin.click(t.BTN_SAVE)
    rows = {p.id: p for p in await plans(session)}
    assert rows[p2.id].price == 120_000 and rows[p2.id].data_gb == 0 and rows[p2.id].stock == 0

    await admin.click(t.BTN_MOVE_UP)
    rows = {p.id: p for p in await plans(session)}
    assert rows[p2.id].sort_order < rows[p1.id].sort_order

    await admin.click(t.BTN_DISABLE)
    assert not {p.id: p for p in await plans(session)}[p2.id].is_active

    await admin.click(t.BTN_EDIT_CATEGORY)
    await admin.click("B")
    await admin.click(t.BTN_SAVE)
    assert {p.id: p for p in await plans(session)}[p2.id].category_id == b.id
    assert "دسته‌بندی: B" in admin.screen().text

    # delete with sold services explains the consequence
    await make_user(session, 7001)
    await make_service(session, 7001, ProductKind.VPN, product_id=p1.id)
    await admin.click_data(AvPlanCB(action="delete", id=p1.id))
    assert "1 سرویس با این پلن فروخته شده" in admin.screen().text
    await admin.click(t.BTN_DELETE_CONFIRM)
    assert [p.id for p in await plans(session)] == [p2.id]
    assert "پلن‌های «A»" in admin.screen().text


async def test_plans_without_categories(admin, session):
    await admin.click_data(AvPlanCB(action="cats"))
    assert "هنوز دسته‌بندی‌ای وجود ندارد" in admin.screen().text
    assert t.BTN_CAT_ADD in admin.screen().labels()


# ---------------------------------------------------------------- custom plan


async def test_custom_plan_settings(admin, session, app):
    panel = await make_panel(session, app, name="DE")
    await admin.click_data(AdminCB(section="vpn"))
    await admin.click(t.BTN_CUSTOM)
    text = admin.screen().text
    # defaults 3,000/GB, 500/day -> 50 GB / 30 days = 165,000
    assert "165,000 تومان" in text and t.CUSTOM_NO_PANEL.strip() in text
    await admin.click(t.BTN_DISABLE)
    assert await app.settings.get(K.VPN_CUSTOM_ENABLED) is False
    await admin.click(t.BTN_ENABLE)
    assert await app.settings.get(K.VPN_CUSTOM_ENABLED) is True

    await admin.click(t.BTN_PRICE_GB)
    await admin.send("-5")
    assert t.ERR_UNIT_PRICE in admin.screen().text
    await admin.send("4,000")
    await admin.click(t.BTN_SAVE)
    assert await app.settings.get(K.VPN_PRICE_PER_GB) == 4_000
    assert "215,000 تومان" in admin.screen().text

    await admin.click(t.BTN_PRICE_DAY)
    await admin.send("0")
    await admin.click(t.BTN_SAVE)
    assert await app.settings.get(K.VPN_PRICE_PER_DAY) == 0
    await admin.click(t.BTN_PRICE_GB)
    await admin.send("0")
    assert t.ERR_BOTH_ZERO in admin.screen().text
    await admin.click(common.BTN_CANCEL)

    await admin.click(t.BTN_MIN_GB)
    await admin.send("1000")  # == max
    assert "حداقل باید کمتر از حداکثر" in admin.screen().text
    await admin.send("10")
    await admin.click(t.BTN_SAVE)
    await admin.click(t.BTN_MAX_GB)
    await admin.send("10")
    assert "حداکثر باید بیشتر از حداقل" in admin.screen().text
    await admin.send("500")
    await admin.click(t.BTN_SAVE)
    await admin.click(t.BTN_MIN_DAYS)
    await admin.send("400")
    assert "حداقل باید کمتر از حداکثر" in admin.screen().text
    await admin.send("3")
    await admin.click(t.BTN_SAVE)
    await admin.click(t.BTN_MAX_DAYS)
    await admin.send("4000")
    assert t.ERR_RANGE_DAYS in admin.screen().text
    await admin.send("90")
    await admin.click(t.BTN_SAVE)
    values = await app.settings.get_many(K.VPN_CUSTOM_MIN_GB, K.VPN_CUSTOM_MAX_GB, K.VPN_CUSTOM_MIN_DAYS, K.VPN_CUSTOM_MAX_DAYS)
    assert list(values.values()) == [10, 500, 3, 90]
    assert "10 تا 500 گیگ" in admin.screen().text and "3 تا 90 روز" in admin.screen().text

    await admin.click(t.BTN_CUSTOM_PANEL)
    await admin.click("DE")
    await admin.click(t.BTN_SAVE)
    assert await app.settings.get(K.VPN_CUSTOM_PANEL_ID) == panel.id
    assert t.CUSTOM_NO_PANEL.strip() not in admin.screen().text
    panel.is_active = False
    await session.commit()
    await admin.click_data(AvVpnCB(action="custom"))
    assert t.CUSTOM_PANEL_INACTIVE.strip() in admin.screen().text


# ---------------------------------------------------------------- test account


async def test_test_account_settings(admin, session, app):
    await make_category(session, title="Tunnel", test_enabled=True)
    await make_user(session, 7001, test_used=True)
    service = await make_service(session, 7001, ProductKind.VPN, status=ServiceStatus.ACTIVE)
    session.add(VpnAccount(service_id=service.id, username="t1", is_test=True))
    await session.commit()
    await admin.click_data(AvVpnCB(action="test"))
    text = admin.screen().text
    assert "1 گیگ" in text and "1 روز" in text and "Tunnel" in text
    assert "تست گرفته‌اند: <b>1</b>" in text and "1 (فعال: 1)" in text
    await admin.click(t.BTN_DISABLE)
    assert await app.settings.get(K.TEST_ENABLED) is False
    await admin.click(t.BTN_ENABLE)

    await admin.click(t.BTN_TEST_GB)
    await admin.send("0")
    assert t.ERR_TEST_GB in admin.screen().text
    await admin.send("2")
    await admin.click(t.BTN_SAVE)
    await admin.click(t.BTN_TEST_DAYS)
    await admin.send("31")
    assert t.ERR_TEST_DAYS in admin.screen().text
    await admin.send("3")
    await admin.click(t.BTN_SAVE)
    assert await app.settings.get(K.TEST_DATA_GB) == 2 and await app.settings.get(K.TEST_DAYS) == 3
    assert "2 گیگ" in admin.screen().text and "3 روز" in admin.screen().text


async def test_test_settings_warn_without_categories(admin, session):
    await admin.click_data(AvVpnCB(action="test"))
    assert t.TEST_NO_CATEGORY.strip() in admin.screen().text


async def test_reset_test_for_one_user(admin, session, app):
    await make_user(session, 7001, full_name="Reza", test_used=True)
    await make_user(session, 7002, full_name="Sara", test_used=False)
    await admin.click_data(AvVpnCB(action="test"))
    await admin.click(t.BTN_RESET_USER)
    await admin.send("abc")
    assert t.ERR_RESET_INPUT in admin.screen().text
    await admin.send("123456")
    assert "پیدا نشد" in admin.screen().text
    await admin.send("7002")
    assert "هنوز از اکانت تست استفاده نکرده" in admin.screen().text
    await admin.send("7001")
    assert "Reza" in admin.screen().text and t.BTN_RESET_CONFIRM in admin.screen().labels()
    await admin.click(t.BTN_RESET_CONFIRM)
    session.expunge_all()
    assert (await session.get(User, 7001)).test_used is False
    assert any(int(r.chat_id) == 7001 for r in admin.sent(SendMessage))
    assert "اکانت تست" in admin.screen().text
    # the confirmation button is gone: a forged second click changes nothing
    await admin.click_data(AvFormCB(action="save"))
    assert t.FORM_EXPIRED in admin.alerts()


async def test_reset_test_by_forwarded_message(admin, session):
    await make_user(session, 7001, full_name="Reza", test_used=True)
    await admin.click_data(AvVpnCB(action="reset_user"))
    now = datetime.now(timezone.utc)
    hidden = MessageOriginHiddenUser(date=now, sender_user_name="Hidden")
    await admin.send_message_object(text="hi", forward_origin=hidden)
    assert t.ERR_RESET_HIDDEN in admin.screen().text
    origin = MessageOriginUser(date=now, sender_user=TgUser(id=7001, is_bot=False, first_name="Reza"))
    await admin.send_message_object(text="hello", forward_origin=origin)
    assert "<code>7001</code>" in admin.screen().text
    await admin.click(common.BTN_CANCEL)
    session.expunge_all()
    assert (await session.get(User, 7001)).test_used is True
    assert "اکانت تست" in admin.screen().text


async def test_reset_test_for_all(admin, session):
    await admin.click_data(AvVpnCB(action="test"))
    await admin.click(t.BTN_RESET_ALL)
    assert t.RESET_ALL_NONE in admin.alerts()
    for uid in (7001, 7002, 7003):
        await make_user(session, uid, test_used=uid != 7003)
    await admin.click(t.BTN_RESET_ALL)
    assert "<b>2</b> کاربر" in admin.screen().text
    await admin.click(t.BTN_RESET_CONFIRM)
    session.expunge_all()
    used = (await session.execute(select(User).where(User.test_used.is_(True)))).scalars().all()
    assert used == []
    assert any("2 کاربر" in a for a in admin.alerts())


# ---------------------------------------------------------------- access control


async def test_non_admin_cannot_reach_vpn_callbacks(tg, session, app):
    category = await make_category(session, title="Tunnel")
    plan = await make_product(session, category_id=category.id)
    await make_user(session, 7001, test_used=True)
    await tg.send("/start")
    for data in (
        AdminCB(section="vpn"),
        AvCatCB(action="view", id=category.id),
        AvCatCB(action="delete_ok", id=category.id),
        AvPlanCB(action="delete_ok", id=plan.id),
        AvPlanCB(action="toggle", id=plan.id),
        AvVpnCB(action="custom_toggle"),
        AvVpnCB(action="reset_all_ok"),
    ):
        await tg.click_data(data)
        assert common.BTN_WALLET in tg.screen().labels()
    session.expunge_all()
    assert len(await categories(session)) == 1
    assert (await plans(session))[0].is_active
    assert await app.settings.get(K.VPN_CUSTOM_ENABLED) is True
    assert (await session.get(User, 7001)).test_used is True


async def test_user_message_in_admin_chat_is_not_a_form(tg, session):
    """A regular user never enters the admin forms (no state, so text goes to the main menu)."""
    await tg.send("hello")
    assert common.BTN_WALLET in tg.screen().labels()
    assert Chat  # imported for completeness of message construction helpers
