"""Admin data center: home totals, orders list/card, order actions, global search, CSV exports."""

from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone

import pytest
from aiogram.methods import SendDocument
from sqlalchemy import select

from app.db.enums import (
    DomainStatus,
    InvoiceKind,
    InvoiceStatus,
    PaymentMethod,
    ProductKind,
    RequestStatus,
    ServiceStatus,
    VpsAction,
)
from app.db.models import (
    DomainOrder,
    Invoice,
    ResellerAccount,
    Service,
    VpnAccount,
    VpsRequest,
    VpsServer,
    WalletTransaction,
)
from app.handlers.admin import data as handlers
from app.keyboards.common import AdminCB, AdminListCB
from app.keyboards.data import DataCB
from app.services import export as exporter
from app.texts import common
from app.texts import data as t
from tests.factories import make_panel, make_product, make_service, make_user

NOW = datetime.now(timezone.utc)


async def seed(session, app) -> dict[str, int]:
    await make_user(session, 4001, full_name="علی رضایی", username="ali_r")
    await make_user(session, 4002, full_name="سارا", username="sara")
    panel = await make_panel(session, app, name="پنل آلمان")
    product = await make_product(session, ProductKind.VPN, title="پلن 30 گیگ", price=90_000)
    vpn = await make_service(session, 4001, ProductKind.VPN, title="vpn ali", price=90_000, product_id=product.id,
                             expires_at=NOW + timedelta(days=10), reminders_sent=[3])
    session.add(VpnAccount(service_id=vpn.id, panel_id=panel.id, username="ali_vpn", data_limit_gb=30, days=30,
                           used_bytes=5 * 1024**3, sub_url="https://sub.example.com/abc"))
    vps = await make_service(session, 4002, ProductKind.VPS, title="سرور هلند", price=500_000,
                             status=ServiceStatus.EXPIRED, expires_at=NOW - timedelta(days=2), reminders_sent=[3, 1, 0])
    session.add(VpsServer(service_id=vps.id, os_version="24.04", ip_address="203.0.113.9", specs={"cpu": "2 vCPU"}))
    session.add(VpsRequest(service_id=vps.id, user_id=4002, action=VpsAction.RESTART.value, status=RequestStatus.PENDING.value))
    dom = await make_service(session, 4002, ProductKind.DOMAIN, title="shop.ir", price=200_000, status=ServiceStatus.PENDING)
    session.add(DomainOrder(service_id=dom.id, domain="shop.ir", status=DomainStatus.AWAITING_NS.value, nameservers=["ns1.x.com"]))
    res = await make_service(session, 4001, ProductKind.RESELLER, title="نمایندگی طلایی", price=1_000_000)
    session.add(ResellerAccount(service_id=res.id, panel_id=panel.id, auto=True, panel_url="https://p.example.com", username="rs1"))
    inv = Invoice(code="TXN-abcdef0123", user_id=4001, kind=InvoiceKind.PURCHASE.value, method=PaymentMethod.WALLET.value,
                  status=InvoiceStatus.PAID.value, amount=90_000, service_id=vpn.id, paid_at=NOW)
    session.add(inv)
    session.add(Invoice(code="TXN-1111111111", user_id=4002, kind=InvoiceKind.TOPUP.value, method=PaymentMethod.CARD.value,
                        status=InvoiceStatus.REVIEW.value, amount=50_000))
    await session.commit()
    session.add(WalletTransaction(user_id=4001, amount=-90_000, balance_after=0, invoice_id=inv.id, reason="purchase",
                                  description="=HYPERLINK(\"evil\")"))
    await session.commit()
    return {"vpn": vpn.id, "vps": vps.id, "dom": dom.id, "res": res.id, "inv": inv.id, "panel": panel.id}


async def open_home(admin) -> None:
    await admin.send("/start")
    await admin.click_data(AdminCB(section="data"))


async def test_home_totals_and_links(admin, app, session):
    await seed(session, app)
    await open_home(admin)
    screen = admin.screen()
    assert "مرکز داده" in screen.text and "سفارش‌ها: <b>4</b>" in screen.text
    assert "در انتظار بررسی: <b>1</b>" in screen.text
    assert "90,000 تومان" in screen.text  # paid today / sales today
    data = {b.text: b.callback_data for b in screen.buttons()}
    assert data[t.BTN_ALL_USERS] == AdminListCB(what="users").pack()
    assert data[t.BTN_ALL_INVOICES] == AdminListCB(what="invoices").pack()
    assert data[t.BTN_ALL_TX] == AdminListCB(what="tx").pack()
    assert data[t.BTN_ALL_ORDERS] == AdminListCB(what="orders").pack()
    assert screen.find(common.BTN_BACK).style == "danger"


