"""Health check: direct TCP probe + check-host.net (fake local server), verdicts, API failure, rate limit."""

from __future__ import annotations

import asyncio
import socket
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from app.keyboards import vps as kb
from app.keyboards.common import ServiceCB
from app.services import health
from app.texts import vps as T
from tests.test_vps_common import make_server

IR = "ir1.node.check-host.net"
DE = "de1.node.check-host.net"


@pytest.fixture
async def tcp_open():
    """A local TCP listener standing in for the server's SSH port."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    yield port
    server.close()
    await server.wait_closed()


@pytest.fixture
def tcp_closed() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


@pytest.fixture
async def checkhost(monkeypatch):
    state: dict[str, Any] = {
        "start_status": 200,
        "results": {IR: [{"time": 0.042, "address": "127.0.0.1"}], DE: [{"time": 0.011, "address": "127.0.0.1"}]},
        "queries": [],
        "polls": 0,
    }

    async def check_tcp(request: web.Request) -> web.Response:
        state["queries"].append(request.query)
        if state["start_status"] != 200:
            return web.Response(status=state["start_status"], text="down")
        return web.json_response(
            {
                "ok": 1,
                "request_id": "abc123",
                "permanent_link": "https://check-host.net/check-report/abc123",
                "nodes": {IR: ["ir", "Iran", "Tehran", "5.1.1.1", "AS1"], DE: ["de", "Germany", "Frankfurt", "6.1.1.1", "AS2"]},
            }
        )

    async def check_result(request: web.Request) -> web.Response:
        assert request.headers.get("Accept") == "application/json"
        state["polls"] += 1
        if state["polls"] == 1:  # first poll: still running
            return web.json_response({IR: None, DE: None})
        return web.json_response(state["results"])

    application = web.Application()
    application.router.add_get("/check-tcp", check_tcp)
    application.router.add_get("/check-result/{rid}", check_result)
    server = TestServer(application)
    await server.start_server()
    monkeypatch.setattr(health, "CHECK_HOST_URL", str(server.make_url("")).rstrip("/"))
    monkeypatch.setattr(health, "POLL_INTERVAL", 0.01)
    yield state
    await server.close()


async def test_tcp_probe(tcp_open, tcp_closed):
    ok = await health.tcp_probe("127.0.0.1", tcp_open)
    assert ok.ok and ok.ms and ok.ms >= 1
    closed = await health.tcp_probe("127.0.0.1", tcp_closed)
    assert not closed.ok and closed.error == "refused"


def test_verdicts_and_parsing():
    up, down = health.Probe(True, 5), health.Probe(False, error="timeout")
    ir_ok = health.NodeResult(IR, "ir", "Iran", "Tehran", True, 40)
    ir_bad = health.NodeResult(IR, "ir", "Iran", "Tehran", False, error="timeout")
    de_ok = health.NodeResult(DE, "de", "Germany", "Frankfurt", True, 10)
    de_none = health.NodeResult(DE, "de", "Germany", "Frankfurt", None)
    assert health.decide(up, [ir_ok, de_ok]) == "iran_ok"
    assert health.decide(down, [ir_bad, de_ok]) == "filtered"
    assert health.decide(down, [ir_bad, de_none]) == "down"
    assert health.decide(up, None) == "up_no_iran"
    assert health.decide(down, None) == "down"
    assert health.parse_node_result([{"time": 0.05, "address": "x"}]) == (True, 50, None)
    assert health.parse_node_result([{"error": "Connection timed out"}]) == (False, None, "timeout")
    assert health.parse_node_result(None) == (None, None, None)
    assert health.parse_node_result([None]) == (None, None, None)
    assert health.flag("ir") == "🇮🇷" and health.target("2001:db8::1", 22) == "[2001:db8::1]:22"


async def test_health_check_reachable_from_iran(tg, app, session, checkhost, tcp_open):
    service = await make_server(session, app, ip="127.0.0.1", port=tcp_open)
    await tg.send("/start")
    await tg.click_data(ServiceCB(kind="vps", id=service.id))
    await tg.click(T.BTN_HEALTH)
    report = tg.screen().text
    assert "گزارش سلامت سرور #1" in report
    assert "اتصال مستقیم از سرور ربات" in report and "✅ برقرار" in report
    assert "🇮🇷 ایران، تهران: ✅ 42 ms" in report and "🇩🇪 آلمان، فرانکفورت: ✅ 11 ms" in report
    assert "در دسترس از ایران" in report
    query = checkhost["queries"][0]
    assert query["host"] == f"127.0.0.1:{tcp_open}" and IR in query.getall("node")
    assert tg.screen().buttons()[-1].style == "danger"

    # rate limit: a second check within 60 seconds is refused with an alert
    await tg.click(T.BTN_HEALTH_AGAIN)
    assert any("۶۰ ثانیه" in a for a in tg.alerts())
    assert len(checkhost["queries"]) == 1


async def test_health_check_filtered_in_iran(tg, app, session, checkhost, tcp_open):
    checkhost["results"] = {IR: [{"error": "Connection timed out"}], DE: [{"time": 0.02, "address": "x"}]}
    service = await make_server(session, app, ip="127.0.0.1", port=tcp_open)
    await tg.send("/start")
    await tg.click_data(kb.XsCB(action="health", id=service.id))
    report = tg.screen().text
    assert "احتمال فیلتر شدن در ایران" in report and "مهلت اتصال تمام شد" in report
    assert T.BTN_REQ_PROBLEM in tg.screen().labels()


async def test_health_check_api_failure_degrades_to_direct(tg, app, session, checkhost, tcp_closed):
    checkhost["start_status"] = 500
    service = await make_server(session, app, ip="127.0.0.1", port=tcp_closed)
    await tg.send("/start")
    await tg.click_data(kb.XsCB(action="health", id=service.id))
    report = tg.screen().text
    assert T.HEALTH_NODES_UNAVAILABLE in report
    assert "اتصال رد شد" in report and "سرور خاموش یا در دسترس نیست" in report


async def test_health_check_api_unreachable(tg, app, session, monkeypatch, tcp_open, tcp_closed):
    monkeypatch.setattr(health, "CHECK_HOST_URL", f"http://127.0.0.1:{tcp_closed}")
    service = await make_server(session, app, ip="127.0.0.1", port=tcp_open)
    await tg.send("/start")
    await tg.click_data(kb.XsCB(action="health", id=service.id))
    report = tg.screen().text
    assert T.HEALTH_NODES_UNAVAILABLE in report and "✅ برقرار" in report
    assert "سرور روشن و در دسترس است" in report


async def test_health_check_not_for_pending_or_foreign(tg, app, session):
    pending = await make_server(session, app, ip=None)
    pending.status = "pending"
    await session.commit()
    other = await make_server(session, app, user_id=6001)
    await tg.send("/start")
    await tg.click_data(kb.XsCB(action="health", id=pending.id))
    await tg.click_data(kb.XsCB(action="health", id=other.id))
    alerts = tg.alerts()
    assert T.SERVER_NOT_READY in alerts and T.SERVER_NOT_FOUND in alerts
