"""Domain feature: WHOIS client (against a local fake TCP server), reply parsing and name normalisation."""

from __future__ import annotations

import asyncio
import socket

import pytest

from app.keyboards.domain import AdDomCB, AdTldCB, DomCB, DomSvcCB
from app.services import domains, whois
from app.services.domains import DomainInputError
from app.texts import domain as texts
from app.ui.buttons import MAX_LABEL
from tests.test_domain_support import TAKEN, TAKEN_IR, FakeWhois, fake_whois  # noqa: F401

# ------------------------------------------------------------------------------------------ parsing


@pytest.mark.parametrize(
    "reply",
    [
        'No match for "EXAMPLE123.COM".\r\n>>> Last update of whois database <<<',
        "NOT FOUND\n",
        "%ERROR:101: no entries found\n",
        "Domain: example.de\nStatus: free\n",
        "No Data Found\n",
        "Domain not found.\n",
        "The domain example.me is available for registration\n",
        "The queried object does not exist: DOMAIN NOT FOUND\n",
        "No entries found for the selected source(s).\n",
    ],
)
def test_parse_available(reply):
    assert whois.parse_availability(reply) is True


@pytest.mark.parametrize(
    "reply",
    [TAKEN, TAKEN_IR, "Domain: example.de\nStatus: connect\n", "domain name: x.io\nregistrar: X\n"],
)
def test_parse_registered(reply):
    assert whois.parse_availability(reply) is False


@pytest.mark.parametrize("reply", ["", "   ", "Hello world", "WHOIS LIMIT EXCEEDED - SEE WWW.PIR.ORG/WHOIS"])
def test_parse_unknown(reply):
    assert whois.parse_availability(reply) is None


def test_parse_details():
    assert whois.parse_expiry(TAKEN) == "2030-01-15"
    assert whois.parse_expiry(TAKEN_IR) == "2027-03-01"
    assert whois.parse_expiry("Expiry date: 14-Sep-2028\n") == "2028-09-14"
    assert whois.parse_nameservers(TAKEN) == ("ns1.taken.com", "ns2.taken.com")
    assert whois.parse_nameservers(TAKEN_IR) == ("ns1.taken.ir",)
    assert whois.parse_referral("refer:  whois.verisign-grs.com\nwhois: other\n") == "whois.verisign-grs.com"
    assert whois.parse_referral("whois:        whois.nic.ir\n") == "whois.nic.ir"
    assert whois.parse_referral("no referral here") is None
    assert whois.is_rate_limited("Your query rate limit exceeded")
    excerpt = whois.excerpt("% comment\n" + TAKEN + "NOTICE: long legal text\nmore\n")
    assert "Domain Name: TAKEN.COM" in excerpt and "NOTICE" not in excerpt and "comment" not in excerpt
    assert whois.excerpt("%ERROR:101: no entries found\n") == "%ERROR:101: no entries found"
    assert len(whois.excerpt("key: value\n" * 1000)) <= whois.EXCERPT_CHARS


def test_query_format_and_hostport():
    client = whois.WhoisClient()
    assert client.query_for("whois.verisign-grs.com", "example.com") == "domain example.com"
    assert client.query_for("whois.nic.ir", "example.ir") == "example.ir"
    assert whois._split_hostport("127.0.0.1:4343", 43) == ("127.0.0.1", 4343)
    assert whois._split_hostport("whois.nic.ir", 43) == ("whois.nic.ir", 43)
    assert client.servers["com"] == "whois.verisign-grs.com" and client.servers["ir"] == "whois.nic.ir"


def test_result_roundtrip():
    result = whois.WhoisResult("x.com", False, "s", "raw", "2030-01-01", ("ns1.x.com",))
    again = whois.WhoisResult.from_dict(result.to_dict())
    assert again == result and again.status == "registered"
    assert whois.WhoisResult("x.com", None).status == "unknown"


# ------------------------------------------------------------------------------------------ client


