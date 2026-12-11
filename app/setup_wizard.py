"""Smart zero-terminal Web Setup Wizard (`/setup`) for cPanel / DirectAdmin shared hosting.

Active ONLY until `.env` is written; once installation completes, `/setup*` locks automatically (HTTP 403).
"""

from __future__ import annotations

import base64
import binascii
import contextlib
import html
import importlib.util
import json
import os
import re
import sys
import tempfile
import time
from email.parser import BytesParser
from email.policy import default as email_policy
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import aiohttp
from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.bot_setup import create_bot, create_dispatcher
from app.config import Settings, get_settings
from app.core.context import build_app
from app.core.runtime import close_runtime, probe_postgres, probe_redis, resolve_runtime
from app.services import backup as backup_svc
from app.services import botlicense as bl

_TOKEN_RE = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")
_REQUIRED_PKGS = ("aiogram", "sqlalchemy", "aiosqlite", "cryptography", "alembic", "aiohttp", "segno", "PIL", "jdatetime")
_OPTIONAL_PKGS = ("asyncpg", "redis", "arq")


def is_setup_locked(root: Path) -> bool:
    return (root / ".env").is_file() and not (root / ".env.setup-open").exists()


def read_bootstrap(root: Path) -> dict[str, str]:
    path = root / "bootstrap.json"
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, (str, int, float)) and str(v).strip()}


def inspect_environment(root: Path) -> dict[str, Any]:
    missing_req = [m for m in _REQUIRED_PKGS if importlib.util.find_spec(m) is None]
    installed_opt = [m for m in _OPTIONAL_PKGS if importlib.util.find_spec(m) is not None]
    return {
        "python": sys.version.split()[0],
        "python_ok": sys.version_info >= (3, 11),
        "writable": os.access(root, os.W_OK),
        "missing_required": missing_req,
        "optional_installed": installed_opt,
        "bootstrap": read_bootstrap(root),
        "has_backup_dir": (root / "backups").is_dir(),
    }


def generate_vendor_keypair() -> tuple[str, str]:
    key = Ed25519PrivateKey.generate()
    priv = base64.urlsafe_b64encode(
        key.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    ).decode().rstrip("=")
    pub = base64.urlsafe_b64encode(
        key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    ).decode().rstrip("=")
    return priv, pub


def parse_signing_key_input(raw_text: str, raw_file: bytes | None = None) -> str:
    candidate = raw_file.decode("utf-8", errors="ignore").strip() if raw_file else raw_text.strip()
    if not candidate:
        return ""
    if candidate.startswith("{"):
        with contextlib.suppress(Exception):
            obj = json.loads(candidate)
            if isinstance(obj, dict):
                candidate = str(obj.get("private_key") or obj.get("signing_key") or obj.get("LICENSE_SIGNING_KEY") or "").strip()
    if "LICENSE_SIGNING_KEY=" in candidate:
        for line in candidate.splitlines():
            if line.strip().startswith("LICENSE_SIGNING_KEY="):
                candidate = line.split("=", 1)[1].strip().strip("\"'")
                break
    return candidate


def _validate_private_key(value: str) -> bool:
    try:
        padded = value + "=" * (-len(value) % 4)
        raw = base64.urlsafe_b64decode(padded)
        if len(raw) != 32:
            return False
        Ed25519PrivateKey.from_private_bytes(raw)
        return True
    except (ValueError, binascii.Error):
        return False


def parse_setup_payload(headers: dict[str, str], body: bytes) -> tuple[dict[str, str], dict[str, bytes]]:
    """Parse JSON, urlencoded form, or multipart/form-data (for .tar.gz & .key uploads)."""
    ctype = ""
    for k, v in headers.items():
        if k.lower() == "content-type":
            ctype = v
            break
    lower = ctype.lower()
    if "application/json" in lower:
        data = json.loads(body.decode("utf-8") or "{}")
        return ({str(k): "" if v is None else str(v) for k, v in data.items()}, {})
    if "multipart/form-data" in lower:
        msg = BytesParser(policy=email_policy).parsebytes(
            f"Content-Type: {ctype}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1") + body
        )
        fields: dict[str, str] = {}
        files: dict[str, bytes] = {}
        for part in msg.iter_parts():
            name = part.get_param("name", header="content-disposition")
            if not name:
                continue
            payload = part.get_payload(decode=True) or b""
            filename = part.get_filename()
            if filename:
                if payload:
                    files[str(name)] = payload
            else:
                fields[str(name)] = payload.decode("utf-8", errors="replace").strip()
        return fields, files
    qs = parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)
    return ({k: v[0] for k, v in qs.items()}, {})


def _json_resp(data: dict[str, Any], status: int = 200) -> tuple[int, list[tuple[str, str]], bytes]:
    return (
        status,
        [("Content-Type", "application/json; charset=utf-8"), ("Cache-Control", "no-store")],
        json.dumps(data, ensure_ascii=False).encode("utf-8"),
    )


def _html_resp(content: str, status: int = 200) -> tuple[int, list[tuple[str, str]], bytes]:
    return (
        status,
        [("Content-Type", "text/html; charset=utf-8"), ("Cache-Control", "no-store")],
        content.encode("utf-8"),
    )


def _dotenv_line(k: str, v: str) -> str:
    clean = str(v).replace("\r", "").replace("\n", "")
    if any(ch in clean for ch in (" ", "#", "'", '"', "$")):
        escaped = clean.replace("\\", "\\\\").replace('"', '\\"')
        return f'{k}="{escaped}"'
    return f"{k}={clean}"


async def _verify_bot_token(token: str, http_client: Any = None) -> tuple[bool, str, str]:
    url = f"https://api.telegram.org/bot{token}/getMe"
    own = http_client is None
    client = http_client or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8))
    try:
        async with client.get(url) as resp:
            data = await resp.json(content_type=None)
        if isinstance(data, dict) and data.get("ok") and isinstance(data.get("result"), dict):
            return True, str(data["result"].get("username") or ""), ""
        desc = data.get("description", "invalid token") if isinstance(data, dict) else "invalid response"
        return False, "", str(desc)
    except Exception as exc:
        return False, "", f"{type(exc).__name__}: {exc}"
    finally:
        if own:
            await client.close()


async def _verify_remote_license(server: str, code: str, http_client: Any = None) -> tuple[bool, str]:
    base = server.strip().rstrip("/")
    own = http_client is None
    client = http_client or aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
    try:
        async with client.post(f"{base}/api/v1/verify", json={"code": code}) as resp:
            data = await resp.json(content_type=None)
        if isinstance(data, dict) and data.get("ok"):
            return True, "کد لایسنس تایید شد ✅"
        msg = data.get("message") or data.get("error") or "کد معتبر نیست" if isinstance(data, dict) else "پاسخ نامعتبر"
        return False, str(msg)
    except Exception as exc:
        return False, f"خطا در اتصال به سرور لایسنس: {type(exc).__name__}"
    finally:
        if own:
            await client.close()


def _parse_admin_ids(raw: str) -> list[int]:
    ids: list[int] = []
    for part in re.split(r"[\s,،]+", raw or ""):
        if not part:
            continue
        if not part.isdigit() or int(part) <= 0:
            raise ValueError(f"آیدی ادمین نامعتبر است: {part}")
        ids.append(int(part))
    if not ids:
        raise ValueError("حداقل یک آیدی عددی ادمین وارد کنید.")
    return ids