async def test_regular_user_refused(tg, app, session):
    ids = await seed(session, app)
    await tg.send("/start")
    await tg.click_data(AdminListCB(what="order", id=ids["vpn"]))
    assert "سفارش #" not in tg.screen().text


async def test_orders_list_filters_pagination_user(admin, app, session):
    await seed(session, app)
    for i in range(12):
        await make_service(session, 4002, ProductKind.VPS, title=f"vps {i}", status=ServiceStatus.ACTIVE)
    await open_home(admin)
    await admin.click(t.BTN_ALL_ORDERS)
    screen = admin.screen()
    assert "تعداد: <b>16</b>" in screen.text and "صفحه 1 از 2" in screen.text
    assert "✅ همه (16)" in screen.labels()
    order_buttons = [b for b in screen.buttons() if b.text.startswith("#")]
    assert len(order_buttons) == 10 and all(len(b.text) <= 32 for b in order_buttons)
    assert order_buttons[0].text.startswith("#16 · سرور · فعال")
    await admin.click(common.BTN_NEXT)
    assert "صفحه 2 از 2" in admin.screen().text
    assert len([b for b in admin.screen().buttons() if b.text.startswith("#")]) == 6
    # kind filter (keeps the status filter), then status filter
    await admin.click("سرور (13)")
    assert "تعداد: <b>13</b>" in admin.screen().text and "✅ سرور (13)" in admin.screen().labels()
    await admin.click("منقضی (1)")
    screen = admin.screen()
    assert "تعداد: <b>1</b>" in screen.text and "سرور هلند" in screen.text
    # user filter
    await admin.click_data(AdminListCB(what="orders", id=4001))
    screen = admin.screen()
    assert "علی رضایی" in screen.text and "تعداد: <b>2</b>" in screen.text
    data = {b.text: b.callback_data for b in screen.buttons()}
    assert data[t.BTN_OWNER] == AdminListCB(what="user", id=4001).pack()
    # empty filter result + garbage filter token tolerated
    await admin.click_data(AdminListCB(what="orders", id=4001, f="dom.can"))
    assert t.ORDERS_EMPTY in admin.screen().text
    await admin.click_data(AdminListCB(what="orders", f="zzz.yyy", page=99))
    assert "صفحه 2 از 2" in admin.screen().text


async def test_order_cards_each_kind(admin, app, session):
    ids = await seed(session, app)
    await open_home(admin)
    await admin.click_data(AdminListCB(what="order", id=ids["vpn"], f="vpn.act.0", page=0))
    text = admin.screen().text
    for part in ("سفارش #", "علی رضایی", "ali_vpn", "پنل آلمان", "5 گیگ از 30 گیگ", "https://sub.example.com/abc",
                 "TXN-abcdef0123", "پلن 30 گیگ", "روز مانده", "3 روز"):
        assert part in text, part
    data = {b.text: b.callback_data for b in admin.screen().buttons()}
    assert data[t.BTN_OWNER] == AdminListCB(what="user", id=4001).pack()
    assert AdminListCB(what="invoice", id=ids["inv"]).pack() in data.values()
    assert data[t.BTN_BACK_TO_ORDERS] == AdminListCB(what="orders", f="vpn.act", page=0).pack()

    await admin.click_data(AdminListCB(what="order", id=ids["vps"]))
    text = admin.screen().text
    assert "203.0.113.9" in text and "Ubuntu 24.04" in text and "درخواست‌های باز: <b>1</b>" in text
    assert "منقضی شده" in text and "اعلام انقضا" in text and t.NO_INVOICES in text
    await admin.click_data(AdminListCB(what="order", id=ids["dom"]))
    assert "shop.ir" in admin.screen().text and "ns1.x.com" in admin.screen().text
    await admin.click_data(AdminListCB(what="order", id=ids["res"]))
    assert "rs1" in admin.screen().text and t.AUTO in admin.screen().text
    await admin.click_data(AdminListCB(what="order", id=99999))
    assert t.ORDER_NOT_FOUND in admin.alerts()


