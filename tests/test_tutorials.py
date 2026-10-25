"""Feature E: tutorials (user list/view/media back) and the tutorials admin (FSM add, order, toggle, delete, channel)."""

from __future__ import annotations

from aiogram.methods import DeleteMessage, SendPhoto, SendVideo
from aiogram.types import MessageEntity, Video
from sqlalchemy import func, select

from app.db.models import Tutorial
from app.handlers.user.tutorials import channel_link, normalize_channel
from app.keyboards.common import AdminCB
from app.keyboards.support import UCB
from app.services.settings import K
from app.texts import common
from app.texts import support as texts


async def add(session, title: str, **fields) -> Tutorial:
    tutorial = Tutorial(title=title, **fields)
    session.add(tutorial)
    await session.commit()
    return tutorial


async def open_tutorials(tg) -> None:
    await tg.send("/start")
    await tg.click(common.BTN_TUTORIALS)


# ------------------------------------------------------------------------------------------- user


async def test_tutorials_empty(tg):
    await open_tutorials(tg)
    assert "هنوز آموزشی منتشر نشده" in tg.screen().text
    assert tg.screen().labels() == [common.BTN_BACK]


async def test_tutorials_channel_only(tg, app):
    await app.settings.set(K.TUTORIAL_CHANNEL, "@speed_teach")
    await open_tutorials(tg)
    screen = tg.screen()
    assert "وارد کانال @speed_teach بشید" in screen.text
    button = screen.find(texts.BTN_TUTORIAL_CHANNEL)
    assert button.url == "https://t.me/speed_teach" and button.style == "primary"


async def test_tutorials_list_and_text_view(tg, app, session):
    await add(session, "اتصال اندروید", text="<b>مرحله اول</b>: نصب v2rayNG", sort_order=1)
    await add(session, "اتصال آیفون", text="Streisand", sort_order=0)
    await add(session, "پیش‌نویس", text="x", is_active=False)
    await app.settings.set(K.TUTORIAL_CHANNEL, "https://t.me/+AbCdEf123")
    await open_tutorials(tg)
    screen = tg.screen()
    assert screen.text.startswith("📚 <b>آموزش‌ها</b>") and "وارد کانال آموزش‌ها" in screen.text
    labels = screen.labels()
    assert labels[:2] == ["اتصال آیفون 📖", "اتصال اندروید 📖"]
    assert not any("پیش‌نویس" in label for label in labels)
    assert screen.find(texts.BTN_TUTORIAL_CHANNEL).url == "https://t.me/+AbCdEf123"
    await tg.click("اتصال اندروید")
    assert "<b>مرحله اول</b>" in tg.screen().text and "📖 <b>اتصال اندروید</b>" in tg.screen().text
    assert tg.screen().message_id == screen.message_id  # edited in place
    await tg.click(texts.BTN_BACK_TO_TUTORIALS)
    assert "اتصال آیفون 📖" in tg.screen().labels()
    assert len(tg.texts()) == 1


async def test_media_tutorial_and_back(tg, session):
    await add(session, "ویدیو آموزشی", text="توضیح <i>ویدیو</i>", media_type="video", file_id="vid-1")
    await add(session, "عکس آموزشی", text="کپشن", media_type="photo", file_id="ph-1")
    await open_tutorials(tg)
    menu = tg.screen()
    await tg.click("ویدیو آموزشی")
    assert menu.deleted
    videos = tg.sent(SendVideo)
    assert len(videos) == 1 and videos[0].video == "vid-1" and "توضیح <i>ویدیو</i>" in videos[0].caption
    media = tg.screen()
    assert texts.BTN_BACK_TO_TUTORIALS in media.labels()
    await tg.click(texts.BTN_BACK_TO_TUTORIALS)
    assert media.deleted
    assert "ویدیو آموزشی 📖" in tg.screen().labels()
    assert len(tg.texts()) == 1
    await tg.click("عکس آموزشی")
    assert tg.sent(SendPhoto)[-1].photo == "ph-1"
    await tg.click(texts.BTN_BACK_TO_TUTORIALS)
    assert "عکس آموزشی 📖" in tg.screen().labels()
    # /start after a media screen replaces it too
    await tg.click("ویدیو آموزشی")
    await tg.send("/start")
    assert len(tg.texts()) == 1


async def test_inactive_tutorial_cannot_be_opened(tg, session):
    tutorial = await add(session, "قدیمی", text="x", is_active=False)
    await open_tutorials(tg)
    await tg.click_data(UCB(action="view", id=tutorial.id))
    assert texts.TUTORIAL_GONE in tg.alerts()
    await tg.click_data(UCB(action="view", id=999))
    assert tg.alerts().count(texts.TUTORIAL_GONE) == 2


def test_channel_normalization():
    assert normalize_channel("@speed_teach") == "@speed_teach"
    assert normalize_channel("https://t.me/speed_teach") == "@speed_teach"
    assert normalize_channel("t.me/speed_teach/") == "@speed_teach"
    assert normalize_channel("https://t.me/+AbCdEf123") == "https://t.me/+AbCdEf123"
    for bad in ("speed teach", "@ab", "https://example.com/x", "@1abc", "", "https://t.me/"):
        assert normalize_channel(bad) is None, bad
    assert channel_link("@speed_teach") == ("@speed_teach", "https://t.me/speed_teach")
    assert channel_link(None) == (None, None)


# ------------------------------------------------------------------------------------------- admin


