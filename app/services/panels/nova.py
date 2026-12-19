"""Nova-X Panel client (https://github.com/NOVA-X-PANEL/NOVA-X-PANEL).

Nova-X Panel is a 3x-ui v3 fork plus bolted-on OpenVPN and AmneziaWG plugins. The 3x-ui API is
unchanged, so VLESS/VMess/Trojan/Shadowsocks/WireGuard inbounds flow through the existing
XuiClient as-is.

On top of that Nova exposes an OpenVPN plugin under ``/panel/api/openvpn/*``:

- ``POST /panel/api/openvpn/client/add``    ``{"name", "password", "totalGB", "expiryTime", "limitIp"}``
- ``POST /panel/api/openvpn/client/update`` (same shape, keys optional; empty keeps the old value)
- ``POST /panel/api/openvpn/client/reset``  ``{"name"}``
- ``POST /panel/api/openvpn/client/del``    ``{"name"}``
- ``GET  /panel/api/openvpn/status``        → `{clients: [OpenVPNClientInfo…]}` with per-client traffic
- ``GET  /panel/api/openvpn/client/config?client=<name>&raw=true`` → ``{"config", "filename"}``

Each VPN product can be marked (by the admin on its plan card) as ``nova_delivery`` ∈ ``xray`` /
``openvpn`` / ``wireguard``. ``vpn.provision()`` reads it and passes it along in
``VpnUserSpec.extras``; the client here routes create/get/renew/delete to the matching endpoint:

* ``xray``/``wireguard`` → the inherited XuiClient flow (xray inbounds; WireGuard is just a
  WireGuard inbound with a WG-shaped subscription link).
* ``openvpn`` → Nova's OpenVPN plugin. No xray user is created. The buyer gets the full ``.ovpn``
  profile, their username + password inside its header, and usage read from the OpenVPN status
  endpoint.

Account rows for OpenVPN clients carry ``panel_ref = \"ovpn:<username>\"`` so later lifecycle
calls (renewal, deletion, usage sync) can tell them apart from xray clients, which store the
3x-ui client UUID in ``panel_ref``. Sales-only: NOVA stays out of ``AUTO_PANEL_TYPES`` because the
panel has no admin-account API.
"""

from __future__ import annotations

import base64
import contextlib
import logging
from datetime import datetime, timezone
from typing import Any

from app.services.panels._common import from_ms, limit_or_none, path_quote, to_int
from app.services.panels.base import (
    AdminAccount,
    AdminUsage,
    PanelError,
    UserExists,
    UserNotFound,
    VpnUserInfo,
    VpnUserSpec,
    register,
)
from app.services.panels.xui import (
    MODERN_CLIENT_FIELDS,
    XuiClient,
    XuiFailure,
    _client_status,
    _is_not_found,
)

logger = logging.getLogger(__name__)

OPENVPN_FILE_PREFIX = "file:openvpn:"
"""Marker on a ``VpnAccount.links[]`` entry. Full form: ``file:openvpn:<name>.ovpn;base64,<...>``.
The delivery handler reads this and sends the config as a Telegram document."""

OVPN_PANEL_REF_PREFIX = "ovpn:"
"""Prefix stored on ``VpnAccount.panel_ref`` to mark a client that lives in Nova's OpenVPN plugin
instead of (or in addition to) an xray inbound."""

OVPN_INBOUND_PANEL_REF_PREFIX = "ovpn:inb:"
"""Prefix stored on ``VpnAccount.panel_ref`` for Nova v3.0+ OpenVPN clients provisioned in
``VpnScopeInbound`` (unified Inbounds/Clients surface, whose ``/sub/<subId>`` and
``/sub/<subId>/openvpn.ovpn`` both resolve cleanly)."""

OPENVPN_CREATE_TIMEOUT = 180.0
"""The OpenVPN plugin shells out to easy-rsa for every ``client/add``, which routinely takes
60–120 s on a busy host (CA init on first use, key generation, index rebuild, writable mount
syncs). The panel-wide default of 20 s times out mid-cert every time, and even 90 s wasn't
enough on the live Nova build. OpenVPN-only endpoints use a 3-minute deadline so the buyer sees
a single success message instead of an error that a background retry then fixes."""

WG_PANEL_REF_PREFIX = "wg:"
"""Prefix stored on ``VpnAccount.panel_ref`` to mark a WireGuard-mode Nova client (xray inbound
with a wireguard protocol). The actual xray UUID follows the prefix."""

WG_FILE_PREFIX = "file:wireguard:"
"""Marker on a ``VpnAccount.links[]`` entry for a WireGuard .conf attachment."""

NOVA_DELIVERY_XRAY = "xray"
NOVA_DELIVERY_OPENVPN = "openvpn"
NOVA_DELIVERY_WIREGUARD = "wireguard"


def _pack(prefix: str, name: str, extension: str, body: str) -> str:
    encoded = base64.b64encode(body.encode("utf-8")).decode("ascii")
    safe = (name or "nova").strip().replace("/", "_").replace("\\", "_") or "nova"
    return f"{prefix}{safe}.{extension};base64,{encoded}"


def _unpack(prefix: str, link: str) -> tuple[str, bytes] | None:
    if not link.startswith(prefix):
        return None
    try:
        tail = link[len(prefix):]
        filename, _, payload = tail.partition(";base64,")
        if not filename or not payload:
            return None
        return filename, base64.b64decode(payload, validate=True)
    except (ValueError, TypeError):
        return None


def pack_openvpn_file(name: str, config: str) -> str:
    """Encode an .ovpn body so it can safely ride inside `VpnAccount.links[]`."""
    return _pack(OPENVPN_FILE_PREFIX, name, "ovpn", config)


def unpack_openvpn_file(link: str) -> tuple[str, bytes] | None:
    """Reverse of `pack_openvpn_file`. Returns `(filename, bytes)` or None if `link` isn't one of ours."""
    return _unpack(OPENVPN_FILE_PREFIX, link)


