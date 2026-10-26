"""Pasarguard client against a fake Pasarguard server (aiohttp TestServer)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.db.enums import PanelType
from app.services.panels import _common
from app.services.panels.base import PanelError, UserExists, UserNotFound, VpnUserSpec, get_client
from app.services.panels.pasarguard import PasarguardClient
from tests.factories import make_panel
from tests.test_panels_fakes import FakePasarguard

GB = 1024**3
STRONG = "Reseller#2026Pw"


@pytest.fixture(autouse=True)
def _fresh_panel_cache():
    _common.clear_cache()
    yield
    _common.clear_cache()


@pytest.fixture
async def fake():
    server = FakePasarguard()
    await server.start()
    yield server
    await server.close()


async def client_for(session, app, fake, **fields):
    fields.setdefault("type", PanelType.PASARGUARD.value)
    fields.setdefault("base_url", fake.url)
    panel = await make_panel(session, app, **fields)
    return get_client(panel, app)


def spec(username="sara_2002", gb=30, days=30, **kwargs) -> VpnUserSpec:
    expire = datetime.now(UTC).replace(microsecond=0) + timedelta(days=days) if days else None
    return VpnUserSpec(username=username, data_limit_bytes=gb * GB if gb else None, expire_at=expire, **kwargs)


async def test_full_user_lifecycle(session, app, fake):
    client = await client_for(session, app, fake, sub_url="https://sub.example.com")
    assert isinstance(client, PasarguardClient)
    s = spec(user_limit=2)
    info = await client.create_user(s)

    body = fake.bodies("POST", "/api/user")[0]
    assert body["group_ids"] == [1, 2]  # every enabled group by default (group 3 is disabled)
    assert body["expire"] == int(s.expire_at.timestamp()) and body["data_limit"] == 30 * GB
    assert body["hwid_limit"] == 2 and body["status"] == "active"

    assert info.status == "active" and info.panel_ref == "1"
    assert info.expire_at == s.expire_at  # ISO "…Z" parsed back to aware UTC
    assert info.online_at == datetime(2026, 10, 20, 8, 30, tzinfo=UTC)
    assert info.sub_url == "https://sub.example.com/sub/tok_sara_2002"
    assert info.links == []

    fake.users["sara_2002"]["used_traffic"] = 31 * GB
    fake.users["sara_2002"]["status"] = "limited"
    got = await client.get_user("sara_2002")
    assert got.status == "limited" and got.used_bytes == 31 * GB

    renewed = await client.renew_user("sara_2002", data_limit_bytes=None, expire_at=None)
    assert fake.bodies("PUT", "/api/user/sara_2002")[-1] == {"data_limit": 0, "expire": 0, "status": "active"}
    assert renewed.status == "active" and renewed.used_bytes == 0
    assert renewed.data_limit_bytes is None and renewed.expire_at is None

    await client.delete_user("sara_2002")  # 204 No Content
    await client.delete_user("sara_2002")  # 404 -> no error
    with pytest.raises(UserNotFound):
        await client.get_user("sara_2002")


async def test_configured_groups_and_errors(session, app, fake):
    client = await client_for(session, app, fake, options={"group_ids": ["2"]})
    await client.create_user(spec(user_limit=0))
    body = fake.bodies("POST", "/api/user")[0]
    assert body["group_ids"] == [2] and "hwid_limit" not in body
    assert "/api/groups" not in fake.paths("GET")
    with pytest.raises(UserExists):
        await client.create_user(spec(user_limit=0))


async def test_no_enabled_groups(session, app, fake):
    for group in fake.groups:
        group["is_disabled"] = True
    client = await client_for(session, app, fake)
    with pytest.raises(PanelError, match="no enabled groups"):
        await client.create_user(spec())


async def test_list_inbounds_returns_groups(session, app, fake):
    client = await client_for(session, app, fake)
    groups = await client.list_inbounds()
    assert [(g.id, g.name) for g in groups] == [("1", "germany"), ("2", "netherlands")]


async def test_system_status_with_nodes(session, app, fake):
    client = await client_for(session, app, fake)
    status = await client.system_status()
    assert status.version == "5.4.0" and status.uptime_seconds == 259200
    assert status.disk_used == 25_000_000_000 and status.disk_total == 100_000_000_000
    assert status.users_total == 50 and status.users_active == 40 and status.users_online == 9
    assert status.core_running is True  # one of the two enabled nodes is connected
    assert status.extra["نودهای متصل"] == "1 از 2"
    assert status.extra["نسخه Xray"] == "25.9.11"
    fake.fail_once("GET", "/api/nodes", 500, "boom")
    status = await client.system_status()
    assert status.core_running is None and status.cpu_cores == 2


async def test_api_key_header_and_bearer(session, app, fake):
    key = "pg_key_8f14e45f-ceea-4c67-a2c5-1b9a2f6c2d11"
    fake.api_keys.add(key)
    client = await client_for(session, app, fake, api_token_enc=app.cipher.encrypt(key))
    await client.test_connection()
    assert fake.logins == 0

    fake.static_tokens.add("jwt-from-dashboard")
    other = await client_for(session, app, fake, name="second", api_token_enc=app.cipher.encrypt("jwt-from-dashboard"))
    await other.test_connection()
    assert fake.logins == 0


async def test_relogin_after_401(session, app, fake):
    client = await client_for(session, app, fake)
    await client.test_connection()
    fake.expire_tokens()
    await client.test_connection()
    assert fake.logins == 2


async def test_create_admin_rbac(session, app, fake):
    client = await client_for(session, app, fake)
    account = await client.create_admin("shop_reseller", STRONG, data_limit_bytes=500 * GB, users_limit=100)
    body = fake.admins["shop_reseller"]
    assert body["role_id"] == 3  # the built-in "operator" role, never owner/administrator
    assert body["data_limit"] == 500 * GB and body["permission_overrides"] == {"max_users": 100}
    assert account.login_url == f"{fake.url}/dashboard/"
    assert account.data_limit_bytes == 500 * GB and account.users_limit == 100
    with pytest.raises(UserExists):
        await client.create_admin("shop_reseller", STRONG)
    await client.delete_admin("shop_reseller")
    await client.delete_admin("shop_reseller")
    assert "shop_reseller" not in fake.admins


async def test_create_admin_weak_password_and_role_option(session, app, fake):
    client = await client_for(session, app, fake, options={"admin_role_id": 2, "dashboard_path": "/panel"})
    with pytest.raises(PanelError) as err:
        await client.create_admin("weak_one", "123")
    assert "at least 12 characters" in str(err.value) and not isinstance(err.value, UserExists)
    account = await client.create_admin("strong_one", STRONG)
    assert fake.admins["strong_one"]["role_id"] == 2
    assert "data_limit" in fake.admins["strong_one"] and "permission_overrides" not in fake.admins["strong_one"]
    assert account.login_url == f"{fake.url}/panel/" and account.users_limit is None


async def test_create_admin_without_operator_role(session, app, fake):
    fake.roles = [r for r in fake.roles if r["name"] != "operator"]
    client = await client_for(session, app, fake)
    with pytest.raises(PanelError, match="operator"):
        await client.create_admin("x_admin", STRONG)


async def test_create_admin_pre_rbac_panel(session, app):
    fake = FakePasarguard(rbac=False)
    await fake.start()
    try:
        client = await client_for(session, app, fake)
        account = await client.create_admin("old_reseller", STRONG, data_limit_bytes=GB, users_limit=5)
        assert fake.admins["old_reseller"] == {"username": "old_reseller", "password": STRONG, "is_sudo": False}
        assert account.data_limit_bytes is None and account.users_limit is None  # not supported there
    finally:
        await fake.close()


async def test_admin_usage(session, app, fake):
    client = await client_for(session, app, fake)
    await client.create_admin("shop_use", STRONG, data_limit_bytes=500 * GB, users_limit=100)
    fake.admin_traffic["shop_use"] = 40 * GB
    fake.owned = {"u1": ("shop_use", "active"), "u2": ("shop_use", "expired")}
    usage = await client.admin_usage("shop_use")
    assert (usage.used_bytes, usage.data_limit_bytes, usage.users_total, usage.users_active, usage.users_limit) == (
        40 * GB, 500 * GB, 2, 1, 100)
