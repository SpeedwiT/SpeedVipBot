"""Domain availability checks: RDAP over HTTPS first (RFC 9082/9083), classic WHOIS on TCP port 43 as
fallback (RFC 3912). Fully async.

    result = await whois.check("example.com")
    result.available   # True (free) / False (registered) / None (unknown: no server, timeout, odd reply)

RDAP works on servers where outgoing port 43 is blocked (common on VPS providers): the registry's RDAP
base URL comes from a small built-in map or IANA's bootstrap file (`data.iana.org/rdap/dns.json`, cached
24h); `GET {base}domain/{name}` answers 200 (registered) or 404 (free). TLDs without RDAP (e.g. .ir) and
RDAP failures fall back to WHOIS. The WHOIS server of a TLD comes from a built-in map of common
registries, otherwise it is asked from `whois.iana.org` (its `refer:` / `whois:` line) and cached per TLD.
Servers may be given as "host" or "host:port"; tests inject a client pointing at a local fake server
with `set_client(WhoisClient(servers={...}, iana_server="127.0.0.1", port=...))`.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
import re
import time
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

WHOIS_PORT = 43
IANA_SERVER = "whois.iana.org"
DEFAULT_TIMEOUT = 8.0
MAX_RESPONSE = 128 * 1024
EXCERPT_LINES = 24
EXCERPT_CHARS = 1500
IANA_CACHE_TTL = 24 * 3600
IANA_RDAP_BOOTSTRAP = "https://data.iana.org/rdap/dns.json"
# DNS-over-HTTPS resolvers (JSON API) for the last-resort check when neither RDAP nor WHOIS decides.
DOH_RESOLVERS = ("https://dns.google/resolve", "https://cloudflare-dns.com/dns-query")

# RDAP base URLs known without the bootstrap file (the rest comes from IANA's bootstrap).
DEFAULT_RDAP_SERVERS: dict[str, str] = {
    "com": "https://rdap.verisign.com/com/v1/",
    "net": "https://rdap.verisign.com/net/v1/",
    "org": "https://rdap.publicinterestregistry.org/rdap/",
}

# Registry WHOIS servers of common TLDs (the rest is discovered through IANA).
DEFAULT_SERVERS: dict[str, str] = {
    "com": "whois.verisign-grs.com",
    "net": "whois.verisign-grs.com",
    "org": "whois.pir.org",
    "ir": "whois.nic.ir",
    "io": "whois.nic.io",
    "me": "whois.nic.me",
    "xyz": "whois.nic.xyz",
    "info": "whois.nic.info",
    "biz": "whois.nic.biz",
    "co": "whois.nic.co",
    "app": "whois.nic.google",
    "dev": "whois.nic.google",
    "ai": "whois.nic.ai",
    "online": "whois.nic.online",
    "site": "whois.nic.site",
    "store": "whois.nic.store",
    "tech": "whois.nic.tech",
    "shop": "whois.nic.shop",
    "top": "whois.nic.top",
    "cloud": "whois.nic.cloud",
    "live": "whois.nic.live",
    "pro": "whois.nic.pro",
    "us": "whois.nic.us",
    "uk": "whois.nic.uk",
    "de": "whois.denic.de",
    "eu": "whois.eu",
    "fr": "whois.nic.fr",
    "nl": "whois.domain-registry.nl",
    "ru": "whois.tcinet.ru",
    "ca": "whois.cira.ca",
    "in": "whois.registry.in",
    "cc": "ccwhois.verisign-grs.com",
    "tv": "tvwhois.verisign-grs.com",
    "tr": "whois.trabis.gov.tr",
}

# Verisign answers "domain <name>" with the domain record only (no host/registrar records).
QUERY_FORMATS: dict[str, str] = {
    "whois.verisign-grs.com": "domain {domain}",
    "ccwhois.verisign-grs.com": "domain {domain}",
    "tvwhois.verisign-grs.com": "domain {domain}",
}

_FLAGS = re.IGNORECASE | re.MULTILINE

_RATE_LIMITED = [
    re.compile(p, _FLAGS)
    for p in (
        r"limit exceeded",
        r"too many (requests|queries|connections)",
        r"rate limit",
        r"quota exceeded",
        r"try again later",
        r"access denied",
    )
]

_AVAILABLE = [
    re.compile(p, _FLAGS)
    for p in (
        r"^\W*no match( for)?\b",
        r"^\W*not found\b",
        r"no entries found",
        r"^\W*status:\s*(available|free)\b",
        r"^\W*no data found",
        r"^\W*domain not found",
        r"is available for (registration|purchase)",
        r"^\W*no object found",
        r"the queried object does not exist",
        r"^\W*no matching (record|objects?)",
        r"^\W*domain (name )?(is )?not registered",
        r"^\W*(this|the) domain (name )?has not been registered",
        r"^\W*available\s*$",
    )
]

_REGISTERED = [
    re.compile(p, _FLAGS)
    for p in (
        r"^\W*domain name:\s*\S",  # also TRABIS (.tr): "** Domain Name: x.tr"
        r"^\s*domain:\s*\S",
        r"^\s*registrar:\s*\S",
        r"^\s*registry domain id:\s*\S",
        r"^\s*creation date:\s*\S",
        r"^\s*created( on)?:\s*\S",
        r"^\s*registered on:\s*\S",
        r"^\s*status:\s*(connect|active|ok|registered)\b",
        r"^\s*(name server|nserver):\s*\S",
    )
]

_EXPIRY = re.compile(
    r"^\s*(registry expiry date|registrar registration expiration date|expiration date|expiry date|"
    r"expire[sd]?( on| date)?\.*|expire-date|paid-till|renewal date|valid until)\s*:\s*(?P<value>\S.*?)\.?\s*$",
    _FLAGS,
)
_NAMESERVER = re.compile(r"^\s*(name server|nserver|nameservers?)\s*:\s*(?P<value>[A-Za-z0-9.-]+)", _FLAGS)
_DATE = re.compile(r"(\d{4})[-./](\d{2})[-./](\d{2})")
_REFER = re.compile(r"^\s*(refer|whois):\s*(?P<server>\S+)", _FLAGS)
_EXCERPT_STOP = (">>>", "notice:", "terms of use", "url of the icann", "for more information on whois status")


class WhoisError(Exception):
    """Network-level failure. reason: connection | timeout"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class WhoisResult:
    domain: str
    available: bool | None  # True free, False registered, None unknown
    server: str | None = None
    raw: str = ""  # short, readable excerpt of the reply
    expires: str | None = None  # registry expiry date as YYYY-MM-DD (registered domains)
    nameservers: tuple[str, ...] = field(default_factory=tuple)
    error: str | None = None  # no_server | connection | timeout | rate_limited | unparsed
    registrar: str | None = None
    created: str | None = None  # YYYY-MM-DD when parseable
    updated: str | None = None
    statuses: tuple[str, ...] = field(default_factory=tuple)  # EPP status codes (clientTransferProhibited, ...)
    dnssec: str | None = None  # "signed" / "unsigned" / raw value
    source: str | None = None  # rdap | whois | dns

    @property
    def status(self) -> str:
        if self.available is True:
            return "available"
        if self.available is False:
            return "registered"
        return "unknown"

    def to_dict(self) -> dict:
        return {
            "domain": self.domain,
            "available": self.available,
            "server": self.server,
            "raw": self.raw,
            "expires": self.expires,
            "nameservers": list(self.nameservers),
            "error": self.error,
            "registrar": self.registrar,
            "created": self.created,
            "updated": self.updated,
            "statuses": list(self.statuses),
            "dnssec": self.dnssec,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: dict) -> WhoisResult:
        return cls(
            domain=str(data.get("domain", "")),
            available=data.get("available"),
            server=data.get("server"),
            raw=str(data.get("raw") or ""),
            expires=data.get("expires"),
            nameservers=tuple(data.get("nameservers") or ()),
            error=data.get("error"),
            registrar=data.get("registrar"),
            created=data.get("created"),
            updated=data.get("updated"),
            statuses=tuple(data.get("statuses") or ()),
            dnssec=data.get("dnssec"),
            source=data.get("source"),
        )


