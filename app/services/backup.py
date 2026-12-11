"""Backups: ONE archive format used by the bot, the worker and the CLI tool (`python -m app.tools.backup`).

File: ``speedvipbot-backup-YYYYmmdd-HHMMSS.tar.gz`` (UTC) in ``config.backup_dir``::

    manifest.json        format, versions, Alembic revision, row counts, sha256 of every file, the Fernet key
    data/<table>.csv     COPY ... (FORMAT csv, HEADER true) of every table, explicit column lists

All tables are dumped inside one REPEATABLE READ, READ ONLY transaction (a consistent snapshot).
The SECRET_KEY travels inside the archive so encrypted columns survive a move to a server with a
different key: on restore they are re-encrypted with the current key. The file is confidential.

Restore = inspect → restore flag → DROP SCHEMA public → ``alembic upgrade <backup revision>`` (subprocess)
→ COPY every table in FK order → re-encrypt secrets → reset sequences → ``alembic upgrade head`` →
clear caches → remove the flag. It works without superuser rights.
"""

from __future__ import annotations

import asyncio
import contextlib
import csv
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import sys
import tarfile
import tempfile
import time
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiogram.types import FSInputFile, Message
from cryptography.fernet import Fernet
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool

import app as app_package
from app.core.context import RESTORE_FLAG_KEY, App
from app.core.security import Cipher
from app.db import models  # noqa: F401  (registers every table on Base.metadata)
from app.db.base import Base, UtcDateTime
from app.db.compat import dialect_name
from app.db.models.system import Setting
from app.db.session import create_engine
from app.services.settings import K, SECRET_KEYS
from app.texts import backup as t
from app.utils.jalali import jdatetime_str
from app.utils.text import esc, num

logger = logging.getLogger(__name__)

FORMAT = "speedvipbot-backup"
FORMAT_VERSION = 1
PREFIX = "speedvipbot-backup-"
SUFFIX = ".tar.gz"
NAME_RE = re.compile(r"^speedvipbot-backup-(\d{8})-(\d{6})(?:-(\d{1,3}))?\.tar\.gz$")
_TABLE_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_MEMBER_RE = re.compile(r"^data/([a-z_][a-z0-9_]{0,62})\.csv$")
MANIFEST_MAX = 2 * 1024 * 1024
MAX_MEMBERS = 500
RESTORE_FLAG_TTL = 900
UPLOADS_DIR = "uploads"
STALE_TEMP_SECONDS = 6 * 3600
STALE_UPLOAD_SECONDS = 24 * 3600
ALEMBIC_TIMEOUT = 900

# Telegram limits (official Bot API server). A local Bot API server (TELEGRAM_API_URL) allows 2000 MB.
SEND_LIMIT = 50 * 1024 * 1024
DOWNLOAD_LIMIT = 20 * 1024 * 1024
LOCAL_SERVER_LIMIT = 2000 * 1024 * 1024

# Encrypted columns (Fernet) that are re-encrypted when the backup was made with another SECRET_KEY.
SECRET_COLUMNS: dict[str, tuple[str, ...]] = {
    "panels": ("password_enc", "api_token_enc"),
    "vps_servers": ("password_enc",),
    "reseller_accounts": ("password_enc",),
    "card_verifications": ("card_number_enc",),
}

ROOT = Path(app_package.__file__).resolve().parent.parent
ALEMBIC_INI = ROOT / "alembic.ini"


# ====================================================================== data classes


class BackupError(Exception):
    """A backup/restore problem. `message` is Persian (bot), `english` is for logs and the CLI.
    `invalid` marks a file that is not a usable backup (CLI exit code 2)."""

    def __init__(self, message: str, english: str | None = None, *, invalid: bool = False) -> None:
        super().__init__(english or message)
        self.message = message
        self.english = english or message
        self.invalid = invalid


@dataclass(frozen=True)
class BackupInfo:
    path: Path
    size: int
    created_at: datetime
    tables: dict[str, int]
    rows: int
    source: str = "bot"

    @property
    def name(self) -> str:
        return self.path.name


@dataclass(frozen=True)
class BackupFile:
    name: str
    path: Path
    size: int
    mtime: datetime
    created_at: datetime


@dataclass(frozen=True)
class Manifest:
    format_version: int
    app_version: str
    alembic_revision: str
    created_at: datetime
    source: str
    tables: dict[str, int]
    files: dict[str, str]
    secret_key: str
    key_fingerprint: str
    path: Path | None = None
    size: int = 0

    @property
    def rows(self) -> int:
        return sum(self.tables.values())

    def count(self, table: str) -> int:
        return int(self.tables.get(table, 0))


@dataclass
class RestoreReport:
    manifest: Manifest
    tables: dict[str, int]
    reencrypted: int = 0
    reencrypt_failed: int = 0
    seconds: float = 0.0
    safety_backup: Path | None = None

    @property
    def rows(self) -> int:
        return sum(self.tables.values())


@dataclass
class SendResult:
    sent_to: list[int] = field(default_factory=list)
    failed: list[int] = field(default_factory=list)
    too_big: bool = False


# ====================================================================== helpers


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def human_size(size: int) -> str:
    """1536 -> '1.5 KB' (Latin digits)."""
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{size} B"  # pragma: no cover


def send_limit(app: App) -> int:
    return LOCAL_SERVER_LIMIT if app.config.telegram_api_url else SEND_LIMIT


def download_limit(app: App) -> int:
    return LOCAL_SERVER_LIMIT if app.config.telegram_api_url else DOWNLOAD_LIMIT


