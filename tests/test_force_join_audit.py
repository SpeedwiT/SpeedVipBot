"""Hourly force-join membership audit, temporary account/VPN suspension, and automatic restoration."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetChatMember, SendMessage
from sqlalchemy import select

from app.db.enums import PanelType, ProductKind, ServiceStatus
from app.db.models import ForceJoinChannel, Panel, Service, User, VpnAccount
from app.jobs import collect
from app.services import vpn as vpn_service
from app.services.force_join import AUDIT_LOCK_KEY, run_force_join_audit
from app.services.panels import _common as panel_common
from app.services.panels.base import PanelClient, VpnUserSpec, get_client
from app.services.settings import K
from app.texts import admin as admin_texts
from app.texts import common
from tests.factories import make_panel, make_user
from tests.test_panels_fakes import FakeMarzban, FakePasarguard, FakeXui
from tests.tg import TEXT_METHODS, msg_text

CHANNEL_ID = -100999888777


class FakeToggleClient(PanelClient):
    def __init__(self, panel, app, calls: list[tuple[str, bool, str | None]]) -> None:
        super().__init__(panel, app)
        self.calls = calls

    async def test_connection(self) -> None:
        return None

    async def create_user(self, spec):  # pragma: no cover
        raise NotImplementedError

    async def get_user(self, username, panel_ref=None):  # pragma: no cover
        raise NotImplementedError

    async def renew_user(self, username, *, data_limit_bytes, expire_at, reset_usage=True, panel_ref=None):  # pragma: no cover
        raise NotImplementedError

    async def delete_user(self, username, panel_ref=None) -> None:  # pragma: no cover
        return None

    async def system_status(self):  # pragma: no cover
        raise NotImplementedError

    async def list_inbounds(self):  # pragma: no cover
        return []

    async def set_user_enabled(self, username: str, enabled: bool, *, panel_ref: str | None = None) -> None:
        self.calls.append((username, enabled, panel_ref))


async def _setup_channel_and_vpn(session, app, *, user_id: int, expires_at: datetime | None = None):
    channel = ForceJoinChannel(chat_id=CHANNEL_ID, title="کانال اسپانسر", invite_link="https://t.me/sponsor")
    session.add(channel)
    user = await make_user(session, user_id, is_joined=True)
    panel = Panel(
        name="P1",
        type=PanelType.MARZBAN.value,
        base_url="https://panel.example.com",
        username="admin",
        password_enc=app.cipher.encrypt("pass"),
        is_active=True,
    )
    session.add(panel)
    await session.flush()
    service = Service(
        user_id=user.id,
        kind=ProductKind.VPN.value,
        title="VPN 30d",
        status=ServiceStatus.ACTIVE.value,
        price=100_000,
        expires_at=expires_at or (datetime.now(timezone.utc) + timedelta(days=10)),
    )
    session.add(service)
    await session.flush()
    account = VpnAccount(service_id=service.id, panel_id=panel.id, username="vpn_u1", panel_ref="ref1")
    session.add(account)
    await session.commit()
    return channel, user, service, account


def test_force_join_cron_registered():
    functions, cron_jobs = collect()
    assert any(f.__name__ == "check_force_join" for f in functions)
    matches = [c for c in cron_jobs if c.coroutine.__name__ == "check_force_join"]
    assert len(matches) == 1
    assert matches[0].minute is None and matches[0].second == 0


async def test_audit_skips_when_locked(app, bot):
    await app.redis.set(AUDIT_LOCK_KEY, "1", ex=60)
    assert await run_force_join_audit(app, bot) == {"skipped_locked": 1}


async def test_audit_suspends_leaver_notifies_once_and_restores_on_rejoin_click(
    tg, session, app, bot, mock_session, monkeypatch
):
    panel_calls: list[tuple[str, bool, str | None]] = []
    monkeypatch.setattr(vpn_service, "get_client", lambda p, a: FakeToggleClient(p, a, panel_calls))

    _, user, service, _ = await _setup_channel_and_vpn(session, app, user_id=tg.user_id)
    # Seed cached join to confirm audit checks live and invalidates cache
    await app.redis.set(f"vipbot:joined:{CHANNEL_ID}:{tg.user_id}", 1, ex=300)
    mock_session.member_status[(CHANNEL_ID, tg.user_id)] = "left"

    stats = await run_force_join_audit(app, bot)
    assert stats["suspended"] == 1
    assert stats["services_disabled"] == 1
    assert stats["notified"] == 1
    assert panel_calls == [("vpn_u1", False, "ref1")]
    assert await app.redis.get(f"vipbot:joined:{CHANNEL_ID}:{tg.user_id}") is None

    await session.refresh(user)
    await session.refresh(service)
    assert user.is_joined is False
    assert user.force_join_suspended is True
    assert service.status == ServiceStatus.SUSPENDED.value
    assert service.force_join_suspended is True

    sent_msgs = [m for m in tg.sent(TEXT_METHODS) if int(m.chat_id) == tg.user_id]
    assert sent_msgs and common.FORCE_JOIN_LEFT_SUSPENDED_VPN.format(count=1) in msg_text(sent_msgs[-1])

    # Second hourly run while still left must NOT spam the user again
    before_count = len(tg.sent(TEXT_METHODS))
    stats2 = await run_force_join_audit(app, bot)
    assert stats2["still_missing"] == 1
    assert stats2.get("suspended", 0) == 0
    assert len(tg.sent(TEXT_METHODS)) == before_count

    # While suspended, even /start and menu taps are gated with the suspended prompt
    await tg.send("/start")
    assert common.FORCE_JOIN_SUSPENDED_SCREEN in tg.texts()[-1]
    await tg.click(common.BTN_JOINED)
    assert common.NOT_JOINED_YET in tg.alerts()

    # User rejoins and clicks "عضو شدم" -> restored immediately
    mock_session.member_status[(CHANNEL_ID, tg.user_id)] = "member"
    await tg.click(common.BTN_JOINED)
    assert common.BTN_WALLET in tg.screen().labels()
    assert common.FORCE_JOIN_REACTIVATED_TOAST in tg.alerts()
    assert panel_calls[-1] == ("vpn_u1", True, "ref1")

    await session.refresh(user)
    await session.refresh(service)
    assert user.is_joined is True
    assert user.force_join_suspended is False
    assert service.status == ServiceStatus.ACTIVE.value
    assert service.force_join_suspended is False


async def test_audit_auto_restores_on_next_hourly_run_and_handles_expired(
    tg, session, app, bot, mock_session, monkeypatch
):
    panel_calls: list[tuple[str, bool, str | None]] = []
    monkeypatch.setattr(vpn_service, "get_client", lambda p, a: FakeToggleClient(p, a, panel_calls))

    # Service expires before user rejoins
    _, user, service, _ = await _setup_channel_and_vpn(
        session, app, user_id=tg.user_id, expires_at=datetime.now(timezone.utc) + timedelta(seconds=30)
    )
    mock_session.member_status[(CHANNEL_ID, tg.user_id)] = "left"
    await run_force_join_audit(app, bot)

    # Simulate service expiry while suspended, then user rejoins without clicking in bot
    service.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    await session.commit()
    mock_session.member_status[(CHANNEL_ID, tg.user_id)] = "member"

    stats = await run_force_join_audit(app, bot)
    assert stats["restored"] == 1
    assert stats["notified"] == 1
    assert stats.get("services_restored", 0) == 0
    # Re-enable on panel was NOT called for the expired service (only the initial disable)
    assert panel_calls == [("vpn_u1", False, "ref1")]

    await session.refresh(user)
    await session.refresh(service)
    assert user.force_join_suspended is False
    assert service.status == ServiceStatus.EXPIRED.value
    assert service.force_join_suspended is False
    assert common.FORCE_JOIN_REACTIVATED in msg_text(tg.sent(TEXT_METHODS)[-1])


async def test_audit_exempts_admins_ignores_broken_channels_and_restores_when_disabled(
    admin, tg, session, app, bot, mock_session
):
    session.add(ForceJoinChannel(chat_id=CHANNEL_ID, title="کانال اسپانسر", invite_link="https://t.me/sponsor"))
    admin_user = await make_user(session, admin.user_id, is_joined=True)
    normal_user = await make_user(session, tg.user_id, is_joined=True)
    await session.commit()

    # Broken channel (bot not admin / chat not found) must not falsely suspend anyone
    mock_session.fail_with[GetChatMember] = TelegramBadRequest(method=None, message="Bad Request: member list is inaccessible")
    stats_broken = await run_force_join_audit(app, bot)
    assert stats_broken.get("suspended", 0) == 0
    mock_session.fail_with.pop(GetChatMember, None)

    # Both admin and normal user left; only normal user gets suspended
    mock_session.member_status[(CHANNEL_ID, admin.user_id)] = "left"
    mock_session.member_status[(CHANNEL_ID, tg.user_id)] = "left"
    stats = await run_force_join_audit(app, bot)
    assert stats["suspended"] == 1

    await session.refresh(admin_user)
    await session.refresh(normal_user)
    assert admin_user.force_join_suspended is False
    assert normal_user.force_join_suspended is True

    # Turning force-join OFF restores suspended users
    await app.settings.set(K.FORCE_JOIN_ENABLED, False)
    stats_off = await run_force_join_audit(app, bot)
    assert stats_off["restored"] == 1
    await session.refresh(normal_user)
    assert normal_user.force_join_suspended is False


async def test_admin_manual_audit_button(admin, tg, session, mock_session):
    session.add(ForceJoinChannel(chat_id=CHANNEL_ID, title="کانال اسپانسر", invite_link="https://t.me/sponsor"))
    user = await make_user(session, tg.user_id, is_joined=True)
    await session.commit()

    mock_session.member_status[(CHANNEL_ID, tg.user_id)] = "left"
    await admin.send("/admin")
    await admin.click(admin_texts.BTN_FORCE_JOIN)
    await admin.click(admin_texts.BTN_FJ_AUDIT_NOW)
    assert "بررسی عضویت انجام شد" in admin.screen().text
    await session.refresh(user)
    assert user.force_join_suspended is True


async def test_panel_set_user_enabled_marzban_pasarguard_xui(session, app):
    panel_common.clear_cache()
    try:
        for fake_cls, ptype, extra in (
            (FakeMarzban, PanelType.MARZBAN.value, {}),
            (FakePasarguard, PanelType.PASARGUARD.value, {}),
            (FakeXui, PanelType.XUI.value, {"mode": "classic"}),
            (FakeXui, PanelType.XUI.value, {"mode": "modern"}),
        ):
            server = fake_cls(mode=extra["mode"]) if "mode" in extra else fake_cls()
            await server.start()
            try:
                base_url = server.url + getattr(server, "base_path", "")
                panel = await make_panel(
                    session,
                    app,
                    type=ptype,
                    base_url=base_url,
                    options={"inbound_ids": [1, 2]} if ptype == PanelType.XUI.value else {},
                )
                client = get_client(panel, app)
                created = await client.create_user(VpnUserSpec(username="fj_test_user", data_limit_bytes=1024**3, expire_at=None))
                assert created.status == "active"
                await client.set_user_enabled("fj_test_user", False, panel_ref=created.panel_ref)
                disabled_info = await client.get_user("fj_test_user", created.panel_ref)
                assert disabled_info.status == "disabled"
                await client.set_user_enabled("fj_test_user", True, panel_ref=created.panel_ref)
                enabled_info = await client.get_user("fj_test_user", created.panel_ref)
                assert enabled_info.status == "active"
            finally:
                await server.close()
    finally:
        panel_common.clear_cache()


async def test_two_leave_modes_and_admin_toggle(admin, tg, session, app, bot, mock_session, monkeypatch):
    panel_calls: list[tuple[str, bool, str | None]] = []
    monkeypatch.setattr(vpn_service, "get_client", lambda p, a: FakeToggleClient(p, a, panel_calls))

    _, user, service, _ = await _setup_channel_and_vpn(session, app, user_id=tg.user_id)
    mock_session.member_status[(CHANNEL_ID, tg.user_id)] = "left"

    # Admin switches to bot_only mode
    await admin.send("/admin")
    await admin.click(admin_texts.BTN_FORCE_JOIN)
    assert admin_texts.FJ_MODE_BOT_AND_VPN in admin.screen().text
    await admin.click(admin_texts.BTN_FJ_LEAVE_MODE)
    assert await app.settings.get(K.FORCE_JOIN_LEAVE_MODE) == "bot_only"
    assert admin_texts.FJ_MODE_BOT_ONLY in admin.screen().text

    # In bot_only mode, leaving suspends bot access but leaves the VPN service active
    stats = await run_force_join_audit(app, bot)
    assert stats["suspended"] == 1
    assert stats.get("services_disabled", 0) == 0
    assert panel_calls == []
    await session.refresh(user)
    await session.refresh(service)
    assert user.force_join_suspended is True
    assert service.status == ServiceStatus.ACTIVE.value
    assert common.FORCE_JOIN_LEFT_SUSPENDED in msg_text(tg.sent(TEXT_METHODS)[-1])

    # Switching to bot_and_vpn mode disables the active VPN on the next audit and notifies
    await admin.click(admin_texts.BTN_FJ_LEAVE_MODE)
    assert await app.settings.get(K.FORCE_JOIN_LEAVE_MODE) == "bot_and_vpn"
    stats2 = await run_force_join_audit(app, bot)
    assert stats2["services_disabled"] == 1
    assert panel_calls == [("vpn_u1", False, "ref1")]
    await session.refresh(service)
    assert service.status == ServiceStatus.SUSPENDED.value
    assert service.force_join_suspended is True
    assert common.FORCE_JOIN_LEFT_SUSPENDED_VPN.format(count=1) in msg_text(tg.sent(TEXT_METHODS)[-1])

    # Switching back to bot_only immediately restores the VPN service while keeping the bot locked
    await admin.click(admin_texts.BTN_FJ_LEAVE_MODE)
    assert panel_calls[-1] == ("vpn_u1", True, "ref1")
    await session.refresh(user)
    await session.refresh(service)
    assert user.force_join_suspended is True
    assert service.status == ServiceStatus.ACTIVE.value
    assert service.force_join_suspended is False
