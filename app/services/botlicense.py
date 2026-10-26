"""Bot (installation) license: the bot only works while it has a valid license.

How it works
* The seller signs codes with an Ed25519 private key; every bot checks them with the public key in
  `app.core.vendor`, so codes cannot be made or changed by anyone else and no license server is needed.
* A code names the bot it is for (the numeric bot ID, the part of BOT_TOKEN before ":"), its length in
  days (0 = permanent) and an activation deadline. It works only on that bot, only before the deadline
  and only once (its nonce is stored). A new code adds its days after the end of the current period.
* The seller's own installation has LICENSE_SIGNING_KEY in .env ("vendor mode"): it always runs and can
  issue codes, sell them (`/start bl_<bot id>`) and make creator login tokens.
* Creator login: a short-lived token signed by the seller for one Telegram account (and one bot or all
  bots). Sending it to any installation with `/creator` gives that account full access there, including a
  creator panel that can stop/restart the bot.
* Without an active license, or when stopped by a creator, or when the server clock was set back, the bot
  answers users with "not active" and shows admins only the license screen; background jobs stop too.
"""

from __future__ import annotations

import base64
import binascii
import logging
import secrets
import struct
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import vendor
from app.core.context import App
from app.db.models import BotLicenseActivation, IssuedBotLicense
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


class BotLicenseError(Exception):
    """reason: invalid | wrong_bot | deadline | used | not_vendor | expired | wrong_user | too_many"""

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

    @property
    def reason(self) -> str:
        """none | vendor | locked | clock | missing | expired"""
        if self.vendor:
            return "vendor"
        if self.locked:
            return "locked"
        if self.clock_problem:
            return "clock"
        if self.active:
            return "none"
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
    if not 0 <= days <= MAX_DAYS or not 1 <= deadline_days <= MAX_DEADLINE_DAYS or bot_id <= 0:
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


def looks_like_license(text: str | None) -> bool:
    return _clean(text).upper().startswith(LICENSE_PREFIX)


# ---------------------------------------------------------------------------- vendor (seller's bot)


async def issue(
    app: App, session: AsyncSession, *, bot_id: int, days: int, deadline_days: int, admin_id: int | None,
    note: str | None = None, buyer_id: int | None = None, plan_id: int | None = None, invoice_id: int | None = None,
) -> IssuedBotLicense:
    key = signing_key(app)
    if key is None:
        raise BotLicenseError("not_vendor")
    text, code = sign_license(key, bot_id=bot_id, days=days, deadline_days=deadline_days)
    item = IssuedBotLicense(
        nonce=code.nonce, bot_id=bot_id, days=days, activate_before=code.activate_before, code=text,
        buyer_id=buyer_id, plan_id=plan_id, invoice_id=invoice_id, created_by=admin_id, note=note,
    )
    session.add(item)
    await session.flush()
    return item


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
        await session.execute(select(BotLicenseActivation).order_by(BotLicenseActivation.starts_at, BotLicenseActivation.id))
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
    if is_vendor(app):
        result = Status(active=not locked, vendor=True, permanent=True, locked=locked, lock_reason=reason)
    else:
        clock_ok = await _check_clock(app)
        async with app.session_factory() as session:
            last, count, start, end, permanent = await _period(session)
        running = last is not None and (permanent or (end is not None and end > now()))
        result = Status(
            active=running and not locked and clock_ok, permanent=permanent, locked=locked, lock_reason=reason,
            clock_problem=not clock_ok, activated_at=start if running else (last.activated_at if last else None),
            expires_at=end, last=last, activations=count,
        )
    app.__dict__[_STATUS_ATTR] = (time.monotonic(), result)
    return result


async def operational(app: App) -> bool:
    return (await status(app)).active


async def activate(app: App, session: AsyncSession, text: str | None, *, user_id: int | None) -> BotLicenseActivation:
    """Check and store a license code for this bot (raises BotLicenseError)."""
    code = parse_license(text)
    if code.bot_id != app.config.bot_id:
        raise BotLicenseError("wrong_bot")
    moment = now()
    if moment > code.activate_before:
        raise BotLicenseError("deadline")
    exists = await session.scalar(select(BotLicenseActivation.id).where(BotLicenseActivation.nonce == code.nonce))
    if exists:
        raise BotLicenseError("used")
    _, _, _, end, permanent = await _period(session)
    start = end if (end is not None and end > moment and not permanent) else moment
    item = BotLicenseActivation(
        nonce=code.nonce, code=_clean(text), days=code.days, activate_before=code.activate_before,
        activated_at=moment, starts_at=start, expires_at=None if code.permanent else start + timedelta(days=code.days),
        activated_by=user_id,
    )
    try:
        async with session.begin_nested():
            session.add(item)
            await session.flush()
    except IntegrityError:
        raise BotLicenseError("used") from None
    invalidate(app)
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


def vendor_link(bot_id: int) -> str | None:
    return f"https://t.me/{vendor.VENDOR_BOT}?start=bl_{bot_id}" if vendor.VENDOR_BOT else None