def backup_dir(app_or_dir: App | str | Path | None) -> Path:
    if isinstance(app_or_dir, App):
        return Path(app_or_dir.config.backup_dir)
    if app_or_dir is None:
        from app.config import get_settings

        return Path(get_settings().backup_dir)
    return Path(app_or_dir)


def created_from_name(name: str) -> datetime | None:
    match = NAME_RE.match(name)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1) + match.group(2), "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _unique_path(directory: Path, now: datetime) -> Path:
    base = f"{PREFIX}{now:%Y%m%d-%H%M%S}"
    candidate = directory / f"{base}{SUFFIX}"
    counter = 2
    while candidate.exists():
        candidate = directory / f"{base}-{counter}{SUFFIX}"
        counter += 1
    return candidate


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _qi(name: str) -> str:
    """Quote an SQL identifier."""
    return '"' + name.replace('"', '""') + '"'


def _copy_count(status: str | None) -> int:
    try:
        return int(str(status).rsplit(" ", 1)[-1])
    except (ValueError, IndexError):
        return 0


def resolve_path(app_or_dir: App | str | Path | None, value: str | Path) -> Path:
    """A path typed by an admin/CLI user: absolute, relative to the backup dir, or relative to cwd."""
    path = Path(value).expanduser()
    if path.is_absolute():
        return path
    directory = backup_dir(app_or_dir)
    candidate = directory / path
    if candidate.exists() or not path.exists():
        return candidate
    return path.resolve()


def file_in_dir(app_or_dir: App | str | Path | None, name: str) -> Path | None:
    """Path of a backup file chosen from the list (validated name, inside the backup dir), or None."""
    if not NAME_RE.match(name):
        return None
    path = backup_dir(app_or_dir) / name
    return path if path.is_file() else None


# ====================================================================== listing / pruning


def list_backups(directory: App | str | Path | None) -> list[BackupFile]:
    """Backup files in the directory, newest first (other files are ignored)."""
    folder = backup_dir(directory)
    if not folder.is_dir():
        return []
    files: list[BackupFile] = []
    for entry in folder.iterdir():
        created = created_from_name(entry.name)
        if created is None:
            continue
        try:
            stat = entry.stat()
        except OSError:
            continue
        if not entry.is_file():
            continue
        mtime = datetime.fromtimestamp(stat.st_mtime, timezone.utc)
        files.append(BackupFile(entry.name, entry, stat.st_size, mtime, created))
    files.sort(key=lambda f: (f.created_at, f.mtime, f.name), reverse=True)
    return files


def prune(directory: App | str | Path | None, keep: int, *, protect: set[Path] | None = None) -> list[Path]:
    """Delete all but the newest `keep` (at least 1) backups; also stale temp files and old uploads."""
    folder = backup_dir(directory)
    keep = max(1, int(keep or 1))
    protected = {p.resolve() for p in (protect or set())}
    deleted: list[Path] = []
    for item in list_backups(folder)[keep:]:
        if item.path.resolve() in protected:
            continue
        try:
            item.path.unlink()
            deleted.append(item.path)
        except OSError as exc:
            logger.warning("Could not delete old backup %s: %s", item.path, exc)
    now = time.time()
    if folder.is_dir():
        for entry in folder.iterdir():
            if entry.name.startswith((".tmp-", ".speedvipbot-backup-")):
                with contextlib.suppress(OSError):
                    if now - entry.stat().st_mtime > STALE_TEMP_SECONDS:
                        shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
        uploads = folder / UPLOADS_DIR
        if uploads.is_dir():
            for entry in uploads.iterdir():
                with contextlib.suppress(OSError):
                    if entry.is_file() and now - entry.stat().st_mtime > STALE_UPLOAD_SECONDS:
                        entry.unlink()
    return deleted


def delete_backup(directory: App | str | Path | None, name: str) -> bool:
    path = file_in_dir(directory, name)
    if path is None:
        return False
    try:
        path.unlink()
    except OSError:
        return False
    return True


def upload_path(app: App) -> Path:
    """A fresh, safe file name for a backup uploaded through the bot."""
    folder = backup_dir(app) / UPLOADS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"upload-{utcnow():%Y%m%d-%H%M%S}-{secrets.token_hex(4)}{SUFFIX}"


def is_upload(app: App, path: Path) -> bool:
    try:
        return path.resolve().parent == (backup_dir(app) / UPLOADS_DIR).resolve()
    except OSError:
        return False


# ====================================================================== create


def _format_pg_csv_cell(val: Any) -> str:
    """Format one Python cell as PostgreSQL COPY (FORMAT csv) text so SQLite dumps load cleanly into PG."""
    if val is None:
        return ""
    if isinstance(val, bool):
        return "t" if val else "f"
    if isinstance(val, (dict, list)):
        raw = json.dumps(val, ensure_ascii=False)
    elif isinstance(val, datetime):
        dt = val.replace(tzinfo=timezone.utc) if val.tzinfo is None else val.astimezone(timezone.utc)
        raw = dt.isoformat()
    elif isinstance(val, date):
        raw = val.isoformat()
    else:
        raw = str(val)
    if raw == "":
        return '""'  # Distinguish empty string "" from NULL in PostgreSQL CSV format.
    if any(ch in raw for ch in (",", '"', "\n", "\r")):
        return '"' + raw.replace('"', '""') + '"'
    return raw


def _write_pg_csv(path: Path, columns: list[str], rows: list[Any]) -> int:
    lines = [",".join(_format_pg_csv_cell(c) for c in columns)]
    for row in rows:
        lines.append(",".join(_format_pg_csv_cell(v) for v in row))
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(rows)


