"""Tests for v3.0.0 features:
1. Virtual services instant delivery (all media types + download link + filehost auto-link helper).
2. Admin bot license resale relay (`relay_request` -> creator one-click approve -> `relay_status`).
3. Rich UI balanced table cell padding.
4. Version 3.0.0 check.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from aiogram.methods import SendVideo
from aiogram.types import InputRichBlockTable
from aiohttp.test_utils import TestClient, TestServer
from sqlalchemy import select

import app as app_pkg
from app.db.enums import ProductKind, ServiceStatus
from app.db.models import BotLicensePlan, Service
from app.keyboards.botlicense import VdCB
from app.services import botlicense as bl
from app.services import filehost, licserver
from app.services import virtual as vs
from app.services.settings import K
from app.texts import virtual as vt
from app.ui.rich import build_rich_message, kv_table, rich_html_to_plain_preview
from tests.conftest import ADMIN_ID, USER_ID
from tests.factories import make_category, make_product, make_user


def test_version_is_3_0_0():
    assert app_pkg.__version__ == "3.0.0"


def test_rich_table_cells_have_balanced_padding():
    rich = build_rich_message(kv_table([("💰 موجودی", "100,000 تومان")]))
    assert rich.blocks is not None
    tbl = next(b for b in rich.blocks if isinstance(b, InputRichBlockTable))
    assert tbl.is_bordered is True and tbl.is_striped is True and tbl.is_compact is False
    plain = rich_html_to_plain_preview(rich)
    assert "💰 موجودی: 100,000 تومان" in plain


async def test_virtual_instant_delivery_with_file_and_download_link(tg, admin, session, app):
    cat = await make_category(session, ProductKind.VIRTUAL, title="آموزش‌ها", icon="🎬")
    await make_product(
        session,
        ProductKind.VIRTUAL,
        title="پکیج ویدیویی",
        price=50_000,
        days=0,
        category_id=cat.id,
        specs={
            "delivery_mode": "instant",
            "delivery_file_id": "video-file-123",
            "delivery_file_kind": "video",
            "delivery_file_name": "course.mp4",
            "delivery_url": "https://files.catbox.moe/demo.mp4",
            "delivery_note": "سپاس از خرید شما!",
        },
    )
    await make_user(session, USER_ID, balance=100_000)

    await tg.send("/start")
    await tg.click(vt.BTN_VIRTUAL)
    await tg.click("آموزش‌ها")
    await tg.click("پکیج ویدیویی")
    assert vt.DELIVERY_INSTANT_BADGE in tg.screen().text

    await tg.click(vt.BTN_VS_BUY)
    await tg.click(vt.BTN_VS_PAY)

    service = (await session.execute(select(Service))).scalar_one()
    assert service.status == ServiceStatus.ACTIVE.value
    msgs = tg.session.chat_messages(USER_ID)
    confirm = next(m for m in msgs if "آنی تحویل شد" in (m.text or ""))
    assert any(b.url == "https://files.catbox.moe/demo.mp4" for b in confirm.buttons())
    videos = tg.sent(SendVideo, chat_id=USER_ID)
    assert videos and videos[-1].video == "video-file-123"


async def test_filehost_upload_catbox_and_fallback():
    class _FakeResp:
        def __init__(self, status: int, body: str):
            self.status = status
            self._body = body

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def text(self):
            return self._body

        async def json(self):
            return json.loads(self._body)

    class _FakeHttp:
        def __init__(self, responses):
            self._responses = responses

        def post(self, url, **kwargs):
            return self._responses[url]

        def get(self, url, **kwargs):
            return self._responses[url]

    # 1. Catbox primary succeeds
    http1 = _FakeHttp({"https://catbox.moe/user/api.php": _FakeResp(200, "https://files.catbox.moe/abc123.zip")})
    url, provider = await filehost.upload_bytes(http1, "test.zip", b"hello")
    assert url == "https://files.catbox.moe/abc123.zip" and provider == "catbox.moe"

    # 2. Catbox fails -> falls back to 0x0.st
    http2 = _FakeHttp({
        "https://catbox.moe/user/api.php": _FakeResp(500, "err"),
        "https://0x0.st": _FakeResp(200, "https://0x0.st/XYZ.zip\n"),
    })
    url2, provider2 = await filehost.upload_bytes(http2, "test.zip", b"hello")
    assert url2 == "https://0x0.st/XYZ.zip" and provider2 == "0x0.st"


async def test_relay_endpoints_and_creator_one_click_issue(admin, session, app):
    # Creator issues a license for a downstream admin bot
    admin_bot_id = 987654321
    await app.settings.set(K.SUPPORT_USERNAME, "@CreatorOwner")
    session.add(BotLicensePlan(title="ماهانه", days=30, price=250_000, is_active=True))
    reseller_lic = await bl.issue(app, session, bot_id=admin_bot_id, days=30, deadline_days=7, admin_id=ADMIN_ID)
    reseller_lic.bound_bot_id = admin_bot_id
    await session.commit()

    notified = []

    class _FakeBot:
        async def send_message(self, chat_id, text, reply_markup=None):
            notified.append((chat_id, text, reply_markup))

    server = TestServer(licserver.create_web_app(app, "CreatorBot", bot=_FakeBot()))
    async with TestClient(server) as client:
        # 1. Downstream admin sends relay request
        r1 = await client.post("/api/v1/relay_request", json={
            "code": reseller_lic.code,
            "bot_id": admin_bot_id,
            "bot_username": "ResellerBot",
            "order_id": 77,
            "days": 30,
            "customer_id": USER_ID,
            "customer_name": "Ali",
            "customer_paid": 400_000,
        })
        d1 = await r1.json()
        assert r1.status == 200 and d1["ok"] is True
        assert d1["status"] == "awaiting_payment" and d1["amount"] == 250_000
        assert d1["payment_info"] == "@CreatorOwner"
        req_id = d1["request_id"]
        assert notified and notified[0][0] == ADMIN_ID and f"#{req_id}" in notified[0][1]

        # 2. Wrong bot cannot inspect the request
        r_wrong = await client.post("/api/v1/relay_status", json={
            "code": reseller_lic.code,
            "bot_id": 111222333,
            "request_id": req_id,
        })
        assert r_wrong.status != 200

        # 3. Creator opens vendor panel -> sees pending relay -> approves with ONE click
        await admin.send("/admin")
        await admin.click_data(VdCB(action="relays"))
        assert f"#{req_id}" in admin.screen().text
        await admin.click_data(VdCB(action="relay_ok", id=req_id))
        assert "تایید شد و لایسنس صادر گردید" in admin.screen().text

        # 4. Downstream admin polls status -> gets signed SVL-... code
        r2 = await client.post("/api/v1/relay_status", json={
            "code": reseller_lic.code,
            "bot_id": admin_bot_id,
            "request_id": req_id,
        })
        d2 = await r2.json()
        assert r2.status == 200 and d2["ok"] is True
        assert d2["status"] == "issued"
        assert d2["license_code"].startswith("SVL-")
        assert bl.parse_license(d2["license_code"]).days == 30


async def test_downstream_admin_resell_license_panel_and_purchase(config, session_factory, redis, queue, session):
    """On a non-vendor bot (no LICENSE_SIGNING_KEY), the admin can manage resale plans and
    receive customer orders with the «ارسال به سازنده» button."""
    from aiogram.fsm.storage.memory import MemoryStorage
    from app.bot_setup import create_bot, create_dispatcher
    from app.core.context import build_app
    from app.handlers import get_routers
    from app.keyboards.botlicense import BlRelayCB
    from app.texts import botlicense as bt
    from tests.tg import MockSession, TgClient

    for r in get_routers():
        r._parent_router = None
    cust_app = build_app(config.model_copy(update={"license_signing_key": None}), session_factory, redis, queue)
    try:
        # Activate a license so the downstream bot isn't gated by the license check
        from datetime import datetime, timedelta, timezone
        from app.db.models import BotLicenseActivation

        now = datetime.now(timezone.utc)
        session.add(
            BotLicenseActivation(
                nonce=999001,
                code="SVL-TEST-RESELLER",
                days=365,
                activated_at=now,
                starts_at=now,
                expires_at=now + timedelta(days=365),
                activated_by=ADMIN_ID,
                revoked=False,
            )
        )
        await make_user(session, USER_ID, balance=600_000)
        await session.commit()

        ms = MockSession()
        dp = create_dispatcher(cust_app, MemoryStorage(), throttle=False)
        bot = create_bot(cust_app, session=ms)
        cadmin = TgClient(dp, bot, ms, user_id=ADMIN_ID, first_name="Admin", username="boss")
        ctg = cadmin.as_user(USER_ID, first_name="Buyer", username="buyer")

        # 1. Admin sees "فروش لایسنس ربات 🤖" and creates a plan
        await cadmin.send("/admin")
        assert "فروش لایسنس ربات 🤖" in cadmin.screen().labels()
        await cadmin.click("فروش لایسنس ربات")
        await cadmin.click("پلن‌های فروش")
        await cadmin.click("افزودن پلن جدید")
        await cadmin.send("لایسنس یک ماهه")
        await cadmin.send("30")
        await cadmin.send("450000")
        await cadmin.click("تایید و ذخیره")
        assert "لایسنس یک ماهه" in " ".join(cadmin.screen().labels())

        # 2. Customer sees "خرید ربات" on main menu and pays
        await ctg.send("/start")
        assert bt.BTN_SHOP_MENU in ctg.screen().labels()
        await ctg.click(bt.BTN_SHOP_MENU)
        await ctg.click("لایسنس یک ماهه")
        await ctg.click(bt.BTN_SHOP_PAY)
        assert "سفارش لایسنس ربات شما ثبت شد" in ctg.screen().text

        # 3. Admin was notified with "📤 ارسال به سازنده" and sees order in reseller panel
        admin_msgs = ms.chat_messages(ADMIN_ID)
        assert any(
            any(isinstance(b.callback_data, str) and b.callback_data.startswith("blr:send:") for b in m.buttons())
            for m in admin_msgs
        )
        await cadmin.send("/admin")
        await cadmin.click("فروش لایسنس ربات")
        await cadmin.click("سفارش‌های مشتریان")
        assert "ارسال #" in " ".join(cadmin.screen().labels())
    finally:
        await cust_app.close()
