"""Nova-X Panel delivery helpers: .ovpn parsing, mode detection and the rich-template rendering.

These exercise the pure-Python glue that selects a delivery template per Nova mode and packs
config files into `VpnAccount.links[]` markers; the FakeClient used elsewhere intentionally
bypasses NovaClient (it monkeypatches `get_client`), so we test the pieces directly."""

from __future__ import annotations

import pytest

from app.services import vpn as vpn_service
from app.services.panels.nova import (
    OPENVPN_FILE_PREFIX,
    OVPN_PANEL_REF_PREFIX,
    WG_PANEL_REF_PREFIX,
    pack_openvpn_file,
    pack_wireguard_file,
    unpack_openvpn_file,
    unpack_wireguard_file,
)


class _Account:
    """Stand-in for VpnAccount — only the fields the delivery helpers read."""

    def __init__(
        self,
        *,
        username: str = "ud0e735ebae",
        panel_ref: str | None = None,
        links: list[str] | None = None,
        used_bytes: int = 0,
        data_limit_gb: int = 30,
        days: int = 30,
    ) -> None:
        self.username = username
        self.panel_ref = panel_ref
        self.links = links or []
        self.used_bytes = used_bytes
        self.data_limit_gb = data_limit_gb
        self.days = days


SAMPLE_OVPN = (
    "# username: ud0e735ebae\n"
    "# password: 74d782923e5fadbffcb652e1\n"
    "\n"
    "client\n"
    "dev tun\n"
    "proto tcp\n"
    "remote 94.184.6.3 1194\n"
    "resolv-retry infinite\n"
    "nobind\n"
    "persist-key\n"
    "persist-tun\n"
    "<ca>...</ca>\n"
    "<cert>...</cert>\n"
    "<key>...</key>\n"
)

SAMPLE_WG_CONF = (
    "[Interface]\n"
    "PrivateKey = YL5dz8...\n"
    "Address = 10.66.66.3/32\n"
    "DNS = 1.1.1.1\n"
    "\n"
    "[Peer]\n"
    "PublicKey = PK...\n"
    "AllowedIPs = 0.0.0.0/0\n"
    "Endpoint = 94.184.6.3:51820\n"
    "PersistentKeepalive = 25\n"
)


# ---- .ovpn parsing ---------------------------------------------------------------


def test_parse_ovpn_fields_extracts_server_port_proto_and_credentials() -> None:
    fields = vpn_service._parse_ovpn_fields(SAMPLE_OVPN)
    assert fields["server"] == "94.184.6.3"
    assert fields["port"] == "1194"
    assert fields["proto"] == "tcp"
    assert fields["user"] == "ud0e735ebae"
    assert fields["password"] == "74d782923e5fadbffcb652e1"


def test_parse_ovpn_fields_is_tolerant_of_missing_lines() -> None:
    fields = vpn_service._parse_ovpn_fields("client\ndev tun\n")
    # No remote / no proto / no credential comments → sentinels, never a KeyError
    assert fields["server"] == "-" and fields["port"] == "-" and fields["proto"] == "-"
    assert fields["user"] == "" and fields["password"] == ""


# ---- file marker roundtrips -----------------------------------------------------


@pytest.mark.parametrize("client_name,extension,body", [
    ("ud0e735ebae", "ovpn", SAMPLE_OVPN),
    ("u8577300f7a", "conf", SAMPLE_WG_CONF),
])
def test_file_markers_roundtrip_through_links_storage(client_name: str, extension: str, body: str) -> None:
    pack = pack_openvpn_file if extension == "ovpn" else pack_wireguard_file
    unpack = unpack_openvpn_file if extension == "ovpn" else unpack_wireguard_file
    link = pack(client_name, body)
    assert link.startswith("file:")
    filename, payload = unpack(link)
    assert filename == f"{client_name}.{extension}"
    assert payload.decode("utf-8") == body


