"""Managed hosting control plane (seller side).

The seller's bot can't run Docker itself (it lives in a container), so — exactly like the in-bot
updater — it talks to the host agent (`SpeediT agent`) through the bind-mounted control directory:

    control/managed/jobs/<job>.json      a request the bot wrote (provision / start / stop / …)
    control/managed/results/<job>.json   the agent's outcome for that job
    control/managed/status/<slug>.json   the agent's live state for one hosted bot

The agent provisions a separate container + database per hosted bot (its own token, admin id and DB),
starts/stops/restarts/removes it and reports health. This module only writes jobs and reads results, so
it is fully unit-testable without Docker.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import ManagedBot
from app.db.models import managed as M
from app.services.settings import K

JOBS, RESULTS, STATUS = "jobs", "results", "status"
ACTIONS = ("provision", "start", "stop", "restart", "remove", "refresh", "logs", "update",
           "site_set", "site_off")
TOKEN_RE = re.compile(r"^(\d{5,})?:?[A-Za-z0-9_-]{30,}$")


class ManagedError(Exception):
    pass


# --------------------------------------------------------------------------- settings


async def enabled(app: App) -> bool:
    return bool(await app.settings.get(K.MANAGED_HOSTING_ENABLED))


async def capacity(app: App) -> int:
    """Max hosted bots (0 = unlimited)."""
    try:
        return int(await app.settings.get(K.MANAGED_CAPACITY) or 0)
    except (TypeError, ValueError):
        return 0


async def at_capacity(app: App, session: AsyncSession) -> bool:
    cap = await capacity(app)
    if cap <= 0:
        return False
    live = await session.scalar(
        select(func.count(ManagedBot.id)).where(ManagedBot.status != M.STATUS_REMOVED)
    )
    return int(live or 0) >= cap


# --------------------------------------------------------------------------- control dir


def base_dir(app: App) -> Path:
    return Path(app.config.control_dir) / "managed"


def _dir(app: App, name: str) -> Path:
    d = base_dir(app) / name
    d.mkdir(parents=True, exist_ok=True)
    return d


def agent_ready(app: App) -> bool:
    """The host agent is installed and the control directory is writable."""
    from app.services import updater

    if not updater.agent_installed(app):
        return False
    try:
        _dir(app, JOBS)
        return os.access(base_dir(app), os.W_OK)
    except OSError:
        return False


# --------------------------------------------------------------------------- token


def parse_bot_id(token: str) -> int | None:
    head = (token or "").split(":", 1)[0]
    return int(head) if head.isdigit() else None


def looks_like_token(token: str | None) -> bool:
    return bool(token) and bool(TOKEN_RE.match(token.strip()))


async def validate_token(app: App, token: str) -> tuple[int, str]:
    """Confirm the customer's token with getMe; returns (bot_id, username). Raises ManagedError."""
    token = (token or "").strip()
    if not looks_like_token(token):
        raise ManagedError("bad-token")
    url = f"https://api.telegram.org/bot{token}/getMe"
    try:
        async with app.http.get(url, timeout=_timeout(12)) as resp:
            data = await resp.json(content_type=None)
    except Exception as exc:  # network / parse
        raise ManagedError("unreachable") from exc
    if not isinstance(data, dict) or not data.get("ok"):
        raise ManagedError("rejected")
    me = data.get("result") or {}
    return int(me.get("id") or 0), str(me.get("username") or "")


def _timeout(total: int):
    import aiohttp
    return aiohttp.ClientTimeout(total=total)


def encrypt_token(app: App, token: str) -> str:
    return app.cipher.encrypt(token.strip())


def decrypt_token(app: App, managed: ManagedBot) -> str:
    return app.cipher.decrypt(managed.token_enc)


def tenant_secrets(app: App, managed: ManagedBot) -> dict:
    """Per-tenant secrets (SECRET_KEY, DB and Redis passwords), generated once and reused on restart so
    the tenant's data volume and encrypted settings stay valid. Stored Fernet-encrypted on the row."""
    if managed.env_enc:
        try:
            return json.loads(app.cipher.decrypt(managed.env_enc))
        except Exception:
            pass
    from cryptography.fernet import Fernet

    s = {
        "SECRET_KEY": Fernet.generate_key().decode(),
        "POSTGRES_PASSWORD": secrets.token_hex(24),
        "REDIS_PASSWORD": secrets.token_hex(24),
    }
    managed.env_enc = app.cipher.encrypt(json.dumps(s))
    return s


# --------------------------------------------------------------------------- lifecycle


def _slug() -> str:
    return "mb" + secrets.token_hex(5)  # mb + 10 hex, unique enough; checked on insert