async def test_manual_extend_vps_resets_reminders(admin, app, session):
    ids = await seed(session, app)
    await open_home(admin)
    await admin.click_data(AdminListCB(what="order", id=ids["vps"], f="all.all.0", page=0))
    await admin.click(t.BTN_EXTEND)
    await admin.send("0")
    assert t.BAD_DAYS in admin.screen().text
    await admin.send("abc")
    assert t.BAD_DAYS in admin.screen().text
    await admin.send("30")
    assert "تأیید تمدید دستی" in admin.screen().text
    await admin.click(t.BTN_CONFIRM)
    assert "تمدید شد" in admin.screen().text
    service = await session.get(Service, ids["vps"])
    await session.refresh(service)
    # expired -> extended from today, re-activated, reminders cleared
    assert abs((service.expires_at - (datetime.now(timezone.utc) + timedelta(days=30))).total_seconds()) < 120
    assert service.status == ServiceStatus.ACTIVE.value and service.reminders_sent == []
    # a second click on the same confirm button does nothing
    await admin.click_data(DataCB(action="ok", id=ids["vps"], arg="stale"))
    assert common.EXPIRED_BUTTON in admin.alerts()


class FakePanel:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[dict] = []
        self.fail = fail

    async def renew_user(self, username, **kwargs):
        if self.fail:
            raise RuntimeError("panel down")
        self.calls.append({"username": username, **kwargs})


async def test_manual_extend_vpn_on_panel(admin, app, session, monkeypatch):
    ids = await seed(session, app)
    fake = FakePanel()
    monkeypatch.setattr(handlers, "panel_client", lambda panel, application: fake)
    service = await session.get(Service, ids["vpn"])
    old = service.expires_at
    await open_home(admin)
    await admin.click_data(AdminListCB(what="order", id=ids["vpn"]))
    await admin.click(t.BTN_EXTEND)
    await admin.send("10")
    assert t.PANEL_NOTE.strip() in admin.screen().text
    await admin.click(t.BTN_CONFIRM)
    assert fake.calls and fake.calls[0]["username"] == "ali_vpn" and fake.calls[0]["reset_usage"] is False
    assert fake.calls[0]["expire_at"] == old + timedelta(days=10)
    assert fake.calls[0]["data_limit_bytes"] == 30 * 1024**3
    await session.refresh(service)
    assert service.expires_at == old + timedelta(days=10) and service.reminders_sent == []

    # panel failure: nothing changes
    fake.fail = True
    await admin.click(t.BTN_EXTEND)
    await admin.send("10")
    await admin.click(t.BTN_CONFIRM)
    assert "ناموفق" in admin.screen().text
    await session.refresh(service)
    assert service.expires_at == old + timedelta(days=10)


async def test_status_change_and_note(admin, app, session):
    ids = await seed(session, app)
    await open_home(admin)
    await admin.click_data(AdminListCB(what="order", id=ids["res"], f="res.all.0", page=0))
    await admin.click(t.BTN_STATUS)
    assert "فقط در ربات" in admin.screen().text
    await admin.click(common.SERVICE_STATUS["suspended"])
    service = await session.get(Service, ids["res"])
    await session.refresh(service)
    assert service.status == "suspended"
    assert "⛔️ مسدود" in admin.screen().text
    await admin.click_data(DataCB(action="sts", id=ids["res"], arg="hacked~all.all.0"))
    assert common.ERROR in admin.alerts()

    await admin.click(t.BTN_NOTE)
    await admin.send("x" * 1001)
    assert t.NOTE_TOO_LONG in admin.screen().text
    await admin.send("مشتری VIP <b>")
    assert "تأیید یادداشت" in admin.screen().text and "&lt;b&gt;" in admin.screen().text
    await admin.click(t.BTN_CONFIRM)
    await session.refresh(service)
    assert service.admin_note == "مشتری VIP <b>"
    assert t.NOTE_SAVED in admin.screen().text
    await admin.click(t.BTN_NOTE)
    await admin.click(t.BTN_NOTE_DELETE)
    await session.refresh(service)
    assert service.admin_note is None