async def _handle_probe(fields: dict[str, str], http_client: Any = None) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": True}
    token = fields.get("bot_token", "").strip()
    if token:
        if not _TOKEN_RE.match(token):
            out["telegram"] = {"ok": False, "message": "فرمت توکن نامعتبر است."}
        else:
            ok, uname, err = await _verify_bot_token(token, http_client=http_client)
            out["telegram"] = {
                "ok": ok,
                "username": uname,
                "message": f"متصل به @{uname} ✅" if ok else f"خطا: {err}",
            }
    pg_pass = fields.get("postgres_password", "").strip()
    if pg_pass:
        dummy = Settings(
            _env_file=None,
            bot_token="123456789:AAEexampleTokenForTestsOnly0123456789",
            admin_ids="1000",
            secret_key=Fernet.generate_key().decode(),
            postgres_host=fields.get("postgres_host", "127.0.0.1") or "127.0.0.1",
            postgres_port=int(fields.get("postgres_port") or 5432),
            postgres_db=fields.get("postgres_db", "speedit") or "speedit",
            postgres_user=fields.get("postgres_user", "speedit") or "speedit",
            postgres_password=pg_pass,
        )
        ok, err = await probe_postgres(dummy)
        out["postgres"] = {"ok": ok, "message": "PostgreSQL متصل شد ✅" if ok else f"در دسترس نیست ({err}) — SQLite انتخاب می‌شود"}
    else:
        out["postgres"] = {"ok": False, "message": "رمز PostgreSQL خالی است — به‌صورت خودکار SQLite استفاده می‌شود ✅"}

    r_host = fields.get("redis_host", "").strip()
    if r_host:
        dummy_r = Settings(
            _env_file=None,
            bot_token="123456789:AAEexampleTokenForTestsOnly0123456789",
            admin_ids="1000",
            secret_key=Fernet.generate_key().decode(),
            redis_host=r_host,
            redis_port=int(fields.get("redis_port") or 6379),
            redis_password=fields.get("redis_password") or None,
        )
        ok, err = await probe_redis(dummy_r)
        out["redis"] = {"ok": ok, "message": "Redis متصل شد ✅" if ok else f"در دسترس نیست ({err}) — DbRedis استفاده می‌شود"}
    else:
        out["redis"] = {"ok": False, "message": "هاست Redis خالی است — به‌صورت خودکار DbRedis + DbFSMStorage استفاده می‌شود ✅"}

    lic_code = fields.get("license_code", "").strip()
    lic_srv = fields.get("license_server", "").strip()
    if lic_code and lic_srv:
        ok, msg = await _verify_remote_license(lic_srv, lic_code, http_client=http_client)
        out["license"] = {"ok": ok, "message": msg}
    return out


