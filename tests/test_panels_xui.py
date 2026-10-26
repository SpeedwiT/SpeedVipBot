"""3x-ui client against fake 3x-ui servers: classic API (v2.x) and the v3.1+ clients API."""

from __future__ import annotations

import base64
import json
import re
import time
from datetime import UTC, datetime, timedelta

import pytest

from app.db.enums import PanelType
from app.services.panels import _common
from app.services.panels.base import NotSupported, PanelError, UserExists, UserNotFound, VpnUserSpec, get_client
from app.services.panels.xui import XuiClient, _client_status
from tests.factories import make_panel
from tests.test_panels_fakes import FakeXui

GB = 1024**3
SUB = "https://sub.example.com:2096/sub"


@pytest.fixture(autouse=True)
def _fresh_panel_cache():
    _common.clear_cache()
    yield
    _common.clear_cache()


@pytest.fixture
async def classic():
    server = FakeXui(mode="classic")
    await server.start()
    yield server
    await server.close()


@pytest.fixture
async def modern():
    server = FakeXui(mode="modern")
    await server.start()
    yield server
    await server.close()


async def panel_for(session, app, fake, **fields):
    fields.setdefault("type", PanelType.XUI.value)
    fields.setdefault("base_url", fake.url + fake.base_path)
    fields.setdefault("sub_url", SUB)
    fields.setdefault("options", {"inbound_ids": [1, 2, 3]})
    return await make_panel(session, app, **fields)


async def client_for(session, app, fake, **fields) -> XuiClient:
    client = get_client(await panel_for(session, app, fake, **fields), app)
    assert isinstance(client, XuiClient)
    return client


def spec(username="ali_3003", gb=50, days=30, **kwargs) -> VpnUserSpec:
    expire = datetime.now(UTC).replace(microsecond=0) + timedelta(days=days) if days else None
    return VpnUserSpec(username=username, data_limit_bytes=gb * GB if gb else None, expire_at=expire, **kwargs)


def added_clients(fake: FakeXui) -> list[tuple[int, dict]]:
    result = []
    for body in fake.bodies("POST", "/panel/api/inbounds/addClient"):
        assert isinstance(body["settings"], str)  # 3x-ui wants the settings as a JSON *string*
        result.append((body["id"], json.loads(body["settings"])["clients"][0]))
    return result


def test_status_rules():
    now_ms = int(time.time() * 1000)
    assert _client_status(True, 0, 0, 0) == "active"
    assert _client_status(True, 5, 5, 0) == "limited"
    assert _client_status(False, 6, 5, now_ms - 1000) == "expired"
    assert _client_status(False, 0, 10, now_ms + 10_000) == "disabled"
    assert _client_status(True, 0, 0, -86_400_000) == "on_hold"


# ============================================================================ classic API (v2.x)