@pytest.mark.parametrize(
    "query, expected",
    [
        ("TXN-ABCDEF0123", ["al:invoice:", "al:user:4001"]),
        ("abcdef0123", ["al:invoice:"]),
        ("4002", ["al:user:4002"]),
        ("@SARA", ["al:user:4002"]),
        ("203.0.113.9", ["al:order:{vps}"]),
        ("https://www.Shop.ir/", ["al:order:{dom}"]),
        ("ALI_VPN", ["al:order:{vpn}"]),
        ("ali_v", ["al:order:{vpn}"]),
        ("#{res}", ["al:order:{res}"]),
        ("سارا", ["al:user:4002"]),
    ],
)
async def test_global_search(admin, app, session, query, expected):
    ids = await seed(session, app)
    await open_home(admin)
    await admin.click(t.BTN_SEARCH)
    await admin.send(query.format(**ids))
    datas = [b.callback_data or "" for b in admin.screen().buttons()]
    for item in expected:
        prefix = item.format(**ids)
        assert any(d.startswith(prefix) for d in datas), (prefix, datas)
    assert "نتایج جستجو" in admin.screen().text


async def test_global_search_none_and_numeric_service(admin, app, session):
    ids = await seed(session, app)
    await open_home(admin)
    await admin.click(t.BTN_SEARCH)
    await admin.send("nothing-here-xyz")
    assert "نتیجه‌ای یافت نشد" in admin.screen().text and common.BTN_CANCEL in admin.screen().labels()
    await admin.send(str(ids["vps"]))  # still in the search state: a number finds order #id
    assert any((b.callback_data or "") == AdminListCB(what="order", id=ids["vps"]).pack() for b in admin.screen().buttons())


@pytest.mark.parametrize("dataset", ["users", "invoices", "orders", "tx"])
async def test_export_service_csv(app, session, tmp_path, dataset):
    await seed(session, app)
    result = await exporter.export_csv(app, dataset, "all", tmp_path)
    assert len(result.files) == 1
    raw = result.files[0].path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    rows = list(csv.reader(result.files[0].path.open(encoding="utf-8-sig")))
    assert rows[0] == exporter.SPECS[dataset].header
    assert len(rows) - 1 == result.rows == {"users": 2, "invoices": 2, "orders": 4, "tx": 1}[dataset]
    assert result.files[0].path.name.startswith(f"{dataset}-14")
    body = "\n".join(",".join(r) for r in rows[1:])
    if dataset == "users":
        assert "علی رضایی" in body
    if dataset == "tx":
        assert rows[1][2] == "-90000"  # numbers stay numbers
        assert rows[1][6].startswith("'=")  # formula injection neutralised
    if dataset == "orders":
        assert "203.0.113.9" in body and "ali_vpn" in body and "shop.ir" in body


async def test_export_split_and_period(app, session, tmp_path):
    await seed(session, app)
    result = await exporter.export_csv(app, "orders", "all", tmp_path, max_rows=3)
    assert [f.rows for f in result.files] == [3, 1]
    assert result.files[1].path.name.endswith("-part2.csv")
    await session.execute(Service.__table__.update().values(created_at=NOW - timedelta(days=20)))
    await session.commit()
    assert (await exporter.export_csv(app, "orders", "7d", tmp_path / "b")).rows == 0
    assert (await exporter.export_csv(app, "orders", "30d", tmp_path / "c")).rows == 4
    assert (await exporter.export_csv(app, "orders", "today", tmp_path / "d")).files == []


async def test_export_flow_sends_document(admin, app, session):
    await seed(session, app)
    await open_home(admin)
    await admin.click(t.BTN_EXPORT)
    await admin.click(t.BTN_EXPORT_USERS)
    await admin.click(t.BTN_PERIOD_ALL)
    docs = admin.sent(SendDocument, chat_id=1000)
    assert len(docs) == 1
    assert docs[0].document.filename.startswith("users-14") and docs[0].document.filename.endswith(".csv")
    assert "تعداد ردیف: 3" in docs[0].caption  # 2 seeded users + the admin
    assert "آماده شد" in admin.screen().text
    await admin.click(t.BTN_EXPORT_TX)
    await admin.click(t.BTN_PERIOD_TODAY)
    assert len(admin.sent(SendDocument, chat_id=1000)) == 2
    await admin.click_data(DataCB(action="expp", arg="secrets.all"))
    assert common.ERROR in admin.alerts()


