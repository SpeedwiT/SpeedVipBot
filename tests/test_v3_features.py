"""v3.0.0 feature tests: timed festival discounts, downstream license delivery & My Services,
rich admin/creator relay screens, and main menu greeting spacing."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import select

from app.bot_setup import create_bot, create_dispatcher
from app.core.context import build_app
from aiogram.types import Contact
from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod, ProductKind, ServiceStatus
from app.db.models import Admin, Invoice, Service
from app.keyboards.admin import SettingsCB, ThemeCB
from app.keyboards.botlicense import VdCB
from app.keyboards.common import AdminCB, MenuCB, ServiceCB
from app.services import botlicense as bl
from app.services import festival, phone_verify, purchase, rates, relay
from app.services.settings import K
from app.texts import common
from app.ui.buttons import Kb, blue, green, red
from app.ui.emoji import EMPTY, apply_to_markup
from tests.conftest import TEST_SIGNING_KEY
from tests.factories import make_user
from tests.tg import TEXT_METHODS, MockSession, TgClient, msg_text

USER_ID = 61001
ADMIN_ID = 1000
CREATOR_ID = 4242


@pytest.fixture
async def customer_app(config, session_factory, redis, queue):
    app = build_app(config.model_copy(update={"license_signing_key": None}), session_factory, redis, queue)
    yield app
    await app.close()


@pytest.fixture
def ctg(customer_app):
    from app.handlers import get_routers

    for router in get_routers():
        router._parent_router = None
    session = MockSession()
    dp = create_dispatcher(customer_app, MemoryStorage(), throttle=False)
    bot = create_bot(customer_app, session=session)
    return TgClient(dp, bot, session, user_id=USER_ID, first_name="Reza", username="reza")


# ------------------------------------------------------------------ 1. Main menu greeting spacing


def test_main_menu_greeting_spacing():
    assert "سلام <b>{name}</b> عزیز 👋\n\n{welcome}\n\n" in common.MAIN_MENU_RICH


# ------------------------------------------------------------------ 2. Timed festival discounts


async def test_festival_duration_and_scoping(app, session):
    await make_user(session, USER_ID, balance=500_000)
    await session.commit()

    now = datetime.now(timezone.utc)
    cfg = festival.make_duration_festival(title="جشنواره یلدا", percent=20, days=7, scope="vpn", now=now)
    await festival.save_festival(app, cfg)

    # Matching kind gets 20% off via purchase.quote_price
    q_vpn = await purchase.quote_price(
        session, user_id=USER_ID, kind=ProductKind.VPN, base_price=100_000, code=None, app=app
    )
    assert q_vpn.discount_amount == 20_000
    assert q_vpn.final_price == 80_000

    # Non-matching kind gets 0 off
    q_vps = await purchase.quote_price(
        session, user_id=USER_ID, kind=ProductKind.VPS, base_price=100_000, code=None, app=app
    )
    assert q_vps.discount_amount == 0
    assert q_vps.final_price == 100_000

    # Expired festival gets 0 off
    after = now + timedelta(days=8)
    final_exp, disc_exp, _ = await festival.apply_festival_price(app, 100_000, kind=ProductKind.VPN.value, now=after)
    assert disc_exp == 0
    assert final_exp == 100_000


async def test_festival_jalali_date_range(app, session):
    await make_user(session, USER_ID + 1, balance=500_000)
    await session.commit()

    tz = app.config.tz
    starts = festival.parse_festival_datetime("1405/09/20 00:00", tz)
    ends = festival.parse_festival_datetime("1405/09/27 23:59", tz)
    assert starts is not None and ends is not None and ends > starts

    await festival.save_festival(
        app,
        {
            "enabled": True,
            "title": "جشنواره پاییزه",
            "percent": 0,
            "amount": 15_000,
            "scope": "all",
            "starts_at": starts.isoformat(),
            "ends_at": ends.isoformat(),
        },
    )

    inside = starts + timedelta(days=2)
    final_in, disc_in, _ = await festival.apply_festival_price(
        app, 100_000, kind=ProductKind.DOMAIN.value, now=inside
    )
    assert disc_in == 15_000
    assert final_in == 85_000

    before = starts - timedelta(hours=1)
    final_before, disc_before, _ = await festival.apply_festival_price(
        app, 100_000, kind=ProductKind.DOMAIN.value, now=before
    )
    assert disc_before == 0
    assert final_before == 100_000


# ------------------------------------------------------------------ 3. Downstream relay delivery & My Services


async def test_downstream_relay_delivery_and_my_services(customer_app, ctg, session):
    await make_user(session, ADMIN_ID, balance=0)
    await make_user(session, USER_ID, balance=100_000)
    bot_code = bl.sign_license(TEST_SIGNING_KEY, bot_id=123456789, days=30, deadline_days=7)[0]
    await bl.activate(customer_app, session, bot_code, user_id=ADMIN_ID)
    svc = Service(
        user_id=USER_ID,
        kind=ProductKind.BOTLICENSE.value,
        title="لایسنس ربات · پلن یکماهه",
        price=200_000,
        status=ServiceStatus.PENDING.value,
    )
    session.add(svc)
    await session.flush()

    code = bl.sign_license(TEST_SIGNING_KEY, bot_id=0, days=30, deadline_days=7)[0]
    order = {
        "service_id": svc.id,
        "customer_id": USER_ID,
        "customer_name": "Reza",
        "days": 30,
        "customer_paid": 200_000,
        "status": "delivered",
        "license_code": code,
        "install_command": "bash <(curl -fsSL https://speedit.tr/license/install)",
    }
    await relay.save_relay_order(customer_app, svc.id, order)
    await relay.deliver_to_customer(customer_app, ctg.bot, session, order)
    await session.commit()

    # Check rich delivery message sent to customer
    sent = [c for c in ctg.session.requests if isinstance(c, TEXT_METHODS) and getattr(c, "chat_id", None) == USER_ID]
    assert sent
    delivery_msg = msg_text(sent[-1])
    assert "لایسنس اختصاصی ربات شما صادر و فعال شد" in delivery_msg
    assert f"#{svc.id}" in delivery_msg
    assert code in delivery_msg
    assert "speedit.tr/license/install" in delivery_msg

    # Verify CopyTextButton and quick guide buttons exist
    markup = sent[-1].reply_markup
    flat_buttons = [btn for row in markup.inline_keyboard for btn in row]
    copy_texts = [btn.copy_text.text for btn in flat_buttons if getattr(btn, "copy_text", None)]
    assert code in copy_texts
    assert "bash <(curl -fsSL https://speedit.tr/license/install)" in copy_texts
    assert any("نصب روی هاست" in btn.text for btn in flat_buttons)
    assert any("راهنمای سرور لینوکس" in btn.text for btn in flat_buttons)

    # Verify service appears & opens cleanly in My Services without "این سرویس پیدا نشد"
    await ctg.send("/start")
    await ctg.click_data(MenuCB(action="services").pack())
    await ctg.click_data(ServiceCB(kind="botlicense", id=svc.id, action="view").pack())
    view_text = ctg.screen().text
    assert "این سرویس پیدا نشد" not in view_text
    assert code in view_text

    # Open Linux guide and cPanel host guide for this downstream service
    await ctg.click_data(ServiceCB(kind="botlicense", id=svc.id, action="guide").pack())
    assert "این سرویس پیدا نشد" not in ctg.screen().text
    assert code in ctg.screen().text

    await ctg.click_data(ServiceCB(kind="botlicense", id=svc.id, action="hostguide").pack())
    assert "این سرویس پیدا نشد" not in ctg.screen().text
    assert "cPanel" in ctg.screen().text or "هاست" in ctg.screen().text


# ------------------------------------------------------------------ 4. Creator relay approval screen


async def test_creator_relay_approve_has_no_customer_install_buttons(app, tg, session):
    await make_user(session, ADMIN_ID, balance=0)
    await session.commit()

    req_id = 7
    await app.settings.set(
        K.VENDOR_RELAY_REQUESTS,
        {
            str(req_id): {
                "id": req_id,
                "bot_id": 9128989007,
                "bot_username": "shopfullvip_bot",
                "admin_id": ADMIN_ID,
                "customer_id": USER_ID,
                "customer_name": "Ali",
                "days": 30,
                "amount": 0,
                "customer_paid": 200_000,
                "status": "awaiting_payment",
            }
        },
    )

    creator_tg = tg.as_user(ADMIN_ID, first_name="Creator", username="creator")
    await creator_tg.send("/start")
    await creator_tg.click_data(VdCB(action="relays").pack())
    await creator_tg.click_data(VdCB(action="relay_ok", id=req_id).pack())

    screen = creator_tg.screen()
    assert f"درخواست #{req_id}" in screen.text
    assert "تایید و لایسنس صادر شد" in screen.text
    assert "@shopfullvip_bot" in screen.text
    assert "طبق توافق" in screen.text
    assert "200,000" in screen.text

    # Creator screen must NOT show customer install package/guide buttons
    labels = screen.labels()
    assert not any("دریافت فایل نصبی هاست" in lbl for lbl in labels)
    assert not any("راهنمای نصب هاست" in lbl for lbl in labels)
    assert any("کپی کد لایسنس" in lbl for lbl in labels)


# ------------------------------------------------------------------ 5. First-time VPN buyer special offer


async def test_first_vpn_offer_one_time_only(app, session):
    uid = USER_ID + 50
    await make_user(session, uid, balance=500_000)
    await session.commit()

    await festival.save_first_vpn_offer(
        app, {"enabled": True, "title": "🎁 هدیه اولین خرید", "percent": 30, "amount": 0}
    )

    # First-time buyer gets 30% off VPN
    q1 = await purchase.quote_price(
        session, user_id=uid, kind=ProductKind.VPN, base_price=100_000, code=None, app=app
    )
    assert q1.discount_amount == 30_000
    assert q1.final_price == 70_000

    # Non-VPN product does NOT get the VPN first-purchase offer
    q_vps = await purchase.quote_price(
        session, user_id=uid, kind=ProductKind.VPS, base_price=100_000, code=None, app=app
    )
    assert q_vps.discount_amount == 0

    # After 1 paid VPN service, offer is no longer applied
    session.add(
        Service(
            user_id=uid,
            kind=ProductKind.VPN.value,
            title="VPN 1",
            price=70_000,
            status=ServiceStatus.ACTIVE.value,
        )
    )
    await session.commit()

    q2 = await purchase.quote_price(
        session, user_id=uid, kind=ProductKind.VPN, base_price=100_000, code=None, app=app
    )
    assert q2.discount_amount == 0
    assert q2.final_price == 100_000


# ------------------------------------------------------------------ 7. Phone verification gate


def test_phone_normalization_and_iran_check():
    assert phone_verify.normalize_phone("09123456789") == "+989123456789"
    assert phone_verify.normalize_phone("989123456789") == "+989123456789"
    assert phone_verify.normalize_phone("+1 415-555-1234") == "+14155551234"
    assert phone_verify.is_iran_phone("09123456789") is True
    assert phone_verify.is_iran_phone("+14155551234") is False


async def test_phone_verify_gate_and_iran_only(app, tg, session):
    await make_user(session, tg.user_id, balance=0)
    await make_user(session, ADMIN_ID, balance=0)
    await session.commit()

    await app.settings.set(K.PHONE_VERIFY_ENABLED, True)
    await app.settings.set(K.PHONE_VERIFY_IRAN_ONLY, True)

    # Unverified user gets gated on /start AND on any inline button tap
    await tg.send("/start")
    assert "تایید شماره تماس" in tg.screen().text
    await tg.click_data(MenuCB(action="wallet").pack())
    assert "تایید شماره تماس" in tg.screen().text

    # Non-Iranian contact rejected when iran_only=True
    await tg.send_message_object(contact=Contact(phone_number="+14155551234", first_name="Ali", user_id=tg.user_id))
    assert "شماره ایران" in tg.screen().text
    assert await phone_verify.is_verified(app, tg.user_id) is False

    # Iranian contact accepted and opens main menu
    reqs = await tg.send_message_object(contact=Contact(phone_number="09123456789", first_name="Ali", user_id=tg.user_id))
    assert await phone_verify.get_phone(app, tg.user_id) == "+989123456789"
    assert any("ثبت و تایید شد" in (getattr(r, "text", "") or "") for r in reqs)

    # Admin dedicated screen & toggles work
    admin_tg = tg.as_user(ADMIN_ID, first_name="Admin", username="boss")
    await admin_tg.send("/start")
    await admin_tg.click_data(AdminCB(section="phone_verify").pack())
    assert "مدیریت احراز هویت شماره تماس" in admin_tg.screen().text
    await admin_tg.click_data(SettingsCB(action="phone_toggle").pack())
    assert await app.settings.get(K.PHONE_VERIFY_ENABLED) is False
    await admin_tg.click_data(SettingsCB(action="phone_iran").pack())
    assert await app.settings.get(K.PHONE_VERIFY_IRAN_ONLY) is False


# ------------------------------------------------------------------ 8. Free (0 Toman) VPN & Virtual pricing


async def test_free_product_pricing_and_checkout(app, session):
    uid = USER_ID + 60
    await make_user(session, uid, balance=0)
    await session.commit()

    assert rates.price_input("0", 0, 1_000_000_000) == 0
    q = await purchase.quote_price(session, user_id=uid, kind=ProductKind.VPN, base_price=0, code=None, app=app)
    assert q.final_price == 0
    res = await purchase.checkout(
        session, app, user_id=uid, kind=ProductKind.VIRTUAL, quote=q, title="خدمات رایگان"
    )
    assert res.invoice.amount == 0


# ------------------------------------------------------------------ 9. Direct GitHub sync & update notifications


def test_structured_changelog_categorizes_features_and_fixes():
    from app.services import github_updater

    text = github_updater.format_structured_changelog(
        [
            "a1b2c3d feat(admin): add direct github sync",
            "e4f5a6b fix(updater): resolve host cron notification bug",
            "7c8d9e0 perf: speed up webhook startup",
        ],
        notes="نسخه جدید آماده نصب است",
    )
    assert "توضیحات سازنده" in text
    assert "قابلیت‌های جدید" in text
    assert "add direct github sync" in text
    assert "باگ‌های رفع‌شده" in text
    assert "resolve host cron notification bug" in text
    assert "سایر بهبودها" in text


async def test_github_sync_payload_and_customer_apply(app, tmp_path, monkeypatch):
    from app.services import botlicense as bl
    from app.services import licserver

    await app.settings.set(K.GITHUB_REPO, "SpeedwiT/SpeedVipBot")
    await app.settings.set(K.GITHUB_BRANCH, "main")
    await app.settings.set(K.GITHUB_TOKEN, "ghp_secret_creator_token_123")
    await app.settings.set(K.UPDATE_NOTES, "رفع باگ و افزودن امکانات جدید")

    payload = await licserver._github_sync_payload(app)
    assert payload["repo"] == "SpeedwiT/SpeedVipBot"
    assert payload["branch"] == "main"
    assert payload["token"] == "ghp_secret_creator_token_123"
    assert payload["notes"] == "رفع باگ و افزودن امکانات جدید"

    # Simulate customer bot receiving signed /api/v1/check data
    await app.settings.set(K.GITHUB_REPO, "")
    await app.settings.set(K.GITHUB_TOKEN, "")
    await app.settings.set(K.UPDATE_NOTES, "")
    monkeypatch.setattr(bl, "is_vendor", lambda _app: False)
    monkeypatch.setattr(app.config, "control_dir", str(tmp_path))

    await bl._apply_learned_github(app, {"github": payload})

    assert await app.settings.get(K.GITHUB_REPO) == "SpeedwiT/SpeedVipBot"
    assert await app.settings.get(K.GITHUB_BRANCH) == "main"
    assert await app.settings.get(K.GITHUB_TOKEN) == "ghp_secret_creator_token_123"
    assert await app.settings.get(K.UPDATE_NOTES) == "رفع باگ و افزودن امکانات جدید"
    sync_file = tmp_path / "github_sync.json"
    assert sync_file.is_file()
    assert "ghp_secret_creator_token_123" in sync_file.read_text(encoding="utf-8")


async def test_host_auto_check_sends_structured_notification(app, tg, session, monkeypatch):
    from app.jobs import updater as updater_job
    from app.services import botlicense as bl
    from app.services import github_updater

    await make_user(session, ADMIN_ID, balance=0)
    await session.commit()

    monkeypatch.setattr(bl, "is_vendor", lambda _app: False)
    monkeypatch.setattr(github_updater, "is_host_environment", lambda _app: True)
    monkeypatch.setattr(app.config, "admin_ids", {ADMIN_ID})

    async def fake_check(_app, *, http_client=None):
        return github_updater.HostCheckResult(
            ok=True,
            source="github",
            current="1111111",
            latest="2222222",
            update_available=True,
            changes=[
                "2222222 feat(shop): add instant file delivery",
                "1999999 fix(host): fix cron update trigger",
            ],
            notes="آپدیت مهم امنیتی",
            repo="SpeedwiT/SpeedVipBot",
            branch="main",
            private=True,
        )

    monkeypatch.setattr(github_updater, "check_host_updates", fake_check)
    sent_messages: list[tuple[int, str]] = []

    async def fake_safe_send(_bot, chat_id, text, reply_markup=None):
        sent_messages.append((chat_id, text))
        return True

    monkeypatch.setattr(updater_job, "safe_send", fake_safe_send)
    await app.redis.delete(updater_job.CHECK_THROTTLE_KEY)
    await app.redis.delete(updater_job.NOTIFIED_KEY.format(build="2222222"))

    ok = await updater_job.auto_check({"app": app, "bot": tg.bot})
    assert ok is True
    assert len(sent_messages) == 1
    assert sent_messages[0][0] == ADMIN_ID
    assert "قابلیت‌های جدید" in sent_messages[0][1]
    assert "باگ‌های رفع‌شده" in sent_messages[0][1]
    assert "آپدیت مهم امنیتی" in sent_messages[0][1]

