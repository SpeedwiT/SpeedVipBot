"""Transfer a purchased service (e.g. a reseller panel) to another user.

The owner generates a one-time code (PNL-XXXXXX). The new person sends it and confirms; the service's
owner (Service.user_id) is reassigned to them, so it moves into their "my services" with its panel
credentials, expiry and renewals intact. The old owner no longer sees it. Ownership changes only after
the new person claims the code, so a wrong id can never lose a panel.
"""

from __future__ import annotations

import secrets
import time

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import Service
from app.services.settings import K

PREFIX = "PNL-"
CODE_LEN = 6
TTL = 1800  # 30 minutes
_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"


def make_code() -> str:
    return PREFIX + "".join(secrets.choice(_ALPHABET) for _ in range(CODE_LEN))


def normalize_code(text: str | None) -> str | None:
    value = (text or "").strip().upper()
    if value.startswith(PREFIX) and len(value) == len(PREFIX) + CODE_LEN:
        return value
    return None


async def _all(app: App) -> dict:
    data = await app.settings.get(K.SERVICE_TRANSFERS)
    return dict(data) if isinstance(data, dict) else {}


def _fresh(data: dict) -> dict:
    now = int(time.time())
    return {c: v for c, v in data.items() if isinstance(v, dict) and now - int(v.get("at") or 0) <= TTL}


async def start(app: App, *, service_id: int, kind: str, owner: int) -> str:
    """Create a pending transfer for a service and return the code (one live code per service)."""
    data = _fresh(await _all(app))
    data = {c: v for c, v in data.items() if int(v.get("service_id") or 0) != int(service_id)}
    code = make_code()
    data[code] = {"service_id": int(service_id), "kind": kind, "from": int(owner), "at": int(time.time())}
    await app.settings.set(K.SERVICE_TRANSFERS, data)
    return code


async def cancel_service(app: App, service_id: int) -> None:
    data = {c: v for c, v in (await _all(app)).items() if int(v.get("service_id") or 0) != int(service_id)}
    await app.settings.set(K.SERVICE_TRANSFERS, data)


async def match(app: App, text: str | None, claimer_id: int) -> dict | None:
    """The pending transfer (with its code) if `text` is a live code not sent by its initiator."""
    code = normalize_code(text)
    if not code:
        return None
    data = _fresh(await _all(app))
    entry = data.get(code)
    if not entry or int(entry.get("from") or 0) == int(claimer_id):
        return None
    return {"code": code, **entry}


async def finalize(app: App, session: AsyncSession, *, code: str, new_owner: int) -> Service | None:
    """Reassign the service to new_owner and drop the pending code. Returns the service, or None if it
    vanished / the code expired."""
    data = _fresh(await _all(app))
    entry = data.pop(code, None)
    await app.settings.set(K.SERVICE_TRANSFERS, data)
    if not entry:
        return None
    service = await session.get(Service, int(entry.get("service_id") or 0))
    if service is None:
        return None
    service.user_id = int(new_owner)
    await session.commit()
    return service