async def _handle_install(
    root: Path,
    fields: dict[str, str],
    files: dict[str, bytes],
    *,
    scheme: str,
    host: str,
    http_client: Any = None,
    skip_network_checks: bool = False,
) -> tuple[int, dict[str, Any]]:
    role = (fields.get("role") or "customer").strip().lower()
    if role not in ("customer", "vendor"):
        return 400, {"ok": False, "error": "نقش نصب نامعتبر است."}

    bot_token = (fields.get("bot_token") or "").strip()
    if not _TOKEN_RE.match(bot_token):
        return 400, {"ok": False, "error": "توکن ربات تلگرام نامعتبر است."}

    try:
        admin_ids = _parse_admin_ids(fields.get("admin_ids", ""))
    except ValueError as exc:
        return 400, {"ok": False, "error": str(exc)}

    warnings: list[str] = []
    bot_username = ""
    if not skip_network_checks:
        ok_tg, bot_username, tg_err = await _verify_bot_token(bot_token, http_client=http_client)
        if not ok_tg:
            warnings.append(f"بررسی آنلاین توکن تلگرام انجام نشد ({tg_err})؛ پس از اتصال اینترنت webhook را تنظیم کنید.")

    signing_key = ""
    license_code = ""
    license_server = ""
    if role == "vendor":
        signing_key = parse_signing_key_input(fields.get("license_signing_key", ""), files.get("signing_key_file"))
        if not signing_key or not _validate_private_key(signing_key):
            return 400, {"ok": False, "error": "کلید خصوصی امضای سازنده (Ed25519) معتبر نیست."}
    else:
        boot = read_bootstrap(root)
        license_code = bl._clean(fields.get("license_code", "") or boot.get("license_code", ""))
        license_server = (fields.get("license_server") or boot.get("license_server") or "").strip().rstrip("/")
        if license_code:
            try:
                parsed = bl.parse_license(license_code)
                if parsed.bot_id not in (0, int(bot_token.split(":", 1)[0])):
                    return 400, {"ok": False, "error": "این کد لایسنس مخصوص ربات دیگری صادر شده است."}
            except bl.BotLicenseError as exc:
                return 400, {"ok": False, "error": f"کد لایسنس معتبر نیست ({exc.reason})."}

    webhook_base = (fields.get("webhook_base_url") or "").strip().rstrip("/")
    if not webhook_base and host:
        webhook_base = f"{scheme or 'https'}://{host}".rstrip("/")

    db_mode = (fields.get("db_mode") or "auto").strip().lower()
    if db_mode not in ("auto", "postgres", "sqlite"):
        db_mode = "auto"
    redis_mode = (fields.get("redis_mode") or "auto").strip().lower()
    if redis_mode not in ("auto", "redis", "db"):
        redis_mode = "auto"

    secret_key = Fernet.generate_key().decode()
    sqlite_file = (root / "data" / "speedit.db").resolve()
    backup_dir = (root / "backups").resolve()
    sqlite_file.parent.mkdir(parents=True, exist_ok=True)
    backup_dir.mkdir(parents=True, exist_ok=True)

    cfg = Settings(
        _env_file=None,
        infra_mode="host",
        db_backend=db_mode,
        sqlite_path=str(sqlite_file),
        postgres_host=(fields.get("postgres_host") or "127.0.0.1").strip() or "127.0.0.1",
        postgres_port=int(fields.get("postgres_port") or 5432),
        postgres_db=(fields.get("postgres_db") or "speedit").strip() or "speedit",
        postgres_user=(fields.get("postgres_user") or "speedit").strip() or "speedit",
        postgres_password=(fields.get("postgres_password") or "").strip() or None,
        redis_mode=redis_mode,
        redis_host=(fields.get("redis_host") or "").strip(),
        redis_port=int(fields.get("redis_port") or 6379),
        redis_password=(fields.get("redis_password") or "").strip() or None,
        run_mode="webhook",
        webhook_base_url=webhook_base or None,
        bot_token=bot_token,
        admin_ids=",".join(str(i) for i in admin_ids),
        secret_key=secret_key,
        license_signing_key=signing_key or None,
        license_code=license_code or None,
        license_server=license_server or None,
        license_public_url=(f"{webhook_base}/license" if role == "vendor" and webhook_base else None),
        openrouter_api_key=(fields.get("openrouter_api_key") or "").strip() or None,
        backup_dir=str(backup_dir),
    )

    runtime = await resolve_runtime(cfg, for_http_host=True)
    app = build_app(cfg, runtime.session_factory, runtime.redis, runtime.queue)
    bot = create_bot(app)
    restored_rows = 0
    try:
        backup_bytes = files.get("backup_file")
        if backup_bytes:
            with tempfile.NamedTemporaryFile(dir=backup_dir, suffix=".tar.gz", delete=False) as tf:
                tf.write(backup_bytes)
                tmp_bk = Path(tf.name)
            try:
                report = await backup_svc.restore_backup(app, tmp_bk, safety_backup=False)
                restored_rows = report.rows
            finally:
                with contextlib.suppress(OSError):
                    tmp_bk.unlink(missing_ok=True)
        elif role == "customer" and license_code:
            with contextlib.suppress(Exception):
                await bl.auto_activate(app, bot_username or None)

        if not skip_network_checks and webhook_base:
            dp = create_dispatcher(app, runtime.storage)
            try:
                await bot.set_webhook(
                    url=f"{webhook_base}/bot/webhook/{cfg.resolved_webhook_secret}",
                    secret_token=cfg.resolved_webhook_secret,
                    allowed_updates=dp.resolve_used_update_types(),
                )
            except Exception as exc:
                warnings.append(f"تنظیم خودکار Webhook ناموفق بود ({type(exc).__name__})؛ از پنل ربات دکمه تنظیم Webhook را بزنید.")
            finally:
                from app.handlers import get_routers

                for router in get_routers():
                    router._parent_router = None
    finally:
        await bot.session.close()
        await app.close()
        await close_runtime(runtime)

    env_lines = [
        "# SpeediT Shared-Host Configuration (generated by /setup)",
        _dotenv_line("INFRA_MODE", "host"),
        _dotenv_line("RUN_MODE", "webhook"),
        _dotenv_line("BOT_TOKEN", bot_token),
        _dotenv_line("ADMIN_IDS", ",".join(str(i) for i in admin_ids)),
        _dotenv_line("SECRET_KEY", secret_key),
        _dotenv_line("WEBHOOK_BASE_URL", webhook_base),
        _dotenv_line("WEBHOOK_SECRET", cfg.resolved_webhook_secret),
        _dotenv_line("CRON_SECRET", cfg.resolved_cron_secret),
        _dotenv_line("DB_BACKEND", "postgres" if runtime.db_backend == "postgresql" else "sqlite"),
        _dotenv_line("SQLITE_PATH", str(sqlite_file)),
        _dotenv_line("REDIS_MODE", runtime.redis_backend),
        _dotenv_line("BACKUP_DIR", str(backup_dir)),
    ]
    if runtime.db_backend == "postgresql" and cfg.postgres_password is not None:
        env_lines.extend(
            [
                _dotenv_line("POSTGRES_HOST", cfg.postgres_host),
                _dotenv_line("POSTGRES_PORT", str(cfg.postgres_port)),
                _dotenv_line("POSTGRES_DB", cfg.postgres_db),
                _dotenv_line("POSTGRES_USER", cfg.postgres_user),
                _dotenv_line("POSTGRES_PASSWORD", cfg.postgres_password.get_secret_value()),
            ]
        )
    if runtime.redis_backend == "redis":
        env_lines.extend(
            [
                _dotenv_line("REDIS_HOST", cfg.redis_host),
                _dotenv_line("REDIS_PORT", str(cfg.redis_port)),
                _dotenv_line("REDIS_PASSWORD", cfg.redis_password.get_secret_value() if cfg.redis_password else ""),
            ]
        )
    if signing_key:
        env_lines.append(_dotenv_line("LICENSE_SIGNING_KEY", signing_key))
        if webhook_base:
            env_lines.append(_dotenv_line("LICENSE_PUBLIC_URL", f"{webhook_base}/license"))
    if license_code:
        env_lines.append(_dotenv_line("LICENSE_CODE", license_code))
    if license_server:
        env_lines.append(_dotenv_line("LICENSE_SERVER", license_server))
    if cfg.openrouter_api_key is not None:
        env_lines.append(_dotenv_line("OPENROUTER_API_KEY", cfg.openrouter_api_key.get_secret_value()))
    if role == "vendor":
        gh_repo = (fields.get("github_repo") or "").strip()
        gh_branch = (fields.get("github_branch") or "").strip()
        gh_token = (fields.get("github_token") or "").strip()
        if gh_repo:
            env_lines.append(_dotenv_line("GITHUB_REPO", gh_repo))
            env_lines.append(_dotenv_line("GITHUB_BRANCH", gh_branch or "main"))
        if gh_token:
            env_lines.append(_dotenv_line("GITHUB_TOKEN", gh_token))

    with contextlib.suppress(OSError):
        (root / ".install-mode").write_text(("self\n" if role == "vendor" else "package\n"), encoding="utf-8")

    tmp_env = root / ".env.tmp"
    final_env = root / ".env"
    tmp_env.write_text("\n".join(env_lines) + "\n", encoding="utf-8")
    os.chmod(tmp_env, 0o600)
    os.replace(tmp_env, final_env)

    with contextlib.suppress(OSError):
        (root / "bootstrap.json").unlink(missing_ok=True)
    restart_file = root / "tmp" / "restart.txt"
    with contextlib.suppress(OSError):
        restart_file.parent.mkdir(parents=True, exist_ok=True)
        restart_file.write_text(str(int(time.time())), encoding="utf-8")
    get_settings.cache_clear()

    cron_url = f"{webhook_base}/cron/tick?key={cfg.resolved_cron_secret}" if webhook_base else f"/cron/tick?key={cfg.resolved_cron_secret}"
    cron_cmd = f'curl -fsS --max-time 30 "{cron_url}" >/dev/null 2>&1'
    return 200, {
        "ok": True,
        "role": role,
        "bot_username": bot_username,
        "db_backend": runtime.db_backend,
        "redis_backend": runtime.redis_backend,
        "webhook_url": f"{webhook_base}/bot/webhook/{cfg.resolved_webhook_secret}" if webhook_base else "",
        "cron_url": cron_url,
        "cron_command": cron_cmd,
        "license_url": f"{webhook_base}/license" if role == "vendor" and webhook_base else "",
        "restored_rows": restored_rows,
        "warnings": warnings,
    }