async def test_classic_lifecycle_on_three_inbounds(session, app, classic):
    client = await client_for(session, app, classic)
    s = spec(user_limit=2, note="telegram 5001")
    info = await client.create_user(s)

    clients = added_clients(classic)
    assert [(iid, c["email"]) for iid, c in clients] == [(1, "ali_3003"), (2, "ali_3003-2"), (3, "ali_3003-3")]
    sub_ids = {c["subId"] for _, c in clients}
    assert len(sub_ids) == 1
    sub_id = sub_ids.pop()
    for _, c in clients:
        assert c["totalGB"] == 50 * GB and c["expiryTime"] == int(s.expire_at.timestamp()) * 1000
        assert c["enable"] is True and c["limitIp"] == 2 and c["tgId"] == 0 and c["comment"] == "telegram 5001"
    vless, trojan, ss = (c for _, c in clients)
    assert re.fullmatch(r"[0-9a-f-]{36}", vless["id"]) and vless["flow"] == "xtls-rprx-vision"  # inbound's own flow
    assert len(trojan["password"]) == 32 and "id" not in trojan
    assert len(base64.b64decode(ss["password"])) == 32 and ss["method"] == ""  # 2022-blake3-aes-256-gcm key

    assert info.panel_ref == sub_id and info.sub_url == f"{SUB}/{sub_id}"
    assert info.status == "active" and info.data_limit_bytes == 50 * GB and info.expire_at == s.expire_at
    assert classic.logins == 1  # one login, cookie reused (IP host: no shared cookie jar involved)

    online_ms = int(datetime(2026, 10, 21, 9, 0, tzinfo=UTC).timestamp() * 1000)
    classic.set_usage("ali_3003", GB, 2 * GB, online_ms)
    classic.set_usage("ali_3003-2", 0, GB)
    got = await client.get_user("ali_3003", panel_ref=sub_id)
    assert got.used_bytes == 4 * GB  # usage of every inbound's client
    assert got.online_at == datetime(2026, 10, 21, 9, 0, tzinfo=UTC)
    assert got.expire_at == s.expire_at and got.data_limit_bytes == 50 * GB

    new_expire = s.expire_at + timedelta(days=30)
    renewed = await client.renew_user("ali_3003", data_limit_bytes=100 * GB, expire_at=new_expire, panel_ref=sub_id)
    updates = classic.paths("POST")
    assert updates.count("/panel/api/inbounds/1/resetClientTraffic/ali_3003") == 1
    assert "/panel/api/inbounds/3/resetClientTraffic/ali_3003-3" in updates
    assert f"/panel/api/inbounds/updateClient/{vless['id']}" in updates
    assert f"/panel/api/inbounds/updateClient/{trojan['password']}" in updates
    assert renewed.used_bytes == 0 and renewed.status == "active"
    assert renewed.data_limit_bytes == 100 * GB and renewed.expire_at == new_expire
    stored = classic.find_client("ali_3003-2")[1]
    assert stored["totalGB"] == 100 * GB and stored["password"] == trojan["password"]  # identity kept

    classic.set_usage("ali_3003", 0, GB)
    kept = await client.renew_user("ali_3003", data_limit_bytes=None, expire_at=None, reset_usage=False)
    assert kept.used_bytes == GB and kept.data_limit_bytes is None and kept.expire_at is None

    await client.delete_user("ali_3003", panel_ref=sub_id)
    assert not {"ali_3003", "ali_3003-2", "ali_3003-3"} & classic.all_emails()
    deletes = len([p for p in classic.paths("POST") if "/delClient/" in p])
    await client.delete_user("ali_3003", panel_ref=sub_id)  # idempotent: nothing left to delete
    assert len([p for p in classic.paths("POST") if "/delClient/" in p]) == deletes
    with pytest.raises(UserNotFound):
        await client.get_user("ali_3003")


async def test_classic_unlimited_and_no_sub_url(session, app, classic):
    client = await client_for(session, app, classic, sub_url=None, options={"inbound_ids": [5]})
    info = await client.create_user(spec(gb=0, days=0))
    (_, vmess), = added_clients(classic)
    assert vmess["totalGB"] == 0 and vmess["expiryTime"] == 0 and vmess["security"] == "auto"
    assert info.data_limit_bytes is None and info.expire_at is None and info.sub_url is None


async def test_classic_user_exists(session, app, classic):
    client = await client_for(session, app, classic)
    with pytest.raises(UserExists):
        await client.create_user(spec("seed1"))  # email already on the panel
    await client.create_user(spec())
    with pytest.raises(UserExists):
        await client.create_user(spec())
    assert len(added_clients(classic)) == 3


async def test_classic_partial_failure_is_rolled_back(session, app, classic):
    classic.fail_add_for = {3}
    client = await client_for(session, app, classic)
    with pytest.raises(PanelError, match="failed to add user"):
        await client.create_user(spec())
    assert not {"ali_3003", "ali_3003-2"} & classic.all_emails()


async def test_classic_session_cached_and_renewed_after_restart(session, app, classic):
    panel = await panel_for(session, app, classic)
    await get_client(panel, app).list_inbounds()
    await get_client(panel, app).list_inbounds()
    assert classic.logins == 1
    classic.restart()  # cookie no longer valid -> v2.8 answers 404
    inbounds = await get_client(panel, app).list_inbounds()
    assert classic.logins == 2 and len(inbounds) == 4
    assert classic.bodies("POST", "/login")[0] == {"username": "admin", "password": "secret"}


async def test_classic_login_errors(session, app, classic):
    client = await client_for(session, app, classic, password="nope")
    with pytest.raises(PanelError) as err:
        await client.list_inbounds()
    assert "login failed" in str(err.value) and "nope" not in str(err.value)

    wrong_path = await client_for(session, app, classic, base_url=classic.url + "/wrong")
    with pytest.raises(PanelError, match="web base path"):
        await wrong_path.list_inbounds()


