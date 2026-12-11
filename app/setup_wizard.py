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
        license_code = bl._clean(fields.get("license_code", ""))
        license_server = (fields.get("license_server") or "").strip().rstrip("/")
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
    gh_repo = (fields.get("github_repo") or "").strip()
    gh_branch = (fields.get("github_branch") or "").strip()
    gh_token = (fields.get("github_token") or "").strip()
    if gh_repo:
        env_lines.append(_dotenv_line("GITHUB_REPO", gh_repo))
        env_lines.append(_dotenv_line("GITHUB_BRANCH", gh_branch or "main"))
    if gh_token:
        env_lines.append(_dotenv_line("GITHUB_TOKEN", gh_token))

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


def _render_wizard_html(root: Path, scheme: str, host: str) -> str:
    env = inspect_environment(root)
    boot = env["bootstrap"]
    base_url = html.escape(f"{scheme or 'https'}://{host}" if host else "")
    lic_code = html.escape(boot.get("license_code", ""))
    lic_server = html.escape(boot.get("license_server", ""))
    missing_pkgs = ", ".join(env["missing_required"]) or "همه پکیج‌های ضروری نصب هستند ✅"
    writable_txt = "مجاز ✅" if env["writable"] else "غیرقابل نوشتن ❌ (دسترسی پوشه را بررسی کنید)"
    py_badge = f"{html.escape(env['python'])} {'✅' if env['python_ok'] else '⚠️ (حداقل 3.11 توصیه می‌شود)'}"
    return f"""<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>نصب هوشمند SpeediT روی هاست</title>
<style>
  body {{ font-family: Tahoma, -apple-system, BlinkMacSystemFont, sans-serif; background:#0f172a; color:#e2e8f0; margin:0; padding:24px; }}
  .wrap {{ max-width:760px; margin:0 auto; background:#1e293b; border-radius:16px; padding:24px; box-shadow:0 20px 50px rgba(0,0,0,.4); }}
  h1 {{ margin:0 0 8px; font-size:22px; color:#38bdf8; }}
  .sub {{ color:#94a3b8; font-size:13px; margin-bottom:20px; }}
  .card {{ background:#0f172a; border:1px solid #334155; border-radius:12px; padding:16px; margin-bottom:16px; }}
  .card h3 {{ margin:0 0 10px; font-size:15px; color:#7dd3fc; }}
  label {{ display:block; font-size:13px; margin:10px 0 4px; color:#cbd5e1; }}
  input, select, textarea {{ width:100%; box-sizing:border-box; padding:10px 12px; border-radius:8px; border:1px solid #475569; background:#1e293b; color:#f8fafc; font-size:13px; }}
  .row {{ display:grid; grid-template-columns:1fr 1fr; gap:12px; }}
  .tabs {{ display:flex; gap:10px; margin-bottom:12px; }}
  .tab {{ flex:1; text-align:center; padding:10px; border-radius:8px; border:1px solid #475569; cursor:pointer; background:#1e293b; }}
  .tab.active {{ background:#0284c7; border-color:#38bdf8; color:#fff; font-weight:bold; }}
  .btn {{ background:#16a34a; color:#fff; border:none; border-radius:10px; padding:12px 20px; font-size:15px; font-weight:bold; cursor:pointer; width:100%; margin-top:8px; }}
  .btn.sec {{ background:#334155; font-size:13px; padding:8px 12px; width:auto; margin-top:8px; }}
  .hidden {{ display:none; }}
  .msg {{ padding:12px; border-radius:8px; margin-top:12px; font-size:13px; white-space:pre-wrap; }}
  .ok {{ background:#064e3b; border:1px solid #10b981; color:#d1fae5; }}
  .err {{ background:#7f1d1d; border:1px solid #ef4444; color:#fee2e2; }}
  code {{ background:#020617; padding:3px 6px; border-radius:6px; direction:ltr; display:inline-block; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>🚀 نصب هوشمند SpeediT روی هاست</h1>
  <div class="sub">بدون نیاز به ترمینال — تشخیص خودکار دیتابیس و کش، اتصال خودکار به تلگرام و لایسنس</div>

  <div class="card">
    <h3>🔍 بررسی خودکار محیط هاست</h3>
    <div style="font-size:13px;line-height:1.9">
      • نسخه پایتون: <b>{py_badge}</b><br>
      • دسترسی نوشتن پوشه: <b>{writable_txt}</b><br>
      • وضعیت پکیج‌ها: <b>{html.escape(missing_pkgs)}</b>
    </div>
  </div>

  <form id="setupForm">
    <div class="card">
      <h3>۱) نقش نصب ربات</h3>
      <input type="hidden" name="role" id="roleInput" value="customer">
      <div class="tabs">
        <div class="tab active" onclick="setRole('customer', this)">🛒 خریدار لایسنس</div>
        <div class="tab" onclick="setRole('vendor', this)">👑 سازنده / فروشنده</div>
      </div>

      <div id="customerBox">
        <label>کد لایسنس (SVL-...)</label>
        <input name="license_code" id="license_code" value="{lic_code}" placeholder="SVL-..." dir="ltr">
        <label>آدرس سرور لایسنس فروشنده</label>
        <input name="license_server" id="license_server" value="{lic_server}" placeholder="https://domain.com/license" dir="ltr">
      </div>

      <div id="vendorBox" class="hidden">
        <label>کلید خصوصی امضای سازنده (LICENSE_SIGNING_KEY)</label>
        <textarea name="license_signing_key" id="license_signing_key" rows="2" placeholder="متن کلید خصوصی را بچسبانید یا فایل کلید را آپلود کنید" dir="ltr"></textarea>
        <label>یا آپلود فایل کلید خصوصی (.key / .txt / .json)</label>
        <input type="file" name="signing_key_file">
        <button type="button" class="btn sec" onclick="genKeys()">🔑 ساخت جفت‌کلید جدید امضا</button>
        <div id="genKeyResult" style="font-size:12px;margin-top:8px;color:#fbbf24"></div>
      </div>
    </div>

    <div class="card">
      <h3>۲) اطلاعات ربات تلگرام</h3>
      <label>توکن ربات (@BotFather)</label>
      <input name="bot_token" id="bot_token" required placeholder="123456789:AAE..." dir="ltr">
      <div class="row">
        <div>
          <label>آیدی عددی ادمین اصلی (@userinfobot)</label>
          <input name="admin_ids" id="admin_ids" required placeholder="123456789" dir="ltr">
        </div>
        <div>
          <label>آدرس HTTPS دامنه برای Webhook</label>
          <input name="webhook_base_url" id="webhook_base_url" value="{base_url}" dir="ltr">
        </div>
      </div>
      <label>کلید هوش مصنوعی OpenRouter (اختیاری)</label>
      <input name="openrouter_api_key" placeholder="اختیاری" dir="ltr">
    </div>

    <div class="card">
      <h3>۳) دیتابیس و کش (تشخیص خودکار)</h3>
      <div class="row">
        <div>
          <label>حالت دیتابیس</label>
          <select name="db_mode">
            <option value="auto" selected>خودکار (PostgreSQL در صورت اتصال، وگرنه SQLite)</option>
            <option value="sqlite">فقط SQLite محلی (مناسب cPanel بدون Postgres)</option>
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
      <details style="margin-top:10px;font-size:12px;color:#94a3b8">
        <summary style="cursor:pointer">تنظیمات اختیاری PostgreSQL / Redis (اگر هاست شما دارد یا ریموت است)</summary>
        <div class="row">
          <div><label>Postgres Host</label><input name="postgres_host" value="127.0.0.1" dir="ltr"></div>
          <div><label>Postgres Port</label><input name="postgres_port" value="5432" dir="ltr"></div>
          <div><label>Postgres DB</label><input name="postgres_db" value="speedit" dir="ltr"></div>
          <div><label>Postgres User</label><input name="postgres_user" value="speedit" dir="ltr"></div>
        </div>
        <label>Postgres Password (در صورت خالی بودن خودکار SQLite استفاده می‌شود)</label>
        <input name="postgres_password" type="password" dir="ltr">
        <div class="row">
          <div><label>Redis Host</label><input name="redis_host" placeholder="خالی = خودکار DbRedis" dir="ltr"></div>
          <div><label>Redis Port</label><input name="redis_port" value="6379" dir="ltr"></div>
        </div>
        <label>Redis Password</label>
        <input name="redis_password" type="password" dir="ltr">
      </details>
      <button type="button" class="btn sec" onclick="runProbe()">🧪 تست زنده اتصال‌ها قبل از نصب</button>
      <div id="probeOut"></div>
    </div>

    <div class="card">
      <h3>۴) انتقال فوری از سرور/هاست قبلی و آپدیت گیت‌هاب (اختیاری)</h3>
      <label>اگر از سرور لینوکس یا هاست قبلی فایل بکاپ (<code>speedvipbot-backup-*.tar.gz</code>) دارید انتخاب کنید تا همه اطلاعات یکجا منتقل شود:</label>
      <input type="file" name="backup_file" accept=".tar.gz,.gz">
      <details style="margin-top:10px;font-size:12px;color:#94a3b8">
        <summary style="cursor:pointer">تنظیمات اتصال مستقیم به گیت‌هاب (اختیاری — پرایوت یا پابلیک)</summary>
        <div class="row">
          <div><label>مخزن گیت‌هاب (owner/repo)</label><input name="github_repo" placeholder="owner/SpeedVipBot" dir="ltr"></div>
          <div><label>شاخه (Branch)</label><input name="github_branch" value="main" dir="ltr"></div>
        </div>
        <label>توکن دسترسی پرایوت (GitHub PAT — فقط برای ریپوی Private)</label>
        <input name="github_token" type="password" placeholder="ghp_... / github_pat_..." dir="ltr">
      </details>
    </div>

    <button type="submit" class="btn">✅ شروع نصب و راه‌اندازی کامل</button>
    <div id="result"></div>
  </form>
</div>
<script>
function setRole(role, el) {{
  document.getElementById('roleInput').value = role;
  document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
  el.classList.add('active');
  document.getElementById('customerBox').classList.toggle('hidden', role !== 'customer');
  document.getElementById('vendorBox').classList.toggle('hidden', role !== 'vendor');
}}
async function genKeys() {{
  const r = await fetch('/setup/gen-keys', {{method:'POST'}});
  const d = await r.json();
  if (d.private_key) {{
    document.getElementById('license_signing_key').value = d.private_key;
    document.getElementById('genKeyResult').innerHTML = 'کلید عمومی (برای ثبت در سورس فروش): <br><code>' + d.public_key + '</code>';
  }}
}}
async function runProbe() {{
  const fd = new FormData(document.getElementById('setupForm'));
  const obj = {{}};
  fd.forEach((v, k) => {{ if (typeof v === 'string') obj[k] = v; }});
  const r = await fetch('/setup/probe', {{method:'POST', headers:{{'Content-Type':'application/json'}}, body: JSON.stringify(obj)}});
  const d = await r.json();
  const lines = [];
  for (const k of ['telegram','postgres','redis','license']) if (d[k]) lines.push('• ' + d[k].message);
  document.getElementById('probeOut').innerHTML = '<div class="msg ok">' + lines.join('<br>') + '</div>';
}}
document.getElementById('setupForm').addEventListener('submit', async (e) => {{
  e.preventDefault();
  const resEl = document.getElementById('result');
  resEl.innerHTML = '<div class="msg ok">⏳ در حال نصب، ساخت دیتابیس و تنظیم وب‌هوک… لطفاً صبر کنید.</div>';
  const r = await fetch('/setup/install', {{method:'POST', body: new FormData(e.target)}});
  const d = await r.json();
  if (!d.ok) {{
    resEl.innerHTML = '<div class="msg err">❌ ' + (d.error || 'خطا در نصب') + '</div>';
    return;
  }}
  let warn = (d.warnings && d.warnings.length) ? '<br><br>⚠️ ' + d.warnings.join('<br>⚠️ ') : '';
  let lic = d.license_url ? '<br>🔑 آدرس سرور لایسنس: <code>' + d.license_url + '</code>' : '';
  let bk = d.restored_rows ? '<br>📦 ردیف‌های بازگردانی‌شده از بکاپ: <b>' + d.restored_rows + '</b>' : '';
  resEl.innerHTML = '<div class="msg ok"><b>✅ ربات با موفقیت نصب و راه‌اندازی شد!</b><br>' +
    '🤖 ربات: <b>@' + (d.bot_username || '—') + '</b><br>' +
    '💾 دیتابیس: <b>' + d.db_backend + '</b> · کش: <b>' + d.redis_backend + '</b>' + bk + lic +
    '<br><br>⏱ <b>حتماً یک Cron Job یک‌دقیقه‌ای در cPanel بسازید با این دستور:</b><br><code>' + d.cron_command + '</code>' +
    warn + '<br><br>🔒 صفحه /setup از این لحظه به صورت خودکار قفل شد. می‌توانید وارد ربات شده و /start بزنید.</div>';
}});
</script>
</body>
</html>"""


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

    if m == "GET" and norm in ("/", "/setup"):
        return _html_resp(_render_wizard_html(root, scheme, host))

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
