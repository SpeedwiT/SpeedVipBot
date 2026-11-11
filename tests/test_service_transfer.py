"""Transfer a reseller panel to another user: the panel moves into their services."""

from __future__ import annotations

import pytest

from app.db.enums import ProductKind, ServiceStatus
from app.db.models import Service, User
from app.services import service_transfer as svc


async def _mk_user(session, uid: int) -> User:
    u = User(id=uid, full_name=f"user{uid}")
    session.add(u)
    await session.flush()
    return u


@pytest.mark.asyncio
async def test_panel_transfer_moves_ownership(app, session) -> None:
    await _mk_user(session, 111)
    await _mk_user(session, 222)
    service = Service(user_id=111, kind=ProductKind.RESELLER.value, title="Panel A", status=ServiceStatus.ACTIVE.value)
    session.add(service)
    await session.commit()

    code = await svc.start(app, service_id=service.id, kind=ProductKind.RESELLER.value, owner=111)
    assert code.startswith("PNL-")
    assert await svc.match(app, code, 222)          # the new user's claim is valid
    assert await svc.match(app, code, 111) is None  # the owner cannot claim their own
    assert await svc.match(app, "PNL-ZZZZZZ", 222) is None  # wrong code

    moved = await svc.finalize(app, session, code=code, new_owner=222)
    assert moved is not None and moved.id == service.id

    await session.refresh(service)
    assert service.user_id == 222  # now owned by the new user -> appears in their services
    assert await svc.match(app, code, 222) is None  # code consumed


@pytest.mark.asyncio
async def test_starting_again_replaces_the_code(app, session) -> None:
    await _mk_user(session, 111)
    service = Service(user_id=111, kind=ProductKind.RESELLER.value, title="Panel B", status=ServiceStatus.ACTIVE.value)
    session.add(service)
    await session.commit()
    first = await svc.start(app, service_id=service.id, kind=ProductKind.RESELLER.value, owner=111)
    second = await svc.start(app, service_id=service.id, kind=ProductKind.RESELLER.value, owner=111)
    assert first != second
    assert await svc.match(app, first, 222) is None   # the old code is gone
    assert await svc.match(app, second, 222)          # only the newest works
