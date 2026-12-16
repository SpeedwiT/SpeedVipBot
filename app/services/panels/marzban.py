"""Marzban panel client (https://github.com/Gozargah/Marzban, REST API under `/api`).

API used (Marzban 0.8.x):
  * `POST /api/admin/token` (form username/password) -> `{"access_token": JWT}`; or the panel's
    `api_token` used directly as the bearer token.
  * `POST /api/user` (409 = exists), `GET|PUT|DELETE /api/user/{username}`, `POST /api/user/{username}/reset`.
    `expire` = unix seconds (0/None = never), `data_limit` = bytes (0/None = unlimited); `subscription_url`
    may be relative (`/sub/<token>`) and is made absolute with `panel.sub_url` (fallback `base_url`).
  * `GET /api/inbounds` -> `{protocol: [{tag, protocol, network, tls, port}]}`; `GET /api/system`, `GET /api/core`.
  * `POST /api/admin` (`is_sudo: false`; Marzban has no per-admin limits), `DELETE /api/admin/{username}`.

Panel options: `verify_ssl` (default true), `inbounds` = `{protocol: [tags]}` (default: every protocol the
panel has, on all its inbounds), `flow` (optional VLESS flow, e.g. `xtls-rprx-vision`),
`dashboard_path` (default `/dashboard/`). `panel_ref` is not needed (users are addressed by username).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.db.enums import PanelType
from app.services.panels._common import (
    BearerPanelClient,
    Response,
    absolute_url,
    limit_or_none,
    logger,
    normalize_status,
    parse_datetime,
    path_quote,
    to_int,
    to_unix,
)
from app.services.panels.base import (
    AdminUsage,
    AdminAccount,
    InboundInfo,
    PanelError,
    PanelStatus,
    UserExists,
    UserNotFound,
    VpnUserInfo,
    VpnUserSpec,
    register,
)

PROTOCOLS = ("vmess", "vless", "trojan", "shadowsocks")


@register(PanelType.MARZBAN.value)
class MarzbanClient(BearerPanelClient):
    # ------------------------------------------------------------------ helpers

    def _user_info(self, data: Any) -> VpnUserInfo:
        if not isinstance(data, dict) or not data.get("username"):
            raise PanelError("unexpected user payload from Marzban")
        links = data.get("links") or []
        return VpnUserInfo(
            username=str(data["username"]),
            status=normalize_status(data.get("status")),
            used_bytes=max(to_int(data.get("used_traffic")), 0),
            data_limit_bytes=limit_or_none(data.get("data_limit")),
            expire_at=parse_datetime(data.get("expire")),
            sub_url=absolute_url(data.get("subscription_url"), self.panel),
            links=[str(link) for link in links if link] if isinstance(links, list) else [],
            panel_ref=None,
            online_at=parse_datetime(data.get("online_at")),
        )

    def _user_path(self, username: str, suffix: str = "") -> str:
        return f"/api/user/{path_quote(username)}{suffix}"

    def _check_user(self, resp: Response, action: str, username: str) -> Any:
        if resp.status == 404:
            raise UserNotFound(f"user {username!r} not found on the panel")
        return self._expect(resp, action)

    def _proxy_settings(self, protocol: str) -> dict[str, Any]:
        flow = str(self.options.get("flow") or "").strip()
        return {"flow": flow} if protocol == "vless" and flow else {}

    async def _inbounds(self) -> dict[str, list[dict[str, Any]]]:
        data = self._expect(await self._call("GET", "/api/inbounds"), "list inbounds")
        if not isinstance(data, dict):
            raise PanelError("unexpected inbounds payload from Marzban")
        return {str(p): [i for i in items if isinstance(i, dict)] for p, items in data.items() if isinstance(items, list)}

    async def _proxies(self) -> tuple[dict[str, Any], dict[str, list[str]] | None]:
        """(proxies, inbounds) for a new user: the configured inbounds, or every protocol the panel has."""
        configured = self.options.get("inbounds")
        if isinstance(configured, dict) and configured:
            inbounds = {
                str(protocol).lower(): [str(tag) for tag in tags if str(tag).strip()]
                for protocol, tags in configured.items()
                if isinstance(tags, (list, tuple)) and str(protocol).lower() in PROTOCOLS
            }
            inbounds = {p: tags for p, tags in inbounds.items() if tags}
            if inbounds:
                return {p: self._proxy_settings(p) for p in inbounds}, inbounds
        available = [p for p, items in (await self._inbounds()).items() if items and p in PROTOCOLS]
        if not available:
            raise PanelError("the panel has no vmess/vless/trojan/shadowsocks inbounds")
        return {p: self._proxy_settings(p) for p in available}, None

    # ------------------------------------------------------------------ contract

    async def test_connection(self) -> None:
        data = self._expect(await self._call("GET", "/api/admin"), "read current admin")
        if isinstance(data, dict) and data.get("is_sudo") is False:
            logger.info("Panel #%s: Marzban account %r is not sudo", self.panel.id, data.get("username"))

    async def create_user(self, spec: VpnUserSpec) -> VpnUserInfo:
        proxies, inbounds = await self._proxies()
        payload: dict[str, Any] = {
            "username": spec.username,
            "proxies": proxies,
            "expire": to_unix(spec.expire_at) or None,
            "data_limit": spec.data_limit_bytes or None,
            "data_limit_reset_strategy": "no_reset",
            "status": "active",
        }
        if inbounds:
            payload["inbounds"] = inbounds
        if spec.note:
            payload["note"] = spec.note[:500]
        resp = await self._call("POST", "/api/user", json_body=payload)
        if resp.status == 409:
            raise UserExists(f"user {spec.username!r} already exists on the panel")
        return self._user_info(self._expect(resp, "create user", 200, 201))

    async def get_user(self, username: str, panel_ref: str | None = None) -> VpnUserInfo:
        resp = await self._call("GET", self._user_path(username))
        return self._user_info(self._check_user(resp, "get user", username))

    async def renew_user(
        self,
        username: str,
        *,
        data_limit_bytes: int | None,
        expire_at: datetime | None,
        reset_usage: bool = True,
        panel_ref: str | None = None,
    ) -> VpnUserInfo:
        if reset_usage:
            resp = await self._call("POST", self._user_path(username, "/reset"))
            self._check_user(resp, "reset usage", username)
        payload = {"data_limit": data_limit_bytes or 0, "expire": to_unix(expire_at), "status": "active"}
        resp = await self._call("PUT", self._user_path(username), json_body=payload)
        return self._user_info(self._check_user(resp, "renew user", username))

    async def delete_user(self, username: str, panel_ref: str | None = None) -> None:
        resp = await self._call("DELETE", self._user_path(username))
        if resp.status != 404:
            self._expect(resp, "delete user")

    async def set_user_enabled(self, username: str, enabled: bool, *, panel_ref: str | None = None) -> None:
        payload = {"status": "active" if enabled else "disabled"}
        resp = await self._call("PUT", self._user_path(username), json_body=payload)
        self._check_user(resp, "enable user" if enabled else "disable user", username)

    async def reset_user_traffic(self, username: str, *, panel_ref: str | None = None) -> VpnUserInfo:
        resp = await self._call("POST", self._user_path(username, "/reset"))
        return self._user_info(self._check_user(resp, "reset traffic", username))

    async def list_users(
        self, *, offset: int = 0, limit: int = 15, search: str = ""
    ) -> tuple[list[VpnUserInfo], int]:
        from urllib.parse import urlencode

        params: dict[str, Any] = {"offset": max(0, offset), "limit": max(1, min(limit, 100))}
        if search.strip():
            params["username"] = search.strip()
        data = self._expect(await self._call("GET", f"/api/users?{urlencode(params)}"), "list users")
        if not isinstance(data, dict):
            return [], 0
        raw_users = data.get("users") or []
        users = [self._user_info(u) for u in raw_users if isinstance(u, dict)]
        total = to_int(data.get("total")) if data.get("total") is not None else len(users)
        return users, total

    async def system_status(self) -> PanelStatus:
        data = self._expect(await self._call("GET", "/api/system"), "read system stats")
        if not isinstance(data, dict):
            raise PanelError("unexpected system payload from Marzban")
        status = PanelStatus(
            version=str(data["version"]) if data.get("version") else None,
            cpu_cores=to_int(data["cpu_cores"]) if data.get("cpu_cores") is not None else None,
            cpu_percent=float(data["cpu_usage"]) if data.get("cpu_usage") is not None else None,
            mem_used=to_int(data["mem_used"]) if data.get("mem_used") is not None else None,
            mem_total=to_int(data["mem_total"]) if data.get("mem_total") is not None else None,
            users_total=to_int(data["total_user"]) if data.get("total_user") is not None else None,
            users_active=to_int(data["users_active"]) if data.get("users_active") is not None else None,
            users_online=to_int(data["online_users"]) if data.get("online_users") is not None else None,
            traffic_up=to_int(data["incoming_bandwidth"]) if data.get("incoming_bandwidth") is not None else None,
            traffic_down=to_int(data["outgoing_bandwidth"]) if data.get("outgoing_bandwidth") is not None else None,
        )
        for key, label in (
            ("users_on_hold", "کاربران در انتظار اتصال"),
            ("users_limited", "کاربران با حجم تمام‌شده"),
            ("users_expired", "کاربران منقضی‌شده"),
            ("users_disabled", "کاربران غیرفعال"),
        ):
            if data.get(key) is not None:
                status.extra[label] = f"{to_int(data[key]):,}"
        try:  # core state is a nice-to-have: never fail the whole status screen for it
            core = await self._call("GET", "/api/core")
            core_data = core.json_or_none() if core.ok else None
            if isinstance(core_data, dict):
                status.core_running = bool(core_data.get("started"))
                if core_data.get("version"):
                    status.extra["نسخه Xray"] = str(core_data["version"])
        except PanelError as exc:
            logger.info("Panel #%s: core state unavailable: %s", self.panel.id, exc)
        return status

    async def list_inbounds(self, *, include_all: bool = False) -> list[InboundInfo]:
        result: list[InboundInfo] = []
        for protocol, items in (await self._inbounds()).items():
            for item in items:
                tag = str(item.get("tag") or "").strip()
                if not tag:
                    continue
                port = item.get("port")
                result.append(
                    InboundInfo(
                        id=tag,
                        name=tag,
                        protocol=str(item.get("protocol") or protocol),
                        port=int(port) if str(port).isdigit() else None,
                    )
                )
        return result

    async def create_admin(
        self,
        username: str,
        password: str,
        *,
        data_limit_bytes: int | None = None,
        users_limit: int | None = None,
        expire_at: datetime | None = None,
    ) -> AdminAccount:
        payload = {"username": username, "password": password, "is_sudo": False, "telegram_id": None,
                   "discord_webhook": None}
        resp = await self._call("POST", "/api/admin", json_body=payload)
        if resp.status == 409:
            raise UserExists(f"admin {username!r} already exists on the panel")
        self._expect(resp, "create admin", 200, 201)
        # Marzban has no per-admin traffic / user-count limits: they are not applied.
        return AdminAccount(username=username, password=password, login_url=self.dashboard_url())

    async def delete_admin(self, username: str) -> None:
        resp = await self._call("DELETE", f"/api/admin/{path_quote(username)}")
        if resp.status != 404:
            self._expect(resp, "delete admin")

    async def _count_users(self, admin: str, status: str | None = None) -> int | None:
        resp = await self._call("GET", "/api/users", params={"admin": admin, "status": status, "limit": 1})
        if not resp.ok:
            return None
        data = resp.json_or_none()
        return to_int(data.get("total")) if isinstance(data, dict) and "total" in data else None

    async def admin_usage(self, username: str) -> AdminUsage:
        # `GET /api/admin/usage/{username}` = traffic of the admin's users; Marzban has no admin limits.
        resp = await self._call("GET", f"/api/admin/usage/{path_quote(username)}")
        if resp.status == 404:
            raise UserNotFound(f"admin {username!r} not found on the panel")
        used = self._expect(resp, "admin usage")
        return AdminUsage(
            used_bytes=to_int(used),
            users_total=await self._count_users(username),
            users_active=await self._count_users(username, "active"),
        )