_WIZARD_HTML = """<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SpeediT — نصب هوشمند روی هاست</title>
<link rel="preconnect" href="https://cdn.jsdelivr.net" crossorigin>
<link rel="preconnect" href="https://fonts.googleapis.com" crossorigin>
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://cdn.jsdelivr.net/gh/rastikerdar/vazirmatn@v33.003/Vazirmatn-font-face.css" rel="stylesheet">
<link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;600&family=Vazirmatn:wght@300;400;500;600;700;800;900&display=swap" rel="stylesheet">
<style>
  :root {
    --bg: #050814;
    --surface: rgba(15, 23, 42, 0.72);
    --card: rgba(12, 18, 34, 0.78);
    --border: rgba(148, 163, 184, 0.16);
    --border-bright: rgba(56, 189, 248, 0.45);
    --text: #f1f5f9;
    --muted: #94a3b8;
    --accent: #38bdf8;
    --accent2: #818cf8;
    --accent3: #34d399;
    --danger: #fb7185;
    --warn: #fbbf24;
  }

  * { box-sizing: border-box; }
  html { scroll-behavior: smooth; }
  body {
    margin: 0;
    min-height: 100vh;
    padding: 36px 16px 64px;
    font-family: 'Vazirmatn', -apple-system, BlinkMacSystemFont, 'Segoe UI', Tahoma, sans-serif;
    background: var(--bg);
    color: var(--text);
    overflow-x: hidden;
    -webkit-font-smoothing: antialiased;
    font-feature-settings: "ss01";
  }

  /* Ambient Aurora & Grid */
  .bg-canvas {
    position: fixed;
    inset: 0;
    z-index: 0;
    pointer-events: none;
    overflow: hidden;
  }
  .bg-grid {
    position: absolute;
    inset: 0;
    background-image:
      linear-gradient(to right, rgba(148, 163, 184, 0.045) 1px, transparent 1px),
      linear-gradient(to bottom, rgba(148, 163, 184, 0.045) 1px, transparent 1px);
    background-size: 42px 42px;
    mask-image: radial-gradient(ellipse 80% 70% at 50% 25%, #000 35%, transparent 100%);
  }
  .orb {
    position: absolute;
    border-radius: 50%;
    filter: blur(95px);
    opacity: 0.42;
    will-change: transform;
  }
  .orb-1 {
    width: 520px; height: 520px;
    top: -160px; right: -120px;
    background: radial-gradient(circle, #0284c7, transparent 70%);
    animation: floatOrb1 16s ease-in-out infinite alternate;
  }
  .orb-2 {
    width: 480px; height: 480px;
    bottom: -140px; left: -120px;
    background: radial-gradient(circle, #6366f1, transparent 70%);
    animation: floatOrb2 20s ease-in-out infinite alternate;
  }
  .orb-3 {
    width: 340px; height: 340px;
    top: 42%; left: 38%;
    background: radial-gradient(circle, rgba(16, 185, 129, 0.5), transparent 72%);
    animation: floatOrb3 14s ease-in-out infinite alternate;
  }
  @keyframes floatOrb1 {
    0% { transform: translate(0, 0) scale(1); }
    100% { transform: translate(-70px, 60px) scale(1.12); }
  }
  @keyframes floatOrb2 {
    0% { transform: translate(0, 0) scale(1); }
    100% { transform: translate(80px, -65px) scale(1.15); }
  }
  @keyframes floatOrb3 {
    0% { transform: translate(-40px, 20px) scale(0.95); }
    100% { transform: translate(50px, -40px) scale(1.1); }
  }

  /* Main Shell */
  .shell {
    position: relative;
    z-index: 1;
    max-width: 840px;
    margin: 0 auto;
    background: var(--surface);
    backdrop-filter: blur(24px) saturate(165%);
    -webkit-backdrop-filter: blur(24px) saturate(165%);
    border: 1px solid var(--border);
    border-radius: 26px;
    padding: 32px;
    box-shadow:
      0 30px 90px rgba(0, 0, 0, 0.58),
      inset 0 1px 0 rgba(255, 255, 255, 0.08);
    animation: shellEnter 0.7s cubic-bezier(.16, 1, .3, 1) both;
  }
  @keyframes shellEnter {
    from { opacity: 0; transform: translateY(22px) scale(0.985); }
    to { opacity: 1; transform: translateY(0) scale(1); }
  }

  /* Header & Brand */
  .hero {
    display: flex;
    flex-direction: column;
    align-items: center;
    text-align: center;
    padding-bottom: 24px;
    margin-bottom: 24px;
    border-bottom: 1px solid rgba(148, 163, 184, 0.12);
  }
  .brand-pill {
    display: inline-flex;
    align-items: center;
    gap: 10px;
    padding: 7px 16px;
    border-radius: 999px;
    background: linear-gradient(135deg, rgba(56, 189, 248, 0.16), rgba(99, 102, 241, 0.16));
    border: 1px solid rgba(56, 189, 248, 0.35);
    font-size: 12px;
    font-weight: 700;
    color: #bae6fd;
    margin-bottom: 14px;
    letter-spacing: 0.2px;
    box-shadow: 0 0 28px rgba(56, 189, 248, 0.16);
  }
  .pulse-dot {
    width: 8px; height: 8px;
    border-radius: 50%;
    background: var(--accent3);
    box-shadow: 0 0 0 0 rgba(52, 211, 153, 0.7);
    animation: pulseRing 2s infinite;
  }
  @keyframes pulseRing {
    0% { box-shadow: 0 0 0 0 rgba(52, 211, 153, 0.7); }
    70% { box-shadow: 0 0 0 8px rgba(52, 211, 153, 0); }
    100% { box-shadow: 0 0 0 0 rgba(52, 211, 153, 0); }
  }
  h1 {
    margin: 0;
    font-size: clamp(22px, 3.6vw, 31px);
    font-weight: 900;
    line-height: 1.35;
    background: linear-gradient(110deg, #f8fafc 15%, #38bdf8 50%, #a5b4fc 85%);
    background-size: 200% auto;
    -webkit-background-clip: text;
    background-clip: text;
    color: transparent;
    animation: shimmerText 6s linear infinite;
  }
  @keyframes shimmerText {
    0% { background-position: 0% center; }
    100% { background-position: 200% center; }
  }
  .sub {
    margin-top: 8px;
    color: var(--muted);
    font-size: 13.5px;
    font-weight: 400;
    max-width: 560px;
    line-height: 1.8;
  }

  /* Interactive Stepper */
  .stepper {
    display: grid;
    grid-template-columns: repeat(4, 1fr);
    gap: 10px;
    margin-bottom: 22px;
  }
  .step-chip {
    display: flex;
    align-items: center;
    justify-content: center;
    gap: 8px;
    padding: 9px 10px;
    border-radius: 12px;
    background: rgba(15, 23, 42, 0.55);
    border: 1px solid rgba(148, 163, 184, 0.12);
    font-size: 12px;
    font-weight: 600;
    color: var(--muted);
    transition: all 0.3s cubic-bezier(.16, 1, .3, 1);
    text-decoration: none;
  }
  .step-chip span.num {
    width: 22px; height: 22px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    border-radius: 7px;
    background: rgba(56, 189, 248, 0.14);
    color: var(--accent);
    font-size: 11px;
    font-weight: 800;
  }
  .step-chip:hover, .step-chip.active {
    border-color: rgba(56, 189, 248, 0.45);
    color: #e0f2fe;
    background: rgba(14, 116, 144, 0.22);
    transform: translateY(-2px);
  }

  /* SSL Warning Banner */
  .ssl-alert {
    display: none;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 12px 16px;
    margin-bottom: 18px;
    border-radius: 14px;
    background: rgba(245, 158, 11, 0.12);
    border: 1px solid rgba(251, 191, 36, 0.4);
    color: #fde68a;
    font-size: 12.5px;
    animation: fadeSlideUp 0.4s ease both;
  }
  .ssl-alert button {
    border: none;
    border-radius: 9px;
    padding: 7px 12px;
    background: #f59e0b;
    color: #0f172a;
    font-family: inherit;
    font-weight: 700;
    font-size: 12px;
    cursor: pointer;
    white-space: nowrap;
  }

  /* Diagnostic Bento Grid */
  .diag-grid {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 12px;
    margin-bottom: 22px;
  }
  .diag-item {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 16px;
    padding: 14px 16px;
    transition: transform 0.25s ease, border-color 0.25s ease;
    animation: fadeSlideUp 0.55s cubic-bezier(.16, 1, .3, 1) both;
  }
  .diag-item:hover {
    transform: translateY(-2px);
    border-color: rgba(56, 189, 248, 0.35);
  }
  .diag-label {
    font-size: 11.5px;
    color: var(--muted);
    margin-bottom: 6px;
    display: flex;
    align-items: center;
    gap: 6px;
  }
  .diag-val {
    font-size: 13px;
    font-weight: 700;
    color: #f8fafc;
    line-height: 1.5;
  }

  /* Glass Cards */
  .card {
    position: relative;
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 20px;
    padding: 22px;
    margin-bottom: 18px;
    transition: border-color 0.3s ease, box-shadow 0.3s ease, transform 0.3s ease;
    animation: fadeSlideUp 0.6s cubic-bezier(.16, 1, .3, 1) both;
  }
  .card:nth-of-type(1) { animation-delay: 0.06s; }
  .card:nth-of-type(2) { animation-delay: 0.12s; }
  .card:nth-of-type(3) { animation-delay: 0.18s; }
  .card:nth-of-type(4) { animation-delay: 0.24s; }
  .card:focus-within {
    border-color: rgba(56, 189, 248, 0.42);
    box-shadow: 0 12px 38px rgba(2, 132, 199, 0.14);
  }
  @keyframes fadeSlideUp {
    from { opacity: 0; transform: translateY(18px); }
    to { opacity: 1; transform: translateY(0); }
  }

  .card-head {
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 14px;
  }
  .card-badge {
    width: 30px; height: 30px;
    border-radius: 10px;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    background: linear-gradient(135deg, rgba(56, 189, 248, 0.22), rgba(99, 102, 241, 0.22));
    border: 1px solid rgba(56, 189, 248, 0.32);
    color: #7dd3fc;
    font-weight: 800;
    font-size: 13px;
    flex-shrink: 0;
  }
  .card h3 {
    margin: 0;
    font-size: 15.5px;
    font-weight: 800;
    color: #e0f2fe;
  }

  /* Segmented Tabs */
  .tabs {
    position: relative;
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 8px;
    padding: 6px;
    border-radius: 14px;
    background: rgba(5, 8, 20, 0.72);
    border: 1px solid var(--border);
    margin-bottom: 16px;
  }
  .tab {
    position: relative;
    z-index: 1;
    text-align: center;
    padding: 12px 14px;
    border-radius: 10px;
    cursor: pointer;
    font-size: 13.5px;
    font-weight: 700;
    color: var(--muted);
    transition: all 0.28s cubic-bezier(.16, 1, .3, 1);
    user-select: none;
  }
  .tab:hover { color: #e2e8f0; }
  .tab.active {
    background: linear-gradient(135deg, #0284c7, #4f46e5);
    color: #fff;
    box-shadow: 0 8px 24px rgba(14, 165, 233, 0.32);
    transform: translateY(-1px);
  }

  /* Inputs & Labels */
  label {
    display: block;
    font-size: 12.5px;
    font-weight: 600;
    margin: 13px 0 6px;
    color: #cbd5e1;
  }
  .input-wrap {
    position: relative;
    display: flex;
    align-items: center;
  }
  input, select, textarea {
    width: 100%;
    padding: 11px 14px;
    border-radius: 12px;
    border: 1px solid rgba(71, 85, 105, 0.65);
    background: rgba(15, 23, 42, 0.85);
    color: #f8fafc;
    font-family: 'Vazirmatn', sans-serif;
    font-size: 13px;
    outline: none;
    transition: border-color 0.22s ease, box-shadow 0.22s ease, background 0.22s ease;
  }
  input[dir="ltr"], textarea[dir="ltr"] {
    font-family: 'JetBrains Mono', 'Vazirmatn', monospace;
    font-size: 12.5px;
  }
  input::placeholder, textarea::placeholder {
    color: #64748b;
  }
  input:focus, select:focus, textarea:focus {
    border-color: var(--accent);
    background: rgba(15, 23, 42, 1);
    box-shadow: 0 0 0 3.5px rgba(56, 189, 248, 0.16);
  }
  .eye-btn {
    position: absolute;
    right: 10px;
    background: rgba(51, 65, 85, 0.55);
    border: 1px solid rgba(148, 163, 184, 0.2);
    color: #cbd5e1;
    border-radius: 8px;
    padding: 4px 8px;
    font-size: 11px;
    cursor: pointer;
    transition: background 0.2s;
  }
  .eye-btn:hover { background: rgba(71, 85, 105, 0.9); }
  .input-wrap input[dir="ltr"] { padding-right: 48px; }

  /* File Upload Styling */
  input[type="file"] {
    padding: 10px 12px;
    border: 1.5px dashed rgba(56, 189, 248, 0.35);
    background: rgba(15, 23, 42, 0.55);
    cursor: pointer;
    transition: border-color 0.25s, background 0.25s;
  }
  input[type="file"]:hover {
    border-color: var(--accent);
    background: rgba(14, 116, 144, 0.12);
  }
  input[type="file"]::file-selector-button {
    margin-left: 12px;
    padding: 7px 14px;
    border: none;
    border-radius: 8px;
    background: linear-gradient(135deg, #0ea5e9, #6366f1);
    color: #fff;
    font-family: 'Vazirmatn', sans-serif;
    font-weight: 700;
    font-size: 12px;
    cursor: pointer;
  }

  .row {
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 14px;
  }

  /* Details / Collapsible */
  details {
    margin-top: 14px;
    border-radius: 14px;
    border: 1px solid rgba(148, 163, 184, 0.14);
    background: rgba(5, 8, 20, 0.45);
    padding: 10px 14px;
    font-size: 12.5px;
    color: var(--muted);
  }
  summary {
    cursor: pointer;
    font-weight: 700;
    color: #bae6fd;
    list-style: none;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }
  summary::-webkit-details-marker { display: none; }
  summary::after {
    content: "▾";
    font-size: 14px;
    transition: transform 0.25s ease;
  }
  details[open] summary::after { transform: rotate(180deg); }

  /* Buttons */
  .btn {
    position: relative;
    overflow: hidden;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 10px;
    width: 100%;
    margin-top: 10px;
    padding: 15px 24px;
    border: none;
    border-radius: 15px;
    background: linear-gradient(135deg, #10b981 0%, #059669 45%, #0284c7 100%);
    background-size: 200% auto;
    color: #fff;
    font-family: 'Vazirmatn', sans-serif;
    font-size: 15.5px;
    font-weight: 800;
    cursor: pointer;
    box-shadow: 0 14px 36px rgba(16, 185, 129, 0.32);
    transition: transform 0.22s ease, box-shadow 0.25s ease, background-position 0.4s ease;
  }
  .btn::before {
    content: "";
    position: absolute;
    top: 0; left: -120%;
    width: 60%; height: 100%;
    background: linear-gradient(110deg, transparent, rgba(255, 255, 255, 0.28), transparent);
    transition: left 0.65s ease;
  }
  .btn:hover:not(:disabled) {
    transform: translateY(-2px);
    background-position: right center;
    box-shadow: 0 18px 44px rgba(16, 185, 129, 0.45);
  }
  .btn:hover:not(:disabled)::before { left: 140%; }
  .btn:active:not(:disabled) { transform: scale(0.99); }
  .btn:disabled { opacity: 0.72; cursor: wait; }

  .btn.sec {
    width: auto;
    margin-top: 12px;
    padding: 10px 16px;
    border-radius: 11px;
    background: linear-gradient(135deg, rgba(51, 65, 85, 0.9), rgba(30, 41, 59, 0.95));
    border: 1px solid rgba(148, 163, 184, 0.24);
    box-shadow: 0 6px 18px rgba(0, 0, 0, 0.25);
    font-size: 12.5px;
    font-weight: 700;
  }
  .btn.sec:hover:not(:disabled) {
    border-color: rgba(56, 189, 248, 0.5);
    box-shadow: 0 8px 24px rgba(56, 189, 248, 0.16);
  }

  .spinner {
    width: 17px; height: 17px;
    border: 2.5px solid rgba(255, 255, 255, 0.32);
    border-top-color: #fff;
    border-radius: 50%;
    animation: spin 0.75s linear infinite;
    display: inline-block;
  }
  @keyframes spin { to { transform: rotate(360deg); } }

  .hidden { display: none !important; }
  .panel-anim { animation: fadeSlideUp 0.32s cubic-bezier(.16, 1, .3, 1) both; }

  /* Result & Probe Messages */
  .msg {
    padding: 15px 18px;
    border-radius: 14px;
    margin-top: 14px;
    font-size: 13px;
    line-height: 1.9;
    white-space: pre-wrap;
    animation: fadeSlideUp 0.35s cubic-bezier(.16, 1, .3, 1) both;
  }
  .ok {
    background: rgba(6, 78, 59, 0.62);
    border: 1px solid rgba(16, 185, 129, 0.52);
    color: #d1fae5;
    box-shadow: 0 10px 28px rgba(16, 185, 129, 0.14);
  }
  .err {
    background: rgba(127, 29, 29, 0.65);
    border: 1px solid rgba(251, 113, 133, 0.55);
    color: #ffe4e6;
  }
  code {
    background: rgba(2, 6, 23, 0.85);
    border: 1px solid rgba(148, 163, 184, 0.2);
    padding: 4px 8px;
    border-radius: 8px;
    direction: ltr;
    display: inline-block;
    font-family: 'JetBrains Mono', monospace;
    font-size: 12px;
    color: #7dd3fc;
    word-break: break-all;
  }
  .copy-btn {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    margin-right: 6px;
    padding: 4px 10px;
    border-radius: 8px;
    border: 1px solid rgba(56, 189, 248, 0.4);
    background: rgba(2, 132, 199, 0.25);
    color: #e0f2fe;
    font-family: 'Vazirmatn', sans-serif;
    font-size: 11.5px;
    font-weight: 700;
    cursor: pointer;
  }
  .copy-btn:hover { background: rgba(2, 132, 199, 0.45); }

  .footer-note {
    text-align: center;
    margin-top: 18px;
    font-size: 11.5px;
    color: #64748b;
  }

  @media (max-width: 720px) {
    .shell { padding: 20px 16px; border-radius: 20px; }
    .diag-grid, .row, .stepper { grid-template-columns: 1fr; }
    .stepper { grid-template-columns: 1fr 1fr; }
  }
</style>
</head>
<body>
<div class="bg-canvas">
  <div class="bg-grid"></div>
  <div class="orb orb-1"></div>
  <div class="orb orb-2"></div>
  <div class="orb orb-3"></div>
</div>

<div class="shell">
  <header class="hero">
    <div class="brand-pill">
      <span class="pulse-dot"></span>
      <span>SpeediT Smart Installer · cPanel / DirectAdmin</span>
    </div>
    <h1>نصب هوشمند و بدون ترمینال SpeediT روی هاست</h1>
    <div class="sub">تشخیص خودکار دیتابیس و کش، اتصال امن Webhook تلگرام، راه‌اندازی لایسنس و بازیابی فوری بکاپ در چند ثانیه</div>
  </header>

  <nav class="stepper" aria-label="مراحل نصب">
    <a class="step-chip active" href="#sec-role"><span class="num">۱</span>نقش ربات</a>
    <a class="step-chip" href="#sec-tg"><span class="num">۲</span>اطلاعات تلگرام</a>
    <a class="step-chip" href="#sec-db"><span class="num">۳</span>دیتابیس و کش</a>
    <a class="step-chip" href="#sec-mig"><span class="num">۴</span>بکاپ و نصب</a>
  </nav>

  <div id="sslAlert" class="ssl-alert">
    <span>⚠️ صفحه با آدرس ناامن <code>http://</code> باز شده است؛ برای تایید Webhook تلگرام بهتر است با <b>HTTPS</b> باز کنید.</span>
    <button type="button" onclick="location.href=location.href.replace(/^http:/,'https:')">ورود با HTTPS</button>
  </div>

  <section class="diag-grid" aria-label="بررسی محیط هاست">
    <div class="diag-item">
      <div class="diag-label">🐍 نسخه پایتون سرور</div>
      <div class="diag-val">__PY_BADGE__</div>
    </div>
    <div class="diag-item">
      <div class="diag-label">📁 دسترسی نوشتن فایل</div>
      <div class="diag-val">__WRITABLE_TXT__</div>
    </div>
    <div class="diag-item">
      <div class="diag-label">📦 وضعیت پکیج‌ها</div>
      <div class="diag-val">__MISSING_PKGS__</div>
    </div>
  </section>

  <form id="setupForm">
    <div class="card" id="sec-role">
      <div class="card-head">
        <span class="card-badge">۱</span>
        <h3>نقش نصب ربات روی هاست</h3>
      </div>
      <input type="hidden" name="role" id="roleInput" value="customer">
      <div class="tabs">
        <div class="tab active" onclick="setRole('customer', this)">🛒 خریدار لایسنس</div>
        <div class="tab" onclick="setRole('vendor', this)">👑 سازنده / فروشنده</div>
      </div>

      <div id="customerBox" class="panel-anim">
        __BOOT_BADGE__
        <label>کد لایسنس (SVL-...)</label>
        <input name="license_code" id="license_code" value="__LIC_CODE__" placeholder="SVL-..." dir="ltr">
        <label>آدرس سرور لایسنس فروشنده</label>
        <input name="license_server" id="license_server" value="__LIC_SERVER__" placeholder="https://domain.com/license" dir="ltr">
      </div>

      <div id="vendorBox" class="hidden panel-anim">
        <label>کلید خصوصی امضای سازنده (LICENSE_SIGNING_KEY)</label>
        <textarea name="license_signing_key" id="license_signing_key" rows="2" placeholder="متن کلید خصوصی را بچسبانید یا فایل کلید را آپلود کنید" dir="ltr"></textarea>
        <label>یا آپلود فایل کلید خصوصی (.key / .txt / .json)</label>
        <input type="file" name="signing_key_file">
        <button type="button" class="btn sec" onclick="genKeys()">🔑 ساخت جفت‌کلید جدید امضا</button>
        <div id="genKeyResult" style="font-size:12.5px;margin-top:10px;color:#fbbf24"></div>
        <details id="vendorGhDetails" style="margin-top:14px">
          <summary>🐙 تنظیمات اتصال مستقیم به گیت‌هاب برای آپدیت‌های سازنده (اختیاری)</summary>
          <div class="row" style="margin-top:8px">
            <div><label>مخزن گیت‌هاب (owner/repo)</label><input name="github_repo" placeholder="owner/SpeedVipBot" dir="ltr"></div>
            <div><label>شاخه (Branch)</label><input name="github_branch" value="main" dir="ltr"></div>
          </div>
          <label>توکن دسترسی پرایوت (GitHub PAT — فقط برای ریپوی Private)</label>
          <div class="input-wrap">
            <input name="github_token" id="github_token" type="password" placeholder="ghp_... / github_pat_..." dir="ltr">
            <button type="button" class="eye-btn" onclick="toggleSecret('github_token', this)">نمایش</button>
          </div>
        </details>
      </div>
    </div>

    <div class="card" id="sec-tg">
      <div class="card-head">
        <span class="card-badge">۲</span>
        <h3>اطلاعات ربات تلگرام و دامنه</h3>
      </div>
      <label>توکن ربات (@BotFather)</label>
      <div class="input-wrap">
        <input name="bot_token" id="bot_token" type="password" required placeholder="123456789:AAE..." dir="ltr">
        <button type="button" class="eye-btn" onclick="toggleSecret('bot_token', this)">نمایش</button>
      </div>
      <div class="row">
        <div>
          <label>آیدی عددی ادمین اصلی (@userinfobot)</label>
          <input name="admin_ids" id="admin_ids" required placeholder="123456789" dir="ltr">
        </div>
        <div>
          <label>آدرس HTTPS دامنه برای Webhook</label>
          <input name="webhook_base_url" id="webhook_base_url" value="__BASE_URL__" placeholder="https://yourdomain.com" dir="ltr">
        </div>
      </div>
      <label>کلید هوش مصنوعی OpenRouter (اختیاری)</label>
      <div class="input-wrap">
        <input name="openrouter_api_key" id="openrouter_api_key" type="password" placeholder="sk-or-v1-... (اختیاری)" dir="ltr">
        <button type="button" class="eye-btn" onclick="toggleSecret('openrouter_api_key', this)">نمایش</button>
      </div>
    </div>

    <div class="card" id="sec-db">
      <div class="card-head">
        <span class="card-badge">۳</span>
        <h3>دیتابیس و کش (تشخیص خودکار)</h3>
      </div>
      <div class="row">
        <div>
          <label>حالت دیتابیس</label>
          <select name="db_mode">
            <option value="auto" selected>خودکار (PostgreSQL در صورت اتصال، وگرنه SQLite)</option>
            <option value="sqlite">فقط SQLite محلی (پیشنهادی برای cPanel بدون Postgres)</option>
            <option value="postgres">PostgreSQL</option>
          </select>
        </div>
        <div>
          <label>حالت Redis</label>
          <select name="redis_mode">
            <option value="auto" selected>خودکار (Redis در صورت اتصال، وگرنه کش داخلی دیتابیس)</option>
            <option value="db">فقط کش داخلی دیتابیس (بدون نیاز به Redis)</option>
            <option value="redis">Redis</option>
          </select>
        </div>
      </div>
      <details>
        <summary>⚙️ تنظیمات اختیاری PostgreSQL / Redis (اگر هاست شما دارد یا ریموت است)</summary>
        <div class="row" style="margin-top:8px">
          <div><label>Postgres Host</label><input name="postgres_host" value="127.0.0.1" dir="ltr"></div>
          <div><label>Postgres Port</label><input name="postgres_port" value="5432" dir="ltr"></div>
          <div><label>Postgres DB</label><input name="postgres_db" value="speedit" dir="ltr"></div>
          <div><label>Postgres User</label><input name="postgres_user" value="speedit" dir="ltr"></div>
        </div>
        <label>Postgres Password (در صورت خالی بودن خودکار SQLite استفاده می‌شود)</label>
        <div class="input-wrap">
          <input name="postgres_password" id="postgres_password" type="password" dir="ltr">
          <button type="button" class="eye-btn" onclick="toggleSecret('postgres_password', this)">نمایش</button>
        </div>
        <div class="row">
          <div><label>Redis Host</label><input name="redis_host" placeholder="خالی = خودکار DbRedis" dir="ltr"></div>
          <div><label>Redis Port</label><input name="redis_port" value="6379" dir="ltr"></div>
        </div>
        <label>Redis Password</label>
        <div class="input-wrap">
          <input name="redis_password" id="redis_password" type="password" dir="ltr">
          <button type="button" class="eye-btn" onclick="toggleSecret('redis_password', this)">نمایش</button>
        </div>
      </details>
      <button type="button" id="probeBtn" class="btn sec" onclick="runProbe()">🧪 تست زنده اتصال‌ها قبل از نصب</button>
      <div id="probeOut"></div>
    </div>

    <div class="card" id="sec-mig">
      <div class="card-head">
        <span class="card-badge">۴</span>
        <h3>انتقال فوری از سرور یا هاست قبلی (اختیاری)</h3>
      </div>
      <label>اگر از سرور لینوکس یا هاست قبلی فایل بکاپ (<code>speedvipbot-backup-*.tar.gz</code>) دارید انتخاب کنید تا همه اطلاعات یکجا منتقل شود:</label>
      <input type="file" name="backup_file" accept=".tar.gz,.gz">
      <div id="customerUpdateInfo" class="msg ok" style="margin-top:12px;padding:10px 14px;font-size:12px">
        🔄 <b>آپدیت خودکار از سرور سازنده:</b> نیازی به وارد کردن گیت‌هاب ندارید؛ پس از نصب، همه آپدیت‌ها خودکار از آدرس و سرور سازنده دریافت می‌شوند.
      </div>
    </div>

    <button type="submit" id="installBtn" class="btn">🚀 شروع نصب و راه‌اندازی کامل SpeediT</button>
    <div id="result"></div>
  </form>

  <div class="footer-note">🔒 پس از تکمیل نصب، مسیر /setup به‌صورت خودکار قفل می‌شود و تنظیمات به صورت رمزنگاری‌شده ذخیره می‌گردند.</div>
</div>

<script>
if (location.protocol === 'http:' && location.hostname !== '127.0.0.1' && location.hostname !== 'localhost') {
  const el = document.getElementById('sslAlert');
  if (el) el.style.display = 'flex';
}

document.querySelectorAll('.step-chip').forEach((chip) => {
  chip.addEventListener('click', () => {
    document.querySelectorAll('.step-chip').forEach(c => c.classList.remove('active'));
    chip.classList.add('active');
  });
});

function toggleSecret(id, btn) {
  const el = document.getElementById(id);
  if (!el) return;
  const show = el.type === 'password';
  el.type = show ? 'text' : 'password';
  btn.textContent = show ? 'مخفی' : 'نمایش';
}

function copyText(text, btn) {
  if (!navigator.clipboard) return;
  navigator.clipboard.writeText(text).then(() => {
    const prev = btn.textContent;
    btn.textContent = '✅ کپی شد';
    setTimeout(() => { btn.textContent = prev; }, 1600);
  });
}

function setRole(role, el) {
  document.getElementById('roleInput').value = role;
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  el.classList.add('active');
  const cb = document.getElementById('customerBox');
  const vb = document.getElementById('vendorBox');
  const cui = document.getElementById('customerUpdateInfo');
  cb.classList.toggle('hidden', role !== 'customer');
  vb.classList.toggle('hidden', role !== 'vendor');
  if (cui) cui.classList.toggle('hidden', role !== 'customer');
}

async function genKeys() {
  const r = await fetch('/setup/gen-keys', {method:'POST'});
  const d = await r.json();
  if (d.private_key) {
    document.getElementById('license_signing_key').value = d.private_key;
    const res = document.getElementById('genKeyResult');
    res.innerHTML = 'کلید عمومی (برای ثبت در سورس فروش): <br><code id="pubKeyCode"></code> ' +
      '<button type="button" class="copy-btn" onclick="copyText(document.getElementById(\\'pubKeyCode\\').textContent, this)">📋 کپی</button>';
    document.getElementById('pubKeyCode').textContent = d.public_key;
  }
}

async function runProbe() {
  const btn = document.getElementById('probeBtn');
  const out = document.getElementById('probeOut');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span> در حال تست اتصال‌ها...';
  try {
    const fd = new FormData(document.getElementById('setupForm'));
    const obj = {};
    fd.forEach((v, k) => { if (typeof v === 'string') obj[k] = v; });
    const r = await fetch('/setup/probe', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify(obj)});
    const d = await r.json();
    const lines = [];
    for (const k of ['telegram','postgres','redis','license']) if (d[k]) lines.push('• ' + d[k].message);
    out.innerHTML = '<div class="msg ok">' + lines.join('<br>') + '</div>';
  } catch (err) {
    out.innerHTML = '<div class="msg err">❌ خطا در ارتباط با سرور تست</div>';
  } finally {
    btn.disabled = false;
    btn.innerHTML = '🧪 تست زنده اتصال‌ها قبل از نصب';
  }
}

document.getElementById('setupForm').addEventListener('submit', async (e) => {
  e.preventDefault();
  const btn = document.getElementById('installBtn');
  const resEl = document.getElementById('result');
  btn.disabled = true;
  btn.innerHTML = '<span class="spinner"></span> در حال نصب، ساخت دیتابیس و تنظیم وب‌هوک…';
  resEl.innerHTML = '<div class="msg ok">⏳ در حال نصب، پیکربندی دیتابیس و اتصال ربات به تلگرام… لطفاً صفحه را نبندید.</div>';
  try {
    const r = await fetch('/setup/install', {method:'POST', body: new FormData(e.target)});
    const d = await r.json();
    if (!d.ok) {
      resEl.innerHTML = '<div class="msg err">❌ ' + (d.error || 'خطا در نصب') + '</div>';
      return;
    }
    let warn = (d.warnings && d.warnings.length) ? '<br><br>⚠️ ' + d.warnings.join('<br>⚠️ ') : '';
    let lic = d.license_url ? '<br>🔑 آدرس سرور لایسنس: <code>' + d.license_url + '</code>' : '';
    let bk = d.restored_rows ? '<br>📦 ردیف‌های بازگردانی‌شده از بکاپ: <b>' + d.restored_rows + '</b>' : '';
    resEl.innerHTML = '<div class="msg ok"><b>✅ ربات با موفقیت نصب و راه‌اندازی شد!</b><br>' +
      '🤖 ربات: <b>@' + (d.bot_username || '—') + '</b><br>' +
      '💾 دیتابیس: <b>' + d.db_backend + '</b> · کش: <b>' + d.redis_backend + '</b>' + bk + lic +
      '<br><br>⏱ <b>حتماً یک Cron Job یک‌دقیقه‌ای در cPanel بسازید با این دستور:</b><br>' +
      '<code id="cronCmdOut"></code> ' +
      '<button type="button" class="copy-btn" onclick="copyText(document.getElementById(\\'cronCmdOut\\').textContent, this)">📋 کپی دستور</button>' +
      '<div style="margin-top:10px;padding:10px 12px;border-radius:10px;background:rgba(2,6,23,.55);border:1px solid rgba(56,189,248,.22);font-size:12px;line-height:1.9">' +
      '<b>📌 آموزش دقیق ثبت Cron Job در cPanel:</b><br>' +
      '۱) در صفحه اصلی cPanel (بخش <b>Tools</b>) پایین بیایید تا قسمت <b>Advanced</b> و روی <b>Cron Jobs</b> کلیک کنید.<br>' +
      '۲) در کادر <b>Add New Cron Job</b> بخش <b>Common Settings</b> را روی <code>Once Per Minute (* * * * *)</code> بگذارید.<br>' +
      '۳) در کادر <b>Command</b> دستور کپی‌شده‌ی بالا را Paste کنید و روی <b>Add New Cron Job</b> بزنید.<br>' +
      '<i>(در DirectAdmin نیز بخش Cron Jobs ← مقدار <code>*</code> در همه فیلدها ← Paste دستور در Command ← Save)</i></div>' +
      warn + '<br><br>🔒 صفحه /setup از این لحظه به صورت خودکار قفل شد. می‌توانید وارد ربات شده و /start بزنید.</div>';
    document.getElementById('cronCmdOut').textContent = d.cron_command;
  } catch (err) {
    resEl.innerHTML = '<div class="msg err">❌ خطای ارتباط با سرور حین نصب</div>';
  } finally {
    btn.disabled = false;
    btn.innerHTML = '🚀 شروع نصب و راه‌اندازی کامل SpeediT';
  }
});
</script>
</body>
</html>"""


