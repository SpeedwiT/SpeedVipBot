"""Bot (installation) license: signed codes, the gate, activation in Telegram, creator login/panel, the
seller panel and shop, and the worker gate."""

from __future__ import annotations

import time
from datetime import timedelta

import pytest
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import func, select

from app.bot_setup import create_bot, create_dispatcher
from app.core.context import build_app
from app.db.models import BotLicenseActivation, BotLicensePlan, Invoice, IssuedBotLicense, User
from app.jobs import licensed
from app.jobs.botlicense import warn_license_expiry
from app.keyboards.botlicense import BlCB, BsCB, VdCB
from app.keyboards.common import AdminCB, MenuCB
from app.services import botlicense as bl
from app.services.settings import K
from app.texts import botlicense as t
from app.texts import common
from tests.conftest import TEST_SIGNING_KEY
from tests.factories import make_user
from tests.tg import TEXT_METHODS, msg_text
from tests.tg import MockSession, TgClient

ADMIN_ID, USER_ID, CREATOR_ID = 1000, 5001, 4242
BOT_ID = 123456789  # from the test BOT_TOKEN


def code_for(bot_id: int = BOT_ID, days: int = 30, deadline_days: int = 7) -> str:
    return bl.sign_license(TEST_SIGNING_KEY, bot_id=bot_id, days=days, deadline_days=deadline_days)[0]


@pytest.fixture
async def customer(config, session_factory, redis, queue):
    """An installation without the signing key (a customer's bot)."""
    app = build_app(config.model_copy(update={"license_signing_key": None}), session_factory, redis, queue)
    yield app
    await app.close()


@pytest.fixture
def ctg(customer):
    from app.handlers import get_routers

    for router in get_routers():
        router._parent_router = None
    session = MockSession()
    dp = create_dispatcher(customer, MemoryStorage(), throttle=False)
    bot = create_bot(customer, session=session)
    return TgClient(dp, bot, session, user_id=USER_ID, first_name="Ali", username="ali")


@pytest.fixture
def cadmin(ctg):
    return ctg.as_user(ADMIN_ID, first_name="Admin", username="boss")


# ---------------------------------------------------------------- codes


def test_sign_and_parse_roundtrip():
    text, code = bl.sign_license(TEST_SIGNING_KEY, bot_id=BOT_ID, days=0, deadline_days=3)
    parsed = bl.parse_license(text)
    assert parsed == code and parsed.permanent and text.startswith("SVL-")
    assert bl.parse_license("  " + text[:40] + "\n" + text[40:] + " ") == code  # whitespace-tolerant


def test_tampered_or_foreign_codes_are_rejected():
    text = code_for()
    body = text[4:]
    flipped = text[:4] + ("A" if body[5] != "A" else "B") + body[:5] + body[6:]
    for bad in (flipped, text[:-2], "SVL-abc", "hello", "", None):
        with pytest.raises(bl.BotLicenseError):
            bl.parse_license(bad)
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    foreign = bl.sign_license(Ed25519PrivateKey.generate(), bot_id=BOT_ID, days=30, deadline_days=7)[0]
    with pytest.raises(bl.BotLicenseError) as exc:
        bl.parse_license(foreign)
    assert exc.value.reason == "invalid"


def test_sign_limits():
    for kwargs in ({"days": -1, "deadline_days": 7}, {"days": 3651, "deadline_days": 7}, {"days": 1, "deadline_days": 0},
                   {"days": 1, "deadline_days": 366}):
        with pytest.raises(ValueError):
            bl.sign_license(TEST_SIGNING_KEY, bot_id=BOT_ID, **kwargs)


def test_private_key_must_match_public_key():
    from tests.conftest import TEST_PRIVATE

    assert bl.load_private_key(TEST_PRIVATE) is not None
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    other = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    assert bl.load_private_key(bl._b64encode(other)) is None
    assert bl.load_private_key("not a key") is None


async def test_seller_bot_is_always_licensed(app):
    status = await bl.status(app, fresh=True)
    assert status.active and status.vendor and bl.is_vendor(app)


