"""Fake Marzban / Pasarguard / 3x-ui servers (aiohttp) emulating the real APIs for the panel client tests.

They validate requests like the real panels do (auth, field names and types, unique usernames/emails,
CSRF on 3x-ui v3) and record every request in `fake.calls` as (method, path, body).
No tests live here; the test modules import these fakes.
"""

from __future__ import annotations

import base64
import json
import re
import secrets
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer

Call = tuple[str, str, Any]
BODY = web.RequestKey("body", object)


def fake_jwt(subject: str, ttl: int = 86400) -> str:
    def enc(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"{enc({'alg': 'HS256'})}.{enc({'sub': subject, 'exp': int(time.time()) + ttl})}.{secrets.token_hex(8)}"


def unprocessable(field: str, msg: str) -> web.Response:
    return web.json_response({"detail": [{"loc": ["body", field], "msg": msg, "type": "value_error"}]}, status=422)


class FakeBase:
    """Request log, one-shot failure injection and server lifecycle shared by the fakes."""

    def __init__(self) -> None:
        self.calls: list[Call] = []
        self.failures: dict[tuple[str, str], tuple[int, bytes, str]] = {}
        self.delay: float = 0.0
        self.web = web.Application(middlewares=[self._middleware])
        self.server: TestServer | None = None

    def fail_once(self, method: str, path: str, status: int, body: bytes | str = b"", content_type: str = "text/plain"):
        self.failures[(method, path)] = (status, body.encode() if isinstance(body, str) else body, content_type)

    def paths(self, method: str | None = None) -> list[str]:
        return [p for m, p, _ in self.calls if method is None or m == method]

    def bodies(self, method: str, path: str) -> list[Any]:
        return [b for m, p, b in self.calls if m == method and p == path]

    def strip(self, path: str) -> str:
        return path

    @web.middleware
    async def _middleware(self, request: web.Request, handler):
        body: Any = None
        if request.can_read_body:
            raw = await request.read()
            if request.content_type == "application/json":
                body = json.loads(raw or b"null")
            elif request.content_type == "application/x-www-form-urlencoded":
                body = dict(await request.post())
            else:
                body = raw
        path = self.strip(request.path)
        self.calls.append((request.method, path, body))
        request[BODY] = body
        failure = self.failures.pop((request.method, path), None)
        if failure:
            status, payload, content_type = failure
            return web.Response(status=status, body=payload, content_type=content_type)
        if self.delay:
            import asyncio

            await asyncio.sleep(self.delay)
        return await handler(request)

    async def start(self, **kwargs: Any) -> str:
        self.server = TestServer(self.web)
        await self.server.start_server(**kwargs)
        scheme = "https" if kwargs.get("ssl") else "http"
        self.url = f"{scheme}://{self.server.host}:{self.server.port}"
        return self.url

    async def close(self) -> None:
        if self.server is not None:
            await self.server.close()


# ===================================================================================== Marzban


class FakeMarzban(FakeBase):
    USERNAME_RE = re.compile(r"^(?=\w{3,32}\b)[a-zA-Z0-9-_@.]+(?:_[a-zA-Z0-9-_@.]+)*$")

    def __init__(self, *, username: str = "admin", password: str = "secret", sub_prefix: str = "") -> None:
        super().__init__()
        self.credentials = {username: password}
        self.static_tokens: set[str] = set()
        self.tokens: set[str] = set()
        self.logins = 0
        self.sub_prefix = sub_prefix
        self.users: dict[str, dict[str, Any]] = {}
        self.admins: dict[str, dict[str, Any]] = {}
        self.admin_traffic: dict[str, int] = {}  # admin -> traffic of its users
        self.owned: dict[str, tuple[str, str]] = {}  # user -> (admin, status) for the users list filters
        self.inbounds: dict[str, list[dict[str, Any]]] = {
            "vmess": [{"tag": "VMess TCP", "protocol": "vmess", "network": "tcp", "tls": "none", "port": 8081}],
            "vless": [
                {"tag": "VLESS TCP REALITY", "protocol": "vless", "network": "tcp", "tls": "reality", "port": 443},
                {"tag": "VLESS WS", "protocol": "vless", "network": "ws", "tls": "none", "port": ""},
            ],
            "trojan": [{"tag": "Trojan WS", "protocol": "trojan", "network": "ws", "tls": "tls", "port": 2083}],
            "shadowsocks": [],
        }
        self.core = {"version": "1.8.24", "started": True, "logs_websocket": "/api/core/logs"}
        r = self.web.router
        r.add_post("/api/admin/token", self.token)
        r.add_get("/api/admin", self.current_admin)
        r.add_post("/api/admin", self.create_admin)
        r.add_delete("/api/admin/{username}", self.delete_admin)
        r.add_get("/api/admin/usage/{username}", self.admin_usage)
        r.add_get("/api/users", self.list_users)
        r.add_post("/api/user", self.create_user)
        r.add_get("/api/user/{username}", self.get_user)
        r.add_put("/api/user/{username}", self.modify_user)
        r.add_delete("/api/user/{username}", self.delete_user)
        r.add_post("/api/user/{username}/reset", self.reset_user)
        r.add_get("/api/inbounds", self.list_inbounds)
        r.add_get("/api/system", self.system)
        r.add_get("/api/core", self.core_stats)

    # ---- auth
    def expire_tokens(self) -> None:
        self.tokens.clear()

    def authorized(self, request: web.Request) -> bool:
        header = request.headers.get("Authorization", "")
        token = header.removeprefix("Bearer ").strip() if header.startswith("Bearer ") else ""
        return token in self.tokens or token in self.static_tokens

    def unauthorized(self) -> web.Response:
        return web.json_response({"detail": "Could not validate credentials"}, status=401,
                                 headers={"WWW-Authenticate": "Bearer"})

    async def token(self, request: web.Request) -> web.Response:
        form = request[BODY] or {}
        if not isinstance(form, dict) or "username" not in form or "password" not in form:
            return unprocessable("username", "Field required")
        if self.credentials.get(form["username"]) != form["password"]:
            return web.json_response({"detail": "Incorrect username or password"}, status=401)
        self.logins += 1
        token = fake_jwt(form["username"])
        self.tokens.add(token)
        return web.json_response({"access_token": token, "token_type": "bearer"})

    async def current_admin(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        return web.json_response({"username": "admin", "is_sudo": True, "telegram_id": None, "users_usage": 0})

    # ---- users
    def response(self, user: dict[str, Any]) -> dict[str, Any]:
        token = f"tok_{user['username']}"
        sub = f"{self.sub_prefix}/sub/{token}" if self.sub_prefix else f"/sub/{token}"
        return {
            **user,
            "links": [f"{p}://{user['username']}@example.com:443" for p in user["proxies"]],
            "subscription_url": sub,
            "excluded_inbounds": {},
            "admin": {"username": "admin", "is_sudo": True},
        }

    def tags(self) -> set[str]:
        return {i["tag"] for items in self.inbounds.values() for i in items}

    async def create_user(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        body = request[BODY]
        if not isinstance(body, dict):
            return unprocessable("body", "Input should be a valid dictionary")
        username = body.get("username")
        if not isinstance(username, str) or not self.USERNAME_RE.match(username):
            return unprocessable("username", "Value error, Username only can be 3 to 32 characters")
        proxies = body.get("proxies")
        if not isinstance(proxies, dict) or not proxies:
            return unprocessable("proxies", "Value error, Each user needs at least one proxy")
        for protocol, settings in proxies.items():
            if protocol not in self.inbounds or not isinstance(settings, dict):
                return unprocessable("proxies", f"Input should be 'vmess', 'vless', 'trojan' or 'shadowsocks'")
            if not self.inbounds[protocol]:
                return web.json_response({"detail": f"Protocol {protocol} is disabled on your server"}, status=400)
        inbounds = body.get("inbounds") or {}
        for protocol, tags in inbounds.items():
            for tag in tags:
                if tag not in self.tags():
                    return unprocessable("inbounds", f"Value error, Inbound {tag} doesn't exist")
        for key in ("expire", "data_limit"):
            if body.get(key) is not None and (not isinstance(body[key], int) or body[key] < 0):
                return unprocessable(key, "Input should be a valid integer")
        if username in self.users:
            return web.json_response({"detail": "User already exists"}, status=409)
        user = {
            "username": username,
            "status": body.get("status") or "active",
            "used_traffic": 0,
            "lifetime_used_traffic": 0,
            "created_at": datetime.now(UTC).replace(tzinfo=None).isoformat(),
            "proxies": {p: {"id": str(uuid.uuid4()), **s} for p, s in proxies.items()},
            "inbounds": {p: inbounds.get(p) or [i["tag"] for i in self.inbounds[p]] for p in proxies},
            "expire": body.get("expire") or None,
            "data_limit": body.get("data_limit") or None,
            "data_limit_reset_strategy": body.get("data_limit_reset_strategy", "no_reset"),
            "note": body.get("note"),
            "online_at": None,
            "on_hold_expire_duration": None,
            "on_hold_timeout": None,
            "next_plan": None,
        }
        self.users[username] = user
        return web.json_response(self.response(user))

    def lookup(self, request: web.Request) -> dict[str, Any] | web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        user = self.users.get(request.match_info["username"])
        if user is None:
            return web.json_response({"detail": "User not found"}, status=404)
        return user

    async def get_user(self, request: web.Request) -> web.Response:
        user = self.lookup(request)
        return user if isinstance(user, web.Response) else web.json_response(self.response(user))

    async def modify_user(self, request: web.Request) -> web.Response:
        user = self.lookup(request)
        if isinstance(user, web.Response):
            return user
        body = request[BODY] or {}
        if body.get("status") not in (None, "active", "disabled", "on_hold"):
            return unprocessable("status", "Input should be 'active', 'disabled' or 'on_hold'")
        if body.get("status") is not None:
            user["status"] = body["status"]
        if body.get("data_limit") is not None:  # crud.update_user
            user["data_limit"] = body["data_limit"] or None
            if user["status"] not in ("expired", "disabled"):
                if not user["data_limit"] or user["used_traffic"] < user["data_limit"]:
                    if user["status"] != "on_hold":
                        user["status"] = "active"
                else:
                    user["status"] = "limited"
        if body.get("expire") is not None:
            user["expire"] = body["expire"] or None
            if user["status"] in ("active", "expired"):
                user["status"] = "active" if not user["expire"] or user["expire"] > time.time() else "expired"
        return web.json_response(self.response(user))

    async def delete_user(self, request: web.Request) -> web.Response:
        user = self.lookup(request)
        if isinstance(user, web.Response):
            return user
        del self.users[user["username"]]
        return web.json_response({"detail": "User successfully deleted"})

    async def reset_user(self, request: web.Request) -> web.Response:
        user = self.lookup(request)
        if isinstance(user, web.Response):
            return user
        user["used_traffic"] = 0
        if user["status"] not in ("expired",):
            user["status"] = "active"
        return web.json_response(self.response(user))

    # ---- system / admins
    async def list_inbounds(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        return web.json_response(self.inbounds)

    async def system(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        return web.json_response({
            "version": "0.8.4", "mem_total": 4_000_000_000, "mem_used": 1_500_000_000, "cpu_cores": 4,
            "cpu_usage": 12.5, "total_user": 120, "online_users": 33, "users_active": 100, "users_on_hold": 5,
            "users_disabled": 3, "users_expired": 7, "users_limited": 5, "incoming_bandwidth": 9_000_000_000,
            "outgoing_bandwidth": 80_000_000_000, "incoming_bandwidth_speed": 1000, "outgoing_bandwidth_speed": 2000,
        })

    async def core_stats(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        return web.json_response(self.core)

    async def create_admin(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        body = request[BODY] or {}
        for key in ("username", "password", "is_sudo"):
            if key not in body:
                return unprocessable(key, "Field required")
        if body["username"] in self.admins or body["username"] in self.credentials:
            return web.json_response({"detail": "Admin already exists"}, status=409)
        self.admins[body["username"]] = body
        return web.json_response({"username": body["username"], "is_sudo": body["is_sudo"], "telegram_id": None,
                                  "discord_webhook": None, "users_usage": 0})

    async def delete_admin(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        if self.admins.pop(request.match_info["username"], None) is None:
            return web.json_response({"detail": "Admin not found"}, status=404)
        return web.json_response({"detail": "Admin removed successfully"})

    def owned_count(self, admin: str, status: str | None = None) -> int:
        return sum(1 for owner, state in self.owned.values() if owner == admin and (status is None or state == status))

    async def admin_usage(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        username = request.match_info["username"]
        if username not in self.admins:
            return web.json_response({"detail": "Admin not found"}, status=404)
        return web.json_response(self.admin_traffic.get(username, 0))

    async def list_users(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        admin = request.query.get("admin", "")
        total = self.owned_count(admin, request.query.get("status"))
        return web.json_response({"users": [], "total": total})


# ===================================================================================== Pasarguard


class FakePasarguard(FakeMarzban):
    PASSWORD_RULES = (
        (lambda p: len(p) >= 12, "Password must be at least 12 characters long"),
        (lambda p: len(re.findall(r"\d", p)) >= 2, "Password must contain at least 2 digits"),
        (lambda p: len(re.findall(r"[A-Z]", p)) >= 2, "Password must contain at least 2 uppercase letters"),
        (lambda p: len(re.findall(r"[a-z]", p)) >= 2, "Password must contain at least 2 lowercase letters"),
        (lambda p: re.search(r"[!@#$%^&*()\-_=+\[\]{}|;:,.<>?/~`]", p), "Password must contain at least one special character"),
    )

    def __init__(self, *, rbac: bool = True, **kwargs: Any) -> None:
        self.rbac = rbac
        self.api_keys: set[str] = set()
        self.groups = [
            {"id": 1, "name": "germany", "inbound_tags": ["VLESS TCP REALITY"], "is_disabled": False, "total_users": 4},
            {"id": 2, "name": "netherlands", "inbound_tags": ["VMess TCP"], "is_disabled": False, "total_users": 0},
            {"id": 3, "name": "oldgroup", "inbound_tags": ["Trojan WS"], "is_disabled": True, "total_users": 0},
        ]
        self.roles = [
            {"id": 1, "name": "owner", "is_owner": True},
            {"id": 2, "name": "administrator", "is_owner": False},
            {"id": 3, "name": "operator", "is_owner": False},
        ]
        self.nodes = [
            {"id": 1, "name": "de-1", "status": "connected", "xray_version": "25.9.11"},
            {"id": 2, "name": "nl-1", "status": "error", "xray_version": None},
            {"id": 3, "name": "old", "status": "disabled", "xray_version": None},
        ]
        self.next_id = 1
        super().__init__(**kwargs)
        r = self.web.router
        r.add_get("/api/groups", self.list_groups)
        r.add_get("/api/nodes", self.list_nodes)
        r.add_get("/api/admins", self.list_admins)
        if rbac:
            r.add_get("/api/admin-roles/simple", self.list_roles)

    def authorized(self, request: web.Request) -> bool:
        key = request.headers.get("X-Api-Key")
        if key is not None:
            return key in self.api_keys
        return super().authorized(request)

    def response(self, user: dict[str, Any]) -> dict[str, Any]:
        expire = user["expire"]
        return {
            **{k: v for k, v in user.items() if k not in ("proxies", "inbounds")},
            "expire": datetime.fromtimestamp(expire, UTC).isoformat().replace("+00:00", "Z") if expire else None,
            "subscription_url": f"{self.sub_prefix}/sub/tok_{user['username']}",
            "proxy_settings": {"vless": {"id": str(uuid.uuid4())}},
            "admin": {"id": 1, "username": "admin"},
        }

    async def create_user(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        body = request[BODY]
        username = body.get("username")
        if not isinstance(username, str) or not 3 <= len(username) <= 128:
            return unprocessable("username", "Value error, Username only can be 3 to 128 characters.")
        group_ids = body.get("group_ids")
        if not group_ids:
            return unprocessable("group_ids", "Value error, you must select at least one group")
        known = {g["id"] for g in self.groups}
        if any(g not in known for g in group_ids):
            return web.json_response({"detail": "Group not found"}, status=404)
        expire = body.get("expire")
        if expire is not None and not isinstance(expire, (int, str)):
            return unprocessable("expire", "input can be datetime or timestamp")
        if username in self.users:
            return web.json_response({"detail": "User already exists"}, status=409)
        user = {
            "id": self.next_id,
            "username": username,
            "status": body.get("status") or "active",
            "used_traffic": 0,
            "lifetime_used_traffic": 0,
            "created_at": datetime.now(UTC).isoformat(),
            "expire": int(expire) if expire else None,
            "data_limit": body.get("data_limit") or None,
            "data_limit_reset_strategy": body.get("data_limit_reset_strategy") or "no_reset",
            "group_ids": group_ids,
            "hwid_limit": body.get("hwid_limit"),
            "note": body.get("note"),
            "online_at": "2026-10-20T08:30:00Z",
            "proxies": {},
        }
        self.next_id += 1
        self.users[username] = user
        return web.json_response(self.response(user), status=201)

    async def delete_user(self, request: web.Request) -> web.Response:
        user = self.lookup(request)
        if isinstance(user, web.Response):
            return user
        del self.users[user["username"]]
        return web.Response(status=204)

    async def list_groups(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        return web.json_response({"groups": self.groups, "total": len(self.groups)})

    async def list_nodes(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        return web.json_response({"nodes": self.nodes, "total": len(self.nodes)})

    async def list_roles(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        return web.json_response({"roles": self.roles, "total": len(self.roles)})

    async def system(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        return web.json_response({
            "version": "5.4.0", "uptime_seconds": 86_400 * 3, "mem_total": 8_000_000_000, "mem_used": 2_000_000_000,
            "disk_total": 100_000_000_000, "disk_used": 25_000_000_000, "cpu_cores": 2, "cpu_usage": 7.25,
            "total_user": 50, "online_users": 9, "active_users": 40, "on_hold_users": 2, "disabled_users": 1,
            "expired_users": 4, "limited_users": 3, "incoming_bandwidth": 1_000, "outgoing_bandwidth": 2_000,
        })

    async def list_admins(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        wanted = request.query.get("username", "").lower()
        rows = [
            {
                "id": n, "username": name, "total_users": self.owned_count(name),
                "used_traffic": self.admin_traffic.get(name, 0), "data_limit": body.get("data_limit"),
                "status": body.get("status", "active"), "permission_overrides": body.get("permission_overrides"),
            }
            for n, (name, body) in enumerate(self.admins.items(), 1)
            if wanted in name.lower()
        ]
        return web.json_response({"admins": rows, "total": len(rows), "active": len(rows), "disabled": 0, "limited": 0})

    async def create_admin(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        body = request[BODY] or {}
        required = ("username", "password", "role_id") if self.rbac else ("username", "password", "is_sudo")
        for key in required:
            if key not in body:
                return unprocessable(key, "Field required")
        errors = [msg for rule, msg in self.PASSWORD_RULES if not rule(body["password"])]
        if errors:
            return unprocessable("password", "Value error, " + "; ".join(errors))
        if self.rbac and body["role_id"] == 1:
            return web.json_response({"detail": "Owner role cannot be assigned via this endpoint."}, status=403)
        if body["username"] in self.admins or body["username"] in self.credentials:
            return web.json_response({"detail": "Admin already exists"}, status=409)
        self.admins[body["username"]] = body
        return web.json_response({"id": 9, "username": body["username"], "data_limit": body.get("data_limit")},
                                 status=201)

    async def delete_admin(self, request: web.Request) -> web.Response:
        if not self.authorized(request):
            return self.unauthorized()
        if self.admins.pop(request.match_info["username"], None) is None:
            return web.json_response({"detail": "Admin not found"}, status=404)
        return web.Response(status=204)


# ===================================================================================== 3x-ui

ClientDict = dict[str, Any]
STR_FIELDS = {"id", "email", "subId", "password", "auth", "flow", "security", "group", "comment", "trafficReset",
              "secret", "adTag", "method"}
INT_FIELDS = {"limitIp", "limitHwid", "totalGB", "expiryTime", "tgId", "reset", "resetDay", "resetWeekday",
              "resetMax", "trafficResetDay"}


def go_type_error(client: ClientDict) -> str | None:
    """Mimic Go's json.Unmarshal into model.Client: wrong JSON types are errors."""
    for key, value in client.items():
        if key in STR_FIELDS and not isinstance(value, str):
            return f"json: cannot unmarshal {type(value).__name__} into Go struct field Client.{key} of type string"
        if key in INT_FIELDS and (not isinstance(value, int) or isinstance(value, bool)):
            return f"json: cannot unmarshal {type(value).__name__} into Go struct field Client.{key} of type int64"
        if key == "enable" and not isinstance(value, bool):
            return "json: cannot unmarshal into Go struct field Client.enable of type bool"
        if key in ("reverse", "allowedIPs") and not isinstance(value, (dict, list)):
            return f"json: cannot unmarshal string into Go struct field Client.{key}"
    return None


class FakeXui(FakeBase):
    """3x-ui: `mode="classic"` = v2.8 (no CSRF, unauthenticated API -> 404, clients inside inbounds);
    `mode="modern"` = v3.10 (CSRF, XHR -> 401, `/panel/api/clients/*`)."""

    COOKIE = "3x-ui"

    def __init__(
        self,
        *,
        mode: str = "classic",
        base_path: str = "/secretpath",
        username: str = "admin",
        password: str = "secret",
        status_route: bool = True,
    ) -> None:
        super().__init__()
        self.mode = mode
        self.base_path = base_path.rstrip("/")
        self.credentials = (username, password)
        self.sessions: dict[str, dict[str, Any]] = {}
        self.api_tokens: set[str] = set()
        self.logins = 0
        self.online: list[str] = []
        self.fail_add_for: set[int] = set()  # classic addClient fails for these inbound ids
        self.inbounds: dict[int, dict[str, Any]] = {}
        self.records: dict[str, dict[str, Any]] = {}  # modern: email -> client record
        # subscription settings (/panel/api/setting/* on v3, /panel/setting/* on v2); None -> 404 (very old panels)
        self.default_settings: dict[str, Any] | None = None
        self.all_settings: dict[str, Any] | None = None
        self.status = {
            "cpu": 23.5, "cpuCores": 2, "logicalPro": 4, "cpuSpeedMhz": 2400,
            "mem": {"current": 1_073_741_824, "total": 4_294_967_296},
            "swap": {"current": 0, "total": 0},
            "disk": {"current": 10_000_000_000, "total": 50_000_000_000},
            "xray": {"state": "running", "errorMsg": "", "version": "25.10.15"},
            "uptime": 7200, "loads": [0.5, 0.25, 0.1], "tcpCount": 120, "udpCount": 7,
            "netIO": {"up": 100, "down": 200}, "netTraffic": {"sent": 5_000_000, "recv": 9_000_000},
            "publicIP": {"ipv4": "1.2.3.4", "ipv6": ""}, "appStats": {"threads": 10, "mem": 100, "uptime": 7000},
        }
        if mode == "modern":
            self.status["panelVersion"] = "3.10.2"
        self.add_inbound(1, "vless", 443, "Germany Reality", clients=[{"id": str(uuid.uuid4()), "email": "seed1",
                         "flow": "xtls-rprx-vision", "enable": True, "subId": "seedsub1"}])
        self.add_inbound(2, "trojan", 8443, "Trojan TLS", clients=[{"password": "seedpw", "email": "seed2",
                         "enable": True, "subId": "seedsub2"}])
        self.add_inbound(3, "shadowsocks", 9000, "SS 2022", method="2022-blake3-aes-256-gcm",
                         clients=[{"password": "x" * 44, "email": "seed3", "enable": True, "method": ""}])
        self.add_inbound(4, "mixed", 1080, "Local socks", clients=None)
        self.add_inbound(5, "vmess", 8080, "VMess WS", clients=[{"id": str(uuid.uuid4()), "email": "seed5",
                         "enable": True, "subId": "seedsub5"}])

        r = self.web.router
        b = self.base_path
        r.add_post(f"{b}/login", self.login)
        r.add_get(f"{b}/panel/api/inbounds/list", self.list_inbounds)
        # 3x-ui v3 moved the settings under the API; v2 serves them under /panel/setting
        settings = f"{b}/panel/api/setting" if mode == "modern" else f"{b}/panel/setting"
        r.add_post(f"{settings}/defaultSettings", self.setting_defaults)
        r.add_post(f"{settings}/all", self.setting_all)
        if status_route:
            r.add_get(f"{b}/panel/api/server/status", self.server_status)
        if mode == "classic":
            r.add_post(f"{b}/server/status", self.server_status)
            r.add_post(f"{b}/panel/api/inbounds/addClient", self.add_client)
            r.add_post(f"{b}/panel/api/inbounds/updateClient/{{cid}}", self.update_client)
            r.add_post(f"{b}/panel/api/inbounds/{{id}}/delClient/{{cid}}", self.del_client)
            r.add_post(f"{b}/panel/api/inbounds/{{id}}/resetClientTraffic/{{email}}", self.reset_traffic)
            r.add_post(f"{b}/panel/api/inbounds/onlines", self.onlines)
        else:
            r.add_get(f"{b}/csrf-token", self.csrf_token)
            r.add_get(f"{b}/panel/api/clients/get/{{email}}", self.m_get)
            r.add_get(f"{b}/panel/api/clients/traffic/{{email}}", self.m_traffic)
            r.add_get(f"{b}/panel/api/clients/links/{{email}}", self.m_links)
            r.add_post(f"{b}/panel/api/clients/add", self.m_add)
            r.add_post(f"{b}/panel/api/clients/update/{{email}}", self.m_update)
            r.add_post(f"{b}/panel/api/clients/del/{{email}}", self.m_del)
            r.add_post(f"{b}/panel/api/clients/resetTraffic/{{email}}", self.m_reset)
            r.add_post(f"{b}/panel/api/clients/onlines", self.onlines)

    def strip(self, path: str) -> str:
        return path[len(self.base_path):] if path.startswith(self.base_path) else path

    # ---- data helpers
    def add_inbound(self, iid: int, protocol: str, port: int, remark: str, *, clients: list[ClientDict] | None,
                    method: str = "") -> None:
        settings: dict[str, Any] = {"decryption": "none"} if protocol == "vless" else {}
        if method:
            settings["method"] = method
        if clients is not None:
            settings["clients"] = [{"limitIp": 0, "totalGB": 0, "expiryTime": 0, "tgId": 0, "reset": 0, **c}
                                   for c in clients]
        self.inbounds[iid] = {
            "id": iid, "up": 0, "down": 0, "total": 0, "remark": remark, "enable": True, "expiryTime": 0,
            "listen": "", "port": port, "protocol": protocol, "settings": settings, "tag": f"inbound-{port}",
            "streamSettings": "{}", "sniffing": "{}",
            "clientStats": [self.new_stat(iid, c) for c in clients or []],
        }

    @staticmethod
    def new_stat(iid: int, client: ClientDict) -> dict[str, Any]:
        return {"id": secrets.randbelow(10**6), "inboundId": iid, "enable": True, "email": client["email"], "up": 0,
                "down": 0, "expiryTime": client.get("expiryTime", 0), "total": client.get("totalGB", 0), "reset": 0,
                "lastOnline": 0}

    def clients(self, iid: int) -> list[ClientDict]:
        return self.inbounds[iid]["settings"].setdefault("clients", [])

    def stat(self, email: str) -> dict[str, Any] | None:
        for inbound in self.inbounds.values():
            for stat in inbound["clientStats"]:
                if stat["email"] == email:
                    return stat
        return None

    def all_emails(self) -> set[str]:
        emails = {c["email"] for i in self.inbounds for c in self.inbounds[i]["settings"].get("clients", [])}
        return emails | {s["email"] for i in self.inbounds.values() for s in i["clientStats"]}

    def set_usage(self, email: str, up: int, down: int, last_online_ms: int = 0) -> None:
        stat = self.stat(email)
        assert stat is not None
        stat.update(up=up, down=down, lastOnline=last_online_ms)

    def find_client(self, email: str) -> tuple[int, ClientDict] | None:
        for iid in self.inbounds:
            for client in self.inbounds[iid]["settings"].get("clients", []):
                if client["email"] == email:
                    return iid, client
        return None

    @staticmethod
    def ok(obj: Any = None, msg: str = "") -> web.Response:
        return web.json_response({"success": True, "msg": msg, "obj": obj})

    @staticmethod
    def fail(msg: str) -> web.Response:
        return web.json_response({"success": False, "msg": f"Something went wrong ({msg})", "obj": None})

    def restart(self) -> None:
        """Panel restart: every session cookie becomes invalid."""
        self.sessions.clear()

    # ---- auth
    def session(self, request: web.Request) -> dict[str, Any] | None:
        return self.sessions.get(request.cookies.get(self.COOKIE, ""))

    def guard(self, request: web.Request) -> web.Response | None:
        auth = request.headers.get("Authorization", "")
        if self.mode == "modern" and auth.startswith("Bearer "):
            return None if auth[7:] in self.api_tokens else web.Response(status=401)
        session = self.session(request)
        if not session or not session.get("user"):
            xhr = request.headers.get("X-Requested-With") == "XMLHttpRequest"
            if self.mode == "modern" and xhr:
                return web.json_response({"success": False, "msg": "login again"}, status=401)
            return web.Response(status=404)
        if self.mode == "modern" and request.method != "GET":
            if request.headers.get("X-CSRF-Token") != session.get("csrf"):
                return web.Response(status=403)
        return None

    async def csrf_token(self, request: web.Request) -> web.Response:
        value = request.cookies.get(self.COOKIE)
        session = self.sessions.get(value or "")
        if session is None:
            value = secrets.token_hex(16)
            session = self.sessions[value] = {"user": False, "csrf": secrets.token_urlsafe(32)}
        resp = self.ok(session["csrf"])
        resp.set_cookie(self.COOKIE, value, path=self.base_path or "/", httponly=True)
        return resp

    async def login(self, request: web.Request) -> web.Response:
        form = request[BODY] or {}
        if self.mode == "modern":
            session = self.session(request)
            if not session or request.headers.get("X-CSRF-Token") != session["csrf"]:
                return web.Response(status=403)
        if (form.get("username"), form.get("password")) != self.credentials:
            return web.json_response({"success": False, "msg": "Invalid username or password.", "obj": None})
        self.logins += 1
        if self.mode == "modern":
            value = request.cookies[self.COOKIE]
            self.sessions[value]["user"] = True
        else:
            value = secrets.token_hex(16)
            self.sessions[value] = {"user": True}
        resp = self.ok(None, "Login Successfully")
        resp.set_cookie(self.COOKIE, value, path=self.base_path or "/", httponly=True, max_age=3600)
        return resp

    # ---- shared endpoints
    async def list_inbounds(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        result = []
        for inbound in self.inbounds.values():
            result.append({**inbound, "settings": json.dumps(inbound["settings"])})
        return self.ok(result)

    async def server_status(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        return self.ok(self.status)

    async def setting_defaults(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        if self.default_settings is None:
            return web.Response(status=404, text="404 page not found")
        return self.ok(self.default_settings)

    async def setting_all(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        if self.all_settings is None:
            return web.Response(status=404, text="404 page not found")
        return self.ok(self.all_settings)

    async def onlines(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        return self.ok(self.online)

    # ---- classic (v2.x) endpoints
    def parse_clients(self, body: Any) -> list[ClientDict] | str:
        if not isinstance(body, dict) or not isinstance(body.get("id"), int) or not isinstance(body.get("settings"), str):
            return "invalid inbound payload"
        try:
            settings = json.loads(body["settings"])
        except ValueError as exc:
            return str(exc)
        clients = settings.get("clients")
        if not isinstance(clients, list) or not clients:
            return "no clients"
        for client in clients:
            if error := go_type_error(client):
                return error
        return clients

    @staticmethod
    def key_of(protocol: str, client: ClientDict) -> str:
        return client.get("password", "") if protocol == "trojan" else (
            client.get("email", "") if protocol == "shadowsocks" else client.get("id", ""))

    async def add_client(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        clients = self.parse_clients(request[BODY])
        if isinstance(clients, str):
            return self.fail(clients)
        iid = request[BODY]["id"]
        if iid not in self.inbounds:
            return self.fail("record not found")
        if iid in self.fail_add_for:
            return self.fail("xray api: failed to add user")
        for client in clients:
            if client.get("email") in self.all_emails():
                return self.fail(f"Duplicate email: {client['email']}")
        protocol = self.inbounds[iid]["protocol"]
        for client in clients:
            if not self.key_of(protocol, client):
                return self.fail("empty client ID")
        for client in clients:
            self.clients(iid).append(client)
            self.inbounds[iid]["clientStats"].append(self.new_stat(iid, client))
        return self.ok(None, "Client(s) added")

    async def update_client(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        clients = self.parse_clients(request[BODY])
        if isinstance(clients, str):
            return self.fail(clients)
        iid = request[BODY]["id"]
        protocol = self.inbounds[iid]["protocol"]
        cid = request.match_info["cid"]
        for index, old in enumerate(self.clients(iid)):
            if self.key_of(protocol, old) == cid:
                new = clients[0]
                self.clients(iid)[index] = new
                stat = self.stat(old["email"])
                stat.update(email=new["email"], total=new.get("totalGB", 0), expiryTime=new.get("expiryTime", 0),
                            enable=new.get("enable", True))
                return self.ok(None, "Client updated")
        return self.fail("empty client ID")

    async def del_client(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        iid = int(request.match_info["id"])
        protocol = self.inbounds[iid]["protocol"]
        cid = request.match_info["cid"]
        clients = self.clients(iid)
        remaining = [c for c in clients if self.key_of(protocol, c) != cid]
        if not remaining:
            return self.fail("no client remained in Inbound")
        removed = [c["email"] for c in clients if self.key_of(protocol, c) == cid]
        if not removed:
            return self.fail("record not found")
        self.inbounds[iid]["settings"]["clients"] = remaining
        self.inbounds[iid]["clientStats"] = [s for s in self.inbounds[iid]["clientStats"] if s["email"] not in removed]
        return self.ok(None, "Client deleted")

    async def reset_traffic(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        stat = self.stat(request.match_info["email"])
        if stat is None:
            return self.fail("record not found")
        stat.update(up=0, down=0, enable=True)
        return self.ok(None, "Traffic reset")

    # ---- modern (v3.1+) clients API
    def record_payload(self, rec: dict[str, Any]) -> dict[str, Any]:
        stat = self.stat(rec["email"]) or {}
        public = {k: v for k, v in rec.items() if k != "inboundIds"}
        return {"client": public, "inboundIds": rec["inboundIds"], "externalLinks": [],
                "usedTraffic": stat.get("up", 0) + stat.get("down", 0), "tunnelAllowedIPs": {}}

    async def m_get(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        rec = self.records.get(request.match_info["email"])
        if rec is None:
            return web.json_response({"success": False, "msg": "Failed to obtain (record not found)", "obj": None})
        return self.ok(self.record_payload(rec))

    async def m_traffic(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        rec = self.records.get(request.match_info["email"])
        stat = self.stat(request.match_info["email"])
        if rec is None or stat is None:
            return self.ok(None)
        return self.ok({**stat, "uuid": rec["uuid"], "subId": rec["subId"], "total": rec["totalGB"],
                        "expiryTime": rec["expiryTime"]})

    async def m_links(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        rec = self.records.get(request.match_info["email"])
        if rec is None:
            return self.fail("record not found")
        return self.ok([f"vless://{rec['uuid']}@1.2.3.4:{self.inbounds[i]['port']}#{rec['email']}"
                        for i in rec["inboundIds"]])

    async def m_add(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        body = request[BODY]
        client, ids = body.get("client"), body.get("inboundIds")
        if not isinstance(client, dict) or (error := go_type_error(client)):
            return self.fail(error or "bad client")
        if not client.get("email"):
            return self.fail("client email is required")
        if not ids:
            return self.fail("at least one inbound is required")
        if client["email"] in self.records or client["email"] in self.all_emails():
            return self.fail(f"email already in use: {client['email']}")
        for iid in ids:
            if iid not in self.inbounds:
                return self.fail(f"inbound {iid}: record not found")
        rec = {
            "id": len(self.records) + 100, "email": client["email"], "subId": client.get("subId") or uuid.uuid4().hex,
            "uuid": client.get("id") or str(uuid.uuid4()), "password": client.get("password") or uuid.uuid4().hex,
            "auth": "", "flow": client.get("flow", ""), "security": client.get("security", ""), "reverse": "",
            "privateKey": "", "publicKey": "", "allowedIPs": "", "preSharedKey": "", "keepAlive": 0,
            "limitIp": client.get("limitIp", 0), "limitHwid": client.get("limitHwid", 0),
            "totalGB": client.get("totalGB", 0), "expiryTime": client.get("expiryTime", 0),
            "enable": client.get("enable", True), "tgId": client.get("tgId", 0), "group": client.get("group", ""),
            "comment": client.get("comment", ""), "reset": client.get("reset", 0), "resetDay": 0, "resetWeekday": 0,
            "resetMax": 0, "trafficReset": "never", "trafficResetDay": 1, "createdAt": 1, "updatedAt": 1,
            "inboundIds": list(ids),
        }
        self.records[rec["email"]] = rec
        for iid in ids:
            self.clients(iid).append({"id": rec["uuid"], "email": rec["email"], "subId": rec["subId"],
                                      "enable": rec["enable"], "totalGB": rec["totalGB"]})
        self.inbounds[ids[0]]["clientStats"].append(self.new_stat(ids[0], {**client, "email": rec["email"]}))
        return self.ok(None, "Client added")

    async def m_update(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        rec = self.records.get(request.match_info["email"])
        if rec is None:
            return self.fail("record not found")
        body = request[BODY]
        if not isinstance(body, dict) or (error := go_type_error(body)):
            return self.fail(error or "bad body")
        if not body.get("email"):
            return self.fail("client email is required")
        # full replace of the Client fields; empty credentials / subId keep the stored ones
        for key in ("limitIp", "limitHwid", "totalGB", "expiryTime", "tgId", "reset", "resetDay", "resetWeekday",
                    "resetMax"):
            rec[key] = body.get(key, 0)
        for key in ("flow", "security", "group", "comment"):
            rec[key] = body.get(key, "")
        rec["enable"] = body.get("enable", False)
        rec["uuid"] = body.get("id") or rec["uuid"]
        rec["password"] = body.get("password") or rec["password"]
        rec["subId"] = body.get("subId") or rec["subId"]
        stat = self.stat(rec["email"])
        if stat:
            stat.update(total=rec["totalGB"], expiryTime=rec["expiryTime"], enable=rec["enable"])
        return self.ok(None, "Client updated")

    async def m_del(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        email = request.match_info["email"]
        rec = self.records.pop(email, None)
        if rec is None:
            return self.fail(f'client "{email}" not found in any inbound or client record')
        for iid in rec["inboundIds"]:
            self.inbounds[iid]["settings"]["clients"] = [c for c in self.clients(iid) if c["email"] != email]
            self.inbounds[iid]["clientStats"] = [s for s in self.inbounds[iid]["clientStats"] if s["email"] != email]
        return self.ok(None, "Client deleted")

    async def m_reset(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        rec = self.records.get(request.match_info["email"])
        stat = self.stat(request.match_info["email"])
        if rec is None or stat is None:
            return self.fail("record not found")
        stat.update(up=0, down=0, enable=True)
        rec["enable"] = True
        return self.ok(None, "Traffic reset")
