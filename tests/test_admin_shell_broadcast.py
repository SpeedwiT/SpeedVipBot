"""Feature F: broadcast FSM, the broadcast worker job (limits, blocked users, RetryAfter, stop) and the
daily admin report."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.methods import CopyMessage, DeleteMessage, SendMessage
from sqlalchemy import select

from app.db.enums import BroadcastStatus, InvoiceKind, InvoiceStatus, PaymentMethod, ProductKind, ServiceStatus
from app.db.models import Broadcast
from app.jobs import broadcast as job
from app.keyboards.admin import BroadcastCB
from app.services import wallet
from app.texts import admin as t
from app.texts import common
from tests.factories import make_service, make_user
from tests.tg import TEXT_METHODS, msg_text


@pytest.fixture(autouse=True)
def fast_job(monkeypatch):
    """No real sleeping in tests; record requested sleeps."""
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(job, "_sleep", fake_sleep)
    return sleeps


async def _users(session, *ids: int, banned: tuple[int, ...] = ()) -> None:
    for uid in ids:
        await make_user(session, uid, is_banned=uid in banned)


async def _start_broadcast(admin, text: str = "📣 تخفیف ویژه!") -> None:
    await admin.send("/admin")
    await admin.click(t.BTN_BROADCAST)
    await admin.click(t.BTN_BROADCAST_NEW)
    await admin.send(text)


async def test_broadcast_fsm_and_job(admin, session, queue, app, bot, mock_session, fast_job):
    await _users(session, 2001, 2002, 2003, 2004, banned=(2004,))
    await _start_broadcast(admin)
    screen = admin.screen()
    assert "پیش‌نمایش پیام همگانی" in screen.text
    assert "تعداد گیرندگان: <b>4</b>" in screen.text  # 3 users + the admin (banned excluded)
    preview = admin.sent(CopyMessage, chat_id=1000)
    assert len(preview) == 1  # the message is copied back to the admin as a preview
    await admin.click(t.BTN_SEND)
    row = (await session.execute(select(Broadcast))).scalar_one()
    assert row.status == BroadcastStatus.QUEUED.value and row.total == 4 and row.admin_id == 1000
    assert queue.jobs == [("broadcast_job", (row.id,), {})]
    assert "ارسال همگانی #" in admin.screen().text
    assert t.BTN_STOP in admin.screen().labels() and t.BTN_REFRESH in admin.screen().labels()
    preview_id = mock_session.chat_messages(1000)  # the preview copy was removed after confirming
    assert any(isinstance(r, DeleteMessage) for r in mock_session.requests)
    copies_before = sum(isinstance(r, CopyMessage) for r in mock_session.requests)

    # double click on "send" creates nothing more
    await admin.click_data(BroadcastCB(action="send"))
    assert t.FORM_EXPIRED in admin.alerts()

    # run the job: the first user (lowest id) blocked the bot
    mock_session.fail_with[CopyMessage] = TelegramForbiddenError(method=None, message="Forbidden: bot was blocked by the user")
    result = await job.broadcast_job({"app": app, "bot": bot}, row.id)
    assert result == {"sent": 3, "failed": 1, "total": 4}
    copies = [r for r in mock_session.requests if isinstance(r, CopyMessage)][copies_before:]
    assert sorted(int(r.chat_id) for r in copies) == [1000, 2001, 2002, 2003]  # banned 2004 skipped
    assert all(int(r.from_chat_id) == 1000 and r.message_id == row.message_id for r in copies)
    assert preview_id is not None
    assert job.SEND_INTERVAL in fast_job
    await session.refresh(row)
    assert row.status == BroadcastStatus.DONE.value and row.sent == 3 and row.failed == 1 and row.finished_at
    report = [msg_text(r) for r in admin.sent(TEXT_METHODS, chat_id=1000) if "گزارش ارسال همگانی" in msg_text(r)]
    assert report and "<b>3</b>" in report[-1]

    # running it twice does nothing
    assert await job.broadcast_job({"app": app, "bot": bot}, row.id) is None

    await admin.click(t.BTN_REFRESH)
    assert t.BROADCAST_STATUS["done"] in admin.screen().text
    assert t.BTN_STOP not in admin.screen().labels()


async def test_broadcast_retry_after_is_honoured(app, bot, session, mock_session, fast_job):
    await _users(session, 2001, 2002)
    row = Broadcast(admin_id=2001, from_chat_id=2001, message_id=5, status=BroadcastStatus.QUEUED.value, total=2)
    session.add(row)
    await session.commit()
    mock_session.fail_with[CopyMessage] = TelegramRetryAfter(method=None, message="Too Many Requests", retry_after=7)
    result = await job.run_broadcast(app, bot, row.id)
    assert result["sent"] == 2 and result["failed"] == 0
    assert 7 + job.RETRY_MARGIN in fast_job
    copies = [r for r in mock_session.requests if isinstance(r, CopyMessage)]
    assert [int(c.chat_id) for c in copies] == [2001, 2001, 2002]  # retried the same user


async def test_broadcast_source_deleted_aborts(app, bot, session, mock_session):
    await _users(session, 2001, 2002, 2003)
    row = Broadcast(admin_id=2001, from_chat_id=2001, message_id=5, status=BroadcastStatus.QUEUED.value, total=3)
    session.add(row)
    await session.commit()
    mock_session.fail_with[CopyMessage] = TelegramBadRequest(method=None, message="Bad Request: message to copy not found")
    await job.run_broadcast(app, bot, row.id)
    await session.refresh(row)
    assert row.status == BroadcastStatus.CANCELLED.value
    assert sum(isinstance(r, CopyMessage) for r in mock_session.requests) == 1
    assert any("پیام اصلی پیدا نشد" in msg_text(r) for r in mock_session.requests if isinstance(r, TEXT_METHODS))


async def test_broadcast_stop(admin, session, app, bot, mock_session, monkeypatch):
    await _users(session, *range(3000, 3012))
    await _start_broadcast(admin)
    await admin.click(t.BTN_SEND)
    row = (await session.execute(select(Broadcast))).scalar_one()

    # another broadcast cannot start while this one is queued
    await admin.click_data(BroadcastCB(action="new"))
    assert t.BROADCAST_BUSY in admin.alerts()

    await admin.click(t.BTN_STOP)
    assert "توقف ارسال همگانی" in admin.screen().text
    await admin.click(t.BTN_STOP_CONFIRM)
    assert t.BROADCAST_STOPPED in admin.alerts()
    await session.refresh(row)
    assert row.status == BroadcastStatus.CANCELLED.value
    assert await job.run_broadcast(app, bot, row.id) is None  # a stopped broadcast is never sent
    assert not [r for r in mock_session.requests if isinstance(r, CopyMessage) and int(r.chat_id) == 3000]


async def test_broadcast_stop_while_running(app, bot, session, mock_session, monkeypatch):
    await _users(session, *range(3000, 3010))
    row = Broadcast(admin_id=3000, from_chat_id=3000, message_id=5, status=BroadcastStatus.QUEUED.value, total=10)
    session.add(row)
    await session.commit()
    monkeypatch.setattr(job, "PERSIST_EVERY", 3)
    original = job._persist

    async def persist_and_stop(app_, broadcast_id, sent, failed, last_id):
        async with app_.session_factory() as s:
            b = await s.get(Broadcast, broadcast_id)
            b.status = BroadcastStatus.CANCELLED.value
            await s.commit()
        return await original(app_, broadcast_id, sent, failed, last_id)

    monkeypatch.setattr(job, "_persist", persist_and_stop)
    result = await job.run_broadcast(app, bot, row.id)
    assert result["sent"] == 3
    await session.refresh(row)
    assert row.status == BroadcastStatus.CANCELLED.value and row.sent == 3


async def test_broadcast_cancel_and_history(admin, session, queue):
    await _users(session, 2001)
    await _start_broadcast(admin)
    await admin.click(common.BTN_CANCEL)
    assert common.CANCELLED in admin.alerts()
    assert "پیام همگانی" in admin.screen().text
    assert (await session.execute(select(Broadcast))).first() is None
    await admin.click(t.BTN_BROADCAST_HISTORY)
    assert t.BROADCAST_HISTORY_EMPTY in admin.screen().text

    session.add(Broadcast(admin_id=1000, from_chat_id=1000, message_id=1, status="done", total=5, sent=4, failed=1))
    await session.commit()
    await admin.click(common.BTN_BACK)
    await admin.click(t.BTN_BROADCAST_HISTORY)
    item = [label for label in admin.screen().labels() if "4/5" in label]
    assert item
    await admin.click(item[0])
    assert "ارسال‌شده: <b>4</b>" in admin.screen().text
    assert not queue.jobs


async def test_broadcast_without_queue(admin, session, app):
    app.queue = None
    await _users(session, 2001)
    await _start_broadcast(admin)
    await admin.click(t.BTN_SEND)
    assert t.BROADCAST_QUEUE_DOWN in admin.screen().text
    row = (await session.execute(select(Broadcast))).scalar_one()
    assert row.status == BroadcastStatus.CANCELLED.value


def test_job_registered():
    assert job.broadcast_job in job.FUNCTIONS
    report_cron = [c for c in job.CRON_JOBS if getattr(c, "coroutine", None) is job.daily_report]
    assert report_cron and 50 in report_cron[0].minute and 20 in report_cron[0].minute


# ---------------------------------------------------------------- daily report


async def test_daily_report(app, bot, session, mock_session):
    await make_user(session, 2001)
    vpn = await make_service(session, 2001, ProductKind.VPN)
    await make_service(session, 2001, ProductKind.VPS, status=ServiceStatus.PENDING)
    for kind, amount, extra in (
        (InvoiceKind.TOPUP, 120_000, {}),
        (InvoiceKind.PURCHASE, 90_000, {"service_id": vpn.id}),
        (InvoiceKind.RENEWAL, 45_000, {"service_id": vpn.id}),
    ):
        await wallet.create_invoice(
            session, user_id=2001, kind=kind, method=PaymentMethod.WALLET, amount=amount, status=InvoiceStatus.PAID, **extra
        )
    await session.commit()

    tz = app.config.tz
    local_now = datetime.now(tz)
    early = local_now.replace(hour=12, minute=0)
    late = local_now.replace(hour=23, minute=50, second=0)
    assert await job.send_daily_report(app, bot, early.astimezone(timezone.utc)) is False
    # the report window is evaluated in local time; compute everything relative to "late"
    assert await job.send_daily_report(app, bot, late.astimezone(timezone.utc)) is True
    assert await job.send_daily_report(app, bot, (late + timedelta(minutes=5)).astimezone(timezone.utc)) is False  # once a day
    reports = [msg_text(r) for r in mock_session.requests if isinstance(r, TEXT_METHODS) and int(r.chat_id) == 1000]
    assert len(reports) == 1
    text = reports[0]
    assert "گزارش روزانه SpeedVipBot" in text
    assert "120,000 تومان" in text
    assert "VPN: <b>1</b> خرید — 90,000 تومان" in text
    assert "تمدیدها: <b>1</b> — 45,000 تومان" in text
    assert "135,000 تومان" in text
    assert "سفارش‌های تحویل‌نشده: <b>1</b>" in text
