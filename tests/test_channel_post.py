"""Channel-post composer: build a post with glass buttons and send it to a channel, and the
deep-link that a channel button opens in the bot."""

from __future__ import annotations

from aiogram.methods import CopyMessage, SendAnimation, SendDocument, SendMessage, SendPhoto, SendVideo
from aiogram.types import Animation, Document, MessageOriginChannel, Chat, Video

from app.keyboards.admin import ChannelPostCB
from app.keyboards.common import AdminCB
from app.services import deeplink
from app.services.settings import K
from app.texts import channel_post as t

CHANNEL_ID = -1001234567890


async def _open(admin, app):
    await app.settings.set(K.BOT_USERNAME, "SpeedVipBot")
    await admin.send("/admin")
    await admin.click_data(AdminCB(section="channelpost"))


def _pick(admin, method):
    return [m for m in admin.session.requests if isinstance(m, method)]


async def test_compose_and_send_to_channel_with_a_deep_link_button(admin, app, mock_session):
    await _open(admin, app)
    # the bot is admin in the channel
    admin.session.member_status[(CHANNEL_ID, 777000)] = "administrator"
    await admin.send_message_object(
        text="@mychannel", chat_id=admin.user_id,
        forward_from_chat={"id": CHANNEL_ID, "type": "channel", "title": "کانال من"},
    )
    assert "محتوای پست" in admin.screen().text

    await admin.send("🔥 تخفیف ویژه کانفیگ‌ها")
    assert "ساخت پست" in admin.screen().text

    # add a glass button that deep-links to the VPN/config section, coloured green
    await admin.click(t.BTN_ADD)
    await admin.send("خرید کانفیگ 🛒")
    await admin.click_data(ChannelPostCB(action="color", arg="green"))
    await admin.click_data(ChannelPostCB(action="target", arg="vpn"))
    assert "خرید کانفیگ" in admin.screen().text  # listed in the builder
    assert "🟢" in admin.screen().text  # the chosen colour shows in the builder list

    # send
    await admin.click_data(ChannelPostCB(action="send"))
    assert "منتشر شد" in admin.screen().text

    posted = [m for m in _pick(admin, SendMessage) if m.chat_id == CHANNEL_ID]
    assert posted and "تخفیف ویژه" in posted[-1].text
    button = posted[-1].reply_markup.inline_keyboard[0][0]
    assert button.text == "خرید کانفیگ 🛒"
    assert button.url == f"https://t.me/SpeedVipBot?start={deeplink.payload_for('vpn')}"
    assert button.style == "success"  # green


async def test_photo_post_and_custom_url_button(admin, app, mock_session):
    await _open(admin, app)
    admin.session.member_status[(CHANNEL_ID, 777000)] = "administrator"
    await admin.send_message_object(
        text="x", chat_id=admin.user_id,
        forward_from_chat={"id": CHANNEL_ID, "type": "channel", "title": "کانال"},
    )
    # a photo with caption
    await admin.send_photo("photo-file", caption="کپشن تست")
    await admin.click(t.BTN_ADD)
    await admin.send("سایت ما 🌐")
    await admin.click_data(ChannelPostCB(action="color", arg="red"))
    await admin.click_data(ChannelPostCB(action="target", arg="_url"))
    await admin.send("not a url")
    assert t.BAD_URL in admin.screen().text
    await admin.send("https://example.com")
    await admin.click_data(ChannelPostCB(action="send"))

    posted = [m for m in _pick(admin, SendPhoto) if m.chat_id == CHANNEL_ID]
    assert posted and posted[-1].caption == "کپشن تست"
    button = posted[-1].reply_markup.inline_keyboard[0][0]
    assert button.url == "https://example.com"
    assert button.style == "danger"  # red


async def test_refuses_a_channel_where_the_bot_is_not_admin(admin, app, mock_session):
    await _open(admin, app)
    admin.session.member_status[(CHANNEL_ID, 777000)] = "member"  # not admin
    await admin.send_message_object(
        text="x", chat_id=admin.user_id,
        forward_from_chat={"id": CHANNEL_ID, "type": "channel", "title": "کانال"},
    )
    assert t.BAD_CHANNEL in admin.screen().text


async def test_deeplink_payload_roundtrip():
    for key in deeplink.TARGETS:
        assert deeplink.target_of(deeplink.payload_for(key)) == key
    assert deeplink.target_of("ref_123") is None
    assert deeplink.target_of("go-nonsense") is None


