"""Tests for Check-Host auto-detection (private, group, admin), PNG rendering, and interactive buttons."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

from aiogram.methods import SendMessage, SendPhoto

from app.keyboards.common import MenuCB
from app.services import checkhost as ch
from app.services.checkhost_render import CheckHostReport, NodeResult, render_report_png
from app.services.settings import K
from app.services.speedtest_render import SpeedtestReport, render_speedtest_png, verify_tg_init_data
from app.ui.buttons import green
from tests.factories import make_user


def test_extract_target():
    assert ch.extract_target("185.126.11.168") == ("185.126.11.168", "IP")
    assert ch.extract_target("tanlm.vudfaro.ir") == ("tanlm.vudfaro.ir", "DOMAIN")
    assert ch.extract_target("https://SpeediT.tr/login") == ("speedit.tr", "DOMAIN")
    assert ch.extract_target("1.1.1.1:443") == ("1.1.1.1", "IP")
    assert ch.extract_target("/start") is None
    assert ch.extract_target("@SpeediT_Bot") is None
    assert ch.extract_target("hello world example.com") is None
    assert ch.extract_target("backup.tar.gz") is None


def test_render_report_png_outputs_valid_png():
    nodes = [
        NodeResult("EUROPE", "DE", "Germany · Frankfurt", 45.2, 4),
        NodeResult("ASIA & MIDDLE EAST", "IR", "Iran · Tehran", 1.5, 4),
        NodeResult("AMERICAS", "US", "United States · New York", 180.0, 4),
        NodeResult("EUROPE", "FR", "France · Paris", None, 0),
    ]
    rep = CheckHostReport(
        target="tanlm.vudfaro.ir",
        target_kind="DOMAIN",
        probe_label="ICMP PING",
        resolved_ip="185.126.11.168",
        network_name="Pishgaman",
        asn="AS34918",
        country="IR · Iran",
        prefix="185.126.11.0/24",
        risk_label="LOW  0/100",
        timestamp_str="2026-12-14 · 20:50 UTC",
        brand_name="Speed iT",
        bot_handle="@SpeediT_Bot",
        elapsed_sec=2.1,
        nodes=nodes,
    )
    png = render_report_png(rep)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(png) > 10_000


async def _mock_run_check(app, target, kind, *, mode="ping", brand_name="Speed iT", bot_handle="@SpeediT_Bot", host_info=None):
    nodes = [
        NodeResult("EUROPE", "DE", "Germany · Frankfurt", 45.2, 4),
        NodeResult("ASIA & MIDDLE EAST", "IR", "Iran · Tehran", 1.5, 4),
        NodeResult("AMERICAS", "US", "United States · New York", 180.0, 4),
    ]
    info = host_info or {
        "resolved_ip": "185.126.11.168",
        "network_name": "Pishgaman",
        "isp_full": "AS34918 Pishgaman",
        "asn": "AS34918",
        "country": "IR · Iran",
        "city": "Tehran",
        "prefix": "185.126.11.0/24",
        "hosting": "Yes",
        "risk_label": "LOW  15/100",
    }
    rep = CheckHostReport(
        target=target,
        target_kind=kind,
        probe_label=ch.MODE_LABELS.get(mode, mode.upper()),
        resolved_ip=info["resolved_ip"],
        network_name=info["network_name"],
        asn=info["asn"],
        country=info["country"],
        prefix=info["prefix"],
        risk_label=info["risk_label"],
        timestamp_str="2026-12-14 · 20:50 UTC",
        brand_name=brand_name,
        bot_handle=bot_handle,
        elapsed_sec=1.8,
        nodes=nodes,
    )
    return rep, ["🟢 Iran · Tehran: <code>1.5 ms (4/4)</code>"], {"info": info, "mode": mode}


async def test_auto_checkhost_private_and_group(tg, session):
    await make_user(session, tg.user_id, balance=0)
    await session.commit()

    with patch("app.services.checkhost.run_check", new=AsyncMock(side_effect=_mock_run_check)):
        # 1. Private chat auto-detect
        reqs = await tg.send("tanlm.vudfaro.ir")
        texts = [getattr(r, "text", "") for r in reqs if isinstance(r, SendMessage)]
        assert any("🔄 گرفتمش، درحال بررسی..." in t for t in texts)

        photos = [r for r in reqs if isinstance(r, SendPhoto)]
        assert len(photos) == 1
        photo = photos[0]
        assert "tanlm.vudfaro.ir" in (photo.caption or "")
        assert "AS34918" in (photo.caption or "")
        labels = [b.text for row in photo.reply_markup.inline_keyboard for b in row]
        assert "🏓 Ping" in labels and "🌐 HTTP" in labels and "🔎 DNS" in labels
        assert "🔌 TCP · 443" in labels and "📡 UDP · 53" in labels
        assert "🌐 اتصال‌های شبکه" in labels
        assert "👀 گزارش کامل" in labels
        assert "👀 اطلاعات میزبان" in labels

        # Click info & full report buttons
        await tg.click("👀 اطلاعات میزبان")
        assert "اطلاعات میزبان" in tg.screen().text
        await tg.click("🌐 اتصال‌های شبکه")
        assert "اتصال‌های شبکه" in tg.screen().text

        # 2. Group chat auto-detect
        grp_reqs = await tg.send("185.126.11.168", chat_id=-100999888)
        grp_texts = [getattr(r, "text", "") for r in grp_reqs if isinstance(r, SendMessage)]
        assert any("🔄 گرفتمش، درحال بررسی..." in t for t in grp_texts)
        grp_photos = [r for r in grp_reqs if isinstance(r, SendPhoto)]
        assert len(grp_photos) == 1
        assert grp_photos[0].chat_id == -100999888


def test_speedtest_png_and_webapp_button():
    rep = SpeedtestReport(
        title="Client Network Speedtest",
        client_ip="91.107.142.18",
        isp_name="Hetzner",
        country_cc="DE",
        country_label="DE · Germany",
        download_mbps=94.6,
        upload_mbps=42.8,
        ping_ms=48.2,
        jitter_ms=4.1,
        timestamp_str="2026-12-14 · 21:00 UTC",
        brand_name="Speed iT",
        bot_handle="@SpeediT_Bot",
        config_label="User Device · Live",
    )
    png = render_speedtest_png(rep)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(png) > 10_000

    btn = green("⚡️ اسپید تست", web_app="https://speedit.tr/webapp/speedtest")
    assert btn.web_app is not None
    assert btn.web_app.url == "https://speedit.tr/webapp/speedtest"


async def test_main_menu_shows_speedtest_webapp_when_https_site_url(app, tg, session):
    await make_user(session, tg.user_id, balance=0)
    await session.commit()
    await app.settings.set(K.SITE_URL, "https://speedit.tr")
    await tg.send("/start")
    labels = tg.screen().labels()
    assert "⚡️ اسپید تست" in labels


def test_brand_name_persian_and_stylized_unicode_render():
    nodes = [NodeResult("ASIA & MIDDLE EAST", "IR", "Iran · Tehran", 5.0, 4)]
    for name in ("𝑺𝒑𝒆𝒆𝒅 𝒊𝑻", "اسپید آی‌تی"):
        rep = CheckHostReport(
            target="1.1.1.1", target_kind="IP", probe_label="ICMP PING",
            resolved_ip="1.1.1.1", network_name="Cloudflare", asn="AS13335",
            country="US · United States", prefix="1.1.1.0/24", risk_label="LOW  0/100",
            timestamp_str="2026-12-14 · 21:30 UTC", brand_name=name,
            bot_handle="@SpeediT_Bot", elapsed_sec=1.0, nodes=nodes,
        )
        png = render_report_png(rep)
        assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_verify_tg_init_data_hmac():
    import hashlib, hmac, json
    from urllib.parse import urlencode

    token = "123456789:AAEexampleTokenForTestsOnly0123456789"
    user_json = json.dumps({"id": 777888, "first_name": "Ali"})
    pairs = {"auth_date": "1700000000", "query_id": "AAHdF6IQAAAAAN0XohDhrOrc", "user": user_json}
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    pairs["hash"] = hmac.new(secret, data_check.encode(), hashlib.sha256).hexdigest()
    init_data = urlencode(pairs)

    assert verify_tg_init_data(init_data, token) == 777888
    assert verify_tg_init_data(init_data + "tampered", token) is None
