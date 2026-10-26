"""Bot licenses: codes bound to one Telegram ID that unlock the bot's services until they expire.

* The gate is OFF by default (`K.LICENSE_ENABLED`); admins are never gated.
* A code (`SVB-XXXX-XXXX-XXXX`) is created by an admin (unused, with a number of days) or when a user buys
  a plan with the wallet (bound and active at once).
* Activation binds the code to that user's Telegram ID for good; nobody else can use it afterwards.
* A user's licensed period is continuous: activating or buying while a license is still running adds the
  days after its end (`expires = max(now, current end) + days`).
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, PaymentMethod
from app.db.models import License, LicensePlan
from app.services.settings import K
from app.services.wallet import change_balance, create_invoice, lock_user

CODE_PREFIX = "SVB"
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I look-alikes
MAX_DAYS = 3650
MAX_BATCH = 100
MAX_DEADLINE_DAYS = 365


class LicenseError(Exception):
    """reason: not_found | revoked | used_by_other | already_yours | deadline | plan_unavailable"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class LicenseState:
    active: bool
    expires_at: datetime | None  # end of the user's licensed period (latest active license)
    license: License | None


def now() -> datetime:
    return datetime.now(timezone.utc)


def new_code() -> str:
    groups = ["".join(secrets.choice(CODE_ALPHABET) for _ in range(4)) for _ in range(3)]
    return "-".join([CODE_PREFIX, *groups])


def normalize_code(text: str | None) -> str:
    """'svb xxxx-xxxx xxxx' / 'SVBXXXXXXXXXXXX' -> 'SVB-XXXX-XXXX-XXXX' (best effort; validated by lookup)."""
    raw = "".join(ch for ch in (text or "").upper() if ch.isalnum())
    if raw.startswith(CODE_PREFIX) and len(raw) == len(CODE_PREFIX) + 12:
        body = raw[len(CODE_PREFIX):]
        return f"{CODE_PREFIX}-{body[0:4]}-{body[4:8]}-{body[8:12]}"
    return (text or "").strip().upper()[:32]


async def enabled(app: App) -> bool:
    return bool(await app.settings.get(K.LICENSE_ENABLED))