async def test_client_available_registered_unknown(fake_whois):
    free = await whois.check("Free.COM")
    assert free.available is True and free.status == "available" and free.error is None
    assert free.server == "127.0.0.1"
    taken = await whois.check("taken.com")
    assert taken.available is False and taken.expires == "2030-01-15"
    assert taken.nameservers == ("ns1.taken.com", "ns2.taken.com")
    assert "TAKEN.COM" in taken.raw
    weird = await whois.check("weird.com")
    assert weird.available is None and weird.error == "unparsed"
    limited = await whois.check("limited.com")
    assert limited.available is None and limited.error == "rate_limited"
    assert "free.com" in fake_whois.queries


async def test_client_timeout(fake_whois):
    result = await whois.check("slow.com")
    assert result.available is None and result.error == "timeout"


async def test_client_iana_referral_is_cached(fake_whois):
    first = await whois.check("free.ir")
    second = await whois.check("taken.ir")
    assert first.available is True and second.available is False and second.expires == "2027-03-01"
    assert fake_whois.queries.count("ir") == 1  # IANA asked once per TLD
    # a TLD IANA knows nothing about -> unknown, no exception
    nothing = await whois.check("example.zzz")
    assert nothing.available is None and nothing.error == "no_server"


async def test_client_connection_refused():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()  # nothing listens on this port any more
    client = whois.WhoisClient(servers={"com": f"127.0.0.1:{port}"}, iana_server=None, timeout=1, rdap=False, doh_resolvers=())
    result = await client.check("example.com")
    assert result.available is None and result.error == "connection"
    assert (await client.check("example.org")).error == "no_server"


async def test_client_partial_answer_then_silence():
    async def handler(reader, writer):
        await reader.readline()
        writer.write(b"No match for \"X.COM\".\r\n")
        await writer.drain()
        await asyncio.sleep(3)  # never closes in time
        writer.close()

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        client = whois.WhoisClient(servers={"com": "127.0.0.1"}, port=port, timeout=0.5, rdap=False, doh_resolvers=())
        assert (await client.check("x.com")).available is True
    finally:
        server.close()
        await server.wait_closed()


async def test_whois_lookup_caches_definite_answers(fake_whois, app):
    assert (await domains.whois_lookup(app, "free.com")).available is True
    assert (await domains.whois_lookup(app, "free.com")).available is True
    assert fake_whois.queries.count("free.com") == 1
    await domains.whois_lookup(app, "weird.com")
    await domains.whois_lookup(app, "weird.com")
    assert fake_whois.queries.count("weird.com") == 2  # unknown answers are not cached


# ------------------------------------------------------------------------------------------ names


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("example.com", "example.com"),
        ("https://www.Example.com/", "example.com"),
        ("http://user@EXAMPLE.com:8080/path?q=1#x", "example.com"),
        ("  Example.COM.  ", "example.com"),
        ("my-shop24.co.ir", "my-shop24.co.ir"),
        ("دامنه.ir", "xn--mgbp1eef.ir"),
        ("xn--mgbp1eef.ir", "xn--mgbp1eef.ir"),
        ("bücher.de", "xn--bcher-kva.de"),
        ("example。com", "example.com"),
    ],
)
def test_normalize_domain(raw, expected):
    assert domains.normalize_domain(raw) == expected


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("", "empty"),
        ("   ", "empty"),
        ("example", "no_tld"),
        ("-example.com", "invalid"),
        ("example-.com", "invalid"),
        ("exa_mple.com", "invalid"),
        ("exa mple.com", "invalid"),
        ("ab--cd.com", "invalid"),
        ("a..com", "invalid"),
        ("example.123", "invalid"),
        ("a" * 64 + ".com", "too_long"),
        ("دا!منه.ir", "idna"),
    ],
)
def test_normalize_domain_rejects(raw, reason):
    with pytest.raises(DomainInputError) as err:
        domains.normalize_domain(raw)
    assert err.value.reason == reason


