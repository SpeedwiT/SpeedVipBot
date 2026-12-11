"""Admin section "💾 پشتیبان‌گیری": screen, toggles, interval/keep/destination FSMs, files, restore flow."""

from __future__ import annotations

from pathlib import Path

import pytest
from aiogram.methods import DeleteMessage, SendDocument, SendMessage
from aiogram.types import Chat, MessageOriginChannel
from datetime import datetime, timezone

from app.db.models import Admin, User
from app.jobs import backup as jobs
from app.keyboards.backup import BackupCB
from app.keyboards.common import AdminCB
from app.services import backup as svc
from app.services.settings import K
from app.texts import backup as t
from app.texts import common
from tests.factories import make_user


@pytest.fixture
def bdir(app, tmp_path, monkeypatch) -> Path:
    folder = tmp_path / "backups"
    monkeypatch.setattr(app.config, "backup_dir", str(folder))
    return folder


async def open_section(client) -> None:
    await client.send("/start")
    await client.click_data(AdminCB(section="backup"))


def styles(screen) -> dict[str, str]:
    return {b.text: b.style for b in screen.buttons()}


async def test_section_screen_and_toggle(admin, app, bdir):
    await open_section(admin)
    screen = admin.screen()
    assert "پشتیبان‌گیری" in screen.text and t.NEVER in screen.text and t.CONFIDENTIAL in screen.text
    assert "پیوی ادمین‌ها" in screen.text
    s = styles(screen)
    assert s[t.BTN_BACKUP_NOW] == "success" and s[t.BTN_AUTO_ON] == "primary"
    assert s[t.BTN_RESTORE] == "danger" and s[common.BTN_BACK] == "danger"
    await admin.click(t.BTN_AUTO_ON)
    assert await app.settings.get(K.BACKUP_AUTO_ENABLED) is False
    assert t.BTN_AUTO_OFF in admin.screen().labels()
    await admin.click(t.BTN_AUTO_OFF)
    assert await app.settings.get(K.BACKUP_AUTO_ENABLED) is True


async def test_regular_user_cannot_open(tg, bdir):
    await tg.send("/start")
    await tg.click_data(AdminCB(section="backup"))
    assert "پشتیبان‌گیری" not in tg.screen().text


async def test_interval_presets_and_custom(admin, app, bdir):
    await open_section(admin)
    await admin.click(t.BTN_INTERVAL)
    assert "✅ 24 ساعت" in admin.screen().labels()
    await admin.click("6 ساعت")
    assert await app.settings.get(K.BACKUP_INTERVAL_HOURS) == 6
    await admin.click(t.BTN_INTERVAL)
    await admin.click(t.BTN_INTERVAL_CUSTOM)
    await admin.send("abc")
    assert t.BAD_INTERVAL in admin.screen().text
    await admin.send("500")
    assert t.BAD_INTERVAL in admin.screen().text
    assert common.BTN_CANCEL in admin.screen().labels()
    await admin.send("۴۸")
    assert await app.settings.get(K.BACKUP_INTERVAL_HOURS) == 48
    assert "هر <b>48</b> ساعت" in admin.screen().text
    # forged preset value refused
    await admin.click_data(BackupCB(action="int", arg="7"))
    assert await app.settings.get(K.BACKUP_INTERVAL_HOURS) == 48


async def test_keep_fsm_prunes(admin, app, bdir):
    bdir.mkdir(parents=True)
    for i in range(1, 6):
        (bdir / f"speedvipbot-backup-2026010{i}-000000.tar.gz").write_bytes(b"x")
    await open_section(admin)
    await admin.click(t.BTN_KEEP)
    await admin.send("0")
    assert t.BAD_KEEP in admin.screen().text
    await admin.click(common.BTN_CANCEL)
    assert await app.settings.get(K.BACKUP_KEEP) == 10
    await admin.click(t.BTN_KEEP)
    await admin.send("2")
    assert await app.settings.get(K.BACKUP_KEEP) == 2
    assert len(svc.list_backups(bdir)) == 2