# ---------------------------------------------------------------- activation (service)


async def test_activate_rules(customer, session):
    assert not (await bl.status(customer, fresh=True)).active
    with pytest.raises(bl.BotLicenseError) as exc:
        await bl.activate(customer, session, code_for(bot_id=999), user_id=ADMIN_ID)
    assert exc.value.reason == "wrong_bot"
    code = code_for(days=30)
    first = await bl.activate(customer, session, code, user_id=ADMIN_ID)
    await session.commit()
    with pytest.raises(bl.BotLicenseError) as exc:
        await bl.activate(customer, session, code, user_id=ADMIN_ID)
    assert exc.value.reason == "used"
    status = await bl.status(customer, fresh=True)
    assert status.active and not status.permanent
    assert status.expires_at == first.expires_at
    assert timedelta(days=29, hours=23) < status.expires_at - bl.now() <= timedelta(days=30)
    # a second code stacks after the current end
    second = await bl.activate(customer, session, code_for(days=10), user_id=ADMIN_ID)
    await session.commit()
    assert second.starts_at == first.expires_at
    status = await bl.status(customer, fresh=True)
    assert status.expires_at == first.expires_at + timedelta(days=10)
    assert status.activated_at == first.starts_at and status.activations == 2


async def test_deadline_passed(customer, session, monkeypatch):
    code = code_for(deadline_days=1)
    real_now = bl.now
    monkeypatch.setattr(bl, "now", lambda: real_now() + timedelta(days=2))
    with pytest.raises(bl.BotLicenseError) as exc:
        await bl.activate(customer, session, code, user_id=ADMIN_ID)
    assert exc.value.reason == "deadline"


async def test_expired_and_permanent(customer, session):
    session.add(BotLicenseActivation(
        nonce=1, code="x", days=1, activated_at=bl.now() - timedelta(days=3), starts_at=bl.now() - timedelta(days=3),
        expires_at=bl.now() - timedelta(days=2),
    ))
    await session.commit()
    status = await bl.status(customer, fresh=True)
    assert not status.active and status.reason == "expired"
    item = await bl.activate(customer, session, code_for(days=0), user_id=ADMIN_ID)
    await session.commit()
    assert item.expires_at is None
    status = await bl.status(customer, fresh=True)
    assert status.active and status.permanent and status.expires_at is None


async def test_clock_rollback_locks(customer, session):
    await bl.activate(customer, session, code_for(days=0), user_id=ADMIN_ID)
    await session.commit()
    await customer.settings.set(K.BOT_LICENSE_CLOCK, int(time.time()) + 3 * 86400)
    status = await bl.status(customer, fresh=True)
    assert not status.active and status.reason == "clock"


async def test_lock_by_creator(customer, session):
    await bl.activate(customer, session, code_for(days=0), user_id=ADMIN_ID)
    await session.commit()
    await bl.set_locked(customer, True, "تسویه نشده")
    status = await bl.status(customer)
    assert not status.active and status.reason == "locked" and status.lock_reason == "تسویه نشده"
    await bl.set_locked(customer, False)
    assert (await bl.status(customer)).active


# ---------------------------------------------------------------- gate + Telegram activation


async def test_unlicensed_bot_blocks_users_and_shows_admin_activation(ctg, cadmin, session):
    await ctg.send("/start")
    assert ctg.screen().text == t.USER_INACTIVE
    await ctg.click_data(MenuCB(action="buy"))
    assert t.USER_INACTIVE in ctg.alerts()
    await cadmin.send("/start")
    screen = cadmin.screen()
    assert "این ربات هنوز فعال نشده است" in screen.text and str(BOT_ID) in screen.text
    assert t.BTN_BL_SEND_CODE in screen.labels()
    await cadmin.click_data(AdminCB(section="vpn"))
    assert "این ربات هنوز فعال نشده است" in cadmin.screen().text


