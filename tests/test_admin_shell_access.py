"""Feature F: force-join channels admin and the admins section (super admin only)."""

from __future__ import annotations

from datetime import datetime, timezone

from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import GetChat, SendMessage
from aiogram.types import Chat, ChatFullInfo, MessageOriginChannel, MessageOriginUser, User as TgUser
from sqlalchemy import select

from app.db.models import Admin, ForceJoinChannel
from app.handlers.admin.force_join import normalize_link
from app.keyboards.admin import AdminsCB, ForceJoinAdminCB
from app.services.settings import K
from app.texts import admin as t
from app.texts import common
from tests.factories import make_user

CHANNEL = -1001234567890


async def _force_join(admin):
    await admin.send("/admin")
    await admin.click(t.BTN_FORCE_JOIN)


def _channel_info(chat_id: int, title: str, username: str | None = None) -> ChatFullInfo:
    return ChatFullInfo(
        id=chat_id, type="channel", title=title, username=username, accent_color_id=0, max_reaction_count=0,
        accepted_gift_types={"unlimited_gifts": False, "limited_gifts": False, "unique_gifts": False,
                             "premium_subscription": False, "gifts_from_channels": False},
    )


def test_normalize_link():
    assert normalize_link("t.me/mychannel") == "https://t.me/mychannel"
    assert normalize_link("https://t.me/+AbCd123") == "https://t.me/+AbCd123"
    assert normalize_link("https://example.com/x") is None


async def test_force_join_add_by_forward(admin, session, mock_session, bot, monkeypatch):
    await _force_join(admin)
    assert "عضویت اجباری" in admin.screen().text and t.FJ_EMPTY_NOTE.strip() in admin.screen().text
    await admin.click(t.BTN_FJ_ADD)
    await admin.send("سلام کانال")
    assert t.FJ_CHAT_INVALID in admin.screen().text

    original = mock_session.make_request

    async def make_request(bot_, method, timeout=None):
        if isinstance(method, GetChat):
            mock_session.requests.append(method)
            return _channel_info(int(method.chat_id) if str(method.chat_id).lstrip("-").isdigit() else CHANNEL, "کانال اسپید", "speedvip")
        return await original(bot_, method, timeout)

    monkeypatch.setattr(mock_session, "make_request", make_request)
    origin = MessageOriginChannel(
        date=datetime.now(timezone.utc), chat=Chat(id=CHANNEL, type="channel", title="کانال اسپید", username="speedvip"), message_id=3
    )
    # the bot is not an admin yet
    await admin.send_message_object(text="post", forward_origin=origin)
    assert "ادمین نیست" in admin.screen().text
    mock_session.member_status[(CHANNEL, bot.id)] = "administrator"
    await admin.send_message_object(text="post", forward_origin=origin)
    assert "مرحله 2 از 3" in admin.screen().text and "کانال اسپید" in admin.screen().text
    await admin.send("x" * 41)
    assert "بین 1 تا 40" in admin.screen().text
    await admin.click(t.BTN_FJ_USE_TITLE)
    assert "مرحله 3 از 3" in admin.screen().text and "https://t.me/speedvip" in admin.screen().text
    await admin.send("http://google.com")
    assert t.FJ_LINK_INVALID in admin.screen().text
    await admin.click(t.BTN_FJ_USE_PUBLIC)
    assert "تأیید افزودن کانال" in admin.screen().text
    await admin.click(common.BTN_CONFIRM)
    row = (await session.execute(select(ForceJoinChannel))).scalar_one()
    assert (row.chat_id, row.title, row.invite_link, row.is_active) == (CHANNEL, "کانال اسپید", "https://t.me/speedvip", True)

    # the same channel cannot be added twice
    await admin.click(t.BTN_FJ_ADD)
    await admin.send(str(CHANNEL))
    assert t.FJ_EXISTS in admin.screen().text


async def test_force_join_add_by_id_custom_title_and_link(admin, session, mock_session, bot):
    mock_session.member_status[(-100555, bot.id)] = "administrator"
    await _force_join(admin)
    await admin.click(t.BTN_FJ_ADD)
    await admin.send("-100555")  # MockSession's getChat returns a channel titled "Channel"
    await admin.send("کانال آموزش")
    assert t.BTN_FJ_CREATE_LINK in admin.screen().labels()  # private channel: no public link
    await admin.send("t.me/+Secret123")
    await admin.click(common.BTN_CONFIRM)
    row = (await session.execute(select(ForceJoinChannel))).scalar_one()
    assert (row.title, row.invite_link) == ("کانال آموزش", "https://t.me/+Secret123")


async def test_force_join_unknown_chat_and_cancel(admin, session, mock_session):
    await _force_join(admin)
    await admin.click(t.BTN_FJ_ADD)
    mock_session.fail_with[GetChat] = TelegramBadRequest(method=None, message="Bad Request: chat not found")
    await admin.send("@nochannel")
    assert t.FJ_CHAT_NOT_FOUND in admin.screen().text
    await admin.click(common.BTN_CANCEL)
    assert common.CANCELLED in admin.alerts()
    assert (await session.execute(select(ForceJoinChannel))).first() is None