async def create(
    app: App,
    session: AsyncSession,
    *,
    token: str,
    admin_telegram_id: int,
    bot_id: int,
    bot_username: str,
    owner_id: int | None = None,
    service_id: int | None = None,
    license_id: int | None = None,
    license_code: str | None = None,
    site_enabled: bool = False,
    expires_at: datetime | None = None,
) -> ManagedBot:
    """Create a hosted-bot record (status 'pending'); the caller then calls `provision`."""
    slug = _slug()
    while await session.scalar(select(ManagedBot.id).where(ManagedBot.slug == slug)):
        slug = _slug()
    managed = ManagedBot(
        owner_id=owner_id,
        service_id=service_id,
        license_id=license_id,
        slug=slug,
        bot_id=bot_id or parse_bot_id(token),
        bot_username=bot_username or None,
        token_enc=encrypt_token(app, token),
        admin_telegram_id=admin_telegram_id,
        db_name=f"vipbot_{slug}",
        license_code=(license_code or None),
        status=M.STATUS_PENDING,
        desired=M.DESIRED_RUNNING,
        site_enabled=site_enabled,
        expires_at=expires_at,
    )
    session.add(managed)
    await session.flush()
    return managed


# --------------------------------------------------------------------------- jobs


def _write_json(path: Path, data: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)  # atomic


async def enqueue(app: App, managed: ManagedBot, action: str, *, by: int = 0, extra: dict | None = None) -> str:
    """Write a job for the host agent and return its id. For 'provision' the (decrypted) token and
    per-tenant settings are included so the agent can build the container."""
    if action not in ACTIONS:
        raise ValueError(action)
    job_id = f"{int(time.time())}-{secrets.token_hex(4)}"
    payload: dict[str, Any] = {
        "id": job_id,
        "action": action,
        "slug": managed.slug,
        "by": by,
        "at": int(time.time()),
    }
    if action in ("provision", "update"):
        sec = tenant_secrets(app, managed)
        payload.update(
            token=decrypt_token(app, managed),
            admin_id=managed.admin_telegram_id,
            db_name=managed.db_name,
            site_enabled=bool(managed.site_enabled),
            image=str(await app.settings.get(K.MANAGED_IMAGE) or ""),
            secret_key=sec["SECRET_KEY"],
            pg_password=sec["POSTGRES_PASSWORD"],
            redis_password=sec["REDIS_PASSWORD"],
            license_code=managed.license_code or "",
        )
    if extra:
        payload.update(extra)
    _write_json(_dir(app, JOBS) / f"{job_id}.json", payload)
    managed.last_job_id = job_id
    return job_id


async def provision(app: App, managed: ManagedBot, *, by: int = 0) -> str:
    managed.status = M.STATUS_PROVISIONING
    managed.desired = M.DESIRED_RUNNING
    managed.last_error = None
    return await enqueue(app, managed, "provision", by=by)


async def update(app: App, managed: ManagedBot, *, by: int = 0) -> str:
    """Rebuild the tenant with the current image/template (picks up a new speedvipbot build)."""
    managed.status = M.STATUS_PROVISIONING
    managed.desired = M.DESIRED_RUNNING
    managed.last_error = None
    return await enqueue(app, managed, "update", by=by)


async def start(app: App, managed: ManagedBot, *, by: int = 0) -> str:
    managed.desired = M.DESIRED_RUNNING
    managed.suspended = False
    return await enqueue(app, managed, "start", by=by)


async def stop(app: App, managed: ManagedBot, *, by: int = 0) -> str:
    managed.desired = M.DESIRED_STOPPED
    managed.suspended = True
    return await enqueue(app, managed, "stop", by=by)


async def restart(app: App, managed: ManagedBot, *, by: int = 0) -> str:
    managed.desired = M.DESIRED_RUNNING
    managed.suspended = False
    managed.restarts = (managed.restarts or 0) + 1
    return await enqueue(app, managed, "restart", by=by)


async def remove(app: App, managed: ManagedBot, *, by: int = 0) -> str:
    managed.desired = M.DESIRED_REMOVED
    managed.status = M.STATUS_REMOVING
    return await enqueue(app, managed, "remove", by=by)


async def refresh(app: App, managed: ManagedBot, *, by: int = 0) -> str:
    return await enqueue(app, managed, "refresh", by=by)


async def logs(app: App, managed: ManagedBot, *, tail: int = 40, by: int = 0) -> str:
    return await enqueue(app, managed, "logs", by=by, extra={"tail": int(tail)})


# --------------------------------------------------------------------------- per-tenant website

_DOMAIN_RE = re.compile(r"^(?=.{3,253}$)([a-z0-9](-?[a-z0-9])*\.)+[a-z]{2,}$")


def normalize_site_domain(raw: str | None) -> str | None:
    """A clean lowercase domain, or None when it is not a plausible hostname."""
    value = (raw or "").strip().lower()
    value = value.removeprefix("http://").removeprefix("https://").split("/")[0].split(":")[0].strip(".")
    return value if value and _DOMAIN_RE.match(value) else None


async def set_site(app: App, managed: ManagedBot, domain: str, *, by: int = 0) -> str:
    """Point this tenant's website at `domain`: the agent runs its web container, routes the domain
    through the shared proxy and obtains the certificate. Marks the state pending until it reports."""
    managed.site_enabled = True
    managed.site_domain = domain
    managed.site_state = "pending"
    managed.site_message = None
    managed.site_at = _dt_now()
    return await enqueue(app, managed, "site_set", by=by, extra={"domain": domain})


