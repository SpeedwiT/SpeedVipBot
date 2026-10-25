"""WHOIS availability checks over TCP port 43 (RFC 3912), fully async.

    result = await whois.check("example.com")
    result.available   # True (free) / False (registered) / None (unknown: no server, timeout, odd reply)

The WHOIS server of a TLD comes from a built-in map of common registries, otherwise it is asked from
`whois.iana.org` (its `refer:` / `whois:` line) and cached per TLD for the life of the process.
Servers may be given as "host" or "host:port"; tests inject a client pointing at a local fake server
with `set_client(WhoisClient(servers={...}, iana_server="127.0.0.1", port=...))`.
"""

from __future__ import annotations

import asyncio
import contextlib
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
        r"^\s*domain name:\s*\S",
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
    r"expire[sd]?( on| date)?|expire-date|paid-till|renewal date|valid until)\s*:\s*(?P<value>\S.*?)\s*$",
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
    value = match.group("value")
    date = _DATE.search(value)
    if date:
        return f"{date.group(1)}-{date.group(2)}-{date.group(3)}"
    # e.g. "14-Sep-2028" or "2028.09.14 00:00:00": keep the raw value (short)
    return value[:32]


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
    ) -> None:
        self.servers = {k.lower(): v for k, v in (DEFAULT_SERVERS if servers is None else servers).items()}
        self.iana_server = iana_server
        self.port = port
        self.timeout = timeout
        self.query_formats = dict(QUERY_FORMATS if query_formats is None else query_formats)
        self._iana_cache: dict[str, tuple[str | None, float]] = {}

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

    async def check(self, domain: str) -> WhoisResult:
        """Availability of an ASCII (punycode) domain name. Never raises for network problems."""
        domain = domain.strip().strip(".").lower()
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
        )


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