async def test_destination_fsm(admin, app, bdir, mock_session):
    await open_section(admin)
    await admin.click(t.BTN_DESTINATION)
    await admin.click(t.BTN_SET_CHANNEL)
    await admin.send("not a channel")
    assert t.BAD_CHANNEL in admin.screen().text
    # the bot cannot post there
    from aiogram.exceptions import TelegramForbiddenError
    from aiogram.methods import SendMessage as SM

    mock_session.fail_with[SM] = TelegramForbiddenError(method=SM(chat_id=1, text="x"), message="forbidden")
    await admin.send("-1009998887770")
    assert t.CHANNEL_UNREACHABLE in admin.screen().text
    assert await app.settings.get(K.BACKUP_CHAT_ID) is None
    # forwarded post from the channel: verified with a test message that is deleted again
    origin = MessageOriginChannel(date=datetime.now(timezone.utc), chat=Chat(id=-1001112223334, type="channel", title="Backups"), message_id=5)
    await admin.send_message_object(text="post", forward_origin=origin)
    assert await app.settings.get(K.BACKUP_CHAT_ID) == -1001112223334
    tests = [r for r in admin.sent(SendMessage, chat_id=-1001112223334) if r.text == t.CHANNEL_TEST]
    assert tests and admin.sent(DeleteMessage, chat_id=-1001112223334)
    assert "Channel" in admin.screen().text  # title from getChat
    await admin.click(t.BTN_SEND_ON)
    assert await app.settings.get(K.BACKUP_SEND) is False
    await admin.click(t.BTN_ADMINS_PM)
    assert await app.settings.get(K.BACKUP_CHAT_ID) is None
    assert t.ADMINS_PM_SAVED in admin.screen().text


async def test_backup_now_queued_then_job(admin, app, bot, bdir, queue, mock_session):
    await open_section(admin)
    await admin.click(t.BTN_BACKUP_NOW)
    assert "در حال تهیه" in admin.screen().text
    assert queue.jobs and queue.jobs[0][0] == "backup_now"
    name, args, kwargs = queue.jobs[0]
    await jobs.backup_now({"app": app, "bot": bot}, *args, **kwargs)
    docs = admin.sent(SendDocument, chat_id=1000)
    assert len(docs) == 1 and t.CONFIDENTIAL in docs[0].caption
    assert "نسخه پشتیبان آماده شد" in admin.screen().text
    assert t.BTN_BACK_TO_BACKUP in admin.screen().labels()
    assert len(svc.list_backups(bdir)) == 1
    # double click guard
    await admin.click_data(AdminCB(section="backup"))
    await admin.click(t.BTN_BACKUP_NOW)
    assert t.BUSY in admin.alerts()


async def test_backup_now_inline_also_to_channel(admin, app, bdir, mock_session):
    app.queue = None
    await app.settings.set(K.BACKUP_CHAT_ID, -1005556667778)
    await open_section(admin)
    await admin.click(t.BTN_BACKUP_NOW)
    assert admin.sent(SendDocument, chat_id=1000) and admin.sent(SendDocument, chat_id=-1005556667778)
    assert t.SENT_TO_YOU_AND_CHANNEL in admin.screen().text


async def test_files_download_delete(admin, app, bdir):
    info = await svc.create_backup(app, source="cli")
    await open_section(admin)
    assert "1</b> فایل" in admin.screen().text
    await admin.click(t.BTN_FILES)
    await admin.click(" · ")  # the file button (date · size)
    assert info.name in admin.screen().text and "ترمینال سرور" in admin.screen().text
    await admin.click(t.BTN_DOWNLOAD)
    docs = admin.sent(SendDocument, chat_id=1000)
    assert len(docs) == 1
    assert t.BTN_DOWNLOAD in admin.screen().labels()  # file screen shown again below the document
    await admin.click(t.BTN_DELETE)
    await admin.click(t.BTN_DELETE_CONFIRM)
    assert not info.path.exists()
    assert "هنوز فایل بکاپی" in admin.screen().text
    # forged / path traversal names are refused
    await admin.click_data(BackupCB(action="dl", arg="../../etc/passwd"))
    assert t.FILE_GONE in admin.alerts()


async def test_restore_upload_flow(admin, app, bot, bdir, mock_session, queue, session_factory):
    async with session_factory() as s:
        await make_user(s, 4242, full_name="قبل از بکاپ")
    info = await svc.create_backup(app, source="bot")
    async with session_factory() as s:
        await make_user(s, 4343, full_name="بعد از بکاپ")

    await open_section(admin)
    await admin.click(t.BTN_RESTORE)
    assert "فایل بکاپ" in admin.screen().text
    await admin.send("hello")
    assert t.SEND_DOCUMENT in admin.screen().text
    await admin.send_document(file_id="pdf", file_name="report.pdf")
    assert "tar.gz" in admin.screen().text
    mock_session.files["broken"] = b"not a backup"
    await admin.send_document(file_id="broken", file_name="x.tar.gz", mime_type="application/gzip")
    assert "فایل نامعتبر است" in admin.screen().text and t.ERR_CORRUPT in admin.screen().text
    assert common.BTN_CANCEL in admin.screen().labels()
    assert not list((bdir / svc.UPLOADS_DIR).iterdir())  # rejected upload deleted

    mock_session.files["good"] = info.path.read_bytes()
    await admin.send_document(file_id="good", file_name=info.name, mime_type="application/gzip")
    summary = admin.screen().text
    assert "تمام اطلاعات فعلی ربات حذف" in summary and "کاربران: 1" in summary
    await admin.click(t.BTN_RESTORE_YES)
    assert "تأیید نهایی" in admin.screen().text
    await admin.click(t.BTN_RESTORE_FINAL)
    assert queue.jobs and queue.jobs[-1][0] == "restore_now"
    _, args, kwargs = queue.jobs[-1]
    await jobs.restore_now({"app": app, "bot": bot}, *args, **kwargs)
    assert "بازگردانی با موفقیت انجام شد" in admin.screen().text
    async with session_factory() as s:
        assert await s.get(User, 4242) is not None
        assert await s.get(User, 4343) is None
    assert not list((bdir / svc.UPLOADS_DIR).iterdir())  # uploaded copy removed after restore
    # the confirm button cannot be used twice
    await admin.click_data(BackupCB(action="rsf", arg="x"))
    assert common.EXPIRED_BUTTON in admin.alerts()


