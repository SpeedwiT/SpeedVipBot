"""Pasarguard panel client (https://github.com/PasarGuard/panel, REST API under `/api`).

API used (works with Pasarguard v1 - v5):
  * `POST /api/admin/token` (form username/password) -> `{"access_token": JWT}`. A configured `api_token`
    is sent as `X-Api-Key` when it is a Pasarguard API key (`pg_key_...`), otherwise as a bearer token.
  * `POST /api/user` (409 = exists; `group_ids` is required), `GET|PUT|DELETE /api/user/{username}`,
    `POST /api/user/{username}/reset`. `expire` is sent as unix seconds and returned as an ISO datetime,
    `data_limit` is bytes (0/None = unlimited), `hwid_limit` = device limit, `subscription_url` may be relative.
  * `GET /api/groups` -> `{"groups": [{id, name, inbound_tags, is_disabled}]}`; `GET /api/system`;
    `GET /api/nodes` (node connection state, best effort).
  * Admins: v5+ (RBAC) `POST /api/admin` with `role_id` (the built-in non-owner "operator" role, or
    `options.admin_role_id`), `data_limit` and `permission_overrides.max_users`; older versions with
    `is_sudo: false` (no limits). `DELETE /api/admin/{username}`. Pasarguard enforces strong admin
    passwords (12+ chars, 2 digits, 2 upper, 2 lower, 1 symbol) and reports violations as HTTP 422.

Panel options: `verify_ssl` (default true), `group_ids` (default: every enabled group), `admin_role_id`,
`dashboard_path` (default `/dashboard/`). `panel_ref` = the Pasarguard user id (informational; calls use
the username).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.db.enums import PanelType
from app.services.panels._common import (
    BearerPanelClient,
    Response,
    absolute_url,
    int_list,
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

OPERATOR_ROLE = "operator"


def _opt_int(data: dict[str, Any], key: str) -> int | None:
    return to_int(data[key]) if data.get(key) is not None else None


@register(PanelType.PASARGUARD.value)
class PasarguardClient(BearerPanelClient):
    # ------------------------------------------------------------------ helpers

    def _api_token_headers(self, token: str) -> dict[str, str]:
        if token.startswith("pg_key_"):
            return {"X-Api-Key": token}
        return {"Authorization": f"Bearer {token}"}

    def _user_info(self, data: Any) -> VpnUserInfo:
        if not isinstance(data, dict) or not data.get("username"):
            raise PanelError("unexpected user payload from Pasarguard")
        links = data.get("links") or []
        return VpnUserInfo(
            username=str(data["username"]),
            status=normalize_status(data.get("status")),
            used_bytes=max(to_int(data.get("used_traffic")), 0),
            data_limit_bytes=limit_or_none(data.get("data_limit")),
            expire_at=parse_datetime(data.get("expire")),
            sub_url=absolute_url(data.get("subscription_url"), self.panel),
            links=[str(link) for link in links if link] if isinstance(links, list) else [],
            panel_ref=str(data["id"]) if data.get("id") is not None else None,
            online_at=parse_datetime(data.get("online_at")),
        )

    def _user_path(self, username: str, suffix: str = "") -> str:
        return f"/api/user/{path_quote(username)}{suffix}"

    def _check_user(self, resp: Response, action: str, username: str) -> Any:
        if resp.status == 404:
            raise UserNotFound(f"user {username!r} not found on the panel")
        return self._expect(resp, action)

    async def _groups(self) -> list[dict[str, Any]]:
        resp = await self._call("GET", "/api/groups")
        if resp.status == 403:
            # Non-superadmin / reseller accounts lack groups.read, but can read /api/groups/simple.
            resp = await self._call("GET", "/api/groups/simple")
        data = self._expect(resp, "list groups")
        groups = data.get("groups") if isinstance(data, dict) else data
        if not isinstance(groups, list):
            raise PanelError("unexpected groups payload from Pasarguard")
        return [g for g in groups if isinstance(g, dict) and g.get("id") is not None]

    async def _group_ids(self) -> list[int]:
        configured = int_list(self.options.get("group_ids"))
        if configured:
            return configured
        ids = [to_int(g["id"]) for g in await self._groups() if not g.get("is_disabled")]
        if not ids:
            raise PanelError("the panel has no enabled groups to put users in")
        return ids

    async def _operator_role_id(self) -> int | None:
        """Role for reseller admins on RBAC panels (v5+); None on older panels (no roles API)."""
        configured = self.options.get("admin_role_id")
        resp = await self._call("GET", "/api/admin-roles/simple")
        if resp.status in (404, 405):
            return None
        if configured not in (None, ""):
            return to_int(configured)
        data = self._expect(resp, "list admin roles")
        roles = data.get("roles") if isinstance(data, dict) else None
        for role in roles or []:
            if isinstance(role, dict) and str(role.get("name", "")).lower() == OPERATOR_ROLE and not role.get("is_owner"):
                return to_int(role.get("id"))
        raise PanelError("no 'operator' admin role on the panel; set options.admin_role_id")

    # ------------------------------------------------------------------ contract

    async def test_connection(self) -> None:
        self._expect(await self._call("GET", "/api/admin"), "read current admin")

    async def create_user(self, spec: VpnUserSpec) -> VpnUserInfo:
        payload: dict[str, Any] = {
            "username": spec.username,
            "status": "active",
            "expire": to_unix(spec.expire_at) or None,
            "data_limit": spec.data_limit_bytes or None,
            "data_limit_reset_strategy": "no_reset",
            "group_ids": await self._group_ids(),
        }
        if spec.user_limit > 0:
            payload["hwid_limit"] = spec.user_limit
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
            raise PanelError("unexpected system payload from Pasarguard")
        status = PanelStatus(
            version=str(data["version"]) if data.get("version") else None,
            cpu_cores=_opt_int(data, "cpu_cores"),
            cpu_percent=float(data["cpu_usage"]) if data.get("cpu_usage") is not None else None,
            mem_used=_opt_int(data, "mem_used"),
            mem_total=_opt_int(data, "mem_total"),
            disk_used=_opt_int(data, "disk_used"),
            disk_total=_opt_int(data, "disk_total"),
            uptime_seconds=_opt_int(data, "uptime_seconds"),
            users_total=_opt_int(data, "total_user"),
            users_active=_opt_int(data, "active_users"),
            users_online=_opt_int(data, "online_users"),
            traffic_up=_opt_int(data, "incoming_bandwidth"),
            traffic_down=_opt_int(data, "outgoing_bandwidth"),
        )
        for key, label in (
            ("on_hold_users", "کاربران در انتظار اتصال"),
            ("limited_users", "کاربران با حجم تمام‌شده"),
            ("expired_users", "کاربران منقضی‌شده"),
            ("disabled_users", "کاربران غیرفعال"),
        ):
            if data.get(key) is not None:
                status.extra[label] = f"{to_int(data[key]):,}"
        try:  # node health is a nice-to-have: never fail the whole status screen for it
            resp = await self._call("GET", "/api/nodes")
            nodes_data = resp.json_or_none() if resp.ok else None
            nodes = nodes_data.get("nodes") if isinstance(nodes_data, dict) else None
            if isinstance(nodes, list):
                active = [n for n in nodes if isinstance(n, dict) and n.get("status") != "disabled"]
                connected = [n for n in active if n.get("status") == "connected"]
                status.core_running = bool(connected)
                status.extra["نودهای متصل"] = f"{len(connected)} از {len(active)}"
                versions = sorted({str(n["xray_version"]) for n in connected if n.get("xray_version")})
                if versions:
                    status.extra["نسخه Xray"] = "، ".join(versions)
        except PanelError as exc:
            logger.info("Panel #%s: node state unavailable: %s", self.panel.id, exc)
        return status

    async def list_inbounds(self, *, include_all: bool = False) -> list[InboundInfo]:
        return [
            InboundInfo(id=str(to_int(g["id"])), name=str(g.get("name") or f"group {g['id']}"))
            for g in await self._groups()
            if not g.get("is_disabled")
        ]

    async def create_admin(
        self,
        username: str,
        password: str,
        *,
        data_limit_bytes: int | None = None,
        users_limit: int | None = None,
        expire_at: datetime | None = None,
    ) -> AdminAccount:
        role_id = await self._operator_role_id()
        payload: dict[str, Any] = {"username": username, "password": password}
        if role_id is None:  # pre-RBAC Pasarguard: no per-admin limits
            payload["is_sudo"] = False
            data_limit_bytes = users_limit = None
        else:
            payload["role_id"] = role_id
            payload["data_limit"] = data_limit_bytes or None
            if users_limit:
                payload["permission_overrides"] = {"max_users": users_limit}
        resp = await self._call("POST", "/api/admin", json_body=payload)
        if resp.status == 409:
            raise UserExists(f"admin {username!r} already exists on the panel")
        self._expect(resp, "create admin", 200, 201)
        return AdminAccount(
            username=username,
            password=password,
            login_url=self.dashboard_url(),
            data_limit_bytes=data_limit_bytes or None,
            users_limit=users_limit or None,
        )

    async def delete_admin(self, username: str) -> None:
        resp = await self._call("DELETE", f"/api/admin/{path_quote(username)}")
        if resp.status != 404:
            self._expect(resp, "delete admin")

    async def admin_usage(self, username: str) -> AdminUsage:
        # `GET /api/admins?username=` -> {"admins": [{total_users, used_traffic, data_limit, status,
        # permission_overrides: {max_users}}]}; active users from `GET /api/users?admin=&status=active`.
        resp = await self._call("GET", "/api/admins", params={"username": username, "limit": 20})
        data = self._expect(resp, "list admins")
        rows = data.get("admins") if isinstance(data, dict) else data
        row = next(
            (r for r in rows or [] if isinstance(r, dict) and str(r.get("username") or "").lower() == username.lower()),
            None,
        )
        if row is None:
            raise UserNotFound(f"admin {username!r} not found on the panel")
        overrides = row.get("permission_overrides") if isinstance(row.get("permission_overrides"), dict) else {}
        role = row.get("role") if isinstance(row.get("role"), dict) else {}
        role_limits = role.get("limits") if isinstance(role.get("limits"), dict) else {}
        max_users = to_int(overrides.get("max_users") or role_limits.get("max_users")) or None
        active: int | None = None
        users = await self._call("GET", "/api/users", params={"admin": username, "status": "active", "limit": 1})
        if users.ok and isinstance(users.json_or_none(), dict):
            active = to_int(users.json_or_none().get("total"))
        return AdminUsage(
            used_bytes=to_int(row.get("used_traffic")),
            data_limit_bytes=to_int(row.get("data_limit")) or None,
            users_total=to_int(row.get("total_users")),
            users_active=active,
            users_limit=max_users,
            disabled=str(row.get("status") or "") == "disabled" or bool(row.get("is_disabled")),
        )