# ---------------------------------------------------------------------------------------- parsing


def parse_availability(text: str) -> bool | None:
    """True when the reply says the domain is free, False when it describes a registration."""
    if not text or not text.strip():
        return None
    if any(p.search(text) for p in _AVAILABLE):
        return True
    if any(p.search(text) for p in _REGISTERED):
        return False
    return None


def is_rate_limited(text: str) -> bool:
    return any(p.search(text or "") for p in _RATE_LIMITED)


def parse_expiry(text: str) -> str | None:
    match = _EXPIRY.search(text or "")
    if not match:
        return None
    return normalize_date(match.group("value"))


_MONTHS = {m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct",
                                         "nov", "dec"), 1)}
_TEXT_DATE = re.compile(r"(\d{4})[-./ ]([A-Za-z]{3})[A-Za-z]*[-./ ](\d{1,2})|(\d{1,2})[-./ ]([A-Za-z]{3})[A-Za-z]*[-./ ](\d{4})")


def normalize_date(value: str | None) -> str | None:
    """'2027-08-22T10:00:00Z' / '2027.08.22' / '2027-Aug-22' / '22-Aug-2027' -> '2027-08-22' (else raw, short)."""
    if not value:
        return None
    value = value.strip().rstrip(".")
    match = _DATE.search(value)
    if match:
        return f"{match.group(1)}-{match.group(2)}-{match.group(3)}"
    match = _TEXT_DATE.search(value)
    if match:
        year, month, day = (match.group(1), match.group(2), match.group(3)) if match.group(1) else (
            match.group(6), match.group(5), match.group(4))
        number = _MONTHS.get(month.lower()[:3])
        if number:
            return f"{year}-{number:02d}-{int(day):02d}"
    return value[:32] or None


