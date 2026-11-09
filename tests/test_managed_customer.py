"""Customer self-serve: ask the seller to host this bot-license's bot on the seller's server."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.db.enums import ServiceStatus
from app.db.models import IssuedBotLicense, ManagedBot, Service
from app.keyboards.common import ServiceCB
from app.services import managed
from app.services.settings import K
from tests.tg import TgClient

KIND = "botlicense"
TOKEN = "7654321098:AAE_exampleTokenForCustomerHostingTests0123456789"


@pytest.fixture
def control(app, tmp_path, monkeypatch):
    monkeypatch.setattr(managed, "base_dir", lambda _app: tmp_path / "managed")
    monkeypatch.setattr(managed, "agent_ready", lambda _app: True)

    async def fake_validate(_app, _tok):
        return 7654321098, "cust_bot"

    monkeypatch.setattr(managed, "validate_token", fake_validate)
    return tmp_path / "managed"


async def _seed_service(session, user_id: int) -> Service:
    svc = Service(user_id=user_id, kind=KIND, title="لایسنس ربات", price=0,
                  status=ServiceStatus.ACTIVE.value)
    session.add(svc)
    await session.flush()
    session.add(IssuedBotLicense(
        nonce=12345, bot_id=0, days=30, activate_before=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
        code="BL-TESTCODE", buyer_id=user_id, service_id=svc.id,
        bound_bot_id=7654321098, bound_username="cust_bot",
    ))
    await session.commit()
    return svc


async def test_customer_hosts_bot(app, session, tg: TgClient, control):
    await app.settings.set(K.MANAGED_HOSTING_ENABLED, True)
    # a user must exist; /start creates them
    await tg.send("/start")
    uid = tg.user_id
    svc = await _seed_service(session, uid)

    # open the bot-license service → the hosting button appears, tap it
    await tg.click_data(ServiceCB(kind=KIND, id=svc.id, action="host"))
    # send the bot token
    await tg.send(TOKEN)

    rows = (await session.execute(select(ManagedBot).where(ManagedBot.service_id == svc.id))).scalars().all()
    assert len(rows) == 1
    m = rows[0]
    assert m.owner_id == uid and m.admin_telegram_id == uid
    assert m.license_code == "BL-TESTCODE"
    assert managed.decrypt_token(app, m) == TOKEN
    assert list((control / "jobs").glob("*.json")), "provision job queued"


async def test_hosting_hidden_when_disabled(app, session, tg: TgClient, control):
    await app.settings.set(K.MANAGED_HOSTING_ENABLED, False)
    await tg.send("/start")
    svc = await _seed_service(session, tg.user_id)
    await tg.click_data(ServiceCB(kind=KIND, id=svc.id, action="host"))
    # disabled → no managed bot created
    rows = (await session.execute(select(ManagedBot).where(ManagedBot.service_id == svc.id))).scalars().all()
    assert rows == []
