"""Live reachability / latency monitoring for panel hosts and VPN config hosts — especially from Iran.

Primary probe is check-host.net (free, with real Iranian ISP nodes + global datacenters): it runs a TCP
connect from each node and reports the latency, so you see how the server answers *from inside Iran*.
When check-host.net is unreachable, a direct TCP connect from the bot server is used as a fallback so a
status is always available. A rolling uptime per host is kept in Redis and updated on every check.

Nothing here raises to the caller: on any failure a report with `error` set is returned.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

CHECK_HOST = "https://check-host.net"
# check-host.net probe nodes — ALL inside Iran (monitoring is from Iran only, by request). The set the
# API accepts changes over time, so we send several and use whichever answer.
IRAN_NODES = (
    "ir1.node.check-host.net", "ir2.node.check-host.net", "ir3.node.check-host.net",
    "ir4.node.check-host.net", "ir5.node.check-host.net", "ir6.node.check-host.net",
)
# Global anchors reached FROM Iran to gauge Iran's international internet connectivity right now.
INTL_ANCHORS = (("1.1.1.1", 443), ("8.8.8.8", 443), ("google.com", 443))
DEFAULT_PORT = 443
POLL_TRIES = 6
POLL_DELAY = 1.3
CH_TRIES = 2  # check-host.net request attempts before falling back to a direct probe
UPTIME_WINDOW = 96  # rolling samples kept per host (≈ a day at 4 checks/hour)
MANY_CONCURRENCY = 3
MANY_CAP = 10


@dataclass
class Probe:
    node: str
    cc: str  # ISO country code, lower
    country: str
    city: str
    ok: bool
    latency_ms: float | None = None
    error: str = ""

    @property
    def is_iran(self) -> bool:
        return self.cc == "ir"


@dataclass
class HostReport:
    target: str  # what the caller passed (name / ip / domain / config link)
    host: str
    port: int
    ip: str | None = None
    probes: list[Probe] = field(default_factory=list)
    uptime: float | None = None  # rolling % from Redis history
    error: str = ""
    label: str = ""  # friendly name (e.g. config username / panel host)
    cc: str = ""  # auto-detected ISO country code of the server (lower)
    country: str = ""  # Persian country name
    flag: str = ""  # flag emoji
    inbound: str = ""  # the config's inbound/remark name
    count: int = 0  # how many configs sit on this server

    @property
    def iran(self) -> list[Probe]:
        return [p for p in self.probes if p.is_iran]

    @property
    def reached(self) -> int:
        return sum(1 for p in self.probes if p.ok)

    @property
    def total(self) -> int:
        return len(self.probes)

    @property
    def up(self) -> bool:
        """Up when any Iran probe connected (fall back to any probe when there are no Iran nodes)."""
        iran = self.iran
        return any(p.ok for p in (iran or self.probes))

    def _lat(self, probes: list[Probe]) -> list[float]:
        return [p.latency_ms for p in probes if p.ok and p.latency_ms is not None]

    @property
    def iran_avg(self) -> float | None:
        vals = self._lat(self.iran) or self._lat(self.probes)
        return round(sum(vals) / len(vals), 1) if vals else None

    @property
    def best(self) -> Probe | None:
        ok = [p for p in self.probes if p.ok and p.latency_ms is not None]
        return min(ok, key=lambda p: p.latency_ms) if ok else None

    @property
    def worst(self) -> Probe | None:
        ok = [p for p in self.probes if p.ok and p.latency_ms is not None]
        return max(ok, key=lambda p: p.latency_ms) if ok else None


# --------------------------------------------------------------------------- host extraction


def extract_host(target: str) -> tuple[str, int]:
    """Best-effort (host, port) from an IP, domain, URL or a vless/vmess/trojan/ss config link."""
    t = (target or "").strip()
    if not t:
        return "", DEFAULT_PORT
    scheme = t.split("://", 1)[0].lower() if "://" in t else ""
    if scheme == "vmess":
        with contextlib.suppress(Exception):
            raw = t.split("://", 1)[1].split("#", 1)[0].strip()
            data = json.loads(base64.b64decode(raw + "=" * (-len(raw) % 4)).decode("utf-8", "replace"))
            host = str(data.get("add") or data.get("host") or "").strip()
            port = int(data.get("port") or DEFAULT_PORT)
            if host:
                return host, port
    if scheme in ("vless", "trojan", "ss", "ssr", "http", "https", "tcp"):
        with contextlib.suppress(Exception):
            # ss links may base64-encode the userinfo@host:port part
            body = t.split("://", 1)[1]
            if scheme == "ss" and "@" not in body:
                dec = base64.b64decode(body.split("#", 1)[0] + "=" * (-len(body.split("#", 1)[0]) % 4)).decode("utf-8", "replace")
                body = dec
                t = "ss://" + body
            parts = urlsplit(t if "://" in t else scheme + "://" + t)
            if parts.hostname:
                return parts.hostname, parts.port or DEFAULT_PORT
    # bare "host:port", "host", or an IP
    t = t.split("/", 1)[0].split("#", 1)[0].split("?", 1)[0]
    if t.count(":") == 1 and not t.startswith("["):  # host:port (not IPv6)
        host, _, port = t.partition(":")
        with contextlib.suppress(ValueError):
            return host.strip(), int(port)
    return t.strip("[]"), DEFAULT_PORT


def inbound_name(target: str) -> str:
    """The inbound/remark name a config carries — the URL fragment after '#', decoded."""
    from urllib.parse import unquote

    t = (target or "").strip()
    if "#" not in t:
        return ""
    frag = t.split("#", 1)[1].strip()
    with contextlib.suppress(Exception):
        frag = unquote(frag)
    return frag.strip()


@dataclass
class Target:
    """A server to monitor, with its auto-detected country and inbound name."""
    target: str  # representative config link / url for this host
    host: str
    cc: str = ""
    country: str = ""
    flag: str = ""
    inbound: str = ""
    count: int = 0

    @property
    def label(self) -> str:
        if self.country and self.inbound:
            return f"{self.country} · {self.inbound}"
        return self.country or self.inbound or self.host


# --------------------------------------------------------------------------- check-host.net


async def _ch_request(app, host: str, port: int, nodes: tuple[str, ...]) -> tuple[str, dict] | None:
    """Start a check-tcp job; returns (request_id, {node: meta}) or None on failure. Retries a couple
    of times because check-host.net is often flaky/rate-limited."""
    params = [("host", f"{host}:{port}")] + [("node", n) for n in nodes]
    url = f"{CHECK_HOST}/check-tcp"
    for attempt in range(CH_TRIES):
        try:
            async with app.http.get(url, params=params, headers={"Accept": "application/json"},
                                    timeout=_timeout(12)) as resp:
                data = await resp.json(content_type=None)
            if isinstance(data, dict) and data.get("ok") and data.get("request_id"):
                return str(data["request_id"]), (data.get("nodes") or {})
        except Exception:
            logger.info("check-host request failed (attempt %s)", attempt + 1, exc_info=True)
        if attempt + 1 < CH_TRIES:
            await asyncio.sleep(0.8)
    return None


async def _ch_poll(app, request_id: str, want: int) -> dict:
    url = f"{CHECK_HOST}/check-result/{request_id}"
    results: dict = {}
    for _ in range(POLL_TRIES):
        await asyncio.sleep(POLL_DELAY)
        try:
            async with app.http.get(url, headers={"Accept": "application/json"}, timeout=_timeout(15)) as resp:
                results = await resp.json(content_type=None)
        except Exception:
            continue
        if isinstance(results, dict) and sum(1 for v in results.values() if v is not None) >= want:
            break
    return results if isinstance(results, dict) else {}


def parse_results(results: dict, nodes_meta: dict) -> list[Probe]:
    """Turn check-host /check-result + the node metadata into Probe rows (pure, unit-tested)."""
    probes: list[Probe] = []
    for node, meta in nodes_meta.items():
        cc = str((meta or ["", "", ""])[0] or "").lower()
        country = str((meta or ["", "", ""])[1] or "")
        city = str((meta or ["", "", ""])[2] or "") if len(meta or []) > 2 else ""
        res = results.get(node)
        if res is None:  # still pending / no answer
            probes.append(Probe(node, cc, country, city, ok=False, error="timeout"))
            continue
        entry = res[0] if isinstance(res, list) and res else res
        if isinstance(entry, dict) and "time" in entry:
            probes.append(Probe(node, cc, country, city, ok=True, latency_ms=round(float(entry["time"]) * 1000, 1)))
        elif isinstance(entry, dict) and entry.get("error"):
            probes.append(Probe(node, cc, country, city, ok=False, error=str(entry["error"])[:40]))
        else:
            probes.append(Probe(node, cc, country, city, ok=False, error="unreachable"))
    # Iran nodes first, then by latency
    probes.sort(key=lambda p: (not p.is_iran, p.latency_ms if p.latency_ms is not None else 1e9))
    return probes


# --------------------------------------------------------------------------- direct fallback


async def _direct_probe(host: str, port: int) -> Probe:
    """A single TCP connect from the bot server (used when check-host.net is unavailable)."""
    start = time.monotonic()
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=6)
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        return Probe("server", "", "Server", "", ok=True, latency_ms=round((time.monotonic() - start) * 1000, 1))
    except Exception as exc:
        return Probe("server", "", "Server", "", ok=False, error=type(exc).__name__)


# --------------------------------------------------------------------------- uptime history (Redis)


def _uptime_key(host: str, port: int) -> str:
    return f"vipbot:monitor:up:{host}:{port}"


async def _record_uptime(app, host: str, port: int, up: bool) -> float | None:
    key = _uptime_key(host, port)
    try:
        await app.redis.rpush(key, "1" if up else "0")
        await app.redis.ltrim(key, -UPTIME_WINDOW, -1)
        await app.redis.expire(key, 3 * 24 * 3600)
        samples = await app.redis.lrange(key, 0, -1)
    except Exception:
        return None
    if not samples:
        return None
    ok = sum(1 for s in samples if (s.decode() if isinstance(s, bytes) else s) == "1")
    return round(ok * 100 / len(samples), 1)


# --------------------------------------------------------------------------- public API


def _timeout(total: int):
    import aiohttp
    return aiohttp.ClientTimeout(total=total)


async def check(app, target: str, *, iran_only: bool = False, port: int | None = None) -> HostReport:
    """Monitor one host (IP/domain/config link). `iran_only`: probe only from Iran (for customers)."""
    host, parsed_port = extract_host(target)
    port = port or parsed_port
    report = HostReport(target=target, host=host, port=port)
    if not host:
        report.error = "no-host"
        return report
    with contextlib.suppress(Exception):
        report.ip = await _resolve_ip(host)

    started = await _ch_request(app, host, port, IRAN_NODES)
    if started is not None:
        request_id, nodes_meta = started
        results = await _ch_poll(app, request_id, want=max(1, len(nodes_meta) - 1))
        report.probes = parse_results(results, nodes_meta)
    if not any(p.ok for p in report.probes):
        # check-host gave nothing usable → direct connect so we still report a status
        report.probes = report.probes or []
        report.probes.append(await _direct_probe(host, port))
    report.uptime = await _record_uptime(app, host, port, report.up)
    return report


@dataclass
class Intl:
    """Iran ↔ international internet connectivity gauge (reached from Iran to global anchors)."""
    reached: int = 0
    total: int = 0
    avg_ms: float | None = None

    @property
    def ratio(self) -> float:
        return (self.reached / self.total) if self.total else 0.0

    @property
    def status(self) -> str:
        if self.total == 0:
            return "unknown"
        if self.ratio >= 0.8 and (self.avg_ms is None or self.avg_ms < 260):
            return "good"
        if self.ratio >= 0.4:
            return "degraded"
        return "poor"


async def check_international(app) -> Intl:
    """Gauge how well Iran reaches the global internet right now (TCP to 1.1.1.1 / 8.8.8.8 / google)."""
    intl = Intl()
    lat: list[float] = []
    for host, port in INTL_ANCHORS:
        started = await _ch_request(app, host, port, IRAN_NODES)
        if started is None:
            continue
        request_id, nodes_meta = started
        results = await _ch_poll(app, request_id, want=max(1, len(nodes_meta) - 1))
        for p in parse_results(results, nodes_meta):
            intl.total += 1
            if p.ok:
                intl.reached += 1
                if p.latency_ms is not None:
                    lat.append(p.latency_ms)
    if intl.total == 0:
        # check-host.net is down → gauge Iran's connectivity by connecting to the anchors directly
        for host, port in INTL_ANCHORS:
            p = await _direct_probe(host, port)
            intl.total += 1
            if p.ok:
                intl.reached += 1
                if p.latency_ms is not None:
                    lat.append(p.latency_ms)
    if lat:
        intl.avg_ms = round(sum(lat) / len(lat), 1)
    return intl


async def check_many(app, targets: "list[Target] | list[tuple[str, str]]") -> list[HostReport]:
    """Monitor several servers from Iran, with limited concurrency; one report each. Each item is a
    `Target` (carrying auto-detected country + inbound name) or a legacy (target, label) tuple."""
    norm: list[Target] = [
        t if isinstance(t, Target) else Target(target=t[0], host=extract_host(t[0])[0], inbound=t[1])
        for t in targets[:MANY_CAP]
    ]
    sem = asyncio.Semaphore(MANY_CONCURRENCY)

    async def one(tg: Target) -> HostReport:
        async with sem:
            rep = await check(app, tg.target, iran_only=True)
            rep.label = tg.label
            rep.cc, rep.country, rep.flag = tg.cc, tg.country, tg.flag
            rep.inbound, rep.count = tg.inbound, tg.count
            return rep

    return list(await asyncio.gather(*(one(tg) for tg in norm)))


def group_targets(rows: "list[tuple[str | None, list[str] | None]]") -> list[Target]:
    """Group config (sub_url, links) rows into one Target per server host, auto-detecting the
    country and picking a representative inbound name. Pure, so it is unit-tested directly."""
    from app.services import geo

    groups: dict[str, dict] = {}  # host -> {target, count, inbounds[], cc, country, flag}
    for sub_url, links in rows:
        links = links or []
        # prefer individual links (they carry the inbound name in the '#fragment')
        candidates = list(links) if links else ([sub_url] if sub_url else [])
        seen_hosts: set[str] = set()
        for cand in candidates:
            host, _ = extract_host(cand)
            if not host:
                continue
            g = groups.setdefault(host, {"target": cand, "count": 0, "inbounds": []})
            if host not in seen_hosts:  # count one config per account per host
                g["count"] += 1
                seen_hosts.add(host)
            nm = inbound_name(cand)
            if nm:
                g["inbounds"].append(nm)
            # keep a link with a fragment as the representative (richer for detection)
            if "#" in cand and "#" not in g["target"]:
                g["target"] = cand

    out: list[Target] = []
    for host, g in groups.items():
        inbounds = g["inbounds"]
        inbound = max(set(inbounds), key=inbounds.count) if inbounds else ""
        cc, country, flag = geo.detect(" ".join(inbounds[:8]) or inbound, host=host)
        out.append(Target(target=g["target"], host=host, cc=cc, country=country, flag=flag,
                          inbound=inbound, count=g["count"]))
    # countries first (named), then by config count desc
    out.sort(key=lambda t: (t.country == "", -t.count, t.host))
    return out


def parse_subscription(text: str) -> list[Target]:
    """Parse a subscription body (base64 blob or plain newline list of config links) into one Target
    per inbound/location, reading the inbound name from each link's '#remark' and the country from it.
    Pure, so it is unit-tested. Deduplicates by (host, inbound)."""
    body = (text or "").strip()
    if not body:
        return []
    # xray subscriptions are usually base64 of the newline-joined links
    if "://" not in body:
        with contextlib.suppress(Exception):
            pad = body.replace("\n", "").replace("\r", "")
            decoded = base64.b64decode(pad + "=" * (-len(pad) % 4)).decode("utf-8", "replace")
            if "://" in decoded:
                body = decoded
    from app.services import geo

    seen: set[tuple[str, str]] = set()
    out: list[Target] = []
    for line in body.splitlines():
        line = line.strip()
        if "://" not in line:
            continue
        host, _ = extract_host(line)
        if not host:
            continue
        inbound = inbound_name(line)
        key = (host, inbound)
        if key in seen:
            continue
        seen.add(key)
        cc, country, flag = geo.detect(inbound, host=host)
        out.append(Target(target=line, host=host, cc=cc, country=country, flag=flag,
                          inbound=inbound, count=1))
    out.sort(key=lambda t: (t.country == "", t.host))
    return out


async def _fetch_text(app, url: str) -> str:
    headers = {"User-Agent": "v2rayNG/1.8.5", "Accept": "*/*"}
    with contextlib.suppress(Exception):
        async with app.http.get(url, headers=headers, timeout=_timeout(12), allow_redirects=True) as resp:
            return await resp.text()
    return ""


async def subscription_targets(app, sub_url: str) -> list[Target]:
    """Fetch a subscription URL and return one Target per inbound/location it contains. Best-effort:
    returns [] when the sub can't be fetched or parsed (caller falls back)."""
    if not sub_url or "://" not in sub_url:
        return []
    return parse_subscription(await _fetch_text(app, sub_url))[:MANY_CAP]