async def test_export_empty(admin, app, session):
    await open_home(admin)
    await admin.click(t.BTN_EXPORT)
    await admin.click(t.BTN_EXPORT_ORDERS)
    await admin.click(t.BTN_PERIOD_TODAY)
    assert "هیچ ردیفی" in admin.screen().text
    assert not admin.sent(SendDocument)
    assert (await session.execute(select(Service))).first() is None


class DeleteClient:
    """Panel stub that records which account was deleted (or refuses to)."""

    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.deleted: list[tuple[str, str | None]] = []

    async def delete_user(self, username, panel_ref=None):
        if self.fail:
            raise RuntimeError("panel unreachable")
        self.deleted.append((username, panel_ref))

    async def aclose(self):
        return None


async def test_delete_order_from_bot_only(admin, app, session, monkeypatch):
    """The status screen offers deleting the order; "bot only" leaves the panel account alone."""
    ids = await seed(session, app)
    client = DeleteClient()
    monkeypatch.setattr(handlers, "panel_client", lambda panel, app: client)

    await open_home(admin)
    await admin.click_data(AdminListCB(what="order", id=ids["vpn"], f="vpn.all.0", page=0))
    await admin.click(t.BTN_STATUS)
    await admin.click(t.BTN_DELETE)
    screen = admin.screen().text
    assert "حذف سفارش" in screen and "پنل آلمان" in screen and "ali_vpn" in screen

    await admin.click(t.BTN_DELETE_ONLY)
    assert await session.get(Service, ids["vpn"]) is None
    assert (await session.execute(select(VpnAccount).where(VpnAccount.service_id == ids["vpn"]))).scalar_one_or_none() is None
    assert client.deleted == []

    # The user's paid invoice survives for accounting, with only the link to the order dropped.
    invoice = await session.get(Invoice, ids["inv"])
    await session.refresh(invoice)
    assert invoice.status == InvoiceStatus.PAID.value and invoice.service_id is None


async def test_delete_order_also_removes_the_panel_account(admin, app, session, monkeypatch):
    ids = await seed(session, app)
    client = DeleteClient()
    monkeypatch.setattr(handlers, "panel_client", lambda panel, app: client)

    await open_home(admin)
    await admin.click_data(AdminListCB(what="order", id=ids["vpn"], f="vpn.all.0", page=0))
    await admin.click(t.BTN_STATUS)
    await admin.click(t.BTN_DELETE)
    await admin.click(t.BTN_DELETE_WITH_PANEL)
    assert client.deleted and client.deleted[0][0] == "ali_vpn"
    assert await session.get(Service, ids["vpn"]) is None
    assert "پنل هم پاک شد" in admin.screen().text


async def test_delete_order_reports_a_failing_panel_but_still_deletes(admin, app, session, monkeypatch):
    ids = await seed(session, app)
    monkeypatch.setattr(handlers, "panel_client", lambda panel, app: DeleteClient(fail=True))

    await open_home(admin)
    await admin.click_data(AdminListCB(what="order", id=ids["vpn"], f="vpn.all.0", page=0))
    await admin.click(t.BTN_STATUS)
    await admin.click(t.BTN_DELETE)
    await admin.click(t.BTN_DELETE_WITH_PANEL)
    assert await session.get(Service, ids["vpn"]) is None
    assert "حذف از پنل انجام نشد" in admin.screen().text


async def test_delete_order_without_a_panel_offers_one_button(admin, app, session):
    """A VPS order has no panel account, so there is nothing to offer removing there."""
    ids = await seed(session, app)
    await open_home(admin)
    await admin.click_data(AdminListCB(what="order", id=ids["vps"], f="vps.all.0", page=0))
    await admin.click(t.BTN_STATUS)
    await admin.click(t.BTN_DELETE)
    labels = [b.text for row in admin.screen().markup.inline_keyboard for b in row]
    assert not any(t.BTN_DELETE_WITH_PANEL in label for label in labels)
    await admin.click(t.BTN_DELETE_ONLY)
    assert await session.get(Service, ids["vps"]) is None
    assert (await session.execute(select(VpsRequest).where(VpsRequest.service_id == ids["vps"]))).scalar_one_or_none() is None