def test_unpack_rejects_the_other_kind_of_marker() -> None:
    ovpn_link = pack_openvpn_file("alice", SAMPLE_OVPN)
    wg_link = pack_wireguard_file("alice", SAMPLE_WG_CONF)
    assert unpack_wireguard_file(ovpn_link) is None
    assert unpack_openvpn_file(wg_link) is None
    # And anything that isn't a file marker at all is also rejected cleanly.
    assert unpack_openvpn_file("vless://uuid@host.example.com:443") is None
    assert unpack_wireguard_file("https://sub.example.com/sub/token") is None


# ---- mode routing ---------------------------------------------------------------


def test_nova_mode_of_reads_panel_ref_prefix_and_falls_back_to_xray() -> None:
    assert vpn_service._nova_mode_of(_Account(panel_ref=None)) == "xray"
    assert vpn_service._nova_mode_of(_Account(panel_ref="ref-xui-uuid")) == "xray"
    assert vpn_service._nova_mode_of(_Account(panel_ref=f"{OVPN_PANEL_REF_PREFIX}alice")) == "openvpn"
    assert vpn_service._nova_mode_of(_Account(panel_ref=f"{WG_PANEL_REF_PREFIX}alice-uuid")) == "wireguard"


def test_openvpn_file_body_reads_first_marker_in_links() -> None:
    link = pack_openvpn_file("alice", SAMPLE_OVPN)
    body = vpn_service._openvpn_file_body(_Account(links=[
        "vless://whatever",  # ordinary xray link, should be skipped
        link,
    ]))
    assert body == SAMPLE_OVPN
    assert vpn_service._openvpn_file_body(_Account(links=["vless://whatever"])) is None


# ---- human-friendly bytes/remaining --------------------------------------------


@pytest.mark.parametrize("value,expected_suffix", [
    (0, "مگ"),
    (512, "مگ"),
    (5 * 1024**2, "مگ"),
    (5 * 1024**3, "گیگ"),
])
def test_fmt_bytes_scales_by_unit(value: int, expected_suffix: str) -> None:
    out = vpn_service.fmt_bytes(value)
    assert out.endswith(expected_suffix)


def test_fmt_remaining_tracks_used_bytes() -> None:
    account = _Account(data_limit_gb=30, used_bytes=5 * 1024**3)
    remaining = vpn_service.fmt_remaining(account)
    # 25 GB left — the exact float formatting changes with the helper's rounding, we only care about
    # the "25" prefix and the unit.
    assert "25" in remaining and "گیگ" in remaining


def test_fmt_remaining_unlimited_when_plan_has_no_quota() -> None:
    account = _Account(data_limit_gb=0, used_bytes=10 * 1024**3)
    # Unlimited plans report "∞" regardless of usage.
    assert vpn_service.fmt_remaining(account) == vpn_service.texts.UNLIMITED


# ---- the "my services" screen for Nova OpenVPN / WireGuard -----------------------


def test_service_link_ignores_packed_config_files() -> None:
    """`links[]` can hold a packed .ovpn/.conf marker, which is a base64 blob several KB long, not
    a URL. Handing it to the service screen as "your subscription link" blew past Telegram's
    4096-character message limit, so the edit failed and tapping the service showed nothing."""
    body = SAMPLE_OVPN + "x" * 5000  # a real .ovpn carries multi-KB certificates
    account = _Account(
        panel_ref=f"{OVPN_PANEL_REF_PREFIX}ud0e735ebae",
        links=[pack_openvpn_file("ud0e735ebae", body)],
    )
    account.sub_url = None
    assert len(account.links[0]) > 4096
    assert vpn_service.service_link(account) is None


def test_service_link_ignores_packed_wireguard_file() -> None:
    account = _Account(
        panel_ref=f"{WG_PANEL_REF_PREFIX}abc",
        links=[pack_wireguard_file("abc", SAMPLE_WG_CONF)],
    )
    account.sub_url = None
    assert vpn_service.service_link(account) is None


def test_service_link_still_returns_a_real_link() -> None:
    account = _Account(links=["vless://uuid@host:443?type=tcp#name"])
    account.sub_url = None
    assert vpn_service.service_link(account) == "vless://uuid@host:443?type=tcp#name"

    with_sub = _Account(links=[])
    with_sub.sub_url = "https://panel.example/sub/abc"
    assert vpn_service.service_link(with_sub) == "https://panel.example/sub/abc"