def pack_wireguard_file(name: str, config: str) -> str:
    """Encode a WireGuard .conf body so it can ride inside `VpnAccount.links[]`."""
    return _pack(WG_FILE_PREFIX, name, "conf", config)


def unpack_wireguard_file(link: str) -> tuple[str, bytes] | None:
    """Reverse of `pack_wireguard_file`."""
    return _unpack(WG_FILE_PREFIX, link)


def _is_openvpn_ref(panel_ref: str | None) -> bool:
    return bool(panel_ref) and str(panel_ref).startswith(OVPN_PANEL_REF_PREFIX)


def _is_inbound_openvpn_ref(panel_ref: str | None) -> bool:
    return bool(panel_ref) and str(panel_ref).startswith(OVPN_INBOUND_PANEL_REF_PREFIX)


def format_openvpn_sub_url(
    raw_url: str | None,
    *,
    sub_id: str | None = None,
    sub_domain: str | None = None,
) -> str | None:
    """Normalize a Nova OpenVPN subscription URL to the working ``.../openvpn.ovpn`` endpoint.

    Nova-X Panel v3.0+ restricts ``GET /sub/<sub_id>`` to unified inbound-scope accounts (returning
    404 for module-scope clients created via ``/panel/api/openvpn/client/add``), while
    ``GET /sub/<sub_id>/openvpn.ovpn`` works across all scopes and serves the client profile.
    """
    from urllib.parse import urlsplit, urlunsplit

    raw = (raw_url or "").strip()
    sid = (sub_id or "").strip()
    if raw:
        parts = urlsplit(raw)
        path = parts.path.rstrip("/")
        lower = path.lower()
        if lower.endswith(("/openvpn.ovpn", "/openvpn-all.ovpn", "/openvpn", "/ovpn")) or "/ovpn/" in lower:
            return raw
        if not path or lower == "/sub":
            if not sid:
                return None
            new_path = f"{path}/{sid}/openvpn.ovpn" if path else f"/sub/{sid}/openvpn.ovpn"
        else:
            new_path = f"{path}/openvpn.ovpn"
        return urlunsplit(parts._replace(path=new_path))

    dom = (sub_domain or "").strip()
    if sid and dom:
        return f"https://{dom}:2096/sub/{sid}/openvpn.ovpn"
    return None


def _looks_like_wireguard_conf(text: str) -> bool:
    return "[Interface]" in text and "PrivateKey" in text and "[Peer]" in text


def _conf_from_wireguard_uri(uri: str) -> str | None:
    """Convert a ``wireguard://PRIVATEKEY@host:port?publickey=…&address=…&dns=…`` share link
    (Nova / 3x-ui WireGuard inbounds serve these, one per line, inside a base64 sub) into the
    plain ``[Interface] … [Peer] …`` config text WireGuard apps expect.

    Returns None if the URL is not a wireguard:// share link or is missing a key field."""
    from urllib.parse import parse_qs, unquote, urlsplit

    uri = (uri or "").strip()
    if not uri.lower().startswith("wireguard://"):
        return None
    parts = urlsplit(uri)
    private_key = unquote(parts.username or "")
    if not private_key or not parts.hostname or not parts.port:
        return None
    qs = parse_qs(parts.query, keep_blank_values=False)
    public_key = (qs.get("publickey") or qs.get("publicKey") or [""])[0]
    address = (qs.get("address") or [""])[0]
    dns = (qs.get("dns") or [""])[0]
    mtu = (qs.get("mtu") or [""])[0]
    preshared = (qs.get("presharedkey") or qs.get("presharedKey") or [""])[0]
    keepalive = (qs.get("keepalive") or qs.get("persistentKeepalive") or [""])[0]
    allowed_ips = (qs.get("allowedips") or qs.get("allowedIPs") or ["0.0.0.0/0, ::/0"])[0]

    interface_lines = [f"PrivateKey = {private_key}"]
    if address:
        interface_lines.append(f"Address = {address}")
    if dns:
        interface_lines.append(f"DNS = {dns}")
    if mtu and mtu.isdigit():
        interface_lines.append(f"MTU = {mtu}")

    peer_lines = []
    if public_key:
        peer_lines.append(f"PublicKey = {public_key}")
    if preshared:
        peer_lines.append(f"PresharedKey = {preshared}")
    peer_lines.append(f"AllowedIPs = {allowed_ips}")
    peer_lines.append(f"Endpoint = {parts.hostname}:{parts.port}")
    if keepalive and keepalive.isdigit() and int(keepalive) > 0:
        peer_lines.append(f"PersistentKeepalive = {keepalive}")

    return "[Interface]\n" + "\n".join(interface_lines) + "\n\n[Peer]\n" + "\n".join(peer_lines) + "\n"


def _try_decode_sub_body(body: str) -> str | None:
    """Pull a WireGuard ``.conf`` body out of a subscription response. Accepts:

    * Raw ``[Interface] … [Peer] …`` text (newer Nova / 3x-ui builds)
    * A base64-encoded blob of share-link URIs — the first ``wireguard://…`` line wins and is
      converted on the fly.
    * A single ``wireguard://…`` URI with no envelope.

    Returns None when no WireGuard config can be extracted."""
    body = (body or "").strip()
    if not body:
        return None
    if _looks_like_wireguard_conf(body):
        return body

    # Does it already carry a wireguard:// URI as-is?
    for line in body.splitlines():
        conf = _conf_from_wireguard_uri(line.strip())
        if conf:
            return conf

    # Otherwise try a base64 decode (Nova serves subs base64 by default).
    try:
        padded = body + "=" * (-len(body) % 4)
        decoded = base64.b64decode(padded, validate=False).decode("utf-8", errors="ignore")
    except Exception:
        return None
    if _looks_like_wireguard_conf(decoded):
        return decoded
    for line in decoded.splitlines():
        conf = _conf_from_wireguard_uri(line.strip())
        if conf:
            return conf
    return None