def test_to_unicode():
    assert domains.to_unicode("xn--mgbp1eef.ir") == "دامنه.ir"
    assert domains.to_unicode("example.com") == "example.com"
    assert domains.to_unicode("xn--zz-broken.com")  # never raises


def test_normalize_tld_and_hostname():
    assert domains.normalize_tld(".COM") == "com"
    assert domains.normalize_tld("co.ir") == "co.ir"
    assert domains.normalize_tld(".ایران") == "xn--mgba3a4f16a"
    for bad in ("", "c", "123", "a b", "-com", "a.b.c.d"):
        with pytest.raises(DomainInputError):
            domains.normalize_tld(bad)
    assert domains.normalize_hostname("NS1.Cloudflare.com.") == "ns1.cloudflare.com"
    for bad, reason in (("1.2.3.4", "ip"), ("ns1", "invalid"), ("ns 1.x.com", "invalid"), ("", "empty")):
        with pytest.raises(DomainInputError) as err:
            domains.normalize_hostname(bad)
        assert err.value.reason == reason
    assert domains.validate_nameservers(["ns1.a.com", "NS2.a.com"]) == ["ns1.a.com", "ns2.a.com"]
    with pytest.raises(DomainInputError):
        domains.validate_nameservers(["ns1.a.com", "ns1.a.com"])
    with pytest.raises(DomainInputError):
        domains.validate_nameservers(["ns1.a.com"])


def test_match_tld_longest_suffix_and_subdomains():
    from app.db.models import DomainTld

    tlds = [DomainTld(id=1, tld="ir"), DomainTld(id=2, tld="co.ir"), DomainTld(id=3, tld="com")]
    assert domains.match_tld(tlds, "shop.co.ir").tld == "co.ir"
    assert domains.match_tld(tlds, "shop.ir").tld == "ir"
    with pytest.raises(DomainInputError) as err:
        domains.match_tld(tlds, "mail.shop.com")
    assert err.value.reason == "subdomain"
    with pytest.raises(DomainInputError) as err:
        domains.match_tld(tlds, "shop.xyz")
    assert err.value.reason == "unsupported" and err.value.info["tld"] == "xyz"


# ------------------------------------------------------------------------------------------ UI contract


def test_button_labels_and_callbacks():
    labels = {name: value for name, value in vars(texts).items() if name.startswith("BTN_")}
    assert labels and all(len(v) <= MAX_LABEL for v in labels.values())
    assert all(not v[-1].isalnum() for v in labels.values())  # emoji at the end
    packed = [
        DomCB(action="mine", arg=99999).pack(),
        DomSvcCB(id=10**15, action="rpay", arg=3, tok=4_102_444_800).pack(),
        AdDomCB(action="nssave", id=10**15, arg=3, v=4).pack(),
        AdTldCB(action="delok", id=10**15, arg=3).pack(),
    ]
    assert all(len(p.encode()) <= 64 for p in packed)
    assert {p.split(":")[0] for p in packed} == {"d", "ds", "ad", "adt"}


def test_known_buttons_include_domain_group():
    from app.services.theme import known_buttons

    groups = {b.group for b in known_buttons() if b.label in (texts.BTN_SEARCH, texts.BTN_ADM_TLDS)}
    assert groups == {"domain"}


def test_fake_server_helper_is_usable():
    assert FakeWhois().client(timeout=0.3).timeout == 0.3



# ------------------------------------------------------------------------------------------------ RDAP