async def _dump_sqlite(conn: AsyncConnection, data_dir: Path) -> tuple[str | None, dict[str, int]]:
    """Dump all tables to PostgreSQL-compatible data/<table>.csv on SQLite."""
    counts: dict[str, int] = {}
    for table in Base.metadata.sorted_tables:
        columns = [column.name for column in table.columns]
        res = await conn.execute(select(*[table.c[col] for col in columns]))
        rows = res.all()
        counts[table.name] = await asyncio.to_thread(_write_pg_csv, data_dir / f"{table.name}.csv", columns, rows)
    return None, counts


async def _dump(conn: AsyncConnection, data_dir: Path) -> tuple[str | None, dict[str, int]]:
    """COPY every table to data/<table>.csv in one REPEATABLE READ, READ ONLY transaction."""
    await conn.execute(text("SET LOCAL TimeZone = 'UTC'"))  # also starts the snapshot transaction
    await conn.execute(text("SET LOCAL DateStyle = 'ISO, YMD'"))
    revision: str | None = None
    if (await conn.execute(text("SELECT to_regclass('public.alembic_version')"))).scalar() is not None:
        revision = (await conn.execute(text("SELECT version_num FROM alembic_version LIMIT 1"))).scalar()
    raw = await conn.get_raw_connection()
    driver: Any = raw.driver_connection
    counts: dict[str, int] = {}
    for table in Base.metadata.sorted_tables:
        columns = [column.name for column in table.columns]
        status = await driver.copy_from_table(
            table.name,
            schema_name="public",
            columns=columns,
            output=str(data_dir / f"{table.name}.csv"),
            format="csv",
            header=True,
        )
        counts[table.name] = _copy_count(status)
    return revision, counts


def _tar_filter(info: tarfile.TarInfo) -> tarfile.TarInfo:
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    info.mode = 0o600
    return info


def _write_tar(target: Path, work: Path, members: list[str]) -> None:
    with tarfile.open(target, "w:gz", compresslevel=6) as tar:
        tar.add(work / "manifest.json", arcname="manifest.json", filter=_tar_filter)
        for name in members:
            tar.add(work / name, arcname=name, filter=_tar_filter)


def head_revision() -> str | None:
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    return script.get_current_head()


def revision_known(revision: str) -> bool:
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    from alembic.util import CommandError

    script = ScriptDirectory.from_config(Config(str(ALEMBIC_INI)))
    try:
        return script.get_revision(revision) is not None
    except (CommandError, KeyError, ValueError) as exc:
        logger.info("Unknown Alembic revision %s: %s", revision, exc)
        return False
    except Exception as exc:  # alembic raises a few ResolutionError subclasses
        logger.info("Unknown Alembic revision %s: %s", revision, exc)
        return False


async def create_backup(
    app: App,
    *,
    source: str = "bot",
    directory: str | Path | None = None,
    do_prune: bool = True,
    protect: set[Path] | None = None,
) -> BackupInfo:
    """Write a new backup file (temp file + atomic rename), record K.BACKUP_LAST_AT, prune old files."""
    folder = Path(directory) if directory is not None else backup_dir(app)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        work = Path(tempfile.mkdtemp(prefix=".tmp-backup-", dir=folder))
    except OSError as exc:
        raise BackupError(t.ERR_DISK.format(error=esc(exc)), f"cannot write to {folder}: {exc}") from exc
    now = utcnow()
    final = _unique_path(folder, now)
    part = folder / f".{final.name}.part"
    try:
        data_dir = work / "data"
        data_dir.mkdir()
        try:
            async with app.session_factory() as session:
                bind_dialect = dialect_name(session)
                if bind_dialect == "postgresql":
                    conn = await session.connection(
                        execution_options={"isolation_level": "REPEATABLE READ", "postgresql_readonly": True}
                    )
                    revision, counts = await _dump(conn, data_dir)
                else:
                    conn = await session.connection()
                    revision, counts = await _dump_sqlite(conn, data_dir)
                await session.rollback()
        except (DBAPIError, OSError) as exc:
            raise BackupError(t.ERR_DUMP.format(error=esc(exc)), f"database dump failed: {exc}") from exc
        if revision is None:
            # The database was created without Alembic (e.g. tests); the models equal the code's head.
            revision = await asyncio.to_thread(head_revision)
            logger.warning("alembic_version table missing; recording head revision %s", revision)
        members = [f"data/{name}.csv" for name in counts]
        hashes = {name: await asyncio.to_thread(_sha256, work / name) for name in members}
        key = app.config.secret_key.get_secret_value()
        manifest = {
            "format": FORMAT,
            "format_version": FORMAT_VERSION,
            "app_version": app_package.__version__,
            "alembic_revision": revision,
            "created_at": now.isoformat(),
            "source": source,
            "tables": counts,
            "files": hashes,
            "secret_key": key,
            "key_fingerprint": fingerprint(key),
        }
        (work / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            await asyncio.to_thread(_write_tar, part, work, members)
            os.chmod(part, 0o600)
            os.replace(part, final)
        except OSError as exc:
            raise BackupError(t.ERR_DISK.format(error=esc(exc)), f"cannot write the backup file: {exc}") from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)
        with contextlib.suppress(OSError):
            part.unlink(missing_ok=True)
    size = final.stat().st_size
    try:
        await app.settings.set(K.BACKUP_LAST_AT, now.isoformat())
    except Exception:  # the file exists; a settings hiccup must not fail the backup
        logger.warning("Could not record the backup time", exc_info=True)
    if do_prune:
        keep = await app.settings.get(K.BACKUP_KEEP)
        protected = set(protect or set()) | {final}
        deleted = await asyncio.to_thread(prune, folder, int(keep or 1), protect=protected)
        if deleted:
            logger.info("Pruned old backups: %s", ", ".join(p.name for p in deleted))
    logger.info("Backup created: %s (%s bytes, source=%s)", final, size, source)
    return BackupInfo(final, size, now, counts, sum(counts.values()), source)


