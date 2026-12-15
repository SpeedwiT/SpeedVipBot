"""Bot (installation) license: the bot only works while it has a valid license.

How it works
* The seller signs codes with an Ed25519 private key; every bot checks them with the public key in
  `app.core.vendor`, so codes cannot be made or changed by anyone else.
* A code has its length in days (0 = permanent), an activation deadline and optionally the bot it is for
  (the numeric bot ID, the part of BOT_TOKEN before ":"; 0 = the first bot that activates it). A new code
  adds its days after the end of the current period.
* The seller's own installation has LICENSE_SIGNING_KEY in .env ("vendor mode"): it always runs, issues
  and sells codes and runs the license server (app.services.licserver). Customers install from that server
  with their code; activation is confirmed online (one bot per code, signed "lease"), and every few hours
  the bot asks the server whether its license was revoked. Answers of the server are signed with the same
  key, so a fake server cannot unlock anything. Codes made for one bot ID also activate offline.
* Creator login: a short-lived token signed by the seller for one Telegram account (and one bot or all
  bots). Sending it to any installation with `/creator` gives that account full access there, including a
  creator panel that can stop/restart the bot.
* Without an active license, or when stopped by a creator, or when the server clock was set back, the bot
  answers users with "not active" and shows admins only the license screen; background jobs stop too.
* Customer bots must hear from the license server: every couple of minutes they send a random challenge
  and need the seller's signed answer. A code the seller disabled or deleted stops the bot within minutes,
  and a bot that has had no signed answer for ONLINE_GRACE (server gone, blocked, or a fake server) stops
  as well. When the seller moves the server, the bot learns the new addresses from the signed answers;
  its admins can also enter a new address (answers are signed, so a wrong address unlocks nothing).
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import json
import logging
import os
import re
import secrets
import struct
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import aiohttp
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import vendor
from app.core.context import App
from app.db.enums import ServiceStatus
from app.db.models import BotLicenseActivation, IssuedBotLicense, Service
from app.services.settings import K

logger = logging.getLogger(__name__)

LICENSE_PREFIX = "SVL-"
CREATOR_PREFIX = "SVC-"
VERSION = 1
KIND_LICENSE = 1
KIND_CREATOR = 2
_LICENSE_FMT = ">BBQHIIQ"  # version, kind, bot_id, days, activate_before, issued_at, nonce
_CREATOR_FMT = ">BBQQIQ"  # version, kind, user_id, bot_id (0 = all), expires_at, nonce
SIG_SIZE = 64
MAX_DAYS = 3650
MAX_DEADLINE_DAYS = 365
CREATOR_TOKEN_MINUTES = 30
CLOCK_TOLERANCE = 6 * 3600  # server clock may go back this much before the bot locks itself
CLOCK_WRITE_EVERY = 600
STATUS_TTL = 20.0
CREATOR_TRIES_KEY = "vipbot:creator:tries:{user_id}"
CREATOR_USED_KEY = "vipbot:creator:used:{nonce}"
CREATOR_MAX_TRIES = 5
ONLINE_GRACE = 12 * 3600  # customer bots stop after this long without a signed answer of the license server
CHECK_EVERY = 120  # seconds between online checks (bot process)
MAX_SERVERS = 6
DEFAULT_SERVER_PORT = 8787  # license server default port, used as a connection fallback


class BotLicenseError(Exception):
    """reason: invalid | wrong_bot | deadline | used | revoked | server | not_vendor | expired | wrong_user |
    too_many"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True)
class LicenseCode:
    bot_id: int
    days: int  # 0 = permanent
    activate_before: datetime
    issued_at: datetime
    nonce: int

    @property
    def permanent(self) -> bool:
        return self.days == 0


@dataclass(frozen=True)
class CreatorToken:
    user_id: int
    bot_id: int  # 0 = every bot
    expires_at: datetime
    nonce: int


@dataclass(frozen=True)
class Status:
    active: bool
    vendor: bool = False
    permanent: bool = False
    locked: bool = False
    lock_reason: str = ""
    clock_problem: bool = False
    activated_at: datetime | None = None  # first activation of the current continuous period
    expires_at: datetime | None = None  # end of the current period (None = permanent / never active)
    last: BotLicenseActivation | None = None  # latest activation
    activations: int = 0
    void: str = ""  # revoked | deleted | used: every code of this bot was disabled/deleted by the seller
    void_note: str = ""  # the seller's reason
    offline: bool = False  # no signed answer of the license server for ONLINE_GRACE
    verified_at: datetime | None = None  # last signed answer of the license server

    @property
    def reason(self) -> str:
        """none | vendor | locked | clock | revoked | deleted | used | offline | missing | expired"""
        if self.vendor:
            return "vendor"
        if self.locked:
            return "locked"
        if self.clock_problem:
            return "clock"
        if self.active:
            return "none"
        if self.void:
            return self.void
        if self.offline:
            return "offline"
        return "expired" if self.last is not None else "missing"