class FakeRdap:
    """IANA bootstrap file + an RDAP registry: `/rdap/domain/{name}` -> 200 registered / 404 free."""

    def __init__(self) -> None:
        from aiohttp import web

        self.registered = {"taken.xyz": {"ldhName": "TAKEN.XYZ", "objectClassName": "domain", "status": ["active"],
                                          "events": [{"eventAction": "registration", "eventDate": "2020-01-02T00:00:00Z"},
                                                     {"eventAction": "expiration", "eventDate": "2027-03-04T10:00:00Z"}],
                                          "nameservers": [{"ldhName": "NS1.HOST.COM"}, {"ldhName": "ns2.host.com."}],
                                          "status": ["client transfer prohibited", "active"],
                                          "secureDNS": {"delegationSigned": False},
                                          "entities": [{"roles": ["registrar"], "handle": "1234",
                                                        "vcardArray": ["vcard", [["version", {}, "text", "4.0"],
                                                                                 ["fn", {}, "text", "Example Registrar, Inc."]]]}]}}
        self.bootstrap_hits = 0
        self.limited = False
        self.app = web.Application()
        self.app.router.add_get("/dns.json", self.bootstrap)
        self.app.router.add_get("/rdap/domain/{name}", self.domain)

    async def bootstrap(self, request):
        from aiohttp import web

        self.bootstrap_hits += 1
        base = f"http://{request.host}/rdap/"
        return web.json_response({"version": "1.0", "services": [[["xyz", "online"], [base]]]})

    async def domain(self, request):
        from aiohttp import web

        if self.limited:
            return web.Response(status=429)
        record = self.registered.get(request.match_info["name"].lower())
        if record is None:
            return web.json_response({"errorCode": 404, "title": "Not Found"}, status=404)
        return web.json_response(record, content_type="application/rdap+json")


@pytest.fixture
async def rdap_server():
    from aiohttp.test_utils import TestServer

    fake = FakeRdap()
    server = TestServer(fake.app)
    await server.start_server()
    fake.url = f"http://{server.host}:{server.port}"
    yield fake
    await server.close()


async def test_rdap_registered_and_free_without_port_43(rdap_server):
    # port 43 is unusable (no WHOIS server reachable): RDAP alone decides
    client = whois.WhoisClient(servers={}, iana_server=None, timeout=2, rdap_servers={},
                               rdap_bootstrap_url=f"{rdap_server.url}/dns.json", doh_resolvers=())
    taken = await client.check("Taken.xyz")
    assert taken.available is False and taken.expires == "2027-03-04"
    assert taken.nameservers == ("ns1.host.com", "ns2.host.com") and "registered" in taken.raw
    assert taken.registrar == "Example Registrar, Inc." and taken.created == "2020-01-02"
    assert taken.statuses == ("client transfer prohibited", "active") and taken.dnssec == "unsigned"
    assert taken.source == "rdap"
    free = await client.check("free-name-123.xyz")
    assert free.available is True and free.error is None
    await client.check("other.online")
    assert rdap_server.bootstrap_hits == 1  # the bootstrap file is cached


async def test_rdap_rate_limit_and_tld_without_rdap_fall_back_to_whois(rdap_server, fake_whois):
    fake_whois.responses["unknown-zz.xyz"] = "Hello, this is not a WHOIS answer\r\n"
    client = whois.WhoisClient(servers={"com": "127.0.0.1", "xyz": "127.0.0.1"}, iana_server=None,
                               port=fake_whois.port, timeout=2, rdap_servers={},
                               rdap_bootstrap_url=f"{rdap_server.url}/dns.json", doh_resolvers=())
    # .com is not in this bootstrap: WHOIS on port 43 answers
    result = await client.check("free-zz.com")
    assert result.available is True and result.server == "127.0.0.1"
    # RDAP rate-limited: WHOIS is asked; when it cannot decide either, the RDAP problem is reported
    rdap_server.limited = True
    result = await client.check("unknown-zz.xyz")
    assert result.available is None and result.error in ("rate_limited", "unparsed")


async def test_rdap_unreachable_bootstrap_is_not_cached():
    client = whois.WhoisClient(servers={}, iana_server=None, timeout=0.5, rdap_servers={},
                               rdap_bootstrap_url="http://127.0.0.1:9/dns.json", doh_resolvers=())
    result = await client.check("example.xyz")
    assert result.available is None
    assert client._rdap_bootstrap is None



# ------------------------------------------------------------------------------------------------ DNS fallback