def test_config_files_lists_openvpn_and_wireguard_attachments() -> None:
    """What the "get the config file again" button re-sends."""
    account = _Account(
        panel_ref=f"{OVPN_PANEL_REF_PREFIX}u1",
        links=["vless://uuid@host:443#n", pack_openvpn_file("u1", SAMPLE_OVPN)],
    )
    files = vpn_service.config_files(account)
    assert [name for name, _ in files] == ["u1.ovpn"]
    assert b"remote 94.184.6.3 1194" in files[0][1]

    wg = _Account(panel_ref=f"{WG_PANEL_REF_PREFIX}u2", links=[pack_wireguard_file("u2", SAMPLE_WG_CONF)])
    assert [name for name, _ in vpn_service.config_files(wg)] == ["u2.conf"]

    assert vpn_service.config_files(_Account(links=["vless://x@h:1#n"])) == []


async def test_get_user_reattaches_the_wireguard_conf() -> None:
    """A WireGuard account whose .conf was never cached (or was wiped by a sync) recovers it on the
    next get_user, so the re-download works. The ref keeps its `wg:` marker through the round-trip."""
    from app.services.panels import nova
    from app.services.panels.base import VpnUserInfo

    client = object.__new__(nova.NovaClient)  # bypass __init__ (no HTTP needed for this unit)

    async def _fake_super_get_user(self, username, panel_ref=None):
        return VpnUserInfo(
            username=username, status="active", used_bytes=0, data_limit_bytes=None,
            expire_at=None, sub_url="https://panel.example/sub/x", links=["vless://u@h:1#n"],
            panel_ref="raw123",
        )

    async def _fake_fetch(sub_url):
        return SAMPLE_WG_CONF

    # patch the inherited get_user and the live conf fetch
    import app.services.panels.xui as xui
    orig = xui.XuiClient.get_user
    xui.XuiClient.get_user = _fake_super_get_user  # type: ignore[assignment]
    client._try_fetch_wireguard_conf = _fake_fetch  # type: ignore[attr-defined]
    client._panel_openvpn_mirror = lambda: False  # type: ignore[attr-defined]
    try:
        info = await client.get_user("u2", panel_ref=f"{WG_PANEL_REF_PREFIX}raw123")
    finally:
        xui.XuiClient.get_user = orig  # type: ignore[assignment]

    assert info.panel_ref.startswith(WG_PANEL_REF_PREFIX)
    files = [unpack_wireguard_file(raw) for raw in info.links]
    assert any(f is not None and f[0] == "u2.conf" for f in files)


def test_is_config_capable_covers_wireguard_without_a_stored_file() -> None:
    """A WireGuard / OpenVPN service is config-capable even with nothing cached yet (the file is
    fetched live on demand), so the «get the config file» button is always offered for them."""
    wg = _Account(panel_ref=f"{WG_PANEL_REF_PREFIX}abc", links=["vless://u@h:1#n"])
    assert vpn_service.is_config_capable(wg) is True
    ov = _Account(panel_ref=f"{OVPN_PANEL_REF_PREFIX}u1", links=[])
    assert vpn_service.is_config_capable(ov) is True
    # a plain xray sub is not file-based
    assert vpn_service.is_config_capable(_Account(links=["vless://u@h:1#n"])) is False
    # a stored file alone also qualifies
    assert vpn_service.is_config_capable(_Account(links=[pack_wireguard_file("u2", SAMPLE_WG_CONF)])) is True


def test_service_view_shows_config_button_for_wireguard_without_stored_file() -> None:
    from types import SimpleNamespace

    from app.keyboards import vpn as kb_vpn
    from app.texts import vpn as vtexts

    account = _Account(panel_ref=f"{WG_PANEL_REF_PREFIX}abc", links=["vless://u@h:1#n"])
    account.sub_url = "https://panel.example/sub/x"
    account.is_test = False
    service = SimpleNamespace(id=7, status="active")
    labels = [b.text for row in kb_vpn.service_view(service, account).inline_keyboard for b in row]
    assert vtexts.BTN_CONFIG_FILE in labels