async def test_classic_last_client_is_disabled_instead_of_deleted(session, app, classic):
    classic.add_inbound(6, "vless", 2053, "Empty", clients=[])
    client = await client_for(session, app, classic, options={"inbound_ids": [6]})
    await client.create_user(spec())
    await client.delete_user("ali_3003")
    stored = classic.find_client("ali_3003")[1]
    assert stored["enable"] is False  # 3x-ui cannot empty an inbound; the client is switched off


async def test_classic_needs_inbound_ids(session, app, classic):
    client = await client_for(session, app, classic, options={})
    with pytest.raises(PanelError, match="inbound_ids"):
        await client.create_user(spec())
    missing = await client_for(session, app, classic, options={"inbound_ids": [1, 42]})
    with pytest.raises(PanelError, match="42"):
        await missing.test_connection()
    with pytest.raises(PanelError, match="42"):
        await missing.create_user(spec())
    ok = await client_for(session, app, classic, options={"inbound_ids": [1]})
    await ok.test_connection()


async def test_list_inbounds_skips_non_client_protocols(session, app, classic):
    client = await client_for(session, app, classic)
    inbounds = await client.list_inbounds()
    assert [(i.id, i.name, i.protocol, i.port) for i in inbounds] == [
        ("1", "Germany Reality", "vless", 443),
        ("2", "Trojan TLS", "trojan", 8443),
        ("3", "SS 2022", "shadowsocks", 9000),
        ("5", "VMess WS", "vmess", 8080),
    ]


async def test_classic_system_status(session, app, classic):
    classic.online = ["seed1", "seed2"]
    client = await client_for(session, app, classic)
    status = await client.system_status()
    assert status.cpu_percent == 23.5 and status.cpu_cores == 2
    assert status.mem_used == GB and status.mem_total == 4 * GB
    assert status.disk_used == 10_000_000_000 and status.disk_total == 50_000_000_000
    assert status.uptime_seconds == 7200 and status.core_running is True
    assert status.traffic_up == 5_000_000 and status.traffic_down == 9_000_000
    assert status.users_total == 4 and status.users_active == 4 and status.users_online == 2
    assert status.extra["نسخه Xray"] == "25.10.15" and status.extra["بار سیستم"] == "0.50 / 0.25 / 0.10"
    assert status.version is None  # v2 panels do not report their version


async def test_old_panel_status_route_fallback(session, app):
    fake = FakeXui(mode="classic", status_route=False)
    await fake.start()
    try:
        fake.status["xray"] = {"state": "error", "errorMsg": "config error", "version": "1.8.4"}
        client = await client_for(session, app, fake)
        status = await client.system_status()
        assert "/server/status" in fake.paths("POST")
        assert status.core_running is False and status.extra["خطای Xray"] == "config error"
    finally:
        await fake.close()


async def test_success_false_and_bad_json(session, app, classic):
    client = await client_for(session, app, classic)
    await client.list_inbounds()
    classic.fail_once("GET", "/panel/api/inbounds/list", 200, '{"success": false, "msg": "database is locked"}',
                      "application/json")
    with pytest.raises(PanelError, match="database is locked"):
        await client.list_inbounds()
    classic.fail_once("GET", "/panel/api/inbounds/list", 500, "panic")
    with pytest.raises(PanelError, match="HTTP 500"):
        await client.list_inbounds()
    classic.fail_once("GET", "/panel/api/inbounds/list", 200, "{oops", "application/json")
    with pytest.raises(PanelError, match="invalid JSON"):
        await client.list_inbounds()


async def test_xui_has_no_admin_api(session, app, classic):
    client = await client_for(session, app, classic)
    with pytest.raises(NotSupported):
        await client.create_admin("reseller", "Secret#123456")


# ============================================================================ clients API (v3.1+)


