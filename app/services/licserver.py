"""License server, run by the seller's bot only (vendor mode, see app.services.botlicense).

Customers install with `bash <(curl -fsSL <public url>/install)` and their license code. Endpoints:

  GET  /install            installer bootstrap (the seller's install.sh with this server's address)
  GET  /health             liveness
  POST /api/v1/verify      {code, bot_id?}            -> is the code usable (for this bot)?
  POST /api/v1/package     {code}                     -> the bot's source package (tar.gz)
  POST /api/v1/activate    {code, bot_id, username}   -> binds the code to the bot, returns a signed lease
  POST /api/v1/check       {bot_id, nonces, challenge} -> signed list of revoked codes and the seller's lock
  POST /api/v1/version     {code}                     -> build id of the current package (for updates)

Only codes this bot issued (`IssuedBotLicense`) are accepted. Every answer that unlocks something is
signed with the seller's key, so a fake server cannot be used to activate a bot.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import os
import tarfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aiohttp import web
from sqlalchemy import select

from app.core.context import App
from app.db.models import IssuedBotLicense
from app.services import botlicense as bl

logger = logging.getLogger(__name__)

APP_KEY = web.AppKey("vipbot_app", App)
VENDOR_KEY = web.AppKey("vendor_bot", str)
RATE_LIMIT = 30  # requests per minute per IP
PACKAGE_TTL = 300.0
EXCLUDE_DIRS = {".git", ".venv", "venv", "backups", "data", "control", "tests", "__pycache__", ".pytest_cache",
                ".ruff_cache", ".github", "node_modules", ".previous"}
EXCLUDE_FILES = {".env", ".env.bak", "docker-compose.override.yml", ".install-mode", "BUILD"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".bak", ".orig", ".swp", ".log")
INSTALL_MARKER = 'LICENSE_SERVER=${VIPBOT_LICENSE_SERVER:-}'

ERROR_MESSAGES = {
    "invalid": "کد لایسنس معتبر نیست.",
    "unknown": "این کد توسط این فروشنده صادر نشده است.",
    "used": "این کد قبلاً روی ربات دیگری فعال شده است.",
    "revoked": "این کد لایسنس باطل شده است.",
    "deadline": "مهلت فعال‌سازی این کد تمام شده است.",
    "wrong_bot": "این کد برای ربات دیگری صادر شده است.",
    "rate_limited": "درخواست‌ها زیاد است؛ یک دقیقه دیگر تلاش کنید.",
    "bad_request": "درخواست نامعتبر است.",
    "no_source": "بسته‌ی نصب روی سرور فروشنده در دسترس نیست.",
}


def _dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False)


def _json_response(data: dict[str, Any], status: int = 200) -> web.Response:
    return web.json_response(data, status=status, dumps=_dumps)


def _error(code: str, status: int = 400) -> web.Response:
    return _json_response({"ok": False, "error": code, "message": ERROR_MESSAGES.get(code, code)}, status)


# ---------------------------------------------------------------------------- package


@dataclass
class Package:
    build: str
    data: bytes
    at: float


def _included(rel: Path) -> bool:
    parts = rel.parts
    if any(part in EXCLUDE_DIRS for part in parts[:-1]):
        return False
    name = parts[-1]
    return name not in EXCLUDE_FILES and not name.endswith(EXCLUDE_SUFFIXES) and name not in EXCLUDE_DIRS


def source_files(source: Path) -> list[Path]:
    files: list[Path] = []
    for root, dirs, names in os.walk(source):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIRS)
        for name in sorted(names):
            path = Path(root) / name
            rel = path.relative_to(source)
            if path.is_file() and not path.is_symlink() and _included(rel):
                files.append(rel)
    return files


def git_commit(source: Path) -> str | None:
    """HEAD commit of a git checkout without the git binary (loose refs and packed-refs)."""
    git = source / ".git"
    try:
        head = (git / "HEAD").read_text().strip()
        if not head.startswith("ref: "):
            return head[:40] or None
        ref = head[5:]
        loose = git / ref
        if loose.is_file():
            return loose.read_text().strip()[:40] or None
        for line in (git / "packed-refs").read_text().splitlines():
            if line.endswith(" " + ref):
                return line.split(" ", 1)[0][:40]
    except OSError:
        return None
    return None


def build_id(source: Path, files: list[Path] | None = None) -> str:
    """Seller's git commit (short), or a content hash when the source is not a git checkout."""
    commit = git_commit(source)
    if commit:
        return commit[:12]
    digest = hashlib.sha256()
    for rel in files if files is not None else source_files(source):
        digest.update(str(rel).encode())
        digest.update((source / rel).read_bytes())
    return digest.hexdigest()[:12]


