"""HTTP host runtime for shared hosting (Phusion Passenger WSGI / Webhook / HTTPS license mount)."""

from __future__ import annotations

import contextlib
import hmac
import json
import logging
from dataclasses import dataclass, field
from http import HTTPStatus
from typing import Any
from urllib.parse import parse_qs

from aiogram import Bot, Dispatcher
from aiogram.types import Update
from aiohttp import web

from app.bot_setup import create_bot, create_dispatcher, set_commands
from app.config import Settings, get_settings
from app.core.context import App, build_app
from app.core.runtime import RuntimeInfo, close_runtime, resolve_runtime
from app.services import botlicense as bl
from app.services import licserver

logger = logging.getLogger(__name__)


class _LicRequestAdapter:
    """Minimal request adapter matching the attributes read by `app.services.licserver` handlers."""

    def __init__(
        self,
        *,
        webapp_state: dict[Any, Any],
        headers: dict[str, str],
        remote: str,
        scheme: str,
        host: str,
        body: bytes,
        mount_prefix: str = "",
        query: str = "",
    ) -> None:
        self.app = webapp_state
        self.headers = headers
        self.remote = remote
        self.scheme = scheme
        self.host = host
        self._body = body
        self.mount_prefix = mount_prefix
        self.query = {k: vals[0] for k, vals in parse_qs(query or "").items() if vals}

    async def json(self) -> Any:
        return json.loads(self._body.decode("utf-8"))

    async def text(self) -> str:
        return self._body.decode("utf-8", errors="replace")


def _ci_headers(headers: dict[str, str]) -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in headers.items():
        out[k] = v
        out[k.title()] = v
        out[k.lower()] = v
    return out


def _json_reply(data: dict[str, Any], status: int = 200) -> tuple[int, list[tuple[str, str]], bytes]:
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    return status, [("Content-Type", "application/json; charset=utf-8")], body


def _aiohttp_response_tuple(resp: web.StreamResponse) -> tuple[int, list[tuple[str, str]], bytes]:
    body = getattr(resp, "body", None)
    if body is None:
        text = getattr(resp, "text", None)
        body = text.encode("utf-8") if isinstance(text, str) else b""
    elif isinstance(body, memoryview):
        body = body.tobytes()
    headers = [(str(k), str(v)) for k, v in resp.headers.items() if str(k).lower() != "content-length"]
    return int(resp.status), headers, bytes(body)