def now() -> datetime:
    return datetime.now(timezone.utc)


def _ts(value: datetime) -> int:
    return int(value.timestamp())


def _dt(value: int) -> datetime:
    return datetime.fromtimestamp(value, tz=timezone.utc)


def _b64encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _b64decode(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ---------------------------------------------------------------------------- keys


def public_key() -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(_b64decode(vendor.VENDOR_PUBLIC_KEY))


def load_private_key(text: str) -> Ed25519PrivateKey | None:
    """The seller's key from LICENSE_SIGNING_KEY, or None if it is malformed or not the published key."""
    try:
        key = Ed25519PrivateKey.from_private_bytes(_b64decode(text.strip()))
    except (ValueError, binascii.Error):
        return None
    from cryptography.hazmat.primitives import serialization

    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return key if _b64encode(raw) == vendor.VENDOR_PUBLIC_KEY.rstrip("=") else None


_vendor_keys: dict[str, Ed25519PrivateKey | None] = {}


def signing_key(app: App) -> Ed25519PrivateKey | None:
    secret = app.config.license_signing_key
    if secret is None or not secret.get_secret_value().strip():
        return None
    text = secret.get_secret_value()
    if text not in _vendor_keys:
        key = load_private_key(text)
        if key is None:
            logger.error("LICENSE_SIGNING_KEY does not match the seller's public key; it is ignored")
        _vendor_keys[text] = key
    return _vendor_keys[text]


def is_vendor(app: App) -> bool:
    return signing_key(app) is not None


def fingerprint() -> str:
    return vendor.VENDOR_PUBLIC_KEY[:8]


# ---------------------------------------------------------------------------- codes


def _clean(text: str | None) -> str:
    return "".join((text or "").split())


def sign_license(key: Ed25519PrivateKey, *, bot_id: int, days: int, deadline_days: int) -> tuple[str, LicenseCode]:
    if not 0 <= days <= MAX_DAYS or not 1 <= deadline_days <= MAX_DEADLINE_DAYS or bot_id < 0:
        raise ValueError("days/deadline/bot id out of range")
    issued = now().replace(microsecond=0)
    code = LicenseCode(
        bot_id=bot_id, days=days, activate_before=issued + timedelta(days=deadline_days), issued_at=issued,
        nonce=secrets.randbits(63),
    )
    payload = struct.pack(
        _LICENSE_FMT, VERSION, KIND_LICENSE, code.bot_id, code.days, _ts(code.activate_before),
        _ts(code.issued_at), code.nonce,
    )
    return LICENSE_PREFIX + _b64encode(payload + key.sign(payload)), code


def _verified(text: str | None, prefix: str, size: int) -> bytes:
    raw = _clean(text)
    if not raw.upper().startswith(prefix):
        raise BotLicenseError("invalid")
    try:
        data = _b64decode(raw[len(prefix):])
    except (ValueError, binascii.Error):
        raise BotLicenseError("invalid") from None
    if len(data) != size + SIG_SIZE:
        raise BotLicenseError("invalid")
    payload, signature = data[:size], data[size:]
    try:
        public_key().verify(signature, payload)
    except InvalidSignature:
        raise BotLicenseError("invalid") from None
    return payload


def parse_license(text: str | None) -> LicenseCode:
    payload = _verified(text, LICENSE_PREFIX, struct.calcsize(_LICENSE_FMT))
    version, kind, bot_id, days, deadline, issued, nonce = struct.unpack(_LICENSE_FMT, payload)
    if version != VERSION or kind != KIND_LICENSE:
        raise BotLicenseError("invalid")
    return LicenseCode(bot_id=bot_id, days=days, activate_before=_dt(deadline), issued_at=_dt(issued), nonce=nonce)


def sign_creator_token(key: Ed25519PrivateKey, *, user_id: int, bot_id: int = 0,
                       minutes: int = CREATOR_TOKEN_MINUTES) -> tuple[str, CreatorToken]:
    token = CreatorToken(
        user_id=user_id, bot_id=bot_id, expires_at=now().replace(microsecond=0) + timedelta(minutes=minutes),
        nonce=secrets.randbits(63),
    )
    payload = struct.pack(_CREATOR_FMT, VERSION, KIND_CREATOR, token.user_id, token.bot_id, _ts(token.expires_at),
                          token.nonce)
    return CREATOR_PREFIX + _b64encode(payload + key.sign(payload)), token


def parse_creator_token(text: str | None) -> CreatorToken:
    payload = _verified(text, CREATOR_PREFIX, struct.calcsize(_CREATOR_FMT))
    version, kind, user_id, bot_id, expires, nonce = struct.unpack(_CREATOR_FMT, payload)
    if version != VERSION or kind != KIND_CREATOR:
        raise BotLicenseError("invalid")
    return CreatorToken(user_id=user_id, bot_id=bot_id, expires_at=_dt(expires), nonce=nonce)


def sign_message(key: Ed25519PrivateKey, data: dict) -> str:
    """Signed JSON (license server answers): base64(json).base64(signature)."""
    payload = json.dumps(data, separators=(",", ":"), sort_keys=True).encode()
    return _b64encode(payload) + "." + _b64encode(key.sign(payload))


def verify_message(text: str | None) -> dict:
    try:
        body, signature = (text or "").split(".", 1)
        payload = _b64decode(body)
        public_key().verify(_b64decode(signature), payload)
        data = json.loads(payload)
    except (ValueError, InvalidSignature, binascii.Error, UnicodeDecodeError):
        raise BotLicenseError("invalid") from None
    if not isinstance(data, dict):
        raise BotLicenseError("invalid")
    return data


def looks_like_license(text: str | None) -> bool:
    return _clean(text).upper().startswith(LICENSE_PREFIX)


# ---------------------------------------------------------------------------- vendor (seller's bot)


async def issue(
    app: App, session: AsyncSession, *, bot_id: int, days: int, deadline_days: int, admin_id: int | None,
    note: str | None = None, buyer_id: int | None = None, plan_id: int | None = None, invoice_id: int | None = None,
    service_id: int | None = None, renewal: bool = False,
) -> IssuedBotLicense:
    key = signing_key(app)
    if key is None:
        raise BotLicenseError("not_vendor")
    text, code = sign_license(key, bot_id=bot_id, days=days, deadline_days=deadline_days)
    item = IssuedBotLicense(
        nonce=code.nonce, bot_id=bot_id, days=days, activate_before=code.activate_before, code=text,
        buyer_id=buyer_id, plan_id=plan_id, invoice_id=invoice_id, created_by=admin_id, note=note,
        service_id=service_id, renewal=renewal,
    )
    session.add(item)
    await session.flush()
    if service_id is not None:
        await recompute_service(session, service_id)
    return item


async def service_codes(session: AsyncSession, service_id: int) -> list[IssuedBotLicense]:
    rows = await session.execute(
        select(IssuedBotLicense).where(IssuedBotLicense.service_id == service_id).order_by(IssuedBotLicense.id)
    )
    return list(rows.scalars().all())


def service_bot(codes: list[IssuedBotLicense]) -> IssuedBotLicense | None:
    """The code that bound the service to a customer's bot (the first activation)."""
    bound = [c for c in codes if c.bound_bot_id is not None]
    return min(bound, key=lambda c: c.bound_at or now()) if bound else None


async def recompute_service(session: AsyncSession, service_id: int) -> Service | None:
    """Status and end date of a bought bot license («سرویس‌های من») from its codes: the period starts at the
    first activation; renewal codes add their days after the end (as the customer's bot stacks them)."""
    service = await session.get(Service, service_id)
    if service is None:
        return None
    codes = await service_codes(session, service_id)
    valid = [c for c in codes if not c.revoked]
    first = service_bot(valid)
    if codes and not valid:
        service.status = ServiceStatus.SUSPENDED.value
    elif first is None:
        service.status = ServiceStatus.PENDING.value
        service.expires_at = None
    elif any(c.days == 0 for c in valid if c.bound_bot_id is not None or c.renewal):
        service.status = ServiceStatus.ACTIVE.value
        service.expires_at = None
    else:
        end = first.bound_at or now()
        for code in valid:
            if code.bound_bot_id is None and not code.renewal:
                continue  # an unused extra code (not activated yet) adds nothing
            end = end + timedelta(days=code.days)
        service.expires_at = end
        old = service.status
        service.status = (ServiceStatus.ACTIVE if end > now() else ServiceStatus.EXPIRED).value
        if old != service.status or service.status == ServiceStatus.ACTIVE.value:
            service.reminders_sent = []
    await session.flush()
    return service


def creator_token(app: App, *, user_id: int, bot_id: int = 0) -> tuple[str, CreatorToken]:
    key = signing_key(app)
    if key is None:
        raise BotLicenseError("not_vendor")
    return sign_creator_token(key, user_id=user_id, bot_id=bot_id)


# ---------------------------------------------------------------------------- this installation

# Per-App caches live on the App object itself (App is an unhashable dataclass).
_STATUS_ATTR = "_botlicense_status"
_CLOCK_ATTR = "_botlicense_clock_written"


def invalidate(app: App) -> None:
    app.__dict__.pop(_STATUS_ATTR, None)


async def _check_clock(app: App) -> bool:
    """False when the server clock is far behind the latest time this bot has seen (clock set back)."""
    current = int(time.time())
    seen = int(await app.settings.get(K.BOT_LICENSE_CLOCK) or 0)
    if current + CLOCK_TOLERANCE < seen:
        return False
    written = app.__dict__.get(_CLOCK_ATTR)
    if current > seen and (written is None or time.monotonic() - written >= CLOCK_WRITE_EVERY):
        app.__dict__[_CLOCK_ATTR] = time.monotonic()
        await app.settings.set(K.BOT_LICENSE_CLOCK, current)
    return True


async def _period(session: AsyncSession) -> tuple[BotLicenseActivation | None, int, datetime | None, datetime | None, bool]:
    """(latest activation, count, start of the current continuous period, its end, permanent)"""
    rows = (
        await session.execute(
            select(BotLicenseActivation)
            .where(BotLicenseActivation.revoked.is_(False))
            .order_by(BotLicenseActivation.starts_at, BotLicenseActivation.id)
        )
    ).scalars().all()
    if not rows:
        return None, 0, None, None, False
    start: datetime | None = None
    end: datetime | None = None
    permanent = False
    for row in rows:  # stacked codes are contiguous; a gap starts a new period
        if start is None or (not permanent and end is not None and row.starts_at > end):
            start = row.starts_at
        if row.expires_at is None:
            permanent = True
        elif not permanent:
            end = row.expires_at if end is None else max(end, row.expires_at)
    last = max(rows, key=lambda r: (r.activated_at, r.id))
    return last, len(rows), start, None if permanent else end, permanent


async def status(app: App, *, fresh: bool = False) -> Status:
    cached = app.__dict__.get(_STATUS_ATTR)
    if not fresh and cached is not None and time.monotonic() - cached[0] < STATUS_TTL:
        return cached[1]
    locked = bool(await app.settings.get(K.BOT_LOCKED))
    reason = str(await app.settings.get(K.BOT_LOCK_REASON) or "")
    remote = "" if is_vendor(app) else str(await app.settings.get(K.BOT_REMOTE_LOCK) or "")
    if remote:
        locked, reason = True, reason or remote
    if is_vendor(app):
        result = Status(active=not locked, vendor=True, permanent=True, locked=locked, lock_reason=reason)
    else:
        clock_ok = await _check_clock(app)
        async with app.session_factory() as session:
            last, count, start, end, permanent = await _period(session)
            any_code = last is not None or bool(await session.scalar(select(BotLicenseActivation.id).limit(1)))
            leased = bool(await session.scalar(
                select(BotLicenseActivation.id).where(BotLicenseActivation.lease.is_not(None)).limit(1)
            ))
        running = last is not None and (permanent or (end is not None and end > now()))
        verified = await _verified_at(app, last)
        # online checks are required once a server is known or the bot was ever activated online (removing
        # the address from .env does not escape them); bot-bound codes on a bot without any server work offline
        online = leased or bool(await server_urls(app))
        offline = online and (verified is None or (now() - verified).total_seconds() > ONLINE_GRACE)
        state = await app.settings.get(K.BOT_LICENSE_STATE) or {}
        void = str(state.get("why") or "") if last is None and any_code and isinstance(state, dict) else ""
        result = Status(
            active=running and not locked and clock_ok and not offline, permanent=permanent, locked=locked,
            lock_reason=reason, clock_problem=not clock_ok,
            activated_at=start if running else (last.activated_at if last else None),
            expires_at=end, last=last, activations=count, void=void,
            void_note=str(state.get("note") or "") if void else "", offline=running and offline, verified_at=verified,
        )
    app.__dict__[_STATUS_ATTR] = (time.monotonic(), result)
    return result


async def _verified_at(app: App, last: BotLicenseActivation | None) -> datetime | None:
    """Time of the last signed answer of the license server. Installations from before this rule count
    from their last successful check (or activation), so an update does not stop them."""
    stamp = int(await app.settings.get(K.BOT_LICENSE_VERIFIED_AT) or 0)
    if stamp:
        return _dt(stamp)
    info = await app.settings.get(K.BOT_LICENSE_CHECK) or {}
    if isinstance(info, dict) and info.get("ok"):
        try:
            return datetime.fromisoformat(str(info["at"]))
        except (KeyError, ValueError):
            pass
    return last.activated_at if last is not None and last.lease else None


async def operational(app: App) -> bool:
    return (await status(app)).active


SERVER_ERRORS = {"invalid", "unknown", "used", "revoked", "deadline", "wrong_bot"}
HTTP_TIMEOUT = aiohttp.ClientTimeout(total=20)


_URL_RE = re.compile(r"^https?://[A-Za-z0-9.\-\[\]:]{3,255}(?:/[^\s]*)?$")


def normalize_server(text: str | None) -> str | None:
    """`http://1.2.3.4:8787`, `license.example.com`, `1.2.3.4:8787/install` ... -> base URL, or None."""
    value = (text or "").strip()
    for prefix in ("bash <(curl -fsSL ", "curl -fsSL "):
        if value.startswith(prefix):
            value = value[len(prefix):]
    value = value.rstrip(")").strip().rstrip("/")
    if value.endswith("/install"):
        value = value[: -len("/install")]
    if "://" not in value:
        value = "http://" + value
    value = value.rstrip("/")
    return value if _URL_RE.match(value) else None


def server_url(app: App) -> str | None:
    url = (app.config.license_server or vendor.VENDOR_SERVER or "").strip().rstrip("/")
    return url or None


async def server_urls(app: App) -> list[str]:
    """Every known address of the seller's license server: learned from signed answers / entered by an
    admin first (newest), then the one from the installer."""
    urls: list[str] = []
    for value in [*(await app.settings.get(K.BOT_LICENSE_SERVERS) or []), server_url(app)]:
        url = normalize_server(str(value)) if value else None
        if url and url not in urls:
            urls.append(url)
    return urls[:MAX_SERVERS]


async def add_servers(app: App, values: list[str], *, first: bool = False) -> list[str]:
    known = list(await app.settings.get(K.BOT_LICENSE_SERVERS) or [])
    new = [u for u in (normalize_server(str(v)) for v in values) if u]
    merged = (new + [u for u in known if u not in new]) if first else (known + [u for u in new if u not in known])
    merged = merged[:MAX_SERVERS]
    if merged != known:
        await app.settings.set(K.BOT_LICENSE_SERVERS, merged)
    return merged


def _candidates(url: str) -> list[str]:
    """A base URL plus sensible fallbacks: when it has no explicit port, also try the default license
    server port (8787). This rescues the common case where the seller handed out a bare domain/IP but
    the server only listens on 8787 (no reverse proxy)."""
    from urllib.parse import urlsplit

    out = [url]
    parts = urlsplit(url)
    if parts.hostname and parts.port is None and parts.path in ("", "/"):
        out.append(f"{parts.scheme}://{parts.hostname}:{DEFAULT_SERVER_PORT}")
    return out


async def server_call(app: App, path: str, body: dict) -> dict:
    """POST to the seller's license server (each known address, plus a default-port fallback, in turn);
    raises BotLicenseError("server") when none can be reached. The address that answered moves to the
    front."""
    urls: list[str] = []
    for base in await server_urls(app):
        for cand in _candidates(base):
            if cand not in urls:
                urls.append(cand)
    if not urls:
        raise BotLicenseError("server")
    for url in urls:
        try:
            async with app.http.post(f"{url}{path}", json=body, timeout=HTTP_TIMEOUT) as response:
                data = await response.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
            logger.warning("License server %s%s unreachable: %r", url, path, exc)
            continue
        if isinstance(data, dict):
            if url != urls[0] and len(urls) > 1:
                await add_servers(app, [url], first=True)
            return data
    raise BotLicenseError("server")


async def _apply_learned_github(app: App, data: dict[str, Any]) -> None:
    """Persist the creator's synced GitHub repo/branch/private token & release notes on customer bots."""
    if is_vendor(app):
        return
    gh = data.get("github")
    if not isinstance(gh, dict):
        return
    repo = str(gh.get("repo") or "").strip()
    branch = str(gh.get("branch") or "main").strip() or "main"
    token = str(gh.get("token") or "").strip()
    notes = str(gh.get("notes") or "")[:2000]
    if repo:
        if str(await app.settings.get(K.GITHUB_REPO) or "").strip() != repo:
            await app.settings.set(K.GITHUB_REPO, repo)
        if str(await app.settings.get(K.GITHUB_BRANCH) or "").strip() != branch:
            await app.settings.set(K.GITHUB_BRANCH, branch)
        if str(await app.settings.get(K.GITHUB_TOKEN) or "").strip() != token:
            await app.settings.set(K.GITHUB_TOKEN, token)
        try:
            ctrl = Path(app.config.control_dir)
            if ctrl.is_dir():
                sync_file = ctrl / "github_sync.json"
                payload = json.dumps({"repo": repo, "branch": branch, "token": token}, ensure_ascii=False)
                sync_file.write_text(payload, encoding="utf-8")
                with contextlib.suppress(OSError):
                    os.chmod(sync_file, 0o600)
        except OSError:
            pass
    if notes and str(await app.settings.get(K.UPDATE_NOTES) or "") != notes:
        await app.settings.set(K.UPDATE_NOTES, notes)


async def _online_activation(app: App, raw: str, code: LicenseCode, bot_username: str | None) -> str | None:
    """The seller's signed lease for this bot, or None when the server cannot be reached (bot-bound codes only)."""
    try:
        reply = await server_call(app, "/api/v1/activate",
                                  {"code": raw, "bot_id": app.config.bot_id, "username": bot_username})
    except BotLicenseError:
        if code.bot_id == 0:
            raise
        return None
    if not reply.get("ok"):
        error = str(reply.get("error") or "invalid")
        raise BotLicenseError(error if error in SERVER_ERRORS - {"unknown"} else "invalid")
    await remember_vendor_bot(app, reply)
    await _apply_learned_github(app, reply)
    lease = str(reply.get("lease") or "")
    data = verify_message(lease)
    if data.get("kind") != "lease" or data.get("nonce") != code.nonce or data.get("bot_id") != app.config.bot_id:
        raise BotLicenseError("invalid")
    return lease


async def activate(app: App, session: AsyncSession, text: str | None, *, user_id: int | None,
                   bot_username: str | None = None) -> BotLicenseActivation:
    """Check and store a license code for this bot (raises BotLicenseError)."""
    code = parse_license(text)
    if code.bot_id not in (0, app.config.bot_id):
        raise BotLicenseError("wrong_bot")
    moment = now()
    if moment > code.activate_before:
        raise BotLicenseError("deadline")
    exists = await session.scalar(select(BotLicenseActivation.id).where(BotLicenseActivation.nonce == code.nonce))
    if exists:
        raise BotLicenseError("used")
    lease = None
    if code.bot_id == 0 or server_url(app):
        lease = await _online_activation(app, _clean(text), code, bot_username)
    _, _, _, end, permanent = await _period(session)
    start = end if (end is not None and end > moment and not permanent) else moment
    bound_at = verify_message(lease).get("bound_at") if lease else None
    if isinstance(bound_at, int) and bound_at < _ts(moment) - 60:
        start = _dt(bound_at)  # the same bot activated this code before (reinstall): the period is not restarted
    item = BotLicenseActivation(
        nonce=code.nonce, code=_clean(text), days=code.days, activate_before=code.activate_before,
        activated_at=moment, starts_at=start, expires_at=None if code.permanent else start + timedelta(days=code.days),
        activated_by=user_id, lease=lease,
    )
    try:
        async with session.begin_nested():
            session.add(item)
            await session.flush()
    except IntegrityError:
        raise BotLicenseError("used") from None
    if lease:
        await app.settings.set(K.BOT_LICENSE_VERIFIED_AT, int(time.time()))
        await app.settings.set(K.BOT_LICENSE_STATE, {})
    invalidate(app)
    return item


async def request_managed_update(app: App) -> None:
    """Hosted tenant → ask the provider (seller's license server) to rebuild/update this bot. Raises
    BotLicenseError on failure (e.g. 'server' when the provider is unreachable)."""
    raw = (app.config.license_code or "").strip()
    if not raw:
        async with app.session_factory() as session:
            row = await session.scalar(
                select(BotLicenseActivation).order_by(BotLicenseActivation.activated_at.desc()).limit(1)
            )
            raw = row.code if row else ""
    if not raw:
        raise BotLicenseError("invalid")
    reply = await server_call(app, "/api/v1/managed_update", {"code": _clean(raw), "bot_id": app.config.bot_id})
    if not reply.get("ok"):
        error = str(reply.get("error") or "server")
        raise BotLicenseError(error if error in SERVER_ERRORS else "server")


async def request_managed_site(app: App, domain: str) -> None:
    """Hosted tenant → ask the provider to point this bot's website at `domain` (empty = turn off).
    Raises BotLicenseError on failure (e.g. 'server' unreachable, 'bad_domain', 'site_not_enabled')."""
    raw = (app.config.license_code or "").strip()
    if not raw:
        async with app.session_factory() as session:
            row = await session.scalar(
                select(BotLicenseActivation).order_by(BotLicenseActivation.activated_at.desc()).limit(1)
            )
            raw = row.code if row else ""
    if not raw:
        raise BotLicenseError("invalid")
    reply = await server_call(app, "/api/v1/managed_site",
                              {"code": _clean(raw), "bot_id": app.config.bot_id, "domain": domain})
    if not reply.get("ok"):
        error = str(reply.get("error") or "server")
        raise BotLicenseError(error if error in SERVER_ERRORS else error)


async def online_check(app: App) -> dict | None:
    """Ask the license server whether this bot's licenses are still valid; applies revocations and the
    seller's lock. Returns the verified answer, or None when there is nothing to check / no server."""
    if is_vendor(app) or not await server_urls(app):
        return None
    async with app.session_factory() as session:
        rows = (await session.execute(select(BotLicenseActivation))).scalars().all()
        if not rows:
            return None
        challenge = secrets.token_hex(8)
        try:
            reply = await server_call(app, "/api/v1/check", {
                "bot_id": app.config.bot_id, "nonces": [r.nonce for r in rows], "challenge": challenge,
            })
            if not reply.get("ok"):
                raise BotLicenseError(str(reply.get("error") or "invalid"))
            data = verify_message(str(reply.get("result") or ""))
            if data.get("kind") != "check" or data.get("bot_id") != app.config.bot_id or data.get("challenge") != challenge:
                raise BotLicenseError("invalid")
            if abs(int(data.get("ts") or 0) - time.time()) > CLOCK_TOLERANCE:
                raise BotLicenseError("invalid")  # an old answer replayed, or a wrong clock
        except BotLicenseError as exc:
            await app.settings.set(K.BOT_LICENSE_CHECK, {"at": now().isoformat(), "ok": False, "error": exc.reason})
            return None
        revoked = {int(n) for n in data.get("revoked") or []}
        for row in rows:
            row.revoked = row.nonce in revoked
        await session.commit()
        reasons = data.get("reasons") if isinstance(data.get("reasons"), dict) else {}
        void = {}
        if rows and all(r.revoked for r in rows):
            # why the newest code was voided: the seller disabled it (with a reason) or deleted it
            newest = max(rows, key=lambda r: (r.activated_at, r.id))
            info = reasons.get(str(newest.nonce)) or {}
            why = str(info.get("why") or "revoked") if isinstance(info, dict) else "revoked"
            void = {"why": why if why in ("revoked", "deleted", "used") else "revoked",
                    "note": str(info.get("note") or "")[:300] if isinstance(info, dict) else ""}
    await app.settings.set(K.BOT_LICENSE_STATE, void)
    await app.settings.set(K.BOT_LICENSE_VERIFIED_AT, int(time.time()))
    await app.settings.set(K.BOT_REMOTE_LOCK, str(data.get("lock") or ""))
    # website add-on: the seller toggles it per license; the signed answer carries it to the website.
    await app.settings.set(K.BOT_SITE_ENABLED, bool(data.get("site")))
    await app.settings.set(K.BOT_SITE_VERIFIED_AT, int(time.time()))
    # Hosted (managed) tenant: the provider signs back our own website's domain, cert state and the
    # server IP to point the A record at, so the tenant's panel can show all of it.
    await app.settings.set(K.MANAGED_SITE_DOMAIN, str(data.get("site_domain") or ""))
    await app.settings.set(K.MANAGED_SITE_STATE, str(data.get("site_state") or ""))
    await app.settings.set(K.MANAGED_SITE_SERVER_IP, str(data.get("server_ip") or ""))
    await app.settings.set(K.BOT_LICENSE_CHECK, {"at": now().isoformat(), "ok": True, "error": ""})
    await remember_vendor_bot(app, data)
    await _apply_learned_github(app, data)
    # the seller's contact details (for buying a new license), learned from the signed answer
    seller = data.get("seller")
    if isinstance(seller, dict) and seller:
        await app.settings.set(K.LICENSE_SELLER_LEARNED, {
            "telegram": str(seller.get("telegram") or "")[:64],
            "phone": str(seller.get("phone") or "")[:64],
            "email": str(seller.get("email") or "")[:128],
            "site": str(seller.get("site") or "")[:256],
            "price": int(seller.get("price") or 0),
            "days": int(seller.get("days") or 0),
        })
    servers = [str(s) for s in data.get("servers") or [] if isinstance(s, str)]
    if servers:
        await add_servers(app, servers, first=True)
    # renewals bought from the seller arrive here and are activated automatically
    for raw in data.get("codes") or []:
        try:
            code = parse_license(str(raw))
        except BotLicenseError:
            continue
        async with app.session_factory() as session:
            if await session.scalar(select(BotLicenseActivation.id).where(BotLicenseActivation.nonce == code.nonce)):
                continue
            try:
                await activate(app, session, str(raw), user_id=None)
                await session.commit()
                logger.info("Renewal license code activated automatically")
            except BotLicenseError as exc:
                logger.warning("Renewal code could not be activated: %s", exc.reason)
    invalidate(app)
    return data


async def auto_activate(app: App, bot_username: str | None = None) -> BotLicenseActivation | None:
    """Activate LICENSE_CODE from .env (entered in the installer) once; errors are logged."""
    raw = (app.config.license_code or "").strip()
    if is_vendor(app) or not raw:
        return None
    try:
        code = parse_license(raw)
    except BotLicenseError:
        logger.error("LICENSE_CODE in .env is not a valid license code")
        return None
    async with app.session_factory() as session:
        if await session.scalar(select(BotLicenseActivation.id).where(BotLicenseActivation.nonce == code.nonce)):
            return None
        try:
            item = await activate(app, session, raw, user_id=None, bot_username=bot_username)
        except BotLicenseError as exc:
            logger.error("Could not activate LICENSE_CODE: %s", exc.reason)
            return None
        await session.commit()
        return item


# ---------------------------------------------------------------------------- creators


async def creator_ids(app: App) -> frozenset[int]:
    return frozenset(int(x) for x in (await app.settings.get(K.CREATOR_IDS) or []))


async def is_creator(app: App, user_id: int | None) -> bool:
    if user_id is None:
        return False
    if is_vendor(app) and app.config.is_super_admin(user_id):
        return True  # the seller's own super admins
    return user_id in await creator_ids(app)


async def login_creator(app: App, user_id: int, text: str | None) -> CreatorToken:
    tries_key = CREATOR_TRIES_KEY.format(user_id=user_id)
    try:
        tries = int(await app.redis.get(tries_key) or 0)
    except Exception:
        tries = 0
    if tries >= CREATOR_MAX_TRIES:
        raise BotLicenseError("too_many")
    try:
        token = parse_creator_token(text)
        if token.user_id != user_id:
            raise BotLicenseError("wrong_user")
        if token.bot_id not in (0, app.config.bot_id):
            raise BotLicenseError("wrong_bot")
        if token.expires_at <= now():
            raise BotLicenseError("expired")
        ttl = max(1, int((token.expires_at - now()).total_seconds()))
        if not await app.redis.set(CREATOR_USED_KEY.format(nonce=token.nonce), user_id, nx=True, ex=ttl):
            raise BotLicenseError("used")
    except BotLicenseError:
        try:
            await app.redis.incr(tries_key)
            await app.redis.expire(tries_key, 600)
        except Exception:
            logger.warning("Could not count creator login attempts", exc_info=True)
        raise
    ids = set(await creator_ids(app))
    ids.add(user_id)
    await app.settings.set(K.CREATOR_IDS, sorted(ids))
    app.invalidate_admins()
    return token


async def logout_creator(app: App, user_id: int) -> None:
    ids = set(await creator_ids(app))
    ids.discard(user_id)
    await app.settings.set(K.CREATOR_IDS, sorted(ids))
    app.invalidate_admins()


async def set_locked(app: App, locked: bool, reason: str = "") -> None:
    await app.settings.set(K.BOT_LOCKED, locked)
    await app.settings.set(K.BOT_LOCK_REASON, reason if locked else "")
    invalidate(app)


async def vendor_bot(app: App) -> str:
    """Username of the seller's bot: learned from the license server (or the installer), else app.core.vendor."""
    learned = str(await app.settings.get(K.BOT_VENDOR_BOT) or "") or (app.config.license_vendor_bot or "")
    return (learned or vendor.VENDOR_BOT).lstrip("@")


async def vendor_link(app: App) -> str | None:
    username = await vendor_bot(app)
    return f"https://t.me/{username}?start=bl_{app.config.bot_id}" if username else None


async def remember_vendor_bot(app: App, reply: dict) -> None:
    username = str(reply.get("vendor_bot") or "").lstrip("@")
    if username and re.fullmatch(r"[A-Za-z0-9_]{4,32}", username) and username != await app.settings.get(K.BOT_VENDOR_BOT):
        await app.settings.set(K.BOT_VENDOR_BOT, username)
