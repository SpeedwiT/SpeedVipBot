"""Tests for ephemeral channel join welcome ('Only visible to you') and button-tap animated loading emoji."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import DeleteMessage, SendMessage, SendRichMessage
from aiogram.types import MessageEntity, WebhookInfo

from app.bot_setup import create_dispatcher
from app.db.models import ForceJoinChannel
from app.middlewares import loading as loading_mw
from app.services.force_join import _join_key
from app.services.settings import DEFAULT_CHANNEL_WELCOME, K
from app.texts import admin as admin_t
from app.texts import common as common_t
from tests.conftest import ADMIN_ID, USER_ID
from tests.tg import TEXT_METHODS, TgClient, msg_text


def _loading_dp(app):
    from app.handlers import get_routers

    for router in get_routers():
        router._parent_router = None
    return create_dispatcher(app, MemoryStorage(), throttle=False, button_loading=True)


async def test_channel_join_sends_ephemeral_only_visible_welcome(tg, admin, session, app):
    channel_id = -100777888999
    session.add(ForceJoinChannel(chat_id=channel_id, title="کانال اسپید", invite_link="https://t.me/speedvip"))
    await session.commit()

    # Allowed updates include chat_member so webhooks/polling receive channel joins
    assert "chat_member" in tg.dp.resolve_used_update_types()

    # Seed cached "left" status; joining must clear that Redis cache immediately
    await app.redis.set(_join_key(channel_id, USER_ID), "0", ex=300)

    reqs = await tg.chat_member_transition(channel_id, old_status="left", new_status="member", title="کانال زنده")
    assert await app.redis.get(_join_key(channel_id, USER_ID)) is None

    sends = [r for r in reqs if isinstance(r, TEXT_METHODS) and int(r.chat_id) == channel_id]
    assert len(sends) == 1
    sent = sends[0]
    # Ephemeral channel messages MUST use native SendMessage (never SendRichMessage) so Telegram shows channel header + Only visible pill
    assert isinstance(sent, SendMessage)
    assert sent.disable_web_page_preview is True
    assert sent.ephemeral_message_parameters is not None
    assert sent.ephemeral_message_parameters.receiver_user_id == USER_ID
    assert "کانال زنده" in msg_text(sent)
    assert "SpeedVipBot" in msg_text(sent)
    btns = [b for row in sent.reply_markup.inline_keyboard for b in row]
    assert btns and common_t.BTN_ENTER_BOT in btns[0].text and "t.me/SpeedVipBot?start=fj" in (btns[0].url or "")

    # Duplicate join event within debounce window does not spam twice
    reqs_dup = await tg.chat_member_transition(channel_id, old_status="left", new_status="member")
    assert not [r for r in reqs_dup if isinstance(r, TEXT_METHODS)]

    # Leaving, bot accounts, or unregistered channels must not send welcomes
    await app.redis.flushdb()
    assert not [
        r for r in await tg.chat_member_transition(channel_id, old_status="member", new_status="left")
        if isinstance(r, TEXT_METHODS)
    ]
    assert not [
        r for r in await tg.chat_member_transition(channel_id, old_status="left", new_status="member", is_bot=True)
        if isinstance(r, TEXT_METHODS)
    ]
    assert not [
        r for r in await tg.chat_member_transition(-100555444333, old_status="left", new_status="member")
        if isinstance(r, TEXT_METHODS)
    ]


async def test_channel_welcome_never_leaks_publicly_when_ephemeral_rejected(tg, session, mock_session, app):
    channel_id = -100112233445
    session.add(ForceJoinChannel(chat_id=channel_id, title="کانال تست", invite_link="https://t.me/test"))
    await session.commit()

    # Reject ephemeral send (both Rich and classic fallback) -> must swallow cleanly and send ZERO public messages
    mock_session.fail_with[SendRichMessage] = TelegramBadRequest(method=None, message="Bad Request: EPHEMERAL_NOT_ALLOWED")
    mock_session.fail_with[SendMessage] = TelegramBadRequest(method=None, message="Bad Request: EPHEMERAL_NOT_ALLOWED")

    reqs = await tg.chat_member_transition(channel_id, old_status="left", new_status="member")
    assert all(r.ephemeral_message_parameters is not None for r in reqs if isinstance(r, TEXT_METHODS))


async def test_admin_toggles_and_customizes_channel_welcome(admin, tg, session, app):
    channel_id = -100333222111
    session.add(ForceJoinChannel(chat_id=channel_id, title="کانال ویژه", invite_link="https://t.me/vip"))
    await session.commit()

    await admin.send("/admin")
    await admin.click(admin_t.BTN_FORCE_JOIN)
    assert admin_t.BTN_FJ_CW_ON in admin.screen().labels()

    # Turn OFF -> join sends nothing
    await admin.click(admin_t.BTN_FJ_CW_ON)
    assert bool(await app.settings.get(K.CHANNEL_WELCOME_ENABLED)) is False
    assert admin_t.BTN_FJ_CW_OFF in admin.screen().labels()
    assert not [
        r for r in await tg.chat_member_transition(channel_id, old_status="left", new_status="member")
        if isinstance(r, TEXT_METHODS)
    ]

    # Turn ON & customize message
    await admin.click(admin_t.BTN_FJ_CW_OFF)
    await admin.click(admin_t.BTN_FJ_CW_EDIT)
    await admin.send("سلام {name}! به {channel} در {shop} خوش اومدی")
    assert "سلام" in str(await app.settings.get(K.CHANNEL_WELCOME_TEXT))

    await app.redis.flushdb()
    reqs = await tg.chat_member_transition(channel_id, old_status="left", new_status="member", title="کانال ویژه")
    sends = [r for r in reqs if isinstance(r, TEXT_METHODS) and int(r.chat_id) == channel_id]
    assert sends and "سلام Ali! به کانال ویژه" in msg_text(sends[0])

    # Reset back to default
    await admin.click(admin_t.BTN_FJ_CW_EDIT)
    await admin.click(admin_t.BTN_FJ_CW_RESET)
    assert await app.settings.get(K.CHANNEL_WELCOME_TEXT) == DEFAULT_CHANNEL_WELCOME


async def test_button_loading_emoji_on_inline_reply_and_commands(app, bot, mock_session, monkeypatch):
    monkeypatch.setattr(loading_mw, "LOADING_DELAY", 0.01)
    dp = _loading_dp(app)
    tg = TgClient(dp, bot, mock_session, user_id=USER_ID, first_name="Ali", username="ali")

    # 1. /start triggers temporary plain ⏳ SendMessage + DeleteMessage before menu arrives
    reqs = await tg.send("/start")
    assert any(isinstance(r, SendMessage) and r.text == "⏳" for r in reqs)
    assert any(isinstance(r, DeleteMessage) and r.chat_id == USER_ID for r in reqs)
    assert any(isinstance(r, SendRichMessage) and "موجودی کیف پول" in msg_text(r) for r in reqs)

    # 2. Inline button tap triggers ⏳ then deletes it and opens account screen
    reqs_btn = await tg.click(common_t.BTN_ACCOUNT)
    assert any(isinstance(r, SendMessage) and r.text == "⏳" for r in reqs_btn)
    assert any(isinstance(r, DeleteMessage) and r.chat_id == USER_ID for r in reqs_btn)
    assert "حساب کاربری" in (tg.screen().text or "")

    # 3. Reply keyboard tap re-dispatches as callback and animates ⏳ once
    await app.settings.set(K.KEYBOARD_MODE, "reply")
    await tg.send("/start")
    reqs_reply = await tg.send(common_t.BTN_MY_SERVICES)
    loading_sends = [r for r in reqs_reply if isinstance(r, SendMessage) and r.text == "⏳"]
    assert len(loading_sends) == 1
    assert any(isinstance(r, DeleteMessage) for r in reqs_reply)

    # 4. Arbitrary plain text (non-command, non-menu tap) does NOT trigger loading animation
    reqs_plain = await tg.send("سلام تست")
    assert not any(isinstance(r, SendMessage) and r.text == "⏳" for r in reqs_plain)


async def test_admin_toggles_and_customizes_button_loading_emoji(app, bot, mock_session, monkeypatch):
    monkeypatch.setattr(loading_mw, "LOADING_DELAY", 0.01)
    dp = _loading_dp(app)
    admin = TgClient(dp, bot, mock_session, user_id=ADMIN_ID, first_name="Admin", username="boss")
    tg = admin.as_user(USER_ID, first_name="Ali", username="ali")

    await admin.send("/admin")
    await admin.click(admin_t.BTN_THEME)
    assert admin_t.BTN_LOADING_ON in admin.screen().labels()

    # Customize loading emoji via preset & via custom premium emoji
    await admin.click(admin_t.BTN_LOADING_EMOJI)
    await admin.click("⚡")
    assert await app.settings.get(K.BUTTON_LOADING_EMOJI) == "⚡"

    await admin.click(admin_t.BTN_LOADING_EMOJI)
    await admin.send_message_object(
        text="🪄", entities=[MessageEntity(type="custom_emoji", offset=0, length=2, custom_emoji_id="987654")]
    )
    assert await app.settings.get(K.BUTTON_LOADING_EMOJI) == '<tg-emoji emoji-id="987654">🪄</tg-emoji>'

    reqs = await tg.send("/start")
    assert any(isinstance(r, SendMessage) and 'emoji-id="987654"' in (r.text or "") for r in reqs)

    # Toggle loading animation OFF from Settings section -> stops sending loading emoji
    await admin.send("/admin")
    await admin.click(admin_t.BTN_SETTINGS)
    await admin.click(admin_t.BTN_LOADING_ON)
    assert bool(await app.settings.get(K.BUTTON_LOADING_ENABLED)) is False
    assert admin_t.BTN_LOADING_OFF in admin.screen().labels()

    await tg.send("/start")
    reqs_off = await tg.click(common_t.BTN_ACCOUNT)
    assert not any(isinstance(r, SendMessage) and "987654" in (r.text or "") for r in reqs_off)
    assert not any(isinstance(r, DeleteMessage) and r.chat_id == USER_ID for r in reqs_off)


async def test_sync_webhook_resyncs_when_chat_member_missing(app):
    from app.web_host import HostApplication

    dp = _loading_dp(app)
    needed = dp.resolve_used_update_types()
    assert "chat_member" in needed

    bot = SimpleNamespace(
        get_webhook_info=AsyncMock(
            return_value=WebhookInfo(
                url="https://bot.example.com/bot/webhook/secret123",
                has_custom_certificate=False,
                pending_update_count=0,
                allowed_updates=["message", "callback_query"],
            )
        ),
        set_webhook=AsyncMock(return_value=True),
    )
    fake_cfg = SimpleNamespace(webhook_base_url="https://bot.example.com", resolved_webhook_secret="secret123")
    host = HostApplication(config=fake_cfg, runtime=None, app=app, bot=bot, dp=dp)

    await host.sync_webhook()
    bot.set_webhook.assert_awaited_once()
    kwargs = bot.set_webhook.await_args.kwargs
    assert "chat_member" in kwargs["allowed_updates"]

    # When already in sync (same URL and same allowed_updates set), set_webhook is not called again
    bot.set_webhook.reset_mock()
    bot.get_webhook_info.return_value = WebhookInfo(
        url="https://bot.example.com/bot/webhook/secret123",
        has_custom_certificate=False,
        pending_update_count=0,
        allowed_updates=list(reversed(needed)),
    )
    await host.sync_webhook()
    bot.set_webhook.assert_not_awaited()