async def test_admin_activates_in_telegram(ctg, cadmin, session, customer):
    await cadmin.send("/start")
    await cadmin.click(t.BTN_BL_SEND_CODE)
    await cadmin.send(code_for(bot_id=777))
    assert t.CODE_ERRORS["wrong_bot"] in cadmin.screen().text
    await cadmin.send("SVL-garbage")
    assert t.CODE_ERRORS["invalid"] in cadmin.screen().text
    await cadmin.send(code_for(days=30))
    assert "لایسنس ربات فعال شد" in cadmin.screen().text and "30 روز" in cadmin.screen().text
    await ctg.send("/start")
    assert ctg.screen().text != t.USER_INACTIVE and common.BTN_BUY_VPN in ctg.screen().labels()
    # status screen from the admin panel
    await cadmin.click_data(AdminCB(section="botlicense"))
    text = cadmin.screen().text
    assert t.STATE_ACTIVE in text and "تاریخ فعال‌سازی" in text and "تاریخ انقضا" in text


async def test_pasted_code_activates_without_button(cadmin, session):
    await cadmin.send("/start")
    await cadmin.send(code_for(days=0))
    assert "لایسنس ربات فعال شد" in cadmin.screen().text and t.PERMANENT in cadmin.screen().text


async def test_users_cannot_activate(ctg, session):
    await ctg.send(code_for())
    assert await session.scalar(select(func.count()).select_from(BotLicenseActivation)) == 0
    await ctg.click_data(BlCB(action="code"))
    assert t.USER_INACTIVE in ctg.alerts()


async def test_expired_license_cuts_the_bot(ctg, session, customer):
    session.add(BotLicenseActivation(
        nonce=5, code="x", days=1, activated_at=bl.now() - timedelta(days=2), starts_at=bl.now() - timedelta(days=2),
        expires_at=bl.now() - timedelta(minutes=1),
    ))
    await session.commit()
    await ctg.send("/start")
    assert ctg.screen().text == t.USER_INACTIVE


# ---------------------------------------------------------------- creator


async def test_creator_login_and_panel(ctg, session, customer):
    creator = ctg.as_user(CREATOR_ID, first_name="Creator")
    token, _ = bl.sign_creator_token(TEST_SIGNING_KEY, user_id=CREATOR_ID, bot_id=BOT_ID)
    other_token, _ = bl.sign_creator_token(TEST_SIGNING_KEY, user_id=CREATOR_ID, bot_id=999)
    stolen, _ = bl.sign_creator_token(TEST_SIGNING_KEY, user_id=USER_ID, bot_id=0)
    await creator.send("/creator")
    assert "ورود سازنده" in creator.screen().text
    await creator.send(stolen)
    assert t.CREATOR_ERRORS["wrong_user"] in creator.screen().text
    await creator.send(other_token)
    assert t.CREATOR_ERRORS["wrong_bot"] in creator.screen().text
    await creator.send(token)
    assert "خوش آمدید، سازنده" in creator.screen().text
    assert CREATOR_ID in await bl.creator_ids(customer)
    # the token works only once
    await bl.logout_creator(customer, CREATOR_ID)
    await creator.send("/creator")
    await creator.send(token)
    assert t.CREATOR_ERRORS["used"] in creator.screen().text


async def test_creator_has_full_access_even_unlicensed_and_can_lock(ctg, session, customer):
    token, _ = bl.sign_creator_token(TEST_SIGNING_KEY, user_id=CREATOR_ID)
    creator = ctg.as_user(CREATOR_ID, first_name="Creator")
    await creator.send("/creator")
    await creator.send(token)
    await creator.send("/start")
    assert common.BTN_ADMIN in creator.screen().labels()  # creators are admins
    await creator.click_data(AdminCB(section="home"))
    assert t.BTN_CR_PANEL in creator.screen().labels()

    await bl.activate(customer, session, code_for(days=0), user_id=ADMIN_ID)
    await session.commit()
    await creator.click_data(BlCB(action="creator"))
    await creator.click(t.BTN_CR_LOCK)
    await creator.send("پرداخت انجام نشده")
    assert t.LOCKED_DONE in creator.screen().text
    await ctg.send("/start")
    assert ctg.screen().text == t.USER_INACTIVE
    admin = ctg.as_user(ADMIN_ID)
    await admin.send("/start")
    assert "متوقف شده" in admin.screen().text and "پرداخت انجام نشده" in admin.screen().text
    assert t.BTN_BL_SEND_CODE not in admin.screen().labels()
    await creator.click_data(BlCB(action="creator"))
    await creator.click(t.BTN_CR_UNLOCK)
    await ctg.send("/start")
    assert ctg.screen().text != t.USER_INACTIVE