@dataclass
class HostApplication:
    """In-process async web host powering Telegram Webhook + HTTPS license endpoints."""

    config: Settings
    runtime: RuntimeInfo
    app: App
    bot: Bot
    dp: Dispatcher
    vendor_bot: str = ""
    _lic_handlers: dict[tuple[str, str], Any] = field(default_factory=dict, init=False, repr=False)

    def __post_init__(self) -> None:
        self._lic_handlers = {
            ("GET", "/install"): licserver.install,
            ("GET", "/host-package.zip"): licserver.host_package,
            ("GET", "/health"): licserver.health,
            ("POST", "/api/v1/verify"): licserver.verify,
            ("POST", "/api/v1/package"): licserver.package,
            ("POST", "/api/v1/activate"): licserver.activate,
            ("POST", "/api/v1/check"): licserver.check,
            ("POST", "/api/v1/version"): licserver.version,
            ("POST", "/api/v1/managed_update"): licserver.managed_update,
            ("POST", "/api/v1/managed_site"): licserver.managed_site,
            ("POST", "/api/v1/relay_request"): licserver.relay_request,
            ("POST", "/api/v1/relay_status"): licserver.relay_status,
        }

    def webhook_url(self, base_url: str | None = None) -> str | None:
        base = (base_url or self.config.webhook_base_url or "").strip().rstrip("/")
        if not base:
            return None
        return f"{base}/bot/webhook/{self.config.resolved_webhook_secret}"

    async def sync_webhook(self, base_url: str | None = None) -> str | None:
        target = self.webhook_url(base_url)
        if not target:
            return None
        needed_updates = self.dp.resolve_used_update_types()
        current = await self.bot.get_webhook_info()
        if current.url != target or set(current.allowed_updates or []) != set(needed_updates):
            await self.bot.set_webhook(
                url=target,
                secret_token=self.config.resolved_webhook_secret,
                allowed_updates=needed_updates,
            )
        return target

    async def close(self) -> None:
        from app.handlers import get_routers

        with contextlib.suppress(Exception):
            await self.bot.session.close()
        with contextlib.suppress(Exception):
            await self.app.close()
        for router in get_routers():
            router._parent_router = None
        await close_runtime(self.runtime)

    def _valid_webhook_secret(self, path_secret: str | None, headers: dict[str, str]) -> bool:
        expected = self.config.resolved_webhook_secret
        header_secret = headers.get("x-telegram-bot-api-secret-token") or headers.get(
            "X-Telegram-Bot-Api-Secret-Token"
        )
        if header_secret and hmac.compare_digest(header_secret.strip(), expected):
            return True
        if path_secret and hmac.compare_digest(path_secret.strip(), expected):
            return True
        return False

    def _valid_cron_secret(self, query: str, headers: dict[str, str]) -> bool:
        expected = self.config.resolved_cron_secret
        hdr = headers.get("x-cron-secret") or headers.get("X-Cron-Secret")
        if hdr and hmac.compare_digest(hdr.strip(), expected):
            return True
        qs = parse_qs(query or "")
        for key_name in ("key", "secret", "token"):
            vals = qs.get(key_name)
            if vals and hmac.compare_digest(vals[0].strip(), expected):
                return True
        return False

    async def handle_http(
        self,
        *,
        method: str,
        path: str,
        query: str = "",
        headers: dict[str, str] | None = None,
        body: bytes = b"",
        remote: str = "127.0.0.1",
        scheme: str = "https",
        host: str = "",
    ) -> tuple[int, list[tuple[str, str]], bytes]:
        m = method.upper()
        norm_path = "/" + path.lstrip("/")
        if norm_path != "/" and norm_path.endswith("/"):
            norm_path = norm_path.rstrip("/")
        hdrs = _ci_headers(headers or {})

        if norm_path == "/setup" or norm_path.startswith("/setup/"):
            return _json_reply(
                {"ok": False, "error": "setup_locked", "message": "نصب قبلاً تکمیل شده است."},
                HTTPStatus.FORBIDDEN.value,
            )

        if m == "GET" and norm_path in ("/", "/health"):
            return _json_reply(
                {
                    "ok": True,
                    "service": "SpeediT",
                    "bot": self.vendor_bot or None,
                    "db": self.runtime.db_backend,
                    "redis": self.runtime.redis_backend,
                    "mode": self.runtime.run_mode,
                }
            )

        if m == "GET" and norm_path == "/webapp/speedtest":
            from app.services.speedtest_render import SPEEDTEST_HTML

            return (
                200,
                [("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-store")],
                SPEEDTEST_HTML.encode("utf-8"),
            )

        if m == "GET" and norm_path == "/api/speedtest/ping":
            return _json_reply({"ok": True})

        if m == "GET" and norm_path == "/api/speedtest/down":
            qs = parse_qs(query or "")
            try:
                req_bytes = int((qs.get("bytes") or ["6291456"])[0])
            except ValueError:
                req_bytes = 6_291_456
            total = max(65_536, min(req_bytes, 8_388_608))
            return (
                200,
                [("Content-Type", "application/octet-stream"), ("Cache-Control", "no-store")],
                b"\x55" * total,
            )

        if m == "POST" and norm_path == "/api/speedtest/up":
            return _json_reply({"bytes": len(body)})

        if m == "POST" and norm_path == "/api/speedtest/report":
            import asyncio as _asyncio
            from datetime import datetime, timezone
            from aiogram.types import BufferedInputFile
            from app.services import checkhost as ch
            from app.services.speedtest_render import SpeedtestReport, render_speedtest_png, verify_tg_init_data
            from app.ui.buttons import Kb, green
            from app.utils.text import esc

            try:
                payload = json.loads(body.decode("utf-8"))
            except Exception:
                return _json_reply({"ok": False, "error": "invalid_json"}, 400)
            init_data_raw = str(payload.get("init_data") or "")
            uid = verify_tg_init_data(init_data_raw, self.config.bot_token.get_secret_value())
            if uid is None:
                logger.warning(
                    "Speedtest report 403: init_data_len=%d host=%s",
                    len(init_data_raw),
                    host or hdrs.get("host", ""),
                )
                return _json_reply({"ok": False, "error": "forbidden_init_data"}, 403)
            xff = (hdrs.get("x-forwarded-for") or "").split(",")[0].strip()
            ip = xff or hdrs.get("x-real-ip") or remote
            info: dict[str, str] = {}
            if ip:
                with contextlib.suppress(Exception):
                    info = await _asyncio.wait_for(ch.fetch_host_info(ip, "IP"), timeout=2.5)
            country_str = info.get("country") or "—"
            cc = country_str.split("·", 1)[0].strip()[:2] if "·" in country_str else ""
            brand_name = "Speed iT"
            bot_handle = f"@{self.vendor_bot}" if self.vendor_bot else "@SpeediT_Bot"
            if not self.vendor_bot:
                with contextlib.suppress(Exception):
                    me = await self.bot.me()
                    brand_name = (me.first_name or "Speed iT").strip()
                    bot_handle = f"@{me.username}" if me.username else "@SpeediT_Bot"
            dl = round(float(payload.get("download_mbps") or 0), 1)
            ul = round(float(payload.get("upload_mbps") or 0), 1)
            ping = round(float(payload.get("ping_ms") or 0), 1)
            jit = round(float(payload.get("jitter_ms") or 0), 1)
            rep = SpeedtestReport(
                title="Client Network Speedtest",
                client_ip=ip,
                isp_name=info.get("network_name") or "—",
                country_cc=cc,
                country_label=country_str,
                download_mbps=dl,
                upload_mbps=ul,
                ping_ms=ping,
                jitter_ms=jit,
                timestamp_str=datetime.now(timezone.utc).strftime("%Y-%m-%d · %H:%M UTC"),
                brand_name=brand_name,
                bot_handle=bot_handle,
                config_label="User Device · Live",
            )
            req_host = host or hdrs.get("host", "")
            kb = Kb().row(green("🔄 تست مجدد", web_app=f"https://{req_host}/webapp/speedtest")).markup() if req_host else None
            caption = (
                f"⚡️ <b>گزارش اسپید تست اینترنت شما</b>\n\n"
                f"📥 دانلود: <b>{dl:.1f} Mbps</b>\n"
                f"📤 آپلود: <b>{ul:.1f} Mbps</b>\n"
                f"🏓 پینگ: <b>{ping:.1f} ms</b> · جیتر: <b>{jit:.1f} ms</b>\n"
                f"🌐 آی‌پی فعلی: <code>{esc(ip or '—')}</code> ({esc(country_str)})\n\n"
                f"🤖 <b>Bot:</b> {esc(bot_handle)}"
            )
            try:
                png_bytes = await _asyncio.to_thread(render_speedtest_png, rep)
                await self.bot.send_photo(
                    chat_id=uid,
                    photo=BufferedInputFile(png_bytes, filename="speedtest-report.png"),
                    caption=caption,
                    reply_markup=kb,
                )
            except Exception as exc:
                logger.warning("Speedtest photo send failed for %s: %s", uid, exc)
                await self.bot.send_message(chat_id=uid, text=caption, reply_markup=kb)
            return _json_reply({"ok": True})

        if m in ("GET", "POST") and norm_path == "/cron/tick":
            if not self._valid_cron_secret(query, hdrs):
                return _json_reply({"ok": False, "error": "forbidden"}, 403)
            from app.services.host_cron import run_cron_tick

            qs = parse_qs(query or "")
            force = (qs.get("force", ["0"])[0] or "").lower() in ("1", "true", "yes")
            result = await run_cron_tick(self.app, self.bot, force=force)
            return _json_reply(result)

        if m == "POST" and (norm_path == "/bot/webhook" or norm_path.startswith("/bot/webhook/")):
            path_secret = norm_path[len("/bot/webhook/") :] if norm_path.startswith("/bot/webhook/") else None
            if not self._valid_webhook_secret(path_secret, hdrs):
                return _json_reply({"ok": False, "error": "forbidden"}, 403)
            try:
                payload = json.loads(body.decode("utf-8"))
                update = Update.model_validate(payload, context={"bot": self.bot})
            except Exception:
                return _json_reply({"ok": False, "error": "invalid_update"}, 400)
            await self.dp.feed_webhook_update(self.bot, update)
            return _json_reply({"ok": True})

        if norm_path == "/license" or norm_path.startswith("/license/"):
            if not bl.is_vendor(self.app):
                return _json_reply({"ok": False, "error": "not_vendor"}, 404)
            sub = norm_path[len("/license") :] or "/health"
            handler = self._lic_handlers.get((m, sub))
            if handler is None:
                return _json_reply({"ok": False, "error": "not_found"}, 404)
            state = {
                licserver.APP_KEY: self.app,
                licserver.VENDOR_KEY: self.vendor_bot,
                licserver.BOT_KEY: self.bot,
            }
            req = _LicRequestAdapter(
                webapp_state=state,
                headers=hdrs,
                remote=remote,
                scheme=scheme,
                host=host or hdrs.get("host", ""),
                body=body,
                mount_prefix="/license",
                query=query,
            )
            resp = await handler(req)
            return _aiohttp_response_tuple(resp)

        return _json_reply({"ok": False, "error": "not_found"}, HTTPStatus.NOT_FOUND.value)


