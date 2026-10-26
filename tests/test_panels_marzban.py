"""Marzban client against a fake Marzban server (aiohttp TestServer)."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

import pytest

from app.db.enums import PanelType
from app.services.panels import _common
from app.services.panels.base import (
    AdminAccount,
    PanelError,
    UserExists,
    UserNotFound,
    VpnUserSpec,
    get_client,
)
from app.services.panels.marzban import MarzbanClient
from tests.factories import make_panel
from tests.test_panels_fakes import FakeMarzban

GB = 1024**3


@pytest.fixture(autouse=True)
def _fresh_panel_cache():
    _common.clear_cache()
    yield
    _common.clear_cache()


@pytest.fixture
async def fake():
    server = FakeMarzban()
    await server.start()
    yield server
    await server.close()


async def client_for(session, app, fake, **fields):
    fields.setdefault("type", PanelType.MARZBAN.value)
    fields.setdefault("base_url", fake.url)
    panel = await make_panel(session, app, **fields)
    return get_client(panel, app)


def spec(username="ali_1001", gb=10, days=30, **kwargs) -> VpnUserSpec:
    expire = datetime.now(UTC).replace(microsecond=0) + timedelta(days=days) if days else None
    return VpnUserSpec(username=username, data_limit_bytes=gb * GB if gb else None, expire_at=expire, **kwargs)


async def test_get_client_returns_marzban(session, app, fake):
    client = await client_for(session, app, fake)
    assert isinstance(client, MarzbanClient)


async def test_full_user_lifecycle(session, app, fake):
    client = await client_for(session, app, fake, sub_url="https://sub.example.com:2096/")
    s = spec(note="خرید از ربات")
    info = await client.create_user(s)

    body = fake.bodies("POST", "/api/user")[0]
    assert body["username"] == "ali_1001"
    assert body["data_limit"] == 10 * GB
    assert body["expire"] == int(s.expire_at.timestamp())
    assert set(body["proxies"]) == {"vmess", "vless", "trojan"}  # every protocol that has inbounds
    assert "inbounds" not in body  # default: all inbounds of those protocols
    assert body["note"] == "خرید از ربات"

    assert info.username == "ali_1001" and info.status == "active"
    assert info.data_limit_bytes == 10 * GB and info.used_bytes == 0
    assert info.expire_at == s.expire_at and info.expire_at.tzinfo is not None
    assert info.sub_url == "https://sub.example.com:2096/sub/tok_ali_1001"  # relative URL made absolute
    assert len(info.links) == 3

    fake.users["ali_1001"]["used_traffic"] = 3 * GB
    fake.users["ali_1001"]["online_at"] = "2026-10-20T10:00:00"
    got = await client.get_user("ali_1001")
    assert got.used_bytes == 3 * GB
    assert got.online_at == datetime(2026, 10, 20, 10, 0, tzinfo=UTC)

    # renew with reset: usage back to zero, new absolute limits, status active again
    fake.users["ali_1001"]["status"] = "limited"
    new_expire = datetime.now(UTC).replace(microsecond=0) + timedelta(days=60)
    renewed = await client.renew_user("ali_1001", data_limit_bytes=20 * GB, expire_at=new_expire)
    assert fake.paths("POST")[-1] == "/api/user/ali_1001/reset"
    assert fake.bodies("PUT", "/api/user/ali_1001")[-1] == {
        "data_limit": 20 * GB, "expire": int(new_expire.timestamp()), "status": "active"}
    assert renewed.used_bytes == 0 and renewed.status == "active"
    assert renewed.data_limit_bytes == 20 * GB and renewed.expire_at == new_expire

    # renew without reset keeps usage
    fake.users["ali_1001"]["used_traffic"] = GB
    kept = await client.renew_user("ali_1001", data_limit_bytes=20 * GB, expire_at=new_expire, reset_usage=False)
    assert kept.used_bytes == GB
    assert fake.paths("POST").count("/api/user/ali_1001/reset") == 1

    await client.delete_user("ali_1001")
    assert "ali_1001" not in fake.users
    await client.delete_user("ali_1001")  # idempotent
    with pytest.raises(UserNotFound):
        await client.get_user("ali_1001")


async def test_unlimited_maps_to_none(session, app, fake):
    client = await client_for(session, app, fake)
    info = await client.create_user(spec("free_user", gb=0, days=0))
    body = fake.bodies("POST", "/api/user")[0]
    assert body["data_limit"] is None and body["expire"] is None
    assert info.data_limit_bytes is None and info.expire_at is None

    renewed = await client.renew_user("free_user", data_limit_bytes=None, expire_at=None, reset_usage=False)
    assert fake.bodies("PUT", "/api/user/free_user")[-1] == {"data_limit": 0, "expire": 0, "status": "active"}
    assert renewed.data_limit_bytes is None and renewed.expire_at is None


async def test_user_exists_and_not_found(session, app, fake):
    client = await client_for(session, app, fake)
    await client.create_user(spec())
    with pytest.raises(UserExists):
        await client.create_user(spec())
    with pytest.raises(UserNotFound):
        await client.get_user("nobody_here")
    with pytest.raises(UserNotFound):
        await client.renew_user("nobody_here", data_limit_bytes=GB, expire_at=None)


async def test_validation_error_is_readable(session, app, fake):
    client = await client_for(session, app, fake)
    with pytest.raises(PanelError) as err:
        await client.create_user(spec("a"))  # too short for Marzban
    assert "HTTP 422" in str(err.value) and "username" in str(err.value)
    assert type(err.value) is PanelError


async def test_configured_inbounds_and_flow(session, app, fake):
    client = await client_for(session, app, fake, options={
        "inbounds": {"vless": ["VLESS TCP REALITY"], "trojan": []}, "flow": "xtls-rprx-vision"})
    await client.create_user(spec())
    body = fake.bodies("POST", "/api/user")[0]
    assert body["inbounds"] == {"vless": ["VLESS TCP REALITY"]}
    assert body["proxies"] == {"vless": {"flow": "xtls-rprx-vision"}}
    assert "/api/inbounds" not in fake.paths("GET")  # no need to list inbounds


async def test_absolute_subscription_url_is_kept(session, app, fake):
    fake.sub_prefix = "https://cdn.example.org"
    client = await client_for(session, app, fake, sub_url=None)
    info = await client.create_user(spec())
    assert info.sub_url == "https://cdn.example.org/sub/tok_ali_1001"


async def test_relative_subscription_url_falls_back_to_base_url(session, app, fake):
    client = await client_for(session, app, fake, sub_url=None)
    info = await client.create_user(spec())
    assert info.sub_url == f"{fake.url}/sub/tok_ali_1001"


async def test_token_is_cached_and_renewed_after_401(session, app, fake):
    panel = await make_panel(session, app, type="marzban", base_url=fake.url)
    await get_client(panel, app).test_connection()
    await get_client(panel, app).list_inbounds()  # new client instance, cached token
    assert fake.logins == 1
    fake.expire_tokens()  # e.g. Marzban restarted with a new JWT secret
    inbounds = await get_client(panel, app).list_inbounds()
    assert len(inbounds) == 4 and fake.logins == 2
    assert fake.paths("GET").count("/api/inbounds") == 3  # 401 once, then retried


async def test_login_form_and_bad_credentials(session, app, fake):
    client = await client_for(session, app, fake, password="wrong")
    with pytest.raises(PanelError) as err:
        await client.test_connection()
    assert "login failed" in str(err.value)
    assert "wrong" not in str(err.value)  # never leak the password
    form = fake.bodies("POST", "/api/admin/token")[0]
    assert form["username"] == "admin" and form["password"] == "wrong"


async def test_api_token_used_directly(session, app, fake):
    fake.static_tokens.add("static-token-123")
    client = await client_for(session, app, fake, api_token_enc=app.cipher.encrypt("static-token-123"))
    await client.test_connection()
    assert fake.logins == 0 and "/api/admin/token" not in fake.paths()


async def test_rejected_api_token_falls_back_to_password(session, app, fake):
    client = await client_for(session, app, fake, api_token_enc=app.cipher.encrypt("revoked"))
    await client.test_connection()
    assert fake.logins == 1
    await client.test_connection()
    assert fake.logins == 1  # the password login is cached now


async def test_server_errors_are_panel_errors(session, app, fake):
    client = await client_for(session, app, fake)
    await client.test_connection()
    fake.fail_once("GET", "/api/user/ali_1001", 502, "<html>Bad gateway</html>", "text/html")
    with pytest.raises(PanelError) as err:
        await client.get_user("ali_1001")
    assert "HTTP 502" in str(err.value)
    fake.fail_once("GET", "/api/user/ali_1001", 200, "not json")
    with pytest.raises(PanelError, match="invalid JSON"):
        await client.get_user("ali_1001")
    fake.fail_once("GET", "/api/system", 500, '{"detail": "database is locked"}', "application/json")
    with pytest.raises(PanelError, match="database is locked"):
        await client.system_status()


async def test_connection_refused_and_timeout(session, app, fake, monkeypatch):
    dead = await client_for(session, app, fake, base_url="http://127.0.0.1:1")
    with pytest.raises(PanelError, match="cannot connect"):
        await dead.test_connection()

    client = await client_for(session, app, fake)
    await client.test_connection()
    monkeypatch.setattr(_common, "REQUEST_TIMEOUT", 0.2)
    fake.delay = 1.0
    started = time.monotonic()
    with pytest.raises(PanelError, match="no response within"):
        await client.get_user("x_user")
    assert time.monotonic() - started < 1.0


async def test_system_status(session, app, fake):
    client = await client_for(session, app, fake)
    status = await client.system_status()
    assert status.version == "0.8.4" and status.cpu_cores == 4 and status.cpu_percent == 12.5
    assert status.mem_used == 1_500_000_000 and status.mem_total == 4_000_000_000
    assert status.users_total == 120 and status.users_active == 100 and status.users_online == 33
    assert status.traffic_up == 9_000_000_000 and status.traffic_down == 80_000_000_000
    assert status.core_running is True
    assert status.extra["نسخه Xray"] == "1.8.24"
    assert status.extra["کاربران منقضی‌شده"] == "7"

    fake.core["started"] = False
    fake.fail_once("GET", "/api/core", 500)
    status = await client.system_status()  # core endpoint failing never breaks the status screen
    assert status.core_running is None and status.users_total == 120


async def test_list_inbounds(session, app, fake):
    client = await client_for(session, app, fake)
    inbounds = await client.list_inbounds()
    assert [(i.id, i.protocol, i.port) for i in inbounds] == [
        ("VMess TCP", "vmess", 8081),
        ("VLESS TCP REALITY", "vless", 443),
        ("VLESS WS", "vless", None),
        ("Trojan WS", "trojan", 2083),
    ]


async def test_create_and_delete_admin(session, app, fake):
    client = await client_for(session, app, fake)
    account = await client.create_admin("reseller_7", "Pass1234!", data_limit_bytes=100 * GB, users_limit=50)
    assert isinstance(account, AdminAccount)
    assert account.login_url == f"{fake.url}/dashboard/"
    assert account.data_limit_bytes is None and account.users_limit is None  # Marzban has no admin limits
    assert fake.admins["reseller_7"]["is_sudo"] is False
    with pytest.raises(UserExists):
        await client.create_admin("reseller_7", "Pass1234!")
    await client.delete_admin("reseller_7")
    assert "reseller_7" not in fake.admins
    await client.delete_admin("reseller_7")  # idempotent


async def test_self_signed_https_and_verify_ssl_option(session, app, tmp_path):
    from tests.test_panels_common import self_signed_context

    server = FakeMarzban()
    url = await server.start(ssl=self_signed_context(tmp_path))
    try:
        strict = await client_for(session, app, server, base_url=url)
        with pytest.raises(PanelError, match="SSL verification off|TLS"):
            await strict.test_connection()
        relaxed = await client_for(session, app, server, base_url=url, options={"verify_ssl": False})
        await relaxed.test_connection()
        assert server.logins == 1
    finally:
        await server.close()


async def test_admin_usage(session, app, fake):
    from app.services.panels.base import UserNotFound

    client = await client_for(session, app, fake)
    await client.create_admin("reseller_8", "Pass1234!")
    fake.admin_traffic["reseller_8"] = 7 * GB
    fake.owned = {"u1": ("reseller_8", "active"), "u2": ("reseller_8", "limited"), "u3": ("other", "active")}
    usage = await client.admin_usage("reseller_8")
    assert (usage.used_bytes, usage.users_total, usage.users_active) == (7 * GB, 2, 1)
    assert usage.data_limit_bytes is None and usage.users_limit is None  # Marzban has no admin limits
    with pytest.raises(UserNotFound):
        await client.admin_usage("nobody")
