"""CSV exports of the data center (users, invoices, orders, wallet ledger) for Excel.

* UTF-8 with BOM so Excel shows Persian text correctly; amounts are plain numbers; every date column
  is given twice (Jalali, local time zone, and ISO-8601 UTC).
* Rows are read in batches with keyset pagination (bounded memory) and written straight to disk.
* More than `MAX_ROWS_PER_FILE` rows are split into several files.
* Text cells that start with = + - @ are prefixed with ' (CSV formula injection guard).
"""

from __future__ import annotations

import csv
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import DomainOrder, Invoice, Service, User, VpnAccount, VpsServer, WalletTransaction
from app.utils.jalali import jdatetime_str, to_jalali

DATASETS = ("users", "invoices", "orders", "tx")
PERIODS = ("today", "7d", "30d", "all")
BATCH = 2000
MAX_ROWS_PER_FILE = 200_000
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


@dataclass(frozen=True)
class ExportFile:
    path: Path
    rows: int


@dataclass(frozen=True)
class ExportResult:
    dataset: str
    period: str
    files: list[ExportFile]

    @property
    def rows(self) -> int:
        return sum(f.rows for f in self.files)


def period_start(app: App, period: str, now: datetime | None = None) -> datetime | None:
    now = now or datetime.now(timezone.utc)
    if period == "all":
        return None
    if period == "today":
        local = now.astimezone(app.config.tz)
        return local.replace(hour=0, minute=0, second=0, microsecond=0)
    if period == "7d":
        return now - timedelta(days=7)
    if period == "30d":
        return now - timedelta(days=30)
    raise ValueError(f"unknown period {period!r}")


def file_stem(app: App, dataset: str, now: datetime | None = None) -> str:
    """'users-1405-08-01'"""
    today = to_jalali(now or datetime.now(timezone.utc), app.config.tz)
    return f"{dataset}-{today.strftime('%Y-%m-%d')}"


