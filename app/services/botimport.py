"""Import users, wallet balances and reseller panels from ANOTHER selling bot's backup.

Scope today: bots whose backup is a PostgreSQL dump with the «reseller panel» data model
(tables `users`, `wallets`, `reseller_panels`, …) — the family the sample
`backup_*_bot_*.tar.gz` belongs to. The reader turns a plain-SQL dump (the `COPY … FROM stdin`
blocks pg_dump writes) into row dicts; the mapper writes them into this bot's own models:

  source `users` + `wallets`  ->  our `User` (id = telegram id, balance credited once)
  source `reseller_panels`    ->  our `Service(kind=reseller)` + `ResellerAccount`

Everything is idempotent: users merge by telegram id, a balance is credited at most once
(guarded by a marked wallet transaction), and a reseller panel is skipped when one with the same
panel URL + username already exists. A custom-format dump (`*.dump`) is converted to this plain SQL
by `vipbot import-bot` before it reaches the mapper (the bot image has no pg client).
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import ProductKind, ServiceStatus
from app.db.models import ResellerAccount, Service, User, WalletTransaction

logger = logging.getLogger(__name__)


class BotImportError(Exception):
    """A backup file could not be read (bad archive, missing database, no pg client, …)."""

IMPORT_REASON = "import"
_COPY_RE = re.compile(r"^COPY\s+(?:public\.)?\"?(?P<tbl>[A-Za-z_][A-Za-z0-9_]*)\"?\s*\((?P<cols>[^)]*)\)\s+FROM\s+stdin;\s*$")

# escape sequences used by Postgres' text COPY format
_UNESCAPE = {"\\n": "\n", "\\t": "\t", "\\r": "\r", "\\\\": "\\", "\\b": "\b", "\\f": "\f", "\\v": "\v"}


def _unescape(value: str) -> str:
    if "\\" not in value:
        return value
    out: list[str] = []
    i = 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            out.append(_UNESCAPE.get(value[i : i + 2], value[i + 1]))
            i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def parse_copy_dump(sql: str) -> dict[str, list[dict]]:
    """Parse the `COPY <table> (cols) FROM stdin;` blocks of a plain pg_dump into {table: [row dict]}."""
    tables: dict[str, list[dict]] = {}
    lines = sql.splitlines()
    i = 0
    while i < len(lines):
        m = _COPY_RE.match(lines[i].strip())
        if not m:
            i += 1
            continue
        table = m.group("tbl")
        cols = [c.strip().strip('"') for c in m.group("cols").split(",")]
        rows = tables.setdefault(table, [])
        i += 1
        while i < len(lines) and lines[i] != "\\.":
            parts = lines[i].split("\t")
            if len(parts) == len(cols):
                rows.append({c: (None if v == "\\N" else _unescape(v)) for c, v in zip(cols, parts)})
            i += 1
        i += 1  # skip the "\." terminator
    return tables


# ---------------------------------------------------------------------------- helpers


def _to_int(value: object, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(Decimal(str(value)))
    except (InvalidOperation, ValueError, TypeError):
        return default


def _to_dt(value: object) -> datetime | None:
    if not value:
        return None
    text = str(value).strip().replace(" ", "T", 1)
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _gb(bytes_value: object) -> int:
    return _to_int(bytes_value) // (1024 ** 3)


@dataclass
class ImportReport:
    users_created: int = 0
    users_merged: int = 0
    balance_credited: int = 0  # Toman total
    panels_created: int = 0
    panels_skipped: int = 0
    notes: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"کاربران جدید: {self.users_created}\n"
            f"کاربران موجود (ادغام): {self.users_merged}\n"
            f"کیف پول شارژشده: {self.balance_credited:,} تومان\n"
            f"پنل‌های واردشده: {self.panels_created}\n"
            f"پنل‌های تکراری (رد شد): {self.panels_skipped}"
        )


def looks_like_reseller_bot(tables: dict[str, list[dict]]) -> bool:
    return "users" in tables and "reseller_panels" in tables


# ---------------------------------------------------------------------------- reading a backup file

_SQLITE_SUFFIXES = (".sqlite3", ".sqlite", ".db")
_SQL_SUFFIXES = (".sql", ".txt")


def _read_sqlite(path: Path) -> dict[str, list[dict]]:
    import sqlite3

    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    try:
        names = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        return {name: [dict(r) for r in con.execute(f'SELECT * FROM "{name}"').fetchall()] for name in names}
    finally:
        con.close()


def _pg_restore_to_sql(dump: Path, out: Path) -> None:
    exe = shutil.which("pg_restore")
    if not exe:
        raise BotImportError(
            "این فایل یک دامپ PostgreSQL است و برای خواندنش ابزار pg_restore لازم است. "
            "ربات را یک‌بار با «vipbot update» به‌روزرسانی کنید، یا روی سرور دستور «vipbot import-bot <file>» را بزنید."
        )
    proc = subprocess.run([exe, "--data-only", "--no-owner", "-f", str(out), str(dump)],
                          capture_output=True, text=True, timeout=600)
    if proc.returncode != 0 or not out.is_file():
        raise BotImportError(f"pg_restore نتوانست دامپ را بخواند: {proc.stderr.strip()[:300]}")


def _is_pg_custom(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(5) == b"PGDMP"
    except OSError:
        return False


def _tables_from_data_file(path: Path, workdir: Path) -> dict[str, list[dict]]:
    suffix = path.suffix.lower()
    if suffix in _SQLITE_SUFFIXES:
        return _read_sqlite(path)
    if suffix == ".dump" or _is_pg_custom(path):
        out = workdir / "_converted.sql"
        _pg_restore_to_sql(path, out)
        return parse_copy_dump(out.read_text(encoding="utf-8", errors="replace"))
    if suffix in _SQL_SUFFIXES:
        return parse_copy_dump(path.read_text(encoding="utf-8", errors="replace"))
    # unknown extension: try SQL text, then sqlite, then pg-custom
    try:
        tables = parse_copy_dump(path.read_text(encoding="utf-8", errors="replace"))
        if tables:
            return tables
    except (OSError, UnicodeError):
        pass
    try:
        return _read_sqlite(path)
    except Exception:
        out = workdir / "_converted.sql"
        _pg_restore_to_sql(path, out)
        return parse_copy_dump(out.read_text(encoding="utf-8", errors="replace"))


def _pick_data_file(root: Path) -> Path | None:
    """Prefer a directly-readable file (.sql / .sqlite) over a custom dump that needs converting."""
    files = [p for p in root.rglob("*") if p.is_file()]
    for suffixes in (_SQLITE_SUFFIXES, _SQL_SUFFIXES, (".dump",)):
        for p in files:
            if p.suffix.lower() in suffixes:
                return p
    for p in files:  # last resort: a custom dump saved without an extension
        if _is_pg_custom(p):
            return p
    return None


def read_backup_file(path: str | Path) -> dict[str, list[dict]]:
    """Read another bot's backup (`.tar.gz` / `.dump` / `.sql` / `.sqlite`) into {table: [row dicts]}.

    Synchronous (subprocess + file IO) — call it from async code with `asyncio.to_thread`."""
    path = Path(path)
    if not path.is_file():
        raise BotImportError(f"فایل پیدا نشد: {path}")
    with tempfile.TemporaryDirectory(prefix="botimport-") as tmp:
        workdir = Path(tmp)
        name = path.name.lower()
        if name.endswith((".tar.gz", ".tgz", ".tar")):
            try:
                with tarfile.open(path, "r:*") as tar:
                    _safe_extract(tar, workdir)
            except (tarfile.TarError, OSError) as exc:
                raise BotImportError(f"آرشیو قابل باز شدن نیست: {exc}") from exc
            data = _pick_data_file(workdir)
            if data is None:
                raise BotImportError("داخل آرشیو هیچ دیتابیسی پیدا نشد (فایل .sql، .sqlite یا دامپ PostgreSQL).")
        else:
            data = path
        return _tables_from_data_file(data, workdir)


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    dest = dest.resolve()
    for member in tar.getmembers():
        target = (dest / member.name).resolve()
        if not str(target).startswith(str(dest)):
            raise BotImportError("آرشیو نامعتبر (مسیر خارج از پوشه).")
    tar.extractall(dest)  # noqa: S202 (paths validated above)


# ---------------------------------------------------------------------------- mapper


async def import_reseller_bot(session: AsyncSession, app: App, tables: dict[str, list[dict]]) -> ImportReport:
    """Map a reseller-selling bot's tables into this bot. Caller commits."""
    report = ImportReport()
    users = tables.get("users", [])
    wallets_by_uid = {r.get("user_id"): r for r in tables.get("wallets", [])}

    # source user id -> telegram id (for owner lookup and referral mapping)
    tg_by_src: dict[str, int] = {}
    for row in users:
        src_id = row.get("id")
        tg = _to_int(row.get("telegram_id"))
        if tg:
            tg_by_src[src_id] = tg

    for row in users:
        tg = _to_int(row.get("telegram_id"))
        if not tg:
            continue
        user = await session.get(User, tg)
        new = user is None
        if new:
            user = User(id=tg)
            session.add(user)
        # fill only what we safely can (don't clobber richer local data)
        if row.get("name") and not getattr(user, "full_name", ""):
            user.full_name = str(row["name"])[:256]
        if row.get("username") and not user.username:
            user.username = str(row["username"]).lstrip("@")[:64]
        if str(row.get("is_blocked")).lower() in ("t", "true", "1"):
            user.is_banned = True
        await session.flush()

        # credit the wallet balance once (guarded by a marked transaction)
        wallet = wallets_by_uid.get(row.get("id"))
        amount = _to_int(wallet.get("balance")) if wallet else 0
        if amount > 0:
            marker = f"import:wallet:{tg}"
            exists = await session.scalar(
                select(WalletTransaction.id).where(
                    WalletTransaction.user_id == tg, WalletTransaction.reason == IMPORT_REASON,
                    WalletTransaction.description == marker)
            )
            if not exists:
                user.balance = (user.balance or 0) + amount
                session.add(WalletTransaction(user_id=tg, amount=amount, balance_after=user.balance,
                                              reason=IMPORT_REASON, description=marker))
                report.balance_credited += amount
        report.users_created += int(new)
        report.users_merged += int(not new)

    # referrals (best effort: only when both sides were imported)
    for row in users:
        tg = tg_by_src.get(row.get("id"))
        ref = tg_by_src.get(row.get("referred_by_id")) if row.get("referred_by_id") else None
        if tg and ref and ref != tg:
            user = await session.get(User, tg)
            if user is not None and user.referred_by is None:
                user.referred_by = ref

    await _import_panels(session, app, tables.get("reseller_panels", []), tg_by_src, report)
    return report


