"""HMPanel client (https://github.com/neoauroraproject/hmpanel) - a reseller/management layer on top of 3x-ui.

HMPanel has no API key for its management API: the bot logs in with the panel's username and password,
exactly like its web dashboard does. Everything is under `{panel}/api` (HMPanel's nginx forwards `/api/*`
to its NestJS backend):

  * `POST /api/auth/login` `{"username", "password"}` -> `{"accessToken", "refreshToken", "admin"}`;
    then `Authorization: Bearer <accessToken>`. `GET /api/auth/me` = harmless read for the connection test.
  * `GET /api/inbounds` -> `[{id (string), tag, remark, port, protocol, panel: {name, ...}}]`
    (the ids users are attached to: `options.inbound_ids`, a list of strings).
  * `POST /api/clients` `{"email", "inboundIds", "total" (bytes, 0 = unlimited), "expiryTime" (unix ms,
    0 = never), "limitIp", "remark"}` -> the client record (`id`, `subId`, `up`, `down`, `total`, `expiryTime`,
    `enable`); a taken username answers 400 "... already in use ...".
  * `GET /api/clients/{id}`, `GET /api/clients?search=<email>` (`{"data": [...]}`), `PATCH /api/clients/{id}`
    `{"total", "expiryTime", "enable"}`, `POST /api/clients/bulk` `{"ids": [id], "action": "resetUsage"}`,
    `DELETE /api/clients/{id}`.
  * `GET /api/clients/{id}/output` -> `payload.systemSubUrl` (HMPanel's own `/s/{subId}` subscription link)
    and `payload.nodes[].link` (the individual configs).
  * `POST /api/admins` `{"username", "email", "password", "role": "RESELLER", "balance" (bytes),
    "maxClients", "expiryTime" (unix ms), "inboundIds"}` (409 = exists), `GET /api/admins?search=`,
    `DELETE /api/admins/{id}` -> resellers sold by the bot (needs a Super Admin login).
  * `GET /api/stats/overview` + `GET /api/stats/monitoring` -> the admin "panel status" screen.

`panel_ref` = the HMPanel client id. Numbers that HMPanel stores as BigInt arrive as strings.
Panel options: `inbound_ids: list[str]` (required), `verify_ssl` (default true).
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlsplit

from app.db.enums import PanelType
from app.services.panels._common import (
    strip_client_sub_id,
    AuthState,
    BearerPanelClient,
    Response,
    auth_deadline,
    jwt_expiry,
    logger,
    normalize_base_url,
    path_quote,
    to_int,
    to_ms,
)
from app.services.panels.base import (
    AdminAccount,
    AdminUsage,
    InboundInfo,
    PanelError,
    PanelStatus,
    PanelTimeout,
    UserExists,
    UserNotFound,
    VpnUserInfo,
    VpnUserSpec,
    register,
)

def _origin(url: str) -> str:
    parts = urlsplit(normalize_base_url(url))
    return f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else normalize_base_url(url)


def _from_ms(value: Any) -> datetime | None:
    ms = to_int(value)
    if ms <= 0:
        return None
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc)


ADMIN_CREATE_TIMEOUT = 60.0  # seconds; creating a reseller can take HMPanel longer than a normal call


@register(PanelType.HMPANEL.value)
class HmPanelClient(BearerPanelClient):
    # HMPanel's management API takes no API keys (its `hmp_` keys only work on the separate /v1 bot API).
    @property
    def api_token(self) -> str:
        return ""

    # ------------------------------------------------------------------ plumbing

    @property
    def api(self) -> str:
        """Path prefix of the backend: `/api`, unless the admin already typed `.../api` as the address."""
        return "" if normalize_base_url(self.panel.base_url).lower().endswith("/api") else "/api"

    def dashboard_url(self) -> str:
        return f"{_origin(self.panel.base_url)}/login"

    async def _login(self) -> AuthState:
        username = self.panel.username or ""
        password = self.password
        if not username or not password:
            raise PanelError("panel username/password are not set")
        resp = await self._raw(
            "POST",
            f"{self.api}/auth/login",
            json_body={"username": username, "password": password},
            headers={"Accept": "application/json"},
        )
        if resp.status in (400, 401, 403):
            raise PanelError(f"login failed: {resp.detail() or 'wrong username or password'}")
        if resp.status == 404:
            raise PanelError("login endpoint not found (HTTP 404) - check the panel URL and type (HMPanel)")
        if not resp.ok:
            raise resp.error("login")
        data = resp.json()
        token = data.get("accessToken") if isinstance(data, dict) else None
        if not token:
            raise PanelError("login failed: the panel returned no access token (is this an HMPanel?)")
        logger.info("Logged in to panel #%s (hmpanel)", self.panel.id)
        return AuthState(token=str(token), expires_at=auth_deadline(jwt_expiry(str(token))))

    def _inbound_ids(self) -> list[str]:
        ids = [str(i).strip() for i in (self.options.get("inbound_ids") or []) if str(i).strip()]
        if not ids:
            raise PanelError("no inbounds selected for this HMPanel panel (options.inbound_ids)")
        return ids

    def _fail(self, resp: Response, action: str) -> PanelError:
        detail = resp.detail()
        if resp.status in (400, 409) and "already" in detail.lower():
            return UserExists(f"{action}: {detail}")
        return resp.error(action)

    def _status_of(self, record: dict[str, Any]) -> str:
        if record.get("enable") is False:
            return "disabled"
        total = to_int(record.get("total"))
        used = to_int(record.get("up")) + to_int(record.get("down"))
        expiry = to_int(record.get("expiryTime"))
        if total > 0 and used >= total:
            return "limited"
        if expiry < 0:
            return "on_hold"
        if 0 < expiry < int(time.time() * 1000):
            return "expired"
        return "active"

    async def _output(self, client_id: str) -> tuple[str | None, list[str]]:
        """(subscription link, config links) from HMPanel's connection output; never fails the caller."""
        try:
            resp = await self._call("GET", f"{self.api}/clients/{path_quote(client_id)}/output")
            payload = (resp.json_or_none() or {}).get("payload") if resp.ok else None
        except PanelError as exc:
            logger.info("Panel #%s: client output unavailable: %s", self.panel.id, exc)
            payload = None
        if not isinstance(payload, dict):
            return None, []
        sub = str(payload.get("systemSubUrl") or payload.get("qrText") or payload.get("nativeSubUrl") or "").strip()
        if sub and not sub.lower().startswith(("http://", "https://")):
            sub = f"{_origin(self.panel.base_url)}/{sub.lstrip('/')}"
        nodes = payload.get("nodes") if isinstance(payload.get("nodes"), list) else []
        links = [str(n.get("link")) for n in nodes if isinstance(n, dict) and n.get("link")]
        return sub or None, links

    def _sub_fallback(self, record: dict[str, Any]) -> str | None:
        key = str(record.get("subId") or record.get("email") or "").strip()
        if not key:
            return None
        if self.panel.sub_url and self.panel.sub_url.strip():
            return f"{strip_client_sub_id(self.panel.sub_url).rstrip('/')}/{path_quote(key)}"
        return f"{_origin(self.panel.base_url)}/s/{path_quote(key)}"

    async def _info(self, record: Any) -> VpnUserInfo:
        if not isinstance(record, dict) or not record.get("id") or not record.get("email"):
            raise PanelError("unexpected client payload from HMPanel")
        sub, links = await self._output(str(record["id"]))
        if self.panel.sub_url and self.panel.sub_url.strip():
            sub = self._sub_fallback(record)  # the admin's own subscription domain wins
        total = to_int(record.get("total"))
        expiry = to_int(record.get("expiryTime"))
        return VpnUserInfo(
            username=str(record["email"]),
            status=self._status_of(record),
            used_bytes=max(to_int(record.get("up")) + to_int(record.get("down")), 0),
            data_limit_bytes=total if total > 0 else None,
            expire_at=_from_ms(expiry) if expiry > 0 else None,
            sub_url=sub or self._sub_fallback(record),
            links=links,
            panel_ref=str(record["id"]),
        )

    async def _find(self, username: str, panel_ref: str | None) -> dict[str, Any]:
        if panel_ref:
            resp = await self._call("GET", f"{self.api}/clients/{path_quote(panel_ref)}")
            if resp.ok and isinstance(resp.json_or_none(), dict):
                return resp.json()
            if resp.status not in (403, 404):
                raise resp.error("get client")
        resp = await self._call("GET", f"{self.api}/clients", params={"search": username, "limit": 100})
        data = self._expect(resp, "search clients")
        rows = data.get("data") if isinstance(data, dict) else data
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and str(row.get("email") or "").lower() == username.lower():
                return row
        raise UserNotFound(f"user {username!r} not found on the panel")

    # ------------------------------------------------------------------ contract

    async def test_connection(self) -> None:
        self._expect(await self._call("GET", f"{self.api}/auth/me"), "read current admin")

    async def create_user(self, spec: VpnUserSpec) -> VpnUserInfo:
        payload: dict[str, Any] = {
            "email": spec.username,
            "inboundIds": self._inbound_ids(),
            "total": int(spec.data_limit_bytes or 0),
            "expiryTime": to_ms(spec.expire_at) if spec.expire_at else 0,
            "limitIp": int(spec.user_limit or 0),
            # the config name the customer sees: the username they chose (or the random one), not a tag
            "remark": spec.username[:200],
        }
        resp = await self._call("POST", f"{self.api}/clients", json_body=payload)
        if not resp.ok:
            raise self._fail(resp, "create client")
        return await self._info(resp.json())

    async def get_user(self, username: str, panel_ref: str | None = None) -> VpnUserInfo:
        return await self._info(await self._find(username, panel_ref))

    async def renew_user(
        self,
        username: str,
        *,
        data_limit_bytes: int | None,
        expire_at: datetime | None,
        reset_usage: bool = True,
        panel_ref: str | None = None,
    ) -> VpnUserInfo:
        record = await self._find(username, panel_ref)
        client_id = str(record["id"])
        if reset_usage:
            resp = await self._call("POST", f"{self.api}/clients/bulk",
                                    json_body={"ids": [client_id], "action": "resetUsage"})
            result = self._expect(resp, "reset usage", 200, 201)
            if isinstance(result, dict) and to_int(result.get("failed")) > 0:
                errors = result.get("errors") or []
                raise PanelError(f"reset usage: {errors[0] if errors else 'failed on the panel'}")
        payload = {
            "total": int(data_limit_bytes or 0),
            "expiryTime": to_ms(expire_at) if expire_at else 0,
            "enable": True,
        }
        resp = await self._call("PATCH", f"{self.api}/clients/{path_quote(client_id)}", json_body=payload)
        if resp.status == 404:
            raise UserNotFound(f"user {username!r} not found on the panel")
        self._expect(resp, "renew client")
        return await self._info(await self._find(username, client_id))

    async def delete_user(self, username: str, panel_ref: str | None = None) -> None:
        try:
            record = await self._find(username, panel_ref)
        except UserNotFound:
            return
        resp = await self._call("DELETE", f"{self.api}/clients/{path_quote(str(record['id']))}")
        if resp.status != 404:
            self._expect(resp, "delete client")

    async def set_user_enabled(self, username: str, enabled: bool, *, panel_ref: str | None = None) -> None:
        record = await self._find(username, panel_ref)
        client_id = str(record["id"])
        resp = await self._call("PATCH", f"{self.api}/clients/{path_quote(client_id)}", json_body={"enable": bool(enabled)})
        if resp.status == 404:
            raise UserNotFound(f"user {username!r} not found on the panel")
        self._expect(resp, "enable client" if enabled else "disable client")

    async def list_inbounds(self, *, include_all: bool = False) -> list[InboundInfo]:
        data = self._expect(await self._call("GET", f"{self.api}/inbounds"), "list inbounds")
        rows = data.get("data") if isinstance(data, dict) else data
        result: list[InboundInfo] = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or not row.get("id"):
                continue
            panel_name = (row.get("panel") or {}).get("name") if isinstance(row.get("panel"), dict) else None
            label = str(row.get("remark") or row.get("tag") or row["id"])
            if panel_name:
                label = f"{panel_name} - {label}"
            port = row.get("port")
            result.append(
                InboundInfo(
                    id=str(row["id"]),
                    name=label,
                    protocol=str(row["protocol"]) if row.get("protocol") else None,
                    port=to_int(port) or None if port is not None else None,
                )
            )
        return result

    async def system_status(self) -> PanelStatus:
        overview = self._expect(await self._call("GET", f"{self.api}/stats/overview"), "read panel overview")
        status = PanelStatus()
        if isinstance(overview, dict):
            clients = overview.get("clients") if isinstance(overview.get("clients"), dict) else {}
            status.users_total = to_int(clients.get("total")) if clients.get("total") is not None else None
            status.users_active = to_int(clients.get("active")) if clients.get("active") is not None else None
            panels = overview.get("panels") if isinstance(overview.get("panels"), dict) else {}
            if panels:
                status.extra["پنل‌های 3x-ui متصل"] = f"{to_int(panels.get('online'))} از {to_int(panels.get('total'))}"
            admins = overview.get("admins") if isinstance(overview.get("admins"), dict) else {}
            if admins.get("total") is not None:
                status.extra["نمایندگان / ادمین‌ها"] = f"{to_int(admins.get('total')):,}"
            if clients.get("expired") is not None:
                status.extra["کاربران منقضی‌شده"] = f"{to_int(clients.get('expired')):,}"
        try:  # live server metrics are a nice-to-have: never fail the status screen for them
            monitoring = await self._call("GET", f"{self.api}/stats/monitoring")
            data = monitoring.json_or_none() if monitoring.ok else None
            servers = data.get("servers") if isinstance(data, dict) else None
            if isinstance(servers, list) and servers:
                first = servers[0] if isinstance(servers[0], dict) else {}
                if first.get("cpu") is not None:
                    status.cpu_percent = float(first.get("cpu") or 0)
                if first.get("ram") is not None:
                    status.extra["مصرف رم"] = f"{float(first.get('ram') or 0):.0f}٪"
                if first.get("disk") is not None:
                    status.extra["مصرف دیسک"] = f"{float(first.get('disk') or 0):.0f}٪"
            xray = data.get("xray") if isinstance(data, dict) else None
            if isinstance(xray, list) and xray:
                status.core_running = all(isinstance(x, dict) and x.get("status") == "running" for x in xray)
        except PanelError as exc:
            logger.info("Panel #%s: monitoring unavailable: %s", self.panel.id, exc)
        return status

    async def create_admin(
        self,
        username: str,
        password: str,
        *,
        data_limit_bytes: int | None = None,
        users_limit: int | None = None,
        expire_at: datetime | None = None,
    ) -> AdminAccount:
        payload: dict[str, Any] = {
            "username": username,
            "email": f"{username}@panel.local",
            "password": password,
            "role": "RESELLER",
            "status": "active",
            "trafficMode": "ALLOCATION",
            "balance": int(data_limit_bytes or 0),
            "unlimitedTraffic": not data_limit_bytes,
            "maxClients": int(users_limit or 0),
            "expiryTime": to_ms(expire_at) if expire_at else 0,
            "inboundIds": self._inbound_ids(),
            "permissions": [],
        }
        try:
            resp = await self._call("POST", f"{self.api}/admins", json_body=payload, timeout_s=ADMIN_CREATE_TIMEOUT)
        except PanelTimeout:
            # HMPanel can be slow to answer while it still creates the account: look before giving up.
            if await self._find_admin(username) is None:
                raise
            logger.warning("Panel #%s: admin %s was created although the panel answered late", self.panel.id, username)
        else:
            if resp.status == 409:
                raise UserExists(f"admin {username!r} already exists on the panel")
            if not resp.ok:
                raise self._fail(resp, "create admin")
        return AdminAccount(
            username=username,
            password=password,
            login_url=self.dashboard_url(),
            data_limit_bytes=data_limit_bytes or None,
            users_limit=users_limit or None,
        )

    async def _find_admin(self, username: str) -> dict[str, Any] | None:
        resp = await self._call("GET", f"{self.api}/admins", params={"search": username, "limit": 100})
        data = self._expect(resp, "search admins")
        rows = data.get("data") if isinstance(data, dict) else data
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and str(row.get("username") or "").lower() == username.lower():
                return row
        return None

    async def admin_usage(self, username: str) -> AdminUsage:
        # `GET /api/admins/{id}` -> usedTraffic, totalAssigned (bytes), balance (left), unlimitedTraffic,
        # maxClients, expiryTime (ms), status and `_count.clients`.
        row = await self._find_admin(username)
        if row is None or not row.get("id"):
            raise UserNotFound(f"admin {username!r} not found on the panel")
        resp = await self._call("GET", f"{self.api}/admins/{path_quote(str(row['id']))}")
        data = self._expect(resp, "admin details")
        if not isinstance(data, dict):
            raise PanelError("admin details: unexpected response from HMPanel")
        count = data.get("_count") if isinstance(data.get("_count"), dict) else {}
        unlimited = bool(data.get("unlimitedTraffic"))
        return AdminUsage(
            used_bytes=to_int(data.get("usedTraffic")),
            data_limit_bytes=None if unlimited else (to_int(data.get("totalAssigned")) or None),
            users_total=to_int(count.get("clients")) if "clients" in count else None,
            users_limit=to_int(data.get("maxClients")) or None,
            expire_at=_from_ms(data.get("expiryTime")),
            disabled=str(data.get("status") or "active").lower() != "active",
        )

    async def delete_admin(self, username: str) -> None:
        resp = await self._call("GET", f"{self.api}/admins", params={"search": username, "limit": 100})
        data = self._expect(resp, "search admins")
        rows = data.get("data") if isinstance(data, dict) else data
        for row in rows if isinstance(rows, list) else []:
            if isinstance(row, dict) and str(row.get("username") or "").lower() == username.lower() and row.get("id"):
                resp = await self._call("DELETE", f"{self.api}/admins/{path_quote(str(row['id']))}")
                if resp.status != 404:
                    self._expect(resp, "delete admin")
                return