async def test_modern_lifecycle(session, app, modern):
    client = await client_for(session, app, modern, options={"inbound_ids": [1, 5], "flow": "xtls-rprx-vision"})
    s = spec(user_limit=3)
    info = await client.create_user(s)

    assert modern.paths()[:2] == ["/csrf-token", "/login"] and modern.logins == 1
    body = modern.bodies("POST", "/panel/api/clients/add")[0]
    assert body["inboundIds"] == [1, 5]
    assert body["client"]["email"] == "ali_3003" and body["client"]["totalGB"] == 50 * GB
    assert body["client"]["expiryTime"] == int(s.expire_at.timestamp()) * 1000
    assert body["client"]["limitIp"] == 3 and body["client"]["flow"] == "xtls-rprx-vision"
    record = modern.records["ali_3003"]
    assert info.panel_ref == record["subId"] == body["client"]["subId"]
    assert info.sub_url == f"{SUB}/{record['subId']}" and len(info.links) == 2
    assert info.status == "active" and info.expire_at == s.expire_at

    modern.set_usage("ali_3003", 2 * GB, 3 * GB, int(time.time() * 1000))
    got = await client.get_user("ali_3003")
    assert got.used_bytes == 5 * GB and got.online_at is not None

    uuid_before = record["uuid"]
    new_expire = s.expire_at + timedelta(days=10)
    renewed = await client.renew_user("ali_3003", data_limit_bytes=80 * GB, expire_at=new_expire)
    update = modern.bodies("POST", "/panel/api/clients/update/ali_3003")[0]
    assert update["id"] == uuid_before and update["subId"] == record["subId"] and update["enable"] is True
    assert update["limitIp"] == 3 and "reverse" not in update and "allowedIPs" not in update
    assert "/panel/api/clients/resetTraffic/ali_3003" in modern.paths("POST")
    assert renewed.used_bytes == 0 and renewed.data_limit_bytes == 80 * GB and renewed.expire_at == new_expire
    assert modern.records["ali_3003"]["uuid"] == uuid_before  # config links keep working

    await client.delete_user("ali_3003")
    assert "ali_3003" not in modern.records
    await client.delete_user("ali_3003")  # "not found" -> fine
    with pytest.raises(UserNotFound):
        await client.get_user("ali_3003")
    probes = [p for p in modern.paths("GET") if "speedvipbot-probe" in p]
    assert len(probes) == 1  # API generation detected once per panel


async def test_modern_user_exists_and_disabled_status(session, app, modern):
    client = await client_for(session, app, modern, options={"inbound_ids": [1]})
    await client.create_user(spec())
    with pytest.raises(UserExists):
        await client.create_user(spec())
    modern.records["ali_3003"]["enable"] = False
    assert (await client.get_user("ali_3003")).status == "disabled"


async def test_modern_session_expiry_relogin(session, app, modern):
    client = await client_for(session, app, modern, options={"inbound_ids": [1]})
    await client.create_user(spec())
    modern.restart()  # XHR calls now get 401
    await client.get_user("ali_3003")
    assert modern.logins == 2


async def test_modern_api_token(session, app, modern):
    modern.api_tokens.add("xui-api-token")
    client = await client_for(session, app, modern, options={"inbound_ids": [1]},
                              api_token_enc=app.cipher.encrypt("xui-api-token"))
    await client.create_user(spec())  # POSTs without cookie/CSRF are fine with a bearer token
    assert modern.logins == 0 and "ali_3003" in modern.records


async def test_modern_rejected_api_token_falls_back_to_login(session, app, modern):
    client = await client_for(session, app, modern, options={"inbound_ids": [1]},
                              api_token_enc=app.cipher.encrypt("revoked"))
    await client.list_inbounds()
    assert modern.logins == 1


async def test_modern_system_status(session, app, modern):
    modern.online = ["seed1"]
    client = await client_for(session, app, modern)
    status = await client.system_status()
    assert status.version == "3.10.2" and status.users_online == 1
    assert "/panel/api/clients/onlines" in modern.paths("POST")