def _first(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text or "")
    return match.group("value").strip() if match else None


_REGISTRAR = re.compile(r"^\s*(registrar|sponsoring registrar|registrar name|registrar organization)\s*:\s*(?P<value>\S.*?)\s*$", _FLAGS)
_CREATED = re.compile(
    r"^\W*(creation date|created( on| date)?\.*|registered on|registration (date|time)|domain registration date)"
    r"\s*:\s*(?P<value>\S.*?)\s*$", _FLAGS)
_UPDATED = re.compile(r"^\W*(updated date|last updated|last modified|last-updated|last-update|changed|modified)\.*\s*:\s*(?P<value>\S.*?)\s*$", _FLAGS)
_STATUS = re.compile(r"^\s*(domain status|status|state)\s*:\s*(?P<value>[A-Za-z][A-Za-z ,-]*?)(\s+https?://\S+|\s+\(.*\))?\s*$", _FLAGS)
_DNSSEC = re.compile(r"^\s*dnssec\s*:\s*(?P<value>\S.*?)\s*$", _FLAGS)


def parse_details(text: str) -> dict:
    """Registrar, dates, EPP statuses and DNSSEC from a WHOIS reply (missing ones are None/empty)."""
    statuses: list[str] = []
    for match in _STATUS.finditer(text or ""):
        for part in re.split(r"[,\s]+", match.group("value")):
            if part and part.lower() not in ("ok",) and part not in statuses and len(statuses) < 12:
                statuses.append(part)
            elif part.lower() == "ok" and "ok" not in statuses:
                statuses.append("ok")
    return {
        "registrar": (_first(_REGISTRAR, text) or None),
        "created": normalize_date(_first(_CREATED, text)),
        "updated": normalize_date(_first(_UPDATED, text)),
        "statuses": tuple(statuses),
        "dnssec": _first(_DNSSEC, text),
    }


def parse_nameservers(text: str) -> tuple[str, ...]:
    found: list[str] = []
    for match in _NAMESERVER.finditer(text or ""):
        host = match.group("value").strip(".").lower()
        if host and host not in found:
            found.append(host)
    return tuple(found[:8])


def parse_referral(text: str) -> str | None:
    """IANA answer -> the TLD's WHOIS server (`refer:` preferred over `whois:`)."""
    refer = whois = None
    for match in _REFER.finditer(text or ""):
        key = match.group(1).lower()
        if key == "refer" and refer is None:
            refer = match.group("server")
        elif key == "whois" and whois is None:
            whois = match.group("server")
    return refer or whois


def excerpt(text: str) -> str:
    """The useful 'key: value' part of a reply, without legal notices and comments."""
    lines: list[str] = []
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        lowered = line.lower()
        if lowered.startswith(_EXCERPT_STOP):
            break
        if line.startswith(("%", "#")):
            continue
        lines.append(line)
        if len(lines) >= EXCERPT_LINES:
            break
    if not lines:  # e.g. "%ERROR:101: no entries found": show the first lines as they are
        lines = [line.strip() for line in (text or "").splitlines() if line.strip()][:6]
    result = "\n".join(lines)
    return result if len(result) <= EXCERPT_CHARS else result[: EXCERPT_CHARS - 1] + "…"


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def _split_hostport(value: str, default_port: int) -> tuple[str, int]:
    host, sep, port = value.rpartition(":")
    if sep and host and port.isdigit() and not host.endswith(":"):
        return host.strip("[]"), int(port)
    return value, default_port