async def disable_site(app: App, managed: ManagedBot, *, by: int = 0) -> str:
    """Stop this tenant's website and drop its route from the shared proxy."""
    managed.site_domain = None
    managed.site_state = ""
    managed.site_message = None
    managed.site_at = _dt_now()
    return await enqueue(app, managed, "site_off", by=by)


def _dt_now() -> "datetime":
    from datetime import datetime, timezone

    return datetime.now(timezone.utc)


@dataclass
class SiteResult:
    """What the agent reported about a tenant's certificate, parsed from its `site=` line."""

    state: str = ""  # ok | internal | none | unknown | off | ""
    domain: str = ""
    issuer: str = ""
    until: str = ""
    reason: str = ""

    @property
    def working(self) -> bool:
        return self.state == "ok"


def parse_site_line(text: str) -> SiteResult:
    """Read the agent's `site=…` line (inside a job result's `site` field)."""
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line.startswith("site="):
            continue
        fields: dict[str, str] = {}
        key = ""
        for token in line.split():
            name, sep, value = token.partition("=")
            if sep and name in ("site", "domain", "issuer", "until", "reason"):
                key = "state" if name == "site" else name
                fields[key] = value
            elif key:
                fields[key] = f"{fields[key]} {token}".strip()
        return SiteResult(
            state=fields.get("state", ""), domain=fields.get("domain", ""),
            issuer=fields.get("issuer", ""), until=fields.get("until", ""),
            reason=fields.get("reason", ""),
        )
    return SiteResult()


def read_site_status(app: App, slug: str) -> SiteResult | None:
    """The durable per-tenant site status the agent writes (survives job-result cleanup)."""
    try:
        data = json.loads((_dir(app, "sites-status") / f"{slug}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return SiteResult(
        state=str(data.get("state") or ""), domain=str(data.get("domain") or ""),
        issuer=str(data.get("issuer") or ""), until=str(data.get("until") or ""),
        reason=str(data.get("reason") or ""),
    )


def fold_site_status(app: App, managed: ManagedBot) -> None:
    """Fold the agent's durable site status into the tenant row (called when listing/showing)."""
    site = read_site_status(app, managed.slug)
    if site is None:
        return
    # Don't clobber a freshly-set "pending" with a stale empty file.
    if not site.state and managed.site_state == "pending":
        return
    managed.site_state = site.state
    if site.domain:
        managed.site_domain = site.domain
    elif not site.state:
        managed.site_domain = None
    managed.site_message = (
        f"{site.issuer} · {site.until}" if site.state == "ok" else site.reason
    )[:500] or None


async def apply_site_result(app: App, managed: ManagedBot, result: dict) -> None:
    """Fold a finished site job's result into the tenant row (called when the agent result lands)."""
    if not result.get("ok"):
        managed.site_state = "error"
        managed.site_message = str(result.get("error") or "")[:500]
        managed.site_at = _dt_now()
        return
    site = parse_site_line(str(result.get("site") or ""))
    if site.state == "off":
        managed.site_state = ""
        managed.site_domain = None
    elif site.state:
        managed.site_state = site.state
        managed.site_message = (
            f"{site.issuer} · {site.until}" if site.state == "ok" else site.reason
        )[:500]
    managed.site_at = _dt_now()


# --------------------------------------------------------------------------- reading agent output


@dataclass
class Status:
    slug: str
    state: str = "unknown"  # running | stopped | error | missing
    health: str = ""
    error: str = ""
    cpu: str = ""
    mem: str = ""
    uptime: str = ""
    at: int = 0

    @property
    def running(self) -> bool:
        return self.state == "running"


def read_status(app: App, slug: str) -> Status | None:
    try:
        data = json.loads((_dir(app, STATUS) / f"{slug}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return Status(
        slug=slug,
        state=str(data.get("state") or "unknown"),
        health=str(data.get("health") or ""),
        error=str(data.get("error") or ""),
        cpu=str(data.get("cpu") or ""),
        mem=str(data.get("mem") or ""),
        uptime=str(data.get("uptime") or ""),
        at=int(data.get("at") or 0),
    )


def read_result(app: App, job_id: str) -> dict | None:
    try:
        data = json.loads((_dir(app, RESULTS) / f"{job_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


_STATE_TO_STATUS = {
    "running": M.STATUS_RUNNING,
    "stopped": M.STATUS_STOPPED,
    "error": M.STATUS_ERROR,
    "missing": M.STATUS_REMOVED,
    "removed": M.STATUS_REMOVED,
}


def apply_status(managed: ManagedBot, status: Status) -> None:
    """Fold a fresh agent status into the DB row (keeps 'removing'/'provisioning' until resolved)."""
    mapped = _STATE_TO_STATUS.get(status.state)
    if mapped:
        if managed.status == M.STATUS_REMOVING and mapped != M.STATUS_REMOVED:
            pass  # still tearing down
        else:
            managed.status = mapped
    managed.last_error = status.error or None
    managed.last_status_at = datetime.now(timezone.utc)
    if status.running:
        managed.last_seen_at = datetime.now(timezone.utc)
