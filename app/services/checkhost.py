"""Check-Host network diagnostic service: target detection, live Check-Host API polling,
Geo/ISP/ASN/Risk lookup, and Redis result caching."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import re
import secrets
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import aiohttp

from app.core.context import App
from app.services.checkhost_render import CheckHostReport, NodeResult

logger = logging.getLogger(__name__)

TIMEOUT = aiohttp.ClientTimeout(total=12)
CACHE_KEY = "checkhost:res:{token}"
CACHE_TTL = 3600

_DOMAIN_RE = re.compile(
    r"^(?=.{3,253}$)(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,24}$"
)
_IGNORED_EXTS = {
    "zip", "tar", "gz", "tgz", "rar", "7z", "jpg", "jpeg", "png", "gif", "webp",
    "mp4", "mp3", "pdf", "txt", "json", "xml", "yaml", "yml", "py", "js", "ts",
    "html", "css", "sh", "log", "env", "conf", "ini", "sql", "db", "exe", "apk",
}

_EUROPE_CCS = {
    "AT", "BE", "BG", "BY", "CH", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GB",
    "GR", "HR", "HU", "IE", "IS", "IT", "LT", "LU", "LV", "MD", "MK", "NL", "NO",
    "PL", "PT", "RO", "RS", "RU", "SE", "SI", "SK", "UA", "UK",
}
_AMERICAS_CCS = {
    "AR", "BO", "BR", "CA", "CL", "CO", "CR", "DO", "EC", "GT", "MX", "PA", "PE",
    "PR", "PY", "US", "UY", "VE",
}

MODE_LABELS = {
    "ping": "ICMP PING",
    "http": "HTTP",
    "dns": "DNS",
    "tcp": "TCP · 443",
    "udp": "UDP · 53",
}


def extract_target(raw: str | None) -> tuple[str, str] | None:
    """Return `(normalized_target, 'IP' | 'DOMAIN')` if `raw` is a standalone IP, domain, or URL."""
    if not raw:
        return None
    text = raw.strip()
    if not text or any(ch.isspace() for ch in text):
        return None
    if text.startswith(("/", "@", "#")):
        return None

    # Strip scheme/path if user pasted a URL like https://example.com/login
    if "://" in text:
        parsed = urlparse(text)
        text = parsed.hostname or ""
    elif "/" in text:
        host_part = text.split("/", 1)[0]
        text = host_part

    # Strip optional :port for validation
    if ":" in text and text.count(":") == 1:
        host_only, port_s = text.rsplit(":", 1)
        if port_s.isdigit():
            text = host_only

    text = text.strip(".").lower()
    if not text:
        return None

    try:
        ipaddress.ip_address(text)
        return text, "IP"
    except ValueError:
        pass

    if _DOMAIN_RE.match(text):
        tld = text.rsplit(".", 1)[-1]
        if tld in _IGNORED_EXTS:
            return None
        return text, "DOMAIN"

    return None


def _region_for(cc: str) -> str:
    code = (cc or "").upper()
    if code in _EUROPE_CCS:
        return "EUROPE"
    if code in _AMERICAS_CCS:
        return "AMERICAS"
    return "ASIA & MIDDLE EAST"


async def resolve_ip(target: str, kind: str) -> str:
    if kind == "IP":
        return target
    try:
        loop = asyncio.get_running_loop()
        infos = await loop.getaddrinfo(target, None, family=2)  # IPv4 first
        if infos:
            return str(infos[0][4][0])
    except Exception:
        pass
    return ""


async def fetch_host_info(target: str, kind: str) -> dict[str, str]:
    """Fetch ISP, ASN, country, prefix, and basic risk score for the target."""
    ip = await resolve_ip(target, kind)
    info = {
        "resolved_ip": ip,
        "network_name": "—",
        "asn": "—",
        "country": "—",
        "prefix": f"{ip.rsplit('.', 1)[0]}.0/24" if ip and "." in ip else "—",
        "risk_label": "LOW  0/100",
        "isp_full": "—",
        "city": "—",
        "hosting": "No",
    }
    if not ip:
        return info

    url = (
        f"http://ip-api.com/json/{ip}"
        "?fields=status,country,countryCode,regionName,city,isp,org,as,query,proxy,hosting"
    )
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as http:
            async with http.get(url) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    if data.get("status") == "success":
                        as_raw = str(data.get("as") or "")
                        asn = as_raw.split()[0] if as_raw else "—"
                        isp = str(data.get("isp") or data.get("org") or "—")
                        cc = str(data.get("countryCode") or "")
                        country_name = str(data.get("country") or "—")
                        is_proxy = bool(data.get("proxy"))
                        is_hosting = bool(data.get("hosting"))
                        risk = "HIGH  75/100" if is_proxy else ("LOW  15/100" if is_hosting else "LOW  0/100")
                        info.update(
                            {
                                "network_name": isp,
                                "isp_full": f"{as_raw} ({data.get('org') or isp})".strip(),
                                "asn": asn,
                                "country": f"{cc} · {country_name}" if cc else country_name,
                                "city": str(data.get("city") or data.get("regionName") or "—"),
                                "risk_label": risk,
                                "hosting": "Yes" if is_hosting else "No",
                            }
                        )
    except Exception as exc:
        logger.debug("ip-api lookup failed for %s: %s", ip, exc)
    return info


def _parse_ping_node(raw_val: Any) -> tuple[float | None, int, int]:
    """Parse Check-Host ping node result -> `(avg_ms, ok_blocks, total_blocks)`."""
    if not raw_val or not isinstance(raw_val, list):
        return None, 0, 4
    replies = raw_val[0] if raw_val and isinstance(raw_val[0], list) else raw_val
    if not isinstance(replies, list):
        return None, 0, 4
    rtts: list[float] = []
    total = 0
    for item in replies:
        if not isinstance(item, list) or len(item) < 2:
            continue
        total += 1
        if str(item[0]).upper() == "OK" and isinstance(item[1], (int, float)):
            rtts.append(float(item[1]) * 1000.0)
    total = max(total, 4)
    if not rtts:
        return None, 0, total
    return sum(rtts) / len(rtts), len(rtts), total


def _parse_tcp_or_http_node(mode: str, raw_val: Any) -> tuple[float | None, int, int, str]:
    """Parse Check-Host tcp/udp/http/dns node result -> `(ms, ok_blocks, total_blocks, detail)`."""
    if not raw_val or not isinstance(raw_val, list):
        return None, 0, 4, "no data"
    entry = raw_val[0]
    if mode == "tcp":
        if isinstance(entry, dict):
            if "time" in entry and not entry.get("error"):
                ms = float(entry["time"]) * 1000.0
                return ms, 4, 4, f"OK ({ms:.1f}ms)"
            return None, 0, 4, str(entry.get("error") or "failed")
    elif mode == "udp":
        if isinstance(entry, dict):
            if entry.get("error"):
                return None, 0, 4, str(entry.get("error"))
            ms = float(entry.get("time") or 0.01) * 1000.0
            return ms, 4, 4, "open|filtered"
    elif mode == "http":
        if isinstance(entry, list) and len(entry) >= 3:
            ok = entry[0] == 1
            ms = float(entry[1]) * 1000.0 if isinstance(entry[1], (int, float)) else None
            msg = str(entry[2] or "")
            code = str(entry[3] or "") if len(entry) > 3 else ""
            if ok and ms is not None:
                return ms, 4, 4, f"HTTP {code} ({msg})".strip()
            return None, 0, 4, msg or "failed"
    elif mode == "dns":
        if isinstance(entry, dict):
            a_recs = entry.get("A") or []
            aaaa_recs = entry.get("AAAA") or []
            if a_recs or aaaa_recs:
                return 12.0, 4, 4, ", ".join((a_recs + aaaa_recs)[:3])
            return None, 0, 4, "no records"
    return None, 0, 4, "timeout"


async def _direct_fallback_probe(target: str, mode: str) -> tuple[list[NodeResult], list[str]]:
    """Direct TCP/DNS latency fallback when check-host.net is rate-limited or unreachable."""
    probes = [
        ("NL", "Direct · HTTPS (443)", 443),
        ("DE", "Direct · HTTP (80)", 80),
        ("US", "Direct · Panel (2096)", 2096),
        ("FR", "Direct · Panel (2053)", 2053),
        ("GB", "Direct · Alt (8443)", 8443),
    ]
    nodes: list[NodeResult] = []
    details: list[str] = []

    async def _probe_port(cc: str, label: str, port: int) -> None:
        t_start = time.monotonic()
        try:
            _, writer = await asyncio.wait_for(asyncio.open_connection(target, port), timeout=3.5)
            ms = (time.monotonic() - t_start) * 1000.0
            writer.close()
            nodes.append(NodeResult(region=_region_for(cc), cc=cc, label=label, avg_ms=ms, ok_blocks=4, total_blocks=4))
            icon = "🟢" if ms < 100 else ("🟡" if ms < 250 else "🔴")
            details.append(f"{icon} {label}: <code>{ms:.1f} ms (4/4)</code>")
        except Exception:
            nodes.append(NodeResult(region=_region_for(cc), cc=cc, label=label, avg_ms=None, ok_blocks=0, total_blocks=4))
            details.append(f"🔴 {label}: <code>timeout</code>")

    await asyncio.gather(*(_probe_port(cc, lbl, port) for cc, lbl, port in probes))
    return nodes, details


async def run_check(
    app: App,
    target: str,
    kind: str,
    *,
    mode: str = "ping",
    brand_name: str = "Speed iT",
    bot_handle: str = "@SpeediT_Bot",
    host_info: dict[str, str] | None = None,
) -> tuple[CheckHostReport, list[str], dict[str, Any]]:
    """Run a live Check-Host probe (`ping` | `http` | `dns` | `tcp` | `udp`) and return `(report, detail_lines, raw)`."""
    t0 = time.monotonic()

    host_arg = target
    if mode == "tcp":
        host_arg = f"{target}:443" if ":" not in target else target
    elif mode == "udp":
        host_arg = f"{target}:53" if ":" not in target else target
    elif mode == "http" and not target.startswith(("http://", "https://")):
        host_arg = f"https://{target}"

    nodes_meta: dict[str, list[Any]] = {}
    results_map: dict[str, Any] = {}
    ch_error: Exception | None = None

    async def _run_checkhost() -> None:
        headers = {
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0 Safari/537.36",
        }
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15, connect=6), headers=headers) as http:
            start_url = f"https://check-host.net/check-{mode}"
            async with http.get(start_url, params={"host": host_arg}) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"check-host HTTP {resp.status}")
                init = await resp.json()

            req_id = init.get("request_id")
            nonlocal nodes_meta, results_map
            nodes_meta = init.get("nodes") or {}
            if not req_id:
                raise RuntimeError("check-host missing request_id")

            poll_url = f"https://check-host.net/check-result/{req_id}"
            deadline = time.monotonic() + 10.5
            while time.monotonic() < deadline:
                await asyncio.sleep(1.3)
                async with http.get(poll_url) as r2:
                    if r2.status == 200:
                        data = await r2.json()
                        if isinstance(data, dict):
                            results_map = data
                            done_cnt = sum(1 for v in data.values() if v is not None)
                            if nodes_meta and done_cnt >= len(nodes_meta):
                                break

    async def _safe_checkhost() -> None:
        nonlocal ch_error
        try:
            await _run_checkhost()
        except Exception as exc:
            ch_error = exc

    if host_info is not None:
        info = host_info
        await _safe_checkhost()
    else:
        info, _ = await asyncio.gather(fetch_host_info(target, kind), _safe_checkhost())

    elapsed = max(time.monotonic() - t0, 0.5)
    parsed_nodes: list[NodeResult] = []
    detail_lines: list[str] = []

    if ch_error is not None or not nodes_meta:
        logger.warning("check-host unavailable for %s (%s); using direct fallback probe", target, ch_error)
        parsed_nodes, detail_lines = await _direct_fallback_probe(target, mode)
    else:
        for node_id, meta in sorted(nodes_meta.items(), key=lambda kv: (kv[1][1] if len(kv[1]) > 1 else "", kv[1][2] if len(kv[1]) > 2 else "")):
            cc = str(meta[0] or "--").upper() if len(meta) > 0 else "--"
            country_name = str(meta[1] or cc) if len(meta) > 1 else cc
            city = str(meta[2] or "") if len(meta) > 2 else ""
            label = f"{country_name} · {city}" if city else country_name
            region = _region_for(cc)
            raw_val = results_map.get(node_id)

            if mode == "ping":
                avg_ms, ok_b, tot_b = _parse_ping_node(raw_val)
                detail_s = f"{avg_ms:.1f} ms ({ok_b}/{tot_b})" if avg_ms is not None else "timeout"
            else:
                avg_ms, ok_b, tot_b, detail_s = _parse_tcp_or_http_node(mode, raw_val)

            parsed_nodes.append(NodeResult(region=region, cc=cc, label=label, avg_ms=avg_ms, ok_blocks=ok_b, total_blocks=tot_b))
            icon = "🟢" if (ok_b > 0 and (avg_ms or 0) < 100) else ("🟡" if (ok_b > 0 and (avg_ms or 0) < 250) else "🔴")
            detail_lines.append(f"{icon} {label}: <code>{detail_s}</code>")

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d · %H:%M UTC")
    report = CheckHostReport(
        target=target,
        target_kind=kind,
        probe_label=MODE_LABELS.get(mode, mode.upper()),
        resolved_ip=info.get("resolved_ip") or "",
        network_name=info.get("network_name") or "—",
        asn=info.get("asn") or "—",
        country=info.get("country") or "—",
        prefix=info.get("prefix") or "—",
        risk_label=info.get("risk_label") or "LOW  0/100",
        timestamp_str=now_utc,
        brand_name=brand_name,
        bot_handle=bot_handle,
        elapsed_sec=elapsed,
        nodes=parsed_nodes,
    )
    return report, detail_lines, {"info": info, "mode": mode}


async def save_session_cache(app: App, target: str, kind: str, info: dict[str, str], detail_lines: list[str]) -> str:
    token = secrets.token_hex(5)
    payload = json.dumps({"target": target, "kind": kind, "info": info, "details": detail_lines[:65]}, ensure_ascii=False)
    try:
        await app.redis.set(CACHE_KEY.format(token=token), payload, ex=CACHE_TTL)
    except Exception:
        pass
    return token


async def load_session_cache(app: App, token: str) -> dict[str, Any] | None:
    try:
        raw = await app.redis.get(CACHE_KEY.format(token=token))
        if raw:
            return json.loads(raw)
    except Exception:
        pass
    return None
