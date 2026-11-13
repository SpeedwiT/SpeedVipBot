"""Settings backup: export the bot's configuration (settings, premium emojis, cards, ...) and restore it."""

from __future__ import annotations

import json

from aiogram.methods import SendDocument
from sqlalchemy import select

from app.db.models import Admin, ForceJoinChannel, PaymentCard, Tutorial
from app.keyboards.common import AdminCB
from app.services import config_backup
from app.services.settings import K
from app.texts import backup as t


async def _exported(mock_session) -> tuple[SendDocument, bytes]:
    request = [r for r in mock_session.requests if isinstance(r, SendDocument)][-1]
    return request, request.document.data


async def test_export_and_restore_on_a_fresh_bot(admin, app, bot, mock_session, session, session_factory):
    await app.settings.set(K.TOPUP_MIN, 70_000)
    await app.settings.set(K.CUBEPAY_TOKEN, "cube-secret")
    await app.settings.set(K.BOT_LOCKED, True)  # runtime state: never exported
    await app.emoji.upsert("💳", "5001")
    await app.emoji.upsert("🌍", "5002")
    session.add_all([
        PaymentCard(card_number="6037991234567890", holder_name="علی", bank_name="ملی"),
        ForceJoinChannel(chat_id=-1001, title="کانال", invite_link="https://t.me/x"),
        Tutorial(title="اتصال", text="راهنما", media_type="photo", file_id="AgAD"),
        Admin(user_id=4321),
    ])
    await session.commit()

    await admin.send("/start")
    await admin.click_data(AdminCB(section="backup"))
    await admin.click(t.BTN_CONFIG)
    screen = admin.screen().text
    assert "بکاپ تنظیمات و محصولات" in screen and "(<b>2</b> عدد)" in screen
    await admin.click(t.BTN_CONFIG_EXPORT)
    request, plain = await _exported(mock_session)
    assert request.document.filename.startswith("speedvipbot-settings-") and "ایموجی پریمیوم: 2" in request.caption
    data = json.loads(plain)
    assert data["settings"][K.TOPUP_MIN] == 70_000 and K.CUBEPAY_TOKEN not in data["settings"]
    assert K.BOT_LOCKED not in data["settings"]
    assert {e["custom_emoji_id"] for e in data["emojis"]} == {"5001", "5002"}

    await admin.click_data(AdminCB(section="backup"))
    await admin.click(t.BTN_CONFIG)
    await admin.click(t.BTN_CONFIG_EXPORT_SECRETS)
    _, raw = await _exported(mock_session)
    assert json.loads(raw)["settings"][K.CUBEPAY_TOKEN] == "cube-secret"

    # wipe everything, as on a newly installed bot
    for key in (K.TOPUP_MIN, K.CUBEPAY_TOKEN):
        await app.settings.reset(key)
    for emoji in await app.emoji.list():
        await session.delete(await session.get(type(emoji), emoji.id))
    for model in (PaymentCard, ForceJoinChannel, Tutorial, Admin):
        for row in (await session.execute(select(model))).scalars():
            await session.delete(row)
    await session.commit()
    await app.emoji.reload()

    # the same file from a different bot: file ids are not carried over
    other = json.loads(raw)
    other["bot_id"] = 999
    await admin.click_data(AdminCB(section="backup"))
    await admin.click(t.BTN_CONFIG)
    await admin.click(t.BTN_CONFIG_RESTORE)
    mock_session.files["bad"] = b"{}"
    await admin.send_document(file_id="bad", file_name="x.json")
    assert t.CONFIG_ERRORS["format"] in admin.screen().text
    mock_session.files["cfg"] = json.dumps(other).encode()
    await admin.send_document(file_id="cfg", file_name="settings.json")
    preview = admin.screen().text
    assert "ایموجی پریمیوم: <b>2</b>" in preview and t.CONFIG_PREVIEW_SECRETS in preview and "ربات دیگر" in preview
    await admin.click(t.BTN_CONFIG_APPLY)
    assert "بازگردانی انجام شد" in admin.screen().text

    assert await app.settings.get(K.TOPUP_MIN) == 70_000
    assert await app.settings.get(K.CUBEPAY_TOKEN) == "cube-secret"
    assert await app.settings.get(K.BOT_LOCKED) is True  # untouched by the restore
    assert {e.emoji: e.custom_emoji_id for e in await app.emoji.list()} == {"💳": "5001", "🌍": "5002"}
    async with session_factory() as s:
        assert (await s.execute(select(PaymentCard.card_number))).scalar_one() == "6037991234567890"
        assert (await s.execute(select(ForceJoinChannel.chat_id))).scalar_one() == -1001
        tutorial = (await s.execute(select(Tutorial))).scalar_one()
        assert tutorial.text == "راهنما" and tutorial.file_id is None
        assert (await s.execute(select(Admin.user_id))).scalar_one() == 4321

    # restoring again adds no duplicates
    applied = await config_backup.restore(app, other, bot.id)
    assert applied["cards"] == applied["force_join"] == applied["tutorials"] == applied["admins"] == 0