def test_delivery_keyboard_offers_config_file_when_present() -> None:
    """The delivery message (OpenVPN / WireGuard) must carry the «دریافت فایل کانفیگ» button so the
    buyer can re-receive the file right there, not only from the «my services» screen."""
    from app.keyboards import vpn as kb_vpn
    from app.texts import vpn as vtexts

    def _labels(markup) -> list[str]:
        return [b.text for row in markup.inline_keyboard for b in row]

    assert vtexts.BTN_CONFIG_FILE in _labels(kb_vpn.delivered(5, "https://sub", has_config_file=True))
    assert vtexts.BTN_CONFIG_FILE not in _labels(kb_vpn.delivered(5, "https://sub"))


def test_nova_openvpn_sub_url_normalized_for_v3_split() -> None:
    """Nova-X v3.0+ returns 404 on bare `/sub/<id>` for module-scope OpenVPN accounts;
    the OpenVPN profile endpoint `/sub/<id>/openvpn.ovpn` works across all scopes."""
    from app.services.panels.nova import NovaClient, format_openvpn_sub_url

    assert (
        format_openvpn_sub_url("https://sub.example.com:2096/sub/a1b2c3d4e5f6")
        == "https://sub.example.com:2096/sub/a1b2c3d4e5f6/openvpn.ovpn"
    )
    assert (
        format_openvpn_sub_url("https://sub.example.com:2096/custom/a1b2c3d4e5f6/")
        == "https://sub.example.com:2096/custom/a1b2c3d4e5f6/openvpn.ovpn"
    )
    # Idempotent if panel already appends .ovpn / per-inbound route
    already = "https://sub.example.com:2096/sub/a1b2c3d4e5f6/openvpn.ovpn"
    assert format_openvpn_sub_url(already) == already
    per_ib = "https://sub.example.com:2096/sub/a1b2c3d4e5f6/ovpn/udp1195"
    assert format_openvpn_sub_url(per_ib) == per_ib
    # Domain + sub_id fallback when raw_url missing
    assert (
        format_openvpn_sub_url(None, sub_id="deadbeef1234", sub_domain="sub.example.com")
        == "https://sub.example.com:2096/sub/deadbeef1234/openvpn.ovpn"
    )

    client = object.__new__(NovaClient)
    info = client._openvpn_info(
        "u1",
        {"sub_id": "abcd1234", "sub_url": "https://panel.example.com:2096/sub/abcd1234", "enable": True},
    )
    assert info.sub_url == "https://panel.example.com:2096/sub/abcd1234/openvpn.ovpn"

    # Existing DB rows saved with legacy bare sub_url also resolve to /openvpn.ovpn
    ovpn_acc = _Account(panel_ref=f"{OVPN_PANEL_REF_PREFIX}u1", links=[])
    ovpn_acc.sub_url = "https://panel.example.com:2096/sub/legacy123"
    assert vpn_service.service_link(ovpn_acc) == "https://panel.example.com:2096/sub/legacy123/openvpn.ovpn"

    # Nova v3.0+ inbound-scope OpenVPN accounts keep their clean `/sub/<id>` URL (both `/sub/<id>` HTML page and `/openvpn.ovpn` work)
    from app.services.panels.nova import OVPN_INBOUND_PANEL_REF_PREFIX

    ovpn_inb = _Account(panel_ref=f"{OVPN_INBOUND_PANEL_REF_PREFIX}u1", links=[])
    ovpn_inb.sub_url = "https://panel.example.com:2096/sub/inb123"
    assert vpn_service.service_link(ovpn_inb) == "https://panel.example.com:2096/sub/inb123"

    # Non-OpenVPN accounts keep their exact sub_url unchanged
    xray_acc = _Account(panel_ref="xray-uuid", links=[])
    xray_acc.sub_url = "https://panel.example.com:2096/sub/xray123"
    assert vpn_service.service_link(xray_acc) == "https://panel.example.com:2096/sub/xray123"