async def state_of(session: AsyncSession, user_id: int, *, at: datetime | None = None) -> LicenseState:
    moment = at or now()
    latest = (
        await session.execute(
            select(License)
            .where(License.user_id == user_id, License.revoked.is_(False), License.expires_at.is_not(None))
            .order_by(License.expires_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest is None or latest.expires_at is None or latest.expires_at <= moment:
        return LicenseState(False, latest.expires_at if latest else None, latest)
    return LicenseState(True, latest.expires_at, latest)


async def has_access(app: App, session: AsyncSession, user_id: int) -> bool:
    if not await enabled(app):
        return True
    return (await state_of(session, user_id)).active


async def _period_end(session: AsyncSession, user_id: int) -> datetime:
    current = await state_of(session, user_id)
    return current.expires_at if current.active and current.expires_at else now()


async def _unique_code(session: AsyncSession) -> str:
    for _ in range(20):
        code = new_code()
        exists = await session.scalar(select(func.count()).select_from(License).where(License.code == code))
        if not exists:
            return code
    raise RuntimeError("could not generate a unique license code")


async def generate(
    session: AsyncSession, *, days: int, count: int, admin_id: int | None, note: str | None = None,
    deadline_days: int | None = None,
) -> list[License]:
    """Unused codes for admins to hand out; with `deadline_days` a code must be activated within that time."""
    if not 1 <= days <= MAX_DAYS or not 1 <= count <= MAX_BATCH:
        raise ValueError("days/count out of range")
    if deadline_days is not None and not 1 <= deadline_days <= MAX_DEADLINE_DAYS:
        raise ValueError("deadline out of range")
    deadline = now() + timedelta(days=deadline_days) if deadline_days else None
    created: list[License] = []
    for _ in range(count):
        item = License(
            code=await _unique_code(session), days=days, created_by=admin_id, note=note, source="admin",
            activate_before=deadline,
        )
        session.add(item)
        created.append(item)
    await session.flush()
    return created


async def activate(session: AsyncSession, user_id: int, code: str) -> License:
    """Bind an admin code to the user and start (or extend) their licensed period."""
    item = (
        await session.execute(select(License).where(License.code == normalize_code(code)).with_for_update())
    ).scalar_one_or_none()
    if item is None:
        raise LicenseError("not_found")
    if item.revoked:
        raise LicenseError("revoked")
    if item.user_id is not None:
        raise LicenseError("already_yours" if item.user_id == user_id else "used_by_other")
    if item.activate_before is not None and item.activate_before <= now():
        raise LicenseError("deadline")
    await lock_user(session, user_id)  # serialises two activations of the same user
    start = await _period_end(session, user_id)
    item.user_id = user_id
    item.activated_at = now()
    item.expires_at = start + timedelta(days=item.days)
    item.reminded = False
    await session.flush()
    return item


async def buy(session: AsyncSession, app: App, user_id: int, plan_id: int) -> License:
    """Charge the wallet for a plan and create a license bound to the user (raises InsufficientBalance)."""
    plan = await session.get(LicensePlan, plan_id)
    if plan is None or not plan.is_active:
        raise LicenseError("plan_unavailable")
    async with session.begin_nested():  # nothing is left behind when the balance is short
        invoice = await create_invoice(
            session,
            user_id=user_id,
            kind=InvoiceKind.LICENSE,
            method=PaymentMethod.WALLET,
            amount=plan.price,
            status=InvoiceStatus.PAID,
            description=f"لایسنس ربات: {plan.title}",
        )
        if plan.price > 0:
            await change_balance(
                session, user_id, -plan.price, reason=InvoiceKind.LICENSE.value,
                description=invoice.description, invoice_id=invoice.id,
            )
        start = await _period_end(session, user_id)
        item = License(
            code=await _unique_code(session), days=plan.days, user_id=user_id, activated_at=now(),
            expires_at=start + timedelta(days=plan.days), source="purchase", plan_id=plan.id,
            invoice_id=invoice.id,
        )
        session.add(item)
        await session.flush()
    return item


async def extend(session: AsyncSession, license_id: int, days: int) -> License | None:
    item = (await session.execute(select(License).where(License.id == license_id).with_for_update())).scalar_one_or_none()
    if item is None:
        return None
    if item.user_id is None:
        item.days = max(1, item.days + days)
    else:
        base = item.expires_at if item.expires_at and item.expires_at > now() else now()
        item.expires_at = base + timedelta(days=days)
        item.reminded = False
    await session.flush()
    return item


async def set_revoked(session: AsyncSession, license_id: int, revoked: bool) -> License | None:
    item = (await session.execute(select(License).where(License.id == license_id).with_for_update())).scalar_one_or_none()
    if item is not None:
        item.revoked = revoked
        await session.flush()
    return item


async def counts(session: AsyncSession) -> dict[str, int]:
    moment = now()
    rows = (
        await session.execute(select(License.user_id, License.expires_at, License.revoked, License.activate_before))
    ).all()
    result = {"total": len(rows), "unused": 0, "lapsed": 0, "active": 0, "expired": 0, "revoked": 0}
    for user_id, expires_at, revoked, deadline in rows:
        if revoked:
            result["revoked"] += 1
        elif user_id is None:
            result["lapsed" if deadline is not None and deadline <= moment else "unused"] += 1
        elif expires_at and expires_at > moment:
            result["active"] += 1
        else:
            result["expired"] += 1
    return result


def status_of(item: License, *, at: datetime | None = None) -> str:
    """unused | lapsed (activation deadline passed) | active | expired | revoked"""
    if item.revoked:
        return "revoked"
    if item.user_id is None:
        if item.activate_before is not None and item.activate_before <= (at or now()):
            return "lapsed"
        return "unused"
    if item.expires_at and item.expires_at > (at or now()):
        return "active"
    return "expired"


async def due_reminders(session: AsyncSession, days_before: int = 3) -> list[License]:
    """Active licenses ending within `days_before` days that were not reminded yet (latest per user)."""
    moment = now()
    rows = (
        await session.execute(
            select(License).where(
                License.user_id.is_not(None),
                License.revoked.is_(False),
                License.reminded.is_(False),
                License.expires_at > moment,
                License.expires_at <= moment + timedelta(days=days_before),
            )
        )
    ).scalars().all()
    due: list[License] = []
    for item in rows:
        current = await state_of(session, item.user_id or 0)
        if current.license is not None and current.license.id == item.id:  # a later license already follows
            due.append(item)
    return due


__all__ = [
    "License",
    "LicenseError",
    "LicensePlan",
    "LicenseState",
    "activate",
    "buy",
    "counts",
    "due_reminders",
    "enabled",
    "extend",
    "generate",
    "has_access",
    "new_code",
    "normalize_code",
    "set_revoked",
    "state_of",
    "status_of",
]