def build_package(source: Path) -> Package:
    files = source_files(source)
    if not any(str(f) == "docker-compose.yml" for f in files):
        raise FileNotFoundError("docker-compose.yml is missing from the source directory")
    build = build_id(source, files)
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for rel in files:
            info = tar.gettarinfo(str(source / rel), arcname=f"SpeedVipBot/{rel}")
            info.uid = info.gid = 0
            info.uname = info.gname = "root"
            with open(source / rel, "rb") as handle:
                tar.addfile(info, handle)
        for name, content in (("BUILD", build + "\n"), (".install-mode", "package\n")):
            payload = content.encode()
            info = tarfile.TarInfo(f"SpeedVipBot/{name}")
            info.size = len(payload)
            info.mtime = int(time.time())
            tar.addfile(info, io.BytesIO(payload))
    return Package(build=build, data=buffer.getvalue(), at=time.monotonic())


_packages: dict[str, Package] = {}


def current_package(source: Path) -> Package:
    cached = _packages.get(str(source))
    if cached is not None and time.monotonic() - cached.at < PACKAGE_TTL and cached.build == build_id(source):
        return cached
    package = build_package(source)
    _packages[str(source)] = package
    return package


# ---------------------------------------------------------------------------- helpers


async def _rate_limited(app: App, request: web.Request) -> bool:
    key = f"vipbot:licserver:rl:{_ip(request)}:{int(time.time() // 60)}"
    try:
        count = await app.redis.incr(key)
        if count == 1:
            await app.redis.expire(key, 70)
    except Exception:  # never refuse because of Redis
        return False
    return count > RATE_LIMIT


def _ip(request: web.Request) -> str:
    forwarded = request.headers.get("X-Forwarded-For", "")
    return (forwarded.split(",")[0].strip() or request.remote or "?")[:64]


async def _json(request: web.Request) -> dict[str, Any] | None:
    try:
        data = await request.json()
    except Exception:
        return None
    return data if isinstance(data, dict) else None


async def _issued(app: App, raw: Any) -> tuple[bl.LicenseCode, IssuedBotLicense | None]:
    code = bl.parse_license(str(raw or ""))
    async with app.session_factory() as session:
        item = await session.scalar(select(IssuedBotLicense).where(IssuedBotLicense.nonce == code.nonce))
    return code, item


def _usable(code: bl.LicenseCode, item: IssuedBotLicense | None, bot_id: int | None) -> str | None:
    """Why the code cannot be used (for `bot_id`, when given), or None."""
    if item is None:
        return "unknown"
    if item.revoked:
        return "revoked"
    if bot_id is not None and code.bot_id not in (0, bot_id):
        return "wrong_bot"
    if item.bound_bot_id is not None:
        if bot_id is not None and item.bound_bot_id != bot_id:
            return "used"
        return None  # bound already: downloads/updates keep working
    if bl.now() > code.activate_before:
        return "deadline"
    return None


def _source(app: App) -> Path:
    return Path(app.config.source_dir)


# ---------------------------------------------------------------------------- handlers


