"""Direct HTTPS updater for GitHub (private & public repos) and shared-host runtime helpers.

Used when the bot runs on shared hosting (cPanel / DirectAdmin with Phusion Passenger and no `git` CLI
or systemd agent), and also supplies shared GitHub repo/token settings used across environments.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import logging
import os
import re
import tarfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.core.context import App
from app.db.compat import dialect_name
from app.db.models import BotLicenseActivation
from app.db.session import ensure_sqlite_schema
from app.services import backup as backup_svc
from app.services import botlicense as bl
from app.services import licserver
from app.services import updater
from app.services.settings import K

logger = logging.getLogger(__name__)

HOST_LAST_CHECK_KEY = "updater:host_last_check"
LAST_CHECK_TTL = 7 * 86400
_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")

PRESERVED_ROOT_NAMES = frozenset(
    {
        ".env",
        ".env.bak",
        ".env.tmp",
        ".git",
        ".install-mode",
        ".pytest_cache",
        ".setup-lock",
        ".venv",
        "__pycache__",
        "backups",
        "bootstrap.json",
        "control",
        "data",
        "logs",
        "tmp",
        "venv",
    }
)


@dataclass
class GitHubConfig:
    repo: str = ""
    branch: str = "main"
    token: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.repo)

    @property
    def is_private(self) -> bool:
        return bool(self.token)

    @property
    def masked_token(self) -> str:
        if not self.token:
            return "—"
        if len(self.token) <= 8:
            return "*" * len(self.token)
        return f"{self.token[:4]}...{self.token[-4:]}"


@dataclass
class HostCheckResult:
    ok: bool
    source: str = "github"  # "github" | "package" | "none"
    current: str = "unknown"
    latest: str = ""
    update_available: bool = False
    changes: list[str] = field(default_factory=list)
    notes: str = ""
    error: str = ""
    repo: str = ""
    branch: str = "main"
    private: bool = False
    at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "source": self.source,
            "current": self.current,
            "latest": self.latest,
            "update_available": self.update_available,
            "changes": self.changes,
            "notes": self.notes,
            "error": self.error,
            "repo": self.repo,
            "branch": self.branch,
            "private": self.private,
            "at": self.at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HostCheckResult:
        return cls(
            ok=bool(data.get("ok")),
            source=str(data.get("source") or "github"),
            current=str(data.get("current") or "unknown"),
            latest=str(data.get("latest") or ""),
            update_available=bool(data.get("update_available")),
            changes=[str(x) for x in (data.get("changes") or [])],
            notes=str(data.get("notes") or ""),
            error=str(data.get("error") or ""),
            repo=str(data.get("repo") or ""),
            branch=str(data.get("branch") or "main"),
            private=bool(data.get("private")),
            at=str(data.get("at") or ""),
        )


@dataclass
class HostUpdateOutcome:
    ok: bool
    previous_build: str = ""
    new_build: str = ""
    updated_files: int = 0
    backup_name: str = ""
    restarted_passenger: bool = False
    error: str = ""
    source: str = "github"
    changes: list[str] = field(default_factory=list)
    notes: str = ""


_SHA_PREFIX_RE = re.compile(r"^[0-9a-f]{7,12}\s+")
_CONV_PREFIX_RE = re.compile(r"^(?:feat|fix|bug|hotfix|perf|refactor|style|chore|docs|test|build|ci)(?:\([^)]*\))?!?:\s*", re.I)


def categorize_changes(changes: list[str]) -> tuple[list[str], list[str], list[str]]:
    """Split commit lines into (features, fixes, others) with clean human-readable text."""
    features: list[str] = []
    fixes: list[str] = []
    others: list[str] = []
    for raw in changes or []:
        line = str(raw or "").strip()
        if not line:
            continue
        no_sha = _SHA_PREFIX_RE.sub("", line, count=1).strip()
        low = no_sha.lower()
        clean = _CONV_PREFIX_RE.sub("", no_sha, count=1).strip() or no_sha
        if any(k in low for k in ("fix", "bug", "hotfix", "باگ", "رفع", "اصلاح", "برطرف", "خطا")):
            fixes.append(clean)
        elif any(k in low for k in ("feat", "add", "new", "قابلیت", "افزود", "اضافه", "ساخت", "پشتیبانی")):
            features.append(clean)
        else:
            others.append(clean)
    return features, fixes, others


def format_structured_changelog(changes: list[str], notes: str = "", *, max_per_group: int = 8) -> str:
    """Render structured Persian sections for new features, bug fixes, and creator notes."""
    from app.utils.text import esc, fit

    parts: list[str] = []
    clean_notes = (notes or "").strip()
    if clean_notes:
        note_lines = [f"• {esc(fit(ln.strip(), 110))}" for ln in clean_notes.splitlines() if ln.strip()][:8]
        if note_lines:
            parts.append("📝 <b>توضیحات سازنده:</b>\n" + "\n".join(note_lines))

    features, fixes, others = categorize_changes(changes)
    if features:
        parts.append("✨ <b>قابلیت‌های جدید:</b>\n" + "\n".join(f"• {esc(fit(x, 110))}" for x in features[:max_per_group]))
    if fixes:
        parts.append("🐞 <b>باگ‌های رفع‌شده:</b>\n" + "\n".join(f"• {esc(fit(x, 110))}" for x in fixes[:max_per_group]))
    if others:
        parts.append("🔧 <b>سایر بهبودها:</b>\n" + "\n".join(f"• {esc(fit(x, 110))}" for x in others[:max_per_group]))
    return "\n\n".join(parts)


def is_host_environment(app: App) -> bool:
    """True when running in shared-hosting/webhook mode (no Linux systemd update agent)."""
    if app.config.infra_mode == "host" or app.config.run_mode == "webhook":
        return True
    return False


def app_root(app: App) -> Path:
    """Writable source root of the running application."""
    configured = Path(app.config.source_dir)
    if configured.is_dir():
        return configured
    return Path.cwd()


def parse_github_repo(raw: str) -> str:
    """Normalize `owner/repo`, HTTPS URL, or SSH URL to `owner/repo`."""
    text = (raw or "").strip()
    if text.startswith("git@github.com:"):
        text = text.split(":", 1)[1]
    elif "github.com/" in text:
        text = text.split("github.com/", 1)[1]
    text = text.strip().strip("/")
    if text.endswith(".git"):
        text = text[:-4]
    parts = [p for p in text.split("/") if p]
    if len(parts) >= 2:
        candidate = f"{parts[0]}/{parts[1]}"
        if _REPO_RE.match(candidate):
            return candidate
    raise ValueError("فرمت مخزن گیت‌هاب معتبر نیست (مثال صحیح: owner/repo یا لینک مخزن).")


async def resolve_github_config(app: App) -> GitHubConfig:
    """Read GitHub repo/branch/token from DB settings with `.env` and `control/github_sync.json` fallback."""
    repo_raw = str(await app.settings.get(K.GITHUB_REPO) or "").strip() or (app.config.github_repo or "")
    branch = str(await app.settings.get(K.GITHUB_BRANCH) or "").strip() or app.config.github_branch or "main"
    token = str(await app.settings.get(K.GITHUB_TOKEN) or "").strip()
    if not token and app.config.github_token is not None:
        token = app.config.github_token.get_secret_value().strip()
    if not repo_raw:
        sync_file = Path(app.config.control_dir) / "github_sync.json"
        if sync_file.is_file():
            with contextlib.suppress(Exception):
                raw = json.loads(sync_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("repo"):
                    repo_raw = str(raw.get("repo") or "").strip()
                    branch = str(raw.get("branch") or branch).strip() or "main"
                    if not token:
                        token = str(raw.get("token") or "").strip()
    if repo_raw:
        with contextlib.suppress(ValueError):
            repo_raw = parse_github_repo(repo_raw)
    return GitHubConfig(repo=repo_raw, branch=branch, token=token)


async def _resolve_license_code(app: App) -> str:
    if app.config.license_code:
        return bl._clean(app.config.license_code)
    async with app.session_factory() as session:
        row = (
            await session.execute(
                select(BotLicenseActivation.code)
                .where(BotLicenseActivation.revoked.is_(False))
                .order_by(BotLicenseActivation.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
    return bl._clean(row or "")


def _github_headers(token: str = "") -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "SpeediT-Updater/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def current_host_build(app: App) -> str:
    """Resolve current build identifier on shared hosts (BUILD file first, then .git fallback)."""
    for root in (app_root(app), Path(app.config.source_dir)):
        build_file = root / "BUILD"
        if build_file.is_file():
            with contextlib.suppress(OSError):
                val = build_file.read_text(encoding="utf-8", errors="replace").strip()
                if val:
                    return val[:12]
        commit = licserver.git_commit(root)
        if commit:
            return commit[:12]
    return updater.current_build(app)


def _builds_differ(current: str, latest: str) -> bool:
    cur = (current or "").strip()
    lat = (latest or "").strip()
    if not lat:
        return False
    if not cur or cur in ("unknown", "—"):
        return True
    return not (cur.startswith(lat) or lat.startswith(cur))


async def read_last_check(app: App) -> HostCheckResult | None:
    try:
        raw = await app.redis.get(HOST_LAST_CHECK_KEY)
        if not raw:
            return None
        data = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        return HostCheckResult.from_dict(data) if isinstance(data, dict) else None
    except Exception:
        return None


async def _save_last_check(app: App, result: HostCheckResult) -> None:
    with contextlib.suppress(Exception):
        await app.redis.set(HOST_LAST_CHECK_KEY, json.dumps(result.to_dict(), ensure_ascii=False), ex=LAST_CHECK_TTL)


async def _http_get_json(client: Any, url: str, headers: dict[str, str]) -> tuple[int, Any, str]:
    async with client.get(url, headers=headers) as resp:
        text = await resp.text()
        try:
            data = json.loads(text) if text else None
        except ValueError:
            data = None
        return resp.status, data, text


async def _http_get_bytes(client: Any, url: str, headers: dict[str, str]) -> tuple[int, bytes, str]:
    async with client.get(url, headers=headers, allow_redirects=True) as resp:
        body = await resp.read()
        msg = "" if resp.status < 400 else body.decode("utf-8", errors="replace")[:300]
        return resp.status, body, msg


async def _http_post_json(client: Any, url: str, payload: dict[str, Any]) -> tuple[int, Any, str]:
    async with client.post(url, json=payload) as resp:
        text = await resp.text()
        try:
            data = json.loads(text) if text else None
        except ValueError:
            data = None
        return resp.status, data, text


async def _http_post_bytes(client: Any, url: str, payload: dict[str, Any]) -> tuple[int, bytes, dict[str, str]]:
    async with client.post(url, json=payload) as resp:
        body = await resp.read()
        hdrs = {str(k).lower(): str(v) for k, v in resp.headers.items()}
        return resp.status, body, hdrs


async def check_host_updates(app: App, *, http_client: Any = None) -> HostCheckResult:
    """Check GitHub API (private/public) or seller license server for new updates without shell git."""
    client = http_client or app.http
    now_iso = datetime.now(timezone.utc).isoformat()
    current = current_host_build(app)
    gh = await resolve_github_config(app)
    if not gh.configured and not bl.is_vendor(app):
        with contextlib.suppress(Exception):
            await bl.online_check(app)
        gh = await resolve_github_config(app)

    if gh.configured:
        api_url = f"https://api.github.com/repos/{gh.repo}/commits?sha={gh.branch}&per_page=15"
        try:
            status, data, raw_text = await _http_get_json(client, api_url, _github_headers(gh.token))
        except Exception as exc:
            res = HostCheckResult(
                ok=False,
                source="github",
                current=current,
                error=f"خطا در اتصال به گیت‌هاب: {type(exc).__name__}",
                repo=gh.repo,
                branch=gh.branch,
                private=gh.is_private,
                at=now_iso,
            )
            await _save_last_check(app, res)
            return res

        if status in (401, 403):
            res = HostCheckResult(
                ok=False,
                source="github",
                current=current,
                error="توکن گیت‌هاب نامعتبر است یا دسترسی به این مخزن پرایوت ندارد (401/403).",
                repo=gh.repo,
                branch=gh.branch,
                private=gh.is_private,
                at=now_iso,
            )
            await _save_last_check(app, res)
            return res

        if status == 404:
            hint = "اگر مخزن پرایوت است، توکن دسترسی (PAT) را ثبت کنید." if not gh.token else "نام مخزن یا شاخه (branch) را بررسی کنید."
            res = HostCheckResult(
                ok=False,
                source="github",
                current=current,
                error=f"مخزن یا شاخه در گیت‌هاب پیدا نشد (404). {hint}",
                repo=gh.repo,
                branch=gh.branch,
                private=gh.is_private,
                at=now_iso,
            )
            await _save_last_check(app, res)
            return res

        if status >= 400 or not isinstance(data, list) or not data:
            detail = (data or {}).get("message", raw_text[:180]) if isinstance(data, dict) else raw_text[:180]
            res = HostCheckResult(
                ok=False,
                source="github",
                current=current,
                error=f"پاسخ نامعتبر از گیت‌هاب ({status}): {detail}",
                repo=gh.repo,
                branch=gh.branch,
                private=gh.is_private,
                at=now_iso,
            )
            await _save_last_check(app, res)
            return res

        latest_sha = str(data[0].get("sha") or "")[:12]
        changes: list[str] = []
        for entry in data[:15]:
            sha7 = str(entry.get("sha") or "")[:7]
            if current not in ("unknown", "—") and sha7 and current.startswith(sha7):
                break
            msg = str(((entry.get("commit") or {}).get("message") or "")).splitlines()[0].strip()
            if msg:
                changes.append(f"{sha7} {msg}" if sha7 else msg)
        notes = str(await app.settings.get(K.UPDATE_NOTES) or "")[:2000]
        res = HostCheckResult(
            ok=True,
            source="github",
            current=current,
            latest=latest_sha,
            update_available=_builds_differ(current, latest_sha),
            changes=changes,
            notes=notes,
            repo=gh.repo,
            branch=gh.branch,
            private=gh.is_private,
            at=now_iso,
        )
        await _save_last_check(app, res)
        return res

    # Customer fallback: license server package version endpoint
    servers = await bl.server_urls(app)
    code = await _resolve_license_code(app)
    if servers and code:
        last_err = ""
        for srv in servers:
            try:
                status, data, raw_text = await _http_post_json(client, f"{srv}/api/v1/version", {"code": code})
            except Exception as exc:
                last_err = f"{type(exc).__name__}"
                continue
            if status == 200 and isinstance(data, dict) and data.get("ok"):
                latest_build = str(data.get("build") or "")[:12]
                notes = str(data.get("notes") or "")[:2000]
                changes = [line.strip() for line in notes.splitlines() if line.strip()][:8]
                res = HostCheckResult(
                    ok=True,
                    source="package",
                    current=current,
                    latest=latest_build,
                    update_available=_builds_differ(current, latest_build),
                    changes=changes,
                    notes=notes,
                    at=now_iso,
                )
                await _save_last_check(app, res)
                return res
            last_err = str((data or {}).get("message") if isinstance(data, dict) else raw_text[:150])

        res = HostCheckResult(
            ok=False,
            source="package",
            current=current,
            error=f"بررسی نسخه از سرور لایسنس ناموفق بود: {last_err or 'در دسترس نیست'}",
            at=now_iso,
        )
        await _save_last_check(app, res)
        return res

    res = HostCheckResult(
        ok=False,
        source="none",
        current=current,
        error="مخزن گیت‌هاب یا آدرس سرور لایسنس هنوز تنظیم نشده است.",
        at=now_iso,
    )
    await _save_last_check(app, res)
    return res


def _detect_strip_prefix(names: list[str]) -> str:
    """GitHub tarballs wrap files in a single `owner-repo-sha/` folder; package tarballs sit at root."""
    roots = {n.split("/", 1)[0] for n in names if "/" in n and n.split("/", 1)[0]}
    known_repo_dirs = {"app", "docs", "migrations", "scripts", "tests", ".github"}
    if len(roots) == 1:
        top = next(iter(roots))
        if top not in known_repo_dirs and all(n == top or n.startswith(top + "/") for n in names if n):
            return top + "/"
    return ""


def _safe_extract_tar_gz(tar_bytes: bytes, dest_root: Path) -> int:
    """Safely extract source archive into `dest_root` while preserving env/data/backups/logs/tmp."""
    dest_resolved = dest_root.resolve()
    written = 0

    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
        members = tf.getmembers()
        raw_names = [m.name.lstrip("./") for m in members if m.name and m.name != "."]
        prefix = _detect_strip_prefix(raw_names)

        for member in members:
            if member.issym() or member.islnk():
                raise ValueError(f"Unsafe link in archive: {member.name}")
            norm = member.name.lstrip("./")
            if not norm or norm == ".":
                continue
            if prefix and norm.startswith(prefix):
                norm = norm[len(prefix):]
            if not norm or norm == ".":
                continue
            rel = Path(norm)
            if rel.is_absolute() or ".." in rel.parts:
                raise ValueError(f"Unsafe path in archive: {member.name}")
            if not rel.parts or rel.parts[0] in PRESERVED_ROOT_NAMES:
                continue

            target = (dest_root / rel).resolve()
            if not target.is_relative_to(dest_resolved):
                raise ValueError(f"Escaping archive path: {member.name}")

            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if not member.isreg():
                continue

            src_file = tf.extractfile(member)
            if src_file is None:
                continue
            data = src_file.read()
            try:
                if target.is_file() and target.read_bytes() == data:
                    continue
            except OSError:
                pass
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp_target = target.with_name(f".{target.name}.upd")
            tmp_target.write_bytes(data)
            os.replace(tmp_target, target)
            written += 1

    return written


def touch_passenger_restart(root: Path) -> bool:
    """Trigger Phusion Passenger graceful app reload via `tmp/restart.txt`."""
    try:
        restart_file = root / "tmp" / "restart.txt"
        restart_file.parent.mkdir(parents=True, exist_ok=True)
        restart_file.write_text(str(int(time.time())), encoding="utf-8")
        return True
    except OSError:
        logger.warning("Could not touch tmp/restart.txt", exc_info=True)
        return False


async def install_host_update(
    app: App,
    *,
    http_client: Any = None,
    root: Path | None = None,
    skip_backup: bool = False,
) -> HostUpdateOutcome:
    """Download GitHub/package archive, create safety DB backup, extract safely, sync SQLite, and reload."""
    client = http_client or app.http
    dest = (root or app_root(app)).resolve()
    previous = current_host_build(app)
    gh = await resolve_github_config(app)

    backup_name = ""
    if not skip_backup:
        try:
            bk = await backup_svc.create_backup(app, source="update", do_prune=False)
            backup_name = bk.name
        except Exception as exc:
            return HostUpdateOutcome(
                ok=False,
                previous_build=previous,
                error=f"ایجاد بکاپ ایمنی پیش از آپدیت ناموفق بود: {exc}",
            )

    source_kind = "github"
    latest_build = ""
    tar_bytes = b""
    installed_changes: list[str] = []
    installed_notes = ""

    if gh.configured:
        # Resolve exact commit SHA if possible so BUILD matches future checks
        check_res = await check_host_updates(app, http_client=client)
        if not check_res.ok:
            return HostUpdateOutcome(
                ok=False,
                previous_build=previous,
                backup_name=backup_name,
                error=check_res.error,
                source="github",
            )
        latest_build = check_res.latest
        installed_changes = list(check_res.changes)
        installed_notes = check_res.notes
        tar_url = f"https://api.github.com/repos/{gh.repo}/tarball/{gh.branch}"
        try:
            status, tar_bytes, msg = await _http_get_bytes(client, tar_url, _github_headers(gh.token))
        except Exception as exc:
            return HostUpdateOutcome(
                ok=False,
                previous_build=previous,
                backup_name=backup_name,
                error=f"خطا در دانلود فایل آپدیت از گیت‌هاب: {type(exc).__name__}",
                source="github",
            )
        if status >= 400 or not tar_bytes:
            return HostUpdateOutcome(
                ok=False,
                previous_build=previous,
                backup_name=backup_name,
                error=f"دانلود آرشیو گیت‌هاب ناموفق بود ({status}): {msg}",
                source="github",
            )
    else:
        source_kind = "package"
        servers = await bl.server_urls(app)
        code = await _resolve_license_code(app)
        if not servers or not code:
            return HostUpdateOutcome(
                ok=False,
                previous_build=previous,
                backup_name=backup_name,
                error="مخزن گیت‌هاب یا سرور لایسنس برای دانلود آپدیت تنظیم نشده است.",
                source="none",
            )
        last_err = ""
        for srv in servers:
            try:
                status, body, hdrs = await _http_post_bytes(client, f"{srv}/api/v1/package", {"code": code, "target": "host"})
            except Exception as exc:
                last_err = type(exc).__name__
                continue
            if status == 200 and body:
                tar_bytes = body
                latest_build = str(hdrs.get("x-build") or "")[:12]
                break
            last_err = f"HTTP {status}"
        if not tar_bytes:
            return HostUpdateOutcome(
                ok=False,
                previous_build=previous,
                backup_name=backup_name,
                error=f"دریافت بسته آپدیت از سرور لایسنس ناموفق بود ({last_err}).",
                source="package",
            )

    try:
        written = await asyncio.to_thread(_safe_extract_tar_gz, tar_bytes, dest)
    except Exception as exc:
        return HostUpdateOutcome(
            ok=False,
            previous_build=previous,
            backup_name=backup_name,
            error=f"استخراج فایل‌های آپدیت ناموفق بود: {exc}",
            source=source_kind,
        )

    if not latest_build:
        latest_build = licserver.build_id(dest)[:12]
    with contextlib.suppress(OSError):
        (dest / "BUILD").write_text(f"{latest_build}\n", encoding="utf-8")
        (dest / ".install-mode").write_text(f"{'git' if source_kind == 'github' else 'package'}\n", encoding="utf-8")

    # Sync any additive SQLite schema tables automatically (PostgreSQL runs alembic during container migrate)
    bind = app.session_factory.kw.get("bind")
    if bind is not None and dialect_name(bind) == "sqlite":
        with contextlib.suppress(Exception):
            await ensure_sqlite_schema(bind)

    reloaded = touch_passenger_restart(dest)
    await _save_last_check(
        app,
        HostCheckResult(
            ok=True,
            source=source_kind,
            current=latest_build,
            latest=latest_build,
            update_available=False,
            repo=gh.repo,
            branch=gh.branch,
            private=gh.is_private,
            at=datetime.now(timezone.utc).isoformat(),
        ),
    )

    return HostUpdateOutcome(
        ok=True,
        previous_build=previous,
        new_build=latest_build,
        updated_files=written,
        backup_name=backup_name,
        restarted_passenger=reloaded,
        source=source_kind,
        changes=installed_changes,
        notes=installed_notes,
    )