def _mock_nova_client(handler):
    from datetime import timedelta
    from types import SimpleNamespace
    from app.services.panels import nova

    client = object.__new__(nova.NovaClient)
    client.panel = SimpleNamespace(id=1, base_url="https://panel.example.com:2053", sub_url="")
    client.options = {}

    async def _obj(method, path, action, *, json_body=None, missing_ok=False, timeout_s=None):
        return await handler(method, path, action, json_body=json_body, missing_ok=missing_ok)

    client._obj = _obj  # type: ignore[assignment]
    return client


async def test_nova_v3_inbound_scope_openvpn_lifecycle() -> None:
    """Nova v3.0+ splits OpenVPN into module vs inbound scopes and auto-disables the module default.
    When an enabled `inbound`-scope inbound exists, NovaClient provisions via `/unified-clients/add`
    so `/sub/<subId>` and `/sub/<subId>/openvpn.ovpn` both work, then uses `/clients/*` for sync/renew/toggle/del."""
    from datetime import datetime, timedelta, timezone
    from app.services.panels.base import VpnUserSpec
    from app.services.panels.nova import NOVA_DELIVERY_OPENVPN, OVPN_INBOUND_PANEL_REF_PREFIX

    calls: list[tuple[str, str, dict | None]] = []

    async def _handler(method, path, action, *, json_body=None, missing_ok=False):
        calls.append((method, path, json_body))
        if path == "/panel/api/openvpn/inbounds?scope=inbound":
            return [{"id": 19, "name": "server", "enable": True, "scope": "inbound"}]
        if path == "/panel/api/unified-clients/add":
            return {
                "name": json_body["name"],
                "password": json_body["password"],
                "subId": "90b205765fabcb60",
                "subUrl": "https://nova.example.com:2096/sub/90b205765fabcb60",
                "openvpn": True,
            }
        if path == "/panel/api/clients/get/ovpn_user":
            return {
                "client": {
                    "email": "ovpn_user",
                    "subId": "90b205765fabcb60",
                    "enable": True,
                    "totalGB": 10 * (1024 ** 3),
                    "expiryTime": 1900000000000,
                    "limitIp": 1,
                },
                "usedTraffic": 512,
                "subUrl": "https://nova.example.com:2096/sub/90b205765fabcb60",
                "moduleOnly": True,
            }
        if path.startswith("/panel/api/openvpn/client/config"):
            return {"config": "client\ndev tun\nproto tcp\nremote 1.2.3.4 1194\n", "filename": "ovpn_user.ovpn"}
        if path in (
            "/panel/api/clients/update/ovpn_user",
            "/panel/api/clients/resetTraffic/ovpn_user",
            "/panel/api/clients/del/ovpn_user",
            "/panel/api/openvpn/client/del",
        ):
            return {"ok": True}
        return None

    client = _mock_nova_client(_handler)
    expire = datetime.now(timezone.utc) + timedelta(days=30)
    spec = VpnUserSpec(
        username="ovpn_user",
        data_limit_bytes=10 * (1024 ** 3),
        expire_at=expire,
        user_limit=1,
        extras={"nova_delivery": NOVA_DELIVERY_OPENVPN, "ovpn_password": "secret123"},
    )

    info = await client.create_user(spec)
    assert info.panel_ref == f"{OVPN_INBOUND_PANEL_REF_PREFIX}ovpn_user"
    assert info.sub_url == "https://nova.example.com:2096/sub/90b205765fabcb60"
    assert any(unpack_openvpn_file(l) is not None for l in info.links)
    unified_req = next(body for m, p, body in calls if p == "/panel/api/unified-clients/add")
    assert unified_req["openvpnInboundIds"] == [19]

    # get_user uses /clients/get and preserves ovpn:inb:
    got = await client.get_user("ovpn_user", panel_ref=info.panel_ref)
    assert got.used_bytes == 512
    assert got.sub_url == "https://nova.example.com:2096/sub/90b205765fabcb60"
    assert got.panel_ref == info.panel_ref

    # set_user_enabled updates via /clients/update
    calls.clear()
    await client.set_user_enabled("ovpn_user", False, panel_ref=info.panel_ref)
    upd = next(body for m, p, body in calls if p == "/panel/api/clients/update/ovpn_user")
    assert upd["enable"] is False
    assert upd["totalGB"] == 10 * (1024 ** 3)

    # renew_user updates limits via /clients/update and resets via /clients/resetTraffic
    calls.clear()
    await client.renew_user(
        "ovpn_user", data_limit_bytes=20 * (1024 ** 3), expire_at=expire, reset_usage=True, panel_ref=info.panel_ref,
    )
    upd2 = next(body for m, p, body in calls if p == "/panel/api/clients/update/ovpn_user")
    assert upd2["totalGB"] == 20 * (1024 ** 3)
    assert any(p == "/panel/api/clients/resetTraffic/ovpn_user" for _, p, _ in calls)

    # delete_user calls /clients/del
    calls.clear()
    await client.delete_user("ovpn_user", panel_ref=info.panel_ref)
    assert any(p == "/panel/api/clients/del/ovpn_user" for _, p, _ in calls)