async def test_admin_add_text_tutorial_keeps_formatting(admin, session):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="tutorials"))
    assert "مدیریت آموزش‌ها" in admin.screen().text
    await admin.click(texts.BTN_TUT_ADD)
    assert common.BTN_CANCEL in admin.screen().labels()
    await admin.send("x" * 65)
    assert "حداکثر می‌تواند 64" in admin.screen().text
    await admin.send_photo()
    assert common.SEND_TEXT in admin.screen().text
    await admin.send("آموزش <ویندوز>")
    assert "مرحله 2 از 2" in admin.screen().text and "&lt;ویندوز&gt;" in admin.screen().text
    await admin.send_message_object(
        text="برنامه v2rayN را نصب کنید",
        entities=[MessageEntity(type="bold", offset=7, length=6)],
    )
    assert "تأیید افزودن آموزش" in admin.screen().text
    await admin.send("متن اضافه")  # typed on the confirmation screen
    assert common.UNKNOWN_INPUT in admin.screen().text
    await admin.click(texts.BTN_TUT_SAVE)
    tutorial = (await session.execute(select(Tutorial))).scalar_one()
    assert tutorial.title == "آموزش <ویندوز>" and tutorial.media_type is None
    assert tutorial.text == "برنامه <b>v2rayN</b> را نصب کنید"
    assert "اضافه شد" in admin.screen().text
    # double click on save does not add a second tutorial
    await admin.click_data(admin.screen().buttons()[0].callback_data.replace("add", "save"))
    assert (await session.execute(select(func.count()).select_from(Tutorial))).scalar_one() == 1


async def test_admin_add_media_tutorial(admin, session):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="tutorials"))
    await admin.click(texts.BTN_TUT_ADD)
    await admin.send("آموزش ویدیویی")
    await admin.send_message_object(
        video=Video(file_id="vid-9", file_unique_id="vid-9", width=1, height=1, duration=3), caption="توضیح ویدیو"
    )
    assert "ویدیو" in admin.screen().text
    await admin.click(texts.BTN_TUT_SAVE)
    tutorial = (await session.execute(select(Tutorial))).scalar_one()
    assert (tutorial.media_type, tutorial.file_id, tutorial.text) == ("video", "vid-9", "توضیح ویدیو")


async def test_admin_add_cancel(admin, session):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="tutorials"))
    await admin.click(texts.BTN_TUT_ADD)
    await admin.send("عنوان")
    await admin.click(common.BTN_CANCEL)
    assert "مدیریت آموزش‌ها" in admin.screen().text
    await admin.send("محتوا")
    assert (await session.execute(select(func.count()).select_from(Tutorial))).scalar_one() == 0


async def test_admin_order_toggle_delete(admin, session):
    a = await add(session, "اول", text="1", sort_order=0)
    b = await add(session, "دوم", text="2", sort_order=0)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="tutorials"))
    labels = [label for label in admin.screen().labels() if "✅" in label]
    assert labels == ["✅ اول", "✅ دوم"]
    await admin.click("✅ دوم")
    assert "جایگاه: 2 از 2" in admin.screen().text
    assert texts.BTN_TUT_DOWN not in admin.screen().labels()
    await admin.click(texts.BTN_TUT_UP)
    assert "جایگاه: 1 از 2" in admin.screen().text
    await session.refresh(a)
    await session.refresh(b)
    assert b.sort_order < a.sort_order

    await admin.click(texts.BTN_TUT_DISABLE)
    await session.refresh(b)
    assert b.is_active is False
    assert texts.BTN_TUT_ENABLE in admin.screen().labels()
    await admin.click(texts.BTN_TUT_PREVIEW)
    assert "📖 <b>دوم</b>" in admin.screen().text
    await admin.click(common.BTN_BACK)
    await admin.click(texts.BTN_TUT_DELETE)
    assert "مطمئن" in admin.screen().text
    await admin.click(texts.BTN_TUT_DELETE_CONFIRM)
    assert await session.get(Tutorial, b.id, populate_existing=True) is None
    assert "حذف شد" in admin.screen().text


async def test_admin_tutorial_channel(admin, app):
    await admin.send("/start")
    await admin.click_data(AdminCB(section="tutorials"))
    await admin.click(texts.BTN_TUT_CHANNEL)
    await admin.send("not a channel")
    assert "معتبر نیست" in admin.screen().text and common.BTN_CANCEL in admin.screen().labels()
    await admin.send("https://t.me/speed_teach")
    assert await app.settings.get(K.TUTORIAL_CHANNEL) == "@speed_teach"
    assert "@speed_teach" in admin.screen().text
    await admin.click(texts.BTN_TUT_CHANNEL)
    await admin.click(texts.BTN_CHANNEL_CLEAR)
    assert await app.settings.get(K.TUTORIAL_CHANNEL) is None


async def test_regular_user_cannot_manage_tutorials(tg, session):
    tutorial = await add(session, "آموزش", text="x")
    await tg.send("/start")
    from app.keyboards.support import AtuCB

    await tg.click_data(AtuCB(action="del_ok", id=tutorial.id))
    assert await session.get(Tutorial, tutorial.id, populate_existing=True) is not None


async def test_menu_back_from_tutorials(tg):
    await open_tutorials(tg)
    await tg.click(common.BTN_BACK)
    assert common.BTN_WALLET in tg.screen().labels()
    assert not [r for r in tg.sent(DeleteMessage)]