async def install(request: web.Request) -> web.Response:
    app: App = request.app[APP_KEY]
    script_path = _source(app) / "install.sh"
    try:
        script = script_path.read_text()
    except OSError:
        return web.Response(status=503, text="echo 'The installer is not available on this server.' >&2; exit 1\n")
    url = public_url(app, request)
    script = script.replace(INSTALL_MARKER, f'LICENSE_SERVER=${{VIPBOT_LICENSE_SERVER:-{url}}}', 1)
    return web.Response(text=script, content_type="text/x-shellscript")


async def health(request: web.Request) -> web.Response:
    return _json_response({"ok": True})


def _guarded(handler: Any) -> Any:
    async def wrapper(request: web.Request) -> web.StreamResponse:
        app: App = request.app[APP_KEY]
        if await _rate_limited(app, request):
            return _error("rate_limited", 429)
        data = await _json(request)
        if data is None:
            return _error("bad_request")
        try:
            return await handler(request, app, data)
        except bl.BotLicenseError as exc:
            return _error(exc.reason if exc.reason in ERROR_MESSAGES else "invalid")

    return wrapper


def _bot_id(value: Any) -> int | None:
    try:
        bot_id = int(value)
    except (TypeError, ValueError):
        return None
    return bot_id if 0 < bot_id < 2**63 else None


@_guarded
async def verify(request: web.Request, app: App, data: dict[str, Any]) -> web.Response:
    code, item = await _issued(app, data.get("code"))
    problem = _usable(code, item, _bot_id(data.get("bot_id")) if data.get("bot_id") else None)
    if problem:
        return _error(problem)
    return _json_response({
        "ok": True, "days": code.days, "permanent": code.permanent, "bot_id": code.bot_id,
        "activate_before": code.activate_before.isoformat(), "bound": item.bound_bot_id is not None,
        "vendor_bot": request.app[VENDOR_KEY],
    })


@_guarded
async def package(request: web.Request, app: App, data: dict[str, Any]) -> web.StreamResponse:
    code, item = await _issued(app, data.get("code"))
    problem = _usable(code, item, None)
    if problem:
        return _error(problem)
    try:
        pkg = current_package(_source(app))
    except (OSError, FileNotFoundError) as exc:
        logger.error("Could not build the install package: %s", exc)
        return _error("no_source", 503)
    async with app.session_factory() as session:
        row = await session.get(IssuedBotLicense, item.id)
        if row is not None:
            row.downloads += 1
            row.last_ip = _ip(request)
            await session.commit()
    return web.Response(body=pkg.data, content_type="application/gzip", headers={
        "Content-Disposition": "attachment; filename=SpeedVipBot.tar.gz", "X-Build": pkg.build,
    })


@_guarded
async def activate(request: web.Request, app: App, data: dict[str, Any]) -> web.Response:
    bot_id = _bot_id(data.get("bot_id"))
    if bot_id is None:
        return _error("bad_request")
    code, item = await _issued(app, data.get("code"))
    async with app.session_factory() as session:
        row = (
            await session.execute(select(IssuedBotLicense).where(IssuedBotLicense.nonce == code.nonce).with_for_update())
        ).scalar_one_or_none()
        problem = _usable(code, row, bot_id)
        if problem:
            return _error(problem)
        assert row is not None
        if row.bound_bot_id is None:
            row.bound_bot_id = bot_id
            row.bound_at = bl.now()
        username = str(data.get("username") or "")[:64] or None
        if username:
            row.bound_username = username
        row.last_ip = _ip(request)
        row.last_check_at = bl.now()
        bound_at = int(row.bound_at.timestamp()) if row.bound_at else int(time.time())
        if row.service_id is not None:
            await bl.recompute_service(session, row.service_id)
        await session.commit()
    key = bl.signing_key(app)
    assert key is not None
    lease = bl.sign_message(key, {"kind": "lease", "nonce": code.nonce, "bot_id": bot_id, "bound_at": bound_at,
                                  "ts": int(time.time())})
    return _json_response({"ok": True, "lease": lease, "vendor_bot": request.app[VENDOR_KEY]})