async def test_nova_openvpn_rbac_and_legacy_fallbacks() -> None:
    """Non-owner RBAC tokens fall back from unified-clients/add -> clients/add with vpnInboundIds;
    legacy Nova panels without enabled inbound-scope inbounds fall back to /openvpn/client/add."""
    from app.services.panels.base import PanelError, VpnUserSpec
    from app.services.panels.nova import NOVA_DELIVERY_OPENVPN, OVPN_INBOUND_PANEL_REF_PREFIX, OVPN_PANEL_REF_PREFIX

    calls: list[tuple[str, str, dict | None]] = []

    async def _rbac_handler(method, path, action, *, json_body=None, missing_ok=False):
        calls.append((method, path, json_body))
        if path == "/panel/api/openvpn/inbounds?scope=inbound":
            return [{"id": 7, "name": "server", "enable": True, "scope": "inbound"}]
        if path == "/panel/api/unified-clients/add":
            raise PanelError("add unified openvpn client: forbidden (HTTP 403)")
        if path == "/panel/api/clients/add":
            return {"email": "rbac_user", "subId": "subrbac1", "subUrl": "https://nova.example.com:2096/sub/subrbac1"}
        if path.startswith("/panel/api/clients/get/"):
            return None
        return None

    client = _mock_nova_client(_rbac_handler)
    info = await client.create_user(VpnUserSpec(
        username="rbac_user",
        data_limit_bytes=5 * (1024 ** 3),
        expire_at=None,
        extras={"nova_delivery": NOVA_DELIVERY_OPENVPN, "ovpn_password": "pw1"},
    ))
    assert info.panel_ref == f"{OVPN_INBOUND_PANEL_REF_PREFIX}rbac_user"
    assert info.sub_url == "https://nova.example.com:2096/sub/subrbac1"
    clients_add = next(body for _, p, body in calls if p == "/panel/api/clients/add")
    assert clients_add["inboundIds"] == []
    assert clients_add["vpnInboundIds"] == {"openvpn": [7]}
    assert clients_add["vpnCredentials"] == {"openvpn": {"username": "rbac_user", "password": "pw1"}}

    # Legacy fallback when inbound scope has no enabled inbounds
    async def _legacy_handler(method, path, action, *, json_body=None, missing_ok=False):
        calls.append((method, path, json_body))
        if path == "/panel/api/openvpn/inbounds?scope=inbound":
            return []
        if path == "/panel/api/openvpn/client/add":
            return {"ok": True}
        if path == "/panel/api/openvpn/status":
            return {"clients": [{"name": "leg_user", "sub_id": "leg123", "sub_url": "https://nova.example.com:2096/sub/leg123", "enable": True}]}
        return None

    calls.clear()
    legacy_client = _mock_nova_client(_legacy_handler)
    leg_info = await legacy_client.create_user(VpnUserSpec(
        username="leg_user",
        data_limit_bytes=None,
        expire_at=None,
        extras={"nova_delivery": NOVA_DELIVERY_OPENVPN, "ovpn_password": "pw2"},
    ))
    assert leg_info.panel_ref == f"{OVPN_PANEL_REF_PREFIX}leg_user"
    assert leg_info.sub_url == "https://nova.example.com:2096/sub/leg123/openvpn.ovpn"
    assert any(p == "/panel/api/openvpn/client/add" for _, p, _ in calls)