def _cell(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "بله" if value else "خیر"
    if isinstance(value, str):
        value = value.replace("\x00", "")
        return "'" + value if value.startswith(_FORMULA_START) else value
    if isinstance(value, (list, tuple)):
        return _cell(", ".join(str(v) for v in value))
    if isinstance(value, dict):
        return _cell(", ".join(f"{k}: {v}" for k, v in value.items()))
    return value


def _iso(value: datetime | None) -> str:
    if value is None:
        return ""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _dates(app: App, value: datetime | None) -> list[str]:
    return ["" if value is None else jdatetime_str(value, app.config.tz), _iso(value)]


# ---------------------------------------------------------------- datasets


@dataclass(frozen=True)
class _Spec:
    header: list[str]
    query: Callable[[datetime | None], Select[Any]]
    key: Callable[[Any], int]
    row: Callable[[App, Any], list[Any]]
    key_column: Any


def _users_query(since: datetime | None) -> Select[Any]:
    services = select(func.count(Service.id)).where(Service.user_id == User.id).correlate(User).scalar_subquery()
    query = select(User, services.label("services"))
    return query.where(User.created_at >= since) if since else query


def _users_row(app: App, row: Any) -> list[Any]:
    user, services = row
    return [
        user.id, user.username, user.full_name, user.balance, user.referral_earned, user.referred_by,
        services, user.is_banned, user.test_used, *_dates(app, user.created_at), *_dates(app, user.last_seen_at),
    ]


def _invoices_query(since: datetime | None) -> Select[Any]:
    query = select(Invoice)
    return query.where(Invoice.created_at >= since) if since else query


def _invoices_row(app: App, row: Any) -> list[Any]:
    inv: Invoice = row[0]
    return [
        inv.id, inv.code, inv.user_id, inv.kind, inv.method, inv.status, inv.amount, inv.original_amount,
        inv.discount_code_id, inv.product_id, inv.service_id, inv.gateway_ref, inv.description, inv.admin_note,
        inv.reviewed_by, *_dates(app, inv.created_at), *_dates(app, inv.paid_at),
    ]


def _orders_query(since: datetime | None) -> Select[Any]:
    query = (
        select(Service, VpnAccount.username, VpsServer.ip_address, DomainOrder.domain)
        .outerjoin(VpnAccount, VpnAccount.service_id == Service.id)
        .outerjoin(VpsServer, VpsServer.service_id == Service.id)
        .outerjoin(DomainOrder, DomainOrder.service_id == Service.id)
    )
    return query.where(Service.created_at >= since) if since else query


def _orders_row(app: App, row: Any) -> list[Any]:
    service: Service = row[0]
    detail = row[1] or row[2] or row[3] or ""
    return [
        service.id, service.user_id, service.kind, service.title, service.product_id, service.status, service.price,
        detail, service.admin_note, *_dates(app, service.created_at), *_dates(app, service.expires_at),
    ]


def _tx_query(since: datetime | None) -> Select[Any]:
    query = select(WalletTransaction)
    return query.where(WalletTransaction.created_at >= since) if since else query


def _tx_row(app: App, row: Any) -> list[Any]:
    tx: WalletTransaction = row[0]
    return [
        tx.id, tx.user_id, tx.amount, tx.balance_after, tx.reason, tx.invoice_id, tx.description, tx.created_by,
        *_dates(app, tx.created_at),
    ]


SPECS: dict[str, _Spec] = {
    "users": _Spec(
        ["شناسه کاربر", "یوزرنیم", "نام", "موجودی (تومان)", "درآمد زیرمجموعه (تومان)", "معرف", "تعداد سفارش",
         "مسدود", "اکانت تست گرفته", "تاریخ عضویت (شمسی)", "تاریخ عضویت (ISO)", "آخرین فعالیت (شمسی)",
         "آخرین فعالیت (ISO)"],
        _users_query, lambda row: row[0].id, _users_row, User.id,
    ),
    "invoices": _Spec(
        ["شناسه", "کد پیگیری", "شناسه کاربر", "نوع", "روش پرداخت", "وضعیت", "مبلغ (تومان)", "مبلغ قبل از تخفیف",
         "کد تخفیف", "محصول", "سفارش", "شناسه درگاه", "توضیحات", "یادداشت ادمین", "بررسی توسط",
         "تاریخ ثبت (شمسی)", "تاریخ ثبت (ISO)", "تاریخ پرداخت (شمسی)", "تاریخ پرداخت (ISO)"],
        _invoices_query, lambda row: row[0].id, _invoices_row, Invoice.id,
    ),
    "orders": _Spec(
        ["شماره سفارش", "شناسه کاربر", "نوع", "عنوان", "محصول", "وضعیت", "قیمت (تومان)",
         "جزئیات (یوزرنیم/IP/دامنه)", "یادداشت ادمین", "تاریخ ثبت (شمسی)", "تاریخ ثبت (ISO)",
         "تاریخ انقضا (شمسی)", "تاریخ انقضا (ISO)"],
        _orders_query, lambda row: row[0].id, _orders_row, Service.id,
    ),
    "tx": _Spec(
        ["شناسه", "شناسه کاربر", "مبلغ (تومان)", "موجودی بعد (تومان)", "علت", "فاکتور", "توضیحات", "ثبت توسط",
         "تاریخ (شمسی)", "تاریخ (ISO)"],
        _tx_query, lambda row: row[0].id, _tx_row, WalletTransaction.id,
    ),
}


async def _batches(session: AsyncSession, spec: _Spec, since: datetime | None) -> AsyncIterator[list[Any]]:
    last: int | None = None
    while True:
        query = spec.query(since)
        if last is not None:
            query = query.where(spec.key_column > last)
        rows = (await session.execute(query.order_by(spec.key_column).limit(BATCH))).all()
        if not rows:
            return
        yield list(rows)
        last = spec.key(rows[-1])
        session.expunge_all()  # keep memory bounded
        if len(rows) < BATCH:
            return


async def export_csv(
    app: App,
    dataset: str,
    period: str,
    directory: str | Path,
    *,
    now: datetime | None = None,
    max_rows: int = MAX_ROWS_PER_FILE,
) -> ExportResult:
    """Write the dataset to one or more CSV files in `directory`; returns the files (empty list = no rows)."""
    if dataset not in SPECS:
        raise ValueError(f"unknown dataset {dataset!r}")
    spec = SPECS[dataset]
    since = period_start(app, period, now)
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    stem = file_stem(app, dataset, now)
    files: list[ExportFile] = []
    handle = None
    writer: Any = None
    count = 0

    def open_part() -> None:
        nonlocal handle, writer, count
        number = len(files) + 1
        path = folder / (f"{stem}.csv" if number == 1 else f"{stem}-part{number}.csv")
        handle = path.open("w", encoding="utf-8-sig", newline="")
        writer = csv.writer(handle)
        writer.writerow(spec.header)
        files.append(ExportFile(path, 0))
        count = 0

    def close_part() -> None:
        nonlocal handle
        if handle is not None:
            handle.close()
            files[-1] = ExportFile(files[-1].path, count)
            handle = None

    try:
        async with app.session_factory() as session:
            async for batch in _batches(session, spec, since):
                for row in batch:
                    if handle is None or count >= max_rows:
                        close_part()
                        open_part()
                    writer.writerow([_cell(v) for v in spec.row(app, row)])
                    count += 1
    finally:
        close_part()
    return ExportResult(dataset, period, files)


__all__ = ["DATASETS", "PERIODS", "ExportFile", "ExportResult", "export_csv", "file_stem", "period_start"]