@_guarded
async def check(request: web.Request, app: App, data: dict[str, Any]) -> web.Response:
    bot_id = _bot_id(data.get("bot_id"))
    nonces = data.get("nonces")
    challenge = str(data.get("challenge") or "")[:64]
    if bot_id is None or not isinstance(nonces, list) or not challenge:
        return _error("bad_request")
    wanted = {int(n) for n in nonces[:200] if isinstance(n, int)}
    revoked: list[int] = []
    async with app.session_factory() as session:
        rows = (await session.execute(select(IssuedBotLicense).where(IssuedBotLicense.nonce.in_(wanted)))).scalars().all()
        for row in rows:
            if row.revoked or (row.bound_bot_id is not None and row.bound_bot_id != bot_id):
                revoked.append(row.nonce)
            elif row.bound_bot_id == bot_id:
                row.last_check_at = bl.now()
                row.last_ip = _ip(request)
        # renewals bought for this bot that it has not activated yet (it activates them on this answer)
        renewals = (
            await session.execute(
                select(IssuedBotLicense.code).where(
                    IssuedBotLicense.bot_id == bot_id,
                    IssuedBotLicense.bound_bot_id.is_(None),
                    IssuedBotLicense.revoked.is_(False),
                    IssuedBotLicense.activate_before > bl.now(),
                    IssuedBotLicense.nonce.not_in(wanted) if wanted else IssuedBotLicense.id.is_not(None),
                )
            )
        ).scalars().all()
        await session.commit()
    key = bl.signing_key(app)
    assert key is not None
    result = bl.sign_message(key, {"kind": "check", "bot_id": bot_id, "challenge": challenge, "revoked": revoked,
                                   "lock": "", "codes": list(renewals), "vendor_bot": request.app[VENDOR_KEY],
                                   "ts": int(time.time())})
    return _json_response({"ok": True, "result": result})


@_guarded
async def version(request: web.Request, app: App, data: dict[str, Any]) -> web.Response:
    code, item = await _issued(app, data.get("code"))
    problem = _usable(code, item, None)
    if problem:
        return _error(problem)
    try:
        build = build_id(_source(app))
    except OSError:
        return _error("no_source", 503)
    return _json_response({"ok": True, "build": build})


def public_url(app: App, request: web.Request | None = None) -> str:
    url = (app.config.license_public_url or "").strip().rstrip("/")
    if url:
        return url
    if request is not None:
        return f"{request.scheme}://{request.host}"
    return ""


def install_command(app: App) -> str | None:
    url = public_url(app)
    return f"bash <(curl -fsSL {url}/install)" if url else None


def create_web_app(app: App, vendor_bot: str = "") -> web.Application:
    webapp = web.Application(client_max_size=64 * 1024)
    webapp[APP_KEY] = app
    webapp[VENDOR_KEY] = vendor_bot
    webapp.router.add_get("/install", install)
    webapp.router.add_get("/health", health)
    webapp.router.add_post("/api/v1/verify", verify)
    webapp.router.add_post("/api/v1/package", package)
    webapp.router.add_post("/api/v1/activate", activate)
    webapp.router.add_post("/api/v1/check", check)
    webapp.router.add_post("/api/v1/version", version)
    return webapp


async def start(app: App, vendor_bot: str = "") -> web.AppRunner | None:
    """Start the license server in the bot process when this is the seller's bot."""
    if not bl.is_vendor(app):
        return None
    runner = web.AppRunner(create_web_app(app, vendor_bot or ""), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", app.config.license_server_port)  # noqa: S104 - served to customers
    await site.start()
    logger.info("License server listening on port %s (public: %s)", app.config.license_server_port,
                public_url(app) or "not set")
    return runner