async def _panel_inbound_targets(app, panel) -> list[Target]:
    """Every ENABLED inbound of the panel, by its name (and port), when we can't read a subscription.
    Host falls back to the panel host (same server for 3x-ui/single-node panels)."""
    from app.services import geo

    out: list[Target] = []
    p_host, _ = extract_host(panel.base_url)
    with contextlib.suppress(Exception):
        from app.services.panels import get_client
        client = get_client(panel, app)
        selected = _selected_inbound_ids(panel)
        for ib in await client.list_inbounds():
            if selected and str(ib.id) not in selected:
                continue
            cc, country, flag = geo.detect(ib.name, host=p_host)
            out.append(Target(target=f"{p_host}:{ib.port or DEFAULT_PORT}", host=p_host,
                              cc=cc, country=country, flag=flag, inbound=ib.name, count=1))
    return out[:MANY_CAP]


def _selected_inbound_ids(panel) -> set[str]:
    """The inbound ids the panel was configured to use (the 'ticked' inbounds), if any."""
    opts = getattr(panel, "options", None) or {}
    ids = opts.get("inbound_ids") if isinstance(opts, dict) else None
    return {str(i) for i in ids} if isinstance(ids, list) else set()


async def panel_targets(app, session, panel) -> list[Target]:
    """One Target per ENABLED inbound/location of the panel, by inbound name + flag. Reads a live
    subscription (which renders exactly the ticked inbounds) first; then the panel's inbound list;
    then stored configs; finally the panel host. Always auto-detects country + flag."""
    from sqlalchemy import select as _select

    from app.db.models import VpnAccount

    # 1) a representative account's live subscription — the panel's real enabled inbounds, with remarks
    sub = (await session.execute(
        _select(VpnAccount.sub_url).where(VpnAccount.panel_id == panel.id,
                                          VpnAccount.sub_url.is_not(None)).limit(1)
    )).scalar_one_or_none()
    if sub:
        targets = await subscription_targets(app, sub)
        if targets:
            return targets

    # 2) ask the panel for its inbound list directly
    targets = await _panel_inbound_targets(app, panel)
    if targets:
        return targets

    # 3) stored config links grouped by server
    rows = (await session.execute(
        _select(VpnAccount.sub_url, VpnAccount.links).where(VpnAccount.panel_id == panel.id)
    )).all()
    out = group_targets([(r[0], r[1]) for r in rows])[:MANY_CAP]
    if out:
        return out

    # 4) nothing stored yet → the panel host itself
    p_host, _ = extract_host(panel.base_url)
    if p_host:
        from app.services import geo
        cc, country, flag = geo.detect(panel.name, host=p_host)
        return [Target(target=panel.base_url, host=p_host, cc=cc, country=country,
                       flag=flag, inbound=str(panel.name or ""), count=0)]
    return []


async def _resolve_ip(host: str) -> str | None:
    import socket
    loop = asyncio.get_running_loop()
    with contextlib.suppress(Exception):
        infos = await loop.getaddrinfo(host, None)
        if infos:
            return infos[0][4][0]
    return None