# ====================================================================== inspect


def _err_corrupt() -> BackupError:
    return BackupError(t.ERR_CORRUPT, "the file is corrupt or truncated", invalid=True)


def _err_not_ours(detail: str = "") -> BackupError:
    return BackupError(t.ERR_NOT_OURS, "not a SpeedVipBot backup" + (f" ({detail})" if detail else ""), invalid=True)


def _err_tampered(detail: str) -> BackupError:
    return BackupError(t.ERR_TAMPERED, f"checksum/manifest mismatch: {detail}", invalid=True)


def _member_name(info: tarfile.TarInfo) -> str:
    name = info.name
    while name.startswith("./"):
        name = name[2:]
    return name


def _scan(path: Path, extract_to: Path | None) -> Manifest:
    """Read the whole archive once: verify members, checksums and the manifest (optionally extract)."""
    if not path.is_file():
        raise BackupError(t.ERR_NOT_FOUND, f"backup file not found: {path}", invalid=True)
    manifest_raw: bytes | None = None
    hashes: dict[str, str] = {}
    try:
        with tarfile.open(path, "r:gz") as tar:
            count = 0
            for info in tar:
                count += 1
                if count > MAX_MEMBERS:
                    raise _err_not_ours("too many files")
                name = _member_name(info)
                if info.isdir() and name in ("", ".", "data", "data/"):
                    continue
                if not info.isfile():
                    raise _err_not_ours(f"unexpected entry {name!r}")
                if name != "manifest.json" and not _MEMBER_RE.match(name):
                    raise _err_not_ours(f"unexpected file {name!r}")
                if name in hashes or (name == "manifest.json" and manifest_raw is not None):
                    raise _err_not_ours(f"duplicate file {name!r}")
                handle = tar.extractfile(info)
                if handle is None:  # pragma: no cover - regular files always have a handle
                    raise _err_corrupt()
                if name == "manifest.json":
                    if info.size > MANIFEST_MAX:
                        raise _err_not_ours("manifest too large")
                    manifest_raw = handle.read()
                    continue
                digest = hashlib.sha256()
                out = None
                if extract_to is not None:
                    target = extract_to / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    out = target.open("wb")
                try:
                    for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                        digest.update(chunk)
                        if out is not None:
                            out.write(chunk)
                finally:
                    if out is not None:
                        out.close()
                hashes[name] = digest.hexdigest()
    except BackupError:
        raise
    except (tarfile.TarError, EOFError, zlib.error, OSError) as exc:
        logger.info("Corrupt backup %s: %s", path, exc)
        raise _err_corrupt() from exc
    if manifest_raw is None:
        raise _err_not_ours("manifest.json missing")
    manifest = _parse_manifest(manifest_raw, hashes)
    return Manifest(**{**manifest.__dict__, "path": path, "size": path.stat().st_size})


def _parse_manifest(raw: bytes, hashes: dict[str, str]) -> Manifest:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise _err_not_ours("manifest is not JSON") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise _err_not_ours("wrong format marker")
    version = data.get("format_version")
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        raise _err_not_ours("bad format_version")
    if version > FORMAT_VERSION:
        raise BackupError(t.ERR_NEWER_FORMAT, f"backup format v{version} is newer than this code (v{FORMAT_VERSION})", invalid=True)
    tables, files = data.get("tables"), data.get("files")
    revision, key, key_fp = data.get("alembic_revision"), data.get("secret_key"), data.get("key_fingerprint")
    if not isinstance(tables, dict) or not isinstance(files, dict) or not isinstance(revision, str) or not revision:
        raise _err_not_ours("manifest fields missing")
    for name, rows in tables.items():
        if not isinstance(name, str) or not _TABLE_RE.match(name) or not isinstance(rows, int) or rows < 0:
            raise _err_not_ours(f"bad table entry {name!r}")
    expected = {f"data/{name}.csv" for name in tables}
    if set(files) != expected:
        raise _err_tampered("file list does not match the tables")
    if set(hashes) != expected:
        raise _err_tampered("archive files do not match the manifest")
    for name, digest in files.items():
        if hashes.get(name) != digest:
            raise _err_tampered(f"checksum of {name}")
    if not isinstance(key, str) or not isinstance(key_fp, str):
        raise _err_not_ours("secret key missing")
    try:
        Fernet(key.encode())
    except (ValueError, TypeError) as exc:
        raise _err_tampered("invalid secret key") from exc
    if fingerprint(key) != key_fp:
        raise _err_tampered("key fingerprint")
    try:
        created = datetime.fromisoformat(str(data.get("created_at")))
    except ValueError as exc:
        raise _err_not_ours("bad created_at") from exc
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return Manifest(
        format_version=version,
        app_version=str(data.get("app_version") or "?"),
        alembic_revision=revision,
        created_at=created,
        source=str(data.get("source") or "?"),
        tables={str(k): int(v) for k, v in tables.items()},
        files={str(k): str(v) for k, v in files.items()},
        secret_key=key,
        key_fingerprint=key_fp,
    )


