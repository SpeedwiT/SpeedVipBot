"""Automated Iran <-> Kharej Tunnel Manager & Live Installer (BackPack & extensible catalog).

Orchestrates tunnel setup in the exact order required by each tunnel core (e.g. BackPack Reverse:
Iran server first -> then Kharej server automatically), streams live logs into Telegram, measures
live TCP ping, and allows editing ports, restarting, toggling, or deleting tunnels from the bot.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.context import App
from app.services import github_updater
from app.services.settings import K

TUNNEL_CATALOG: dict[str, dict[str, Any]] = {
    "backpack": {
        "title": "BackPack (بک‌پک 🎒)",
        "order": "iran_first",  # Reverse tunnel: Iran listens, Kharej dials Iran
        "transports": ("tcpmux", "tcp", "wsmux", "wssmux", "udp"),
        "default_port": 7070,
        "default_forwards": ["443", "8443"],
    },
    "kariz": {
        "title": "Kariz (کاریز 🌊)",
        "order": "iran_first",  # Supports both reverse (Iran first) and direct (Kharej listens)
        "transports": ("tcpmux", "tcp", "ws", "wss", "quic", "kcp"),
        "modes": ("reverse", "direct"),
        "profiles": ("ultraspeed", "balanced", "gaming"),
        "default_port": 7080,
        "default_forwards": ["443", "8443"],
    },
}

_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{2,24}$")


@dataclass
class TunnelOpStatus:
    state: str  # idle | running | done | failed
    op: str = ""
    name: str = ""
    step: str = ""
    iran_status: str = ""
    kharej_status: str = ""
    error: str = ""
    log_tail: str = ""


def is_supported_env(app: App) -> bool:
    return not github_updater.is_host_environment(app)


def valid_tunnel_name(raw: str) -> str | None:
    s = (raw or "").strip()
    return s if _NAME_RE.match(s) else None


def generate_token() -> str:
    return secrets.token_hex(16)


def parse_forward_ports(raw: str) -> list[str]:
    """Parse comma/space-separated port mappings like `443, 8443, 2053=127.0.0.1:2053`."""
    items = [p.strip() for p in re.split(r"[\s,،]+", (raw or "").strip()) if p.strip()]
    cleaned: list[str] = []
    for item in items:
        if "=" in item or "-" in item:
            cleaned.append(item)
        elif item.isdigit() and 1 <= int(item) <= 65535:
            cleaned.append(item)
    return cleaned


async def get_tunnels(app: App) -> list[dict[str, Any]]:
    raw = await app.settings.get(K.TUNNEL_CONFIGS)
    return [dict(x) for x in raw if isinstance(x, dict)] if isinstance(raw, list) else []


async def get_tunnel(app: App, name: str) -> dict[str, Any] | None:
    for item in await get_tunnels(app):
        if str(item.get("name")) == name:
            return item
    return None


async def upsert_tunnel(app: App, entry: dict[str, Any]) -> None:
    items = await get_tunnels(app)
    name = str(entry.get("name") or "")
    updated = [x for x in items if str(x.get("name")) != name]
    updated.append(dict(entry))
    await app.settings.set(K.TUNNEL_CONFIGS, updated)


async def delete_tunnel_record(app: App, name: str) -> None:
    items = await get_tunnels(app)
    updated = [x for x in items if str(x.get("name")) != name]
    await app.settings.set(K.TUNNEL_CONFIGS, updated)


def _ctrl(app: App) -> Path:
    return Path(app.config.control_dir)


def start_tunnel_op(app: App, op: str, tunnel: dict[str, Any]) -> str:
    ctrl = _ctrl(app)
    ctrl.mkdir(parents=True, exist_ok=True)
    req_id = f"tn-{int(time.time())}-{secrets.token_hex(3)}"
    name = str(tunnel.get("name") or "iran1")
    payload = {
        "id": req_id,
        "op": op,
        "tunnel_type": str(tunnel.get("tunnel_type") or "backpack"),
        "order": str(tunnel.get("order") or "iran_first"),
        "mode": str(tunnel.get("mode") or "reverse"),
        "profile": str(tunnel.get("profile") or "ultraspeed"),
        "kharej_host": str(tunnel.get("kharej_host") or ""),
        "name": name,
        "iran_host": str(tunnel.get("iran_host") or ""),
        "iran_ssh_port": int(tunnel.get("iran_ssh_port") or 22),
        "iran_user": str(tunnel.get("iran_user") or "root"),
        "iran_pass": str(tunnel.get("iran_pass") or ""),
        "tunnel_port": int(tunnel.get("tunnel_port") or 7070),
        "forward_ports": [str(p) for p in (tunnel.get("forward_ports") or ["443"])],
        "transport": str(tunnel.get("transport") or "tcpmux"),
        "token": str(tunnel.get("token") or ""),
    }
    (ctrl / "tunnel_req.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    (ctrl / "tunnel_status.json").write_text(
        json.dumps(
            {
                "id": req_id,
                "state": "running",
                "op": op,
                "name": name,
                "step": "در حال ارسال دستور تانل به سرور لینوکس...",
                "iran_status": "",
                "kharej_status": "",
                "error": "",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (ctrl / "tunnel_log.txt").write_text(f"Starting tunnel operation: {op} ({name})...\n", encoding="utf-8")
    (ctrl / "request.json").write_text(
        json.dumps({"id": req_id, "action": "tunnel", "target": "host"}, ensure_ascii=False),
        encoding="utf-8",
    )
    return req_id


def read_tunnel_op_status(app: App) -> TunnelOpStatus:
    ctrl = _ctrl(app)
    sf = ctrl / "tunnel_status.json"
    if not sf.is_file():
        return TunnelOpStatus(state="idle")
    try:
        data = json.loads(sf.read_text(encoding="utf-8"))
    except Exception:
        return TunnelOpStatus(state="idle")
    log_tail = ""
    lf = ctrl / "tunnel_log.txt"
    if lf.is_file():
        with contextlib.suppress(OSError):
            log_tail = "\n".join(lf.read_text(encoding="utf-8", errors="replace").splitlines()[-15:])
    return TunnelOpStatus(
        state=str(data.get("state") or "idle"),
        op=str(data.get("op") or ""),
        name=str(data.get("name") or ""),
        step=str(data.get("step") or ""),
        iran_status=str(data.get("iran_status") or ""),
        kharej_status=str(data.get("kharej_status") or ""),
        error=str(data.get("error") or ""),
        log_tail=log_tail,
    )


async def measure_tcp_ping(host: str, port: int, timeout: float = 3.0) -> float | None:
    """Measure live TCP handshake latency (ms) to `host:port`."""
    t0 = time.perf_counter()
    try:
        conn = asyncio.open_connection(host, int(port))
        _, writer = await asyncio.wait_for(conn, timeout=timeout)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        writer.close()
        with contextlib.suppress(Exception):
            await writer.wait_closed()
        return round(elapsed_ms, 1)
    except Exception:
        return None


def diagnose_tunnel_error(error: str, log_tail: str = "") -> str:
    combined = f"{error}\n{log_tail}".lower()
    if "permission denied" in combined or "authentication" in combined or "wrong password" in combined:
        return "رمز عبور یا نام کاربری SSH سرور ایران اشتباه است؛ اطلاعات ورود را بررسی و مجدداً تلاش کنید."
    if "connection refused" in combined or "timed out" in combined or "no route to host" in combined:
        return "اتصال SSH به سرور ایران برقرار نشد؛ آی‌پی، پورت SSH و فایروال سرور ایران را بررسی کنید."
    if "port" in combined and ("in use" in combined or "bind" in combined):
        return "پورت تانل یا یکی از پورت‌های فوروارد روی سرور اشغال است؛ پورت دیگری انتخاب کنید."
    if "github" in combined or "curl" in combined or "checksum" in combined:
        return "خطا در دانلود فایل باینری BackPack از گیتهاب؛ دسترسی اینترنت سرور را بررسی کنید."
    return error or "خطای نامشخص هنگام عملیات تانل؛ جزئیات لاگ را بررسی کنید."