async def test_non_creator_cannot_use_creator_buttons(ctg, session):
    await ctg.click_data(BlCB(action="lock"))
    assert t.NOT_CREATOR in ctg.alerts()


async def test_creator_login_rate_limited(ctg):
    await ctg.send("/creator")
    for _ in range(bl.CREATOR_MAX_TRIES):
        await ctg.send("SVC-wrong")
    await ctg.send("/creator")
    await ctg.send("SVC-wrong")
    assert t.CREATOR_ERRORS["too_many"] in ctg.screen().text


# ---------------------------------------------------------------- seller panel and shop


async def test_seller_issues_code_that_activates_on_customer(admin, session, customer):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="home"))
    assert t.BTN_CR_PANEL in admin.screen().labels()
    await admin.click(t.BTN_CR_PANEL)
    await admin.click(t.BTN_VD_ISSUE)
    await admin.send("abc")
    assert t.ERR_BOT_ID in admin.screen().text
    await admin.send(f"{BOT_ID}:AAE-token-part")  # a whole token is accepted
    await admin.click(t.BTN_VD_PERMANENT)
    await admin.send("400")
    assert t.ERR_DEADLINE in admin.screen().text
    await admin.send("7")
    await admin.send("مشتری علی")
    await admin.click(t.BTN_VD_CONFIRM)
    issued = (await session.execute(select(IssuedBotLicense))).scalar_one()
    assert issued.code in admin.screen().text and "آموزش نصب" in admin.screen().text
    assert (issued.bot_id, issued.days, issued.note) == (BOT_ID, 0, "مشتری علی")
    item = await bl.activate(customer, session, issued.code, user_id=ADMIN_ID)
    assert item.expires_at is None and item.nonce == issued.nonce
    await admin.click_data(VdCB(action="issued"))
    assert "تعداد: <b>1</b>" in admin.screen().text


async def test_seller_creator_token(admin, customer, ctg):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="vendor"))
    await admin.click(t.BTN_VD_TOKEN)
    await admin.click(t.BTN_VD_ALL_BOTS)
    token = admin.screen().text.split("<code>")[1].split("</code>")[0]
    creator = ctg.as_user(ADMIN_ID)
    await creator.send("/creator")
    await creator.send(token)
    assert "خوش آمدید، سازنده" in creator.screen().text


async def test_vendor_panel_hidden_on_customer_and_for_panel_admins(cadmin, admin, session, customer):
    await bl.activate(customer, session, code_for(days=0), user_id=ADMIN_ID)
    await session.commit()
    await cadmin.click_data(AdminCB(section="vendor"))
    assert t.VD_NOT_VENDOR in cadmin.alerts()
    with pytest.raises(bl.BotLicenseError):
        bl.creator_token(customer, user_id=ADMIN_ID)