def _check_revision(manifest: Manifest) -> None:
    if not revision_known(manifest.alembic_revision):
        raise BackupError(
            t.ERR_NEWER_REVISION,
            f"the backup's schema revision {manifest.alembic_revision} is unknown to this code; update the bot first",
            invalid=True,
        )


def read_manifest_quick(path: str | Path) -> dict[str, Any] | None:
    """The manifest of a backup without verifying checksums (it is the first member), or None.
    For list/detail screens only; restores always run the full inspection."""
    try:
        with tarfile.open(path, "r:gz") as tar:
            for info in tar:
                if _member_name(info) != "manifest.json" or not info.isfile() or info.size > MANIFEST_MAX:
                    return None
                handle = tar.extractfile(info)
                data = json.loads(handle.read().decode("utf-8")) if handle else None
                return data if isinstance(data, dict) and data.get("format") == FORMAT else None
    except (tarfile.TarError, EOFError, zlib.error, OSError, UnicodeDecodeError, ValueError):
        return None
    return None


def inspect_backup_sync(path: str | Path) -> Manifest:
    manifest = _scan(Path(path), None)
    _check_revision(manifest)
    return manifest


async def inspect_backup(path: str | Path) -> Manifest:
    """Validate structure, checksums, format version and schema revision; raises BackupError."""
    return await asyncio.to_thread(inspect_backup_sync, path)


# ====================================================================== restore


def _subprocess_env(app: App) -> dict[str, str]:
    config = app.config
    env = dict(os.environ)
    env.update(
        POSTGRES_HOST=config.postgres_host,
        POSTGRES_PORT=str(config.postgres_port),
        POSTGRES_DB=config.postgres_db,
        POSTGRES_USER=config.postgres_user,
        POSTGRES_PASSWORD=config.postgres_password.get_secret_value() if config.postgres_password else "",
        BOT_TOKEN=config.bot_token.get_secret_value(),
        ADMIN_IDS=",".join(str(i) for i in sorted(config.admin_ids)),
        SECRET_KEY=config.secret_key.get_secret_value(),
    )
    return env


