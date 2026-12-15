"""License server, run by the seller's bot only (vendor mode, see app.services.botlicense).

Customers install with `bash <(curl -fsSL <public url>/install)` and their license code. Endpoints:

  GET  /install            installer bootstrap (the seller's install.sh with this server's address)
  GET  /health             liveness
  POST /api/v1/verify      {code, bot_id?}            -> is the code usable (for this bot)?
  POST /api/v1/package     {code}                     -> the bot's source package (tar.gz)
  POST /api/v1/activate    {code, bot_id, username}   -> binds the code to the bot, returns a signed lease
  POST /api/v1/check       {bot_id, nonces, challenge} -> signed list of revoked codes and the seller's lock
  POST /api/v1/version     {code}                     -> build id of the current package (for updates)
  POST /api/v1/managed_site {code, bot_id, domain}    -> hosted tenant sets/clears its website domain

Only codes this bot issued (`IssuedBotLicense`) are accepted. Every answer that unlocks something is
signed with the seller's key, so a fake server cannot be used to activate a bot.
"""

from __future__ import annotations

import asyncio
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
BOT_KEY = web.AppKey("vipbot_bot", Any)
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
    "not_hosted": "این ربات روی سرور میزبانی پیدا نشد.",
    "provider_busy": "سرویس میزبانی موقتاً در دسترس نیست؛ چند دقیقه بعد دوباره تلاش کنید.",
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
        head = (git / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
        if not head.startswith("ref: "):
            return head[:40] or None
        ref = head[5:]
        loose = git / ref
        if loose.is_file():
            return loose.read_text(encoding="utf-8", errors="replace").strip()[:40] or None
        for line in (git / "packed-refs").read_text(encoding="utf-8", errors="replace").splitlines():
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


def _compiled_payload(source: Path, rel: Path) -> tuple[Path, bytes] | None:
    """For an `app/**/*.py` file, its bytecode (.pyc) and the path to ship it at, so a customer's server
    never holds the readable source. The bytecode is built with THIS interpreter, which is the same CPython
    (python:3.12-slim) the delivered image runs, so it loads without recompiling. Other files are shipped
    as-is (migrations stay .py: Alembic discovers them by name)."""
    import py_compile
    import tempfile

    if rel.parts[0] != "app" or rel.suffix != ".py" or rel.name == "__main__.py":
        return None  # app.__main__ is never the entry point here; everything else outside app/ stays source
    out = Path(tempfile.gettempdir()) / f"svb-{os.getpid()}-{rel.name}.pyc"
    try:
        py_compile.compile(str(source / rel), cfile=str(out), doraise=True, optimize=0,
                           invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        data = out.read_bytes()
    except (py_compile.PyCompileError, OSError) as exc:
        raise FileNotFoundError(f"could not compile {rel}: {exc}") from exc
    finally:
        out.unlink(missing_ok=True)
    return rel.with_suffix(".pyc"), data


def build_package(source: Path, *, protect: bool = True) -> Package:
    files = source_files(source)
    if not any(str(f) in ("docker-compose.yml", "app/wsgi.py", "app/main.py") for f in files):
        raise FileNotFoundError("application entrypoint is missing from the source directory")
    build = build_id(source, files)
    buffer = io.BytesIO()
    now = int(time.time())

    def add(arcname: str, data: bytes) -> None:
        info = tarfile.TarInfo(f"SpeedVipBot/{arcname}")
        info.size = len(data)
        info.mtime = now
        info.uid = info.gid = 0
        info.uname = info.gname = "root"
        tar.addfile(info, io.BytesIO(data))

    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for rel in files:
            compiled = _compiled_payload(source, rel) if protect else None
            if compiled is not None:
                arc, data = compiled
                add(str(arc), data)
            else:
                info = tar.gettarinfo(str(source / rel), arcname=f"SpeedVipBot/{rel}")
                info.uid = info.gid = 0
                info.uname = info.gname = "root"
                with open(source / rel, "rb") as handle:
                    tar.addfile(info, handle)
        for name, content in (("BUILD", build + "\n"), (".install-mode", "package\n")):
            add(name, content.encode())
    return Package(build=build, data=buffer.getvalue(), at=time.monotonic())


_packages: dict[tuple[str, bool], Package] = {}


def current_package(source: Path, *, protect: bool = True) -> Package:
    key = (str(source), bool(protect))
    cached = _packages.get(key)
    if cached is not None and time.monotonic() - cached.at < PACKAGE_TTL and cached.build == build_id(source):
        return cached
    package = build_package(source, protect=protect)
    _packages[key] = package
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
    configured = Path(app.config.source_dir)
    if configured.exists() or app.config.source_dir != "/app/source":
        return configured
    # Non-Docker / shared-host installs run directly from the project checkout root.
    repo_root = Path(__file__).resolve().parents[2]
    return repo_root if (repo_root / "app").is_dir() else configured


# ---------------------------------------------------------------------------- handlers


async def install(request: web.Request) -> web.Response:
    app: App = request.app[APP_KEY]
    script_path = _source(app) / "install.sh"
    try:
        script = script_path.read_text(encoding="utf-8")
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


async def _seller_contact(app: App) -> dict[str, Any]:
    """The seller's contact details, sent to customers so they can buy a new license.

    These travel inside the *signed* `check` answer, so a fake server cannot redirect a customer
    to somebody else's address."""
    from app.services.settings import K

    raw = await app.settings.get(K.LICENSE_SELLER_CONTACT)
    raw = raw if isinstance(raw, dict) else {}
    contact = {
        "telegram": str(raw.get("telegram") or "").strip().lstrip("@"),
        "phone": str(raw.get("phone") or "").strip(),
        "email": str(raw.get("email") or "").strip(),
        "site": str(raw.get("site") or "").strip(),
        "note": str(raw.get("note") or "").strip(),
        "price": int(await app.settings.get(K.LICENSE_PRICE) or 0),
        "days": int(await app.settings.get(K.LICENSE_DAYS) or 0),
    }
    return contact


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
    target = str(data.get("target") or "").strip().lower()
    try:
        pkg = current_package(_source(app), protect=(target != "host"))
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


async def host_package(request: web.Request) -> web.StreamResponse:
    """Download an upload-ready ZIP (`SpeediT-Host.zip`) for cPanel / DirectAdmin shared hosting."""
    from app.services.host_package import HOST_ZIP_NAME, build_host_zip

    app: App = request.app[APP_KEY]
    if await _rate_limited(app, request):
        return _error("rate_limited", 429)
    raw_code = str(getattr(request, "query", {}).get("code") or "").strip()
    if not raw_code:
        return _error("invalid")
    try:
        code, item = await _issued(app, raw_code)
    except bl.BotLicenseError as exc:
        return _error(exc.reason if exc.reason in ERROR_MESSAGES else "invalid")
    problem = _usable(code, item, None)
    if problem:
        return _error(problem)
    try:
        zip_bytes = await asyncio.to_thread(
            build_host_zip,
            _source(app),
            bootstrap={
                "license_server": public_url(app, request),
                "license_code": bl._clean(raw_code),
                "vendor_bot": request.app[VENDOR_KEY],
            },
        )
    except (OSError, FileNotFoundError) as exc:
        logger.error("Could not build host ZIP package: %s", exc)
        return _error("no_source", 503)
    async with app.session_factory() as session:
        row = await session.get(IssuedBotLicense, item.id)
        if row is not None:
            row.downloads += 1
            row.last_ip = _ip(request)
            await session.commit()
    return web.Response(
        body=zip_bytes,
        content_type="application/zip",
        headers={"Content-Disposition": f"attachment; filename={HOST_ZIP_NAME}"},
    )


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
    return _json_response({"ok": True, "lease": lease, "vendor_bot": request.app[VENDOR_KEY],
                           "seller": await _seller_contact(app),
                           "github": await _github_sync_payload(app)})


async def _github_sync_payload(app: App) -> dict[str, str]:
    """Creator's GitHub repo/branch/token & release notes, synced automatically to licensed customer bots."""
    from app.services import github_updater
    from app.services.settings import K

    gh = await github_updater.resolve_github_config(app)
    notes = str(await app.settings.get(K.UPDATE_NOTES) or "")[:2000]
    if not gh.configured:
        return {"notes": notes}
    return {
        "repo": gh.repo,
        "branch": gh.branch or "main",
        "token": gh.token,
        "notes": notes,
    }


@_guarded
async def check(request: web.Request, app: App, data: dict[str, Any]) -> web.Response:
    bot_id = _bot_id(data.get("bot_id"))
    nonces = data.get("nonces")
    challenge = str(data.get("challenge") or "")[:64]
    if bot_id is None or not isinstance(nonces, list) or not challenge:
        return _error("bad_request")
    wanted = {int(n) for n in nonces[:200] if isinstance(n, int)}
    revoked: list[int] = []
    reasons: dict[str, dict[str, str]] = {}
    site_enabled = False  # does any live license of THIS bot unlock the website?
    site_domain = ""
    site_state = ""
    async with app.session_factory() as session:
        rows = (await session.execute(select(IssuedBotLicense).where(IssuedBotLicense.nonce.in_(wanted)))).scalars().all()
        for row in rows:
            if (not row.revoked) and row.bound_bot_id == bot_id and row.site_enabled:
                site_enabled = True
            if row.revoked:
                revoked.append(row.nonce)
                reasons[str(row.nonce)] = {"why": "revoked", "note": row.revoke_reason or ""}
            elif row.bound_bot_id is not None and row.bound_bot_id != bot_id:
                revoked.append(row.nonce)
                reasons[str(row.nonce)] = {"why": "used", "note": ""}
            elif row.bound_bot_id == bot_id:
                row.last_check_at = bl.now()
                row.last_ip = _ip(request)
        # codes this server does not know: deleted by the seller (or issued by a server that is gone)
        for nonce in sorted(wanted - {row.nonce for row in rows}):
            revoked.append(nonce)
            reasons[str(nonce)] = {"why": "deleted", "note": ""}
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
        if site_enabled:
            from app.db.models import ManagedBot
            from app.db.models import managed as mstates
            from app.services import managed as msvc

            mb = await session.scalar(
                select(ManagedBot).where(ManagedBot.bot_id == bot_id, ManagedBot.status != mstates.STATUS_REMOVED).limit(1)
            )
            if mb is not None:
                msvc.fold_site_status(app, mb)
                site_domain = mb.site_domain or ""
                site_state = mb.site_state or ""
        await session.commit()
    from app.services.settings import K

    server_ip = str(await app.settings.get(K.LICENSE_DETECTED_IP) or "")
    key = bl.signing_key(app)
    assert key is not None
    result = bl.sign_message(key, {"kind": "check", "bot_id": bot_id, "challenge": challenge, "revoked": revoked,
                                   "reasons": reasons, "lock": "", "codes": list(renewals),
                                   "site": site_enabled, "site_domain": site_domain, "site_state": site_state,
                                   "server_ip": server_ip,
                                   "vendor_bot": request.app[VENDOR_KEY], "servers": await public_urls(app),
                                   "seller": await _seller_contact(app),
                                   "github": await _github_sync_payload(app),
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
    from app.services.settings import K

    notes = str(await app.settings.get(K.UPDATE_NOTES) or "")[:2000]
    return _json_response({"ok": True, "build": build, "notes": notes})


@_guarded
async def managed_update(request: web.Request, app: App, data: dict[str, Any]) -> web.Response:
    """A hosted tenant asks its provider (this seller) to update it. We verify the license + bot id,
    find the tenant and enqueue a rebuild job for the provider's agent."""
    bot_id = _bot_id(data.get("bot_id"))
    if bot_id is None:
        return _error("bad_request")
    code, item = await _issued(app, data.get("code"))
    problem = _usable(code, item, bot_id)
    if problem:
        return _error(problem)
    from app.db.models import ManagedBot
    from app.db.models import managed as mstates
    from app.services import managed as msvc

    async with app.session_factory() as session:
        mb = await session.scalar(
            select(ManagedBot).where(ManagedBot.bot_id == bot_id, ManagedBot.status != mstates.STATUS_REMOVED).limit(1)
        )
        if mb is None:
            return _error("not_hosted")
        if not msvc.agent_ready(app):
            return _error("provider_busy", 503)
        try:
            await msvc.update(app, mb, by=0)
            await session.commit()
        except OSError:
            return _error("provider_busy", 503)
    return _json_response({"ok": True})


@_guarded
async def relay_request(request: web.Request, app: App, data: dict[str, Any]) -> web.Response:
    """A downstream admin bot forwards a paid customer license order to the creator."""
    bot_id = _bot_id(data.get("bot_id"))
    if bot_id is None:
        return _error("bad_request")
    code, item = await _issued(app, data.get("code"))
    problem = _usable(code, item, bot_id)
    if problem:
        return _error(problem)
    try:
        days = max(0, int(data.get("days") or 30))
        order_id = int(data.get("order_id") or 0)
        customer_id = int(data.get("customer_id") or 0)
        customer_paid = max(0, int(data.get("customer_paid") or 0))
    except (TypeError, ValueError):
        return _error("bad_request")
    from app.db.models import BotLicensePlan
    from app.services.settings import K

    async with app.session_factory() as session:
        plan = await session.scalar(
            select(BotLicensePlan)
            .where(BotLicensePlan.is_active.is_(True), BotLicensePlan.days == days)
            .order_by(BotLicensePlan.price)
            .limit(1)
        )
        amount = int(plan.price) if plan is not None else 0
    reqs = dict(await app.settings.get(K.VENDOR_RELAY_REQUESTS) or {})
    next_id = max([int(k) for k in reqs.keys() if str(k).isdigit()] or [0]) + 1
    entry = {
        "id": next_id,
        "bot_id": bot_id,
        "bot_username": str(data.get("bot_username") or "")[:64],
        "order_id": order_id,
        "days": days,
        "customer_id": customer_id,
        "customer_name": str(data.get("customer_name") or "")[:80],
        "customer_paid": customer_paid,
        "amount": amount,
        "status": "awaiting_payment",
        "license_code": "",
        "install_command": "",
        "reject_reason": "",
        "created_at": int(time.time()),
    }
    reqs[str(next_id)] = entry
    await app.settings.set(K.VENDOR_RELAY_REQUESTS, reqs)
    seller_info = await _seller_contact(app)
    tg_handle = str(seller_info.get("telegram") or "").strip().lstrip("@")
    if not tg_handle:
        sup = str(await app.settings.get(K.SUPPORT_USERNAME) or "").strip()
        if sup.startswith("http"):
            payment_info = sup
        else:
            tg_handle = sup.lstrip("@")
            payment_info = ""
    else:
        payment_info = ""
    if tg_handle:
        payment_info = f"@{tg_handle}"
    elif not payment_info:
        vendor_bot = str(request.app.get(VENDOR_KEY) or "").strip().lstrip("@")
        payment_info = f"@{vendor_bot}" if vendor_bot else str(seller_info.get("phone") or "")

    # Push real-time Telegram notification to creator's super-admins with one-click approve/reject buttons
    bot = request.app.get(BOT_KEY)
    if bot is not None:
        from app.keyboards.botlicense import VdCB, kind as bl_kind
        from app.ui.buttons import Kb, green, red
        from app.utils.text import esc, money

        bot_tag = f"@{esc(entry['bot_username'])}" if entry["bot_username"] else f"<code>{entry['bot_id']}</code>"
        cust_name = esc(entry["customer_name"] or str(entry["customer_id"]))
        note_text = (
            f"📥 <b>درخواست جدید لایسنس از ادمین (#{next_id})</b>\n\n"
            f"🤖 ربات ادمین: {bot_tag}\n"
            f"👤 مشتری نهایی: {cust_name} (<code>{entry['customer_id']}</code>)\n"
            f"⏳ مدت: <b>{bl_kind(days)}</b>\n"
            f"💰 هزینه همکار: <b>{money(amount) if amount else 'طبق توافق'}</b>\n"
            f"💵 پرداختی مشتری: {money(customer_paid)}\n\n"
            "پس از دریافت هزینه از ادمین، با یک کلیک تایید و صادر کنید 👇"
        )
        markup = (
            Kb()
            .row(
                green(f"✅ تایید و صدور #{next_id}", VdCB(action="relay_ok", id=next_id)),
                red(f"❌ رد #{next_id}", VdCB(action="relay_no", id=next_id)),
            )
            .markup()
        )
        for admin_id in app.config.admin_ids:
            try:
                await bot.send_message(admin_id, note_text, reply_markup=markup)
            except Exception:
                logger.warning("Could not notify creator admin %s for relay #%s", admin_id, next_id, exc_info=True)

    return _json_response({
        "ok": True,
        "request_id": next_id,
        "status": "awaiting_payment",
        "amount": amount,
        "payment_info": payment_info,
    })


@_guarded
async def relay_status(request: web.Request, app: App, data: dict[str, Any]) -> web.Response:
    """A downstream admin bot polls for the creator's decision & issued license code."""
    bot_id = _bot_id(data.get("bot_id"))
    if bot_id is None:
        return _error("bad_request")
    code, item = await _issued(app, data.get("code"))
    problem = _usable(code, item, bot_id)
    if problem:
        return _error(problem)
    try:
        req_id = int(data.get("request_id") or 0)
    except (TypeError, ValueError):
        return _error("bad_request")
    from app.services.settings import K

    reqs = await app.settings.get(K.VENDOR_RELAY_REQUESTS) or {}
    entry = reqs.get(str(req_id))
    if not isinstance(entry, dict) or int(entry.get("bot_id") or 0) != bot_id:
        return _error("unknown", 404)
    return _json_response({
        "ok": True,
        "request_id": req_id,
        "status": str(entry.get("status") or "awaiting_payment"),
        "license_code": str(entry.get("license_code") or ""),
        "days": int(entry.get("days") or 0),
        "install_command": str(entry.get("install_command") or ""),
        "reject_reason": str(entry.get("reject_reason") or ""),
    })


@_guarded
async def managed_site(request: web.Request, app: App, data: dict[str, Any]) -> web.Response:
    """A hosted tenant sets (or clears) the domain for its own website. We verify the license + bot
    id, find the tenant, and enqueue a site job for the provider's agent — the agent runs the
    tenant's web container, routes the domain through the shared proxy and gets its certificate.

    `domain` empty turns the website off."""
    bot_id = _bot_id(data.get("bot_id"))
    if bot_id is None:
        return _error("bad_request")
    code, item = await _issued(app, data.get("code"))
    problem = _usable(code, item, bot_id)
    if problem:
        return _error(problem)
    # Only a license that actually unlocks the website may drive this.
    if item is None or not item.site_enabled:
        return _error("site_not_enabled", 403)
    from app.db.models import ManagedBot
    from app.db.models import managed as mstates
    from app.services import managed as msvc

    raw_domain = str(data.get("domain") or "").strip()
    domain = msvc.normalize_site_domain(raw_domain) if raw_domain else None
    if raw_domain and domain is None:
        return _error("bad_domain")
    async with app.session_factory() as session:
        mb = await session.scalar(
            select(ManagedBot).where(ManagedBot.bot_id == bot_id, ManagedBot.status != mstates.STATUS_REMOVED).limit(1)
        )
        if mb is None:
            return _error("not_hosted")
        if not msvc.agent_ready(app):
            return _error("provider_busy", 503)
        try:
            if domain:
                await msvc.set_site(app, mb, domain, by=0)
            else:
                await msvc.disable_site(app, mb, by=0)
            await session.commit()
        except OSError:
            return _error("provider_busy", 503)
    return _json_response({"ok": True, "domain": domain or ""})


_public: dict[int, str] = {}  # id(app) -> address set in the panel / found automatically (sync access)


def public_url(app: App, request: web.Request | None = None) -> str:
    """Address customers use: the domain/address set in the panel, else LICENSE_PUBLIC_URL from .env with the
    IP found automatically (when the server's IP changed), else the address the request came to."""
    url = _public.get(id(app)) or (app.config.license_public_url or "").strip().rstrip("/")
    if url:
        return url
    if request is not None:
        prefix = str(getattr(request, "mount_prefix", "") or "").rstrip("/")
        return f"{request.scheme}://{request.host}{prefix}"
    return ""


async def load_public_url(app: App) -> str:
    """Refresh the cached public address from the settings (panel / automatic IP detection)."""
    from app.services.settings import K

    url = str(await app.settings.get(K.LICENSE_PUBLIC_URL) or "").strip().rstrip("/")
    if not url:
        detected = str(await app.settings.get(K.LICENSE_DETECTED_IP) or "")
        configured = (app.config.license_public_url or "").strip().rstrip("/")
        if detected:
            url = with_host(configured, detected) if configured else f"http://{detected}:{app.config.license_server_port}"
    if url:
        _public[id(app)] = url
    else:
        _public.pop(id(app), None)
    return public_url(app)


def with_host(url: str, host: str) -> str:
    """`url` with its host replaced (only when the host is an IP address: a domain is kept)."""
    from urllib.parse import urlsplit, urlunsplit

    parts = urlsplit(url)
    if not parts.hostname or not _is_ip(parts.hostname):
        return url
    netloc = host if parts.port is None else f"{host}:{parts.port}"
    return urlunsplit((parts.scheme, netloc, parts.path, "", "")).rstrip("/")


def _is_ip(value: str) -> bool:
    import ipaddress

    try:
        ipaddress.ip_address(value.strip("[]"))
    except ValueError:
        return False
    return True


async def public_urls(app: App) -> list[str]:
    """Every address of this server customers may use (sent, signed, with each check answer)."""
    from app.services.settings import K

    urls: list[str] = []
    configured = (app.config.license_public_url or "").strip().rstrip("/")
    detected = str(await app.settings.get(K.LICENSE_DETECTED_IP) or "")
    for url in (await load_public_url(app), configured, with_host(configured, detected) if configured and detected else ""):
        if url and url not in urls:
            urls.append(url)
    return urls


def install_command(app: App) -> str | None:
    url = public_url(app)
    return f"bash <(curl -fsSL {url}/install)" if url else None


IP_SOURCES = ("https://api.ipify.org", "https://ifconfig.me/ip", "https://icanhazip.com", "https://ipv4.icanhazip.com",
              "https://checkip.amazonaws.com")


async def detect_public_ip(app: App) -> str | None:
    """This server's public IPv4 address: asked from several services, the answer most of them agree on."""
    import asyncio
    from collections import Counter

    import aiohttp

    async def ask(url: str) -> str | None:
        try:
            async with app.http.get(url, timeout=aiohttp.ClientTimeout(total=8)) as response:
                text = (await response.text()).strip()
        except Exception:
            return None
        return text if _is_ip(text) and ":" not in text else None

    answers = [a for a in await asyncio.gather(*(ask(u) for u in IP_SOURCES)) if a]
    if not answers:
        return None
    ip, votes = Counter(answers).most_common(1)[0]
    return ip if votes >= min(2, len(answers)) else None


async def refresh_public_ip(app: App) -> tuple[str | None, bool]:
    """Detect the public IP; store it when it changed. Returns (ip, changed)."""
    from app.services.settings import K

    ip = await detect_public_ip(app)
    if ip is None:
        return None, False
    changed = ip != await app.settings.get(K.LICENSE_DETECTED_IP)
    if changed:
        await app.settings.set(K.LICENSE_DETECTED_IP, ip)
    await load_public_url(app)
    return ip, changed


def create_web_app(app: App, vendor_bot: str = "", *, bot: Any = None) -> web.Application:
    webapp = web.Application(client_max_size=64 * 1024)
    webapp[APP_KEY] = app
    webapp[VENDOR_KEY] = vendor_bot
    if bot is not None:
        webapp[BOT_KEY] = bot
    webapp.router.add_get("/install", install)
    webapp.router.add_get("/host-package.zip", host_package)
    webapp.router.add_get("/health", health)
    webapp.router.add_post("/api/v1/verify", verify)
    webapp.router.add_post("/api/v1/package", package)
    webapp.router.add_post("/api/v1/activate", activate)
    webapp.router.add_post("/api/v1/check", check)
    webapp.router.add_post("/api/v1/version", version)
    webapp.router.add_post("/api/v1/managed_update", managed_update)
    webapp.router.add_post("/api/v1/managed_site", managed_site)
    webapp.router.add_post("/api/v1/relay_request", relay_request)
    webapp.router.add_post("/api/v1/relay_status", relay_status)
    return webapp


async def start(app: App, vendor_bot: str = "", *, bot: Any = None) -> web.AppRunner | None:
    """Start the license server in the bot process when this is the seller's bot."""
    if not bl.is_vendor(app):
        return None
    try:
        await load_public_url(app)
    except Exception:  # a settings hiccup must never stop the license server from listening
        logger.warning("Could not load the public license-server address", exc_info=True)
    runner = web.AppRunner(create_web_app(app, vendor_bot or "", bot=bot), access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, "0.0.0.0", app.config.license_server_port)  # noqa: S104 - served to customers
    await site.start()
    logger.info("License server listening on port %s (public: %s)", app.config.license_server_port,
                public_url(app) or "not set")
    return runner