async def test_restore_server_file_inline(admin, app, bdir, session_factory):
    app.queue = None
    async with session_factory() as s:
        await make_user(s, 4242)
    info = await svc.create_backup(app, source="bot")
    async with session_factory() as s:
        await make_user(s, 4343)
    await open_section(admin)
    await admin.click(t.BTN_FILES)
    await admin.click(" · ")
    await admin.click(t.BTN_RESTORE_THIS)
    await admin.click(t.BTN_RESTORE_YES)
    await admin.click(t.BTN_RESTORE_FINAL)
    assert "بازگردانی با موفقیت انجام شد" in admin.screen().text
    assert info.path.exists()  # server files are kept
    async with session_factory() as s:
        assert await s.get(User, 4343) is None


async def test_non_super_admin_refused_restore(tg, app, bdir, session_factory):
    async with session_factory() as s:
        s.add(Admin(user_id=7007, added_by=1000))
        await s.commit()
    app.invalidate_admins()
    helper = tg.as_user(7007, first_name="Helper")
    info = await svc.create_backup(app, source="bot")
    await open_section(helper)
    assert t.BTN_RESTORE not in helper.screen().labels()
    assert t.BTN_BACKUP_NOW in helper.screen().labels()
    await helper.click_data(BackupCB(action="up"))
    assert t.SUPER_ONLY in helper.alerts()
    stamp = info.name[len(svc.PREFIX) : -len(svc.SUFFIX)]
    await helper.click_data(BackupCB(action="file", arg=stamp))
    assert t.BTN_RESTORE_THIS not in helper.screen().labels() and t.BTN_DOWNLOAD in helper.screen().labels()
    await helper.click_data(BackupCB(action="rs", arg=stamp))
    await helper.click_data(BackupCB(action="rsf", arg="whatever"))
    assert helper.alerts().count(t.SUPER_ONLY) == 3


async def test_restore_cancel_deletes_upload(admin, app, bdir, mock_session):
    info = await svc.create_backup(app, source="bot")
    await open_section(admin)
    await admin.click(t.BTN_RESTORE)
    mock_session.files["good"] = info.path.read_bytes()
    await admin.send_document(file_id="good", file_name=info.name)
    assert list((bdir / svc.UPLOADS_DIR).iterdir())
    await admin.click(common.BTN_CANCEL)
    assert not list((bdir / svc.UPLOADS_DIR).iterdir())
    assert t.BTN_BACKUP_NOW in admin.screen().labels()


async def test_migration_guide_screen(admin, app, bdir):
    await open_section(admin)
    await admin.click(t.BTN_MIGRATE)
    text = admin.screen().text
    labels = admin.screen().labels()
    assert "انتقال کامل ربات" in text and "SpeediT restore" in text and "همان توکن ربات" in text
    assert t.BTN_MIG_HOST_ZIP not in labels
    assert t.BTN_BACK_TO_BACKUP in labels

    # Host migration view has the Host ZIP package button
    await admin.click(t.BTN_MIG_TO_HOST)
    host_labels = admin.screen().labels()
    assert t.BTN_MIG_HOST_ZIP in host_labels
    assert t.BTN_MIG_BACKUP_NOW in host_labels

    # Linux migration view has Linux instructions and MUST NOT show the Host ZIP button
    await admin.click(t.BTN_MIGRATE)
    await admin.click(t.BTN_MIG_TO_LINUX)
    linux_labels = admin.screen().labels()
    assert t.BTN_MIG_HOST_ZIP not in linux_labels
    assert t.BTN_MIG_BACKUP_NOW in linux_labels
    assert "SpeediT restore" in admin.screen().text and "حذف وب‌هوک" in admin.screen().text