async def run_alembic(app: App, *args: str) -> None:
    """Run Alembic in a subprocess (migrations/env.py uses asyncio.run, so never in-process)."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        "-c",
        str(ALEMBIC_INI),
        *args,
        cwd=str(ROOT),
        env=_subprocess_env(app),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(), timeout=ALEMBIC_TIMEOUT)
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        raise RuntimeError(f"alembic {' '.join(args)} timed out") from None
    if process.returncode != 0:
        tail = output.decode(errors="replace")[-2000:]
        raise RuntimeError(f"alembic {' '.join(args)} failed (exit {process.returncode}): {tail}")


async def _terminate_lock_holders(conn: AsyncConnection) -> None:
    await conn.execute(
        text(
            "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
            "WHERE datname = current_database() AND pid <> pg_backend_pid() "
            "AND state IN ('active', 'idle in transaction', 'idle in transaction (aborted)')"
        )
    )


async def _drop_schema(engine: Any) -> None:
    """Empty the database: DROP SCHEMA public CASCADE (fallback: drop every object one by one)."""
    for attempt in range(2):
        try:
            async with engine.begin() as conn:
                await conn.execute(text("SET LOCAL lock_timeout = '20s'"))
                await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
                await conn.execute(text("CREATE SCHEMA public"))
                with contextlib.suppress(DBAPIError):
                    async with conn.begin_nested():
                        await conn.execute(text("ALTER SCHEMA public OWNER TO pg_database_owner"))
                with contextlib.suppress(DBAPIError):
                    async with conn.begin_nested():
                        await conn.execute(text("GRANT USAGE ON SCHEMA public TO PUBLIC"))
            return
        except DBAPIError as exc:
            message = str(exc).lower()
            if "lock" in message and attempt == 0:
                logger.warning("Restore waits for locks; terminating sessions that hold them")
                async with engine.begin() as conn:
                    await _terminate_lock_holders(conn)
                continue
            if "must be owner" in message or "permission denied" in message:
                logger.warning("Cannot drop schema public (%s); dropping objects one by one", exc)
                await _drop_objects(engine)
                return
            raise


async def _drop_objects(engine: Any) -> None:
    async with engine.begin() as conn:
        await conn.execute(text("SET LOCAL lock_timeout = '30s'"))
        for kind, query in (
            ("VIEW", "SELECT viewname FROM pg_views WHERE schemaname = 'public'"),
            ("TABLE", "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"),
            ("SEQUENCE", "SELECT sequence_name FROM information_schema.sequences WHERE sequence_schema = 'public'"),
            (
                "TYPE",
                "SELECT t.typname FROM pg_type t JOIN pg_namespace n ON n.oid = t.typnamespace "
                "WHERE n.nspname = 'public' AND t.typtype IN ('e', 'd', 'c') AND NOT EXISTS "
                "(SELECT 1 FROM pg_class c WHERE c.reltype = t.oid)",
            ),
        ):
            for name in (await conn.execute(text(query))).scalars().all():
                await conn.execute(text(f"DROP {kind} IF EXISTS public.{_qi(name)} CASCADE"))


def _parse_pg_csv(path: Path) -> tuple[list[str], list[list[str | None]]]:
    """Parse a PostgreSQL/SQLite backup CSV while distinguishing unquoted NULL (None) from ''."""
    text_data = path.read_text(encoding="utf-8")
    rows: list[list[str | None]] = []
    row: list[str | None] = []
    buf: list[str] = []
    in_quotes = False
    was_quoted = False
    i = 0
    n = len(text_data)
    while i < n:
        ch = text_data[i]
        if in_quotes:
            if ch == '"':
                if i + 1 < n and text_data[i + 1] == '"':
                    buf.append('"')
                    i += 2
                    continue
                in_quotes = False
            else:
                buf.append(ch)
        else:
            if ch == '"':
                in_quotes = True
                was_quoted = True
            elif ch == ",":
                row.append("".join(buf) if (buf or was_quoted) else None)
                buf.clear()
                was_quoted = False
            elif ch in ("\r", "\n"):
                if ch == "\r" and i + 1 < n and text_data[i + 1] == "\n":
                    i += 1
                row.append("".join(buf) if (buf or was_quoted) else None)
                buf.clear()
                was_quoted = False
                if row != [None]:
                    rows.append(row)
                row = []
            else:
                buf.append(ch)
        i += 1
    if buf or was_quoted or row:
        row.append("".join(buf) if (buf or was_quoted) else None)
        if row != [None]:
            rows.append(row)
    if not rows:
        return [], []
    header = [c or "" for c in rows[0]]
    return header, rows[1:]


def _coerce_sqlite_cell(raw: str | None, col: Any) -> Any:
    if raw is None:
        return None
    col_type = col.type
    if isinstance(col_type, sa.Boolean):
        return raw.lower() in ("t", "true", "1", "yes")
    if isinstance(col_type, sa.Integer):
        return int(raw)
    if isinstance(col_type, sa.Numeric):
        return Decimal(raw)
    if isinstance(col_type, sa.Float):
        return float(raw)
    if isinstance(col_type, (sa.DateTime, UtcDateTime)):
        normalized = re.sub(r"([+-]\d{2})$", r"\1:00", raw.replace(" ", "T"))
        dt = datetime.fromisoformat(normalized)
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    if isinstance(col_type, sa.Date):
        return date.fromisoformat(raw[:10])
    if isinstance(col_type, sa.JSON):
        return json.loads(raw)
    return raw


async def _load_sqlite(conn: AsyncConnection, manifest: Manifest, data_dir: Path) -> dict[str, int]:
    """Load PostgreSQL-or-SQLite CSV files cleanly into SQLite."""
    table_map = {t.name: t for t in Base.metadata.sorted_tables}
    loaded: dict[str, int] = {}
    for table_name in manifest.tables:
        table = table_map.get(table_name)
        path = data_dir / f"{table_name}.csv"
        header, rows = await asyncio.to_thread(_parse_pg_csv, path)
        if not header:
            raise RuntimeError(f"{table_name}.csv has no header")
        if table is None:
            continue
        col_map = {c.name: c for c in table.columns}
        unknown = [c for c in header if c not in col_map]
        if unknown:
            raise RuntimeError(f"table {table_name} has unknown columns {unknown}")
        if not rows:
            loaded[table_name] = 0
            continue
        cols = [col_map[c] for c in header]
        batch: list[dict[str, Any]] = []
        count = 0
        for raw_row in rows:
            if len(raw_row) != len(cols):
                raise RuntimeError(f"table {table_name} row length mismatch ({len(raw_row)} != {len(cols)})")
            batch.append({c.name: _coerce_sqlite_cell(val, c) for c, val in zip(cols, raw_row, strict=True)})
            if len(batch) >= 250:
                await conn.execute(table.insert(), batch)
                count += len(batch)
                batch.clear()
        if batch:
            await conn.execute(table.insert(), batch)
            count += len(batch)
        loaded[table_name] = count
    return loaded


def _csv_header(path: Path) -> list[str]:
    with path.open("r", encoding="utf-8", newline="") as fh:
        return next(csv.reader(fh), [])


async def _load(conn: AsyncConnection, manifest: Manifest, data_dir: Path) -> dict[str, int]:
    await conn.execute(text("SET LOCAL TimeZone = 'UTC'"))
    await conn.execute(text("SET LOCAL DateStyle = 'ISO, YMD'"))
    if (await conn.execute(text("SELECT rolsuper FROM pg_roles WHERE rolname = current_user"))).scalar():
        await conn.execute(text("SET LOCAL session_replication_role = replica"))  # skip FK triggers (faster)
    rows = await conn.execute(
        text("SELECT table_name, column_name FROM information_schema.columns WHERE table_schema = 'public'")
    )
    existing: dict[str, set[str]] = {}
    for table_name, column_name in rows.all():
        existing.setdefault(table_name, set()).add(column_name)
    raw = await conn.get_raw_connection()
    driver: Any = raw.driver_connection
    loaded: dict[str, int] = {}
    # The manifest keeps the FK dependency order of the code that wrote it (Base.metadata.sorted_tables).
    # The only FK cycle-like case is users.referred_by -> users; a single COPY checks FKs at its end.
    for table in manifest.tables:
        path = data_dir / f"{table}.csv"
        header = await asyncio.to_thread(_csv_header, path)
        if not header:
            raise RuntimeError(f"{table}.csv has no header")
        if table not in existing:
            raise RuntimeError(f"table {table} does not exist in revision {manifest.alembic_revision}")
        unknown = [c for c in header if c not in existing[table]]
        if unknown:
            raise RuntimeError(f"table {table} has unknown columns {unknown}")
        status = await driver.copy_to_table(
            table, schema_name="public", source=str(path), columns=header, format="csv", header=True
        )
        loaded[table] = _copy_count(status)
    return loaded


async def _inspect_present_columns(conn: AsyncConnection) -> set[tuple[str, str]]:
    def _scan_cols(sync_conn: Any) -> set[tuple[str, str]]:
        insp = sa.inspect(sync_conn)
        out: set[tuple[str, str]] = set()
        for tname in insp.get_table_names():
            for col in insp.get_columns(tname):
                out.add((tname, str(col["name"])))
        return out

    return await conn.run_sync(_scan_cols)


async def _reencrypt(conn: AsyncConnection, old: Cipher, new: Cipher) -> tuple[int, int]:
    """Decrypt every secret with the backup's key and encrypt it with the current one."""
    done = failed = 0
    tables = {table.name: table for table in Base.metadata.sorted_tables}
    present = await _inspect_present_columns(conn)

    def convert(token: str | None) -> str | None:
        nonlocal done, failed
        if not token:
            return token
        try:
            plain = old.decrypt(token)
        except ValueError:
            failed += 1
            return token
        done += 1
        return new.encrypt(plain)

    for table_name, columns in SECRET_COLUMNS.items():
        cols = [c for c in columns if (table_name, c) in present]
        table = tables.get(table_name)
        if not cols or table is None:
            continue
        pk = [c.name for c in table.primary_key.columns]
        select_sql = f"SELECT {', '.join(_qi(c) for c in pk + cols)} FROM {_qi(table_name)}"
        for row in (await conn.execute(text(select_sql))).all():
            values = dict(zip(pk + cols, row, strict=True))
            updates = {c: convert(values[c]) for c in cols}
            if all(updates[c] == values[c] for c in cols):
                continue
            sets = ", ".join(f"{_qi(c)} = :v_{i}" for i, c in enumerate(cols))
            where = " AND ".join(f"{_qi(c)} = :k_{i}" for i, c in enumerate(pk))
            params = {f"v_{i}": updates[c] for i, c in enumerate(cols)}
            params.update({f"k_{i}": values[c] for i, c in enumerate(pk)})
            await conn.execute(text(f"UPDATE {_qi(table_name)} SET {sets} WHERE {where}"), params)

    if ("settings", "value") in present and SECRET_KEYS:
        rows = await conn.execute(select(Setting.key, Setting.value).where(Setting.key.in_(sorted(SECRET_KEYS))))
        for key, value in rows.all():
            if not (isinstance(value, dict) and isinstance(value.get("enc"), str)):
                continue
            token = convert(value["enc"])
            if token == value["enc"]:
                continue
            await conn.execute(
                update(Setting).where(Setting.key == key).values(value={**value, "enc": token})
            )
    return done, failed


