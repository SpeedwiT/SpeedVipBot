"""In-bot updater: requests to `SpeediT agent`, the admin screen and the result message after an update."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.handlers.admin import updater as handler
from app.handlers.admin.updater import UpCB
from app.jobs.updater import update_watch
from app.keyboards.common import AdminCB
from app.services import updater
from app.services.settings import K
from app.texts import updater as t


@pytest.fixture
def dirs(app, tmp_path):
    control, source = tmp_path / "control", tmp_path / "source"
    control.mkdir()
    source.mkdir()
    app.config = app.config.model_copy(update={"control_dir": str(control), "source_dir": str(source)})
    return control, source


def write_status(control, **fields):
    data = {"id": "x", "action": "check", "state": "done", "mode": "git", "current": "aaa1111", "latest": "aaa1111",
            "changes": "", "message": "", "at": "2026-10-26T10:00:00Z", **fields}
    (control / "status.json").write_text(json.dumps(data))


async def test_request_and_status(app, dirs):
    control, source = dirs
    (source / ".install-mode").write_text("package\n")
    (source / "BUILD").write_text("b0c0d0e0f0a0\n")
    assert updater.install_mode(app) == "package" and updater.current_build(app) == "b0c0d0e0f0a0"
    request_id = await updater.send_request(app, "check", 1000)
    data = json.loads((control / "request.json").read_text())
    assert data == {**data, "id": request_id, "action": "check", "by": 1000}
    assert updater.request_pending(app)
    write_status(control, id=request_id, latest="ffff999", changes="ffff999 New feature\nabc Fix")
    status = updater.read_status(app)
    assert status.update_available and status.changes == ["ffff999 New feature", "abc Fix"]
    with pytest.raises(ValueError):
        await updater.send_request(app, "rm -rf", 1000)


async def test_admin_screen_check_and_install(admin, app, dirs, monkeypatch):
    control, _ = dirs
    (control / "agent.json").write_text("{}")
    monkeypatch.setattr(handler, "POLL", 0.05)

    async def fake_agent():
        for _ in range(100):
            await asyncio.sleep(0.02)
            if (control / "request.json").exists():
                request = json.loads((control / "request.json").read_text())
                (control / "request.json").unlink()
                write_status(control, id=request["id"], latest="bbbb222", changes="bbbb222 Better rates")
                return

    await admin.send("/start")
    await admin.click_data(AdminCB(section="updater"))
    assert t.AGENT_OK in admin.screen().text
    agent = asyncio.create_task(fake_agent())
    await admin.click(t.BTN_UP_CHECK)
    await agent
    text = admin.screen().text
    assert "آپدیت جدید موجود است" in text and "Better rates" in text
    await admin.click(t.BTN_UP_INSTALL)
    await admin.click(t.BTN_UP_CONFIRM)
    assert t.STARTED.split("\n")[0] in admin.screen().text
    request = json.loads((control / "request.json").read_text())
    assert request["action"] == "update"
    assert (await updater.pending(app))["id"] == request["id"]


async def test_watch_job_reports_the_update(app, bot, dirs, mock_session):
    control, _ = dirs
    request_id = await updater.send_request(app, "update", 1000)
    assert await update_watch({"app": app, "bot": bot}) is False  # still running
    write_status(control, id=request_id, action="update", state="done", current="cccc333")
    assert await update_watch({"app": app, "bot": bot}) is True
    assert "با موفقیت آپدیت شد" in mock_session.requests[-1].text
    assert await updater.pending(app) is None


async def test_watch_job_times_out(app, bot, dirs, mock_session):
    await app.settings.set(K.UPDATE_PENDING, {
        "id": "old", "action": "update", "by": 1000,
        "at": (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(),
    })
    assert await update_watch({"app": app, "bot": bot}) is True
    from tests.tg import msg_text
    assert "جوابی نیامد" in msg_text(mock_session.requests[-1])


async def test_only_super_admins_and_creators(admin, app, dirs, session):
    from app.db.models import Admin

    session.add(Admin(user_id=4321))
    await session.commit()
    app.invalidate_admins()
    panel_admin = admin.as_user(4321)
    await panel_admin.click_data(UpCB(action="home"))
    assert t.NOT_ALLOWED in panel_admin.alerts()


async def test_auto_check_notifies_admins_once_per_build(app, bot, dirs, mock_session):
    from aiogram.methods import SendMessage

    from app.jobs.updater import auto_check

    control, _ = dirs
    app.config = app.config.model_copy(update={"license_signing_key": None})  # a customer bot (not the seller)
    (control / "agent.json").write_text("{}")  # the host agent is installed
    import app.services.botlicense as bl
    bl._vendor_keys.clear()
    assert await auto_check({"app": app}) is True
    request = json.loads((control / "request.json").read_text())
    assert request["action"] == "check"

    # the agent answers that a new build is available -> the watcher notifies the admins
    write_status(control, id=request["id"], current="aaa1111", latest="bbb2222")
    assert await update_watch({"app": app, "bot": bot}) is True
    from tests.tg import TEXT_METHODS, msg_text
    notes = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and "نسخه‌ی جدید" in msg_text(r)]
    assert len(notes) == 1 and "bbb2222" in msg_text(notes[0])

    # the same build is not announced twice
    await updater.send_request(app, "check", 0)
    write_status(control, id=(await updater.pending(app))["id"], current="aaa1111", latest="bbb2222")
    await update_watch({"app": app, "bot": bot})
    notes = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and "نسخه‌ی جدید" in msg_text(r)]
    assert len(notes) == 1

    # a throttle stops a second check too soon
    assert await auto_check({"app": app}) is False


async def test_auto_install_updates_when_enabled(app, bot, dirs, mock_session):
    from aiogram.methods import SendMessage

    from app.jobs.updater import update_watch
    from app.services.settings import K

    control, _ = dirs
    app.config = app.config.model_copy(update={"license_signing_key": None})  # a customer bot
    import app.services.botlicense as bl
    bl._vendor_keys.clear()
    (control / "agent.json").write_text("{}")
    await app.settings.set(K.UPDATE_AUTO_INSTALL, True)

    # an automatic check finds a new build -> the bot installs it by itself (writes an update request)
    await updater.send_request(app, "check", 0)
    write_status(control, id=(await updater.pending(app))["id"], current="aaa1111", latest="ccc3333")
    (control / "request.json").unlink()  # the agent consumed the check request
    assert await update_watch({"app": app, "bot": bot}) is True
    request = json.loads((control / "request.json").read_text())
    assert request["action"] == "update"
    from tests.tg import TEXT_METHODS, msg_text
    started = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and "آپدیت خودکار شروع شد" in msg_text(r)]
    assert started and "ccc3333" in msg_text(started[0])

    # and the finished auto-update is reported to the admins (by=0 -> all admins)
    write_status(control, id=request["id"], action="update", state="done", current="ccc3333")
    assert await update_watch({"app": app, "bot": bot}) is True
    done = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and r.chat_id == 1000
            and ("به‌روزرسانی" in msg_text(r) or "نصب شد" in msg_text(r) or "آپدیت" in msg_text(r))]
    assert done


async def test_update_notification_shows_release_notes_and_a_direct_button(app, bot, dirs, mock_session):
    """The creator's release notes reach the customer in the notification, with a one-tap update button."""
    from aiogram.methods import SendMessage

    from app.handlers.admin.updater import UpCB
    from app.jobs.updater import update_watch
    from app.texts import updater as t

    control, _ = dirs
    app.config = app.config.model_copy(update={"license_signing_key": None})  # a customer bot
    import app.services.botlicense as bl
    bl._vendor_keys.clear()
    (control / "agent.json").write_text("{}")

    await updater.send_request(app, "check", 0)
    write_status(control, id=(await updater.pending(app))["id"], current="aaa1111", latest="bbb2222",
                 changes="قابلیت ارسال پیام به کانال\nرفع باگ وایرگارد")
    assert await update_watch({"app": app, "bot": bot}) is True

    from tests.tg import TEXT_METHODS, msg_text
    msg = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and "نسخه‌ی جدید" in msg_text(r)][-1]
    assert "قابلیت ارسال پیام به کانال" in msg_text(msg) and "رفع باگ وایرگارد" in msg_text(msg)
    actions = {UpCB.unpack(b.callback_data).action for row in msg.reply_markup.inline_keyboard for b in row
               if b.callback_data and b.callback_data.startswith("up:")}
    assert "install" in actions   # the direct update button (self-hosted bot)


