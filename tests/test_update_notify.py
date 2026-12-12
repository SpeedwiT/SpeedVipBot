"""After an update restarts the bot, the requesting admin is reliably notified with a changelog."""

from __future__ import annotations

from datetime import datetime, timezone

from aiogram.methods import SendMessage

from app.handlers.admin import updater as uh
from app.services import updater
from app.services.settings import K
from tests.tg import TEXT_METHODS, msg_text

ADMIN_ID = 1000


def _status(state: str, changes=None) -> updater.AgentStatus:
    return updater.AgentStatus(
        id="req1", action="update", state=state, mode="git", current="abc1234",
        latest="def5678", changes=changes or [], message="ok", at=datetime.now(timezone.utc),
    )


async def test_notify_on_startup_success(app, bot, mock_session, monkeypatch):
    await app.settings.set(K.UPDATE_PENDING, {"id": "req1", "action": "update", "by": ADMIN_ID,
                                              "at": datetime.now(timezone.utc).isoformat()})
    monkeypatch.setattr(updater, "read_status", lambda _app: _status("done", ["abc feature A", "def fix B"]))

    await uh.notify_finished(app, bot, "mybot")

    sent = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and int(r.chat_id) == ADMIN_ID]
    assert sent, "the requesting admin was notified"
    assert "به‌روزرسانی شد" in msg_text(sent[-1])
    assert "feature A" in msg_text(sent[-1])  # the changelog is included
    # the pending flag is cleared so it won't notify again
    assert await app.settings.get(K.UPDATE_PENDING) is None


async def test_notify_on_startup_failure(app, bot, mock_session, monkeypatch):
    await app.settings.set(K.UPDATE_PENDING, {"id": "req1", "action": "update", "by": ADMIN_ID,
                                              "at": datetime.now(timezone.utc).isoformat()})
    monkeypatch.setattr(updater, "read_status", lambda _app: _status("failed"))
    await uh.notify_finished(app, bot, "mybot")
    sent = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and int(r.chat_id) == ADMIN_ID]
    assert sent and "ناموفق" in msg_text(sent[-1])


async def test_no_notify_when_nothing_pending(app, bot, mock_session, monkeypatch):
    await app.settings.set(K.UPDATE_PENDING, None)
    monkeypatch.setattr(updater, "read_status", lambda _app: _status("done"))
    await uh.notify_finished(app, bot, "mybot")
    assert not [r for r in mock_session.requests if isinstance(r, TEXT_METHODS)]