async def _reset_sequences(conn: AsyncConnection) -> None:
    rows = await conn.execute(
        text(
            "SELECT table_name, column_name, seq FROM ("
            "  SELECT c.table_name, c.column_name, "
            "  pg_get_serial_sequence(format('%I.%I', c.table_schema, c.table_name), c.column_name) AS seq "
            "  FROM information_schema.columns c WHERE c.table_schema = 'public'"
            ") s WHERE seq IS NOT NULL"
        )
    )
    for table_name, column_name, seq in rows.all():
        await conn.execute(
            text(
                f"SELECT setval(CAST(:seq AS regclass), "
                f"COALESCE((SELECT MAX({_qi(column_name)}) FROM {_qi(table_name)}), 0) + 1, false)"
            ),
            {"seq": seq},
        )


async def clear_caches(app: App) -> None:
    app.settings.clear_cache()
    app.invalidate_admins()
    with contextlib.suppress(Exception):
        await app.emoji.reload()


async def restore_backup(
    app: App,
    path: str | Path,
    *,
    safety_backup: bool = True,
    progress: Callable[[str], Awaitable[None] | None] | None = None,
) -> RestoreReport:
    """Replace the whole database with the backup's content (see the module docstring)."""
    started = time.monotonic()
    source = Path(path)
    folder = backup_dir(app)
    folder.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=".tmp-restore-", dir=folder))

    async def step(name: str) -> None:
        logger.info("Restore: %s", name)
        if progress is not None:
            result = progress(name)
            if asyncio.iscoroutine(result):
                await result

    try:
        await step("inspect")
        manifest = await asyncio.to_thread(_scan, source, work)
        await asyncio.to_thread(_check_revision, manifest)

        flag_set = True
        try:
            flag_set = bool(await app.redis.set(RESTORE_FLAG_KEY, source.name, nx=True, ex=RESTORE_FLAG_TTL))
        except Exception:
            logger.warning("Could not set the restore flag (Redis unavailable); restoring anyway", exc_info=True)
        if not flag_set:
            raise BackupError(t.ERR_BUSY, "another restore is running")
        try:
            safety: Path | None = None
            if safety_backup:
                await step("safety backup")
                try:
                    info = await create_backup(app, source="safety", do_prune=False)
                    safety = info.path
                except Exception:
                    logger.warning("Safety backup before restore failed; continuing", exc_info=True)
            report = await _restore_database(app, manifest, work, step)
            report.safety_backup = safety
        finally:
            with contextlib.suppress(Exception):
                await app.redis.delete(RESTORE_FLAG_KEY)
        await clear_caches(app)
        report.seconds = round(time.monotonic() - started, 1)
        logger.info("Restore finished: %s rows from %s in %ss", report.rows, source.name, report.seconds)
        return report
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _restore_target_url(app: App) -> Any:
    bind = getattr(app.session_factory, "kw", {}).get("bind")
    if bind is not None and getattr(bind, "url", None) is not None:
        return bind.url
    return app.config.database_url