# ---------------------------------------------------------------------------------------- client


class WhoisClient:
    def __init__(
        self,
        servers: dict[str, str] | None = None,
        *,
        iana_server: str | None = IANA_SERVER,
        port: int = WHOIS_PORT,
        timeout: float = DEFAULT_TIMEOUT,
        query_formats: dict[str, str] | None = None,
        rdap: bool = True,
        rdap_servers: dict[str, str] | None = None,
        rdap_bootstrap_url: str | None = IANA_RDAP_BOOTSTRAP,
        doh_resolvers: tuple[str, ...] | None = DOH_RESOLVERS,
    ) -> None:
        self.servers = {k.lower(): v for k, v in (DEFAULT_SERVERS if servers is None else servers).items()}
        self.iana_server = iana_server
        self.port = port
        self.timeout = timeout
        self.query_formats = dict(QUERY_FORMATS if query_formats is None else query_formats)
        self._iana_cache: dict[str, tuple[str | None, float]] = {}
        self.rdap = rdap
        self.rdap_servers = {
            k.lower(): v for k, v in (DEFAULT_RDAP_SERVERS if rdap_servers is None else rdap_servers).items()
        }
        self.rdap_bootstrap_url = rdap_bootstrap_url
        self._rdap_bootstrap: tuple[dict[str, str], float] | None = None
        self.doh_resolvers = tuple(doh_resolvers or ())

    async def raw_query(self, server: str, query: str) -> str:
        """Send one query and read the reply until the server closes the connection."""
        host, port = _split_hostport(server, self.port)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.timeout
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), self.timeout)
        except (OSError, asyncio.TimeoutError) as exc:
            raise WhoisError("timeout" if isinstance(exc, asyncio.TimeoutError) else "connection") from exc
        chunks: list[bytes] = []
        total = 0
        try:
            writer.write((query + "\r\n").encode("utf-8"))
            await asyncio.wait_for(writer.drain(), max(0.1, deadline - loop.time()))
            while total < MAX_RESPONSE:
                remaining = deadline - loop.time()
                if remaining <= 0:
                    raise asyncio.TimeoutError
                chunk = await asyncio.wait_for(reader.read(8192), remaining)
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
        except asyncio.TimeoutError as exc:
            if not chunks:
                raise WhoisError("timeout") from exc
            # The server sent an answer but kept the connection open: use what we have.
        except OSError as exc:
            if not chunks:
                raise WhoisError("connection") from exc
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(writer.wait_closed(), 1)
        return _decode(b"".join(chunks))

    async def server_for(self, tld: str) -> str | None:
        """WHOIS server of a top-level domain ('com', 'ir', 'xn--mgba3a4f16a')."""
        tld = tld.lower().strip(".")
        if tld in self.servers:
            return self.servers[tld]
        cached = self._iana_cache.get(tld)
        if cached is not None and time.monotonic() - cached[1] < IANA_CACHE_TTL:
            return cached[0]
        if not self.iana_server:
            return None
        try:
            reply = await self.raw_query(self.iana_server, tld)
        except WhoisError as exc:
            logger.warning("IANA WHOIS lookup for .%s failed: %s", tld, exc.reason)
            return None  # not cached: try again next time
        server = parse_referral(reply)
        self._iana_cache[tld] = (server, time.monotonic())
        return server

    def query_for(self, server: str, domain: str) -> str:
        host, _ = _split_hostport(server, self.port)
        return self.query_formats.get(host.lower(), "{domain}").format(domain=domain)

    # ------------------------------------------------------------------ RDAP

    async def _http_get(self, url: str, *, params: dict[str, str] | None = None,
                        accept: str = "application/rdap+json, application/json") -> tuple[int, object]:
        """(status, parsed JSON or None). Raises WhoisError on network problems."""
        import aiohttp

        try:
            timeout = aiohttp.ClientTimeout(total=self.timeout)
            async with aiohttp.ClientSession(timeout=timeout, trust_env=True) as session:
                async with session.get(url, params=params, headers={"Accept": accept}, allow_redirects=True) as resp:
                    body: object = None
                    if resp.status == 200:
                        with contextlib.suppress(Exception):
                            body = await resp.json(content_type=None)
                    return resp.status, body
        except asyncio.TimeoutError as exc:
            raise WhoisError("timeout") from exc
        except (aiohttp.ClientError, OSError, ValueError) as exc:
            raise WhoisError("connection") from exc

    async def rdap_base(self, tld: str) -> str | None:
        """RDAP base URL of a TLD (built-in map, then IANA's bootstrap file); None when it has no RDAP."""
        tld = tld.lower().strip(".")
        if tld in self.rdap_servers:
            return self.rdap_servers[tld]
        if not self.rdap_bootstrap_url:
            return None
        if self._rdap_bootstrap is None or time.monotonic() - self._rdap_bootstrap[1] > IANA_CACHE_TTL:
            try:
                status, data = await self._http_get(self.rdap_bootstrap_url)
            except WhoisError as exc:
                logger.warning("RDAP bootstrap download failed: %s", exc.reason)
                return None  # not cached: try again next time
            mapping: dict[str, str] = {}
            if status == 200 and isinstance(data, dict):
                for entry in data.get("services") or []:
                    if isinstance(entry, list) and len(entry) == 2 and entry[1]:
                        urls = [u for u in entry[1] if isinstance(u, str)]
                        base = next((u for u in urls if u.startswith("https://")), urls[0] if urls else None)
                        for name in entry[0]:
                            if base and isinstance(name, str):
                                mapping[name.lower()] = base
            if not mapping:
                return None
            self._rdap_bootstrap = (mapping, time.monotonic())
        return self._rdap_bootstrap[0].get(tld)

    async def rdap_check(self, domain: str) -> WhoisResult | None:
        """RDAP answer, or None when the TLD has no RDAP service."""
        base = await self.rdap_base(domain.rsplit(".", 1)[-1])
        if not base:
            return None
        url = f"{base.rstrip('/')}/domain/{domain}"
        try:
            status, data = await self._http_get(url)
        except WhoisError as exc:
            logger.info("RDAP %s failed: %s", domain, exc.reason)
            return WhoisResult(domain, None, base, error=exc.reason)
        if status == 404:
            return WhoisResult(domain, True, base, raw="RDAP: 404 Not Found (no registration)", source="rdap")
        if status == 200 and isinstance(data, dict) and str(data.get("ldhName") or data.get("objectClassName") or ""):
            events: dict[str, str] = {}
            for event in data.get("events") or []:
                if isinstance(event, dict) and event.get("eventDate"):
                    events[str(event.get("eventAction", "")).lower()] = normalize_date(str(event["eventDate"])) or ""
            expires = events.get("expiration") or None
            nameservers = tuple(
                str(ns.get("ldhName")).lower().rstrip(".")
                for ns in data.get("nameservers") or []
                if isinstance(ns, dict) and ns.get("ldhName")
            )
            statuses = tuple(str(x) for x in data.get("status") or [] if x)[:12]
            secure = data.get("secureDNS") if isinstance(data.get("secureDNS"), dict) else {}
            dnssec = None
            if "delegationSigned" in secure:
                dnssec = "signed" if secure.get("delegationSigned") else "unsigned"
            raw = f"RDAP: {data.get('ldhName') or domain} registered" + (f" ({', '.join(statuses)})" if statuses else "")
            return WhoisResult(
                domain, False, base, raw=raw, expires=expires, nameservers=nameservers,
                registrar=_rdap_registrar(data), created=events.get("registration") or None,
                updated=events.get("last changed") or None,
                statuses=statuses, dnssec=dnssec, source="rdap",
            )
        return WhoisResult(domain, None, base, error="rate_limited" if status == 429 else "unparsed")

    # ------------------------------------------------------------------ DNS (last resort)

    async def dns_check(self, domain: str) -> WhoisResult | None:
        """Ask public DNS-over-HTTPS resolvers whether the name is delegated.

        NXDOMAIN under a TLD that answers -> nobody holds the name (available); NS records (or any
        answer) -> it is registered. Works on servers where WHOIS port 43 is blocked and for TLDs
        without RDAP (e.g. .tr, .ir). None when no resolver answered."""
        for resolver in self.doh_resolvers:
            try:
                status, data = await self._http_get(
                    resolver, params={"name": domain, "type": "NS"}, accept="application/dns-json"
                )
            except WhoisError as exc:
                logger.info("DNS check of %s via %s failed: %s", domain, resolver, exc.reason)
                continue
            if status != 200 or not isinstance(data, dict) or not isinstance(data.get("Status"), int):
                continue
            rcode = data["Status"]
            if rcode == 3:  # NXDOMAIN: the registry has no such name
                return WhoisResult(domain, True, "dns", raw="DNS: NXDOMAIN (no delegation for this name)", source="dns")
            if rcode == 0:
                nameservers = tuple(
                    str(a.get("data", "")).lower().rstrip(".")
                    for a in data.get("Answer") or []
                    if isinstance(a, dict) and a.get("type") == 2 and a.get("data")
                )
                if nameservers or data.get("Answer"):
                    return WhoisResult(domain, False, "dns", raw="DNS: the name is delegated (registered)",
                                       nameservers=nameservers, source="dns")
                # NOERROR without records: the name exists in some form but has no NS of its own.
                return WhoisResult(domain, False, "dns", raw="DNS: the name exists (registered)", source="dns")
        return None

    # ------------------------------------------------------------------ public

    async def check(self, domain: str) -> WhoisResult:
        """Availability of an ASCII (punycode) domain name: RDAP first, WHOIS as fallback. Never raises."""
        domain = domain.strip().strip(".").lower()
        rdap_result = await self.rdap_check(domain) if self.rdap else None
        if rdap_result is not None and rdap_result.available is not None:
            return await self._with_nameservers(rdap_result)
        whois_result = await self.whois_check(domain)
        if whois_result.available is not None:
            return await self._with_nameservers(whois_result)
        dns_result = await self.dns_check(domain) if self.doh_resolvers else None
        if dns_result is not None:
            return dns_result
        if rdap_result is not None:
            return rdap_result  # nothing could decide: report the RDAP problem (https is the primary path)
        return whois_result

    async def _with_nameservers(self, result: WhoisResult) -> WhoisResult:
        """Registered domains whose registry answer listed no nameservers get them from DNS."""
        if result.available is not False or result.nameservers or not self.doh_resolvers:
            return result
        dns_result = await self.dns_check(result.domain)
        if dns_result is not None and dns_result.nameservers:
            return dataclasses.replace(result, nameservers=dns_result.nameservers)
        return result

    async def whois_check(self, domain: str) -> WhoisResult:
        """Classic WHOIS on TCP port 43."""
        tld = domain.rsplit(".", 1)[-1]
        server = await self.server_for(tld)
        if not server:
            return WhoisResult(domain, None, error="no_server")
        try:
            reply = await self.raw_query(server, self.query_for(server, domain))
        except WhoisError as exc:
            logger.info("WHOIS %s via %s failed: %s", domain, server, exc.reason)
            return WhoisResult(domain, None, server, error=exc.reason)
        available = parse_availability(reply)
        error = None
        if available is None:
            error = "rate_limited" if is_rate_limited(reply) else "unparsed"
        return WhoisResult(
            domain,
            available,
            server,
            raw=excerpt(reply),
            expires=parse_expiry(reply) if available is False else None,
            nameservers=parse_nameservers(reply) if available is False else (),
            error=error,
            source="whois",
            **(parse_details(reply) if available is False else {}),
        )


