"""3x-ui (MHSanaei) panel client - also forks that keep the 3x-ui API (HMPanel has its own client: hmpanel.py).

Two API generations are supported and detected automatically (cached per panel):

* **classic** (3x-ui v2.x - v3.0.x and forks): clients live inside each inbound's settings.
  `POST {base}/panel/api/inbounds/addClient` `{"id": inbound, "settings": "{\"clients\": [...]}"}`,
  `POST .../updateClient/{clientId}`, `POST .../{inbound}/delClient/{clientId}`,
  `POST .../{inbound}/resetClientTraffic/{email}`, `GET .../inbounds/list` (settings + clientStats).
  `clientId` is the uuid (vmess/vless), password (trojan) or email (shadowsocks). Emails are unique
  panel-wide, so a user on several inbounds gets `username`, `username-2`, `username-3`… sharing one
  `subId`; usage is the sum of those clients and each of them carries the full traffic limit.
* **clients API** (3x-ui v3.1+): one client record attached to many inbounds with one shared quota.
  `POST /panel/api/clients/add` `{"client": {...}, "inboundIds": [...]}`, `GET /clients/get/{email}`,
  `POST /clients/update/{email}`, `POST /clients/resetTraffic/{email}`, `POST /clients/del/{email}`.

Auth: `POST {base}/login` (form) -> session cookie, managed per panel without the shared cookie jar. v3
panels need a CSRF token (`GET {base}/csrf-token`, sent as `X-CSRF-Token`); a v3 API token in
`api_token` is sent as `Authorization: Bearer` instead. Unauthenticated calls answer 401 or 404 (v2.8),
so a 401/403/404/redirect on a reused session triggers one re-login and retry.
Every response is `{"success": bool, "msg": str, "obj": ...}`; limits are `totalGB` in bytes and
`expiryTime` in milliseconds (0 = never, negative = starts on first use -> `on_hold`).

Panel options: `inbound_ids: list[int]` (required), `verify_ssl` (default true), `flow` (VLESS flow for new
clients; classic API default: the flow most existing clients of that inbound use).
`panel_ref` = the shared `subId`. Subscription link = `{base}/{subId}`; base = `panel.sub_url`, or (when empty)
the panel's own subscription settings: `/panel/api/setting/all` (3x-ui v3) or `/panel/setting/all` (older),
built like 3x-ui's `BuildSubURIBase` + `subPath`; `defaultSettings` `subURI` as the last resort.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import re
import secrets
import time
import uuid
from collections import Counter
from datetime import datetime, timezone
from typing import Any

from app.db.enums import PanelType
from app.services.panels._common import (
    strip_client_sub_id,
    AuthState,
    HttpPanelClient,
    Response,
    auth_deadline,
    auth_lock,
    cached_auth,
    drop_auth,
    from_ms,
    int_list,
    limit_or_none,
    logger,
    panel_facts,
    path_quote,
    random_sub_id,
    store_auth,
    to_int,
    to_ms,
)
from app.services.panels.base import (
    InboundInfo,
    PanelError,
    PanelStatus,
    UserExists,
    UserNotFound,
    VpnUserInfo,
    VpnUserSpec,
    register,
)

NON_CLIENT_PROTOCOLS = {"http", "mixed", "socks", "dokodemo-door", "tunnel", "tun", "wireguard", "amneziawg"}
_SS_KEY_BYTES = {"2022-blake3-aes-128-gcm": 16, "2022-blake3-aes-256-gcm": 32, "2022-blake3-chacha20-poly1305": 32}
MODERN_CLIENT_FIELDS = (
    "email", "subId", "password", "auth", "flow", "security", "limitIp", "limitHwid", "totalGB", "expiryTime",
    "enable", "tgId", "group", "comment", "reset", "resetDay", "resetWeekday", "resetMax", "trafficReset",
    "trafficResetDay", "secret", "adTag",
)  # fields of a v3 client record that its update endpoint accepts back unchanged


SUB_BASE_TTL = 600.0
# 3x-ui v3 serves the settings under the API (`/panel/api/setting/*`); older versions under `/panel/setting/*`.
SETTING_PATHS = ("/panel/api/setting", "/panel/setting")
DEFAULT_SUB_PORT = 2096  # 3x-ui's default subscription port

_DOMAIN_RE = re.compile(r"^(?=.{4,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$", re.IGNORECASE)


def _is_ip(host: str) -> bool:
    import ipaddress

    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


def _cert_domain(*paths: Any) -> str:
    """The domain a certificate path is named after, e.g. /root/cert/sub.example.com/fullchain.pem or
    /etc/letsencrypt/live/example.com/fullchain.pem -> the domain ('' when there is none)."""
    for path in paths:
        for part in reversed(str(path or "").replace("\\", "/").split("/")):
            name = part.strip()
            for suffix in (".crt", ".pem", ".cer", ".key"):
                if name.lower().endswith(suffix):
                    name = name[: -len(suffix)]
            if name.startswith("*."):
                name = name[2:]
            if _DOMAIN_RE.match(name) and not name.lower().startswith(("fullchain", "privkey", "cert.", "chain")):
                return name.lower()
    return ""


def sub_base_from_settings(settings: dict[str, Any], panel_url: str) -> str:
    """Subscription base like 3x-ui's `BuildSubURIBase(host) + subPath` (a configured `subURI` wins).

    When the panel was added by IP but the subscription uses TLS, a link on the IP would fail the certificate
    check, so the subscription/web domain (or the domain the certificate is issued for) is used instead."""
    from urllib.parse import urlsplit

    configured = str(settings.get("subURI") or "").strip()
    if configured:
        return strip_client_sub_id(configured)
    tls = bool(str(settings.get("subCertFile") or "").strip() and str(settings.get("subKeyFile") or "").strip())
    host = str(settings.get("subDomain") or "").strip() or (urlsplit(panel_url).hostname or "")
    if tls and (not host or _is_ip(host)):
        host = (
            str(settings.get("webDomain") or "").strip()
            or _cert_domain(settings.get("subCertFile"), settings.get("subKeyFile"))
            or _cert_domain(settings.get("webCertFile"), settings.get("webKeyFile"))
            or host
        )
    if not host:
        return ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"  # IPv6
    scheme = "https" if tls else "http"
    port = to_int(settings.get("subPort")) or DEFAULT_SUB_PORT
    path = str(settings.get("subPath") or "/sub/").strip() or "/sub/"
    if not path.startswith("/"):
        path = "/" + path
    if (port == 443 and tls) or (port == 80 and not tls):
        return f"{scheme}://{host}{path}"
    return f"{scheme}://{host}:{port}{path}"

class XuiFailure(PanelError):
    """The panel answered `success: false`; `msg` is its message."""

    def __init__(self, action: str, msg: str) -> None:
        super().__init__(f"{action}: {msg or 'the panel reported a failure'}")
        self.msg = msg or ""


def _is_not_found(exc: XuiFailure) -> bool:
    return "not found" in exc.msg.lower() or "record not found" in exc.msg.lower()


def _client_status(enable: bool, used: int, total: int, expiry_ms: int) -> str:
    if expiry_ms > 0 and expiry_ms <= time.time() * 1000:
        return "expired"
    if total > 0 and used >= total:
        return "limited"
    if not enable:
        return "disabled"
    if expiry_ms < 0:
        return "on_hold"
    return "active"


def _settings(inbound: dict[str, Any]) -> dict[str, Any]:
    raw = inbound.get("settings")
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _clients(inbound: dict[str, Any]) -> list[dict[str, Any]]:
    clients = _settings(inbound).get("clients")
    return [c for c in clients if isinstance(c, dict)] if isinstance(clients, list) else []


def _client_key(protocol: str, client: dict[str, Any]) -> str:
    """The id 3x-ui's classic update/delete endpoints address a client by."""
    if protocol == "trojan":
        return str(client.get("password") or "")
    if protocol == "shadowsocks":
        return str(client.get("email") or "")
    return str(client.get("id") or "")