async def _restore_database(
    app: App, manifest: Manifest, work: Path, step: Callable[[str], Awaitable[None]]
) -> RestoreReport:
    target_url = _restore_target_url(app)
    engine = create_engine(app.config, url=target_url) if "sqlite" in str(target_url) else create_async_engine(target_url, poolclass=NullPool)
    is_sqlite = dialect_name(engine) == "sqlite"
    stage = t.STEP_DROP
    dropped = False
    try:
        if is_sqlite:
            await step("drop schema")
            async with engine.begin() as conn:
                await conn.execute(text("PRAGMA foreign_keys=OFF"))
                await conn.run_sync(Base.metadata.drop_all)
                dropped = True
                stage = t.STEP_SCHEMA
                await step("sqlite schema")
                await conn.run_sync(Base.metadata.create_all)
                stage = t.STEP_LOAD
                await step("load data")
                loaded = await _load_sqlite(conn, manifest, work / "data")
                reencrypted = failed = 0
                if manifest.key_fingerprint != fingerprint(app.config.secret_key.get_secret_value()):
                    reencrypted, failed = await _reencrypt(conn, Cipher(manifest.secret_key), app.cipher)
                await conn.execute(text("PRAGMA foreign_keys=ON"))
            return RestoreReport(manifest=manifest, tables=loaded, reencrypted=reencrypted, reencrypt_failed=failed)

        await step("drop schema")
        await _drop_schema(engine)
        dropped = True
        stage = t.STEP_SCHEMA
        await step(f"alembic upgrade {manifest.alembic_revision}")
        await run_alembic(app, "upgrade", manifest.alembic_revision)
        stage = t.STEP_LOAD
        await step("load data")
        reencrypted = failed = 0
        async with engine.begin() as conn:
            loaded = await _load(conn, manifest, work / "data")
            if manifest.key_fingerprint != fingerprint(app.config.secret_key.get_secret_value()):
                reencrypted, failed = await _reencrypt(conn, Cipher(manifest.secret_key), app.cipher)
            await _reset_sequences(conn)
        stage = t.STEP_UPGRADE
        await step("alembic upgrade head")
        await run_alembic(app, "upgrade", "head")
        return RestoreReport(manifest=manifest, tables=loaded, reencrypted=reencrypted, reencrypt_failed=failed)
    except BackupError:
        raise
    except Exception as exc:
        logger.exception("Restore failed at stage %s", stage)
        if dropped and not is_sqlite:
            # Leave at least a usable (possibly empty) schema so the bot keeps running.
            with contextlib.suppress(Exception):
                await run_alembic(app, "upgrade", "head")
        raise BackupError(
            t.ERR_RESTORE.format(step=stage),
            f"restore failed during '{stage}': {exc}. The database may be empty now; restore again or try another file.",
        ) from exc
    finally:
        await engine.dispose()


# ====================================================================== Telegram delivery


async def destination_chats(app: App) -> list[int]:
    """Where backup files go: the backup channel if set, otherwise every admin's PM."""
    chat_id = await app.settings.get(K.BACKUP_CHAT_ID)
    if chat_id:
        return [int(chat_id)]
    return sorted(await app.admin_ids())


async def backup_caption(app: App, *, created_at: datetime, size: int, source: str, tables: dict[str, int]) -> str:
    shop = await app.settings.get(K.SHOP_NAME)
    return t.CAPTION.format(
        shop=esc(shop),
        date=jdatetime_str(created_at, app.config.tz),
        size=human_size(size),
        source=t.SOURCE.get(source, esc(source)),
        users=num(tables.get("users", 0)),
        services=num(tables.get("services", 0)),
        invoices=num(tables.get("invoices", 0)),
        confidential=t.CONFIDENTIAL,
    )


async def send_backup_file(app: App, bot: Bot, path: Path, caption: str, chat_ids: list[int]) -> SendResult:
    """Send the file as a document (uploaded once, then re-sent by file_id). Never raises."""
    result = SendResult()
    try:
        size = path.stat().st_size
    except OSError:
        result.failed = list(chat_ids)
        return result
    if size > send_limit(app):
        result.too_big = True
        return result
    file_id: str | None = None
    for chat_id in dict.fromkeys(chat_ids):
        for _attempt in range(3):
            try:
                document: Any = file_id or FSInputFile(path, filename=path.name)
                message: Message = await bot.send_document(
                    chat_id, document, caption=caption, request_timeout=900
                )
                if file_id is None and message.document is not None:
                    file_id = message.document.file_id
                result.sent_to.append(chat_id)
                break
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after + 0.5)
            except (TelegramForbiddenError, TelegramAPIError) as exc:
                logger.warning("Could not send backup to %s: %s", chat_id, exc)
                result.failed.append(chat_id)
                break
            except Exception as exc:  # network errors while uploading a big file
                logger.warning("Could not send backup to %s: %s", chat_id, exc)
                result.failed.append(chat_id)
                break
    return result


def last_backup_at(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def is_due(last: datetime | None, interval_hours: int, now: datetime | None = None) -> bool:
    if last is None:
        return True
    now = now or utcnow()
    return now - last >= timedelta(hours=max(1, int(interval_hours or 1)))


__all__ = [
    "BackupError",
    "BackupFile",
    "BackupInfo",
    "Manifest",
    "RestoreReport",
    "SendResult",
    "backup_caption",
    "create_backup",
    "delete_backup",
    "destination_chats",
    "inspect_backup",
    "list_backups",
    "prune",
    "restore_backup",
    "send_backup_file",
]
