"""Server/config monitoring: host extraction, check-host result parsing, aggregation, card render."""

from __future__ import annotations

from app.services import monitor as m


def test_extract_host_variants():
    assert m.extract_host("1.2.3.4") == ("1.2.3.4", 443)
    assert m.extract_host("example.com:8443") == ("example.com", 8443)
    assert m.extract_host("vless://uuid@de.host.com:2096?type=ws#x") == ("de.host.com", 2096)
    assert m.extract_host("trojan://pass@ir.host.com:443") == ("ir.host.com", 443)
    assert m.extract_host("https://sub.example.com/abc") == ("sub.example.com", 443)
    assert m.extract_host("") == ("", 443)


def test_parse_results_and_aggregation():
    nodes_meta = {
        "ir1.node.check-host.net": ["ir", "Iran", "Tehran", "AS1", "2.2.2.2"],
        "ir3.node.check-host.net": ["ir", "Iran", "Shiraz", "AS1", "2.2.2.3"],
        "nl1.node.check-host.net": ["nl", "Netherlands", "Amsterdam", "AS2", "3.3.3.3"],
        "us1.node.check-host.net": ["us", "United States", "New York", "AS3", "4.4.4.4"],
    }
    results = {
        "ir1.node.check-host.net": [{"time": 0.024, "address": "5.6.7.8"}],
        "ir3.node.check-host.net": [{"error": "Connection timed out"}],
        "nl1.node.check-host.net": [{"time": 0.148, "address": "5.6.7.8"}],
        "us1.node.check-host.net": None,
    }
    probes = m.parse_results(results, nodes_meta)
    assert probes[0].is_iran  # Iran probes are sorted first
    rep = m.HostReport(target="x", host="h", port=443, probes=probes)
    assert rep.up is True  # an Iran probe connected
    assert rep.reached == 2 and rep.total == 4
    assert rep.iran_avg == 24.0  # only the reachable Iran probe
    assert rep.best.latency_ms == 24.0 and rep.worst.latency_ms == 148.0


def test_down_when_no_iran_reach():
    nodes_meta = {"ir1.node.check-host.net": ["ir", "Iran", "Tehran", "AS1", "2.2.2.2"]}
    results = {"ir1.node.check-host.net": [{"error": "timeout"}]}
    rep = m.HostReport(target="x", host="h", port=443, probes=m.parse_results(results, nodes_meta))
    assert rep.up is False and rep.reached == 0


def test_intl_status_thresholds():
    assert m.Intl(reached=5, total=5, avg_ms=80).status == "good"
    assert m.Intl(reached=3, total=6, avg_ms=300).status == "degraded"
    assert m.Intl(reached=1, total=6, avg_ms=500).status == "poor"
    assert m.Intl().status == "unknown"


def test_all_card_styles_render_png():
    from app.utils.monitorcards import STYLES, render
    probes = [m.Probe("ir1", "ir", "Iran", "Tehran", True, 24.1), m.Probe("ir2", "ir", "Iran", "", False, None, "x")]
    rep = m.HostReport(target="de.example.com", host="de.example.com", port=443, probes=probes, uptime=99.0,
                       label="de.example.com · 20 کانفیگ")
    intl = m.Intl(reached=4, total=6, avg_ms=186.0)
    for style in (*STYLES, "unknown-falls-back"):
        png = render(style, "پنل اصلی", "مرزبان", [rep, rep], intl)
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 1000


def test_card_renders_png_single_and_multi():
    from app.utils.monitorcard import render_card, render_monitor_card
    probes = [m.Probe("ir1", "ir", "Iran", "Tehran", True, 24.1), m.Probe("ir3", "ir", "Iran", "Shiraz", False, None, "x")]
    rep = m.HostReport(target="srv", host="de.example.com", port=443, ip="1.2.3.4", probes=probes, uptime=99.0,
                       label="de.example.com · 20 کانفیگ")
    intl = m.Intl(reached=4, total=6, avg_ms=186.0)
    png1 = render_monitor_card(rep, title="سرور آلمان", subtitle="پنل اصلی", intl=intl)
    png2 = render_card("پنل اصلی", "مرزبان", [rep, rep], intl)
    for png in (png1, png2):
        assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 1000