async def test_start_deeplink_opens_the_section(tg, app, session):
    """A reader tapping a channel button lands on the right section via ?start=go-<target>."""
    from tests.factories import make_category, make_panel, make_product
    from app.db.enums import ProductKind

    panel = await make_panel(session, app)
    cat = await make_category(session, title="ویژه", panel_id=panel.id)
    await make_product(session, ProductKind.VPN, title="۳۰گیگ", category_id=cat.id)

    await tg.send_message_object(text=f"/start {deeplink.payload_for('vpn')}", chat_id=tg.user_id)
    # the VPN categories screen is shown (its category button appears)
    labels = [b.text for row in tg.screen().markup.inline_keyboard for b in row]
    assert any("ویژه" in l for l in labels)


async def test_start_deeplink_wallet(tg, app, session):
    await tg.send_message_object(text=f"/start {deeplink.payload_for('wallet')}", chat_id=tg.user_id)
    assert "کیف پول" in tg.screen().text


async def _pick_channel(admin, channel_ref="@mychannel"):
    admin.session.member_status[(CHANNEL_ID, 777000)] = "administrator"
    await admin.send_message_object(
        text=channel_ref,
        chat_id=admin.user_id,
        forward_from_chat={"id": CHANNEL_ID, "type": "channel", "title": "کانال من"},
    )


async def test_forwarded_video_post_from_another_channel_with_glass_buttons(admin, app, mock_session):
    OTHER_CHANNEL_ID = -100999888777
    await _open(admin, app)
    await _pick_channel(admin)

    # Admin forwards a video post with caption from another channel
    await admin.send_message_object(
        chat_id=admin.user_id,
        video=Video(file_id="vid-123", file_unique_id="vid-u", width=720, height=1280, duration=15),
        caption="حتماً این کار رو انجام بدید",
        forward_from_chat={"id": OTHER_CHANNEL_ID, "type": "channel", "title": "کانال منبع"},
        forward_origin=MessageOriginChannel(
            date=1700000000,
            chat=Chat(id=OTHER_CHANNEL_ID, type="channel", title="کانال منبع"),
            message_id=42,
        ),
    )
    builder_text = admin.screen().text
    assert "ساخت پست" in builder_text
    assert t.CONTENT_VIDEO in builder_text
    assert t.CONTENT_FORWARDED.strip() in builder_text

    # Add a blue glass button and preview + send
    await admin.click(t.BTN_ADD)
    await admin.send("ورود به ربات 🚀")
    await admin.click_data(ChannelPostCB(action="color", arg="blue"))
    await admin.click_data(ChannelPostCB(action="target", arg="vpn"))

    await admin.click_data(ChannelPostCB(action="preview"))
    preview_copies = [m for m in _pick(admin, CopyMessage) if int(m.chat_id) == admin.user_id]
    assert len(preview_copies) == 1
    assert preview_copies[0].reply_markup.inline_keyboard[0][0].text == "ورود به ربات 🚀"

    await admin.click_data(ChannelPostCB(action="send"))
    assert "منتشر شد" in admin.screen().text

    posted = [m for m in _pick(admin, CopyMessage) if int(m.chat_id) == CHANNEL_ID]
    assert len(posted) == 1
    assert int(posted[0].from_chat_id) == admin.user_id
    btn = posted[0].reply_markup.inline_keyboard[0][0]
    assert btn.text == "ورود به ربات 🚀"
    assert btn.url == f"https://t.me/SpeedVipBot?start={deeplink.payload_for('vpn')}"
    assert btn.style == "primary"


async def test_forwarded_text_post_and_replace_content_clears_forward_flag(admin, app, mock_session):
    OTHER_CHANNEL_ID = -100555444333
    await _open(admin, app)
    await _pick_channel(admin)

    await admin.send_message_object(
        chat_id=admin.user_id,
        text="متن فوروارد شده از کانال دیگر",
        forward_from_chat={"id": OTHER_CHANNEL_ID, "type": "channel", "title": "منبع"},
    )
    assert t.CONTENT_TEXT in admin.screen().text
    assert t.CONTENT_FORWARDED.strip() in admin.screen().text

    # Add button, preview (uses CopyMessage), then edit content to a direct message (uses SendMessage)
    await admin.click(t.BTN_ADD)
    await admin.send("پشتیبانی")
    await admin.click_data(ChannelPostCB(action="color", arg="green"))
    await admin.click_data(ChannelPostCB(action="target", arg="_url"))
    await admin.send("https://t.me/SpeedVipBot")

    await admin.click(t.BTN_EDIT_CONTENT)
    await admin.send("متن جدید مستقیم")
    assert t.CONTENT_FORWARDED.strip() not in admin.screen().text

    await admin.click_data(ChannelPostCB(action="send"))
    posted = [m for m in _pick(admin, SendMessage) if m.chat_id == CHANNEL_ID]
    assert posted and posted[-1].text == "متن جدید مستقیم"
    assert posted[-1].reply_markup.inline_keyboard[0][0].url == "https://t.me/SpeedVipBot"


