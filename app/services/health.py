"""Server health check: a direct TCP connect from the bot server plus a multi-location TCP check on
check-host.net (with Iranian nodes) to tell "reachable from Iran" from "probably filtered in Iran"
and "down".

External API failures never break the check: the report then contains only the direct result.
Base URL, nodes, poll interval and attempts are module attributes so tests can point them at a fake.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from app.core.context import App

logger = logging.getLogger(__name__)

CHECK_HOST_URL = "https://check-host.net"
IRAN_NODES: tuple[str, ...] = (
    "ir1.node.check-host.net",
    "ir3.node.check-host.net",
    "ir5.node.check-host.net",
    "ir6.node.check-host.net",
)
WORLD_NODES: tuple[str, ...] = (
    "de1.node.check-host.net",
    "nl1.node.check-host.net",
    "fi1.node.check-host.net",
    "tr1.node.check-host.net",
    "us1.node.check-host.net",
)
MAX_NODES = 12
POLL_INTERVAL = 2.0  # seconds between result polls
POLL_ATTEMPTS = 4
DIRECT_TIMEOUT = 5.0
HTTP_TIMEOUT = 10.0
RATE_LIMIT_SECONDS = 60
RATE_KEY = "vipbot:vps:health:{service_id}"


class CheckHostError(Exception):
    pass


@dataclass
class Probe:
    ok: bool
    ms: int | None = None
    error: str | None = None  # timeout | refused | unreachable | failed


@dataclass
class NodeResult:
    node: str
    cc: str  # lower-case country code, e.g. "ir"
    country: str  # English country name reported by check-host
    city: str
    ok: bool | None  # None = the node did not answer in time
    ms: int | None = None
    error: str | None = None

    @property
    def is_iran(self) -> bool:
        return self.cc == "ir"


@dataclass
class HealthReport:
    host: str
    port: int
    direct: Probe
    nodes: list[NodeResult] | None  # None = check-host unavailable
    link: str | None = None
    verdict: str = "down"  # iran_ok | filtered | up_no_iran | down
    extra: dict[str, Any] = field(default_factory=dict)


def target(host: str, port: int) -> str:
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


async def tcp_probe(host: str, port: int, timeout: float | None = None) -> Probe:
    """Open (and close) a TCP connection; latency in milliseconds."""
    started = time.perf_counter()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout or DIRECT_TIMEOUT)
    except (asyncio.TimeoutError, TimeoutError):
        return Probe(False, error="timeout")
    except ConnectionRefusedError:
        return Probe(False, error="refused")
    except OSError:
        return Probe(False, error="unreachable")
    ms = max(1, round((time.perf_counter() - started) * 1000))
    writer.close()
    with contextlib.suppress(Exception):
        await asyncio.wait_for(writer.wait_closed(), 1)
    return Probe(True, ms=ms)


def _classify_error(message: str | None) -> str:
    text = (message or "").lower()
    if "timed out" in text or "timeout" in text:
        return "timeout"
    if "refused" in text:
        return "refused"
    if "unreachable" in text or "no route" in text:
        return "unreachable"
    return "failed"


def parse_node_result(raw: Any) -> tuple[bool | None, int | None, str | None]:
    """check-host TCP result of one node -> (ok, ms, error). `null` means still running."""
    if raw is None:
        return None, None, None
    if isinstance(raw, list):
        if not raw or raw[0] is None:
            return None, None, None
        raw = raw[0]
    if isinstance(raw, dict):
        if raw.get("time") is not None:
            try:
                return True, max(1, round(float(raw["time"]) * 1000)), None
            except (TypeError, ValueError):
                return True, None, None
        if raw.get("error"):
            return False, None, _classify_error(str(raw["error"]))
    return False, None, "failed"


async def _get_json(app: App, url: str, params: Any = None) -> Any:
    async with app.http.get(
        url,
        params=params,
        headers={"Accept": "application/json"},
        timeout=aiohttp.ClientTimeout(total=HTTP_TIMEOUT),
    ) as response:
        if response.status != 200:
            raise CheckHostError(f"HTTP {response.status}")
        return await response.json(content_type=None)


async def _start_check(app: App, base: str, host: str, port: int, nodes: tuple[str, ...]) -> dict[str, Any]:
    params: list[tuple[str, str]] = [("host", target(host, port)), ("max_nodes", str(MAX_NODES))]
    params.extend(("node", node) for node in nodes)
    data = await _get_json(app, f"{base}/check-tcp", params)
    if not isinstance(data, dict) or not data.get("ok") or not data.get("request_id") or not data.get("nodes"):
        raise CheckHostError(f"unexpected response: {str(data)[:200]}")
    return data


async def check_host_tcp(app: App, host: str, port: int) -> tuple[list[NodeResult], str | None]:
    """Run a check-host.net TCP check (Iranian + world nodes). Raises CheckHostError on any failure."""
    base = CHECK_HOST_URL.rstrip("/")
    try:
        try:
            started = await _start_check(app, base, host, port, IRAN_NODES + WORLD_NODES)
        except CheckHostError:
            # Some named nodes may be offline/renamed; let check-host pick nodes itself.
            started = await _start_check(app, base, host, port, ())
        request_id = str(started["request_id"])
        node_info: dict[str, Any] = started["nodes"]
        results: dict[str, Any] = {}
        for _ in range(max(1, POLL_ATTEMPTS)):
            await asyncio.sleep(POLL_INTERVAL)
            data = await _get_json(app, f"{base}/check-result/{request_id}")
            if isinstance(data, dict):
                results = data
            if results and all(results.get(node) is not None for node in node_info):
                break
    except CheckHostError:
        raise
    except (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError, ValueError, KeyError, TypeError) as exc:
        raise CheckHostError(str(exc) or exc.__class__.__name__) from exc

    nodes: list[NodeResult] = []
    for node, info in node_info.items():
        info = info if isinstance(info, list) else []
        cc = str(info[0]).lower() if len(info) > 0 and info[0] else node[:2]
        country = str(info[1]) if len(info) > 1 and info[1] else cc.upper()
        city = str(info[2]) if len(info) > 2 and info[2] else ""
        ok, ms, error = parse_node_result(results.get(node))
        nodes.append(NodeResult(node, "gb" if cc == "uk" else cc, country, city, ok, ms, error))
    nodes.sort(key=lambda n: (not n.is_iran, n.country, n.city))
    return nodes, started.get("permanent_link")


def decide(direct: Probe, nodes: list[NodeResult] | None) -> str:
    answered = [n for n in nodes or [] if n.ok is not None]
    iran = [n for n in answered if n.is_iran]
    world_ok = any(n.ok for n in answered if not n.is_iran)
    alive = direct.ok or world_ok
    if any(n.ok for n in iran):
        return "iran_ok"
    if iran and alive:
        return "filtered"
    if alive:
        return "up_no_iran"
    return "down"


async def run_health_check(app: App, host: str, port: int) -> HealthReport:
    direct_task = asyncio.create_task(tcp_probe(host, port))
    nodes: list[NodeResult] | None
    link: str | None = None
    try:
        nodes, link = await check_host_tcp(app, host, port)
    except CheckHostError as exc:
        logger.warning("check-host.net failed for %s:%s: %s", host, port, exc)
        nodes = None
    except Exception:  # never let the external API break the report
        logger.exception("check-host.net check crashed for %s:%s", host, port)
        nodes = None
    direct = await direct_task
    return HealthReport(host, port, direct, nodes, link, decide(direct, nodes))


async def acquire_slot(app: App, service_id: int) -> int:
    """Rate limit: one check per server per RATE_LIMIT_SECONDS. 0 = go ahead, else seconds to wait."""
    key = RATE_KEY.format(service_id=service_id)
    try:
        if await app.redis.set(key, 1, ex=RATE_LIMIT_SECONDS, nx=True):
            return 0
        ttl = await app.redis.ttl(key)
    except Exception:  # Redis trouble must not block the feature
        logger.exception("Health-check rate limit unavailable")
        return 0
    return max(1, int(ttl)) if ttl and ttl > 0 else 1


def flag(cc: str) -> str:
    if len(cc) != 2 or not cc.isalpha():
        return "🌐"
    return "".join(chr(0x1F1E6 + ord(c) - ord("a")) for c in cc.lower())