def _render_wizard_html(root: Path, scheme: str, host: str) -> str:
    env = inspect_environment(root)
    boot = env["bootstrap"]
    base_url = html.escape(f"{scheme or 'https'}://{host}" if host else "")
    lic_code = html.escape(boot.get("license_code", ""))
    lic_server = html.escape(boot.get("license_server", ""))
    missing_pkgs = ", ".join(env["missing_required"]) or "همه پکیج‌های ضروری نصب هستند ✅"
    writable_txt = "مجاز ✅" if env["writable"] else "غیرقابل نوشتن ❌ (دسترسی پوشه را بررسی کنید)"
    py_badge = f"{html.escape(env['python'])} {'✅' if env['python_ok'] else '⚠️ (حداقل 3.11 توصیه می‌شود)'}"
    boot_badge = (
        '<div class="msg ok" style="margin:0 0 12px;padding:10px 14px;font-size:12px">'
        '✅ اطلاعات لایسنس و آدرس سرور سازنده به‌صورت خودکار از پکیج دریافت شد.'
        '</div>'
        if (lic_code or lic_server)
        else ""
    )
    return (
        _WIZARD_HTML.replace("__BASE_URL__", base_url)
        .replace("__LIC_CODE__", lic_code)
        .replace("__LIC_SERVER__", lic_server)
        .replace("__BOOT_BADGE__", boot_badge)
        .replace("__MISSING_PKGS__", html.escape(missing_pkgs))
        .replace("__WRITABLE_TXT__", writable_txt)
        .replace("__PY_BADGE__", py_badge)
    )


