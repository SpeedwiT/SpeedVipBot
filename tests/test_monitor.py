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


def test_aurora_card_renders_png():
    from app.utils.monitorcards import render
    probes = [m.Probe("ir1", "ir", "Iran", "Tehran", True, 24.1), m.Probe("ir2", "ir", "Iran", "", False, None, "x")]
    de = m.HostReport(target="vless://x@de.example.com:443#DE-Reality", host="de.example.com", port=443,
                      probes=probes, uptime=99.0, cc="de", country="آلمان", inbound="DE-Reality", count=20)
    tr = m.HostReport(target="tr.example.com", host="tr.example.com", port=443, probes=[], cc="tr",
                      country="ترکیه", inbound="TR-Direct", count=3)
    intl = m.Intl(reached=4, total=6, avg_ms=186.0)
    png = render("پنل اصلی", "مرزبان · ۲ سرور", [de, tr], intl)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 1000
    # renders fine with no reports and no intl too
    assert render("خالی", "", [], None)[:8] == b"\x89PNG\r\n\x1a\n"


def test_inbound_name_and_detection():
    assert m.inbound_name("vless://uuid@de.host.com:2096?type=ws#%F0%9F%87%A9%F0%9F%87%AA%20Germany-1") == "🇩🇪 Germany-1"
    assert m.inbound_name("vless://uuid@de.host.com:2096") == ""
    from app.services import geo
    assert geo.detect("🇩🇪 Reality")[0] == "de"
    assert geo.detect("Netherlands-WS")[0] == "nl"
    assert geo.detect("هلند ۰۱")[0] == "nl"
    assert geo.detect("random-name", host="us1.speedit.ir")[0] == "us"
    assert geo.detect("", host="")[0] == ""
    assert geo.flag("de") == "🇩🇪"


def test_parse_subscription_plain_and_base64():
    import base64 as _b64
    links = (
        "vless://a@de.host.com:443?type=ws#%F0%9F%87%A9%F0%9F%87%AA%20Germany-Reality\n"
        "vless://a@nl.host.com:2096#Netherlands-WS\n"
        "trojan://p@de.host.com:443#%F0%9F%87%A9%F0%9F%87%AA%20Germany-Reality\n"  # dup (host+name)
    )
    # plain text
    t1 = m.parse_subscription(links)
    hosts = {t.host for t in t1}
    assert hosts == {"de.host.com", "nl.host.com"}  # duplicate collapsed
    de = next(t for t in t1 if t.host == "de.host.com")
    assert de.cc == "de" and de.inbound == "🇩🇪 Germany-Reality"
    # base64-wrapped (xray style)
    t2 = m.parse_subscription(_b64.b64encode(links.encode()).decode())
    assert {t.host for t in t2} == hosts
    assert m.parse_subscription("") == []


def test_group_targets_by_server():
    rows = [
        # one account with two inbounds on two servers
        (None, ["vless://a@de.host.com:443#🇩🇪 DE-Reality", "vless://a@nl.host.com:443#Netherlands-WS"]),
        # another account, same German server
        (None, ["vless://b@de.host.com:443#🇩🇪 DE-Reality"]),
        # an account with only a sub_url (no inbound fragment); country from the host label
        ("https://fi.host.com/sub/token", None),
    ]
    targets = m.group_targets(rows)
    by_host = {t.host: t for t in targets}
    assert by_host["de.host.com"].count == 2  # two accounts on the German server
    assert by_host["de.host.com"].cc == "de" and by_host["de.host.com"].inbound == "🇩🇪 DE-Reality"
    assert by_host["nl.host.com"].cc == "nl"
    assert by_host["fi.host.com"].cc == "fi"  # detected from the host label
    # named countries sort before unknown; here all are named
    assert all(t.country for t in targets)
