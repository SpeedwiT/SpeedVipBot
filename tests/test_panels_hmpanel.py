"""HMPanel client against a fake HMPanel backend that follows the real NestJS routes (behind `/api`)."""

from __future__ import annotations

import asyncio

import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from aiohttp import web

from app.db.enums import PanelType
from app.services.panels import _common
from app.services.panels.base import PanelError, UserExists, UserNotFound, VpnUserSpec, get_client
from app.services.panels.hmpanel import HmPanelClient
from tests.factories import make_panel
from tests.test_panels_fakes import BODY, FakeBase

GB = 1024**3


class FakeHmPanel(FakeBase):
    """HMPanel: `POST /api/auth/login` (JSON) -> accessToken; Bearer auth; clients / inbounds / admins / stats."""

    def __init__(self, username: str = "owner", password: str = "Secret#123") -> None:
        super().__init__()
        self.credentials = (username, password)
        self.tokens: set[str] = set()
        self.logins = 0
        self.clients: dict[str, dict[str, Any]] = {}
        self.admins: dict[str, dict[str, Any]] = {}
        self.admin_delay = 0.0  # seconds POST /api/admins takes to answer (after storing, unless admin_lost)
        self.admin_lost = False
        self.inbounds = [
            {"id": "cm1inbound000de", "tag": "inbound-443", "remark": "Germany Reality", "port": 443,
             "protocol": "vless", "panel": {"id": "p1", "name": "DE-1", "panelType": "3x-ui"}},
            {"id": "cm2inbound000nl", "tag": "inbound-8443", "remark": "", "port": 8443,
             "protocol": "trojan", "panel": {"id": "p2", "name": "NL-1", "panelType": "3x-ui"}},
        ]
        r = self.web.router
        r.add_post("/api/auth/login", self.login)
        r.add_get("/api/auth/me", self.me)
        r.add_get("/api/inbounds", self.list_inbounds)
        r.add_post("/api/clients", self.create_client)
        r.add_get("/api/clients", self.list_clients)
        r.add_post("/api/clients/bulk", self.bulk)
        r.add_get("/api/clients/{id}", self.get_client)
        r.add_get("/api/clients/{id}/output", self.output)
        r.add_patch("/api/clients/{id}", self.update_client)
        r.add_delete("/api/clients/{id}", self.delete_client)
        r.add_post("/api/admins", self.create_admin)
        r.add_get("/api/admins", self.list_admins)
        r.add_delete("/api/admins/{id}", self.delete_admin)
        r.add_get("/api/admins/{id}", self.get_admin)
        r.add_get("/api/stats/overview", self.overview)
        r.add_get("/api/stats/monitoring", self.monitoring)

    # ---- helpers
    def guard(self, request: web.Request) -> web.Response | None:
        token = request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
        if token not in self.tokens:
            return web.json_response({"statusCode": 401, "message": "Unauthorized"}, status=401)
        return None

    def expire_sessions(self) -> None:
        self.tokens.clear()

    @staticmethod
    def bad(message: str, status: int = 400) -> web.Response:
        return web.json_response({"statusCode": status, "message": message, "error": "Bad Request"}, status=status)

    def view(self, client: dict[str, Any]) -> dict[str, Any]:
        # Prisma BigInt fields are serialised as strings by HMPanel.
        return {**client, **{k: str(client[k]) for k in ("up", "down", "total", "expiryTime")}}

    # ---- auth
    async def login(self, request: web.Request) -> web.Response:
        body = request[BODY] or {}
        if (body.get("username"), body.get("password")) != self.credentials:
            return web.json_response({"statusCode": 401, "message": "Invalid credentials"}, status=401)
        self.logins += 1
        token = secrets.token_hex(8)
        self.tokens.add(token)
        return web.json_response({"accessToken": token, "refreshToken": "r" + token,
                                  "admin": {"id": "a1", "username": body["username"], "role": "SUPER_ADMIN"}},
                                 status=201)

    async def me(self, request: web.Request) -> web.Response:
        return self.guard(request) or web.json_response({"id": "a1", "username": self.credentials[0]})

    async def list_inbounds(self, request: web.Request) -> web.Response:
        return self.guard(request) or web.json_response(self.inbounds)

    # ---- clients
    async def create_client(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        body = request[BODY] or {}
        if not body.get("inboundIds"):
            return self.bad("At least one inbound must be selected")
        if any(c["email"] == body["email"] for c in self.clients.values()):
            return self.bad(f'Email "{body["email"]}" is already in use on a selected panel.')
        cid = "cl" + uuid.uuid4().hex[:12]
        client = {"id": cid, "email": body["email"], "subId": secrets.token_hex(8), "uuid": str(uuid.uuid4()),
                  "enable": True, "up": 0, "down": 0, "total": int(body.get("total") or 0),
                  "expiryTime": int(body.get("expiryTime") or 0), "limitIp": int(body.get("limitIp") or 0),
                  "remark": body.get("remark"), "inboundIds": list(body["inboundIds"])}
        self.clients[cid] = client
        return web.json_response(self.view(client), status=201)

    async def list_clients(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        search = request.query.get("search", "").lower()
        rows = [self.view(c) for c in self.clients.values() if search in c["email"].lower()]
        return web.json_response({"data": rows, "total": len(rows), "page": 1, "limit": 25})

    async def get_client(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        client = self.clients.get(request.match_info["id"])
        if client is None:
            return web.json_response({"statusCode": 404, "message": "Client not found"}, status=404)
        return web.json_response(self.view(client))

    async def output(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        client = self.clients.get(request.match_info["id"])
        if client is None:
            return web.json_response({"statusCode": 404, "message": "Client not found"}, status=404)
        origin = f"{request.scheme}://{request.host}"
        return web.json_response({
            "clientId": client["id"], "protocol": "vless", "outputType": "subscription",
            "payload": {"systemSubUrl": f"{origin}/s/{client['subId']}",
                        "nativeSubUrl": f"https://de.example.com:2096/sub/{client['subId']}",
                        "qrText": f"{origin}/s/{client['subId']}",
                        "nodes": [{"link": f"vless://{client['uuid']}@de.example.com:443#{client['email']}"},
                                  {"link": f"trojan://pw@nl.example.com:8443#{client['email']}"}]},
        })

    async def update_client(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        client = self.clients.get(request.match_info["id"])
        if client is None:
            return web.json_response({"statusCode": 404, "message": "Client not found"}, status=404)
        body = request[BODY] or {}
        for key in ("total", "expiryTime", "enable", "limitIp"):
            if key in body:
                client[key] = body[key]
        return web.json_response(self.view(client))

    async def bulk(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        body = request[BODY] or {}
        ok = 0
        for cid in body.get("ids") or []:
            if cid in self.clients and body.get("action") in ("resetUsage", "resetTraffic"):
                self.clients[cid]["up"] = self.clients[cid]["down"] = 0
                ok += 1
        return web.json_response({"success": ok, "failed": len(body.get("ids") or []) - ok, "errors": []}, status=201)

    async def delete_client(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        if self.clients.pop(request.match_info["id"], None) is None:
            return web.json_response({"statusCode": 404, "message": "Client not found"}, status=404)
        return web.json_response({"success": True})

    # ---- admins (resellers)
    async def create_admin(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        body = request[BODY] or {}
        if any(a["username"] == body.get("username") for a in self.admins.values()):
            return web.json_response({"statusCode": 409, "message": "Username or email already exists"}, status=409)
        aid = "ad" + uuid.uuid4().hex[:10]
        if not self.admin_lost:
            self.admins[aid] = {"id": aid, **body}
        if self.admin_delay:
            await asyncio.sleep(self.admin_delay)
        return web.json_response({"id": aid, "username": body["username"], "role": body.get("role")}, status=201)

    async def get_admin(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        admin = self.admins.get(request.match_info["id"])
        if admin is None:
            return web.json_response({"statusCode": 404, "message": "Admin not found"}, status=404)
        used = admin.get("_used", 0)
        return web.json_response({
            "id": admin["id"], "username": admin["username"], "status": admin.get("status", "active"),
            "balance": str(max(0, admin["balance"] - used)), "totalAssigned": str(admin["balance"]),
            "usedTraffic": str(used), "unlimitedTraffic": admin["unlimitedTraffic"], "maxClients": admin["maxClients"],
            "expiryTime": admin["expiryTime"], "_count": {"clients": admin.get("_clients", 0)},
        })

    async def list_admins(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        search = request.query.get("search", "").lower()
        rows = [{"id": a["id"], "username": a["username"]} for a in self.admins.values() if search in a["username"].lower()]
        return web.json_response({"data": rows, "total": len(rows), "page": 1, "limit": 50})

    async def delete_admin(self, request: web.Request) -> web.Response:
        if (denied := self.guard(request)) is not None:
            return denied
        self.admins.pop(request.match_info["id"], None)
        return web.json_response({"success": True})

    # ---- stats
    async def overview(self, request: web.Request) -> web.Response:
        return self.guard(request) or web.json_response({
            "panels": {"total": 2, "online": 2, "offline": 0},
            "admins": {"total": 3, "active": 3, "disabled": 0},
            "clients": {"total": 120, "active": 100, "expired": 7, "cleanupCandidates": 0},
        })

    async def monitoring(self, request: web.Request) -> web.Response:
        return self.guard(request) or web.json_response({
            "servers": [{"server": "main", "cpu": 12.5, "ram": 41.0, "disk": 30.0}],
            "xray": [{"panel": "DE-1", "status": "running"}, {"panel": "NL-1", "status": "running"}],
        })


@pytest.fixture(autouse=True)
def _fresh_panel_cache():
    _common.clear_cache()
    yield
    _common.clear_cache()


@pytest.fixture
async def hm():
    server = FakeHmPanel()
    await server.start()
    yield server
    await server.close()


async def client_for(session, app, fake, **fields):
    fields.setdefault("type", PanelType.HMPANEL.value)
    fields.setdefault("base_url", fake.url)
    fields.setdefault("username", "owner")
    fields.setdefault("password", "Secret#123")
    fields.setdefault("sub_url", None)
    fields.setdefault("options", {"inbound_ids": ["cm1inbound000de", "cm2inbound000nl"]})
    panel = await make_panel(session, app, **fields)
    return get_client(panel, app)


def spec(username="ali_1001", gb=10, days=30, **kwargs) -> VpnUserSpec:
    expire = datetime.now(UTC).replace(microsecond=0) + timedelta(days=days) if days else None
    return VpnUserSpec(username=username, data_limit_bytes=gb * GB if gb else None, expire_at=expire, **kwargs)


async def test_get_client_returns_hmpanel(session, app, hm):
    assert isinstance(await client_for(session, app, hm), HmPanelClient)


async def test_user_lifecycle_with_subscription_link(session, app, hm):
    client = await client_for(session, app, hm)
    await client.test_connection()
    wanted = spec(user_limit=2, note="SpeedVipBot #1")
    info = await client.create_user(wanted)
    body = hm.bodies("POST", "/api/clients")[0]
    assert body["email"] == "ali_1001" and body["inboundIds"] == ["cm1inbound000de", "cm2inbound000nl"]
    assert body["remark"] == "ali_1001"  # config name = the chosen username, not a tracking tag
    assert body["total"] == 10 * GB and body["limitIp"] == 2
    assert body["expiryTime"] == int(wanted.expire_at.timestamp() * 1000)
    record = hm.clients[info.panel_ref]
    # the subscription link (HMPanel's own /s/{subId}) is delivered, plus every config link
    assert info.sub_url == f"{hm.url}/s/{record['subId']}"
    assert len(info.links) == 2 and info.links[0].startswith("vless://")
    assert info.status == "active" and info.data_limit_bytes == 10 * GB and info.expire_at == wanted.expire_at

    record["up"], record["down"] = 3 * GB, 2 * GB
    again = await client.get_user("ali_1001", panel_ref=info.panel_ref)
    assert again.used_bytes == 5 * GB
    assert (await client.get_user("ali_1001")).panel_ref == info.panel_ref  # found by search too

    new_expiry = datetime.now(UTC).replace(microsecond=0) + timedelta(days=60)
    renewed = await client.renew_user("ali_1001", data_limit_bytes=50 * GB, expire_at=new_expiry,
                                      panel_ref=info.panel_ref)
    assert renewed.used_bytes == 0 and renewed.data_limit_bytes == 50 * GB and renewed.expire_at == new_expiry
    assert hm.bodies("POST", "/api/clients/bulk")[0] == {"ids": [info.panel_ref], "action": "resetUsage"}

    await client.delete_user("ali_1001", panel_ref=info.panel_ref)
    assert info.panel_ref not in hm.clients
    await client.delete_user("ali_1001")  # already gone: no error
    with pytest.raises(UserNotFound):
        await client.get_user("ali_1001")


async def test_unlimited_user_status_and_custom_sub_domain(session, app, hm):
    client = await client_for(session, app, hm, sub_url="https://sub.myshop.com/s/")
    info = await client.create_user(spec(gb=0, days=0))
    assert hm.bodies("POST", "/api/clients")[0]["total"] == 0
    assert hm.bodies("POST", "/api/clients")[0]["expiryTime"] == 0
    assert info.data_limit_bytes is None and info.expire_at is None
    assert info.sub_url == f"https://sub.myshop.com/s/{hm.clients[info.panel_ref]['subId']}"
    hm.clients[info.panel_ref]["enable"] = False
    assert (await client.get_user(info.username, info.panel_ref)).status == "disabled"
    hm.clients[info.panel_ref].update(enable=True, expiryTime=int(time.time() * 1000) - 1000)
    assert (await client.get_user(info.username, info.panel_ref)).status == "expired"


async def test_duplicate_username_and_no_inbounds(session, app, hm):
    client = await client_for(session, app, hm)
    await client.create_user(spec())
    with pytest.raises(UserExists):
        await client.create_user(spec())
    empty = await client_for(session, app, hm, name="no-inbounds", options={})
    with pytest.raises(PanelError, match="no inbounds selected"):
        await empty.create_user(spec(username="other_1"))


async def test_login_failures_and_relogin(session, app, hm):
    bad = await client_for(session, app, hm, name="bad", password="wrong")
    with pytest.raises(PanelError, match="login failed"):
        await bad.test_connection()
    client = await client_for(session, app, hm)
    await client.test_connection()
    assert hm.logins == 1
    hm.expire_sessions()  # the JWT expired on the panel side: one silent re-login
    await client.list_inbounds()
    assert hm.logins == 2
    # the address typed with /api is accepted too, and the API token field is never used
    api_typed = await client_for(session, app, hm, name="api", base_url=f"{hm.url}/api",
                                 api_token_enc=app.cipher.encrypt("hmp_ignored"))
    await api_typed.test_connection()
    assert not any(p.startswith("/api/api") for p in hm.paths())


async def test_inbounds_and_status(session, app, hm):
    client = await client_for(session, app, hm)
    inbounds = await client.list_inbounds()
    assert [i.id for i in inbounds] == ["cm1inbound000de", "cm2inbound000nl"]
    assert inbounds[0].name == "DE-1 - Germany Reality" and inbounds[1].name == "NL-1 - inbound-8443"
    assert inbounds[0].protocol == "vless" and inbounds[0].port == 443
    status = await client.system_status()
    assert status.users_total == 120 and status.users_active == 100 and status.cpu_percent == 12.5
    assert status.core_running is True and status.extra["مصرف رم"] == "41٪"


async def test_reseller_admin_create_and_delete(session, app, hm):
    client = await client_for(session, app, hm)
    expire = datetime.now(UTC).replace(microsecond=0) + timedelta(days=30)
    account = await client.create_admin("rs_shop1", "Pa55#word!X", data_limit_bytes=500 * GB, users_limit=80,
                                        expire_at=expire)
    (stored,) = hm.admins.values()
    assert stored["role"] == "RESELLER" and stored["balance"] == 500 * GB and stored["maxClients"] == 80
    assert stored["inboundIds"] == ["cm1inbound000de", "cm2inbound000nl"] and stored["unlimitedTraffic"] is False
    assert stored["expiryTime"] == int(expire.timestamp() * 1000) and stored["email"] == "rs_shop1@panel.local"
    assert account.login_url == f"{hm.url}/login" and account.password == "Pa55#word!X"
    with pytest.raises(UserExists):
        await client.create_admin("rs_shop1", "x")
    await client.delete_admin("rs_shop1")
    assert hm.admins == {}


async def test_reseller_admin_created_although_the_panel_answers_late(session, app, hm, monkeypatch):
    """HMPanel sometimes answers POST /api/admins after the timeout: the account exists, so it is delivered."""
    from app.services.panels import hmpanel
    from app.services.panels.base import PanelTimeout

    monkeypatch.setattr(hmpanel, "ADMIN_CREATE_TIMEOUT", 0.3)
    hm.admin_delay = 1.0
    client = await client_for(session, app, hm)
    account = await client.create_admin("late_shop", "Pa55#word!X", data_limit_bytes=GB, users_limit=5)
    assert account.username == "late_shop" and account.password == "Pa55#word!X"
    assert [a["username"] for a in hm.admins.values()] == ["late_shop"]
    hm.admin_lost = True  # no answer and nothing created: the error is reported
    with pytest.raises(PanelTimeout):
        await client.create_admin("lost_shop", "Pa55#word!X")


async def test_reseller_admin_usage(session, app, hm):
    from app.services.panels.base import UserNotFound

    client = await client_for(session, app, hm)
    expire = datetime.now(UTC).replace(microsecond=0) + timedelta(days=30)
    await client.create_admin("rs_use", "Pa55#word!X", data_limit_bytes=500 * GB, users_limit=80, expire_at=expire)
    (stored,) = hm.admins.values()
    stored["_used"], stored["_clients"] = 120 * GB, 23
    usage = await client.admin_usage("rs_use")
    assert (usage.used_bytes, usage.data_limit_bytes, usage.users_total, usage.users_limit) == (120 * GB, 500 * GB, 23, 80)
    assert usage.expire_at == expire and usage.disabled is False
    with pytest.raises(UserNotFound):
        await client.admin_usage("nobody")