async def test_shop_sells_license_and_lists_it_in_my_services(tg, admin, session, app):
    from app.db.models import Service
    from app.keyboards.common import ServiceCB

    session.add(BotLicensePlan(title="یک ماهه", days=30, price=500_000))
    await session.commit()
    await make_user(session, USER_ID, balance=100_000)
    await tg.send(f"/start bl_{BOT_ID}")
    assert any("یک ماهه" in label for label in tg.screen().labels())
    await tg.click("یک ماهه")
    assert "پیش‌فاکتور خرید ربات" in tg.screen().text
    await tg.click(t.BTN_SHOP_PAY)
    assert common.BTN_TOPUP_MISSING in tg.screen().labels()
    assert await session.scalar(select(func.count()).select_from(IssuedBotLicense)) == 0
    await make_user(session, USER_ID, balance=600_000)
    await tg.click(common.BTN_BACK)
    await tg.click("یک ماهه")
    await tg.click(t.BTN_SHOP_PAY)
    issued = (await session.execute(select(IssuedBotLicense))).scalar_one()
    text = tg.screen().text
    assert issued.code in text and "آموزش نصب" in text and "@BotFather" in text
    assert (issued.bot_id, issued.days, issued.buyer_id, issued.renewal) == (0, 30, USER_ID, False)
    service = await session.get(Service, issued.service_id)
    assert (service.kind, service.status, service.user_id) == ("botlicense", "pending", USER_ID)
    balance = (await session.execute(select(User.balance).where(User.id == USER_ID).execution_options(populate_existing=True))).scalar_one()
    assert balance == 100_000
    invoice = await session.get(Invoice, issued.invoice_id)
    assert invoice.kind == "bot_license" and invoice.amount == 500_000 and invoice.service_id == service.id
    sale = [msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=ADMIN_ID) if "فروش ربات" in msg_text(r)]
    assert sale and "زمان:" in sale[0] and invoice.code in sale[0]
    # «سرویس‌های من»
    await tg.click_data(MenuCB(action="services"))
    assert any("لایسنس ربات" in label for label in tg.screen().labels())
    await tg.click_data(ServiceCB(kind="botlicense", id=service.id))
    assert "هنوز فعال نشده" in tg.screen().text
    await tg.click_data(ServiceCB(kind="botlicense", id=service.id, action="renew"))
    assert t.RENEW_NOT_BOUND in tg.alerts()
    await tg.click_data(BsCB(action="pay", id=issued.plan_id, token="old"))
    assert t.SHOP_EXPIRED in tg.alerts()


async def test_activation_and_renewal_update_the_service(tg, session, app):
    from app.db.models import Service
    from app.keyboards.common import ServiceCB

    session.add(BotLicensePlan(title="یک ماهه", days=30, price=100_000))
    await session.commit()
    await make_user(session, USER_ID, balance=1_000_000)
    await tg.send("/start")
    await tg.click(t.BTN_SHOP_MENU)
    await tg.click("یک ماهه")
    await tg.click(t.BTN_SHOP_PAY)
    issued = (await session.execute(select(IssuedBotLicense))).scalar_one()
    # the customer's bot activates it (what the license server does on /api/v1/activate)
    issued.bound_bot_id, issued.bound_username, issued.bound_at = 777, "custbot", bl.now()
    await bl.recompute_service(session, issued.service_id)
    await session.commit()
    service = await session.get(Service, issued.service_id, populate_existing=True)
    assert service.status == "active"
    first_end = service.expires_at
    assert timedelta(days=29, hours=23) < first_end - bl.now() <= timedelta(days=30)
    await tg.click_data(ServiceCB(kind="botlicense", id=service.id))
    text = tg.screen().text
    assert "@custbot" in text and "تاریخ انقضا" in text and "روز" in text
    await tg.click(t.BTN_SVC_RENEW)
    await tg.click("یک ماهه")
    assert "پیش‌فاکتور تمدید" in tg.screen().text
    await tg.click(t.BTN_SHOP_PAY)
    assert "لایسنس تمدید شد" in tg.screen().text
    renewal = (await session.execute(select(IssuedBotLicense).where(IssuedBotLicense.renewal.is_(True)))).scalar_one()
    assert (renewal.bot_id, renewal.service_id) == (777, service.id)
    service = await session.get(Service, service.id, populate_existing=True)
    assert service.expires_at == first_end + timedelta(days=30)
    assert any("تمدید لایسنس ربات" in msg_text(r) for r in tg.sent(TEXT_METHODS, chat_id=ADMIN_ID))