@pytest.fixture
async def doh_server():
    """DNS-over-HTTPS JSON API (dns.google / cloudflare style)."""
    from aiohttp import web
    from aiohttp.test_utils import TestServer

    zones = {"it.tr": ["ns1.example.net.", "ns2.example.net."], "parked.tr": []}

    async def resolve(request):
        name = request.query["name"].lower().rstrip(".")
        if name in zones:
            answer = [{"name": name + ".", "type": 2, "TTL": 300, "data": ns} for ns in zones[name]]
            return web.json_response({"Status": 0, **({"Answer": answer} if answer else {})})
        return web.json_response({"Status": 3, "Authority": [{"name": "tr.", "type": 6, "data": "ns.trabis"}]})

    app = web.Application()
    app.router.add_get("/resolve", resolve)
    server = TestServer(app)
    await server.start_server()
    yield f"http://{server.host}:{server.port}/resolve"
    await server.close()


async def test_dns_fallback_decides_when_rdap_and_whois_cannot(doh_server):
    # .tr has no RDAP and WHOIS (port 43) is unreachable here: DNS decides
    client = whois.WhoisClient(servers={"tr": "127.0.0.1:9"}, iana_server=None, timeout=0.5, rdap_servers={},
                               rdap_bootstrap_url=None, doh_resolvers=("http://127.0.0.1:9/down", doh_server))
    taken = await client.check("it.tr")
    assert taken.available is False and taken.server == "dns" and taken.nameservers == ("ns1.example.net", "ns2.example.net")
    assert (await client.check("parked.tr")).available is False
    free = await client.check("zz-free-91.tr")
    assert free.available is True and "NXDOMAIN" in free.raw


def test_trabis_whois_format():
    reply = ("** Domain Name: google.com.tr\nFrozen Status: -\n** Registrant:\n   Google LLC\n"
             "** Additional Info:\nCreated on..............: 2001-Aug-23.\nExpires on..............: 2027-Aug-22.\n")
    assert whois.parse_availability(reply) is False
    assert whois.parse_expiry(reply) == "2027-08-22"
    assert whois.parse_availability('No match found for "zz-free-91.tr"') is True
    assert whois.WhoisClient().servers["tr"] == "whois.trabis.gov.tr"



def test_whois_details_parsing_and_card():
    from zoneinfo import ZoneInfo

    from app.services import domains

    reply = ("Domain Name: GOOGLE.COM\nRegistrar: MarkMonitor Inc.\nUpdated Date: 2019-09-09T15:39:04Z\n"
             "Creation Date: 1997-09-15T04:00:00Z\nRegistry Expiry Date: 2028-09-14T04:00:00Z\n"
             "Domain Status: clientDeleteProhibited https://icann.org/epp#clientDeleteProhibited\n"
             "Domain Status: clientTransferProhibited https://icann.org/epp#clientTransferProhibited\n"
             "Name Server: NS1.GOOGLE.COM\nDNSSEC: unsigned\n")
    details = whois.parse_details(reply)
    assert details == {"registrar": "MarkMonitor Inc.", "created": "1997-09-15", "updated": "2019-09-09",
                       "statuses": ("clientDeleteProhibited", "clientTransferProhibited"), "dnssec": "unsigned"}
    assert whois.parse_details("last-updated:\t2024-06-01\nexpire-date:\t2027-03-14\n")["updated"] == "2024-06-01"
    assert whois.normalize_date("22-Aug-2027") == "2027-08-22"
    result = whois.WhoisResult("google.com", False, "x", expires="2028-09-14", nameservers=("ns1.google.com",),
                               source="whois", **details)
    card = domains.whois_details(result, ZoneInfo("Asia/Tehran"))
    for part in ("MarkMonitor Inc.", "1997-09-15 (1376/06/24)", "2028-09-14", "روز مانده", "قفل حذف",
                 "قفل انتقال", "DNSSEC: غیرفعال", "ns1.google.com", "منبع استعلام: WHOIS"):
        assert part in card, part
    assert domains.whois_details(whois.WhoisResult("free.com", True), None) == ""
    assert whois.WhoisResult.from_dict(result.to_dict()) == result