async def _fetch_sub_text(url: str, verify_ssl: bool = True) -> str | None:
    """Fetch the raw body of a subscription URL. Caller runs it through `_try_decode_sub_body`
    to pull a WireGuard .conf out of the response (which may be base64-wrapped)."""
    import ssl

    import aiohttp

    try:
        kwargs: dict[str, Any] = {}
        if not verify_ssl:
            kwargs["ssl"] = False
        else:
            kwargs["ssl"] = ssl.create_default_context()
        timeout = aiohttp.ClientTimeout(total=10)
        # Some panels serve a WG-formatted response only when the sub client asks for it, so hint
        # we are a native WireGuard client; the ordinary v2ray / clash UA still falls through to
        # the ordinary (base64) sub.
        headers = {"User-Agent": "WireGuard/1.0 (nova-vpn-sales)", "Accept": "*/*"}
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.get(url, headers=headers, **kwargs) as resp:
                if resp.status != 200:
                    return None
                return await resp.text()
    except Exception:
        return None


@register("nova")
class NovaClient(XuiClient):
    """3x-ui-compatible client with Nova's OpenVPN plugin bolted on."""

    async def _fetch_text(self, url: str) -> str | None:
        return await _fetch_sub_text(url, verify_ssl=bool(self.options.get("verify_ssl", True)))

    async def _try_fetch_wireguard_conf(self, sub_url: str) -> str | None:
        """Pull a WireGuard ``.conf`` body out of Nova's subscription endpoint.

        The response shape varies by panel build (raw text on new ones, base64 on older) and by the
        subscription path's own ``?format=`` switch, so we try a few variants in order:

        1. ``{sub_url}?format=wireguard`` — the native hint if the panel honours it.
        2. ``{sub_url}`` — the default sub body.
        3. ``{sub_url}?format=wireguard&nokeepalive=1`` — some 3x-ui forks need the extra flag.

        Each response goes through ``_try_decode_sub_body`` to handle both plain-text and base64
        payloads. Returns the first valid ``[Interface]…[Peer]…`` body, or None if nothing matched."""
        from urllib.parse import urlsplit, urlunsplit

        parts = urlsplit(sub_url)
        base_query = parts.query
        candidates: list[str] = []
        for extra in ("format=wireguard", "", "format=wireguard&nokeepalive=1"):
            query = "&".join(q for q in (base_query, extra) if q)
            candidates.append(urlunsplit(parts._replace(query=query)))
        seen: set[str] = set()
        for candidate in candidates:
            if candidate in seen:
                continue
            seen.add(candidate)
            body = await self._fetch_text(candidate)
            if not body:
                continue
            decoded = _try_decode_sub_body(body)
            if decoded:
                return decoded
        return None

    # ----- helpers ----------------------------------------------------------------

    def _panel_openvpn_mirror(self) -> bool:
        """Legacy opt-in: every xray user also gets an OpenVPN mirror. Superseded by the per-product
        ``nova_delivery`` picker but kept for panels that were set up before it existed."""
        return bool(self.options.get("openvpn_enabled"))

    @staticmethod
    def _delivery(spec: VpnUserSpec | None, panel_ref: str | None = None) -> str:
        """Decide which Nova plugin owns this user — stored panel_ref wins over the spec hint.
        Returns ``xray`` / ``openvpn`` / ``wireguard`` (``wireguard`` is a stored xray inbound,
        so the live flow is identical to ``xray``)."""
        if _is_openvpn_ref(panel_ref):
            return NOVA_DELIVERY_OPENVPN
        if spec is not None:
            mode = str(spec.extras.get("nova_delivery") or "").strip().lower()
            if mode in (NOVA_DELIVERY_OPENVPN, NOVA_DELIVERY_WIREGUARD, NOVA_DELIVERY_XRAY):
                return mode
        return NOVA_DELIVERY_XRAY

    @staticmethod
    def _expiry_ms(expire_at: datetime | None) -> int:
        """Nova expects `expiryTime` in Unix milliseconds. 0 = never expires."""
        if expire_at is None:
            return 0
        if expire_at.tzinfo is None:
            expire_at = expire_at.replace(tzinfo=timezone.utc)
        return int(expire_at.timestamp() * 1000)

    @staticmethod
    def _total_gb(limit_bytes: int | None) -> int:
        """Nova expects a GB integer. 0 = unlimited."""
        if not limit_bytes:
            return 0
        return max(1, int(limit_bytes // (1024 ** 3)))

    # ----- OpenVPN plugin --------------------------------------------------------

    async def _openvpn_add(self, spec: VpnUserSpec, *, password: str) -> None:
        body = {
            "name": spec.username,
            "password": password,
            "totalGB": self._total_gb(spec.data_limit_bytes),
            "expiryTime": self._expiry_ms(spec.expire_at),
            "limitIp": int(spec.user_limit or 0),
        }
        await self._obj(
            "POST", "/panel/api/openvpn/client/add", "add openvpn client",
            json_body=body, timeout_s=OPENVPN_CREATE_TIMEOUT,
        )

    async def _openvpn_update(
        self, username: str, *, data_limit_bytes: int | None, expire_at: datetime | None,
        user_limit: int | None = None, enable: bool | None = None,
    ) -> None:
        body: dict[str, Any] = {"name": username}
        if data_limit_bytes is not None:
            body["totalGB"] = self._total_gb(data_limit_bytes)
        if expire_at is not None:
            body["expiryTime"] = self._expiry_ms(expire_at)
        if user_limit is not None:
            body["limitIp"] = int(user_limit)
        if enable is not None:
            body["enable"] = bool(enable)
        await self._obj(
            "POST", "/panel/api/openvpn/client/update", "update openvpn client",
            json_body=body, timeout_s=OPENVPN_CREATE_TIMEOUT,
        )

    async def _openvpn_reset(self, username: str) -> None:
        with contextlib.suppress(PanelError, UserNotFound):
            await self._obj(
                "POST", "/panel/api/openvpn/client/reset", "reset openvpn traffic",
                json_body={"name": username}, missing_ok=True,
            )

    async def _openvpn_del(self, username: str) -> None:
        with contextlib.suppress(PanelError, UserNotFound):
            await self._obj(
                "POST", "/panel/api/openvpn/client/del", "delete openvpn client",
                json_body={"name": username}, missing_ok=True,
            )

    async def _openvpn_status(self) -> dict[str, Any] | None:
        """The whole OpenVPN panel-status payload, with ``clients`` (per-client usage)."""
        return await self._obj("GET", "/panel/api/openvpn/status", "openvpn status", missing_ok=True)

    async def _openvpn_find(self, username: str) -> dict[str, Any] | None:
        """One client's row from ``/openvpn/status`` (by name), or None."""
        status = await self._openvpn_status()
        if not isinstance(status, dict):
            return None
        for row in status.get("clients") or []:
            if isinstance(row, dict) and str(row.get("name") or "") == username:
                return row
        return None

    async def _openvpn_config(self, username: str) -> str | None:
        """Fetch the full .ovpn text (``raw=true`` returns `{"config", "filename"}`).

        Nova's panel builds the profile from the current server settings every time, so there is
        no need to cache it. Returns None (never raises) when the panel has no OpenVPN profile for
        this client (e.g. the plugin is off)."""
        obj = await self._obj(
            "GET",
            f"/panel/api/openvpn/client/config?client={username}&raw=true",
            "get openvpn config",
            missing_ok=True,
        )
        if obj is None:
            return None
        if isinstance(obj, dict):
            cfg = obj.get("config") or obj.get("profile")
            if isinstance(cfg, str) and cfg.strip():
                return cfg
        return None

    async def _attach_openvpn_file(self, info: VpnUserInfo, *, password: str | None = None) -> VpnUserInfo:
        """Append the ``.ovpn`` config to ``info.links`` as a ``file:openvpn:…`` marker."""
        config = await self._openvpn_config(info.username)
        if not config:
            return info
        header = []
        if password:
            header.append(f"# username: {info.username}")
            header.append(f"# password: {password}")
            header.append("")  # blank line separates the credentials block from the OpenVPN directives
        body = "\n".join(header) + ("\n" if header else "") + config
        link = pack_openvpn_file(info.username, body)
        info.links = [*info.links, link]
        return info

    async def _attach_wireguard_file(self, info: VpnUserInfo) -> VpnUserInfo:
        """Append the WireGuard ``.conf`` to ``info.links`` as a ``file:wireguard:…`` marker.

        Rebuilt live from the subscription each time, so a refresh that overwrites ``account.links``
        keeps the .conf attached (and recovers it for accounts delivered before it was stored).
        If the sub already carries a packed .conf, keep that one; a fetch failure leaves the sub
        links untouched."""
        if any(unpack_wireguard_file(raw) is not None for raw in (info.links or [])):
            return info
        if not info.sub_url:
            return info
        conf = await self._try_fetch_wireguard_conf(info.sub_url)
        if conf:
            info.links = [*info.links, pack_wireguard_file(info.username, conf)]
        return info

    def _password_for(self, spec: VpnUserSpec) -> str:
        """Pick a short, contiguous random password for the OpenVPN client.

        The spec's `note` is a bot-internal marker ("SpeedVipBot tg:... #..."), never a credential:
        using it as a password put spaces and the raw Telegram ID into the user's `.ovpn` and made
        for a password the buyer could not reasonably type. We always generate a fresh 14-character
        random token here. Deterministic in tests where `spec.extras['ovpn_password']` is set."""
        preset = str(spec.extras.get("ovpn_password") or "") if spec.extras else ""
        if preset:
            return preset[:64]
        import secrets
        import string
        alphabet = string.ascii_lowercase + string.digits
        return "".join(secrets.choice(alphabet) for _ in range(14))

    def _openvpn_info(
        self, username: str, row: dict[str, Any] | None = None, *, fallback_expire: datetime | None = None,
        fallback_limit: int | None = None,
    ) -> VpnUserInfo:
        """Build a VpnUserInfo from an OpenVPN status row (or defaults when the row is missing)."""
        used = 0
        limit_bytes: int | None = None
        expire_at: datetime | None = fallback_expire
        enabled = True
        sub_url: str | None = None
        if row is not None:
            used = int(row.get("total_used") or 0)
            total_gb = int(row.get("total_gb") or 0)
            limit_bytes = total_gb * (1024 ** 3) if total_gb else None
            ms = int(row.get("expiry_time") or 0)
            if ms:
                expire_at = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
            enabled = bool(row.get("enable", True))
            exceeded = bool(row.get("is_traffic_exceeded"))
            expired = bool(row.get("is_expired"))
            sub_url = format_openvpn_sub_url(
                str(row.get("sub_url") or "").strip() or None,
                sub_id=str(row.get("sub_id") or "").strip() or None,
            )
            if not enabled:
                status = "disabled"
            elif exceeded:
                status = "limited"
            elif expired:
                status = "expired"
            else:
                status = "active"
        else:
            status = "active"
            limit_bytes = fallback_limit
        return VpnUserInfo(
            username=username,
            status=status,
            used_bytes=used,
            data_limit_bytes=limit_bytes,
            expire_at=expire_at,
            sub_url=sub_url,
            links=[],
            panel_ref=f"{OVPN_PANEL_REF_PREFIX}{username}",
        )

    # ----- OpenVPN unified inbound scope (Nova v3.0+) --------------------------

    async def _openvpn_inbound_ids(self) -> list[int]:
        """IDs of enabled ``inbound``-scope OpenVPN inbounds on Nova v3.0+ (empty on legacy panels)."""
        obj = await self._obj(
            "GET", "/panel/api/openvpn/inbounds?scope=inbound",
            "list openvpn inbounds", missing_ok=True,
        )
        if isinstance(obj, dict):
            rows = obj.get("inbounds") or obj.get("items") or obj.get("list") or []
        elif isinstance(obj, list):
            rows = obj
        else:
            return []
        ids: list[int] = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            scope = str(row.get("scope") or "").strip().lower()
            if scope == "module":
                continue
            if not row.get("enable", False):
                continue
            ib_id = row.get("id")
            if isinstance(ib_id, bool) or ib_id is None:
                continue
            try:
                ids.append(int(ib_id))
            except (TypeError, ValueError):
                continue
        return ids

    async def _resolve_inbound_openvpn_sub_url(self, sub_id: str | None, raw_sub_url: str | None = None) -> str | None:
        if self.panel.sub_url and self.panel.sub_url.strip() and sub_id:
            return await self._sub_url(sub_id)
        raw = (raw_sub_url or "").strip()
        if raw.startswith(("http://", "https://")):
            return raw
        if raw.startswith("/"):
            return f"{self.panel.base_url.rstrip('/')}{raw}"
        if sub_id:
            return await self._sub_url(sub_id)
        return None

    async def _clients_get_raw(self, username: str) -> dict[str, Any] | None:
        try:
            payload = await self._obj(
                "GET", f"/panel/api/clients/get/{path_quote(username)}",
                "get openvpn client", missing_ok=True,
            )
        except XuiFailure as exc:
            if _is_not_found(exc):
                return None
            raise
        if isinstance(payload, dict) and isinstance(payload.get("client"), dict):
            return payload
        return None

    async def _unified_openvpn_get(self, username: str) -> VpnUserInfo | None:
        payload = await self._clients_get_raw(username)
        if payload is None:
            return None
        record = payload["client"]
        used = max(0, to_int(payload.get("usedTraffic"), 0))
        total = to_int(record.get("totalGB"))
        expiry = to_int(record.get("expiryTime"))
        enable = bool(record.get("enable", True))
        sub_id = str(record.get("subId") or "").strip() or None
        raw_sub_url = str(payload.get("subUrl") or "").strip() or None
        sub_url = await self._resolve_inbound_openvpn_sub_url(sub_id, raw_sub_url)
        return VpnUserInfo(
            username=username,
            status=_client_status(enable, used, total, expiry),
            used_bytes=used,
            data_limit_bytes=limit_or_none(total),
            expire_at=from_ms(expiry),
            sub_url=sub_url,
            links=[],
            panel_ref=f"{OVPN_INBOUND_PANEL_REF_PREFIX}{username}",
        )

    @staticmethod
    def _is_user_exists_error(exc: Exception) -> bool:
        msg = str(exc).lower()
        return any(tok in msg for tok in ("already", "exists", "duplicate", "in use"))

    @staticmethod
    def _is_endpoint_unavailable(exc: PanelError) -> bool:
        msg = str(exc).lower()
        return any(tok in msg for tok in ("http 404", "http 403", "forbidden", "at least one inbound"))

    async def _unified_openvpn_create(
        self, spec: VpnUserSpec, *, password: str, inbound_ids: list[int],
    ) -> VpnUserInfo | None:
        """Create an ``inbound``-scope OpenVPN user on Nova v3.0+ (so ``/sub/<subId>`` works).

        Returns ``None`` if neither ``unified-clients/add`` nor ``clients/add`` accepts OpenVPN-only
        creation (e.g. pre-v3 Nova panel), letting the caller fall back to ``/openvpn/client/add``."""
        expiry_ms = self._expiry_ms(spec.expire_at)
        limit_ip = int(spec.user_limit or 0)
        obj: Any = None
        unified_body = {
            "name": spec.username,
            "password": password,
            "totalGB": self._total_gb(spec.data_limit_bytes),
            "expiryTime": expiry_ms,
            "limitIp": limit_ip,
            "openvpnInboundIds": inbound_ids,
        }
        try:
            obj = await self._obj(
                "POST", "/panel/api/unified-clients/add", "add unified openvpn client",
                json_body=unified_body, timeout_s=OPENVPN_CREATE_TIMEOUT,
            )
        except PanelError as exc:
            if self._is_user_exists_error(exc):
                raise UserExists(spec.username) from exc
            if not self._is_endpoint_unavailable(exc):
                raise
            # Non-owner RBAC tokens get 403 on unified-clients/add; try /clients/add with empty Xray inbounds.
            clients_body = {
                "client": {
                    "email": spec.username,
                    "enable": True,
                    "totalGB": int(spec.data_limit_bytes or 0),
                    "expiryTime": expiry_ms,
                    "limitIp": limit_ip,
                },
                "inboundIds": [],
                "vpnInboundIds": {"openvpn": inbound_ids},
                "vpnPassword": password,
                "vpnCredentials": {"openvpn": {"username": spec.username, "password": password}},
            }
            try:
                obj = await self._obj(
                    "POST", "/panel/api/clients/add", "add openvpn client",
                    json_body=clients_body, timeout_s=OPENVPN_CREATE_TIMEOUT,
                )
            except PanelError as exc2:
                if self._is_user_exists_error(exc2):
                    raise UserExists(spec.username) from exc2
                if self._is_endpoint_unavailable(exc2):
                    return None
                raise

        info = await self._unified_openvpn_get(spec.username)
        if info is None:
            data = obj if isinstance(obj, dict) else {}
            sub_id = str(data.get("subId") or "").strip() or None
            raw_sub_url = str(data.get("subUrl") or "").strip() or None
            info = VpnUserInfo(
                username=spec.username,
                status="active",
                used_bytes=0,
                data_limit_bytes=spec.data_limit_bytes or None,
                expire_at=spec.expire_at,
                sub_url=await self._resolve_inbound_openvpn_sub_url(sub_id, raw_sub_url),
                links=[],
                panel_ref=f"{OVPN_INBOUND_PANEL_REF_PREFIX}{spec.username}",
            )
        elif not info.sub_url and isinstance(obj, dict):
            sub_id = str(obj.get("subId") or "").strip() or None
            raw_sub_url = str(obj.get("subUrl") or "").strip() or None
            info.sub_url = await self._resolve_inbound_openvpn_sub_url(sub_id, raw_sub_url)
        return await self._attach_openvpn_file(info, password=password)

    async def _unified_openvpn_update(
        self, username: str, *, data_limit_bytes: int | None, expire_at: datetime | None,
        enable: bool | None = None,
    ) -> bool:
        """Update an inbound-scope OpenVPN user via ``/clients/update``. Returns False if missing."""
        payload = await self._clients_get_raw(username)
        if payload is None:
            return False
        record = payload["client"]
        is_module_only = bool(payload.get("moduleOnly"))
        client = {key: record[key] for key in MODERN_CLIENT_FIELDS if key in record and record[key] is not None}
        if record.get("uuid"):
            client["id"] = record["uuid"]
        client["email"] = username
        if data_limit_bytes is not None:
            client["totalGB"] = int(data_limit_bytes)
        if expire_at is not None:
            client["expiryTime"] = self._expiry_ms(expire_at)
        if enable is not None:
            client["enable"] = bool(enable)
        await self._obj(
            "POST", f"/panel/api/clients/update/{path_quote(username)}", "update client",
            json_body=client, timeout_s=OPENVPN_CREATE_TIMEOUT,
        )
        if not is_module_only and (data_limit_bytes is not None or expire_at is not None):
            # Record-backed clients only sync `enable` from /clients/update; push quota/expiry to OpenVPNUser too.
            with contextlib.suppress(PanelError):
                await self._openvpn_update(
                    username, data_limit_bytes=data_limit_bytes, expire_at=expire_at, enable=enable,
                )
        return True

    # ----- public panel-client API (routes by delivery mode) ----------------------

    async def _wireguard_inbound_ids(self) -> list[int]:
        """IDs of every xray inbound whose protocol is ``wireguard``. Used to route a WG-mode sale
        to the right inbound even when the admin left the panel's `inbound_ids` pointing at V2Ray
        inbounds (which would otherwise hand the buyer a VLESS sub, not a WireGuard one)."""
        inbounds = await self._inbounds()
        wg_ids: list[int] = []
        for ib in inbounds:
            protocol = str(ib.get("protocol") or "").strip().lower()
            if protocol == "wireguard":
                try:
                    wg_ids.append(int(ib["id"]))
                except (TypeError, ValueError, KeyError):
                    continue
        return wg_ids

    async def create_user(self, spec: VpnUserSpec) -> VpnUserInfo:
        mode = self._delivery(spec)
        if mode == NOVA_DELIVERY_OPENVPN:
            # Pure OpenVPN order: prefer Nova v3.0+ inbound-scope provisioning so `/sub/<subId>`
            # and `/sub/<subId>/openvpn.ovpn` both resolve cleanly; fall back to legacy module
            # `/panel/api/openvpn/client/add` only when no enabled inbound-scope inbound exists.
            password = self._password_for(spec)
            inbound_ids = await self._openvpn_inbound_ids()
            if inbound_ids:
                unified_info = await self._unified_openvpn_create(
                    spec, password=password, inbound_ids=inbound_ids,
                )
                if unified_info is not None:
                    return unified_info
            try:
                await self._openvpn_add(spec, password=password)
            except PanelError as exc:
                if self._is_user_exists_error(exc):
                    raise UserExists(spec.username) from exc
                raise
            row = await self._openvpn_find(spec.username)
            info = self._openvpn_info(spec.username, row, fallback_expire=spec.expire_at, fallback_limit=spec.data_limit_bytes)
            return await self._attach_openvpn_file(info, password=password)

        if mode == NOVA_DELIVERY_WIREGUARD:
            # Nova's WireGuard support lives on xray inbounds with protocol "wireguard".
            # The panel-wide `inbound_ids` normally points at V2Ray inbounds (what the admin
            # picked in the inbound picker), so a WG-mode order routed through the default
            # xray path hands the buyer a VLESS sub, not a WireGuard one.
            # We fetch the live inbound list and temporarily narrow `inbound_ids` to only the
            # WG inbounds for the duration of the create, then restore it.
            wg_ids = await self._wireguard_inbound_ids()
            if not wg_ids:
                raise PanelError(
                    "Nova panel has no WireGuard inbound: add an inbound with protocol=wireguard "
                    "on the panel, then re-try (or pick the V2Ray / OpenVPN mode for this plan).",
                )
            original_ids = self.options.get("inbound_ids")
            self.options["inbound_ids"] = wg_ids
            try:
                info = await super().create_user(spec)
            finally:
                if original_ids is None:
                    self.options.pop("inbound_ids", None)
                else:
                    self.options["inbound_ids"] = original_ids
            # Mark the account so the delivery handler picks the WG template, then try to rebuild
            # a .conf from the subscription (the sub returns one wireguard:// URI per line, base64
            # or raw). A missing conf leaves the delivery still showing the sub link.
            info.panel_ref = f"{WG_PANEL_REF_PREFIX}{info.panel_ref or ''}"
            with contextlib.suppress(Exception):
                conf = await self._try_fetch_wireguard_conf(info.sub_url) if info.sub_url else None
                if conf:
                    info.links = [*info.links, pack_wireguard_file(info.username, conf)]
            return info

        # xray mode: the parent XuiClient flow, unchanged.
        info = await super().create_user(spec)
        if self._panel_openvpn_mirror():
            # Legacy "give every xray user an OpenVPN too" mode. Keep it best-effort so a broken
            # mirror never fails the main (xray) sale.
            password = self._password_for(spec)
            try:
                await self._openvpn_add(spec, password=password)
            except PanelError as exc:
                logger.warning(
                    "Nova: xray user %s created but OpenVPN mirror failed: %s", spec.username, exc,
                )
                return info
            info = await self._attach_openvpn_file(info, password=password)
        return info

    async def get_user(self, username: str, panel_ref: str | None = None) -> VpnUserInfo:
        if self._delivery(None, panel_ref) == NOVA_DELIVERY_OPENVPN:
            if _is_inbound_openvpn_ref(panel_ref):
                info = await self._unified_openvpn_get(username)
                if info is not None:
                    return await self._attach_openvpn_file(info)
                row = await self._openvpn_find(username)
                if row is None:
                    raise UserNotFound(username)
                return await self._attach_openvpn_file(self._openvpn_info(username, row))
            row = await self._openvpn_find(username)
            if row is not None:
                return await self._attach_openvpn_file(self._openvpn_info(username, row))
            info = await self._unified_openvpn_get(username)
            if info is not None:
                return await self._attach_openvpn_file(info)
            raise UserNotFound(username)
        try:
            info = await super().get_user(username, panel_ref)
        except UserNotFound:
            row = await self._openvpn_find(username)
            if row is not None:
                return await self._attach_openvpn_file(self._openvpn_info(username, row))
            ovpn_info = await self._unified_openvpn_get(username)
            if ovpn_info is not None:
                return await self._attach_openvpn_file(ovpn_info)
            from app.services.panels.xui import _settings

            target = username.strip().lower()
            with contextlib.suppress(PanelError):
                for inbound in await self._inbounds():
                    if str(inbound.get("protocol") or "").lower() != "wireguard":
                        continue
                    peers = _settings(inbound).get("peers") or []
                    for idx, peer in enumerate(peers):
                        if not isinstance(peer, dict):
                            continue
                        name = str(peer.get("email") or peer.get("remark") or peer.get("name") or f"wg_{inbound.get('id')}_{idx + 1}").strip()
                        if name.lower() == target:
                            return VpnUserInfo(
                                username=name,
                                status="active",
                                used_bytes=0,
                                data_limit_bytes=None,
                                expire_at=None,
                                sub_url=None,
                                panel_ref=f"{WG_PANEL_REF_PREFIX}{inbound.get('id')}:{idx}",
                            )
            raise
        if (panel_ref or "").startswith(WG_PANEL_REF_PREFIX):
            # Keep the `wg:` marker on the ref so the mode stays detected after sync overwrites it,
            # and re-attach the .conf so a refresh keeps (or recovers) the WireGuard file.
            if not (info.panel_ref or "").startswith(WG_PANEL_REF_PREFIX):
                info.panel_ref = f"{WG_PANEL_REF_PREFIX}{info.panel_ref or ''}"
            with contextlib.suppress(Exception):
                info = await self._attach_wireguard_file(info)
        if self._panel_openvpn_mirror():
            info = await self._attach_openvpn_file(info)
        return info

    async def list_users(
        self, *, offset: int = 0, limit: int = 15, search: str = ""
    ) -> tuple[list[VpnUserInfo], int]:
        from app.services.panels.xui import _settings

        q = search.strip().lower()
        xray_items, _ = await super().list_users(offset=0, limit=10_000, search=search)
        seen: dict[str, VpnUserInfo] = {u.username.lower(): u for u in xray_items}

        # WireGuard peers (stored under inbound settings.peers rather than settings.clients)
        with contextlib.suppress(PanelError):
            for inbound in await self._inbounds():
                if str(inbound.get("protocol") or "").lower() != "wireguard":
                    continue
                peers = _settings(inbound).get("peers") or []
                for idx, peer in enumerate(peers):
                    if not isinstance(peer, dict):
                        continue
                    name = str(peer.get("email") or peer.get("remark") or peer.get("name") or f"wg_{inbound.get('id')}_{idx + 1}").strip()
                    if not name or (q and q not in name.lower()) or name.lower() in seen:
                        continue
                    seen[name.lower()] = VpnUserInfo(
                        username=name,
                        status="active",
                        used_bytes=0,
                        data_limit_bytes=None,
                        expire_at=None,
                        sub_url=None,
                        panel_ref=f"{WG_PANEL_REF_PREFIX}{inbound.get('id')}:{idx}",
                    )

        # OpenVPN module clients
        with contextlib.suppress(PanelError):
            ovpn = await self._openvpn_status()
            if isinstance(ovpn, dict):
                for row in ovpn.get("clients") or []:
                    if not isinstance(row, dict):
                        continue
                    name = str(row.get("name") or "").strip()
                    if not name or (q and q not in name.lower()) or name.lower() in seen:
                        continue
                    seen[name.lower()] = self._openvpn_info(name, row)

        items = sorted(seen.values(), key=lambda u: u.username.lower())
        total = len(items)
        return items[max(0, offset) : max(0, offset) + max(1, limit)], total

    async def renew_user(
        self, username: str, *, data_limit_bytes: int | None, expire_at: datetime | None,
        reset_usage: bool, panel_ref: str | None = None,
    ) -> VpnUserInfo:
        if self._delivery(None, panel_ref) == NOVA_DELIVERY_OPENVPN:
            if _is_inbound_openvpn_ref(panel_ref):
                updated = await self._unified_openvpn_update(
                    username, data_limit_bytes=data_limit_bytes, expire_at=expire_at, enable=True,
                )
                if not updated:
                    await self._openvpn_update(
                        username, data_limit_bytes=data_limit_bytes, expire_at=expire_at, enable=True,
                    )
                if reset_usage:
                    try:
                        await self._obj(
                            "POST", f"/panel/api/clients/resetTraffic/{path_quote(username)}",
                            "reset client traffic",
                        )
                    except PanelError:
                        await self._openvpn_reset(username)
                info = await self._unified_openvpn_get(username)
                if info is not None:
                    return await self._attach_openvpn_file(info)
            else:
                await self._openvpn_update(
                    username, data_limit_bytes=data_limit_bytes, expire_at=expire_at, enable=True,
                )
                if reset_usage:
                    await self._openvpn_reset(username)
                row = await self._openvpn_find(username)
                if row is not None:
                    info = self._openvpn_info(
                        username, row, fallback_expire=expire_at, fallback_limit=data_limit_bytes,
                    )
                    return await self._attach_openvpn_file(info)
                unified = await self._unified_openvpn_get(username)
                if unified is not None:
                    return await self._attach_openvpn_file(unified)
            info = self._openvpn_info(
                username, None, fallback_expire=expire_at, fallback_limit=data_limit_bytes,
            )
            if _is_inbound_openvpn_ref(panel_ref):
                info.panel_ref = f"{OVPN_INBOUND_PANEL_REF_PREFIX}{username}"
            return await self._attach_openvpn_file(info)
        info = await super().renew_user(
            username, data_limit_bytes=data_limit_bytes, expire_at=expire_at,
            reset_usage=reset_usage, panel_ref=panel_ref,
        )
        if self._panel_openvpn_mirror():
            # Propagate the renewal to the OpenVPN mirror too (best-effort).
            with contextlib.suppress(PanelError):
                await self._openvpn_update(
                    username, data_limit_bytes=data_limit_bytes, expire_at=expire_at, enable=True,
                )
                if reset_usage:
                    await self._openvpn_reset(username)
            info = await self._attach_openvpn_file(info)
        return info

    async def delete_user(self, username: str, panel_ref: str | None = None) -> None:
        if self._delivery(None, panel_ref) == NOVA_DELIVERY_OPENVPN:
            if _is_inbound_openvpn_ref(panel_ref):
                with contextlib.suppress(PanelError, UserNotFound):
                    await self._obj(
                        "POST", f"/panel/api/clients/del/{path_quote(username)}",
                        "delete client", missing_ok=True,
                    )
            await self._openvpn_del(username)
            return
        try:
            await super().delete_user(username, panel_ref)
        finally:
            if self._panel_openvpn_mirror():
                await self._openvpn_del(username)

    async def set_user_enabled(self, username: str, enabled: bool, *, panel_ref: str | None = None) -> None:
        if self._delivery(None, panel_ref) == NOVA_DELIVERY_OPENVPN:
            if _is_inbound_openvpn_ref(panel_ref):
                updated = await self._unified_openvpn_update(
                    username, data_limit_bytes=None, expire_at=None, enable=bool(enabled),
                )
                if updated:
                    return
            await self._openvpn_update(username, data_limit_bytes=None, expire_at=None, enable=bool(enabled))
            return
        await super().set_user_enabled(username, enabled, panel_ref=panel_ref)
        if self._panel_openvpn_mirror():
            with contextlib.suppress(PanelError):
                await self._openvpn_update(username, data_limit_bytes=None, expire_at=None, enable=bool(enabled))

    # ----- RBAC admin / reseller accounts (/panel/api/admins/*) -----------------

    async def _reseller_role_id(self) -> int:
        """Pick a non-owner role (prefer 'operator', then 'administrator', then first non-owner)."""
        roles = await self._obj("GET", "/panel/api/admin-roles/list", "list admin roles", missing_ok=True)
        if isinstance(roles, dict):
            roles = roles.get("roles") or roles.get("items") or roles.get("list") or []
        items = roles if isinstance(roles, list) else []
        for preferred in ("operator", "administrator"):
            for r in items:
                if isinstance(r, dict) and not (r.get("ownerRole") or r.get("owner_role")) and str(r.get("slug") or "").lower() == preferred:
                    return int(r["id"])
        for r in items:
            if isinstance(r, dict) and not (r.get("ownerRole") or r.get("owner_role")) and r.get("id"):
                return int(r["id"])
        raise PanelError("No non-owner admin role found on Nova panel")

    async def _find_admin_row(self, username: str) -> dict[str, Any] | None:
        admins = await self._obj("GET", "/panel/api/admins/list", "list admins", missing_ok=True)
        if not isinstance(admins, list):
            return None
        for row in admins:
            if isinstance(row, dict) and str(row.get("username") or "") == username:
                return row
        return None

    async def create_admin(
        self,
        username: str,
        password: str,
        *,
        data_limit_bytes: int | None = None,
        users_limit: int | None = None,
        expire_at: datetime | None = None,
    ) -> AdminAccount:
        role_id = await self._reseller_role_id()
        payload = {
            "username": username,
            "password": password,
            "roleId": role_id,
            "status": "active",
            "dataLimit": int(data_limit_bytes or 0),
        }
        try:
            await self._obj("POST", "/panel/api/admins/add", "create admin", json_body=payload)
        except PanelError as exc:
            msg = str(exc).lower()
            logger.warning("Nova create_admin error for %s: %s", username, exc)
            if "username already exists" in msg:
                raise UserExists(username) from exc
            raise
        return AdminAccount(
            username=username,
            password=password,
            login_url=self.panel.base_url,
            data_limit_bytes=data_limit_bytes,
            users_limit=users_limit,
        )

    async def delete_admin(self, username: str) -> None:
        row = await self._find_admin_row(username)
        if row is None or not row.get("id"):
            return
        with contextlib.suppress(PanelError, UserNotFound):
            await self._obj("POST", f"/panel/api/admins/del/{int(row['id'])}", "delete admin", missing_ok=True)

    async def admin_usage(self, username: str) -> AdminUsage:
        row = await self._find_admin_row(username)
        if row is None:
            raise UserNotFound(username)
        limit = int(row.get("dataLimit") or 0)
        return AdminUsage(
            used_bytes=int(row.get("usedBytes") or 0),
            data_limit_bytes=limit or None,
            users_total=int(row.get("totalUsers") or 0),
            disabled=str(row.get("status") or "active") != "active",
        )


__all__ = [
    "NOVA_DELIVERY_OPENVPN", "NOVA_DELIVERY_WIREGUARD", "NOVA_DELIVERY_XRAY",
    "NovaClient", "OPENVPN_FILE_PREFIX", "OVPN_INBOUND_PANEL_REF_PREFIX", "OVPN_PANEL_REF_PREFIX",
    "format_openvpn_sub_url", "pack_openvpn_file", "unpack_openvpn_file",
]