async def test_admin_revoke_and_extend_from_issued_card(admin, session, app):
    from app.db.models import Service

    issued = await bl.issue(app, session, bot_id=0, days=30, deadline_days=7, admin_id=ADMIN_ID)
    issued.bound_bot_id, issued.bound_at = 999, bl.now()
    await session.commit()
    await admin.send("/start")
    await admin.click_data(VdCB(action="card", id=issued.id))
    await admin.click(t.BTN_VD_EXTEND)
    await admin.send("15")
    assert t.EXTENDED in admin.screen().text
    renewal = (await session.execute(select(IssuedBotLicense).where(IssuedBotLicense.renewal.is_(True)))).scalar_one()
    assert (renewal.bot_id, renewal.days) == (999, 15)
    await admin.click(t.BTN_VD_REVOKE)
    await admin.click(t.BTN_VD_SKIP)
    await session.refresh(issued)
    assert issued.revoked
    await admin.click(t.BTN_VD_UNREVOKE)
    await session.refresh(issued)
    assert not issued.revoked
    assert await session.scalar(select(func.count()).select_from(Service)) == 0


async def test_shop_menu_button(tg, session):
    await tg.send("/start")
    assert t.BTN_SHOP_MENU not in tg.screen().labels()
    session.add(BotLicensePlan(title="دائمی", days=0, price=5_000_000))
    await session.commit()
    await tg.send("/start")
    await tg.click(t.BTN_SHOP_MENU)
    assert any("دائمی" in label for label in tg.screen().labels())
    assert "Bot ID" not in tg.screen().text


async def test_deep_link_on_customer_bot_shows_normal_menu(ctg, customer, session):
    await bl.activate(customer, session, code_for(days=0), user_id=ADMIN_ID)
    await session.commit()
    await ctg.send(f"/start bl_{BOT_ID}")
    assert common.BTN_BUY_VPN in ctg.screen().labels()


async def test_seller_plans_crud(admin, session):
    await admin.send("/start")
    await admin.click_data(VdCB(action="plans"))
    await admin.click(t.BTN_VD_ADD_PLAN)
    await admin.send("سالانه")
    await admin.send("365")
    await admin.send("3,000,000")
    await admin.click(t.BTN_VD_CONFIRM)
    plan = (await session.execute(select(BotLicensePlan))).scalar_one()
    assert (plan.title, plan.days, plan.price) == ("سالانه", 365, 3_000_000)
    await admin.click_data(VdCB(action="plan", id=plan.id))
    await admin.click(t.BTN_VD_PLAN_OFF)
    await session.refresh(plan)
    assert not plan.is_active
    await admin.click(t.BTN_VD_PLAN_DEL)
    await admin.click(t.BTN_VD_DEL_OK)
    assert await session.scalar(select(func.count()).select_from(BotLicensePlan)) == 0


# ---------------------------------------------------------------- worker


async def test_jobs_skip_while_unlicensed(customer, session, app):
    calls = []

    async def job(ctx):
        calls.append(1)
        return "ran"

    gated = licensed(job)
    assert await gated({"app": customer}) is None and not calls
    assert await gated({"app": app}) == "ran"
    await bl.activate(customer, session, code_for(days=0), user_id=ADMIN_ID)
    await session.commit()
    bl.invalidate(customer)
    assert await gated({"app": customer}) == "ran"


async def test_expiry_warning_once(customer, session, ctg):
    session.add(BotLicenseActivation(
        nonce=9, code="x", days=30, activated_at=bl.now(), starts_at=bl.now() - timedelta(days=28),
        expires_at=bl.now() + timedelta(days=2),
    ))
    await session.commit()
    bot = ctg.bot
    assert await warn_license_expiry(customer, bot) == 1
    assert await warn_license_expiry(customer, bot) == 0


