"""In-bot updater. The bot cannot update itself from inside its container, so it talks to the host:

* it writes `control/request.json` ({"id", "action": "check" | "update", "by"}) into the bind-mounted
  control directory;
* systemd (a path unit) or cron runs `SpeediT agent` on the host, which checks GitHub (seller) or the
  seller's license server (customers), or runs the full `SpeediT update` (backup, build, automatic
  rollback), and writes `control/status.json`;
* the bot shows the answer; after an update (the containers are recreated) the worker tells the admin
  who asked how it went (`K.UPDATE_PENDING`).
"""

from __future__ import annotations

import json
import logging
import os
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.core.context import App
from app.services.licserver import git_commit
from app.services.settings import K

logger = logging.getLogger(__name__)

REQUEST = "request.json"
STATUS = "status.json"
AGENT = "agent.json"
PENDING_TIMEOUT = timedelta(minutes=45)


@dataclass(frozen=True)
class AgentStatus:
    id: str
    action: str
    state: str  # running | done | failed
    mode: str  # git | package
    current: str
    latest: str
    changes: list[str]
    message: str
    at: datetime | None

    @property
    def finished(self) -> bool:
        return self.state in ("done", "failed")

    @property
    def update_available(self) -> bool:
        return self.action == "check" and self.state == "done" and bool(self.latest) and not _same(self.current, self.latest)


def _same(a: str, b: str) -> bool:
    a, b = a.strip(), b.strip()
    return bool(a and b) and (a.startswith(b) or b.startswith(a))


def control_dir(app: App) -> Path:
    return Path(app.config.control_dir)


def source_dir(app: App) -> Path:
    return Path(app.config.source_dir)


def install_mode(app: App) -> str:
    try:
        mode = (source_dir(app) / ".install-mode").read_text().strip()
    except OSError:
        mode = ""
    return mode or "git"


def current_build(app: App) -> str:
    source = source_dir(app)
    if install_mode(app) == "package":
        try:
            build = (source / "BUILD").read_text().strip()
        except OSError:
            build = ""
        if build:
            return build[:12]
    commit = git_commit(source)
    return commit[:7] if commit else "—"


def agent_installed(app: App) -> bool:
    return (control_dir(app) / AGENT).is_file()