async def startup_host(config: Settings | None = None, *, sync_webhook: bool = True) -> HostApplication:
    """Initialize DB, Redis/DbRedis, Bot, Dispatcher cleanly for HTTP webhook hosting."""
    cfg = config or get_settings()
    runtime = await resolve_runtime(cfg, for_http_host=True)
    app = build_app(cfg, runtime.session_factory, runtime.redis, runtime.queue)
    bot = create_bot(app)
    dp = create_dispatcher(app, runtime.storage)

    import asyncio as _asyncio
    from app.services.settings import K as _K

    username = ""
    with contextlib.suppress(Exception):
        username = str(await app.settings.get(_K.BOT_USERNAME) or "").strip()

    host_app = HostApplication(config=cfg, runtime=runtime, app=app, bot=bot, dp=dp, vendor_bot=username)

    async def _post_startup() -> None:
        nonlocal username
        import time as _time
        from pathlib import Path as _Path

        if not username:
            with contextlib.suppress(Exception):
                me = await bot.get_me()
                username = me.username or ""
                if username:
                    host_app.vendor_bot = username
                    await app.settings.set(_K.BOT_USERNAME, username)

        stamp = _Path("tmp/.host_synced")
        recently_synced = False
        if stamp.is_file():
            with contextlib.suppress(Exception):
                recently_synced = (_time.time() - float(stamp.read_text().strip() or 0)) < 6 * 3600

        if not recently_synced:
            with contextlib.suppress(Exception):
                await bl.auto_activate(app, username)
            with contextlib.suppress(Exception):
                await set_commands(bot, app)
            if sync_webhook and cfg.webhook_base_url:
                with contextlib.suppress(Exception):
                    await host_app.sync_webhook()
            with contextlib.suppress(Exception):
                stamp.parent.mkdir(parents=True, exist_ok=True)
                stamp.write_text(str(int(_time.time())), encoding="utf-8")

    _asyncio.create_task(_post_startup())
    return host_app
