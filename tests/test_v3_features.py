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


# ------------------------------------------------------------------ 10. User Services, Full Panel Manage & Linux Panel Installer


async def test_admin_user_services_management(app, tg, session, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from app.db.enums import PanelType, ServiceStatus
    from app.db.models import Panel, Service, VpnAccount
    from app.handlers.admin.user_services import UserSvcCB
    from app.services import panels
    from app.services.panels.base import VpnUserInfo

    await make_user(session, ADMIN_ID, balance=0)
    await make_user(session, USER_ID, balance=0)
    panel = Panel(
        name="Test Marzban",
        type=PanelType.MARZBAN.value,
        base_url="https://panel.example.com:8000",
        username="admin",
        password_enc="enc",
        is_active=True,
    )
    session.add(panel)
    await session.flush()

    svc = Service(
        user_id=USER_ID,
        kind=ProductKind.VPN.value,
        title="VIP 50G",
        price=100_000,
        status=ServiceStatus.ACTIVE.value,
        expires_at=datetime.now(timezone.utc) + timedelta(days=10),
    )
    session.add(svc)
    await session.flush()
    acc = VpnAccount(service_id=svc.id, panel_id=panel.id, username="ali_vpn", data_limit_gb=50, days=30, used_bytes=1024**3)
    session.add(acc)
    await session.commit()

    calls: list[str] = []

    class FakeClient:
        async def get_user(self, username, panel_ref=None):
            return VpnUserInfo(username=username, status="active", used_bytes=1024**3, data_limit_bytes=50 * 1024**3, expire_at=svc.expires_at, sub_url="https://sub.example.com/u")

        async def set_user_enabled(self, username, enabled, *, panel_ref=None):
            calls.append(f"enabled:{enabled}")

        async def renew_user(self, username, *, data_limit_bytes, expire_at, reset_usage=True, panel_ref=None):
            calls.append(f"renew:{reset_usage}")
            return await self.get_user(username)

        async def reset_user_traffic(self, username, *, panel_ref=None):
            calls.append("reset")
            return await self.get_user(username)

        async def delete_user(self, username, panel_ref=None):
            calls.append("delete")

    monkeypatch.setattr(panels, "get_client", lambda _p, _a: FakeClient())

    admin_tg = tg.as_user(ADMIN_ID, first_name="Boss", username="boss")
    await admin_tg.send("/start")
    await admin_tg.click_data(UserSvcCB(action="list", user_id=USER_ID).pack())
    assert "ali_vpn" in admin_tg.screen().text

    await admin_tg.click_data(UserSvcCB(action="view", user_id=USER_ID, service_id=svc.id).pack())
    assert "مدیریت سرویس" in admin_tg.screen().text

    await admin_tg.click_data(UserSvcCB(action="disable", user_id=USER_ID, service_id=svc.id).pack())
    assert "enabled:False" in calls
    await admin_tg.click_data(UserSvcCB(action="enable", user_id=USER_ID, service_id=svc.id).pack())
    assert "enabled:True" in calls
    await admin_tg.click_data(UserSvcCB(action="reset", user_id=USER_ID, service_id=svc.id).pack())
    assert "reset" in calls
    await admin_tg.click_data(UserSvcCB(action="renew", user_id=USER_ID, service_id=svc.id, arg="30").pack())
    assert any(c.startswith("renew:") for c in calls)
    await admin_tg.click_data(UserSvcCB(action="delete_ok", user_id=USER_ID, service_id=svc.id).pack())
    assert "delete" in calls


async def test_admin_full_panel_manage_and_linux_installer(app, tg, session, tmp_path, monkeypatch):
    from app.db.enums import PanelType
    from app.db.models import Panel
    from app.handlers.admin.panel_install import PiCB
    from app.handlers.admin.panel_manage import PmCB
    from app.services import github_updater, panel_installer as pi, panels, updater
    from app.services.panels.base import InboundInfo, PanelStatus, VpnUserInfo

    await make_user(session, ADMIN_ID, balance=0)
    panel = Panel(
        name="Sanaei Main",
        type=PanelType.XUI.value,
        base_url="https://xui.example.com:2053",
        username="admin",
        password_enc="enc",
        is_active=True,
    )
    session.add(panel)
    await session.commit()

    class FakePanelClient:
        async def system_status(self):
            return PanelStatus(version="2.5.0", cpu_cores=4, cpu_percent=18.5, mem_used=2 * 1024**3, mem_total=8 * 1024**3, core_running=True, users_total=12, users_active=10, users_online=4)

        async def list_inbounds(self):
            return [InboundInfo(id="1", name="VLESS-443", protocol="vless", port=443)]

        async def list_users(self, *, offset=0, limit=15, search=""):
            return [VpnUserInfo(username="reza_01", status="active", used_bytes=512 * 1024**2, data_limit_bytes=20 * 1024**3, expire_at=None)], 1

    monkeypatch.setattr(panels, "get_client", lambda _p, _a: FakePanelClient())

    admin_tg = tg.as_user(ADMIN_ID, first_name="Boss", username="boss")
    await admin_tg.send("/start")
    await admin_tg.click_data(PmCB(action="home", panel_id=panel.id).pack())
    assert "18.5%" in admin_tg.screen().text
    assert "Sanaei Main" in admin_tg.screen().text

    await admin_tg.click_data(PmCB(action="inbounds", panel_id=panel.id).pack())
    assert "VLESS-443" in admin_tg.screen().text

    await admin_tg.click_data(PmCB(action="users", panel_id=panel.id, page=0).pack())
    assert "reza_01" in admin_tg.screen().text

    # Shared hosting blocks auto-installer cleanly
    monkeypatch.setattr(github_updater, "is_host_environment", lambda _a: True)
    await admin_tg.click_data(PiCB(action="start").pack())
    assert "فقط روی سرور لینوکس" in admin_tg.screen().text

    # Linux mode writes install request & diagnoses errors
    monkeypatch.setattr(github_updater, "is_host_environment", lambda _a: False)
    monkeypatch.setattr(updater, "agent_installed", lambda _a: True)
    monkeypatch.setattr(app.config, "control_dir", str(tmp_path))

    req_id = pi.start_install(
        app,
        pi.PanelInstallSpec(panel_type="marzban", host="1.2.3.4", port=8000, db_type="sqlite", ssl_mode="selfsigned", admin_user="admin", admin_pass="Secret123"),
    )
    assert req_id.startswith("pi-")
    assert (tmp_path / "panel_install_req.json").is_file()
    assert (tmp_path / "request.json").is_file()
    assert "Self-Signed" in pi.diagnose_error("certbot failed", "acme challenge error")


# ------------------------------------------------------------------ 11. BackPack Tunnel Manager


async def test_backpack_tunnel_manager_and_handlers(app, tg, session, tmp_path, monkeypatch):
    from app.handlers.admin.tunnels import TnCB
    from app.services import github_updater, tunnel_manager as tm, updater

    await make_user(session, ADMIN_ID, balance=0)
    await session.commit()

    assert tm.parse_forward_ports("443, 8443 2053=127.0.0.1:2053") == ["443", "8443", "2053=127.0.0.1:2053"]
    assert "SSH" in tm.diagnose_tunnel_error("Permission denied (publickey,password)")

    monkeypatch.setattr(github_updater, "is_host_environment", lambda _a: False)
    monkeypatch.setattr(updater, "agent_installed", lambda _a: True)
    monkeypatch.setattr(app.config, "control_dir", str(tmp_path))

    entry = {
        "name": "iran1",
        "tunnel_type": "backpack",
        "order": "iran_first",
        "iran_host": "5.160.10.20",
        "iran_ssh_port": 22,
        "iran_user": "root",
        "iran_pass": "SecretSSH",
        "tunnel_port": 7070,
        "forward_ports": ["443", "8443"],
        "transport": "tcpmux",
        "token": "tok123",
        "iran_status": "فعال ✅",
        "kharej_status": "فعال ✅",
    }
    await tm.upsert_tunnel(app, entry)
    req_id = tm.start_tunnel_op(app, "install", entry)
    assert req_id.startswith("tn-")
    assert (tmp_path / "tunnel_req.json").is_file()
    assert (tmp_path / "request.json").is_file()

    async def fake_ping(_h, _p, timeout=2.0):
        return 24.5

    monkeypatch.setattr(tm, "measure_tcp_ping", fake_ping)

    admin_tg = tg.as_user(ADMIN_ID, first_name="Boss", username="boss")
    await admin_tg.send("/start")
    await admin_tg.click_data(TnCB(action="home").pack())
    assert "iran1" in admin_tg.screen().text
    assert "24.5 ms" in admin_tg.screen().text

    await admin_tg.click_data(TnCB(action="view", arg="iran1").pack())
    assert "443, 8443" in admin_tg.screen().text
    assert "tcpmux" in admin_tg.screen().text


# ------------------------------------------------------------------ 12. Product max_per_user, Account Phone & Diag Throttle


async def test_product_max_per_user_and_account_phone(app, tg, session):
    from app.db.enums import ServiceStatus
    from app.db.models import Category, Panel, Product, Service
    from app.keyboards.common import MenuCB
    from app.services import phone_verify, purchase, vpn as vpn_svc

    await make_user(session, tg.user_id, balance=500_000)
    await phone_verify.save_phone(app, tg.user_id, "09123456789")

    panel = Panel(name="P1", type="marzban", base_url="https://p.example.com", username="a", password_enc="e", is_active=True)
    session.add(panel)
    await session.flush()
    cat = Category(kind=ProductKind.VPN.value, title="VIP", panel_id=panel.id, is_active=True)
    session.add(cat)
    await session.flush()
    prod = Product(
        kind=ProductKind.VPN.value,
        category_id=cat.id,
        title="Once Only",
        price=50_000,
        data_gb=10,
        days=30,
        panel_id=panel.id,
        specs={"max_per_user": 1},
        is_active=True,
    )
    session.add(prod)
    await session.commit()

    assert purchase.product_max_per_user(prod) == 1
    order1 = await vpn_svc.load_order(app, session, tg.user_id, {"flow": "buy", "pid": prod.id, "username": "u1"})
    assert order1.product_id == prod.id

    session.add(Service(user_id=tg.user_id, product_id=prod.id, kind=ProductKind.VPN.value, title="Once Only", price=50_000, status=ServiceStatus.ACTIVE.value))
    await session.commit()

    import pytest
    with pytest.raises(vpn_svc.OrderError):
        await vpn_svc.load_order(app, session, tg.user_id, {"flow": "buy", "pid": prod.id, "username": "u2"})

    await tg.send("/start")
    await tg.click_data(MenuCB(action="account").pack())
    assert "+989123456789" in tg.screen().text


# ------------------------------------------------------------------ 13. Telegram Wallet (TON)


async def test_telegram_wallet_ton_payment_and_admin_notice(app, tg, session, monkeypatch):
    from app.services.payments import tg_wallet, topup

    await make_user(session, ADMIN_ID, balance=0)
    await make_user(session, tg.user_id, balance=0)
    await session.commit()

    await app.settings.set(K.USD_RATE, 70_000)
    await app.settings.set(K.TG_WALLET_ENABLED, False)
    await app.settings.set(K.TG_WALLET_ADDRESS, "")

    # Hidden when admin wallet is disabled
    assert await topup.tg_wallet_ready(app) is False
    assert "tg_wallet" not in await topup.available_methods(app, session)

    # Enable with valid TON address
    ton_addr = "UQBvW8Z5huBkMJYdnfAEM5JqTNkuWX3diqYENkWsIL0XggGG"
    assert tg_wallet.is_valid_ton_address(ton_addr) is True
    await app.settings.set(K.TG_WALLET_ADDRESS, ton_addr)
    await app.settings.set(K.TG_WALLET_ENABLED, True)
    assert await topup.tg_wallet_ready(app) is True
    assert "tg_wallet" in await topup.available_methods(app, session)

    async def fake_ton_price(_app):
        return 5.0

    monkeypatch.setattr(tg_wallet, "fetch_ton_usd_price", fake_ton_price)

    inv = await topup.start_tg_wallet(app, session, user_id=tg.user_id, amount=350_000)
    await session.commit()
    assert inv.gateway_data["ton"] == 1.0  # 350,000 / (70,000 * 5) = 1.0 TON
    assert inv.gateway_data["comment"] == f"SVB-{inv.id}"

    async def fake_verify(_app, *, address, expected_nanoton, comment):
        assert address == ton_addr
        assert comment == f"SVB-{inv.id}"
        return True, "txhash_ton_001"

    monkeypatch.setattr(tg_wallet, "verify_ton_payment", fake_verify)

    admin_notices: list[str] = []

    async def fake_notify_admins(_bot, _app, text, markup=None):
        admin_notices.append(text)
        return 1

    monkeypatch.setattr(topup, "notify_admins", fake_notify_admins)

    res = await topup.check_invoice(app, tg.bot, session, inv.id, notify_user=True)
    assert res.outcome == "paid"
    assert res.newly_paid is True
    assert res.balance == 350_000
    assert any("ولت تلگرام (Gram)" in n for n in admin_notices)

    # Verify PmUserPickCB handles long/colon usernames without CallbackData > 64 bytes crash
    from app.handlers.admin.panel_manage import PmUserPickCB, _resolve_uref, _uref

    long_uname = "vless1:speedit:" + ("x" * 60)
    ref = _uref(long_uname)
    packed = PmUserPickCB(action="view", panel_id=1, uref=ref).pack()
    assert len(packed.encode("utf-8")) <= 64
    assert _resolve_uref(ref) == long_uname

    # Verify Kariz catalog & tunnel_req.json generation
    from app.handlers.admin.tunnels import TnCB
    from app.services import tunnel_manager as tm

    assert "kariz" in tm.TUNNEL_CATALOG
    admin_tg = tg.as_user(ADMIN_ID, first_name="Boss", username="boss")
    await admin_tg.send("/start")
    await admin_tg.click_data(TnCB(action="catalog").pack())
    assert any("Kariz" in lbl for lbl in admin_tg.screen().labels())

    # Verify Nova huge expiryTime guard & TON address normalization
    from app.services.panels._common import from_ms, from_unix

    assert from_ms(334350720000000) is None
    assert from_unix(334350720000000) is None
    assert tg_wallet.is_valid_ton_address("ton://transfer/UQBvW8Z5huBkMJYdnfAEM5JqTNkuWX3diqYENkWsIL0XggGG?amount=1") is True
    assert tg_wallet.is_valid_ton_address("UQBvW8Z5huBkMJYdnfAEM5JqTNkuWX3diqYENkWsIL0X+gGG") is True

    # Verify clicking Telegram Wallet -> 50,000 Toman renders invoice cleanly (no BTN_CANCEL_INVOICE crash)
    from app.keyboards.wallet import TopupAmountCB, TopupMethodCB

    user_tg = tg.as_user(tg.user_id, first_name="User", username="user1")
    await user_tg.send("/start")
    await user_tg.click_data(TopupMethodCB(method="tg_wallet", amount=0).pack())
    await user_tg.click_data(TopupAmountCB(method="tg_wallet", amount=50_000).pack())
    assert "Gram" in (user_tg.screen().text or "")
    kariz_req = tm.start_tunnel_op(
        app,
        "install",
        {
            "name": "kariz1",
            "tunnel_type": "kariz",
            "mode": "reverse",
            "profile": "ultraspeed",
            "iran_host": "5.160.10.21",
            "iran_ssh_port": 22,
            "iran_user": "root",
            "iran_pass": "Secret",
            "tunnel_port": 7080,
            "forward_ports": ["443", "8443"],
            "transport": "tcpmux",
            "token": "kariz_secret_token_123456",
        },
    )
    assert kariz_req.startswith("tn-")


async def test_nova_panel_users_search_and_cancel(app, tg, session, monkeypatch):
    import json
    from app.db.models import Panel
    from app.handlers.admin.panel_manage import PmCB, PmUserPickCB
    from app.services.panels.nova import NovaClient

    await make_user(session, ADMIN_ID, balance=0)
    panel = Panel(
        name="NovaTest",
        type="nova",
        base_url="https://nova.example.com:2053",
        username="admin",
        password_enc="secret",
        options={},
        is_active=True,
    )
    session.add(panel)
    await session.commit()

    sample_inbounds = [
        {
            "id": 2,
            "remark": "vless1",
            "protocol": "vless",
            "port": 9090,
            "enable": True,
            "settings": json.dumps(
                {
                    "clients": [
                        {
                            "id": "11111111-1111-1111-1111-111111111111",
                            "email": "vless1speedit",
                            "enable": True,
                            "totalGB": 10 * 1024**3,
                            "expiryTime": 334350720000000,  # huge Nova expiryTime
                            "subId": "sub1",
                        },
                        {
                            "id": "22222222-2222-2222-2222-222222222222",
                            "email": "user:with:colons",
                            "enable": True,
                            "totalGB": 0,
                            "expiryTime": 0,
                        },
                    ]
                }
            ),
            "clientStats": [
                {"email": "vless1speedit", "up": 1024**3, "down": 2 * 1024**3, "total": 10 * 1024**3, "expiryTime": 0}
            ],
        },
        {
            "id": 4,
            "remark": "wg1",
            "protocol": "wireguard",
            "port": 51820,
            "enable": True,
            "settings": json.dumps({"peers": []}),
        },
    ]

    async def fake_inbounds(self):
        return sample_inbounds

    async def fake_sub_base(self):
        return "https://nova.example.com:2096/sub"

    async def fake_modern(self):
        return True

    async def fake_obj(self, method, path, op, **kwargs):
        if "clients/list" in path:
            return {"clients": [{"email": "modern_user1", "enable": True, "totalGB": 5 * 1024**3, "expiryTime": 0}]}
        return None

    monkeypatch.setattr(NovaClient, "_inbounds", fake_inbounds)
    monkeypatch.setattr(NovaClient, "_sub_base", fake_sub_base)
    monkeypatch.setattr(NovaClient, "_modern", fake_modern)
    monkeypatch.setattr(NovaClient, "_obj", fake_obj)

    admin_tg = tg.as_user(ADMIN_ID, first_name="Boss", username="boss")
    await admin_tg.send("/start")

    # 1. Click "کاربران پنل"
    await admin_tg.click_data(PmCB(action="users", panel_id=panel.id).pack())
    scr = admin_tg.screen()
    assert "vless1speedit" in (scr.text or "")
    assert "<table>" in (scr.rich_html or "")

    # 2. Click "🔍 جستجو" then "❌ لغو" -> returns cleanly to users list
    await admin_tg.click_data(PmCB(action="u_search", panel_id=panel.id).pack())
    assert "نام کاربری" in (admin_tg.screen().text or "")
    await admin_tg.click("لغو")
    assert "vless1speedit" in (admin_tg.screen().text or "")

    # 3. Search for "colons"
    await admin_tg.click_data(PmCB(action="u_search", panel_id=panel.id).pack())
    await admin_tg.send("colons")
    assert "user:with:colons" in (admin_tg.screen().text or "")

    # 4. Click user button (including colon username via Redis uref)
    await admin_tg.click("user:with:colons")
    assert "user:with:colons" in (admin_tg.screen().text or "")

    # 5. All inbounds including wireguard show when include_all=True
    inbs = await NovaClient(panel, app).list_inbounds(include_all=True)
    assert {i.protocol for i in inbs} == {"vless", "wireguard"}

    # 6. NovaClient.list_users merges WireGuard peers and OpenVPN clients
    async def fake_ovpn_status(self):
        return {"clients": [{"name": "ovpn_ali", "total_used": 0, "total_gb": 5, "expiry_time": 0, "enable": True}]}

    sample_inbounds[1]["settings"] = json.dumps({"peers": [{"email": "wg_peer1"}]})
    monkeypatch.setattr(NovaClient, "_openvpn_status", fake_ovpn_status)
    all_users, total_cnt = await NovaClient(panel, app).list_users(offset=0, limit=50)
    assert total_cnt == 5
    assert {"modern_user1", "vless1speedit", "user:with:colons", "wg_peer1", "ovpn_ali"} == {u.username for u in all_users}


async def test_speedtest_report_endpoint_e2e(app, tg, session, monkeypatch):
    import hashlib
    import hmac
    import json
    from urllib.parse import urlencode
    from app.core.runtime import RuntimeInfo
    from app.services import checkhost as ch
    from app.web_host import HostApplication

    async def fake_info(ip, kind):
        return {"country": "IR · Iran", "network_name": "TestNet"}

    monkeypatch.setattr(ch, "fetch_host_info", fake_info)

    token = app.config.bot_token.get_secret_value()
    user_json = json.dumps({"id": tg.user_id, "first_name": "Tester"})
    fields = {"auth_date": "1700000000", "query_id": "AAE", "user": user_json}
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret_key = hmac.new(b"WebAppData", token.encode("utf-8"), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret_key, data_check.encode("utf-8"), hashlib.sha256).hexdigest()
    init_data = urlencode(fields)

    rt = RuntimeInfo(run_mode="shared_host", db_backend="postgres", redis_backend="redis", engine=None, session_factory=app.session_factory, redis=app.redis, queue=None, storage=app.fsm_storage)
    host_app = HostApplication(config=app.config, runtime=rt, app=app, bot=tg.bot, dp=app.dp, vendor_bot="shop_test_bot")
    body = json.dumps({"init_data": init_data, "download_mbps": 12.3, "upload_mbps": 6.4, "ping_ms": 110.5, "jitter_ms": 12.0}).encode("utf-8")
    status, _, resp_bytes = await host_app.handle_http(method="POST", path="/api/speedtest/report", body=body, host="bot.example.com")
    assert status == 200
    assert json.loads(resp_bytes)["ok"] is True

    # Verify Linux polling deep-link fallback (/start st_72_42_2230_540)
    from app.services.speedtest_render import resolve_speedtest_url

    await app.settings.set(K.BOT_USERNAME, "shop_test_bot")
    await app.settings.set(K.SITE_URL, "https://speedit.tr")
    st_url = await resolve_speedtest_url(app)
    assert st_url and "bot=shop_test_bot" in st_url

    user_tg = tg.as_user(tg.user_id, first_name="Tester", username="tester")
    await user_tg.send("/start st_72_42_2230_540")
    assert "7.2 Mbps" in (user_tg.screen().text or "")

    # Verify tutorial per-button edit & delete
    from app.db.models import Tutorial
    from app.keyboards.support import AtuCB

    await make_user(session, ADMIN_ID, balance=0)

    tut = Tutorial(title="Guide1", text="Hello", buttons=[{"label": "Btn1", "target": "vpn", "color": "blue"}, {"label": "Btn2", "target": "wallet", "color": "green"}], is_active=True)
    session.add(tut)
    await session.commit()

    adm = tg.as_user(ADMIN_ID, first_name="Boss", username="boss")
    await adm.send("/start")
    await adm.click_data(AtuCB(action="btnedit", id=tut.id).pack())
    assert any("Btn1" in l for l in adm.screen().labels())
    await adm.click_data(AtuCB(action="btn_one", id=0).pack())
    await adm.click_data(AtuCB(action="btn_e_lbl", id=0).pack())
    await adm.send("Btn1Updated")
    assert any("Btn1Updated" in l for l in adm.screen().labels())
    await adm.click_data(AtuCB(action="btn_del", id=1).pack())
    assert not any("Btn2" in l for l in adm.screen().labels())