def read_status(app: App) -> AgentStatus | None:
    try:
        data = json.loads((control_dir(app) / STATUS).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    try:
        at = datetime.fromisoformat(str(data.get("at", "")).replace("Z", "+00:00"))
    except ValueError:
        at = None
    changes = [line for line in str(data.get("changes") or "").splitlines() if line.strip()]
    return AgentStatus(
        id=str(data.get("id") or ""), action=str(data.get("action") or ""), state=str(data.get("state") or ""),
        mode=str(data.get("mode") or ""), current=str(data.get("current") or ""), latest=str(data.get("latest") or ""),
        changes=changes, message=str(data.get("message") or ""), at=at,
    )


def request_pending(app: App) -> bool:
    return (control_dir(app) / REQUEST).exists()


async def send_request(app: App, action: str, by: int) -> str:
    """Write a request for `SpeediT agent`; returns its id. Raises OSError when the directory is not writable."""
    if action not in ("check", "update"):
        raise ValueError(action)
    request_id = secrets.token_hex(6)
    directory = control_dir(app)
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / f".{REQUEST}.{request_id}"
    tmp.write_text(json.dumps({"id": request_id, "action": action, "by": by,
                               "at": datetime.now(timezone.utc).isoformat()}))
    os.replace(tmp, directory / REQUEST)
    await app.settings.set(K.UPDATE_PENDING, {"id": request_id, "action": action, "by": by,
                                              "at": datetime.now(timezone.utc).isoformat()})
    return request_id


def send_restart(app: App, target: str) -> str:
    """Ask `SpeediT agent` to restart containers (target: "worker" | "all"); returns the request id.

    Unlike updates nothing is remembered in the settings: the troubleshooting screen reads the status itself.
    Raises OSError when the control directory is not writable."""
    if target not in ("worker", "all"):
        raise ValueError(target)
    request_id = secrets.token_hex(6)
    directory = control_dir(app)
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / f".{REQUEST}.{request_id}"
    tmp.write_text(json.dumps({"id": request_id, "action": "restart", "target": target,
                               "at": datetime.now(timezone.utc).isoformat()}))
    os.replace(tmp, directory / REQUEST)
    return request_id


def send_web(app: App, cmd: str, arg: str = "", token: str = "") -> str:
    """Ask `SpeediT agent` to run a `SpeediT web` command on the host (install/manage the website).

    `cmd` is one of up|down|restart|status|cert|domain|dns|cf|port|tunnel; `arg` carries the domain/port/token and
    `token` carries a Cloudflare API token for `cf`. Returns the request id. Raises OSError when the control
    directory is not writable."""
    if cmd not in ("up", "down", "restart", "status", "cert", "domain", "dns", "cf", "port", "tunnel"):
        raise ValueError(cmd)
    request_id = secrets.token_hex(6)
    directory = control_dir(app)
    directory.mkdir(parents=True, exist_ok=True)
    tmp = directory / f".{REQUEST}.{request_id}"
    tmp.write_text(json.dumps({"id": request_id, "action": "web", "webcmd": cmd, "webarg": arg,
                               "webtoken": token, "at": datetime.now(timezone.utc).isoformat()}))
    os.replace(tmp, directory / REQUEST)
    return request_id


async def pending(app: App) -> dict[str, Any] | None:
    value = await app.settings.get(K.UPDATE_PENDING)
    return value if isinstance(value, dict) and value.get("id") else None


async def finished_pending(app: App) -> tuple[dict[str, Any], AgentStatus | None] | None:
    """The pending request once the agent finished it (or gave up: timeout). Clears it."""
    current = await pending(app)
    if current is None:
        return None
    status = read_status(app)
    if status is not None and status.id == current["id"] and status.finished:
        await app.settings.set(K.UPDATE_PENDING, None)
        return current, status
    try:
        started = datetime.fromisoformat(str(current.get("at")))
    except ValueError:
        started = datetime.now(timezone.utc) - PENDING_TIMEOUT * 2
    if datetime.now(timezone.utc) - started > PENDING_TIMEOUT:
        await app.settings.set(K.UPDATE_PENDING, None)
        return current, None
    return None


# ---------------------------------------------------------------- website certificate


@dataclass(frozen=True)
class CertState:
    """What the host agent last reported about the website's TLS certificate.

    The agent appends a `cert=…` line to its status message after every `web` command, because
    "the container started" is not the answer the admin needs — "is https working" is.
    """

    state: str  # ok | none | internal | tunnel | unknown | ""
    issuer: str = ""
    until: str = ""
    reason: str = ""

    @property
    def known(self) -> bool:
        return bool(self.state)

    @property
    def working(self) -> bool:
        return self.state in ("ok", "tunnel")


def _unquote(value: str) -> str:
    return value.strip().strip('"')


def parse_cert_line(message: str) -> CertState:
    """Read the agent's `cert=…` line out of a status message."""
    for raw in (message or "").splitlines():
        line = raw.strip()
        if not line.startswith("cert="):
            continue
        fields: dict[str, str] = {}
        key = ""
        for token in line.split():
            name, sep, value = token.partition("=")
            if sep and name in ("cert", "issuer", "until", "reason"):
                key = name
                fields[key] = value
            elif key:  # a value with spaces in it (an issuer name, an error message)
                fields[key] = f"{fields[key]} {token}".strip()
        return CertState(
            state=_unquote(fields.get("cert", "")),
            issuer=_unquote(fields.get("issuer", "")),
            until=_unquote(fields.get("until", "")),
            reason=_unquote(fields.get("reason", "")),
        )
    return CertState("")


def last_web_status(app: App) -> AgentStatus | None:
    """The agent's last status, when it was for a website command."""
    status = read_status(app)
    return status if status is not None and status.action == "web" else None