def _rdap_registrar(data: dict) -> str | None:
    """Name of the entity with the "registrar" role (vCard `fn`), else its handle."""
    for entity in data.get("entities") or []:
        if not isinstance(entity, dict) or "registrar" not in [str(r).lower() for r in entity.get("roles") or []]:
            continue
        vcard = entity.get("vcardArray")
        if isinstance(vcard, list) and len(vcard) == 2 and isinstance(vcard[1], list):
            for item in vcard[1]:
                if isinstance(item, list) and len(item) >= 4 and item[0] == "fn" and str(item[3]).strip():
                    return str(item[3]).strip()[:80]
        if entity.get("handle"):
            return str(entity["handle"])[:80]
    return None


_client: WhoisClient | None = None


def get_client() -> WhoisClient:
    global _client
    if _client is None:
        _client = WhoisClient()
    return _client


def set_client(client: WhoisClient | None) -> None:
    """Replace the shared client (tests point it at a local fake server); None restores the default."""
    global _client
    _client = client


async def check(domain: str) -> WhoisResult:
    return await get_client().check(domain)


__all__ = [
    "DEFAULT_RDAP_SERVERS",
    "DEFAULT_SERVERS",
    "WhoisClient",
    "WhoisError",
    "WhoisResult",
    "check",
    "excerpt",
    "get_client",
    "is_rate_limited",
    "parse_availability",
    "parse_expiry",
    "parse_nameservers",
    "parse_referral",
    "set_client",
]
