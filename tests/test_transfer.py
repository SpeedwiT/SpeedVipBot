"""Bot ownership transfer: the new owner becomes admin, the old owner becomes a normal user."""

from __future__ import annotations

import pytest

from app.core.context import App
from app.services import transfer
from app.services.settings import K


@pytest.mark.asyncio
async def test_transfer_promotes_new_owner_and_demotes_old(app: App, session) -> None:
    old = 1000  # the .env super admin (ADMIN_IDS=1000 in the test config)
    new = 2000

    assert await transfer.is_owner(app, old)  # default owner is the lowest super admin
    assert await app.is_admin(old)
    assert not await app.is_admin(new)

    code = await transfer.start(app, old)
    assert await transfer.match(app, code, new)  # the new person's claim is valid
    assert await transfer.match(app, code, old) is None  # cannot transfer to yourself

    await transfer.finalize(app, session, new_owner=new, old_owner=old)

    assert await app.is_admin(new)  # new owner is now admin
    assert not await app.is_admin(old)  # old owner is now a normal user (demoted)
    assert await transfer.owner_id(app) == new
    assert await transfer.is_owner(app, new)
    assert old in {int(x) for x in (await app.settings.get(K.BOT_DEMOTED) or [])}
    assert not (await app.settings.get(K.BOT_TRANSFER) or {})  # pending cleared


@pytest.mark.asyncio
async def test_new_owner_can_transfer_again(app: App, session) -> None:
    await transfer.finalize(app, session, new_owner=2000, old_owner=1000)
    # The new owner (2000) is now the owner and may start another transfer.
    assert await transfer.is_owner(app, 2000)
    code = await transfer.start(app, 2000)
    assert await transfer.match(app, code, 3000)
    await transfer.finalize(app, session, new_owner=3000, old_owner=2000)
    assert await app.is_admin(3000)
    assert not await app.is_admin(2000)
    # The very first .env admin stays demoted throughout.
    assert not await app.is_admin(1000)