async def test_force_join_detail_toggle_check_delete(admin, session, mock_session, bot, app):
    session.add(ForceJoinChannel(chat_id=CHANNEL, title="کانال ما", invite_link="https://t.me/ours"))
    await session.commit()
    await _force_join(admin)
    await admin.click("کانال ما")
    assert "<code>-1001234567890</code>" in admin.screen().text
    await admin.click(t.BTN_FJ_CHECK)
    assert "ادمین نیست" in admin.screen().text
    mock_session.member_status[(CHANNEL, bot.id)] = "administrator"
    await admin.click(t.BTN_FJ_CHECK)
    assert "ربات در این کانال ادمین است" in admin.screen().text
    await admin.click(t.BTN_FJ_DISABLE)
    row = (await session.execute(select(ForceJoinChannel))).scalar_one()
    await session.refresh(row)
    assert row.is_active is False
    await admin.click(t.BTN_FJ_ENABLE)
    await session.refresh(row)
    assert row.is_active is True
    await admin.click(t.BTN_FJ_DELETE)
    await admin.click(t.BTN_DELETE_CONFIRM)
    assert t.FJ_DELETED in admin.alerts()
    assert (await session.execute(select(ForceJoinChannel))).first() is None
    await admin.click(t.BTN_FJ_ON)
    assert await app.settings.get(K.FORCE_JOIN_ENABLED) is False


async def test_forged_force_join_from_user(tg, session):
    session.add(ForceJoinChannel(chat_id=CHANNEL, title="کانال ما", invite_link="https://t.me/ours", is_active=False))
    await session.commit()
    await tg.send("/start")
    await tg.click_data(ForceJoinAdminCB(action="del_ok", id=1))
    assert (await session.execute(select(ForceJoinChannel))).first() is not None


# ---------------------------------------------------------------- admins


async def test_super_admin_adds_and_removes_admin(admin, session, app, tg):
    await make_user(session, tg.user_id, full_name="Ali")
    await admin.send("/admin")
    await admin.click(t.BTN_ADMINS)
    assert "👑" in admin.screen().text and "<code>1000</code>" in admin.screen().text
    await admin.click(t.BTN_ADMIN_ADD)
    await admin.send("سلام دوست")
    assert t.ADMIN_INVALID in admin.screen().text
    await admin.send("@nobody_here")
    assert t.USER_NOT_FOUND in admin.screen().text
    await admin.send("1000")
    assert t.ADMIN_IS_SUPER in admin.screen().text
    origin = MessageOriginUser(date=datetime.now(timezone.utc), sender_user=TgUser(id=tg.user_id, is_bot=False, first_name="Ali"))
    await admin.send_message_object(text="fwd", forward_origin=origin)
    assert "تأیید افزودن ادمین" in admin.screen().text
    await admin.click(common.BTN_CONFIRM)
    assert (await session.get(Admin, tg.user_id)) is not None
    assert await app.is_admin(tg.user_id)
    assert any("ادمین" in r.text for r in admin.sent(SendMessage, chat_id=tg.user_id))

    # the new admin can open the panel but cannot manage admins
    await tg.send("/admin")
    assert "پنل مدیریت" in tg.screen().text
    await tg.click(t.BTN_ADMINS)
    assert t.ADMINS_NOTE_REGULAR in tg.screen().text
    assert t.BTN_ADMIN_ADD not in tg.screen().labels()
    await tg.click_data(AdminsCB(action="add"))
    assert t.ONLY_SUPER in tg.alerts()
    await tg.click_data(AdminsCB(action="del_ok", id=tg.user_id))
    assert (await session.get(Admin, tg.user_id)) is not None

    # adding twice is refused
    await admin.click(t.BTN_ADMIN_ADD)
    await admin.send(str(tg.user_id))
    assert t.ADMIN_ALREADY in admin.screen().text
    await admin.click(common.BTN_CANCEL)

    # remove with confirmation
    await admin.click("حذف Ali")
    assert "حذف ادمین" in admin.screen().text
    await admin.click(t.BTN_DELETE_CONFIRM)
    session.expire_all()
    assert (await session.get(Admin, tg.user_id)) is None
    assert not await app.is_admin(tg.user_id)
    await tg.send("/admin")
    assert common.BTN_WALLET in tg.screen().labels()  # back to a normal user


async def test_add_admin_not_started_yet(admin, session):
    await admin.send("/admin")
    await admin.click(t.BTN_ADMINS)
    await admin.click(t.BTN_ADMIN_ADD)
    await admin.send("424242")
    assert t.ADMIN_NOT_STARTED.strip() in admin.screen().text
    await admin.click(common.BTN_CONFIRM)
    row = await session.get(Admin, 424242)
    assert row is not None and row.added_by == 1000
    await admin.click_data(AdminsCB(action="del", id=1000))
    assert t.ADMIN_IS_SUPER in admin.alerts()
