"""Bot license: service rules, the user screens, the gate middleware and the admin section."""

from __future__ import annotations

from datetime import timedelta

import pytest
from aiogram.methods import SendDocument
from sqlalchemy import func, select

from app.db.enums import InvoiceKind
from app.db.models import Invoice, License, LicensePlan, User
from app.jobs.license import send_license_reminders
from app.keyboards.common import AdminCB, MenuCB
from app.keyboards.license import AlicCB, LicCB
from app.services import license as lic
from app.services.settings import K
from app.services.wallet import InsufficientBalance
from app.texts import common
from app.texts import license as t
from tests.factories import make_user

USER_ID, OTHER_ID, ADMIN_ID = 5001, 5002, 1000


async def make_plan(session, *, title="یک ماهه", days=30, price=100_000, is_active=True) -> LicensePlan:
    plan = LicensePlan(title=title, days=days, price=price, is_active=is_active)
    session.add(plan)
    await session.commit()
    return plan


async def balance(session, user_id=USER_ID) -> int:
    return (await session.execute(select(User.balance).where(User.id == user_id).execution_options(populate_existing=True))).scalar_one()


# ---------------------------------------------------------------- service


def test_code_format_and_normalize():
    code = lic.new_code()
    assert code.startswith("SVB-") and len(code) == 18
    assert all(ch not in code[4:] for ch in "01OI")
    assert lic.normalize_code(code.lower().replace("-", " ")) == code
    assert lic.normalize_code(code.replace("-", "")) == code
    assert lic.normalize_code("  abc ") == "ABC"


async def test_generate_activate_binds_to_one_user(session):
    await make_user(session, USER_ID)
    await make_user(session, OTHER_ID)
    (item,) = await lic.generate(session, days=30, count=1, admin_id=ADMIN_ID)
    await session.commit()
    code = item.code
    activated = await lic.activate(session, USER_ID, code.lower())
    await session.commit()
    assert activated.user_id == USER_ID
    assert timedelta(days=29, hours=23) < activated.expires_at - lic.now() <= timedelta(days=30)
    with pytest.raises(lic.LicenseError) as exc:
        await lic.activate(session, OTHER_ID, code)
    assert exc.value.reason == "used_by_other"
    with pytest.raises(lic.LicenseError) as exc:
        await lic.activate(session, USER_ID, code)
    assert exc.value.reason == "already_yours"
    with pytest.raises(lic.LicenseError) as exc:
        await lic.activate(session, USER_ID, "SVB-AAAA-BBBB-CCCC")
    assert exc.value.reason == "not_found"


async def test_revoked_code_cannot_be_activated_and_revoke_removes_access(session, app):
    await make_user(session, USER_ID)
    first, second = await lic.generate(session, days=10, count=2, admin_id=ADMIN_ID)
    await session.commit()
    first_id, second_code = first.id, second.code
    await lic.set_revoked(session, second.id, True)
    with pytest.raises(lic.LicenseError) as exc:
        await lic.activate(session, USER_ID, second_code)
    assert exc.value.reason == "revoked"
    await lic.activate(session, USER_ID, first.code)
    await session.commit()
    await app.settings.set(K.LICENSE_ENABLED, True)
    assert await lic.has_access(app, session, USER_ID)
    await lic.set_revoked(session, first_id, True)
    await session.commit()
    assert not await lic.has_access(app, session, USER_ID)


async def test_periods_stack_after_the_current_end(session):
    await make_user(session, USER_ID)
    a, b = await lic.generate(session, days=30, count=2, admin_id=None)
    await session.commit()
    first = await lic.activate(session, USER_ID, a.code)
    end_first = first.expires_at
    second = await lic.activate(session, USER_ID, b.code)
    assert second.expires_at == end_first + timedelta(days=30)
    state = await lic.state_of(session, USER_ID)
    assert state.active and state.expires_at == second.expires_at


async def test_expired_license_is_inactive_and_has_access_when_disabled(session, app):
    await make_user(session, USER_ID)
    session.add(License(code="SVB-OLD1-OLD2-OLD3", days=1, user_id=USER_ID, activated_at=lic.now() - timedelta(days=3),
                        expires_at=lic.now() - timedelta(days=2)))
    await session.commit()
    state = await lic.state_of(session, USER_ID)
    assert not state.active and state.expires_at is not None
    assert await lic.has_access(app, session, USER_ID)  # the system is off by default
    await app.settings.set(K.LICENSE_ENABLED, True)
    assert not await lic.has_access(app, session, USER_ID)


