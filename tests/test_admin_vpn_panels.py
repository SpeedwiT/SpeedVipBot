"""Admin VPN panels (feature B3): add-panel FSM with connect & fetch, inbound selection, secrets,
detail / test / edit / toggle / delete, and the panel status screens. Panel APIs are faked."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any

import pytest
from aiogram.fsm.storage.base import StorageKey
from aiogram.methods import DeleteMessage
from sqlalchemy import select

from app.db.enums import PanelType, ProductKind, ServiceStatus
from app.db.models import Category, Panel, VpnAccount
from app.handlers.admin import panels as panels_module
from app.keyboards.admin_vpn import AvPanelCB, AvPanelFormCB
from app.keyboards.common import AdminCB
from app.services.panels.base import InboundInfo, PanelClient, PanelError, PanelStatus
from app.services.settings import K
from app.texts import admin_vpn as t
from app.texts import common
from app.ui.buttons import MAX_LABEL
from tests.factories import make_category, make_panel, make_service, make_user

GiB = 1024**3


@dataclass
class FakePanels:
    """Behaviour of the fake panel API, per panel base_url (or the default)."""

    inbounds: list[InboundInfo] = field(default_factory=list)
    fail: dict[str, Exception] = field(default_factory=dict)  # base_url -> error on test_connection
    status: dict[str, PanelStatus] = field(default_factory=dict)  # base_url -> status
    status_fail: dict[str, Exception] = field(default_factory=dict)
    status_delay: float = 0.0
    seen: list[dict[str, Any]] = field(default_factory=list)  # panels the client was built for


class FakeClient(PanelClient):
    def __init__(self, panel: Panel, app: Any, fake: FakePanels) -> None:
        super().__init__(panel, app)
        self.fake = fake
        fake.seen.append(
            {
                "id": panel.id,
                "base_url": panel.base_url,
                "username": panel.username,
                "password": app.cipher.decrypt(panel.password_enc),
                "token": app.cipher.decrypt(panel.api_token_enc) if panel.api_token_enc else None,
                "options": dict(panel.options or {}),
            }
        )

    async def test_connection(self) -> None:
        error = self.fake.fail.get(self.panel.base_url)
        if error is not None:
            raise error

    async def list_inbounds(self) -> list[InboundInfo]:
        return list(self.fake.inbounds)

    async def system_status(self) -> PanelStatus:
        if self.fake.status_delay:
            await asyncio.sleep(self.fake.status_delay)
        error = self.fake.status_fail.get(self.panel.base_url)
        if error is not None:
            raise error
        return self.fake.status.get(self.panel.base_url, PanelStatus())

    async def create_user(self, spec):  # pragma: no cover - not used here
        raise NotImplementedError

    async def get_user(self, username, panel_ref=None):  # pragma: no cover
        raise NotImplementedError

    async def renew_user(self, username, **kwargs):  # pragma: no cover
        raise NotImplementedError

    async def delete_user(self, username, panel_ref=None):  # pragma: no cover
        raise NotImplementedError


@pytest.fixture
def fake(monkeypatch) -> FakePanels:
    state = FakePanels()
    monkeypatch.setattr(panels_module, "get_client", lambda panel, app: FakeClient(panel, app, state))
    return state


def deleted_user_messages(requests) -> list[int]:
    """Ids of messages typed by the admin that the bot deleted (bot message ids start at 1000)."""
    return [r.message_id for r in requests if isinstance(r, DeleteMessage) and r.message_id < 1000]


async def fsm_data(admin) -> dict[str, Any]:
    key = StorageKey(bot_id=admin.bot.id, chat_id=admin.user_id, user_id=admin.user_id)
    return await admin.dp.storage.get_data(key)


async def fsm_state(admin) -> str | None:
    key = StorageKey(bot_id=admin.bot.id, chat_id=admin.user_id, user_id=admin.user_id)
    return await admin.dp.storage.get_state(key)


async def start_add(admin, name: str, type_label: str, url: str, username: str = "admin", password: str = "S3cret!pass"):
    await admin.click_data(AdminCB(section="panels"))
    await admin.click(t.BTN_PANEL_ADD)
    await admin.send(name)
    await admin.click(type_label)
    await admin.send(url)
    await admin.send(username)
    return await admin.send(password)


async def only_panel(session) -> Panel:
    session.expire_all()
    rows = (await session.execute(select(Panel))).scalars().all()
    assert len(rows) == 1
    return rows[0]


# ---------------------------------------------------------------- pure helpers


def test_normalize_url():
    norm = panels_module.normalize_url
    assert norm("https://panel.example.com:8000/") == "https://panel.example.com:8000"
    assert norm("HTTPS://panel.example.com:8000/dashboard/#/", PanelType.MARZBAN.value) == "https://panel.example.com:8000"
    assert norm("https://sub.example.com/dashboard/") == "https://sub.example.com/dashboard"  # sub URLs kept as-is
    assert norm("https://p.example.com/dashboard/login", PanelType.MARZBAN.value) == "https://p.example.com"
    assert norm("https://1.2.3.4:2053/AbCd/panel/inbounds", PanelType.XUI.value) == "https://1.2.3.4:2053/AbCd"
    assert norm("https://1.2.3.4:2053/AbCd/login/", PanelType.XUI.value) == "https://1.2.3.4:2053/AbCd"
    assert norm("https://1.2.3.4:2053/AbCd", PanelType.XUI.value) == "https://1.2.3.4:2053/AbCd"
    assert norm("https://۱.۲.۳.۴:۲۰۵۳/x") == "https://1.2.3.4:2053/x"
    for bad in ("panel.example.com", "ftp://x.com", "https://", "https://a b.com", "https://x.com:99999", "https://u:p@x.com", "", None):
        assert norm(bad) is None, bad


def test_build_options():
    items = [
        {"id": "1", "name": "VLESS", "protocol": "vless", "port": 443},
        {"id": "2", "name": "VMess", "protocol": "vmess", "port": 80},
        {"id": "3", "name": "Trojan", "protocol": "trojan", "port": 8443},
    ]
    xui = panels_module.build_options(PanelType.XUI.value, False, items, [2, 0], [])
    assert xui == {"verify_ssl": False, "inbound_ids": [1, 3], "inbound_labels": {"1": "VLESS", "3": "Trojan"}}
    assert panels_module.build_options(PanelType.XUI.value, True, [], [], [7, 5])["inbound_ids"] == [7, 5]
    marz = panels_module.build_options(PanelType.MARZBAN.value, True, items, [0, 1], [], base={"inbounds": {"x": ["y"]}, "keep": 1})
    assert marz == {"verify_ssl": True, "inbounds": {"vless": ["1"], "vmess": ["2"]}, "keep": 1}
    assert panels_module.build_options(PanelType.MARZBAN.value, True, items, [], []) == {"verify_ssl": True}
    pg = panels_module.build_options(PanelType.PASARGUARD.value, True, items, [1], [])
    assert pg["group_ids"] == [2] and pg["inbound_labels"] == {"2": "VMess"}


def test_status_formatting_helpers():
    assert panels_module._bar(32) == "▰▰▰▱▱▱▱▱▱▱ 32%"
    assert panels_module._bar(150).startswith("▰" * 10)
    assert panels_module._bar(None) == t.UNKNOWN
    assert panels_module._human_bytes(2 * GiB) == "2.00 GB"
    assert panels_module._human_bytes(512) == "512 B"
    assert panels_module._uptime(3 * 86400 + 4 * 3600 + 60) == "3 روز و 4 ساعت"
    assert panels_module._uptime(5 * 60) == "5 دقیقه"


def test_button_labels_fit():
    for name in dir(t):
        if name.startswith("BTN_"):
            value = getattr(t, name)
            assert isinstance(value, str) and len(value) <= MAX_LABEL, name


# ---------------------------------------------------------------- add panel FSM


async def test_add_marzban_panel_full_flow(admin, session, app, fake):
    fake.inbounds = [
        InboundInfo("VLESS TCP", "VLESS TCP", "vless", 443),
        InboundInfo("VMess WS", "VMess WS", "vmess", 8080),
    ]
    await admin.click_data(AdminCB(section="panels"))
    assert "هنوز هیچ پنلی" in admin.screen().text
    await admin.click(t.BTN_PANEL_ADD)
    assert "مرحله 1 از 9" in admin.screen().text
    assert common.BTN_CANCEL in admin.screen().labels()

    await admin.send("x" * 40)
    assert t.ERR_NAME in admin.screen().text
    await admin.send("آلمان 1")
    assert "مرحله 2 از 9" in admin.screen().text
    await admin.send("Marzban")  # typed instead of clicking
    assert t.USE_BUTTONS in admin.screen().text
    await admin.click(t.BTN_TYPE_MARZBAN)

    await admin.send("panel.example.com")
    assert "آدرس معتبر نیست" in admin.screen().text
    await admin.send("ftp://panel.example.com")
    assert "آدرس معتبر نیست" in admin.screen().text
    await admin.send("https://panel.example.com:8000/dashboard/")
    assert "https://panel.example.com:8000</code>" in admin.screen().text  # normalized, shown back
    await admin.send("admin")

    requests = await admin.send("S3cret!pass")
    assert deleted_user_messages(requests), "the password message must be deleted"
    assert "مرحله 6 از 9" in admin.screen().text
    data = await fsm_data(admin)
    assert "S3cret!pass" not in str(data) and app.cipher.decrypt(data["password_enc"]) == "S3cret!pass"
    assert common.BTN_SKIP in admin.screen().labels()

    requests = await admin.send("tok-123")
    assert deleted_user_messages(requests), "the API token message must be deleted"
    assert "tok-123" not in str(await fsm_data(admin))

    await admin.send("not a url")
    assert "آدرس معتبر نیست" in admin.screen().text
    await admin.send("https://sub.example.com/sub/")
    assert "بررسی گواهی SSL" in admin.screen().text
    await admin.click(t.BTN_SSL_OFF)

    # connected and fetched: inbound toggles
    screen = admin.screen()
    assert "اتصال به پنل برقرار شد" in screen.text and "2 اینباند" in screen.text
    assert fake.seen[-1]["password"] == "S3cret!pass" and fake.seen[-1]["options"] == {"verify_ssl": False}
    assert fake.seen[-1]["id"] is not None and fake.seen[-1]["id"] < 0  # transient panel
    await admin.click("VMess WS")
    vmess = admin.screen().find("VMess WS")
    assert vmess.style == "success" and "✅" in vmess.text
    await admin.click(t.BTN_INBOUNDS_DONE)

    summary = admin.screen().text
    assert "تأیید اطلاعات پنل" in summary
    assert "S3cret" not in summary and "tok-123" not in summary
    assert t.SECRET_HIDDEN in summary and "VMess WS" in summary and t.TESTED_OK in summary
    assert "https://sub.example.com/sub</code>" in summary
    await admin.click(t.BTN_SAVE_PANEL)

    assert "ذخیره شد" in admin.screen().text
    assert t.BTN_PANEL_TEST in admin.screen().labels()
    panel = await only_panel(session)
    assert panel.name == "آلمان 1" and panel.type == PanelType.MARZBAN.value
    assert panel.base_url == "https://panel.example.com:8000" and panel.username == "admin"
    assert panel.password_enc != "S3cret!pass" and app.cipher.decrypt(panel.password_enc) == "S3cret!pass"
    assert app.cipher.decrypt(panel.api_token_enc) == "tok-123"
    assert panel.sub_url == "https://sub.example.com/sub"
    assert panel.options == {"verify_ssl": False, "inbounds": {"vmess": ["VMess WS"]}}
    assert panel.is_active
    assert await fsm_state(admin) is None
    assert all("S3cret!pass" not in text for text in admin.texts())

    # double click on the (now gone) save button does not create a second panel
    await admin.click_data(AvPanelFormCB(action="save"))
    assert len((await session.execute(select(Panel))).scalars().all()) == 1


async def test_add_xui_panel_inbound_toggle_selection(admin, session, fake):
    fake.inbounds = [
        InboundInfo("1", "VLESS Reality", "vless", 443),
        InboundInfo("2", "Trojan", "trojan", 8443),
        InboundInfo("3", "SS", "shadowsocks", 1080),
    ]
    await start_add(admin, "HM", t.BTN_TYPE_XUI, "https://1.2.3.4:2053/AbCd/panel/inbounds")
    await admin.click(common.BTN_SKIP)  # token
    assert "به‌طور خودکار از تنظیمات اشتراک" in admin.screen().text  # 3x-ui sub URL hint
    await admin.click(common.BTN_SKIP)  # sub URL
    await admin.click(t.BTN_SSL_ON)
    assert "3 اینباند" in admin.screen().text
    await admin.click(t.BTN_INBOUNDS_DONE)
    assert t.ERR_SELECT_ONE in admin.alerts()
    await admin.click("VLESS Reality")
    await admin.click("SS · shadowsocks")
    await admin.click("Trojan")
    await admin.click("Trojan")  # toggled off again
    assert "انتخاب‌شده: <b>VLESS Reality" in admin.screen().text
    await admin.click(t.BTN_SELECT_ALL)
    assert all("✅" in b.text for b in admin.screen().buttons() if "·" in b.text)
    await admin.click(t.BTN_SELECT_NONE)
    await admin.click("VLESS Reality")
    await admin.click("SS · shadowsocks")
    await admin.click(t.BTN_INBOUNDS_DONE)
    assert "VLESS Reality" in admin.screen().text
    await admin.click(t.BTN_SAVE_PANEL)
    panel = await only_panel(session)
    assert panel.base_url == "https://1.2.3.4:2053/AbCd"
    assert panel.options["inbound_ids"] == [1, 3] and panel.options["verify_ssl"] is True
    assert panel.api_token_enc is None and panel.sub_url is None
    # detail shows the inbound names
    await admin.click(t.BTN_PANEL_VIEW)
    assert "VLESS Reality (#1)" in admin.screen().text


async def test_add_hmpanel_skips_api_token_and_needs_inbounds(admin, session, fake):
    fake.inbounds = [
        InboundInfo("cm1inbound000de", "DE-1 - Germany Reality", "vless", 443),
        InboundInfo("cm2inbound000nl", "NL-1 - Trojan", "trojan", 8443),
    ]
    await start_add(admin, "HMPanel main", t.BTN_TYPE_HMPANEL, "https://hm.example.com/login")
    screen = admin.screen()  # HMPanel has no API key: straight to the (optional) Sub URL question
    assert "لینک اشتراک خودِ HMPanel" in screen.text and "توکن" not in screen.text
    await admin.click(common.BTN_SKIP)  # sub URL
    await admin.click(t.BTN_SSL_ON)
    await admin.click(t.BTN_INBOUNDS_DONE)
    assert t.ERR_SELECT_ONE in admin.alerts()  # at least one inbound
    await admin.click("DE-1 - Germany Reality")
    await admin.click(t.BTN_INBOUNDS_DONE)
    await admin.click(t.BTN_SAVE_PANEL)
    panel = await only_panel(session)
    assert panel.type == "hmpanel" and panel.base_url == "https://hm.example.com"
    assert panel.options["inbound_ids"] == ["cm1inbound000de"] and panel.api_token_enc is None
    await admin.click(t.BTN_PANEL_VIEW)
    assert "HMPanel" in admin.screen().text and "DE-1 - Germany Reality" in admin.screen().text


async def test_hmpanel_connect_failure_only_offers_retry(admin, session, fake):
    url = "https://hm2.example.com"
    fake.fail[url] = PanelError("login failed: Invalid credentials")
    await start_add(admin, "HM2", t.BTN_TYPE_HMPANEL, url)
    await admin.click(common.BTN_SKIP)  # sub URL
    await admin.click(t.BTN_SSL_ON)
    screen = admin.screen()
    assert "Invalid credentials" in screen.text and "نام کاربری و رمز عبور HMPanel" in screen.text
    assert t.BTN_SAVE_WITHOUT_TEST not in screen.labels() and t.BTN_MANUAL_INBOUND not in screen.labels()
    assert t.BTN_RETRY in screen.labels()


async def test_connect_failure_retry_and_save_without_test(admin, session, fake):
    url = "http://10.0.0.1:8000"
    fake.fail[url] = PanelError("login failed: 401")
    await start_add(admin, "Marz", t.BTN_TYPE_MARZBAN, url)
    await admin.click(common.BTN_SKIP)
    await admin.click(common.BTN_SKIP)  # http:// -> no SSL question, connects directly
    screen = admin.screen()
    assert "اتصال به پنل ناموفق بود" in screen.text and "login failed: 401" in screen.text
    assert t.BTN_SAVE_WITHOUT_TEST in screen.labels() and t.BTN_MANUAL_INBOUND not in screen.labels()
    await admin.click(t.BTN_RETRY)
    assert "ناموفق" in admin.screen().text
    await admin.send("hello")  # typed text on a button step: screen shown again
    assert "ناموفق" in admin.screen().text
    await admin.click(t.BTN_SAVE_WITHOUT_TEST)
    summary = admin.screen().text
    assert t.TESTED_NO in summary and t.ALL_INBOUNDS in summary
    await admin.click(t.BTN_SAVE_PANEL)
    panel = await only_panel(session)
    assert panel.options == {"verify_ssl": True}


async def test_connect_failure_then_retry_success(admin, session, fake):
    url = "https://pg.example.com"
    fake.fail[url] = RuntimeError("boom")
    fake.inbounds = [InboundInfo("4", "Group A"), InboundInfo("9", "Group B")]
    await start_add(admin, "PG", t.BTN_TYPE_PASARGUARD, url)
    await admin.click(common.BTN_SKIP)
    await admin.click(common.BTN_SKIP)
    await admin.click(t.BTN_SSL_ON)
    assert "RuntimeError: boom" in admin.screen().text
    del fake.fail[url]
    await admin.click(t.BTN_RETRY)
    assert "2 گروه" in admin.screen().text
    await admin.click("Group B")
    await admin.click(t.BTN_INBOUNDS_DONE)
    await admin.click(t.BTN_SAVE_PANEL)
    panel = await only_panel(session)
    assert panel.options["group_ids"] == [9]


async def test_xui_failure_manual_inbound_ids(admin, session, fake):
    url = "https://x.example.com:2053/base"
    fake.fail[url] = PanelError("timeout")
    await start_add(admin, "XUI", t.BTN_TYPE_XUI, url)
    await admin.click(common.BTN_SKIP)
    await admin.click(common.BTN_SKIP)
    await admin.click(t.BTN_SSL_OFF)
    assert t.BTN_SAVE_WITHOUT_TEST not in admin.screen().labels()
    await admin.click(t.BTN_MANUAL_INBOUND)
    await admin.send("abc")
    assert t.ERR_INBOUND_ID in admin.screen().text
    await admin.send("0")
    assert t.ERR_INBOUND_ID in admin.screen().text
    await admin.send("۵")
    assert "شناسه <b>5</b> اضافه شد" in admin.screen().text
    await admin.send("6")  # typed on the buttons step
    assert t.USE_BUTTONS in admin.screen().text
    await admin.click(t.BTN_ADD_ANOTHER_ID)
    await admin.send("5")
    assert t.ERR_INBOUND_DUP in admin.screen().text
    await admin.send("7")
    await admin.click(t.BTN_FINISH)
    summary = admin.screen().text
    assert "#5، #7" in summary and t.TESTED_NO in summary
    await admin.click(t.BTN_SAVE_PANEL)
    panel = await only_panel(session)
    assert panel.options == {"verify_ssl": False, "inbound_ids": [5, 7]}


async def test_xui_panel_without_inbounds(admin, session, fake):
    await start_add(admin, "Empty", t.BTN_TYPE_XUI, "https://e.example.com/p")
    await admin.click(common.BTN_SKIP)
    await admin.click(common.BTN_SKIP)
    await admin.click(t.BTN_SSL_ON)
    assert "هیچ اینباندی روی پنل پیدا نشد" in admin.screen().text
    fake.inbounds = [InboundInfo("12", "New one", "vless", 443)]
    await admin.click(t.BTN_REFETCH)
    assert "1 اینباند" in admin.screen().text
    assert "✅" in admin.screen().find("New one").text  # a single inbound is pre-selected
    await admin.click(t.BTN_INBOUNDS_DONE)
    await admin.click(t.BTN_SAVE_PANEL)
    assert (await only_panel(session)).options["inbound_ids"] == [12]


async def test_add_panel_validation_and_cancel(admin, session, fake):
    await admin.click_data(AdminCB(section="panels"))
    await admin.click(t.BTN_PANEL_ADD)
    await admin.send("bad\nname")
    assert t.ERR_NAME in admin.screen().text
    await admin.send("Main")
    await admin.click(t.BTN_TYPE_MARZBAN)
    await admin.send("https://ok.example.com")
    await admin.send("a" * 200)
    assert t.ERR_USERNAME in admin.screen().text
    await admin.send("root")
    requests = await admin.send("pass\nword")  # invalid password is deleted too
    assert deleted_user_messages(requests) and t.ERR_PASSWORD in admin.screen().text
    requests = await admin.send("pw")
    requests = await admin.send("has space token")
    assert deleted_user_messages(requests) and t.ERR_TOKEN in admin.screen().text
    await admin.click(common.BTN_CANCEL)
    assert common.CANCELLED in admin.alerts()
    assert t.PANELS_TITLE in admin.screen().text
    assert await fsm_state(admin) is None
    assert (await session.execute(select(Panel))).scalars().all() == []


async def test_duplicate_panel_name_rejected(admin, session, app, fake):
    await make_panel(session, app, name="Main")
    await admin.click_data(AdminCB(section="panels"))
    await admin.click(t.BTN_PANEL_ADD)
    await admin.send("main")
    assert t.ERR_NAME_TAKEN in admin.screen().text
    await admin.send("Second")
    assert "مرحله 2 از 9" in admin.screen().text


async def test_command_during_form_is_not_taken_as_answer(admin, session, fake):
    await admin.click_data(AdminCB(section="panels"))
    await admin.click(t.BTN_PANEL_ADD)
    await admin.send("/start")
    assert (await session.execute(select(Panel))).scalars().all() == []
    assert await fsm_state(admin) is None  # /start reset the form
    assert common.BTN_ADMIN in admin.screen().labels()


# ---------------------------------------------------------------- list / detail / test / toggle / delete


async def test_panel_list_and_detail(admin, session, app, fake):
    panel = await make_panel(session, app, name="DE-1", options={"verify_ssl": False})
    await make_panel(session, app, name="NL", type=PanelType.XUI.value, is_active=False, options={"inbound_ids": [2]})
    await make_user(session, 7001)
    service = await make_service(session, 7001, ProductKind.VPN, status=ServiceStatus.ACTIVE)
    session.add(VpnAccount(service_id=service.id, panel_id=panel.id, username="ali12"))
    old = await make_service(session, 7001, ProductKind.VPN, status=ServiceStatus.EXPIRED)
    session.add(VpnAccount(service_id=old.id, panel_id=panel.id, username="old1"))
    await session.commit()
    await make_category(session, title="Tunnel", panel_id=panel.id)

    await admin.click_data(AdminCB(section="panels"))
    labels = admin.screen().labels()
    assert any("DE-1 — Marzban" in label and label.endswith("✅") for label in labels)
    assert any("NL — 3x-ui" in label and label.endswith("⛔️") for label in labels)
    assert t.BTN_PANELS_STATUS in labels and t.BTN_PANEL_ADD in labels
    styles = {b.text: b.style for b in admin.screen().buttons()}
    assert styles[t.BTN_PANEL_ADD] == "success" and styles[common.BTN_BACK] == "danger"

    await admin.click("DE-1")
    text = admin.screen().text
    assert "Marzban" in text and "https://panel.example.com" in text and "<code>admin</code>" in text
    assert "<b>1</b> فعال از 2" in text and t.SSL_OFF in text and t.ALL_INBOUNDS in text
    assert "دسته‌بندی‌های متصل: 1" in text
    styles = {b.text: b.style for b in admin.screen().buttons()}
    assert styles[t.BTN_DISABLE] == "danger" and styles[t.BTN_DELETE] == "danger"
    assert styles[t.BTN_PANEL_TEST] == "primary"

    await admin.click_data(AvPanelCB(action="view", id=9999))
    assert common.NOT_FOUND in admin.alerts()


async def test_test_connection_success_and_failure(admin, session, app, fake):
    panel = await make_panel(session, app, name="DE", base_url="https://de.example.com")
    await admin.click_data(AvPanelCB(action="view", id=panel.id))
    await admin.click(t.BTN_PANEL_TEST)
    assert "اتصال به پنل «DE» برقرار است" in admin.screen().text
    assert fake.seen[-1]["password"] == "secret"
    fake.fail["https://de.example.com"] = PanelError("HTTP 502 from panel")
    await admin.click(t.BTN_RETRY)
    text = admin.screen().text
    assert "ناموفق" in text and "HTTP 502 from panel" in text
    assert t.BTN_PANEL_EDIT in admin.screen().labels()
    await admin.click(common.BTN_BACK)
    assert "🖧 <b>DE</b>" in admin.screen().text


async def test_unreachable_client_module_is_handled(admin, session, app, monkeypatch):
    def broken(panel, app):
        raise ModuleNotFoundError("No module named 'app.services.panels.marzban'")

    monkeypatch.setattr(panels_module, "get_client", broken)
    panel = await make_panel(session, app, name="DE")
    await admin.click_data(AvPanelCB(action="test", id=panel.id))
    assert "ModuleNotFoundError" in admin.screen().text


async def test_toggle_and_ssl(admin, session, app, fake):
    panel = await make_panel(session, app, name="DE")
    await admin.click_data(AvPanelCB(action="view", id=panel.id))
    await admin.click(t.BTN_DISABLE)
    assert t.PANEL_DISABLED in admin.alerts()
    await session.refresh(panel)
    assert panel.is_active is False
    assert admin.screen().find(t.BTN_ENABLE).style == "primary"
    await admin.click(t.BTN_ENABLE)
    await session.refresh(panel)
    assert panel.is_active is True

    await admin.click(t.BTN_PANEL_EDIT)
    await admin.click(t.BTN_F_SSL_ON)
    await session.refresh(panel)
    assert panel.options["verify_ssl"] is False
    assert t.BTN_F_SSL_OFF in admin.screen().labels()


async def test_delete_guards(admin, session, app, fake):
    panel = await make_panel(session, app, name="DE")
    category = await make_category(session, title="Tunnel", panel_id=panel.id)
    await app.settings.set(K.VPN_CUSTOM_PANEL_ID, panel.id)
    await make_user(session, 7001)
    service = await make_service(session, 7001, ProductKind.VPN, status=ServiceStatus.ACTIVE)
    session.add(VpnAccount(service_id=service.id, panel_id=panel.id, username="ali12"))
    await session.commit()

    await admin.click_data(AvPanelCB(action="view", id=panel.id))
    await admin.click(t.BTN_DELETE)
    assert "امکان حذف پنل «DE» وجود ندارد" in admin.screen().text
    assert t.BTN_DELETE_CONFIRM not in admin.screen().labels()
    # forged confirmation is refused too
    await admin.click_data(AvPanelCB(action="delete_ok", id=panel.id))
    assert (await session.get(Panel, panel.id)) is not None

    service.status = ServiceStatus.EXPIRED.value
    await session.commit()
    await admin.click_data(AvPanelCB(action="delete", id=panel.id))
    text = admin.screen().text
    assert "1 دسته‌بندی و 0 پلن" in text and "1 اکانت قدیمی" in text and "پلن دلخواه" in text
    await admin.click(t.BTN_DELETE_CONFIRM)
    session.expunge_all()
    assert await session.get(Panel, panel.id) is None
    assert (await session.get(Category, category.id)).panel_id is None
    account = (await session.execute(select(VpnAccount))).scalar_one()
    assert account.panel_id is None
    app.settings.clear_cache()
    assert await app.settings.get(K.VPN_CUSTOM_PANEL_ID) is None
    assert t.PANELS_TITLE in admin.screen().text


# ---------------------------------------------------------------- edit


async def test_edit_password_secret_deleted_and_encrypted(admin, session, app, fake):
    panel = await make_panel(session, app, name="DE")
    await admin.click_data(AvPanelCB(action="edit", id=panel.id))
    await admin.click(t.BTN_F_PASSWORD)
    assert t.SECRET_HIDDEN in admin.screen().text and "secret" not in admin.screen().text
    requests = await admin.send("NewPass#1")
    assert deleted_user_messages(requests)
    confirm = admin.screen().text
    assert "NewPass" not in confirm and "تأیید ویرایش رمز عبور" in confirm
    assert "NewPass#1" not in str(await fsm_data(admin))
    await admin.click(t.BTN_SAVE)
    assert t.SAVED in admin.alerts()
    await session.refresh(panel)
    assert app.cipher.decrypt(panel.password_enc) == "NewPass#1"


async def test_edit_url_and_name_validation(admin, session, app, fake):
    panel = await make_panel(session, app, name="DE", type=PanelType.XUI.value, base_url="https://old.example.com/a")
    await make_panel(session, app, name="Other")
    await admin.click_data(AvPanelCB(action="edit", id=panel.id))
    await admin.click(t.BTN_F_URL)
    await admin.send("old.example.com")
    assert "آدرس معتبر نیست" in admin.screen().text
    await admin.send("https://new.example.com:2053/b/panel/")
    assert "https://new.example.com:2053/b</code>" in admin.screen().text
    await admin.click(t.BTN_SAVE)
    await session.refresh(panel)
    assert panel.base_url == "https://new.example.com:2053/b"

    await admin.click(t.BTN_PANEL_EDIT)
    await admin.click(t.BTN_F_NAME)
    await admin.send("other")
    assert t.ERR_NAME_TAKEN in admin.screen().text
    await admin.send("DE renamed")
    await admin.click(common.BTN_CANCEL)  # red cancel on the confirmation
    await session.refresh(panel)
    assert panel.name == "DE"
    assert "🖧 <b>DE</b>" in admin.screen().text


async def test_edit_token_and_clear_sub_url(admin, session, app, fake):
    panel = await make_panel(session, app, name="DE")
    await admin.click_data(AvPanelCB(action="edit", id=panel.id))
    await admin.click(t.BTN_F_TOKEN)
    assert t.BTN_CLEAR_VALUE not in admin.screen().labels()  # nothing to clear yet
    requests = await admin.send("jwt.token.value")
    assert deleted_user_messages(requests)
    await admin.click(t.BTN_SAVE)
    await session.refresh(panel)
    assert app.cipher.decrypt(panel.api_token_enc) == "jwt.token.value"

    await admin.click(t.BTN_PANEL_EDIT)
    await admin.click(t.BTN_F_TOKEN)
    await admin.click(t.BTN_CLEAR_VALUE)
    await admin.click(t.BTN_SAVE)
    await session.refresh(panel)
    assert panel.api_token_enc is None

    await admin.click(t.BTN_PANEL_EDIT)
    await admin.click(t.BTN_F_SUB_URL)
    await admin.click(t.BTN_CLEAR_VALUE)
    await admin.click(t.BTN_SAVE)
    await session.refresh(panel)
    assert panel.sub_url is None


async def test_edit_inbounds_refetch_preselects_current(admin, session, app, fake):
    panel = await make_panel(
        session, app, name="HM", type=PanelType.XUI.value, options={"verify_ssl": False, "inbound_ids": [2]}
    )
    fake.inbounds = [InboundInfo("1", "A", "vless", 1), InboundInfo("2", "B", "vmess", 2)]
    await admin.click_data(AvPanelCB(action="edit", id=panel.id))
    await admin.click(t.BTN_F_INBOUNDS)
    assert "✅" in admin.screen().find("B ·").text and "⬜️" in admin.screen().find("A ·").text
    assert fake.seen[-1]["id"] == panel.id
    await admin.click("A ·")
    await admin.click(t.BTN_INBOUNDS_DONE)
    await session.refresh(panel)
    assert panel.options == {"verify_ssl": False, "inbound_ids": [1, 2], "inbound_labels": {"1": "A", "2": "B"}}
    assert "A (#1)" in admin.screen().text

    # unreachable: retry / manual, no "save without test" in edit mode
    fake.fail[panel.base_url] = PanelError("down")
    await admin.click(t.BTN_PANEL_EDIT)
    await admin.click(t.BTN_F_INBOUNDS)
    labels = admin.screen().labels()
    assert t.BTN_RETRY in labels and t.BTN_MANUAL_INBOUND in labels and t.BTN_SAVE_WITHOUT_TEST not in labels
    await admin.click(t.BTN_MANUAL_INBOUND)
    await admin.send("9")
    await admin.click(t.BTN_FINISH)
    await session.refresh(panel)
    assert panel.options["inbound_ids"] == [9] and panel.options["verify_ssl"] is False


# ---------------------------------------------------------------- status screens


def _status(cpu: float, users: int) -> PanelStatus:
    return PanelStatus(
        version="0.8.4",
        cpu_cores=4,
        cpu_percent=cpu,
        mem_used=1 * GiB,
        mem_total=4 * GiB,
        disk_used=20 * GiB,
        disk_total=80 * GiB,
        uptime_seconds=3 * 86400 + 4 * 3600,
        users_total=users,
        users_active=users - 30,
        users_online=37,
        traffic_up=5 * GiB,
        traffic_down=50 * GiB,
        core_running=True,
        extra={"Xray": "1.8.4"},
    )


async def test_status_all_with_one_failing_panel(admin, session, app, fake):
    ok = await make_panel(session, app, name="Germany", base_url="https://de.example.com")
    bad = await make_panel(session, app, name="Holland", type=PanelType.XUI.value, base_url="https://nl.example.com")
    await make_panel(session, app, name="Off", base_url="https://off.example.com", is_active=False)
    fake.status["https://de.example.com"] = _status(32, 150)
    fake.status_fail["https://nl.example.com"] = PanelError("HTTP 500")
    await make_user(session, 7001)
    service = await make_service(session, 7001, ProductKind.VPN, status=ServiceStatus.ACTIVE)
    session.add(VpnAccount(service_id=service.id, panel_id=ok.id, username="u1"))
    await session.commit()

    await admin.click_data(AvPanelCB(action="list"))
    await admin.click(t.BTN_PANELS_STATUS)
    text = admin.screen().text
    assert "✅ <b>Germany</b>" in text and "CPU: 32%" in text and "1.00 GB / 4.00 GB" in text
    assert "120 فعال از 150" in text and "آنلاین: 37" in text
    assert "❌ <b>Holland</b>" in text and "HTTP 500" in text
    assert "Off" not in text and "غیرفعال (بررسی نشده): 1" in text
    assert {s["base_url"] for s in fake.seen} == {"https://de.example.com", "https://nl.example.com"}
    await admin.click(t.BTN_REFRESH)
    assert "Germany" in admin.screen().text

    await admin.click("Germany")
    detail = admin.screen().text
    assert "▰▰▰▱▱▱▱▱▱▱ 32%" in detail and "4 هسته" in detail and "0.8.4" in detail
    assert "▰▰▱▱▱▱▱▱▱▱ 25%" in detail and "20.00 GB / 80.00 GB (25%)" in detail
    assert "3 روز و 4 ساعت" in detail and t.CORE_RUNNING in detail
    assert "کل: 150 · فعال: 120 · آنلاین: 37" in detail and "⬇️ 50.00 GB" in detail
    assert "اکانت‌های ربات روی این پنل: 1 فعال از 1" in detail and "Xray: 1.8.4" in detail
    assert "آخرین بررسی" in detail
    await admin.click(t.BTN_REFRESH)
    assert "32%" in admin.screen().text
    await admin.click(common.BTN_BACK)
    assert "وضعیت پنل‌ها" in admin.screen().text

    await admin.click("Holland")
    assert "خطا در ارتباط" in admin.screen().text and "HTTP 500" in admin.screen().text

    # per-panel status from the detail screen goes back to the detail
    await admin.click_data(AvPanelCB(action="view", id=bad.id))
    await admin.click(t.BTN_PANEL_STATUS)
    await admin.click(common.BTN_BACK)
    assert "🖧 <b>Holland</b>" in admin.screen().text


async def test_status_timeout_and_unknown_values(admin, session, app, fake, monkeypatch):
    monkeypatch.setattr(panels_module, "STATUS_TIMEOUT", 0.05)
    await make_panel(session, app, name="Slow", base_url="https://slow.example.com")
    fake.status_delay = 1
    await admin.click_data(AvPanelCB(action="status_all"))
    assert "مهلت اتصال تمام شد" in admin.screen().text
    fake.status_delay = 0
    await admin.click(t.BTN_REFRESH)
    text = admin.screen().text
    assert "✅ <b>Slow</b>" in text and f"CPU: {t.UNKNOWN}" in text


async def test_status_all_without_active_panels(admin, session, app, fake):
    await make_panel(session, app, name="Off", is_active=False)
    await admin.click_data(AvPanelCB(action="status_all"))
    assert "هیچ پنل فعالی وجود ندارد" in admin.screen().text


# ---------------------------------------------------------------- access control / stale buttons


async def test_non_admin_cannot_reach_panel_callbacks(tg, session, app, fake):
    panel = await make_panel(session, app, name="DE")
    await tg.send("/start")
    for data in (
        AdminCB(section="panels"),
        AvPanelCB(action="list"),
        AvPanelCB(action="view", id=panel.id),
        AvPanelCB(action="add"),
        AvPanelCB(action="toggle", id=panel.id),
        AvPanelCB(action="delete_ok", id=panel.id),
        AvPanelCB(action="status_all"),
    ):
        await tg.click_data(data)
        assert t.PANELS_TITLE not in tg.screen().text and "DE" not in tg.screen().text
        assert common.BTN_WALLET in tg.screen().labels()
    session.expunge_all()
    refreshed = await session.get(Panel, panel.id)
    assert refreshed is not None and refreshed.is_active
    assert fake.seen == []


async def test_stale_form_button(admin, session, fake):
    await admin.click_data(AvPanelFormCB(action="ssl", arg="1"))
    assert t.FORM_EXPIRED in admin.alerts()
    assert t.PANELS_TITLE in admin.screen().text