async def test_managed_tenant_update_notification_uses_the_provider_button(app, bot, dirs, mock_session):
    from aiogram.methods import SendMessage

    from app.handlers.admin.updater import UpCB
    from app.jobs.updater import update_watch
    from app.texts import updater as t

    control, _ = dirs
    app.config = app.config.model_copy(update={"license_signing_key": None, "managed": True})
    import app.services.botlicense as bl
    bl._vendor_keys.clear()
    (control / "agent.json").write_text("{}")

    await updater.send_request(app, "check", 0)
    write_status(control, id=(await updater.pending(app))["id"], current="aaa1111", latest="bbb2222")
    assert await update_watch({"app": app, "bot": bot}) is True

    from tests.tg import TEXT_METHODS, msg_text
    msg = [r for r in mock_session.requests if isinstance(r, TEXT_METHODS) and "نسخه‌ی جدید" in msg_text(r)][-1]
    actions = {UpCB.unpack(b.callback_data).action for row in msg.reply_markup.inline_keyboard for b in row
               if b.callback_data and b.callback_data.startswith("up:")}
    assert "provider" in actions   # a hosted tenant updates through its provider


async def test_stale_and_timed_out_request_does_not_lock_updater(admin, app, dirs, monkeypatch):
    control, source = dirs
    (control / "agent.json").write_text("{}")

    # 1. Stale request.json older than 60s for `check` clears itself automatically
    stale_at = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
    (control / "request.json").write_text(json.dumps({"id": "stale1", "action": "check", "at": stale_at}))
    assert updater.request_pending(app) is False
    assert not (control / "request.json").exists()

    # 2. Request whose status is already finished clears itself automatically
    req_id = await updater.send_request(app, "check", 1000)
    write_status(control, id=req_id, action="check", state="done", current="abc1234", latest="abc1234")
    assert updater.request_pending(app) is False
    assert not (control / "request.json").exists()

    # 3. `check` timeout cleans up request.json so clicking again never shows BUSY
    monkeypatch.setattr(handler, "CHECK_WAIT", 0.05)
    monkeypatch.setattr(handler, "POLL", 0.02)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="updater"))
    await admin.click(t.BTN_UP_CHECK)
    assert t.NO_ANSWER in admin.screen().text
    assert not (control / "request.json").exists()
    # Second click works without BUSY alert
    await admin.click(t.BTN_UP_CHECK)
    assert t.BUSY not in admin.alerts()

    # 4. current_build falls back to status.json current build when package mode lacks BUILD and .git
    (source / ".install-mode").write_text("package\n")
    write_status(control, id="build1", action="check", state="done", current="f0e1d2c3b4a5")
    assert updater.current_build(app) == "f0e1d2c3b4a5"