async def test_generate_limits(session):
    for days, count in ((0, 1), (3651, 1), (30, 0), (30, 101)):
        with pytest.raises(ValueError):
            await lic.generate(session, days=days, count=count, admin_id=None)


async def test_buy_charges_wallet_and_insufficient_leaves_nothing(session, app):
    await make_user(session, USER_ID, balance=50_000)
    plan = await make_plan(session, price=100_000)
    plan_id = plan.id
    with pytest.raises(InsufficientBalance):
        await lic.buy(session, app, USER_ID, plan_id)
    await session.rollback()
    assert await session.scalar(select(func.count()).select_from(Invoice)) == 0
    assert await session.scalar(select(func.count()).select_from(License)) == 0
    await make_user(session, USER_ID, balance=150_000)
    item = await lic.buy(session, app, USER_ID, plan_id)
    await session.commit()
    assert item.user_id == USER_ID and item.source == "purchase" and item.plan_id == plan_id
    assert await balance(session) == 50_000
    invoice = await session.get(Invoice, item.invoice_id)
    assert invoice.kind == InvoiceKind.LICENSE.value and invoice.amount == 100_000


async def test_buy_inactive_plan_rejected(session, app):
    await make_user(session, USER_ID, balance=500_000)
    plan = await make_plan(session, is_active=False)
    with pytest.raises(lic.LicenseError) as exc:
        await lic.buy(session, app, USER_ID, plan.id)
    assert exc.value.reason == "plan_unavailable"


async def test_extend_and_counts(session):
    await make_user(session, USER_ID)
    unused, used = await lic.generate(session, days=10, count=2, admin_id=None)
    await lic.activate(session, USER_ID, used.code)
    before = used.expires_at
    await lic.extend(session, used.id, 5)
    await lic.extend(session, unused.id, 5)
    assert used.expires_at == before + timedelta(days=5)
    assert unused.days == 15
    assert await lic.counts(session) == {"total": 2, "unused": 1, "lapsed": 0, "active": 1, "expired": 0, "revoked": 0}


async def test_reminders_once_and_only_latest(session, app, bot, mock_session):
    await make_user(session, USER_ID)
    session.add(License(code="SVB-REMI-NDME-0001", days=30, user_id=USER_ID, activated_at=lic.now(),
                        expires_at=lic.now() + timedelta(days=2)))
    await session.commit()
    assert await send_license_reminders(app, bot) == 0  # system off
    await app.settings.set(K.LICENSE_ENABLED, True)
    assert await send_license_reminders(app, bot) == 1
    assert await send_license_reminders(app, bot) == 0
    assert "یادآوری لایسنس" in mock_session.requests[-1].text


# ---------------------------------------------------------------- gate + user screens


async def test_gate_off_by_default_everything_open(tg, session):
    await tg.send("/start")
    assert t.BTN_MY_LICENSE not in tg.screen().labels()
    await tg.click(common.BTN_BUY_VPN)
    assert "این بخش نیاز به لایسنس" not in tg.screen().text


async def test_gate_blocks_services_but_not_wallet_support_license(tg, app, session):
    await app.settings.set(K.LICENSE_ENABLED, True)
    await tg.send("/start")
    assert t.BTN_MY_LICENSE in tg.screen().labels()
    for target in ("buy", "vps", "reseller", "services", "virtual", "referral", "renew"):
        await tg.click_data(MenuCB(action=target))
        assert "این بخش نیاز به لایسنس" in tg.screen().text, target
    await tg.click_data(MenuCB(action="wallet"))
    assert "این بخش نیاز به لایسنس" not in tg.screen().text
    await tg.click_data(MenuCB(action="account"))
    assert "این بخش نیاز به لایسنس" not in tg.screen().text
    await tg.click_data(MenuCB(action="license"))
    assert "لایسنس ربات" in tg.screen().text


async def test_admin_is_never_gated(admin, app):
    await app.settings.set(K.LICENSE_ENABLED, True)
    await admin.send("/start")
    await admin.click_data(MenuCB(action="buy"))
    assert "این بخش نیاز به لایسنس" not in admin.screen().text


async def test_user_activates_code_and_gets_access(tg, app, session):
    await app.settings.set(K.LICENSE_ENABLED, True)
    await make_user(session, USER_ID)
    (item,) = await lic.generate(session, days=30, count=1, admin_id=ADMIN_ID)
    await session.commit()
    code = item.code
    await tg.send("/start")
    await tg.click(t.BTN_MY_LICENSE)
    await tg.click(t.BTN_ENTER_CODE)
    await tg.send("SVB-WRON-GCOD-E000")
    assert t.CODE_ERRORS["not_found"] in tg.screen().text
    await tg.send(code.lower())
    assert "لایسنس فعال شد" in tg.screen().text and str(USER_ID) in tg.screen().text
    await tg.click_data(MenuCB(action="buy"))
    assert "این بخش نیاز به لایسنس" not in tg.screen().text
    await tg.click_data(MenuCB(action="license"))
    assert "لایسنس شما فعال است" in tg.screen().text