async def _import_panels(session: AsyncSession, app: App, panels: list[dict], tg_by_src: dict[str, int],
                         report: ImportReport) -> None:
    for row in panels:
        owner = tg_by_src.get(row.get("user_id"))
        if not owner:
            report.panels_skipped += 1
            continue
        username = (row.get("admin_username") or "").strip()
        panel_url = (row.get("panel_url") or "").strip() or None
        if not username:
            report.panels_skipped += 1
            continue
        # dedupe: same panel + username already present
        dup = await session.scalar(
            select(ResellerAccount.service_id).where(
                ResellerAccount.username == username,
                ResellerAccount.panel_url == panel_url)
        )
        if dup:
            report.panels_skipped += 1
            continue
        expires_at = _to_dt(row.get("expires_at"))
        src_status = (row.get("status") or "").strip().lower()
        disabled = src_status in ("disabled", "suspended", "expired", "deleted")
        expired = disabled or (expires_at is not None and expires_at < datetime.now(timezone.utc))
        status = ServiceStatus.EXPIRED.value if expired else ServiceStatus.ACTIVE.value

        note_bits = []
        if (gb := _gb(row.get("data_limit_bytes"))):
            note_bits.append(f"حجم: {gb} گیگ")
        if row.get("price_per_gb"):
            note_bits.append(f"قیمت هر گیگ: {_to_int(row['price_per_gb']):,}")
        if row.get("panel_provider"):
            note_bits.append(f"پنل: {row['panel_provider']}")
        if str(row.get("is_test")).lower() in ("t", "true", "1"):
            note_bits.append("تست")

        service = Service(
            user_id=owner, kind=ProductKind.RESELLER.value,
            title=f"پنل {username}"[:128], status=status, price=0, expires_at=expires_at,
        )
        session.add(service)
        await session.flush()
        session.add(ResellerAccount(
            service_id=service.id, panel_id=None, auto=False, panel_url=panel_url, username=username,
            password_enc=app.cipher.encrypt(row["panel_password"]) if row.get("panel_password") else None,
            notes="؛ ".join(note_bits) or None, delivered_at=_to_dt(row.get("created_at")),
        ))
        report.panels_created += 1


async def import_backup_tables(session: AsyncSession, app: App, tables: dict[str, list[dict]]) -> ImportReport:
    """Entry point: detect the source family and import. Raises ValueError for an unknown layout."""
    if looks_like_reseller_bot(tables):
        return await import_reseller_bot(session, app, tables)
    raise ValueError("unrecognised backup: no 'users'+'reseller_panels' tables found")