async def handle_setup_http(
    root: Path,
    *,
    method: str,
    path: str,
    query: str = "",
    headers: dict[str, str] | None = None,
    body: bytes = b"",
    scheme: str = "https",
    host: str = "",
    http_client: Any = None,
    skip_network_checks: bool = False,
) -> tuple[int, list[tuple[str, str]], bytes]:
    m = method.upper()
    norm = "/" + path.lstrip("/")
    if norm != "/" and norm.endswith("/"):
        norm = norm.rstrip("/")

    if is_setup_locked(root):
        if norm.startswith("/setup") and "application/json" in (headers or {}).get("Accept", "").lower():
            return _json_resp({"ok": False, "error": "setup_locked"}, 403)
        return _json_resp({"ok": False, "error": "setup_locked", "message": "نصب قبلاً انجام شده و قفل است."}, 403)

    if m in ("GET", "HEAD") and norm in ("/", "/setup"):
        st, hdrs, body_bytes = _html_resp(_render_wizard_html(root, scheme, host))
        return (st, hdrs, b"" if m == "HEAD" else body_bytes)

    if m == "POST" and norm == "/setup/gen-keys":
        priv, pub = generate_vendor_keypair()
        return _json_resp({"ok": True, "private_key": priv, "public_key": pub})

    if m in ("GET", "POST") and norm == "/setup/probe":
        if m == "GET":
            return _json_resp({"ok": True, "env": inspect_environment(root)})
        fields, _ = parse_setup_payload(headers or {}, body)
        return _json_resp(await _handle_probe(fields, http_client=http_client))

    if m == "POST" and norm == "/setup/install":
        fields, files = parse_setup_payload(headers or {}, body)
        status, payload = await _handle_install(
            root,
            fields,
            files,
            scheme=scheme,
            host=host,
            http_client=http_client,
            skip_network_checks=skip_network_checks,
        )
        return _json_resp(payload, status)

    return _json_resp({"ok": False, "setup_required": True, "setup_url": "/setup"}, 503)