async def test_other_user_cannot_use_activated_code(tg, app, session):
    await app.settings.set(K.LICENSE_ENABLED, True)
    await make_user(session, USER_ID)
    (item,) = await lic.generate(session, days=30, count=1, admin_id=ADMIN_ID)
    await lic.activate(session, USER_ID, item.code)
    await session.commit()
    other = tg.as_user(OTHER_ID)
    await other.send("/start")
    await other.click(t.BTN_MY_LICENSE)
    await other.click(t.BTN_ENTER_CODE)
    await other.send(item.code)
    assert t.CODE_ERRORS["used_by_other"] in other.screen().text


async def test_user_buys_plan_with_wallet(tg, app, session):
    await app.settings.set(K.LICENSE_ENABLED, True)
    await make_user(session, USER_ID, balance=40_000)
    plan = await make_plan(session, price=100_000, days=30)
    await tg.send("/start")
    await tg.click(t.BTN_MY_LICENSE)
    await tg.click(t.BTN_BUY_LICENSE)
    await tg.click(plan.title)
    assert "پیش‌فاکتور لایسنس" in tg.screen().text
    await tg.click(t.BTN_LICENSE_PAY)
    assert "موجودی" in tg.screen().text and common.BTN_TOPUP_MISSING in tg.screen().labels()
    await make_user(session, USER_ID, balance=140_000)
    await tg.click(common.BTN_BACK)  # back to the plans
    await tg.click(plan.title)
    await tg.click(t.BTN_LICENSE_PAY)
    assert "لایسنس فعال شد" in tg.screen().text
    assert await balance(session) == 40_000
    assert any("فروش لایسنس" in (r.text or "") for r in tg.sent(chat_id=ADMIN_ID))
    # the same pre-invoice cannot be paid twice
    await tg.click_data(LicCB(action="pay", id=plan.id, token="stale"))
    assert common.EXPIRED_BUTTON in tg.alerts()
    assert await balance(session) == 40_000


# ---------------------------------------------------------------- admin


async def test_admin_section_toggle_plans_generate(admin, app, session):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="license"))
    assert t.STATE_OFF in admin.screen().text
    await admin.click(t.BTN_ADM_TOGGLE_OFF)
    assert t.TURNED_ON in admin.screen().text and await app.settings.get(K.LICENSE_ENABLED) is True
    await admin.click(t.BTN_ADM_TOGGLE_ON)
    assert await app.settings.get(K.LICENSE_ENABLED) is False

    await admin.click(t.BTN_ADM_PLANS)
    await admin.click(t.BTN_ADM_ADD_PLAN)
    await admin.send("سه ماهه")
    await admin.send("abc")
    assert t.ERR_DAYS in admin.screen().text
    await admin.send("90")
    await admin.send("250,000")
    assert "سه ماهه" in admin.screen().text
    await admin.click(t.BTN_ADM_CONFIRM)
    plan = (await session.execute(select(LicensePlan))).scalar_one()
    assert (plan.title, plan.days, plan.price, plan.is_active) == ("سه ماهه", 90, 250_000, True)

    await admin.click_data(AlicCB(action="home"))
    await admin.click(t.BTN_ADM_GENERATE)
    await admin.send("30")
    await admin.send("3")
    await admin.send("0")
    assert t.ERR_DEADLINE in admin.screen().text
    await admin.send("14")
    await admin.click(t.BTN_ADM_SKIP)
    await admin.click(t.BTN_ADM_CONFIRM)
    assert "3 کد لایسنس ساخته شد" in admin.screen().text
    assert await session.scalar(select(func.count()).select_from(License)) == 3


async def test_admin_generate_many_sends_file(admin, session):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="license"))
    await admin.click(t.BTN_ADM_GENERATE)
    await admin.send("7")
    await admin.send("25")
    await admin.send("10")
    await admin.send("فروش عمده")
    await admin.click(t.BTN_ADM_CONFIRM)
    assert admin.sent(SendDocument, chat_id=ADMIN_ID)
    rows = (await session.execute(select(License))).scalars().all()
    assert len(rows) == 25 and all(r.note == "فروش عمده" and r.days == 7 for r in rows)