async def test_direct_video_gif_document_and_album_dedup_and_copy_fallback(admin, app, mock_session):
    from aiogram.exceptions import TelegramBadRequest

    await _open(admin, app)
    await _pick_channel(admin)

    # Direct video (with media_group_id duplicate) + button -> SendVideo
    await admin.send_message_object(
        chat_id=admin.user_id,
        video=Video(file_id="v1", file_unique_id="vu1", width=640, height=480, duration=10),
        caption="ویدیوی مستقیم",
        media_group_id="mg-1",
    )
    before_msgs = len(admin.session.requests)
    await admin.send_message_object(
        chat_id=admin.user_id,
        video=Video(file_id="v2", file_unique_id="vu2", width=640, height=480, duration=10),
        media_group_id="mg-1",
    )
    assert len(admin.session.requests) == before_msgs  # duplicate album item ignored

    await admin.click_data(ChannelPostCB(action="send"))
    videos = [m for m in _pick(admin, SendVideo) if int(m.chat_id) == CHANNEL_ID]
    assert videos and videos[-1].video == "v1" and videos[-1].caption == "ویدیوی مستقیم"

    # GIF / Animation + Document work too
    await _open(admin, app)
    await _pick_channel(admin)
    await admin.send_message_object(
        chat_id=admin.user_id,
        animation=Animation(file_id="gif-1", file_unique_id="gu1", width=320, height=240, duration=3),
        caption="گیف تست",
    )
    assert t.CONTENT_ANIMATION in admin.screen().text
    await admin.click(t.BTN_EDIT_CONTENT)
    await admin.send_document("doc-1", file_name="guide.pdf", caption="فایل تست")
    assert t.CONTENT_DOCUMENT in admin.screen().text
    await admin.click_data(ChannelPostCB(action="send"))
    docs = [m for m in _pick(admin, SendDocument) if int(m.chat_id) == CHANNEL_ID]
    assert docs and docs[-1].document == "doc-1" and docs[-1].caption == "فایل تست"

    # CopyMessage missing-source fallback sends video cleanly
    await _open(admin, app)
    await _pick_channel(admin)
    await admin.send_message_object(
        chat_id=admin.user_id,
        video=Video(file_id="v-fb", file_unique_id="vufb", width=640, height=480, duration=5),
        caption="کپشن فال‌بک",
        forward_from_chat={"id": -100111222333, "type": "channel", "title": "منبع"},
    )
    admin.session.fail_with[CopyMessage] = TelegramBadRequest(
        method=CopyMessage(chat_id=CHANNEL_ID, from_chat_id=admin.user_id, message_id=1),
        message="Bad Request: message to copy not found",
    )
    await admin.click_data(ChannelPostCB(action="send"))
    fallback_videos = [m for m in _pick(admin, SendVideo) if int(m.chat_id) == CHANNEL_ID]
    assert fallback_videos and fallback_videos[-1].video == "v-fb" and fallback_videos[-1].caption == "کپشن فال‌بک"


async def test_channel_post_rejects_empty_service_message_and_normalizes_tme_link(admin, app, mock_session):
    from app.handlers.admin.channel_post import _normalize_channel_ref

    assert _normalize_channel_ref("https://t.me/mytestchannel/123") == "@mytestchannel"
    assert _normalize_channel_ref("t.me/mytestchannel?start=1") == "@mytestchannel"
    assert _normalize_channel_ref("https://t.me/+invitehash") == "https://t.me/+invitehash"

    await _open(admin, app)
    await _pick_channel(admin)

    # Empty service message (no media, no text) -> CONTENT_EMPTY
    await admin.send_message_object(chat_id=admin.user_id, new_chat_title="renamed")
    assert t.CONTENT_EMPTY in admin.texts()[-1]
