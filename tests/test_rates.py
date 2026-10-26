"""Live dollar rate, dollar prices of products and the admin «نرخ دلار» section."""

from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select

from app.db.enums import ProductKind
from app.db.models import Product
from app.handlers.admin.rates import RtCB
from app.keyboards.common import AdminCB
from app.services import rates
from app.services.settings import K
from app.texts import rates as t
from tests.factories import make_product


def quotes(**values):
    async def make(value):
        return Decimal(value) if value is not None else None

    sources = {}
    for name, value in values.items():
        async def fetch(http, value=value):
            if isinstance(value, Exception):
                raise value
            return Decimal(value) if value is not None else None
        sources[name] = fetch
    return sources


def test_parse_usd():
    assert rates.parse_usd("12.5$") == Decimal("12.5")
    assert rates.parse_usd("$ 4.99") == Decimal("4.99")
    assert rates.parse_usd("۱۲ دلار") == Decimal("12")
    assert rates.parse_usd("usd 3") == Decimal("3")
    assert rates.parse_usd("80000") is None
    assert rates.parse_usd("abc$") is None


def test_price_input_and_rounding():
    assert rates.price_input("12.5$", 1000, 10**9) == "$12.5"
    assert rates.price_input("80,000", 1000, 10**9) == 80000
    assert rates.price_input("10", 1000, 10**9) is None
    assert rates.toman_from_usd(Decimal("12.5"), 61_234, 1000) == 766_000
    assert rates.apply_markup(Decimal("60000"), 2) == 61_200


async def test_refresh_takes_the_median_and_reprices(app, session):
    product = await make_product(session, ProductKind.VIRTUAL, title="Premium", price=1, price_usd=Decimal("10"))
    result = await rates.refresh(app, sources=quotes(a="60000", b="61000", c="90000", d=RuntimeError("down")))
    assert result.market == Decimal("61000") and result.rate == 61_000
    assert await app.settings.get(K.USD_RATE) == 61_000
    await session.refresh(product)
    assert product.price == 610_000 and product.price_usd == Decimal("10")


async def test_markup_and_single_source_jump_guard(app):
    await app.settings.set(K.USD_RATE_MARKUP, 5)
    await rates.refresh(app, sources=quotes(a="60000"))
    assert await app.settings.get(K.USD_RATE) == 63_000
    with pytest.raises(rates.RateError) as exc:
        await rates.refresh(app, sources=quotes(a="90000"))  # +50% from one source only
    assert exc.value.reason == "jump"
    assert await app.settings.get(K.USD_RATE) == 63_000
    await rates.refresh(app, sources=quotes(a="90000", b="90500"))  # two exchanges agree
    assert await app.settings.get(K.USD_RATE) > 90_000


async def test_no_source_and_manual_mode(app):
    with pytest.raises(rates.RateError) as exc:
        await rates.refresh(app, sources=quotes(a=None, b=RuntimeError("x")))
    assert exc.value.reason == "no_source"
    await rates.set_manual(app, 70_000)
    assert await app.settings.get(K.USD_RATE_MODE) == "manual"
    with pytest.raises(rates.RateError):
        await rates.refresh(app, sources=quotes(a="60000"))


async def test_dollar_token_and_manual_toman_price(app, session):
    await app.settings.set(K.USD_RATE, 50_000)
    product = Product(kind="vpn", title="x", price="$2.5")  # what the admin forms store
    session.add(product)
    await session.commit()
    assert (product.price, product.price_usd) == (125_000, Decimal("2.5"))
    product.price = 200_000  # a typed Toman price turns the dollar price off
    await session.commit()
    assert product.price_usd is None


async def test_admin_section_and_dollar_price(admin, app, session):
    product = await make_product(session, ProductKind.VPS, title="VPS-1", price=1_000_000)
    await rates.set_manual(app, 60_000)
    await admin.send("/start")
    await admin.click_data(AdminCB(section="rates"))
    assert "60,000" in admin.screen().text and t.MODE_MANUAL in admin.screen().text
    await admin.click(t.BTN_RT_PRODUCTS)
    await admin.click(t.KIND_NAMES["vps"])
    await admin.click("VPS-1")
    await admin.click(t.BTN_RT_SET_USD)
    await admin.send("abc")
    assert t.ERR_USD in admin.screen().text
    await admin.send("20")
    await session.refresh(product)
    assert (product.price_usd, product.price) == (Decimal("20"), 1_200_000)
    await admin.click(t.BTN_RT_CLEAR_USD)
    await session.refresh(product)
    assert product.price_usd is None and product.price == 1_200_000
    await admin.click_data(RtCB(action="markup"))
    await admin.send("2.5")
    assert await app.settings.get(K.USD_RATE_MARKUP) == 2.5


async def test_virtual_product_form_accepts_dollars(admin, app, session):
    from app.keyboards.virtual import AgsCB
    from app.texts import virtual as vt
    from tests.factories import make_category

    await app.settings.set(K.USD_RATE, 60_000)
    category = await make_category(session, ProductKind.VIRTUAL, title="پریمیوم")
    await admin.send("/start")
    await admin.click_data(AgsCB(action="prod_add", id=category.id))
    await admin.send("Premium 3m")
    await admin.send("13.5$")
    await admin.send("90")
    await admin.click(vt.BTN_AVS_SKIP)
    await admin.click(vt.BTN_AVS_SKIP)
    await admin.click(vt.BTN_AVS_CONFIRM)
    product = (await session.execute(select(Product))).scalar_one()
    assert (product.price_usd, product.price) == (Decimal("13.5"), 810_000)