async def test_admin_search_extend_revoke(admin, tg, app, session):
    await make_user(session, USER_ID)
    (item,) = await lic.generate(session, days=10, count=1, admin_id=ADMIN_ID)
    await lic.activate(session, USER_ID, item.code)
    await session.commit()
    code, before = item.code, item.expires_at
    await admin.send("/start")
    await admin.click_data(AdminCB(section="license"))
    await admin.click(t.BTN_ADM_SEARCH)
    await admin.send(str(USER_ID))
    assert code in admin.screen().text and t.STATUS["active"] in admin.screen().text
    await admin.click(t.BTN_ADM_EXTEND)
    await admin.send("5")
    assert t.EXTENDED in admin.screen().text
    await session.refresh(item)
    assert item.expires_at == before + timedelta(days=5)
    assert any("افزایش یافت" in (r.text or "") for r in tg.sent(chat_id=USER_ID))
    await admin.click(t.BTN_ADM_REVOKE)
    await session.refresh(item)
    assert item.revoked and t.REVOKED in admin.screen().text
    await admin.click(t.BTN_ADM_UNREVOKE)
    await session.refresh(item)
    assert not item.revoked


async def test_admin_list_filters_and_info(admin, app, session):
    await lic.generate(session, days=10, count=12, admin_id=ADMIN_ID)
    await session.commit()
    await admin.send("/start")
    await admin.click_data(AdminCB(section="license"))
    await admin.click(t.BTN_ADM_LIST)
    assert "تعداد: <b>12</b>" in admin.screen().text and "صفحه 1 از 2" in admin.screen().text
    await admin.click(common.BTN_NEXT)
    assert "صفحه 2 از 2" in admin.screen().text
    await admin.click_data(AlicCB(action="list", arg="active"))
    assert "موردی یافت نشد" in admin.screen().text
    await admin.click_data(AlicCB(action="info"))
    await admin.send("برای خرید لایسنس به @support پیام دهید")
    assert t.INFO_SAVED in admin.screen().text
    assert "@support" in await app.settings.get(K.LICENSE_INFO)


async def test_admin_delete_plan_keeps_licenses(admin, app, session):
    await make_user(session, USER_ID, balance=200_000)
    plan = await make_plan(session)
    item = await lic.buy(session, app, USER_ID, plan.id)
    await session.commit()
    await admin.send("/start")
    await admin.click_data(AlicCB(action="plan", id=plan.id))
    assert "فروش: 1 عدد" in admin.screen().text
    await admin.click(t.BTN_ADM_PLAN_DELETE)
    await admin.click(t.BTN_ADM_DELETE_CONFIRM)
    assert t.PLAN_DELETED in admin.screen().text
    await session.refresh(item)
    assert item.plan_id is None and item.user_id == USER_ID


async def test_gate_lets_force_join_check_through(tg, app):
    from app.keyboards.common import ForceJoinCB

    await app.settings.set(K.LICENSE_ENABLED, True)
    await tg.send("/start")
    await tg.click_data(ForceJoinCB())
    assert "این بخش نیاز به لایسنس" not in tg.screen().text


async def test_activation_deadline(session, monkeypatch):
    await make_user(session, USER_ID)
    (item,) = await lic.generate(session, days=30, count=1, admin_id=ADMIN_ID, deadline_days=2)
    await session.commit()
    assert item.activate_before is not None and lic.status_of(item) == "unused"
    real_now = lic.now
    monkeypatch.setattr(lic, "now", lambda: real_now() + timedelta(days=3))
    assert lic.status_of(item) == "lapsed"
    assert (await lic.counts(session))["lapsed"] == 1
    with pytest.raises(lic.LicenseError) as exc:
        await lic.activate(session, USER_ID, item.code)
    assert exc.value.reason == "deadline"


async def test_card_and_home_show_dates(admin, tg, app, session):
    await make_user(session, USER_ID)
    (item,) = await lic.generate(session, days=30, count=1, admin_id=ADMIN_ID, deadline_days=5)
    await lic.activate(session, USER_ID, item.code)
    await session.commit()
    await admin.send("/start")
    await admin.click_data(AlicCB(action="card", id=item.id))
    text = admin.screen().text
    assert "مهلت فعال‌سازی" in text and "تاریخ فعال‌سازی" in text and "تاریخ انقضا" in text
    await tg.send("/start")
    await tg.click_data(MenuCB(action="license"))
    assert item.code in tg.screen().text and "تاریخ فعال‌سازی" in tg.screen().text