async def test_seller_deletes_a_license_and_sets_the_server_address(admin, session, session_factory, app):
    issued = await bl.issue(app, session, bot_id=0, days=30, deadline_days=7, admin_id=ADMIN_ID)
    await session.commit()
    await admin.send("/start")
    await admin.click_data(VdCB(action="card", id=issued.id))
    await admin.click(t.BTN_VD_DELETE)
    assert "حذف لایسنس" in admin.screen().text
    await admin.click(t.BTN_VD_DEL_OK)
    assert t.ISSUED_DELETED.format(id=issued.id) in admin.screen().text
    async with session_factory() as s:
        assert await s.scalar(select(func.count()).select_from(IssuedBotLicense)) == 0

    await admin.click_data(VdCB(action="addr"))
    assert "آدرس سرور لایسنس" in admin.screen().text
    await admin.click(t.BTN_VD_ADDR_SET)
    await admin.send("license.example.com")
    assert t.VD_ADDRESS_SAVED in admin.screen().text
    assert await app.settings.get(K.LICENSE_PUBLIC_URL) == f"http://license.example.com:{app.config.license_server_port}"
    assert "curl -fsSL http://license.example.com:" in admin.screen().text
    await admin.click(t.BTN_VD_ADDR_CLEAR)
    assert await app.settings.get(K.LICENSE_PUBLIC_URL) == ""


async def test_customer_admin_sees_why_and_can_enter_a_new_server(cadmin, customer, session):
    await bl.activate(customer, session, code_for(), user_id=ADMIN_ID)
    await session.commit()
    await customer.settings.set(K.BOT_VENDOR_BOT, "sellerbot")
    # the seller disabled it (as learned from a signed check answer)
    for row in (await session.execute(select(BotLicenseActivation))).scalars():
        row.revoked = True
    await session.commit()
    await customer.settings.set(K.BOT_LICENSE_STATE, {"why": "revoked", "note": "تخلف"})
    bl.invalidate(customer)
    await cadmin.send("/start")
    screen = cadmin.screen()
    assert "توسط سازنده غیرفعال" in screen.text and "تخلف" in screen.text
    assert t.BTN_BL_SUPPORT in screen.labels() and t.BTN_BL_NEW in screen.labels()


async def test_delivery_offers_install_choice_when_hosting_enabled(tg, session, app):
    from app.services.settings import K

    await app.settings.set(K.MANAGED_HOSTING_ENABLED, True)
    session.add(BotLicensePlan(title="یک ماهه", days=30, price=0))
    await session.commit()
    await make_user(session, USER_ID, balance=0)
    await tg.send(f"/start bl_{BOT_ID}")
    await tg.click("یک ماهه")
    await tg.click(t.BTN_SHOP_PAY)
    text = tg.screen().text
    assert "چطور راه‌اندازی" in text and "روی سرور ما" in text
    labels = tg.screen().labels()
    assert any("نصب روی سرور خودم" in l for l in labels)
    assert any("میزبانی روی سرور ما" in l for l in labels)


async def test_revoke_notifies_buyer_and_suspends_service(admin, tg, session, app):
    import datetime as _dt
    from aiogram.methods import SendMessage
    from app.db.enums import ServiceStatus
    from app.db.models import Service

    await make_user(session, USER_ID)
    svc = Service(user_id=USER_ID, kind="botlicense", title="لایسنس ربات", price=0,
                  status=ServiceStatus.ACTIVE.value)
    session.add(svc)
    await session.flush()
    now = _dt.datetime.now(_dt.timezone.utc)
    session.add(IssuedBotLicense(nonce=98765, bot_id=BOT_ID, days=30, activate_before=now, code="SVL-REVOKE",
                                 buyer_id=USER_ID, service_id=svc.id, bound_bot_id=BOT_ID,
                                 bound_username="cust", bound_at=now))
    await session.commit()
    item = (await session.execute(select(IssuedBotLicense).where(IssuedBotLicense.code == "SVL-REVOKE"))).scalar_one()

    await admin.click_data(VdCB(action="revoke", id=item.id))
    await admin.send("نقض قوانین استفاده")

    sent = [r for r in admin.sent(TEXT_METHODS) if int(getattr(r, "chat_id", 0)) == USER_ID]
    assert sent and "غیرفعال شد" in msg_text(sent[-1]) and "نقض قوانین استفاده" in msg_text(sent[-1])
    await session.refresh(svc)
    assert svc.status == ServiceStatus.SUSPENDED.value