async def test_panel_admin_cannot_export_secrets_or_restore(admin, app, session):
    session.add(Admin(user_id=4321))
    await session.commit()
    app.invalidate_admins()
    panel_admin = admin.as_user(4321)
    await panel_admin.send("/start")
    await panel_admin.click_data(AdminCB(section="backup"))
    await panel_admin.click(t.BTN_CONFIG)
    labels = panel_admin.screen().labels()
    assert t.BTN_CONFIG_EXPORT in labels and t.BTN_CONFIG_EXPORT_SECRETS not in labels and t.BTN_CONFIG_RESTORE not in labels
    from app.keyboards.backup import BackupCB

    await panel_admin.click_data(BackupCB(action="cfgx", arg="s"))
    assert t.SUPER_ONLY in panel_admin.alerts()


async def test_creator_can_restore_settings_on_a_customer_bot(admin, app, session):
    """On a licensed (customer) bot the operator may hold a creator token instead of being in ADMIN_IDS;
    they must still be able to restore the settings backup."""
    from app.db.models import Admin
    from app.services import botlicense as bl

    session.add(Admin(user_id=7777))
    await session.commit()
    app.invalidate_admins()
    operator = admin.as_user(7777)
    await operator.send("/start")
    await operator.click_data(AdminCB(section="backup"))
    await operator.click(t.BTN_CONFIG)
    assert t.BTN_CONFIG_RESTORE not in operator.screen().labels()  # a plain panel admin cannot

    await app.settings.set(K.CREATOR_IDS, [7777])  # logged in as a creator
    assert await bl.is_creator(app, 7777)
    await operator.click_data(AdminCB(section="backup"))
    await operator.click(t.BTN_CONFIG)
    assert t.BTN_CONFIG_RESTORE in operator.screen().labels()


async def test_export_only_selected_sections(admin, app, session):
    from app.keyboards.backup import BackupCB

    await app.settings.set(K.TOPUP_MIN, 70_000)
    await app.emoji.upsert("💳", "5001")
    await admin.send("/start")
    await admin.click_data(AdminCB(section="backup"))
    await admin.click(t.BTN_CONFIG)
    # all sections selected by default
    assert any("ایموجی" in l and "✅" in l for l in admin.screen().labels())
    # untick settings and emojis
    await admin.click_data(BackupCB(action="cfgt", arg="settings"))
    await admin.click_data(BackupCB(action="cfgt", arg="emojis"))
    assert any("ایموجی" in l and "⬜️" in l for l in admin.screen().labels())
    await admin.click(t.BTN_CONFIG_EXPORT)
    request, raw = await _exported(mock_session_of(admin))
    data = json.loads(raw)
    assert data["settings"] == {} and data["emojis"] == []  # unticked sections are left out


def mock_session_of(client):
    return client.session


# ---- catalogue: back up one product kind and rebuild it on another bot ---------------------


async def _make_catalogue(session, app):
    from app.db.enums import ProductKind
    from app.db.models import DomainTld
    from tests.factories import make_category, make_panel, make_product

    panel = await make_panel(session, app, name="پنل آلمان")
    vpn_cat = await make_category(session, title="ویژه تانل", icon="💎", panel_id=panel.id, test_enabled=True)
    await make_product(session, ProductKind.VPN, title="۳۰ گیگ", price=120_000, data_gb=30, days=30,
                       category_id=vpn_cat.id, panel_id=panel.id)
    virtual_cat = await make_category(session, ProductKind.VIRTUAL, title="اشتراک‌ها", icon="🧩")
    await make_product(session, ProductKind.VIRTUAL, title="اسپاتیفای", price=250_000, days=30,
                       category_id=virtual_cat.id, description="یک ماهه")
    await make_product(session, ProductKind.VIRTUAL, title="یوتیوب پریمیوم", price=300_000, days=30,
                       category_id=virtual_cat.id, stock=5)
    await make_product(session, ProductKind.VPS, title="سرور ۴ گیگ", price=900_000,
                       specs={"cpu": "2 vCPU", "ram": "4 GB"})
    session.add(DomainTld(tld="ir", register_price=50_000, renew_price=50_000))
    await session.commit()
    return panel