def _ss_password(method: str) -> str:
    size = _SS_KEY_BYTES.get(method)
    return base64.b64encode(secrets.token_bytes(size)).decode() if size else uuid.uuid4().hex


@register(PanelType.XUI.value)
class XuiClient(HttpPanelClient):
    # ======================================================================== transport / auth

    async def _login(self) -> AuthState:
        username, password = self.panel.username or "", self.password
        if not username or not password:
            raise PanelError("panel username/password are not set")
        cookies: dict[str, str] = {}
        csrf: str | None = None
        probe = await self._raw("GET", "/csrf-token", headers=self._base_headers(), allow_redirects=False, isolated=True)
        data = probe.json_or_none() if probe.ok else None
        if isinstance(data, dict) and data.get("success") and isinstance(data.get("obj"), str):
            csrf = data["obj"]  # 3x-ui v3: the login form itself is CSRF protected
            cookies.update(probe.cookies)
        headers = self._base_headers(cookies, csrf)
        resp = await self._raw(
            "POST", "/login", form={"username": username, "password": password}, headers=headers,
            allow_redirects=False, isolated=True,
        )
        if resp.status == 404:
            raise PanelError("login page not found (HTTP 404) - check the panel URL and its web base path")
        if not resp.ok:
            raise resp.error("login")
        result = resp.json()
        if not isinstance(result, dict) or not result.get("success"):
            msg = str(result.get("msg") or "") if isinstance(result, dict) else ""
            raise PanelError(f"login failed: {msg or 'wrong username or password'} (2FA must be off for the bot)")
        cookies.update(resp.cookies)
        if not cookies:
            raise PanelError("login succeeded but the panel set no session cookie")
        logger.info("Logged in to panel #%s (3x-ui)", self.panel.id)
        return AuthState(cookies=cookies, csrf=csrf, expires_at=auth_deadline())

    async def _auth(self, *, refresh: bool = False, stale: AuthState | None = None) -> tuple[AuthState, bool]:
        if not refresh:
            state = cached_auth(self.key)
            if state is not None:
                return state, False
        async with auth_lock(self.key):
            state = cached_auth(self.key)
            if state is not None and state is not stale:
                return state, False
            if self.api_token and not panel_facts(self.key).get("api_token_rejected"):
                state = AuthState(token=self.api_token, via_api_token=True, expires_at=auth_deadline(None, 12 * 3600))
            else:
                state = await self._login()
            store_auth(self.key, state)
            return state, True

    @staticmethod
    def _base_headers(cookies: dict[str, str] | None = None, csrf: str | None = None) -> dict[str, str]:
        headers = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}
        if cookies:
            headers["Cookie"] = "; ".join(f"{name}={value}" for name, value in cookies.items())
        if csrf:
            headers["X-CSRF-Token"] = csrf
        return headers

    def _headers(self, auth: AuthState) -> dict[str, str]:
        if auth.via_api_token:
            return {**self._base_headers(), "Authorization": f"Bearer {auth.token}"}
        return self._base_headers(auth.cookies, auth.csrf)

    @staticmethod
    def _auth_failed(resp: Response) -> bool:
        return resp.status in (401, 403, 404) or 300 <= resp.status < 400 or (resp.ok and resp.is_html)

    async def _call(self, method: str, path: str, *, json_body: Any = None, timeout_s: float | None = None) -> Response:
        """Authenticated call; a reused session that looks logged out is renewed once and the call retried.

        `timeout_s` overrides the per-call total timeout (default 20s). Nova's OpenVPN plugin can
        take ~30-60s on first `client/add` while easy-rsa generates the certificate, so callers that
        drive it pass a longer deadline through this knob."""
        auth, fresh = await self._auth()
        resp = await self._raw(method, path, headers=self._headers(auth), json_body=json_body,
                               allow_redirects=False, isolated=True, timeout_s=timeout_s)
        retry = self._auth_failed(resp) and not fresh
        if auth.via_api_token and resp.status in (401, 403):
            if not (self.panel.username and self.password):
                if resp.status == 401:
                    raise PanelError("the panel rejected the API token (HTTP 401)")
            else:
                logger.warning("Panel #%s rejected its API token (HTTP %s); falling back to password login", self.panel.id, resp.status)
                panel_facts(self.key)["api_token_rejected"] = True
                retry = True
        if retry:
            drop_auth(self.key, auth)
            auth, _ = await self._auth(refresh=True, stale=auth)
            resp = await self._raw(method, path, headers=self._headers(auth), json_body=json_body,
                                   allow_redirects=False, isolated=True, timeout_s=timeout_s)
        if resp.cookies and not auth.via_api_token:
            auth.cookies.update(resp.cookies)  # the panel may roll the session cookie
        if resp.status == 401 or 300 <= resp.status < 400:
            drop_auth(self.key, auth)
            raise PanelError(f"{method} {path}: not logged in (HTTP {resp.status}) - check username/password")
        return resp

    async def _obj(self, method: str, path: str, action: str, *, json_body: Any = None, missing_ok: bool = False,
                   timeout_s: float | None = None) -> Any:
        """`obj` of a successful `{"success": true, ...}` answer; XuiFailure on `success: false`."""
        resp = await self._call(method, path, json_body=json_body, timeout_s=timeout_s)
        if resp.status == 404:
            if missing_ok:
                return None
            raise PanelError(f"{action}: API endpoint not found (HTTP 404) - check the panel URL / web base path")
        if resp.status == 403:
            raise PanelError(f"{action}: forbidden (HTTP 403) - {resp.detail() or 'session/CSRF rejected'}")
        if not resp.ok:
            raise resp.error(action)
        data = resp.json()
        if not isinstance(data, dict) or "success" not in data:
            raise PanelError(f"{action}: unexpected response from the panel")
        if not data.get("success"):
            raise XuiFailure(action, str(data.get("msg") or ""))
        return data.get("obj")

    async def _modern(self) -> bool:
        """True when the panel has the v3.1+ clients API (detected once per panel)."""
        facts = panel_facts(self.key)
        if "modern" not in facts:
            resp = await self._call("GET", f"/panel/api/clients/get/{path_quote('speedvipbot-probe-' + uuid.uuid4().hex[:8])}")
            facts["modern"] = resp.status == 200 and isinstance(resp.json_or_none(), dict)
            logger.info("Panel #%s speaks the %s 3x-ui API", self.panel.id, "v3 clients" if facts["modern"] else "classic")
        return bool(facts["modern"])

    # ======================================================================== shared helpers

    def _panel_label(self) -> str:
        """Family-aware label for error messages ('Nova Panel', 'HMPanel', '3x-ui panel', ...)."""
        return {"nova": "Nova Panel", "hmpanel": "HMPanel"}.get(self.panel.type, "3x-ui panel")

    def _inbound_ids(self) -> list[int]:
        ids = int_list(self.options.get("inbound_ids"))
        if not ids:
            raise PanelError(f"no inbounds selected for this {self._panel_label()} (options.inbound_ids)")
        return ids

    async def _inbounds(self) -> list[dict[str, Any]]:
        obj = await self._obj("GET", "/panel/api/inbounds/list", "list inbounds")
        if obj is None:
            return []
        if not isinstance(obj, list):
            raise PanelError("list inbounds: unexpected response from the panel")
        return [i for i in obj if isinstance(i, dict) and i.get("id") is not None]

    async def _sub_base(self) -> str | None:
        """Base of the subscription links: the panel's `sub_url`, otherwise read from the 3x-ui settings
        (`subURI`, or `subDomain`/`subPort`/`subPath`/TLS like 3x-ui's own Client Information page).
        Cached per panel for 10 minutes; None when subscriptions are disabled on the panel."""
        if self.panel.sub_url and self.panel.sub_url.strip():
            return strip_client_sub_id(self.panel.sub_url)
        facts = panel_facts(self.key)
        cached = facts.get("sub_base")
        if cached is not None and time.monotonic() - facts.get("sub_base_at", 0.0) < SUB_BASE_TTL:
            return cached or None
        base = ""
        try:
            base = await self._detect_sub_base()
        except Exception:  # never fail a delivery because of this; the configs are delivered anyway
            logger.warning("Panel #%s: could not read the subscription settings", self.panel.id, exc_info=True)
        facts["sub_base"], facts["sub_base_at"] = base, time.monotonic()
        return base or None

    async def _settings_obj(self, name: str) -> dict[str, Any] | None:
        """`/setting/{name}` of whichever settings API this panel version has (None when neither answers)."""
        for prefix in SETTING_PATHS:
            try:
                obj = await self._obj("POST", f"{prefix}/{name}", "read settings", missing_ok=True)
            except PanelError as exc:
                logger.debug("Panel #%s: %s/%s: %s", self.panel.id, prefix, name, exc)
                continue
            if isinstance(obj, dict) and "subEnable" in obj:
                return obj
        return None

    async def _detect_sub_base(self) -> str:
        settings = await self._settings_obj("all")
        if settings is not None:
            if not settings.get("subEnable"):
                return ""
            return sub_base_from_settings(settings, self.panel.base_url)
        defaults = await self._settings_obj("defaultSettings")
        if defaults is not None and defaults.get("subEnable") is not False:
            return str(defaults.get("subURI") or "").strip()
        return ""

    async def _sub_url(self, sub_id: str | None) -> str | None:
        if not sub_id:
            return None
        base = await self._sub_base()
        if not base:
            return None
        return f"{base.rstrip('/')}/{sub_id}"

    def _flow_option(self) -> str:
        return str(self.options.get("flow") or "").strip()

    # ======================================================================== contract

    async def test_connection(self) -> None:
        inbounds = await self._inbounds()
        wanted = int_list(self.options.get("inbound_ids"))
        missing = sorted(set(wanted) - {to_int(i["id"]) for i in inbounds})
        if missing:
            raise PanelError(f"inbound(s) {', '.join(map(str, missing))} not found on the panel")
        await self._modern()

    async def create_user(self, spec: VpnUserSpec) -> VpnUserInfo:
        if await self._modern():
            return await self._modern_create(spec)
        return await self._classic_create(spec)

    async def get_user(self, username: str, panel_ref: str | None = None) -> VpnUserInfo:
        if await self._modern():
            return await self._modern_get(username)
        return await self._classic_info(username, panel_ref, await self._classic_find(username, panel_ref))

    async def renew_user(
        self,
        username: str,
        *,
        data_limit_bytes: int | None,
        expire_at: datetime | None,
        reset_usage: bool = True,
        panel_ref: str | None = None,
    ) -> VpnUserInfo:
        if await self._modern():
            return await self._modern_renew(username, data_limit_bytes, expire_at, reset_usage)
        return await self._classic_renew(username, panel_ref, data_limit_bytes, expire_at, reset_usage)

    async def delete_user(self, username: str, panel_ref: str | None = None) -> None:
        if await self._modern():
            try:
                await self._obj("POST", f"/panel/api/clients/del/{path_quote(username)}", "delete client")
            except XuiFailure as exc:
                if not _is_not_found(exc):
                    raise
            return
        await self._classic_delete(username, panel_ref)

    async def set_user_enabled(self, username: str, enabled: bool, *, panel_ref: str | None = None) -> None:
        if await self._modern():
            record = (await self._modern_record(username)).get("client") or {}
            client = {key: record[key] for key in MODERN_CLIENT_FIELDS if key in record and record[key] is not None}
            if record.get("uuid"):
                client["id"] = record["uuid"]
            client.update(email=username, enable=bool(enabled))
            await self._obj("POST", f"/panel/api/clients/update/{path_quote(username)}", "update client", json_body=client)
            return
        matches = await self._classic_find(username, panel_ref)
        if not matches:
            raise UserNotFound(f"user {username!r} not found on the panel")
        for inbound, client, _ in matches:
            inbound_id = to_int(inbound["id"])
            key = _client_key(str(inbound.get("protocol") or "").lower(), client)
            updated = {**client, "enable": bool(enabled)}
            body = {"id": inbound_id, "settings": json.dumps({"clients": [updated]})}
            await self._obj("POST", f"/panel/api/inbounds/updateClient/{path_quote(key)}", "update client", json_body=body)

    async def list_inbounds(self, *, include_all: bool = False) -> list[InboundInfo]:
        result = []
        for inbound in await self._inbounds():
            protocol = str(inbound.get("protocol") or "").lower()
            if not include_all and protocol in NON_CLIENT_PROTOCOLS:
                continue
            port = inbound.get("port")
            result.append(
                InboundInfo(
                    id=str(to_int(inbound["id"])),
                    name=str(inbound.get("remark") or inbound.get("tag") or f"inbound {inbound['id']}"),
                    protocol=protocol or None,
                    port=to_int(port) if str(port).isdigit() else None,
                )
            )
        return result

    async def list_users(
        self, *, offset: int = 0, limit: int = 15, search: str = ""
    ) -> tuple[list[VpnUserInfo], int]:
        q = search.strip().lower()
        seen: dict[str, VpnUserInfo] = {}

        # Modern 3x-ui / Nova-X panels expose a dedicated client registry endpoint
        if await self._modern():
            raw_clients: list[Any] = []
            for method, path in (
                ("GET", "/panel/api/clients/list"),
                ("POST", "/panel/api/clients/list"),
                ("GET", "/panel/api/clients/all"),
                ("GET", "/panel/api/clients"),
            ):
                with contextlib.suppress(PanelError):
                    payload = await self._obj(method, path, "list clients", missing_ok=True)
                    if isinstance(payload, list) and payload:
                        raw_clients = payload
                        break
                    if isinstance(payload, dict):
                        for key in ("clients", "items", "data", "list", "rows"):
                            val = payload.get(key)
                            if isinstance(val, list) and val:
                                raw_clients = val
                                break
                        if raw_clients:
                            break
            for record in raw_clients:
                if not isinstance(record, dict):
                    continue
                email = str(record.get("email") or record.get("username") or record.get("uuid") or record.get("id") or "").strip()
                if not email or (q and q not in email.lower()) or email.lower() in seen:
                    continue
                used = max(to_int(record.get("usedTraffic"), -1), 0)
                if used == 0:
                    used = to_int(record.get("up")) + to_int(record.get("down"))
                total_bytes = to_int(record.get("totalGB"))
                exp_ms = to_int(record.get("expiryTime"))
                exp_dt = from_ms(exp_ms) if exp_ms > 0 else None
                enabled = bool(record.get("enable", True))
                status = "active" if enabled else "disabled"
                if enabled and exp_dt is not None and exp_dt <= datetime.now(timezone.utc):
                    status = "expired"
                elif enabled and total_bytes > 0 and used >= total_bytes:
                    status = "limited"
                sub_url = await self._sub_url(record.get("subId"))
                seen[email.lower()] = VpnUserInfo(
                    username=email,
                    status=status,
                    used_bytes=used,
                    data_limit_bytes=total_bytes or None,
                    expire_at=exp_dt,
                    sub_url=sub_url,
                    panel_ref=str(record.get("subId") or record.get("uuid") or record.get("id") or email),
                )

        for inbound in await self._inbounds():
            protocol = str(inbound.get("protocol") or "").lower()
            clients = _clients(inbound)
            traffics = {
                str(cs.get("email") or "").lower(): cs
                for cs in (inbound.get("clientStats") or [])
                if isinstance(cs, dict) and cs.get("email")
            }
            for client in clients:
                if not isinstance(client, dict):
                    continue
                email = str(client.get("email") or client.get("id") or "").strip()
                if not email:
                    continue
                if q and q not in email.lower():
                    continue
                if email.lower() in seen:
                    continue
                cs = traffics.get(email.lower()) or {}
                up = to_int(cs.get("up"))
                down = to_int(cs.get("down"))
                used = up + down
                total_bytes = to_int(client.get("totalGB")) or to_int(cs.get("total"))
                exp_ms = to_int(client.get("expiryTime")) or to_int(cs.get("expiryTime"))
                exp_dt = from_ms(exp_ms) if exp_ms > 0 else None
                enabled = bool(client.get("enable", True))
                status = "active" if enabled else "disabled"
                if enabled and exp_dt is not None and exp_dt <= datetime.now(timezone.utc):
                    status = "expired"
                elif enabled and total_bytes > 0 and used >= total_bytes:
                    status = "limited"
                sub_url = await self._sub_url(client.get("subId"))
                seen[email.lower()] = VpnUserInfo(
                    username=email,
                    status=status,
                    used_bytes=used,
                    data_limit_bytes=total_bytes or None,
                    expire_at=exp_dt,
                    sub_url=sub_url,
                    panel_ref=str(_client_key(protocol, client) or email),
                )
            # Also include any clientStats entries missing from settings.clients
            for email_low, cs in traffics.items():
                if (q and q not in email_low) or email_low in seen:
                    continue
                email = str(cs.get("email") or email_low).strip()
                used = to_int(cs.get("up")) + to_int(cs.get("down"))
                total_bytes = to_int(cs.get("total"))
                exp_ms = to_int(cs.get("expiryTime"))
                exp_dt = from_ms(exp_ms) if exp_ms > 0 else None
                enabled = bool(cs.get("enable", True))
                status = "active" if enabled else "disabled"
                if enabled and exp_dt is not None and exp_dt <= datetime.now(timezone.utc):
                    status = "expired"
                elif enabled and total_bytes > 0 and used >= total_bytes:
                    status = "limited"
                seen[email_low] = VpnUserInfo(
                    username=email,
                    status=status,
                    used_bytes=used,
                    data_limit_bytes=total_bytes or None,
                    expire_at=exp_dt,
                    sub_url=None,
                    panel_ref=email,
                )
        items = sorted(seen.values(), key=lambda u: u.username.lower())
        total = len(items)
        return items[max(0, offset) : max(0, offset) + max(1, limit)], total

    async def reset_user_traffic(self, username: str, *, panel_ref: str | None = None) -> VpnUserInfo:
        matches = await self._classic_find(username, panel_ref)
        if not matches:
            raise UserNotFound(f"user {username!r} not found on the panel")
        for inbound, client, _ in matches:
            inbound_id = to_int(inbound["id"])
            email = str(client.get("email") or username)
            await self._obj(
                "POST",
                f"/panel/api/inbounds/{inbound_id}/resetClientTraffic/{path_quote(email)}",
                "reset client traffic",
                missing_ok=True,
            )
        return await self.get_user(username, panel_ref=panel_ref)

    async def create_inbound(
        self,
        *,
        protocol: str,
        port: int,
        remark: str,
        network: str = "tcp",
        security: str = "none",
    ) -> InboundInfo:
        import secrets as _secrets
        import uuid as _uuid

        proto = protocol.strip().lower()
        net = network.strip().lower() or "tcp"
        sec = security.strip().lower() or "none"
        if proto in ("vless", "vmess"):
            clients = [{"id": str(_uuid.uuid4()), "flow": "", "email": f"init_{port}", "totalGB": 0, "expiryTime": 0, "enable": True}]
            settings = {"clients": clients, "decryption": "none", "fallbacks": []} if proto == "vless" else {"clients": clients}
        elif proto == "trojan":
            settings = {"clients": [{"password": _secrets.token_urlsafe(12), "email": f"init_{port}", "totalGB": 0, "expiryTime": 0, "enable": True}], "fallbacks": []}
        else:
            settings = {"method": "2022-blake3-aes-128-gcm", "password": _secrets.token_urlsafe(16), "network": "tcp,udp", "clients": []}

        stream: dict[str, Any] = {"network": net, "security": sec, "externalProxy": []}
        if net == "ws":
            stream["wsSettings"] = {"acceptProxyProtocol": False, "path": "/", "headers": {}}
        elif net == "grpc":
            stream["grpcSettings"] = {"serviceName": f"grpc{port}", "multiMode": False}
        else:
            stream["tcpSettings"] = {"acceptProxyProtocol": False, "header": {"type": "none"}}

        body = {
            "up": 0,
            "down": 0,
            "total": 0,
            "remark": remark[:64],
            "enable": True,
            "expiryTime": 0,
            "listen": "",
            "port": int(port),
            "protocol": proto,
            "settings": json.dumps(settings),
            "streamSettings": json.dumps(stream),
            "sniffing": json.dumps({"enabled": True, "destOverride": ["http", "tls", "quic", "fakedns"]}),
        }
        obj = await self._obj("POST", "/panel/api/inbounds/add", "create inbound", json_body=body)
        if not isinstance(obj, dict):
            raise PanelError("unexpected response creating inbound")
        return InboundInfo(
            id=str(to_int(obj.get("id"))),
            name=str(obj.get("remark") or remark),
            protocol=proto,
            port=int(port),
        )

    async def update_inbound(
        self,
        inbound_id: str,
        *,
        remark: str | None = None,
        port: int | None = None,
        enable: bool | None = None,
    ) -> InboundInfo:
        iid = to_int(inbound_id)
        current = await self._obj("GET", f"/panel/api/inbounds/get/{iid}", "get inbound")
        if not isinstance(current, dict):
            raise PanelError(f"inbound {inbound_id} not found")
        payload = {
            "up": current.get("up", 0),
            "down": current.get("down", 0),
            "total": current.get("total", 0),
            "remark": remark[:64] if remark is not None else current.get("remark", ""),
            "enable": bool(enable) if enable is not None else bool(current.get("enable", True)),
            "expiryTime": current.get("expiryTime", 0),
            "listen": current.get("listen", ""),
            "port": int(port) if port is not None else to_int(current.get("port")),
            "protocol": current.get("protocol", "vless"),
            "settings": current.get("settings", "{}"),
            "streamSettings": current.get("streamSettings", "{}"),
            "sniffing": current.get("sniffing", "{}"),
        }
        obj = await self._obj("POST", f"/panel/api/inbounds/update/{iid}", "update inbound", json_body=payload)
        updated = obj if isinstance(obj, dict) else payload
        return InboundInfo(
            id=str(iid),
            name=str(updated.get("remark") or payload["remark"]),
            protocol=str(updated.get("protocol") or payload["protocol"]),
            port=to_int(updated.get("port") or payload["port"]),
        )

    async def delete_inbound(self, inbound_id: str) -> None:
        iid = to_int(inbound_id)
        await self._obj("POST", f"/panel/api/inbounds/del/{iid}", "delete inbound")

    async def system_status(self) -> PanelStatus:
        obj = await self._obj("GET", "/panel/api/server/status", "server status", missing_ok=True)
        if obj is None:  # 3x-ui before v2.5 only has the session route
            obj = await self._obj("POST", "/server/status", "server status")
        if not isinstance(obj, dict):
            raise PanelError("server status: unexpected response from the panel")

        def part(name: str, key: str) -> int | None:
            section = obj.get(name)
            return to_int(section.get(key)) if isinstance(section, dict) and section.get(key) is not None else None

        xray = obj.get("xray") if isinstance(obj.get("xray"), dict) else {}
        status = PanelStatus(
            version=str(obj.get("panelVersion") or "") or None,
            cpu_cores=to_int(obj["cpuCores"]) if obj.get("cpuCores") else None,
            cpu_percent=float(obj["cpu"]) if obj.get("cpu") is not None else None,
            mem_used=part("mem", "current"),
            mem_total=part("mem", "total"),
            disk_used=part("disk", "current"),
            disk_total=part("disk", "total"),
            uptime_seconds=to_int(obj["uptime"]) if obj.get("uptime") is not None else None,
            traffic_up=part("netTraffic", "sent"),
            traffic_down=part("netTraffic", "recv"),
            core_running=(str(xray.get("state")).lower() == "running") if xray.get("state") else None,
        )
        if xray.get("version"):
            status.extra["نسخه Xray"] = str(xray["version"])
        if xray.get("errorMsg") and status.core_running is False:
            status.extra["خطای Xray"] = str(xray["errorMsg"])[:200]
        loads = obj.get("loads")
        if isinstance(loads, list) and loads:
            status.extra["بار سیستم"] = " / ".join(f"{float(x):.2f}" for x in loads[:3])
        if obj.get("tcpCount") is not None:
            status.extra["اتصالات TCP / UDP"] = f"{to_int(obj['tcpCount']):,} / {to_int(obj.get('udpCount')):,}"
        try:  # user counts are derived from the inbounds; never fail the whole status for them
            await self._fill_user_counts(status)
        except PanelError as exc:
            logger.info("Panel #%s: user counts unavailable: %s", self.panel.id, exc)
        return status

    async def _fill_user_counts(self, status: PanelStatus) -> None:
        users: dict[str, bool] = {}  # subId (or email) -> active
        for inbound in await self._inbounds():
            stats = {s.get("email"): s for s in inbound.get("clientStats") or [] if isinstance(s, dict)}
            for client in _clients(inbound):
                email = str(client.get("email") or "")
                ident = str(client.get("subId") or email)
                if not ident:
                    continue
                stat = stats.get(email) or {}
                active = bool(client.get("enable", True)) and bool(stat.get("enable", True))
                users[ident] = users.get(ident, False) or active
        status.users_total = len(users)
        status.users_active = sum(users.values())
        path = "/panel/api/clients/onlines" if await self._modern() else "/panel/api/inbounds/onlines"
        onlines = await self._obj("POST", path, "online clients", missing_ok=True)
        if isinstance(onlines, list):
            status.users_online = len({re.sub(r"-\d+$", "", str(e)) for e in onlines})

    # ======================================================================== clients API (v3.1+)

    async def _modern_info(self, payload: Any, traffic: Any = None, links: Any = None) -> VpnUserInfo:
        record = payload.get("client") if isinstance(payload, dict) else None
        if not isinstance(record, dict) or not record.get("email"):
            raise PanelError("get client: unexpected response from the panel")
        traffic = traffic if isinstance(traffic, dict) else {}
        used = to_int(payload.get("usedTraffic"), -1)
        if used < 0:
            used = to_int(traffic.get("up")) + to_int(traffic.get("down"))
        total = to_int(record.get("totalGB"))
        expiry = to_int(record.get("expiryTime"))
        enable = bool(record.get("enable", True)) and bool(traffic.get("enable", True))
        sub_id = str(record.get("subId") or "") or None
        return VpnUserInfo(
            username=str(record["email"]),
            status=_client_status(enable, used, total, expiry),
            used_bytes=max(used, 0),
            data_limit_bytes=limit_or_none(total),
            expire_at=from_ms(expiry),
            sub_url=await self._sub_url(sub_id),
            links=[str(link) for link in links if link] if isinstance(links, list) else [],
            panel_ref=sub_id or (str(record.get("uuid") or "") or None),
            online_at=from_ms(traffic.get("lastOnline")),
        )

    async def _modern_record(self, username: str) -> dict[str, Any]:
        try:
            payload = await self._obj("GET", f"/panel/api/clients/get/{path_quote(username)}", "get client")
        except XuiFailure as exc:
            if _is_not_found(exc):
                raise UserNotFound(f"user {username!r} not found on the panel") from None
            raise
        if not isinstance(payload, dict):
            raise UserNotFound(f"user {username!r} not found on the panel")
        return payload

    async def _modern_get(self, username: str) -> VpnUserInfo:
        payload = await self._modern_record(username)

        async def optional(path: str) -> Any:
            try:
                return await self._obj("GET", path, "client details", missing_ok=True)
            except PanelError:
                return None

        email = path_quote(username)
        traffic, links = await asyncio.gather(
            optional(f"/panel/api/clients/traffic/{email}"), optional(f"/panel/api/clients/links/{email}")
        )
        return await self._modern_info(payload, traffic, links)

    async def _modern_create(self, spec: VpnUserSpec) -> VpnUserInfo:
        sub_id = random_sub_id()
        client: dict[str, Any] = {
            "email": spec.username,
            "totalGB": spec.data_limit_bytes or 0,
            "expiryTime": to_ms(spec.expire_at),
            "limitIp": max(spec.user_limit, 0),
            "enable": True,
            "tgId": 0,
            "subId": sub_id,
            "comment": spec.note[:200],
            "reset": 0,
        }
        if self._flow_option():
            client["flow"] = self._flow_option()
        payload = {"client": client, "inboundIds": self._inbound_ids()}
        try:
            await self._obj("POST", "/panel/api/clients/add", "add client", json_body=payload)
        except XuiFailure as exc:
            if "already in use" in exc.msg.lower() or "duplicate" in exc.msg.lower():
                raise UserExists(f"user {spec.username!r} already exists on the panel") from None
            raise
        try:
            return await self._modern_get(spec.username)
        except PanelError as exc:  # created; only the read-back failed
            logger.warning("Panel #%s: created %s but could not read it back: %s", self.panel.id, spec.username, exc)
            return VpnUserInfo(
                username=spec.username, status="active", used_bytes=0, data_limit_bytes=spec.data_limit_bytes or None,
                expire_at=from_ms(to_ms(spec.expire_at)), sub_url=await self._sub_url(sub_id), panel_ref=sub_id,
            )

    async def _modern_renew(
        self, username: str, data_limit: int | None, expire_at: datetime | None, reset_usage: bool
    ) -> VpnUserInfo:
        record = (await self._modern_record(username)).get("client") or {}
        client = {key: record[key] for key in MODERN_CLIENT_FIELDS if key in record and record[key] is not None}
        if record.get("uuid"):
            client["id"] = record["uuid"]
        client.update(email=username, totalGB=data_limit or 0, expiryTime=to_ms(expire_at), enable=True)
        await self._obj("POST", f"/panel/api/clients/update/{path_quote(username)}", "update client", json_body=client)
        if reset_usage:
            await self._obj("POST", f"/panel/api/clients/resetTraffic/{path_quote(username)}", "reset client traffic")
        return await self._modern_get(username)

    # ======================================================================== classic API (v2.x - v3.0)

    def _new_client(self, inbound: dict[str, Any], email: str, spec: VpnUserSpec, sub_id: str) -> dict[str, Any]:
        protocol = str(inbound.get("protocol") or "").lower()
        client: dict[str, Any] = {
            "email": email,
            "limitIp": max(spec.user_limit, 0),
            "totalGB": spec.data_limit_bytes or 0,
            "expiryTime": to_ms(spec.expire_at),
            "enable": True,
            "tgId": 0,
            "subId": sub_id,
            "reset": 0,
        }
        if spec.note:
            client["comment"] = spec.note[:200]
        if protocol == "trojan":
            client["password"] = uuid.uuid4().hex
        elif protocol == "shadowsocks":
            method = str(_settings(inbound).get("method") or "")
            client["password"] = _ss_password(method)
            client["method"] = "" if method.startswith("2022-") else method
        else:
            client["id"] = str(uuid.uuid4())
            if protocol == "vmess":
                client["security"] = "auto"
            elif protocol == "vless":
                client["flow"] = self._classic_flow(inbound)
        return client

    def _classic_flow(self, inbound: dict[str, Any]) -> str:
        if self._flow_option():
            return self._flow_option()
        flows = Counter(str(c.get("flow") or "") for c in _clients(inbound))
        return flows.most_common(1)[0][0] if flows else ""

    async def _classic_create(self, spec: VpnUserSpec) -> VpnUserInfo:
        ids = self._inbound_ids()
        by_id = {to_int(i["id"]): i for i in await self._inbounds()}
        missing = [str(i) for i in ids if i not in by_id]
        if missing:
            raise PanelError(f"inbound(s) {', '.join(missing)} not found on the panel")
        emails = [spec.username] + [f"{spec.username}-{n}" for n in range(2, len(ids) + 1)]
        taken = {str(c.get("email")) for i in by_id.values() for c in _clients(i)}
        taken |= {str(s.get("email")) for i in by_id.values() for s in i.get("clientStats") or [] if isinstance(s, dict)}
        if taken & set(emails):
            raise UserExists(f"user {spec.username!r} already exists on the panel")
        sub_id = random_sub_id()
        added: list[tuple[dict[str, Any], dict[str, Any]]] = []
        try:
            for inbound_id, email in zip(ids, emails, strict=True):
                inbound = by_id[inbound_id]
                client = self._new_client(inbound, email, spec, sub_id)
                body = {"id": inbound_id, "settings": json.dumps({"clients": [client]})}
                await self._obj("POST", "/panel/api/inbounds/addClient", f"add client to inbound {inbound_id}", json_body=body)
                added.append((inbound, client))
        except PanelError as exc:
            for inbound, client in added:  # roll back the inbounds that already got the user
                await self._classic_remove(inbound, client, quiet=True)
            if isinstance(exc, XuiFailure) and "duplicate" in exc.msg.lower():
                raise UserExists(f"user {spec.username!r} already exists on the panel") from None
            raise
        return VpnUserInfo(
            username=spec.username,
            status="active",
            used_bytes=0,
            data_limit_bytes=spec.data_limit_bytes or None,
            expire_at=from_ms(to_ms(spec.expire_at)),
            sub_url=await self._sub_url(sub_id),
            panel_ref=sub_id,
        )

    async def _classic_find(
        self, username: str, panel_ref: str | None
    ) -> list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]]:
        """(inbound, client, traffic stat) of every client of the user: `username` plus `username-N` siblings
        that share its subId (or `panel_ref`)."""
        suffixed = re.compile(rf"^{re.escape(username)}-\d+$")
        primary: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = []
        siblings: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]] = []
        for inbound in await self._inbounds():
            stats = {s.get("email"): s for s in inbound.get("clientStats") or [] if isinstance(s, dict)}
            for client in _clients(inbound):
                email = str(client.get("email") or "")
                if email == username:
                    primary.append((inbound, client, stats.get(email) or {}))
                elif suffixed.match(email):
                    siblings.append((inbound, client, stats.get(email) or {}))
        sub_id = panel_ref or next((str(c.get("subId")) for _, c, _ in primary if c.get("subId")), None)
        if not primary and not panel_ref:
            return []
        return primary + [m for m in siblings if sub_id and str(m[1].get("subId") or "") == sub_id]

    async def _classic_info(
        self, username: str, panel_ref: str | None, matches: list[tuple[dict[str, Any], dict[str, Any], dict[str, Any]]]
    ) -> VpnUserInfo:
        if not matches:
            raise UserNotFound(f"user {username!r} not found on the panel")
        _, client, stat = matches[0]
        used = sum(to_int(s.get("up")) + to_int(s.get("down")) for _, _, s in matches)
        total = to_int(client.get("totalGB"))
        expiry = to_int(client.get("expiryTime"))
        enable = bool(client.get("enable", True)) and bool(stat.get("enable", True))
        online = max((to_int(s.get("lastOnline")) for _, _, s in matches), default=0)
        sub_id = str(client.get("subId") or "") or panel_ref
        return VpnUserInfo(
            username=username,
            status=_client_status(enable, used, total, expiry),
            used_bytes=used,
            data_limit_bytes=limit_or_none(total),
            expire_at=from_ms(expiry),
            sub_url=await self._sub_url(sub_id),
            panel_ref=sub_id or (str(client.get("id") or "") or None),
            online_at=from_ms(online),
        )

    async def _classic_renew(
        self, username: str, panel_ref: str | None, data_limit: int | None, expire_at: datetime | None, reset: bool
    ) -> VpnUserInfo:
        matches = await self._classic_find(username, panel_ref)
        if not matches:
            raise UserNotFound(f"user {username!r} not found on the panel")
        for inbound, client, _ in matches:
            inbound_id = to_int(inbound["id"])
            key = _client_key(str(inbound.get("protocol") or "").lower(), client)
            updated = {**client, "totalGB": data_limit or 0, "expiryTime": to_ms(expire_at), "enable": True}
            body = {"id": inbound_id, "settings": json.dumps({"clients": [updated]})}
            await self._obj("POST", f"/panel/api/inbounds/updateClient/{path_quote(key)}", "update client", json_body=body)
            if reset:
                email = path_quote(str(client.get("email")))
                await self._obj("POST", f"/panel/api/inbounds/{inbound_id}/resetClientTraffic/{email}", "reset traffic")
        return await self._classic_info(username, panel_ref, await self._classic_find(username, panel_ref))

    async def _classic_remove(self, inbound: dict[str, Any], client: dict[str, Any], *, quiet: bool = False) -> None:
        inbound_id = to_int(inbound["id"])
        key = path_quote(_client_key(str(inbound.get("protocol") or "").lower(), client))
        try:
            try:
                await self._obj("POST", f"/panel/api/inbounds/{inbound_id}/delClient/{key}", "delete client")
            except XuiFailure as exc:
                if "no client remained" not in exc.msg.lower():
                    raise
                # 3x-ui refuses to empty an inbound: keep its last client but switch it off.
                logger.warning("Panel #%s: last client of inbound %s disabled instead of deleted", self.panel.id, inbound_id)
                body = {"id": inbound_id, "settings": json.dumps({"clients": [{**client, "enable": False}]})}
                await self._obj("POST", f"/panel/api/inbounds/updateClient/{key}", "disable client", json_body=body)
        except PanelError as exc:
            if not quiet:
                raise
            logger.warning("Panel #%s: rollback of %s failed: %s", self.panel.id, client.get("email"), exc)

    async def _classic_delete(self, username: str, panel_ref: str | None) -> None:
        for inbound, client, _ in await self._classic_find(username, panel_ref):
            await self._classic_remove(inbound, client)