async def test_sub_link_read_from_panel_settings_when_sub_url_is_empty(session, app, classic):
    """No Sub URL entered by the admin: the link comes from the panel's own subscription settings."""
    from app.services.panels.xui import sub_base_from_settings

    classic.default_settings = {"subEnable": True, "subURI": "https://sub.example.com:2096/feed/"}
    client = await client_for(session, app, classic, sub_url=None, options={"inbound_ids": [1]})
    info = await client.create_user(spec())
    assert info.sub_url == f"https://sub.example.com:2096/feed/{info.panel_ref}"
    again = await client.get_user(info.username, panel_ref=info.panel_ref)
    assert again.sub_url == info.sub_url
    # read once (cached); v2 panels have no /panel/api/setting, so the old path answers
    assert len([p for p in classic.paths("POST") if p.endswith("/panel/setting/defaultSettings")]) == 1

    # older panels: computed from subDomain / subPort / subPath / TLS like 3x-ui does
    assert sub_base_from_settings({"subPort": 2096, "subPath": "/sub/", "subDomain": "d.example.com",
                                   "subCertFile": "/c.pem", "subKeyFile": "/k.pem"}, "https://p.example.com:54321") \
        == "https://d.example.com:2096/sub/"
    assert sub_base_from_settings({"subPort": 2096, "subPath": "sub"}, "http://1.2.3.4:2053/x") == "http://1.2.3.4:2096/sub"
    assert sub_base_from_settings({"subPort": 443, "subPath": "/s/", "subCertFile": "a", "subKeyFile": "b"},
                                  "https://p.example.com") == "https://p.example.com/s/"


async def test_sub_link_disabled_on_panel_falls_back_to_configs(session, app, classic):
    classic.default_settings = {"subEnable": False, "subURI": ""}
    classic.all_settings = {"subEnable": False}
    client = await client_for(session, app, classic, sub_url=None, options={"inbound_ids": [1]})
    info = await client.create_user(spec())
    assert info.sub_url is None


async def test_v3_panel_sub_link_from_api_settings(session, app, modern):
    """3x-ui v3 serves the settings under /panel/api/setting (the old /panel/setting path is gone)."""
    modern.all_settings = {"subEnable": True, "subURI": "", "subDomain": "sub.example.com", "subPort": 2096,
                           "subPath": "/mysub/", "subCertFile": "/c.pem", "subKeyFile": "/k.pem"}
    client = await client_for(session, app, modern, sub_url=None, options={"inbound_ids": [1]})
    info = await client.create_user(spec())
    assert info.sub_url == f"https://sub.example.com:2096/mysub/{info.panel_ref}"
    assert any(p.endswith("/panel/api/setting/all") for p in modern.paths("POST"))


async def test_panel_added_by_ip_with_tls_subscription_uses_the_domain(session, app, modern):
    """A link on the IP would fail the certificate check: the domain of the certificate is used."""
    from app.services.panels.xui import sub_base_from_settings

    settings = {"subEnable": True, "subPort": 2096, "subPath": "/sub/",
                "subCertFile": "/root/cert/vpn.example.com/fullchain.pem",
                "subKeyFile": "/root/cert/vpn.example.com/privkey.pem"}
    assert sub_base_from_settings(settings, "https://5.6.7.8:2053/panel") == "https://vpn.example.com:2096/sub/"
    assert sub_base_from_settings({**settings, "webDomain": "panel.example.org"}, "https://5.6.7.8:2053") \
        == "https://panel.example.org:2096/sub/"
    # without TLS the IP is fine, and the default port is 3x-ui's 2096
    assert sub_base_from_settings({"subPath": "/sub/"}, "http://5.6.7.8:2053") == "http://5.6.7.8:2096/sub/"
    modern.all_settings = settings
    client = await client_for(session, app, modern, sub_url=None, options={"inbound_ids": [1]})
    info = await client.create_user(spec())
    assert info.sub_url == f"https://vpn.example.com:2096/sub/{info.panel_ref}"


async def test_pasted_client_link_as_sub_url_is_used_as_the_base(session, app, modern):
    """The admin pasted one client's full link: new links must not nest the old subId."""
    from app.services.panels._common import strip_client_sub_id

    assert strip_client_sub_id("https://vip.speedit.ir:2096/link/0sldi88t9ydpvisw") == "https://vip.speedit.ir:2096/link/"
    assert strip_client_sub_id("https://d.com:2096/link/0sldi88t9ydpvisw/") == "https://d.com:2096/link/"
    # a real base is kept: one segment (3x-ui's random subPath) or a non-subId segment
    assert strip_client_sub_id("https://d.com:2096/ab12cd34ef56gh78/") == "https://d.com:2096/ab12cd34ef56gh78/"
    assert strip_client_sub_id("https://d.com/sub/feed") == "https://d.com/sub/feed"
    client = await client_for(session, app, modern, sub_url="https://vip.speedit.ir:2096/link/0sldi88t9ydpvisw",
                              options={"inbound_ids": [1]})
    info = await client.create_user(spec())
    assert info.sub_url == f"https://vip.speedit.ir:2096/link/{info.panel_ref}"