async def test_back_up_only_one_product_kind(admin, app, session, mock_session):
    """The point of the picker: take the virtual products alone, without anything else."""
    from app.keyboards.backup import BackupCB

    await _make_catalogue(session, app)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="backup"))
    await admin.click(t.BTN_CONFIG)
    assert "خدمات مجازی (2)" in admin.screen().text

    await admin.click_data(BackupCB(action="cfgt", arg="*none"))
    await admin.click_data(BackupCB(action="cfgt", arg="products_virtual"))
    assert any("خدمات مجازی" in l and "✅" in l for l in admin.screen().labels())
    await admin.click(t.BTN_CONFIG_EXPORT)
    _, raw = await _exported(mock_session)
    data = json.loads(raw)

    assert [p["title"] for p in data["products_virtual"]] == ["اسپاتیفای", "یوتیوب پریمیوم"]
    assert data["products_vpn"] == [] and data["products_vps"] == [] and data["panels"] == []
    assert data["settings"] == {} and data["tlds"] == []
    # Each product carries its own category, so the kind restores on its own.
    assert data["products_virtual"][0]["category"]["title"] == "اشتراک‌ها"
    assert data["products_virtual"][1]["stock"] == 5


async def test_products_restore_on_another_bot(admin, app, bot, session, session_factory, mock_session):
    """Export the catalogue here, wipe it as on a fresh bot, restore: the shop is rebuilt."""
    from app.db.enums import ProductKind
    from app.db.models import Category, DomainTld, Panel, Product
    from app.keyboards.backup import BackupCB

    await _make_catalogue(session, app)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="backup"))
    await admin.click(t.BTN_CONFIG)
    await admin.click_data(BackupCB(action="cfgt", arg="*products"))
    await admin.click(t.BTN_CONFIG_EXPORT_SECRETS)  # with secrets, so the panel arrives usable
    _, raw = await _exported(mock_session)

    for model in (Product, Category, Panel, DomainTld):
        for row in (await session.execute(select(model))).scalars():
            await session.delete(row)
    await session.commit()

    other = json.loads(raw)
    other["bot_id"] = 999  # a different bot
    applied = await config_backup.restore(app, other, bot.id)
    assert applied["products_virtual"] == 2 and applied["products_vpn"] == 1 and applied["products_vps"] == 1
    assert applied["panels"] == 1 and applied["tlds"] == 1

    async with session_factory() as s:
        panel = (await s.execute(select(Panel))).scalar_one()
        assert panel.name == "پنل آلمان" and panel.is_active
        assert app.cipher.decrypt(panel.password_enc)  # usable straight away

        vpn = (await s.execute(select(Product).where(Product.kind == ProductKind.VPN.value))).scalar_one()
        category = await s.get(Category, vpn.category_id)
        assert category.title == "ویژه تانل" and category.test_enabled
        assert category.panel_id == panel.id and vpn.panel_id == panel.id

        virtual = list((await s.execute(
            select(Product).where(Product.kind == ProductKind.VIRTUAL.value).order_by(Product.title)
        )).scalars())
        assert {p.title for p in virtual} == {"اسپاتیفای", "یوتیوب پریمیوم"}
        assert len({p.category_id for p in virtual}) == 1  # one shared category, not one each

        vps = (await s.execute(select(Product).where(Product.kind == ProductKind.VPS.value))).scalar_one()
        assert vps.specs == {"cpu": "2 vCPU", "ram": "4 GB"} and vps.category_id is None

    # Restoring the same file again changes nothing.
    again = await config_backup.restore(app, other, bot.id)
    assert again["products_virtual"] == again["products_vpn"] == again["panels"] == again["tlds"] == 0


async def test_panels_without_secrets_arrive_switched_off(admin, app, bot, session, session_factory, mock_session):
    """A panel's password cannot leave the bot it was encrypted on, so an export without secrets
    must not hand the new bot a panel that looks ready and fails on the first sale."""
    from app.db.models import Category, Panel, Product
    from app.keyboards.backup import BackupCB

    await _make_catalogue(session, app)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="backup"))
    await admin.click(t.BTN_CONFIG)
    await admin.click_data(BackupCB(action="cfgt", arg="*products"))
    await admin.click(t.BTN_CONFIG_EXPORT)  # no secrets
    _, raw = await _exported(mock_session)
    data = json.loads(raw)
    assert "password" not in data["panels"][0]

    for model in (Product, Category, Panel):
        for row in (await session.execute(select(model))).scalars():
            await session.delete(row)
    await session.commit()

    data["bot_id"] = 999
    await config_backup.restore(app, data, bot.id)
    async with session_factory() as s:
        panel = (await s.execute(select(Panel))).scalar_one()
        assert panel.name == "پنل آلمان" and panel.base_url
        assert panel.is_active is False  # the admin has to enter the password first
