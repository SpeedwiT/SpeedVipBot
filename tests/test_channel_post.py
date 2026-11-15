"""Channel-post composer: build a post with glass buttons and send it to a channel, and the
deep-link that a channel button opens in the bot."""

from __future__ import annotations

from aiogram.methods import SendMessage, SendPhoto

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
