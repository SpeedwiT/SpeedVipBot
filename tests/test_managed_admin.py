"""Admin managed-hosting UI: toggle, list, per-bot controls (agent mocked, no Docker)."""

from __future__ import annotations

import json

import pytest

from app.db.models import ManagedBot
from app.db.models import managed as M
from app.keyboards.common import AdminCB
from app.keyboards.managed import MgCB
from app.services import managed
from app.services.settings import K
from app.texts import managed as t
from tests.tg import TgClient

TOKEN = "7654321098:AAE_exampleTokenForManagedAdminTests01234567890"


@pytest.fixture
def control(app, tmp_path, monkeypatch):
    monkeypatch.setattr(managed, "base_dir", lambda _app: tmp_path / "managed")
    monkeypatch.setattr(managed, "agent_ready", lambda _app: True)
    return tmp_path / "managed"


async def _seed(app, session) -> ManagedBot:
    m = await managed.create(app, session, token=TOKEN, admin_telegram_id=777,
                             bot_id=7654321098, bot_username="cust_bot")
    m.status = M.STATUS_RUNNING
    await session.commit()
    return m


async def test_toggle_and_list(app, session, admin: TgClient, control):
    m = await _seed(app, session)
    await admin.click_data(AdminCB(section="managed"))
    assert any("میزبانی ربات‌ها" in x for x in admin.texts())
    # enable selling hosting
    await admin.click_data(MgCB(action="toggle"))
    assert bool(await app.settings.get(K.MANAGED_HOSTING_ENABLED)) is True
    # the seeded bot is listed (as a button)
    assert any("cust_bot" in lbl for lbl in admin.screen().labels())
    # open it
    await admin.click_data(MgCB(action="bot", id=m.id))
    assert any("cust_bot" in x and "777" in x for x in admin.texts())


async def test_controls_queue_jobs(app, session, admin: TgClient, control):
    m = await _seed(app, session)
    await admin.click_data(MgCB(action="stop", id=m.id))
    await admin.click_data(MgCB(action="restart", id=m.id))
    jobs = [json.loads(p.read_text()) for p in (control / "jobs").glob("*.json")]
    actions = {j["action"] for j in jobs}
    assert {"stop", "restart"} <= actions
    assert all(j["slug"] == m.slug for j in jobs)
    # desired state persisted
    from sqlalchemy import select
    row = (await session.execute(select(ManagedBot).where(ManagedBot.id == m.id))).scalar_one()
    await session.refresh(row)
    assert row.restarts >= 1


async def test_remove_flow(app, session, admin: TgClient, control):
    m = await _seed(app, session)
    await admin.click_data(MgCB(action="remove", id=m.id))
    assert any("حذف کامل" in x for x in admin.texts())
    await admin.click_data(MgCB(action="remove_yes", id=m.id))
    from sqlalchemy import select
    row = (await session.execute(select(ManagedBot).where(ManagedBot.id == m.id))).scalar_one()
    await session.refresh(row)
    assert row.status in (M.STATUS_REMOVING, M.STATUS_REMOVED)
    assert any(json.loads(p.read_text())["action"] == "remove" for p in (control / "jobs").glob("*.json"))


async def test_add_bot_flow(app, session, admin: TgClient, control, monkeypatch):
    async def fake_validate(_app, _tok):
        return 7654321098, "new_cust"

    monkeypatch.setattr(managed, "validate_token", fake_validate)
    await admin.click_data(AdminCB(section="managed"))
    await admin.click_data(MgCB(action="new"))
    await admin.send(TOKEN)
    await admin.send("888")
    from sqlalchemy import select
    rows = (await session.execute(select(ManagedBot))).scalars().all()
    created = [m for m in rows if m.admin_telegram_id == 888 and m.bot_username == "new_cust"]
    assert created, rows
    assert managed.decrypt_token(app, created[0]) == TOKEN
    assert list((control / "jobs").glob("*.json")), "provision job queued"


async def test_capacity_input(app, session, admin: TgClient, control):
    await admin.click_data(AdminCB(section="managed"))
    await admin.click_data(MgCB(action="capacity"))
    await admin.send("25")
    assert int(await app.settings.get(K.MANAGED_CAPACITY)) == 25
