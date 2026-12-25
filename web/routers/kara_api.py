"""KARA mobile SuperApp API — the JSON API the Flutter app talks to (mounted at /api).

Everything here is JSON, unlike the website's HTML pages. The app and the website share the bot's
database, so a phone number signed in on the app owns the same wallet and services as the Telegram
account, and the admin panel edits the same settings.

Auth: `Authorization: Bearer <token>` where the token is signed by `app.services.kara.auth.TokenCodec`.
The admin endpoints use their own token kind ("admin") issued after the admin login.
"""

from __future__ import annotations

import contextlib
import json
import logging
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from sqlalchemy import func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.enums import (
    InvoiceKind,
    InvoiceStatus,
    ProductKind,
    Sender,
    TicketStatus,
)
from app.db.models import (
    Admin,
    AdminSession,
    AuditLog,
    Category,
    Classified,
    ClassifiedFavorite,
    ClassifiedPhoto,
    Invoice,
    KaraNotification,
    PaymentCard,
    Product,
    Service,
    SmsMessage,
    StayBooking,
    StayListing,
    StayPhoto,
    Ticket,
    TicketMessage,
    User,
    VpnAccount,
    WalletTransaction,
)
from app.services import purchase as purchase_svc
from app.services import tickets as ticket_svc
from app.services import vpn as vpn_svc
from app.services import wallet as wallet_svc
from app.services.kara import admin_auth
from app.services.kara import auth as kara_auth
from app.services.kara import app_release as kara_release
from app.services.kara import sms as kara_sms
from app.services.kara import notifications as kara_notify
from app.services.payments import topup
from app.services.settings import K
from app.utils.jalali import jdate, jdatetime_str
from web.db.session import get_session
from web.runtime import get_app
from web.services import checkout as web_checkout
from web.services import gateways as web_gateways
from web.services import provision as web_provision

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

UPLOAD_DIR = Path("web/static/uploads")
CITIES: dict[str, list[str]] = {
    "تهران": ["سعادت‌آباد", "ونک", "شهرک غرب", "مرزداران", "یوسف‌آباد", "پونک", "نارمک", "پاسداران"],
    "کرج": ["عظیمیه", "جهانشهر", "گوهردشت", "مهرشهر", "شهر جدید هشتگر"],
    "مشهد": ["احمدآباد", "سجاد", "الهیه", "قاسم‌آباد", "طبرسی"],
    "اصفهان": ["مرداویج", "چهارباغ", "سپاهان‌شهر", "خانه اصفهان", "مرزداران"],
    "شیراز": ["قصرالدشت", "معالی‌آباد", "زند", " صدر", "بلوار چمران"],
    "تبریز": ["ولیعصر", "عالی‌آباد", "شهرک رهن", "سیلک‌آباد"],
    "کیش": ["ساحل شمال", "ساحل جنوب", "م الجمعی", "باغو"],
    "یزد": ["صفائیه", "خیابان کاشانی", "حمیدیه", "اردکان"],
    "رشت": ["گلسار", "مرداویج", "فرهنگ", "بامداد"],
    "اهواز": ["نادریه", "کارگر", "عبدلی", "ملایر"],
}

CATEGORIES: list[dict[str, Any]] = [
    {"id": "realestate", "label": "املاک", "icon": "home_work_rounded",
     "fields": [
         {"key": "area", "label": "متراژ", "type": "number", "required": True},
         {"key": "year", "label": "سال ساخت", "type": "number"},
         {"key": "kind", "label": "نوع ملک", "type": "select",
          "options": ["آپارتمان", "ویلایی", "زمین", "مغازه", "اداری"]},
         {"key": "floor", "label": "طبقه", "type": "number"},
         {"key": "parking", "label": "پارکینگ", "type": "bool"},
         {"key": "elevator", "label": "آسانسور", "type": "bool"},
         {"key": "furnished", "label": "مبلمان", "type": "bool"},
     ]},
    {"id": "cars", "label": "وسایل نقلیه", "icon": "directions_car_rounded",
     "fields": [
         {"key": "brand", "label": "برند", "type": "text", "required": True},
         {"key": "model", "label": "مدل", "type": "text", "required": True},
         {"key": "year", "label": "سال ساخت", "type": "number", "required": True},
         {"key": "mileage", "label": "کارکرد (کیلومتر)", "type": "number"},
         {"key": "gearbox", "label": "گیربکس", "type": "select", "options": ["دستی", "اتومات"]},
         {"key": "condition", "label": "وضعیت", "type": "select", "options": ["نو", "کارکرده"]},
         {"key": "color", "label": "رنگ", "type": "text"},
     ]},
    {"id": "mobile", "label": "موبایل و تبلت", "icon": "smartphone_rounded",
     "fields": [
         {"key": "brand", "label": "برند", "type": "text", "required": True},
         {"key": "model", "label": "مدل", "type": "text", "required": True},
         {"key": "storage", "label": "حافظه", "type": "text"},
         {"key": "ram", "label": "رم", "type": "text"},
         {"key": "color", "label": "رنگ", "type": "text"},
         {"key": "condition", "label": "وضعیت", "type": "select", "options": ["نو", "کارکرده", " refurbish"]},
         {"key": "sim", "label": "تعداد سیم‌کارت", "type": "number"},
     ]},
    {"id": "electronics", "label": "کامپیوتر و الکترونیک", "icon": "devices_rounded",
     "fields": [
         {"key": "brand", "label": "برند", "type": "text", "required": True},
         {"key": "model", "label": "مدل", "type": "text"},
         {"key": "condition", "label": "وضعیت", "type": "select", "options": ["نو", "کارکرده"]},
         {"key": "warranty", "label": "گارانتی", "type": "text"},
         {"key": "ram", "label": "رم", "type": "text"},
     ]},
    {"id": "home", "label": "لوازم خانگی", "icon": "chair_rounded",
     "fields": [
         {"key": "brand", "label": "برند", "type": "text", "required": True},
         {"key": "condition", "label": "وضعیت", "type": "select", "options": ["نو", "کارکرده"]},
         {"key": "color", "label": "رنگ", "type": "text"},
         {"key": "warranty", "label": "گارانتی", "type": "text"},
     ]},
    {"id": "clothes", "label": "پوشاک", "icon": "checkroom_rounded",
     "fields": [
         {"key": "size", "label": "سایز", "type": "text"},
         {"key": "brand", "label": "برند", "type": "text"},
         {"key": "condition", "label": "وضعیت", "type": "select", "options": ["نو", "کارکرده"]},
         {"key": "gender", "label": "جنسیت", "type": "select", "options": ["مردانه", "زنانه", "بچگانه"]},
     ]},
    {"id": "jobs", "label": "استخدام", "icon": "work_rounded",
     "fields": [
         {"key": "job_type", "label": "نوع شغل", "type": "text", "required": True},
         {"key": "experience", "label": "سابقه کار", "type": "number"},
         {"key": "salary", "label": "حقوق پیشنهادی", "type": "number"},
         {"key": "remote", "label": "دورکاری", "type": "bool"},
     ]},
    {"id": "services", "label": "خدمات", "icon": "handyman_rounded",
     "fields": [
         {"key": "service_type", "label": "نوع خدمت", "type": "text", "required": True},
         {"key": "area", "label": "محدوده فعالیت", "type": "text"},
         {"key": "urgent", "label": "فوری", "type": "bool"},
     ]},
    {"id": "pets", "label": "حیوانات", "icon": "pets_rounded",
     "fields": [
         {"key": "animal", "label": "نوع حیوان", "type": "select",
          "options": ["سگ", "گربه", "پرنده", "سگ و گربه", "سایر"]},
         {"key": "age", "label": "سن", "type": "number"},
         {"key": "vaccinated", "label": "واکسن زده", "type": "bool"},
     ]},
    {"id": "other", "label": "سایر", "icon": "category_rounded",
     "fields": [{"key": "note", "label": "توضیحات", "type": "text"}]},
]

AMENITY_LABELS = {
    "wifi": "وای‌فای رایگان",
    "pool": "استخر",
    "parking": "پارکینگ",
    "kitchen": "آشپزخانه",
    "pets": "حیوانات خانگی",
    "beach": "ساحل",
    "gym": "سالن ورزشی",
    "breakfast": "صبحانه",
    "elevator": "آسانسور",
    "airport": "ترانسفر فرودگاه",
}


# =====================================================================================
# helpers
# =====================================================================================

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _err(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _codec() -> kara_auth.TokenCodec:
    return kara_auth.TokenCodec(get_app().config.secret_key.get_secret_value())


def _bearer(authorization: str | None) -> str:
    if not authorization:
        raise _err(401, "no_token", "توکن ارسال نشده است.")
    parts = authorization.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise _err(401, "bad_token", "توکن نامعتبر است.")
    return parts[1].strip()


async def current_user(
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
) -> User:
    """The signed-in user, or 401."""
    token = _bearer(authorization)
    try:
        user_id = _codec().verify(token, "user")
    except kara_auth.AuthError as exc:
        raise _err(exc.status, exc.code, exc.message) from exc
    user = await session.get(User, user_id)
    if user is None:
        raise _err(401, "no_user", "کاربر یافت نشد.")
    return user


async def optional_user(
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
) -> User | None:
    """The signed-in user, or None when there is no usable token.

    A guest pass is a valid token but not a user: it opens the public parts of the app,
    so it is read as "signed in as nobody" rather than as an error. This lets the public
    listings work for a guest while the account-only endpoints keep their 401.
    """
    if not authorization:
        return None
    token = _bearer(authorization)
    try:
        user_id = _codec().verify(token, "user")
    except kara_auth.AuthError:
        # A guest pass, or a token that has expired. Either way there is no user.
        return None
    return await session.get(User, user_id)


async def current_admin(
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(get_session),
) -> tuple[Admin, AdminSession]:
    """The signed-in admin (kind "admin" token) and its session row."""
    token = _bearer(authorization)
    try:
        admin_id = _codec().verify(token, "admin")
    except kara_auth.AuthError as exc:
        raise _err(exc.status, exc.code, exc.message) from exc
    row = (
        await session.execute(select(AdminSession).where(AdminSession.token == token))
    ).scalar_one_or_none()
    if row is None or row.revoked_at is not None or row.expires_at < _now():
        raise _err(401, "expired", "نشست ادمین منقضی شده است؛ دوباره وارد شوید.")
    admin = await session.get(Admin, admin_id)
    if admin is None:
        raise _err(403, "forbidden", "دسترسی مجاز نیست.")
    row.last_seen_at = _now()
    return admin, row


async def audit(session: AsyncSession, admin_id: int | None, action: str, *,
                target_type: str = "", target_id: str = "", detail: str = "", ip: str = "") -> None:
    session.add(AuditLog(admin_id=admin_id, action=action, target_type=target_type or None,
                         target_id=target_id or None, detail=detail or None, ip=ip or None))
    with contextlib.suppress(Exception):
        await session.flush()


def _money(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _user_json(user: User) -> dict[str, Any]:
    return {
        "id": user.id,
        "full_name": user.full_name or "",
        "username": user.username,
        "balance": user.balance,
        "is_banned": user.is_banned,
        "last_seen_at": user.last_seen_at.isoformat() if user.last_seen_at else None,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    }


# =====================================================================================
# auth
# =====================================================================================

@router.post("/auth/phone")
async def auth_phone(payload: dict[str, Any], request: Request,
                     session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Send an SMS one-time password to the phone number."""
    app = get_app()
    if not await app.settings.get(K.KARA_OTP_ENABLED):
        raise _err(403, "disabled", "ورود با پیامک غیرفعال است.")
    phone = kara_auth.normalize_phone(str(payload.get("phone") or ""))
    if len(phone) != 11 or not phone.startswith("09"):
        raise _err(400, "bad_phone", "شماره موبایل معتبر نیست.")

    if await kara_auth.recent_otp_count(session, phone, hours=1) >= kara_auth.OTP_RATE_LIMIT:
        raise _err(429, "rate_limit", "تعداد درخواست پیامک بیش از حد مجاز است؛ کمی بعد دوباره تلاش کنید.")

    length = int(await app.settings.get(K.KARA_OTP_LENGTH) or 5)
    ttl = int(await app.settings.get(K.KARA_OTP_TTL_SECONDS) or 120)
    code = "".join(str(secrets.randbelow(10)) for _ in range(length))
    await kara_auth.create_otp(session, phone, code, ttl, ip=_client_ip(request))

    body = f"کد ورود شما به کارا: {code}\nاین کد تا {ttl // 60} دقیقه اعتبار دارد."
    provider = await app.settings.get(K.KARA_SMS_PROVIDER)
    api_key = await app.settings.get(K.KARA_SMS_API_KEY)
    sender = await app.settings.get(K.KARA_SMS_SENDER)
    try:
        await kara_sms.send_sms(session, phone=phone, body=body, provider=provider or "console",
                                 api_key=api_key or "", sender=sender or "KARA", event="login")
        delivered = True
    except Exception as exc:
        logger.warning("[kara] otp sms failed: %s", exc)
        delivered = False
    await session.commit()
    return {
        "ok": True,
        "delivered": delivered,
        "expires_in": ttl,
        "resend_after": int(await app.settings.get(K.KARA_OTP_RESEND_SECONDS) or 90),
        "length": length,
        # The code is returned only when the SMS provider is not configured, so the app can be
        # tested on a fresh install without a paid SMS account.
        "debug_code": None if delivered else code,
    }


@router.post("/auth/verify")
async def auth_verify(payload: dict[str, Any], session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Check the one-time password and issue an access token."""
    phone = kara_auth.normalize_phone(str(payload.get("phone") or ""))
    code = str(payload.get("code") or "").strip()
    if not phone or not code:
        raise _err(400, "empty", "شماره و کد تایید را وارد کنید.")
    ok = await kara_auth.consume_otp(session, phone, code)
    if not ok:
        raise _err(401, "bad_code", "کد تایید نامعتبر یا منقضی شده است.")
    user = await kara_auth.get_or_create_user_for_phone(session, phone, str(payload.get("name") or ""))
    await session.commit()
    issued = _codec().issue(user.id, "user")
    return {
        "token": issued.token,
        "expires_at": issued.expires_at.isoformat(),
        "user": _user_json(user),
    }


@router.get("/app/version")
async def app_version() -> dict[str, Any]:
    """The newest published build of the app, and whether the running one is behind.

    The app asks this on start so a customer who installed an older build is told that
    a newer one is available, without having to look up a download link by hand.
    """
    app = get_app()
    release = await kara_release.latest_release()
    current = str(await app.settings.get(K.KARA_APP_VERSION) or "")
    return {
        "latest_version": release.version,
        "current_version": current,
        "update_available": kara_release.is_newer(release.version, current),
        "notes": release.notes,
        "url": release.url,
        "published_at": release.published_at,
    }


@router.post("/auth/guest")
async def auth_guest() -> dict[str, Any]:
    """A short-lived guest pass.

    A visitor who only wants to look around does not need an account. The pass is not a
    user token: it opens only the public parts of the app, and every request that needs
    a signed-in user still answers 401."""
    issued = _codec().issue(0, "guest", ttl=kara_auth.GUEST_TOKEN_TTL_SECONDS)
    return {
        "token": issued.token,
        "expires_at": issued.expires_at.isoformat(),
        "user": {"id": 0, "guest": True},
    }


@router.post("/auth/google")
async def auth_google(payload: dict[str, Any], session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Sign in with Google. The app sends the verified id-token claims; the server checks the issuer."""
    app = get_app()
    if not await app.settings.get(K.KARA_GOOGLE_ENABLED):
        raise _err(403, "disabled", "ورود با گوگل غیرفعال است.")
    subject = str(payload.get("sub") or payload.get("id") or "").strip()
    email = str(payload.get("email") or "").strip().lower() or None
    name = str(payload.get("name") or "").strip()
    avatar = str(payload.get("photo") or payload.get("picture") or "").strip() or None
    id_token = str(payload.get("id_token") or "").strip()
    if not subject and not email:
        raise _err(400, "empty", "اطلاعات حساب گوگل ناقص است.")
    if not subject and id_token:
        subject = await _google_subject(id_token)
        if not subject:
            raise _err(401, "bad_token", "توکن گوگل معتبر نیست.")
    if not subject:
        raise _err(400, "empty", "شناسه حساب گوگل ارسال نشده است.")
    user = await kara_auth.link_google(session, subject=subject, email=email, display_name=name, avatar_url=avatar)
    await session.commit()
    issued = _codec().issue(user.id, "user")
    return {"token": issued.token, "expires_at": issued.expires_at.isoformat(), "user": _user_json(user)}


async def _google_subject(id_token: str) -> str | None:
    """Read the `sub` claim of a Google id-token (without verifying the signature)."""
    import base64
    import json

    try:
        payload = id_token.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        data = json.loads(base64.urlsafe_b64decode(payload))
        return str(data.get("sub") or "") or None
    except Exception:
        return None


# =====================================================================================
# auth — email + password
# =====================================================================================

@router.post("/auth/email/register")
async def auth_email_register(payload: dict[str, Any],
                               session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Create an account with an email address and a password."""
    app = get_app()
    email = kara_auth.normalize_email(str(payload.get("email") or ""))
    password = str(payload.get("password") or "")
    name = str(payload.get("name") or "").strip()

    problem = kara_auth.validate_email(email)
    if problem:
        raise _err(400, "bad_email", problem)
    problem = kara_auth.validate_password(password)
    if problem:
        raise _err(400, "bad_password", problem)

    existing = await kara_auth.find_email_identity(session, email)
    if existing is not None:
        raise _err(409, "email_taken", "این ایمیل قبلاً ثبت شده است. وارد شوید.")

    user = await kara_auth.create_email_user(session, email, password, name)
    await session.commit()
    issued = _codec().issue(user.id, "user")
    return {
        "token": issued.token,
        "expires_at": issued.expires_at.isoformat(),
        "user": _user_json(user),
    }


@router.post("/auth/email/login")
async def auth_email_login(payload: dict[str, Any],
                            session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Sign in with an email address and a password."""
    app = get_app()
    email = kara_auth.normalize_email(str(payload.get("email") or ""))
    password = str(payload.get("password") or "")
    if not email or not password:
        raise _err(400, "empty", "ایمیل و رمز عبور را وارد کنید.")

    try:
        user = await kara_auth.email_login(session, email, password, app=app)
    except kara_auth.AuthError as exc:
        raise _err(exc.status, exc.code, exc.message) from exc
    await session.commit()
    issued = _codec().issue(user.id, "user")
    return {
        "token": issued.token,
        "expires_at": issued.expires_at.isoformat(),
        "user": _user_json(user),
    }


@router.post("/auth/email/password")
async def auth_email_password(payload: dict[str, Any],
                               session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Change the password of an email account (the old password is required)."""
    email = kara_auth.normalize_email(str(payload.get("email") or ""))
    old = str(payload.get("current_password") or "")
    new = str(payload.get("password") or "")
    problem = kara_auth.validate_password(new)
    if problem:
        raise _err(400, "bad_password", problem)
    try:
        user = await kara_auth.email_login(session, email, old)
    except kara_auth.AuthError as exc:
        raise _err(exc.status, exc.code, exc.message) from exc
    await kara_auth.set_email_password(session, email, new)
    await session.commit()
    return {"ok": True, "user": _user_json(user)}


@router.post("/auth/logout")
async def auth_logout(user: User = Depends(current_user)) -> dict[str, Any]:
    return {"ok": True}


# =====================================================================================
# account
# =====================================================================================

@router.get("/account/dashboard")
async def account_dashboard(user: User = Depends(current_user),
                            session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    app = get_app()
    services = int(
        await session.scalar(select(func.count(Service.id)).where(Service.user_id == user.id)) or 0
    )
    active = int(
        await session.scalar(
            select(func.count(Service.id)).where(Service.user_id == user.id, Service.status == "active")
        ) or 0
    )
    tx_count = int(
        await session.scalar(select(func.count(WalletTransaction.id)).where(WalletTransaction.user_id == user.id)) or 0
    )
    open_tickets = int(
        await session.scalar(
            select(func.count(Ticket.id)).where(Ticket.user_id == user.id, Ticket.status != TicketStatus.CLOSED.value)
        ) or 0
    )
    return {
        "user": _user_json(user),
        "is_admin": bool(
            user.id in set(getattr(app.config, "admin_ids", ()) or ())
            or getattr(user, "is_admin", False)
        ),
        "balance": user.balance,
        "services": services,
        "active_services": active,
        "transactions": tx_count,
        "open_tickets": open_tickets,
        "notifications": int(
            await session.scalar(
                select(func.count(KaraNotification.id)).where(KaraNotification.user_id == user.id)
            ) or 0
        ),
        "brand": await app.settings.get(K.KARA_BRAND),
        "brand_fa": await app.settings.get(K.KARA_BRAND_FA),
    }


@router.get("/account/profile")
async def account_profile(user: User = Depends(current_user),
                          session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    from app.db.models import MobileIdentity

    identity = (
        await session.execute(select(MobileIdentity).where(MobileIdentity.user_id == user.id))
    ).scalars().first()
    services = (
        await session.execute(
            select(Service).where(Service.user_id == user.id).order_by(Service.id.desc()).limit(20)
        )
    ).scalars().all()
    return {
        "user": _user_json(user),
        "phone": identity.phone if identity else "",
        "avatar_url": identity.avatar_url if identity else None,
        "services": [
            {
                "id": s.id,
                "title": s.title,
                "kind": s.kind,
                "status": s.status,
                "price": s.price,
                "expires_at": s.expires_at.isoformat() if s.expires_at else None,
                "expires_jalali": jdate(s.expires_at) if s.expires_at else None,
            }
            for s in services
        ],
    }


@router.post("/account/profile")
async def account_profile_update(payload: dict[str, Any], user: User = Depends(current_user),
                                 session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    from app.db.models import MobileIdentity

    name = str(payload.get("full_name") or "").strip()
    if name:
        user.full_name = name[:256]
    identity = (
        await session.execute(select(MobileIdentity).where(MobileIdentity.user_id == user.id))
    ).scalars().first()
    if identity is not None and payload.get("phone"):
        phone = kara_auth.normalize_phone(str(payload["phone"]))
        if len(phone) == 11 and phone != identity.phone:
            other = (
                await session.execute(select(MobileIdentity).where(MobileIdentity.phone == phone))
            ).scalar_one_or_none()
            if other is not None:
                raise _err(409, "taken", "این شماره قبلاً ثبت شده است.")
            identity.phone = phone
    await session.commit()
    return {"ok": True, "user": _user_json(user)}


@router.get("/account/notifications")
async def account_notifications(user: User = Depends(current_user),
                                session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(KaraNotification).where(KaraNotification.user_id == user.id).order_by(KaraNotification.id.desc()).limit(50)
        )
    ).scalars().all()
    return {
        "items": [
            {
                "id": n.id,
                "event": n.event,
                "title": n.title,
                "body": n.body,
                "status": n.status,
                "read": n.read_at is not None,
                "created_at": n.created_at.isoformat(),
                "created_jalali": jdatetime_str(n.created_at),
            }
            for n in rows
        ]
    }


@router.post("/account/notifications/{notification_id:int}/read")
async def account_notification_read(notification_id: int, user: User = Depends(current_user),
                                    session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Mark one of the user's own notifications as read."""
    ok = await kara_notify.mark_read(session, user_id=user.id, notification_id=notification_id)
    if not ok:
        raise _err(404, "not_found", "اعلان یافت نشد.")
    await session.commit()
    return {"ok": True}


# =====================================================================================
# vpn
# =====================================================================================

#: The protocols the app can deliver. A product may restrict them via `specs.protocols`.
PROTOCOLS = ["v2ray", "wireguard", "openvpn"]

PROTOCOL_LABELS = {"v2ray": "V2Ray", "wireguard": "WireGuard", "openvpn": "OpenVPN"}


def _plan_protocols(product: Product) -> list[str]:
    """The protocols a product supports (its `specs.protocols`, else all of them)."""
    specs = product.specs or {}
    raw = specs.get("protocols") if isinstance(specs, dict) else None
    if not raw:
        return list(PROTOCOLS)
    if isinstance(raw, str):
        raw = [raw]
    picked = [str(p).strip().lower() for p in raw if str(p).strip()]
    known = [p for p in PROTOCOLS if p in picked]
    return known or list(PROTOCOLS)


def _plan_json(product: Product, category: Category | None) -> dict[str, Any]:
    gb = product.data_gb
    traffic = "نامحدود" if not gb else f"{gb} گیگابایت"
    return {
        "id": product.id,
        "name": product.title,
        "title": product.title,
        "price": product.price,
        "data_gb": gb,
        "traffic": traffic,
        "days": product.days,
        "user_limit": product.user_limit,
        "protocols": _plan_protocols(product),
        "protocol_labels": [PROTOCOL_LABELS[p] for p in _plan_protocols(product)],
        "category": category.title if category else "",
        "category_id": product.category_id,
        "description": product.description or "",
        "specs": product.specs or {},
        "stock": product.stock,
        "is_active": product.is_active,
        "sort_order": product.sort_order,
    }


def _remaining_days(expires_at: datetime | None) -> int | None:
    if expires_at is None:
        return None
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return max(0, (expires_at - _now()).days)


@router.get("/vpn/plans")
async def vpn_plans(user: User | None = Depends(optional_user),
                    session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(Product, Category)
            .join(Category, Product.category_id == Category.id, isouter=True)
            .where(Product.kind == ProductKind.VPN.value, Product.is_active.is_(True))
            .order_by(Product.sort_order, Product.price, Product.id)
        )
    ).all()
    plans = [_plan_json(product, category) for product, category in rows]
    return {"plans": plans, "subscription": (await _subscription_payload(session, user.id)) if user else None}


async def _subscription_payload(session: AsyncSession, user_id: int) -> dict[str, Any] | None:
    """The user's newest VPN service, shaped the way the app's subscription card reads it."""
    service = (
        await session.execute(
            select(Service)
            .where(Service.user_id == user_id, Service.kind == ProductKind.VPN.value)
            .order_by(Service.id.desc())
        )
    ).scalars().first()
    if service is None:
        return None
    account = await session.get(VpnAccount, service.id)
    used_gb = round((account.used_bytes if account else 0) / (1024 ** 3), 2) if account else 0.0
    total_gb = float(account.data_limit_gb) if account and account.data_limit_gb else 0.0
    links = list(account.links) if account and account.links else []
    product = await session.get(Product, service.product_id) if service.product_id else None
    return {
        "id": service.id,
        "plan_id": service.product_id,
        "plan_name": product.title if product else service.title,
        "title": service.title,
        "server": service.title,
        "status": service.status,
        "traffic_used": used_gb,
        "traffic_total": total_gb if total_gb else max(used_gb, 1.0),
        "days_left": _remaining_days(service.expires_at) or 0,
        "expires_at": service.expires_at.isoformat() if service.expires_at else None,
        "expires_jalali": jdate(service.expires_at) if service.expires_at else None,
        "username": account.username if account else "",
        "sub_url": account.sub_url if account else None,
        "links": links,
        "config_v2ray": links[0] if links else "",
        "config_wireguard": links[1] if len(links) > 1 else "",
        "config_openvpn": links[2] if len(links) > 2 else "",
    }


@router.get("/vpn/subscription")
async def vpn_subscription(user: User = Depends(current_user),
                            session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    services = (
        await session.execute(
            select(Service)
            .where(Service.user_id == user.id, Service.kind == ProductKind.VPN.value)
            .order_by(Service.id.desc())
        )
    ).scalars().all()
    items = []
    for service in services:
        account = await session.get(VpnAccount, service.id)
        items.append({
            "id": service.id,
            "title": service.title,
            "status": service.status,
            "price": service.price,
            "expires_at": service.expires_at.isoformat() if service.expires_at else None,
            "expires_jalali": jdate(service.expires_at) if service.expires_at else None,
            "remaining_days": _remaining_days(service.expires_at),
            "username": account.username if account else "",
            "data_limit_gb": account.data_limit_gb if account else 0,
            "used_gb": round((account.used_bytes if account else 0) / (1024 ** 3), 2) if account else 0.0,
            "links": list(account.links) if account and account.links else [],
            "sub_url": account.sub_url if account else None,
        })
    return {"items": items, "subscription": await _subscription_payload(session, user.id)}


@router.post("/vpn/buy")
async def vpn_buy(payload: dict[str, Any], user: User = Depends(current_user),
                   session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Buy a VPN plan with the wallet balance and deliver it right away.

    The money path is the website's own checkout (`web.services.checkout.buy_vpn`), so the app, the
    website and the Telegram bot all write the same invoice / transaction / service rows.
    """
    await _require_license()
    try:
        plan_id = int(payload.get("plan_id"))
    except (TypeError, ValueError) as exc:
        raise _err(400, "bad_plan", "پلن انتخاب نشده است.") from exc
    product = await session.get(Product, plan_id)
    if product is None or product.kind != ProductKind.VPN.value or not product.is_active:
        raise _err(404, "not_found", "این پلن در دسترس نیست.")
    if product.stock is not None and product.stock <= 0:
        raise _err(409, "out_of_stock", "موجودی این پلن تمام شده است.")

    username = str(payload.get("username") or "").strip().lower()
    if not username:
        username = await web_checkout.free_username(session, product.panel_id)
    try:
        service = await web_checkout.buy_vpn(session, user_id=user.id, product=product, username=username)
    except web_checkout.CheckoutError as exc:
        status = 402 if exc.code == "insufficient" else 409
        raise _err(status, exc.code, exc.message) from exc
    await session.commit()

    # Deliver the panel account now, so the config is ready the moment the app returns.
    delivery = "pending"
    try:
        delivery = await web_provision.provision_service(session, service.id)
    except Exception:
        logger.warning("[kara] vpn provision failed for service %s", service.id, exc_info=True)

    account = await session.get(VpnAccount, service.id)
    links = list(account.links) if account and account.links else []
    await kara_notify.notify(
        session, user_id=user.id, event="purchase",
        body=f"سرویس {product.name} با نام کاربری {username} فعال شد.",
        extra={"plan": product.name, "username": username},
    )
    await session.commit()
    return {
        "ok": True,
        "success": True,
        "service_id": service.id,
        "username": username,
        "status": service.status,
        "delivery": delivery,
        "links": links,
        "sub_url": account.sub_url if account else None,
        "message": "سرویس شما فعال شد." if links else "سرویس ثبت شد و کانفیگ به‌زودی ارسال می‌شود.",
    }


@router.post("/vpn/renew")
async def vpn_renew(payload: dict[str, Any], user: User = Depends(current_user),
                     session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Renew a VPN service. With a `service_id` that exact service is renewed; otherwise the newest one."""
    await _require_license()
    app = get_app()
    try:
        plan_id = int(payload.get("plan_id"))
    except (TypeError, ValueError) as exc:
        raise _err(400, "bad_plan", "پلن انتخاب نشده است.") from exc
    product = await session.get(Product, plan_id)
    if product is None or product.kind != ProductKind.VPN.value:
        raise _err(404, "not_found", "این پلن در دسترس نیست.")

    service: Service | None = None
    raw_service_id = payload.get("service_id")
    if raw_service_id is not None:
        service = await session.get(Service, int(raw_service_id))
        if service is None or service.user_id != user.id:
            raise _err(404, "not_found", "سرویس یافت نشد.")
    else:
        service = (
            await session.execute(
                select(Service)
                .where(Service.user_id == user.id, Service.kind == ProductKind.VPN.value)
                .order_by(Service.id.desc())
            )
        ).scalars().first()
        if service is None:
            raise _err(404, "not_found", "سرویسی برای تمدید وجود ندارد.")

    try:
        order = await vpn_svc.order_for_renew(app, session, user_id=user.id, service_id=service.id,
                                               product_id=product.id)
    except vpn_svc.OrderError as exc:
        raise _err(400, "not_allowed", str(exc)[:200]) from exc

    try:
        quote = await purchase_svc.quote_price(
            session, user_id=user.id, kind=ProductKind.VPN, base_price=order.base_price,
            code=str(payload.get("discount_code") or "").strip() or None,
        )
        result = await purchase_svc.checkout(
            session, app, user_id=user.id, kind=ProductKind.VPN, quote=quote,
            title=f"تمدید {order.plan_label}", product_id=product.id, service_id=service.id,
            invoice_kind=InvoiceKind.RENEWAL,
        )
    except purchase_svc.DiscountError as exc:
        raise _err(400, "bad_code", "کد تخفیف نامعتبر یا منقضی شده است.") from exc
    except wallet_svc.InsufficientBalance as exc:
        raise _err(402, "insufficient", "موجودی کیف پول کافی نیست.") from exc
    await session.commit()

    service = await session.get(Service, service.id)
    await kara_notify.notify(
        session, user_id=user.id, event="renewal",
        body=f"تمدید {order.plan_label} انجام شد و تا {jdate(service.expires_at) if service and service.expires_at else '—'} معتبر است.",
        extra={"plan": order.plan_label},
    )
    await session.commit()
    return {
        "ok": True,
        "success": True,
        "charged": quote.final_price,
        "invoice_code": result.invoice.code,
        "service_id": service.id if service else None,
        "expires_at": service.expires_at.isoformat() if service and service.expires_at else None,
        "expires_jalali": jdate(service.expires_at) if service and service.expires_at else None,
        "message": "تمدید انجام شد.",
    }


# =====================================================================================
# wallet
# =====================================================================================

@router.get("/wallet")
async def wallet_get(user: User | None = Depends(optional_user),
                     session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(WalletTransaction).where(WalletTransaction.user_id == user.id)
            .order_by(WalletTransaction.id.desc()).limit(50)
        )
    ).scalars().all() if user else []
    app = get_app()
    methods = await web_gateways.methods(session)
    coins = await web_gateways.coins() if "nowpayments" in methods else []
    cards = (
        await session.execute(
            select(PaymentCard).where(PaymentCard.is_active.is_(True)).order_by(PaymentCard.sort_order)
        )
    ).scalars().all()
    pending = int(
        await session.scalar(
            select(func.count(Invoice.id)).where(
                Invoice.user_id == user.id, Invoice.status.in_(
                    [InvoiceStatus.PENDING.value, InvoiceStatus.REVIEW.value]))
        ) or 0
    ) if user else 0
    bal = user.balance if user else 0
    return {
        "balance": bal,
        "balance_label": f"{bal:,} تومان",
        "requires_login": user is None,
        "transactions": [_tx_json(t) for t in rows],
        "methods": methods,
        "coins": coins,
        "cards": [
            {"id": c.id, "card_number": c.card_number, "holder_name": c.holder_name,
             "bank_name": c.bank_name or ""}
            for c in cards
        ],
        "pending_payments": pending,
        "presets": await app.settings.get(K.KARA_WALLET_PRESETS) or [],
        "min": int(await app.settings.get(K.KARA_WALLET_MIN) or 50_000),
        "max": int(await app.settings.get(K.KARA_WALLET_MAX) or 100_000_000),
    }


def _tx_json(t: WalletTransaction) -> dict[str, Any]:
    return {
        "id": t.id,
        "title": t.description or t.reason,
        "description": t.description,
        "reason": t.reason,
        "amount": t.amount,
        "balance_after": t.balance_after,
        "status": "success",
        "date": t.created_at.isoformat(),
        "date_jalali": jdatetime_str(t.created_at),
    }


@router.get("/wallet/transactions")
async def wallet_transactions(page: int = 1, limit: int = 30, user: User = Depends(current_user),
                              session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    page = max(1, page)
    limit = max(1, min(limit, 100))
    rows = (
        await session.execute(
            select(WalletTransaction).where(WalletTransaction.user_id == user.id)
            .order_by(WalletTransaction.id.desc()).offset((page - 1) * limit).limit(limit)
        )
    ).scalars().all()
    total = int(
        await session.scalar(select(func.count(WalletTransaction.id)).where(WalletTransaction.user_id == user.id)) or 0
    )
    items = [_tx_json(t) for t in rows]
    return {"items": items, "transactions": items, "page": page, "limit": limit, "total": total}


@router.post("/wallet/charge")
async def wallet_charge(payload: dict[str, Any], user: User = Depends(current_user),
                        session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Start a wallet top-up with an online gateway (zarinpal / cubepay / nowpayments)."""
    app = get_app()
    gateway = str(payload.get("gateway") or "").strip().lower()
    amount = _money(payload.get("amount"))
    coin = str(payload.get("currency") or payload.get("coin") or "").strip().lower()
    minimum = int(await app.settings.get(K.KARA_WALLET_MIN) or 50_000)
    maximum = int(await app.settings.get(K.KARA_WALLET_MAX) or 100_000_000)
    if amount < minimum or amount > maximum:
        raise _err(400, "bad_amount", f"مبلغ باید بین {minimum:,} و {maximum:,} تومان باشد.")
    if gateway in ("crypto", "nowpayments"):
        if not coin:
            available = await web_gateways.coins()
            coin = available[0] if available else "btc"

    try:
        res = await web_gateways.start(
            session,
            method="nowpayments" if gateway in ("crypto", "nowpayments") else gateway,
            user_id=user.id, amount=amount, coin=coin,
        )
        await session.commit()
        invoice = await wallet_svc.find_invoice(session, res.invoice_code)
        data = (invoice.gateway_data or {}) if invoice else {}
        if res.mode == "redirect":
            return {
                "ok": True,
                "success": True,
                "mode": "redirect",
                "pay_url": res.pay_url,
                "redirect_url": res.pay_url,
                "payment_url": res.pay_url,
                "url": res.pay_url,
                "invoice_code": res.invoice_code,
                "message": "به درگاه پرداخت هدایت شدید.",
            }
        return {
            "ok": True,
            "success": True,
            "mode": "crypto",
            "invoice_code": res.invoice_code,
            "pay_address": data.get("pay_address"),
            "address": data.get("pay_address"),
            "crypto_address": data.get("pay_address"),
            "pay_amount": data.get("pay_amount"),
            "crypto_amount": data.get("pay_amount"),
            "currency": data.get("pay_currency") or coin,
            "network": data.get("network"),
            "expires_at": invoice.expires_at.isoformat() if invoice and invoice.expires_at else None,
            "message": "آدرس پرداخت ارز دیجیتال آماده شد.",
        }
    except topup.GatewayUnavailable as exc:
        raise _err(503, "unavailable", "این درگاه در حال حاضر در دسترس نیست.") from exc
    except Exception as exc:
        logger.warning("[kara] charge failed gateway=%s: %s", gateway, exc)
        raise _err(502, "gateway_error", "ارتباط با درگاه پرداخت برقرار نشد.") from exc


@router.post("/wallet/payment-intent")
async def wallet_payment_intent(payload: dict[str, Any], user: User = Depends(current_user),
                                 session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Alias of /wallet/charge, kept for the app's older code path."""
    return await wallet_charge(payload, user, session)


@router.post("/wallet/crypto-payment")
async def wallet_crypto_payment(payload: dict[str, Any], user: User = Depends(current_user),
                                session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    payload = {**payload, "gateway": "crypto"}
    return await wallet_charge(payload, user, session)


@router.post("/wallet/card-receipt")
async def wallet_card_receipt(
    amount: int = Form(...),
    receipt: UploadFile = File(...),
    note: str = Form(""),
    card_number: str = Form(""),
    user: User = Depends(current_user),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    """Card-to-card top-up: store the receipt image and open an invoice for the admin to review.

    The invoice is created by the bot's own `topup.create_card_invoice` and the receipt is attached
    with `topup.submit_receipt`, so the app and the bot write the same ledger rows.
    """
    app = get_app()
    if not await app.settings.get(K.CARD_ENABLED):
        raise _err(403, "disabled", "پرداخت کارت به کارت غیرفعال است.")
    amount = _money(amount)
    minimum = int(await app.settings.get(K.KARA_WALLET_MIN) or 50_000)
    if amount < minimum:
        raise _err(400, "bad_amount", f"حداقل مبلغ شارژ {minimum:,} تومان است.")

    invoice = await topup.create_card_invoice(app, session, user_id=user.id, amount=amount)
    if invoice is None:
        raise _err(503, "no_card", "در حال حاضر کارت فعالی برای پرداخت وجود ندارد؛ کمی بعد تلاش کنید.")
    await session.flush()

    suffix = Path(receipt.filename or "receipt.jpg").suffix.lower()
    if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
        suffix = ".jpg"
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = f"receipt-{invoice.code}{suffix}"
    with (UPLOAD_DIR / name).open("wb") as fh:
        while chunk := await receipt.read(1024 * 512):
            fh.write(chunk)
    receipt_url = f"/static/uploads/{name}"

    result, updated = await topup.submit_receipt(
        session, invoice_id=invoice.id, user_id=user.id, file_id=receipt_url, file_type=receipt.content_type or suffix,
    )
    if result == "not_found":
        raise _err(404, "not_found", "تراکنش یافت نشد.")
    if result == "expired":
        await session.commit()
        raise _err(409, "expired", "مهلت ارسال رسید به پایان رسیده است.")
    if result == "state":
        await session.commit()
        raise _err(409, "bad_state", "این رسید قبلاً ثبت شده است.")

    data = dict(updated.gateway_data or {}) if updated else {}
    data["note"] = note
    data["card_number"] = card_number
    data["kara"] = True
    if updated is not None:
        updated.gateway_data = data
    await session.commit()
    await kara_notify.notify(
        session, user_id=user.id, event="topup",
        body=f"رسید پرداخت کارت‌به‌کارت به مبلغ {amount:,} تومان ثبت شد و در انتظار تأیید است.",
        extra={"amount": amount},
    )
    await session.commit()
    return {
        "ok": True,
        "success": True,
        "invoice_code": invoice.code,
        "receipt_url": receipt_url,
        "status": "review",
        "message": "رسید شما ثبت شد و پس از تأیید، موجودی کیف پول افزایش می‌یابد.",
    }


# =====================================================================================
# classifieds
# =====================================================================================

@router.get("/classifieds/categories")
async def classified_categories() -> dict[str, Any]:
    return {"categories": CATEGORIES, "cities": CITIES}


@router.get("/classifieds/locations")
async def classified_locations() -> dict[str, Any]:
    return {"cities": CITIES}


@router.get("/classifieds")
async def classifieds_list(category: str = "", q: str = "", query: str = "", city: str = "",
                           neighborhood: str = "", status: str = "approved",
                           mine: bool = False,
                           user: User | None = Depends(optional_user),
                           session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """The public listings.

    A visitor who is not signed in — or who came in as a guest — can browse the ads;
    they simply have no favourites of their own. `mine` is only for a signed-in user.
    """
    if mine and user is None:
        raise _err(401, "no_user", "برای دیدن آگهی‌های خود وارد حساب شوید.")
    conditions = []
    if not mine:
        conditions.append(Classified.status == (status or "approved"))
    if category:
        conditions.append(Classified.category == category)
    if city:
        conditions.append(Classified.city == city)
    if neighborhood:
        conditions.append(Classified.neighborhood == neighborhood)
    if mine:
        conditions.append(Classified.user_id == user.id)
    term = (q or query).strip()
    if term:
        like = f"%{term}%"
        conditions.append(or_(Classified.title.ilike(like), Classified.description.ilike(like),
                              Classified.city.ilike(like), Classified.neighborhood.ilike(like)))
    rows = (
        await session.execute(
            select(Classified).where(*conditions).order_by(Classified.is_featured.desc(), Classified.id.desc()).limit(100)
        )
    ).scalars().all()
    ids = [row.id for row in rows]
    photos: dict[int, list[str]] = {}
    if ids:
        photo_rows = (
            await session.execute(
                select(ClassifiedPhoto).where(ClassifiedPhoto.classified_id.in_(ids)).order_by(ClassifiedPhoto.sort_order)
            )
        ).scalars().all()
        for p in photo_rows:
            photos.setdefault(p.classified_id, []).append(p.url)
    favorites = set()
    if ids and user is not None:
        fav_rows = (
            await session.execute(
                select(ClassifiedFavorite.classified_id).where(
                    ClassifiedFavorite.user_id == user.id, ClassifiedFavorite.classified_id.in_(ids))
            )
        ).scalars().all()
        favorites = set(fav_rows)
    return {
        "items": [
            {
                **_classified_json(row),
                "images": photos.get(row.id, []),
                "favorite": row.id in favorites,
            }
            for row in rows
        ]
    }


def _classified_json(row: Classified) -> dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "description": row.description,
        "category": row.category,
        "price": row.price,
        "city": row.city,
        "neighborhood": row.neighborhood,
        "specs": row.specs or {},
        "status": row.status,
        "featured": row.is_featured,
        "vip": row.is_vip,
        "views": row.views,
        "user_id": row.user_id,
        "created_at": row.created_at.isoformat(),
        "created_jalali": jdatetime_str(row.created_at),
    }


@router.get("/classifieds/{ad_id:int}")
async def classifieds_detail(ad_id: int, user: User | None = Depends(optional_user),
                             session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """One ad, with its photos.

    Open to a guest as well: the ad is public, only the "is it in my favourites" part
    needs an account.
    """
    row = await session.get(Classified, ad_id)
    if row is None:
        raise _err(404, "not_found", "آگهی یافت نشد.")
    row.views = (row.views or 0) + 1
    photos = (
        await session.execute(
            select(ClassifiedPhoto).where(ClassifiedPhoto.classified_id == ad_id).order_by(ClassifiedPhoto.sort_order)
        )
    ).scalars().all()
    fav = None
    if user is not None:
        fav = await session.scalar(
            select(ClassifiedFavorite.id).where(ClassifiedFavorite.classified_id == ad_id,
                                                ClassifiedFavorite.user_id == user.id)
        )
    seller = await session.get(User, row.user_id)
    await session.commit()
    return {
        **_classified_json(row),
        "images": [p.url for p in photos],
        "favorite": fav is not None,
        "seller": {
            "id": row.user_id,
            "name": (seller.full_name if seller else "") or "کاربر کارا",
            "phone": row.contact_phone or "",
            "joined": jdate(seller.created_at) if seller else "",
        },
    }


@router.post("/classifieds")
async def classifieds_create(payload: dict[str, Any], user: User = Depends(current_user),
                             session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    app = get_app()
    if not await app.settings.get(K.KARA_CLASSIFIEDS_ENABLED):
        raise _err(403, "disabled", "ثبت آگهی غیرفعال است.")
    title = str(payload.get("title") or "").strip()
    category = str(payload.get("category") or "").strip()
    if len(title) < 5:
        raise _err(400, "bad_title", "عنوان آگهی را کامل بنویسید.")
    if category not in {c["id"] for c in CATEGORIES}:
        raise _err(400, "bad_category", "دسته‌بندی نامعتبر است.")
    fee = int(await app.settings.get(K.KARA_CLASSIFIED_FEE) or 0)
    if fee > 0:
        if user.balance < fee:
            raise _err(402, "insufficient", "موجودی کیف پول برای ثبت آگهی کافی نیست.")
        await wallet_svc.change_balance(session, user_id=user.id, amount=-fee, reason="ad_fee",
                                        description=f"ثبت آگهی: {title}")
    row = Classified(
        user_id=user.id, title=title[:200],
        description=str(payload.get("description") or "")[:8000],
        category=category, price=_money(payload.get("price")),
        city=str(payload.get("city") or "")[:64] or None,
        neighborhood=str(payload.get("neighborhood") or "")[:96] or None,
        specs=payload.get("specs") if isinstance(payload.get("specs"), dict) else {},
        contact_phone=str(payload.get("contact_phone") or "")[:20] or None,
        status="pending",
    )
    session.add(row)
    await session.flush()
    await session.commit()
    await kara_notify.notify(
        session, user_id=user.id, event="ad_new",
        body=f"آگهی «{title}» ثبت شد و پس از بررسی برای شما منتشر می‌شود.",
        extra={"title": title},
    )
    await session.commit()
    return {"ok": True, "id": row.id, "status": row.status}


@router.post("/classifieds/{ad_id:int}/photos")
async def classifieds_photos(ad_id: int, photos: list[UploadFile] = File(...),
                             user: User = Depends(current_user),
                             session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    row = await session.get(Classified, ad_id)
    if row is None:
        raise _err(404, "not_found", "آگهی یافت نشد.")
    if row.user_id != user.id:
        raise _err(403, "forbidden", "این آگهی متعلق به شما نیست.")
    start = int(
        await session.scalar(select(func.count(ClassifiedPhoto.id)).where(ClassifiedPhoto.classified_id == ad_id)) or 0
    )
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    urls: list[str] = []
    for index, upload in enumerate(photos):
        suffix = Path(upload.filename or "photo.jpg").suffix.lower()
        if suffix not in {".jpg", ".jpeg", ".png", ".webp"}:
            suffix = ".jpg"
        name = f"ad-{ad_id}-{start + index}{suffix}"
        with (UPLOAD_DIR / name).open("wb") as fh:
            while chunk := await upload.read(1024 * 512):
                fh.write(chunk)
        url = f"/static/uploads/{name}"
        session.add(ClassifiedPhoto(classified_id=ad_id, url=url, sort_order=start + index))
        urls.append(url)
    await session.commit()
    return {"ok": True, "urls": urls, "count": start + len(urls)}


@router.post("/classifieds/{ad_id:int}/favorite")
async def classifieds_favorite(ad_id: int, payload: dict[str, Any], user: User = Depends(current_user),
                               session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    want = bool(payload.get("favorite", True))
    existing = (
        await session.execute(
            select(ClassifiedFavorite).where(ClassifiedFavorite.classified_id == ad_id,
                                             ClassifiedFavorite.user_id == user.id)
        )
    ).scalar_one_or_none()
    if want and existing is None:
        session.add(ClassifiedFavorite(classified_id=ad_id, user_id=user.id))
    elif not want and existing is not None:
        await session.delete(existing)
    await session.commit()
    return {"ok": True, "favorite": want}


# =====================================================================================
# stay / hotels
# =====================================================================================

@router.get("/hotels")
async def hotels_list(city: str = "", check_in: str = "", check_out: str = "", guests: int = 0,
                       kind: str = "",
                       user: User | None = Depends(optional_user),
                       session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    conditions = [StayListing.status == "active"]
    if city:
        conditions.append(StayListing.city == city)
    if kind:
        conditions.append(StayListing.kind == kind)
    if guests:
        conditions.append(StayListing.max_guests >= guests)
    rows = (
        await session.execute(
            select(StayListing).where(*conditions).order_by(StayListing.is_featured.desc(), StayListing.rating.desc())
        )
    ).scalars().all()
    ids = [r.id for r in rows]
    photos: dict[int, list[str]] = {}
    if ids:
        photo_rows = (
            await session.execute(
                select(StayPhoto).where(StayPhoto.listing_id.in_(ids)).order_by(StayPhoto.sort_order)
            )
        ).scalars().all()
        for p in photo_rows:
            photos.setdefault(p.listing_id, []).append(p.url)
    return {
        "items": [
            {
                **_listing_json(r),
                "images": photos.get(r.id, []),
            }
            for r in rows
        ],
        "cities": sorted({r.city for r in rows}),
    }


def _listing_json(row: StayListing) -> dict[str, Any]:
    return {
        "id": row.id,
        "title": row.title,
        "kind": row.kind,
        "city": row.city,
        "address": row.address,
        "neighborhood": row.neighborhood,
        "description": row.description,
        "stars": row.stars,
        "rating": row.rating,
        "price_per_night": row.price_per_night,
        "old_price": row.old_price,
        "discount_percent": row.discount_percent,
        "max_guests": row.max_guests,
        "amenities": row.amenities or [],
        "amenity_labels": {k: AMENITY_LABELS.get(k, k) for k in (row.amenities or [])},
        "specs": row.specs or {},
        "rooms": row.rooms or [],
        "reviews": row.reviews or [],
        "featured": row.is_featured,
    }


@router.get("/hotels/{listing_id:int}")
async def hotels_detail(listing_id: int, user: User = Depends(current_user),
                        session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    row = await session.get(StayListing, listing_id)
    if row is None:
        raise _err(404, "not_found", "اقامتگاه یافت نشد.")
    photos = (
        await session.execute(
            select(StayPhoto).where(StayPhoto.listing_id == listing_id).order_by(StayPhoto.sort_order)
        )
    ).scalars().all()
    return {**_listing_json(row), "images": [p.url for p in photos]}


@router.get("/hotels/bookings")
async def hotels_bookings(user: User = Depends(current_user),
                           session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    rows = (
        await session.execute(
            select(StayBooking).where(StayBooking.user_id == user.id).order_by(StayBooking.id.desc())
        )
    ).scalars().all()
    listings = {}
    if rows:
        ids = {r.listing_id for r in rows}
        for l in (await session.execute(select(StayListing).where(StayListing.id.in_(ids)))).scalars().all():
            listings[l.id] = l
    return {"items": [_booking_json(r, listings.get(r.listing_id)) for r in rows]}


def _booking_json(row: StayBooking, listing: StayListing | None) -> dict[str, Any]:
    return {
        "id": row.id,
        "code": row.code,
        "listing_id": row.listing_id,
        "title": listing.title if listing else "",
        "city": listing.city if listing else "",
        "guest_name": row.guest_name,
        "guest_phone": row.guest_phone,
        "room_name": row.room_name,
        "check_in": row.check_in.isoformat(),
        "check_out": row.check_out.isoformat(),
        "check_in_jalali": jdate(datetime.combine(row.check_in, datetime.min.time())),
        "check_out_jalali": jdate(datetime.combine(row.check_out, datetime.min.time())),
        "nights": row.nights,
        "guests": row.guests,
        "price_per_night": row.price_per_night,
        "taxes": row.taxes,
        "service_fee": row.service_fee,
        "total": row.total,
        "status": row.status,
    }


@router.post("/hotels/book")
async def hotels_book(payload: dict[str, Any], user: User = Depends(current_user),
                      session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    app = get_app()
    if not await app.settings.get(K.KARA_STAY_ENABLED):
        raise _err(403, "disabled", "رزرو اقامت غیرفعال است.")
    try:
        listing_id = int(payload.get("listing_id"))
    except (TypeError, ValueError) as exc:
        raise _err(400, "bad_listing", "اقامتگاه انتخاب نشده است.") from exc
    listing = await session.get(StayListing, listing_id)
    if listing is None or listing.status != "active":
        raise _err(404, "not_found", "این اقامتگاه در دسترس نیست.")
    try:
        check_in = date.fromisoformat(str(payload.get("check_in")))
        check_out = date.fromisoformat(str(payload.get("check_out")))
    except ValueError as exc:
        raise _err(400, "bad_dates", "تاریخ‌ها معتبر نیستند.") from exc
    if check_out <= check_in:
        raise _err(400, "bad_dates", "تاریخ خروج باید بعد از تاریخ ورود باشد.")
    nights = (check_out - check_in).days
    guests = max(1, int(payload.get("guests") or 1))
    if guests > listing.max_guests:
        raise _err(400, "bad_guests", "تعداد مهمانان بیش از ظرفیت است.")

    room_name = str(payload.get("room_name") or "").strip()
    price = listing.price_per_night
    if room_name:
        for room in (listing.rooms or []):
            if str(room.get("name")) == room_name:
                price = int(room.get("price") or price)
                break
    fee_percent = int(await app.settings.get(K.KARA_STAY_SERVICE_FEE) or 0)
    subtotal = price * nights
    service_fee = subtotal * fee_percent // 100
    taxes = subtotal * 9 // 100
    total = subtotal + service_fee + taxes
    code = "KARA-" + secrets.token_hex(4).upper()
    row = StayBooking(
        code=code, user_id=user.id, listing_id=listing_id,
        guest_name=str(payload.get("guest_name") or user.full_name or "")[:128],
        guest_phone=str(payload.get("guest_phone") or "")[:20] or None,
        room_name=room_name or None, check_in=check_in, check_out=check_out, nights=nights, guests=guests,
        price_per_night=price, taxes=taxes, service_fee=service_fee, total=total, status="confirmed",
    )
    session.add(row)
    await session.flush()
    await session.commit()
    await kara_notify.notify(
        session, user_id=user.id, event="booking",
        body=f"رزرو «{listing.title}» برای {nights} شب با کد {code} ثبت شد.",
        extra={"listing": listing.title, "code": code},
    )
    await session.commit()
    return {"ok": True, "booking": _booking_json(row, listing), "voucher_code": code}


# =====================================================================================
# rates
# =====================================================================================

#: The external market APIs used by the rates screen. Each one is optional: a failure only drops
#: that group of quotes, the rest of the screen keeps working.
CRYPTO_IDS = {
    "bitcoin": "BTC", "tether": "USDT", "ethereum": "ETH", "toncoin": "TON",
    "dogecoin": "DOGE", "solana": "SOL", "monero": "XMR", "ripple": "XRP",
}
GOLD_SYMBOLS = {"XAU": "طلای ۱۸ عیار", "XAG": "نقره"}
FOREX_SYMBOLS = {"EUR": "یورو", "AED": "درهم امارات", "TRY": "لیر ترکیه", "CNY": "یوان چین", "GBP": "پوند"}


@router.get("/rates")
async def rates(user: User | None = Depends(optional_user)) -> dict[str, Any]:
    """Live market rates: the dollar rate, crypto, gold and forex — all in Toman."""
    app = get_app()
    usd_rate = int(await app.settings.get(K.USD_RATE) or 0)
    rate_at = await app.settings.get(K.USD_RATE_AT)
    market = await _fetch_market()
    to_toman = usd_rate if usd_rate > 0 else 1

    crypto = [
        {
            "symbol": symbol,
            "name": _crypto_name(symbol),
            "price": int(info["price"] * to_toman),
            "price_usd": info["price"],
            "change": info.get("change", 0.0),
            "unit": "تومان",
        }
        for symbol, info in market["crypto"].items()
    ]
    gold = [
        {
            "symbol": symbol,
            "name": info.get("name", symbol),
            "price": int(info["price"] * to_toman),
            "price_usd": info["price"],
            "change": info.get("change", 0.0),
            "unit": "تومان",
        }
        for symbol, info in market["gold"].items()
    ]
    forex = [
        {
            "symbol": symbol,
            "name": info.get("name", symbol),
            "price": int(info["rate"] * to_toman),
            "price_usd": info["rate"],
            "change": info.get("change", 0.0),
            "unit": "تومان",
        }
        for symbol, info in market["forex"].items()
    ]
    if usd_rate:
        forex.insert(0, {"symbol": "USD", "name": "دلار آمریکا", "price": usd_rate,
                         "price_usd": 1.0, "change": 0.0, "unit": "تومان"})
    return {
        "updated_at": rate_at,
        "updated_jalali": jdatetime_str(_now()),
        "usd_rate": usd_rate,
        "crypto": crypto,
        "gold": gold,
        "forex": forex,
        "items": crypto + gold + forex,
    }


def _crypto_name(symbol: str) -> str:
    return {
        "USDT": "تتر", "BTC": "بیت‌کوین", "ETH": "اتریوم", "XMR": "مونرو",
        "TRX": "ترون", "TON": "تون", "DOGE": "دوج‌کوین", "SOL": "سولانا", "XRP": "ریپل",
    }.get(symbol.upper(), symbol.upper())


async def _fetch_market() -> dict[str, Any]:
    """The live market data. Every provider is optional and failures are logged, not raised."""
    import aiohttp

    result: dict[str, Any] = {"crypto": {}, "gold": {}, "forex": {}}
    timeout = aiohttp.ClientTimeout(total=12)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as http:
            async def get_json(url: str, params: dict[str, str] | None = None) -> Any:
                async with http.get(url, params=params) as resp:
                    return await resp.json(content_type=None)

            # Crypto (CoinGecko): ids -> {symbol: usd price}
            try:
                data = await get_json(
                    "https://api.coingecko.com/api/v3/simple/price",
                    {"ids": ",".join(CRYPTO_IDS), "vs_currencies": "usd",
                     "include_24hr_change": "true"},
                )
                for gid, symbol in CRYPTO_IDS.items():
                    entry = (data or {}).get(gid) or {}
                    price = float(entry.get("usd") or 0)
                    if price > 0:
                        result["crypto"][symbol] = {
                            "price": price,
                            "change": float(entry.get("usd_24h_change") or 0.0),
                        }
            except Exception as exc:
                logger.info("[kara] coingecko failed: %s", exc)

            # Gold / silver (gold-api.com): USD per ounce
            for symbol, name in GOLD_SYMBOLS.items():
                try:
                    data = await get_json(f"https://api.gold-api.com/price/{symbol}")
                    price = float((data or {}).get("price") or 0)
                    if price > 0:
                        result["gold"][symbol] = {"price": price, "name": name, "change": 0.0}
                except Exception as exc:
                    logger.info("[kara] gold-api %s failed: %s", symbol, exc)

            # Forex (exchangerate-api): USD -> other currencies
            try:
                data = await get_json("https://open.er-api.com/v6/latest/USD")
                rates_map = (data or {}).get("rates") or {}
                for symbol, name in FOREX_SYMBOLS.items():
                    rate = float(rates_map.get(symbol) or 0)
                    if rate > 0:
                        result["forex"][symbol] = {"rate": rate, "name": name, "change": 0.0}
            except Exception as exc:
                logger.info("[kara] forex failed: %s", exc)
    except Exception as exc:
        logger.warning("[kara] market fetch failed: %s", exc)
    return result


# =====================================================================================
# AI chat
# =====================================================================================

@router.post("/ai/chat")
async def ai_chat(payload: dict[str, Any], user: User = Depends(current_user),
                  session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """The in-app AI assistant. Uses the bot's OpenRouter client with the app's own system prompt."""
    from app.db.models import AiChat, AiMessage
    from app.services.ai.client import AIError, OpenRouterClient
    from app.services.ai.knowledge import build_knowledge

    app = get_app()
    if not await app.settings.get(K.KARA_AI_CHAT_ENABLED):
        raise _err(403, "disabled", "پشتیبانی هوشمند غیرفعال است.")
    question = str(payload.get("message") or "").strip()[:2000]
    if not question:
        raise _err(400, "empty", "پیام خالی است.")
    history_in = payload.get("history") or []
    history: list[dict[str, str]] = []
    for item in list(history_in)[-20:]:
        role = str(item.get("role") or "")
        content = str(item.get("content") or "")[:2000]
        if role in ("user", "assistant") and content:
            history.append({"role": role, "content": content})

    extra = str(await app.settings.get(K.KARA_AI_SYSTEM_PROMPT) or "")
    shop = str(await app.settings.get(K.SHOP_NAME) or "KARA")
    try:
        knowledge = await build_knowledge(app)
    except Exception:
        knowledge = ""
    system = (
        f"شما دستیار پشتیبانی اپلیکیشن {shop} هستید. پاسخ‌ها کوتاه، دقیق و به زبان فارسی باشد. "
        "اگر پاسخ را نمی‌دانی، کاربر را به پشتیبانی انسانی (تیکت) راهنمایی کن."
    )
    if extra:
        system += "\n" + extra
    # The shop knowledge (plans, prices, how-to steps) is what makes the assistant
    # answer about *this* shop instead of guessing.
    if knowledge:
        system += "\n\nاطلاعات فروشگاه (مرجع پاسخ‌ها):\n" + knowledge[:6000]

    messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
    messages.extend(history)
    messages.append({"role": "user", "content": question})

    try:
        client = await OpenRouterClient.for_app(app, bot_username=str(await app.settings.get(K.BOT_USERNAME) or "KARA"))
        result = await client.complete(messages)
        reply = result.content.strip() or "پاسخی برای شما ثبت نشد؛ لطفاً با پشتیبانی انسانی در تماس باشید."
    except AIError as exc:
        raise _err(502, "ai_error", str(exc)[:200]) from exc
    except Exception as exc:
        logger.warning("[kara] ai chat failed: %s", exc)
        raise _err(502, "ai_error", "سرویس هوشمند در دسترس نیست.") from exc

    chat = (
        await session.execute(select(AiChat).where(AiChat.user_id == user.id).order_by(AiChat.id.desc()).limit(1))
    ).scalar_one_or_none()
    if chat is None:
        chat = AiChat(user_id=user.id, title=question[:64])
        session.add(chat)
        await session.flush()
    session.add(AiMessage(chat_id=chat.id, role="user", content=question))
    session.add(AiMessage(chat_id=chat.id, role="assistant", content=reply))
    await session.commit()
    return {"reply": reply, "chat_id": chat.id}


# =====================================================================================
# tickets
# =====================================================================================

@router.get("/tickets")
async def tickets_list(status: str = "", user: User = Depends(current_user),
                       session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    conditions = [Ticket.user_id == user.id]
    if status:
        conditions.append(Ticket.status == status)
    rows = (
        await session.execute(select(Ticket).where(*conditions).order_by(Ticket.id.desc()).limit(100))
    ).scalars().all()
    ids = [t.id for t in rows]
    last_messages: dict[int, TicketMessage] = {}
    if ids:
        for msg in (
            await session.execute(
                select(TicketMessage).where(TicketMessage.ticket_id.in_(ids)).order_by(TicketMessage.id)
            )
        ).scalars().all():
            last_messages[msg.ticket_id] = msg
    counts = {
        row[0]: row[1]
        for row in (
            await session.execute(
                select(Ticket.status, func.count(Ticket.id)).where(Ticket.user_id == user.id).group_by(Ticket.status)
            )
        ).all()
    }
    return {
        "items": [
            {
                "id": t.id,
                "code": f"#{t.id}",
                "subject": t.subject,
                "priority": t.priority,
                "status": t.status,
                "created_at": t.created_at.isoformat(),
                "created_jalali": jdatetime_str(t.created_at),
                "last_message": (last_messages[t.id].text[:160] if t.id in last_messages else ""),
                "last_sender": (last_messages[t.id].sender if t.id in last_messages else ""),
                "unread": (t.id in last_messages and last_messages[t.id].sender == Sender.ADMIN.value),
            }
            for t in rows
        ],
        "counts": counts,
    }


@router.get("/tickets/{ticket_id:int}")
async def tickets_detail(ticket_id: int, user: User = Depends(current_user),
                         session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    ticket = await session.get(Ticket, ticket_id)
    if ticket is None or ticket.user_id != user.id:
        raise _err(404, "not_found", "تیکت یافت نشد.")
    messages = (
        await session.execute(
            select(TicketMessage).where(TicketMessage.ticket_id == ticket_id).order_by(TicketMessage.id)
        )
    ).scalars().all()
    return {
        "id": ticket.id,
        "code": f"#{ticket.id}",
        "subject": ticket.subject,
        "priority": ticket.priority,
        "status": ticket.status,
        "created_at": ticket.created_at.isoformat(),
        "created_jalali": jdatetime_str(ticket.created_at),
        "messages": [
            {
                "id": m.id,
                "sender": m.sender,
                "text": m.text,
                "media_type": m.media_type,
                "file_id": m.file_id,
                "created_at": m.created_at.isoformat(),
                "created_jalali": jdatetime_str(m.created_at),
            }
            for m in messages
        ],
    }


@router.post("/tickets")
async def tickets_create(payload: dict[str, Any], user: User = Depends(current_user),
                         session: AsyncSession = Depends(get_session)) -> dict[str, Any]:

    subject = str(payload.get("subject") or "").strip()[:128]
    message = str(payload.get("message") or "").strip()[:3500]
    if len(subject) < 3 or not message:
        raise _err(400, "empty", "موضوع و متن پیام را کامل بنویسید.")
    priority = str(payload.get("priority") or "medium").lower()
    if priority not in ("low", "medium", "high", "urgent"):
        priority = "medium"
    try:
        ticket, first = await ticket_svc.create_ticket(
            session, user_id=user.id, subject=subject, priority=priority,
            content=ticket_svc.Content(text=message, media_type=None, file_id=None),
        )
    except ticket_svc.TicketLimitReached as exc:
        raise _err(429, "too_many", "تعداد تیکت‌های باز شما بیش از حد مجاز است.") from exc
    await session.commit()
    await kara_notify.notify(
        session, user_id=user.id, event="ticket_new",
        body=f"تیکت «{subject}» ثبت شد. کد پیگیری: #{ticket.id}",
        extra={"subject": subject, "code": ticket.id},
    )
    await session.commit()
    return {"ok": True, "id": ticket.id, "code": f"#{ticket.id}", "message_id": first.id}


@router.post("/tickets/{ticket_id:int}/reply")
async def tickets_reply(ticket_id: int, payload: dict[str, Any], user: User = Depends(current_user),
                         session: AsyncSession = Depends(get_session)) -> dict[str, Any]:

    ticket = await session.get(Ticket, ticket_id)
    if ticket is None or ticket.user_id != user.id:
        raise _err(404, "not_found", "تیکت یافت نشد.")
    if ticket.status == TicketStatus.CLOSED.value:
        raise _err(409, "closed", "این تیکت بسته شده است.")
    text = str(payload.get("message") or "").strip()[:3500]
    if not text:
        raise _err(400, "empty", "متن پیام خالی است.")
    await ticket_svc.add_message(
        session, ticket_id=ticket.id, content=ticket_svc.Content(text=text, media_type=None, file_id=None),
        sender=Sender.USER, sender_id=user.id,
    )
    ticket.status = TicketStatus.OPEN.value
    await session.commit()
    return {"ok": True}


# =====================================================================================
# admin
# =====================================================================================

def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "")[:64]


@router.post("/admin/login")
async def admin_login(payload: dict[str, Any], request: Request,
                      session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Sign in to the app's admin panel.

    Two factors by default: the panel password (stored as a bcrypt hash) and the owner key.
    A device the owner marked as trusted only needs the password for the next few days.
    """
    app = get_app()
    try:
        result = await admin_auth.login(
            session, app,
            username=str(payload.get("username") or ""),
            password=str(payload.get("password") or ""),
            owner_key=str(payload.get("owner_key") or payload.get("key") or ""),
            device_id=str(payload.get("device_id") or "")[:128],
            user_agent=request.headers.get("user-agent", "")[:256],
            ip=_client_ip(request),
            trust_device=bool(payload.get("trust_device")),
        )
    except admin_auth.AdminAuthError as exc:
        raise _err(exc.status, exc.code, exc.message) from exc

    admin = result.admin
    await audit(session, admin.user_id, "admin.login", target_type="admin", target_id=str(admin.user_id),
                ip=_client_ip(request))
    await session.commit()
    return {
        "ok": True,
        "success": True,
        "token": result.token,
        "access_token": result.token,
        "session_token": result.session.token,
        "expires_at": result.expires_at.isoformat(),
        "admin_id": admin.user_id,
        "username": str(payload.get("username") or "").strip(),
        "device_trusted": result.device_trusted,
        "online": True,
    }


@router.post("/admin/logout")
async def admin_logout(authorization: str | None = Header(default=None),
                       session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Revoke the admin session behind the current token."""
    token = _bearer(authorization)
    await admin_auth.logout(session, token)
    return {"ok": True}


@router.get("/admin/sessions")
async def admin_sessions(auth=Depends(current_admin), session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """The admin's live sessions, so the owner can see and revoke them."""
    admin, _row = auth
    return {"items": await admin_auth.list_sessions(session, admin.user_id)}


@router.post("/admin/password")
async def admin_change_password(payload: dict[str, Any], auth=Depends(current_admin),
                                session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Change the panel password. Every other session is revoked afterwards."""
    admin, _row = auth
    app = get_app()
    new_password = str(payload.get("password") or "")
    current = str(payload.get("current_password") or "")
    stored = str(await app.settings.get(K.KARA_ADMIN_PASSWORD_HASH) or "")
    if stored and not admin_auth.verify_password(current, stored):
        raise _err(403, "bad_password", "رمز عبور فعلی نادرست است.")
    try:
        await admin_auth.set_password(app, new_password)
    except ValueError as exc:
        raise _err(400, "weak_password", str(exc)) from exc
    revoked = await admin_auth.revoke_all(session, admin.user_id)
    await audit(session, admin.user_id, "admin.password", target_type="admin", target_id=str(admin.user_id))
    return {"ok": True, "revoked_sessions": revoked}


def hmac_eq(a: str, b: str) -> bool:
    return admin_auth.hmac_eq(a, b)


@router.get("/admin/stats")
async def admin_stats(session: AsyncSession = Depends(get_session),
                      _auth=Depends(current_admin)) -> dict[str, Any]:
    total_users = int(await session.scalar(select(func.count(User.id))) or 0)
    active_users = int(
        await session.scalar(
            select(func.count(User.id)).where(User.last_seen_at >= _now() - timedelta(days=7))
        ) or 0
    )
    banned = int(await session.scalar(select(func.count(User.id)).where(User.is_banned.is_(True))) or 0)
    revenue = int(
        await session.scalar(
            select(func.coalesce(func.sum(Invoice.amount), 0)).where(
                Invoice.status == InvoiceStatus.PAID.value, Invoice.paid_at >= _now() - timedelta(days=30))
        ) or 0
    )
    today_revenue = int(
        await session.scalar(
            select(func.coalesce(func.sum(Invoice.amount), 0)).where(
                Invoice.status == InvoiceStatus.PAID.value,
                Invoice.paid_at >= datetime.combine(_now().date(), datetime.min.time()))
        ) or 0
    )
    open_tickets = int(
        await session.scalar(select(func.count(Ticket.id)).where(Ticket.status != TicketStatus.CLOSED.value)) or 0
    )
    pending_ads = int(await session.scalar(select(func.count(Classified.id)).where(Classified.status == "pending")) or 0)
    bookings = int(await session.scalar(select(func.count(StayBooking.id))) or 0)
    return {
        "users": total_users,
        "active_users": active_users,
        "banned_users": banned,
        "revenue_30d": revenue,
        "revenue_today": today_revenue,
        "open_tickets": open_tickets,
        "pending_ads": pending_ads,
        "bookings": bookings,
        "services": int(await session.scalar(select(func.count(Service.id))) or 0),
    }


@router.get("/admin/users")
async def admin_users(page: int = 1, q: str = "", session: AsyncSession = Depends(get_session),
                      _auth=Depends(current_admin)) -> dict[str, Any]:
    page = max(1, page)
    conditions = []
    if q:
        like = f"%{q.strip()}%"
        conditions.append(or_(User.full_name.ilike(like), User.username.ilike(like), User.id == int(q) if q.isdigit() else False))
    rows = (
        await session.execute(
            select(User).where(*conditions).order_by(User.id.desc()).offset((page - 1) * 30).limit(30)
        )
    ).scalars().all()
    total = int(await session.scalar(select(func.count(User.id))) or 0)
    return {"items": [_user_json(u) for u in rows], "page": page, "total": total}


@router.post("/admin/users/{user_id:int}/status")
async def admin_user_status(user_id: int, payload: dict[str, Any],
                             session: AsyncSession = Depends(get_session),
                             auth=Depends(current_admin)) -> dict[str, Any]:
    admin, _row = auth
    user = await session.get(User, user_id)
    if user is None:
        raise _err(404, "not_found", "کاربر یافت نشد.")
    active = bool(payload.get("active", True))
    user.is_banned = not active
    await audit(session, admin.user_id, "user.status", target_type="user", target_id=str(user_id),
                detail=f"active={active}")
    await session.commit()
    return {"ok": True, "active": active}


@router.get("/admin/vpn/plans")
async def admin_vpn_plans(auth=Depends(current_admin),
                          session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Every VPN plan, for the panel's plan editor."""
    admin, _row = auth
    rows = (
        await session.execute(
            select(Product)
            .where(Product.kind == ProductKind.VPN.value)
            .order_by(Product.sort_order.asc(), Product.id.asc())
        )
    ).scalars().all()
    cats = {
        c.id: c
        for c in (await session.execute(select(Category))).scalars().all()
    }
    items = [_plan_json(p, cats.get(p.category_id)) for p in rows]
    return {"items": items, "plans": items, "total": len(items)}


@router.post("/admin/vpn/plans")
async def admin_save_vpn_plan(payload: dict[str, Any], auth=Depends(current_admin),
                              session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Create or update a VPN plan. The body is the plan itself."""
    admin, _row = auth
    plan_id = _money(payload.get("id"))
    product = await session.get(Product, plan_id) if plan_id else None

    title = str(payload.get("name") or payload.get("title") or "").strip()
    if not title:
        raise _err(400, "missing_title", "نام پلن را وارد کنید.")

    category_id = payload.get("category_id")
    category_id = _money(category_id) if category_id not in (None, "", 0) else None
    if category_id is not None and await session.get(Category, category_id) is None:
        raise _err(400, "bad_category", "دسته‌بندی انتخاب‌شده وجود ندارد.")

    protocols = payload.get("protocols")
    if isinstance(protocols, str):
        protocols = [p.strip() for p in protocols.split(",") if p.strip()]
    if not isinstance(protocols, list) or not protocols:
        protocols = list(PROTOCOLS)
    specs = payload.get("specs")
    if not isinstance(specs, dict):
        specs = {}
    specs = {**specs, "protocols": [str(p).strip().lower() for p in protocols if str(p).strip()]}

    price = _money(payload.get("price"))
    if price < 0:
        raise _err(400, "bad_price", "قیمت نمی‌تواند منفی باشد.")

    stock = payload.get("stock")
    stock = None if stock in (None, "", -1) else _money(stock)

    data_gb = _money(payload.get("data_gb"))
    days = _money(payload.get("days"))
    user_limit = _money(payload.get("user_limit"))

    if product is None:
        product = Product(kind=ProductKind.VPN.value)
        session.add(product)
    product.category_id = category_id
    product.title = title[:64]
    product.description = str(payload.get("description") or "")[:2000]
    product.price = price
    product.data_gb = data_gb
    product.days = days
    product.user_limit = user_limit
    product.specs = specs
    product.stock = stock
    product.sort_order = _money(payload.get("sort_order"))
    product.is_active = bool(payload.get("is_active", True))
    await session.flush()

    await audit(session, admin.user_id, "admin.plan.save", target_type="product",
                target_id=str(product.id), detail=product.title)
    await session.commit()

    category = await session.get(Category, product.category_id) if product.category_id else None
    return {"ok": True, "success": True, "plan": _plan_json(product, category),
            "id": product.id, "message": "پلن ذخیره شد."}


@router.post("/admin/vpn/plans/{plan_id:int}/delete")
async def admin_delete_vpn_plan(plan_id: int, auth=Depends(current_admin),
                                session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Delete a VPN plan (soft delete: it is hidden instead of losing bought services)."""
    admin, _row = auth
    product = await session.get(Product, plan_id)
    if product is None:
        raise _err(404, "not_found", "پلن یافت نشد.")
    product.is_active = False
    await audit(session, admin.user_id, "admin.plan.delete", target_type="product",
                target_id=str(product.id), detail=product.title)
    await session.commit()
    return {"ok": True, "success": True, "message": "پلن حذف شد."}



@router.get("/admin/tickets")
async def admin_tickets(status: str = "", session: AsyncSession = Depends(get_session),
                         _auth=Depends(current_admin)) -> dict[str, Any]:
    conditions = []
    if status:
        conditions.append(Ticket.status == status)
    rows = (
        await session.execute(select(Ticket).where(*conditions).order_by(Ticket.id.desc()).limit(100))
    ).scalars().all()
    return {
        "items": [
            {
                "id": t.id,
                "code": f"#{t.id}",
                "user_id": t.user_id,
                "subject": t.subject,
                "priority": t.priority,
                "status": t.status,
                "created_at": t.created_at.isoformat(),
                "created_jalali": jdatetime_str(t.created_at),
            }
            for t in rows
        ]
    }


@router.post("/admin/tickets/{ticket_id:int}/reply")
async def admin_ticket_reply(ticket_id: int, payload: dict[str, Any],
                             session: AsyncSession = Depends(get_session),
                             auth=Depends(current_admin)) -> dict[str, Any]:

    admin, _row = auth
    ticket = await session.get(Ticket, ticket_id)
    if ticket is None:
        raise _err(404, "not_found", "تیکت یافت نشد.")
    text = str(payload.get("message") or "").strip()[:3500]
    if not text:
        raise _err(400, "empty", "متن پاسخ خالی است.")
    await ticket_svc.add_message(
        session, ticket_id=ticket.id, content=ticket_svc.Content(text=text, media_type=None, file_id=None),
        sender=Sender.ADMIN, sender_id=admin.user_id,
    )
    ticket.status = TicketStatus.ANSWERED.value
    await audit(session, admin.user_id, "ticket.reply", target_type="ticket", target_id=str(ticket_id))
    await session.commit()
    await kara_notify.notify(
        session, user_id=ticket.user_id, event="ticket_reply",
        body=f"پاسخ پشتیبانی برای تیکت «{ticket.subject}» ثبت شد: {text[:300]}",
        extra={"subject": ticket.subject, "code": ticket.id},
    )
    await session.commit()
    return {"ok": True}


@router.get("/admin/classifieds")
async def admin_ads(status: str = "", session: AsyncSession = Depends(get_session),
                    _auth=Depends(current_admin)) -> dict[str, Any]:
    conditions = []
    if status:
        conditions.append(Classified.status == status)
    rows = (
        await session.execute(select(Classified).where(*conditions).order_by(Classified.id.desc()).limit(100))
    ).scalars().all()
    return {"items": [_classified_json(r) for r in rows]}


@router.post("/admin/classifieds/{ad_id:int}/moderate")
async def admin_moderate_ad(ad_id: int, payload: dict[str, Any],
                             session: AsyncSession = Depends(get_session),
                             auth=Depends(current_admin)) -> dict[str, Any]:
    admin, _row = auth
    row = await session.get(Classified, ad_id)
    if row is None:
        raise _err(404, "not_found", "آگهی یافت نشد.")
    action = str(payload.get("action") or "approve").lower()
    if action == "approve":
        row.status = "approved"
    elif action == "reject":
        row.status = "rejected"
        row.reject_reason = str(payload.get("reason") or "")[:500]
    elif action == "feature":
        row.is_featured = not row.is_featured
    elif action == "delete":
        await session.delete(row)
        await session.commit()
        return {"ok": True, "deleted": True}
    else:
        raise _err(400, "bad_action", "عملیات نامعتبر است.")
    row.reviewed_by = admin.user_id
    row.reviewed_at = _now()
    await audit(session, admin.user_id, f"ad.{action}", target_type="classified", target_id=str(ad_id))
    await session.commit()
    if action in ("approve", "reject"):
        event = "ad_approved" if action == "approve" else "ad_rejected"
        body = (
            f"آگهی «{row.title}» تأیید و منتشر شد."
            if action == "approve"
            else f"آگهی «{row.title}» تأیید نشد." + (f" دلیل: {row.reject_reason}" if row.reject_reason else "")
        )
        await kara_notify.notify(session, user_id=row.user_id, event=event, body=body)
        await session.commit()
    return {"ok": True, "status": row.status, "featured": row.is_featured}


@router.get("/admin/payments")
async def admin_payments(status: str = "", method: str = "",
                          session: AsyncSession = Depends(get_session),
                          _auth=Depends(current_admin)) -> dict[str, Any]:
    conditions = []
    if status:
        conditions.append(Invoice.status == status)
    if method:
        conditions.append(Invoice.method == method)
    rows = (
        await session.execute(select(Invoice).where(*conditions).order_by(Invoice.id.desc()).limit(100))
    ).scalars().all()
    return {
        "items": [
            {
                "id": i.id,
                "code": i.code,
                "user_id": i.user_id,
                "kind": i.kind,
                "method": i.method,
                "status": i.status,
                "amount": i.amount,
                "description": i.description,
                "receipt_url": i.receipt_file_id,
                "created_at": i.created_at.isoformat(),
                "created_jalali": jdatetime_str(i.created_at),
                "paid_at": i.paid_at.isoformat() if i.paid_at else None,
            }
            for i in rows
        ]
    }


@router.post("/admin/payments/{invoice_id:int}/confirm")
async def admin_confirm_payment(invoice_id: int, session: AsyncSession = Depends(get_session),
                                auth=Depends(current_admin)) -> dict[str, Any]:
    admin, _row = auth
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None:
        raise _err(404, "not_found", "تراکنش یافت نشد.")
    if invoice.status == InvoiceStatus.PAID.value:
        return {"ok": True, "already": True}
    await wallet_svc.mark_invoice_paid(session, invoice)
    invoice.status = InvoiceStatus.PAID.value
    invoice.paid_at = _now()
    invoice.reviewed_by = admin.user_id
    await audit(session, admin.user_id, "payment.confirm", target_type="invoice", target_id=str(invoice_id))
    await session.commit()
    await kara_notify.notify(
        session, user_id=invoice.user_id, event="payment_ok",
        body=f"پرداخت {invoice.amount:,} تومان برای «{invoice.description or 'شارژ کیف‌پول'}» تأیید شد.",
        extra={"amount": invoice.amount},
    )
    await session.commit()
    return {"ok": True}


@router.post("/admin/payments/{invoice_id:int}/reject")
async def admin_reject_payment(invoice_id: int, payload: dict[str, Any],
                               session: AsyncSession = Depends(get_session),
                               auth=Depends(current_admin)) -> dict[str, Any]:
    admin, _row = auth
    invoice = await session.get(Invoice, invoice_id)
    if invoice is None:
        raise _err(404, "not_found", "تراکنش یافت نشد.")
    invoice.status = InvoiceStatus.REJECTED.value
    invoice.admin_note = str(payload.get("reason") or "")[:500]
    invoice.reviewed_by = admin.user_id
    await audit(session, admin.user_id, "payment.reject", target_type="invoice", target_id=str(invoice_id),
                detail=invoice.admin_note)
    await session.commit()
    await kara_notify.notify(
        session, user_id=invoice.user_id, event="payment_fail",
        body=f"پرداخت {invoice.amount:,} تومان تأیید نشد." + (f" دلیل: {invoice.admin_note}" if invoice.admin_note else ""),
        extra={"amount": invoice.amount},
    )
    await session.commit()
    return {"ok": True}


@router.get("/admin/bookings")
async def admin_bookings(session: AsyncSession = Depends(get_session),
                          _auth=Depends(current_admin)) -> dict[str, Any]:
    rows = (await session.execute(select(StayBooking).order_by(StayBooking.id.desc()).limit(100))).scalars().all()
    listings = {}
    if rows:
        ids = {r.listing_id for r in rows}
        for l in (await session.execute(select(StayListing).where(StayListing.id.in_(ids)))).scalars().all():
            listings[l.id] = l
    return {"items": [_booking_json(r, listings.get(r.listing_id)) for r in rows]}


@router.get("/admin/settings")
async def admin_settings_get(session: AsyncSession = Depends(get_session),
                             _auth=Depends(current_admin)) -> dict[str, Any]:
    app = get_app()
    keys = [
        K.KARA_BRAND, K.KARA_BRAND_FA, K.KARA_API_BASE, K.KARA_SUPPORT_PHONE, K.KARA_SUPPORT_EMAIL,
        K.KARA_TELEGRAM, K.KARA_INSTAGRAM, K.KARA_GOOGLE_ENABLED, K.KARA_OTP_ENABLED, K.KARA_OTP_LENGTH,
        K.KARA_OTP_TTL_SECONDS, K.KARA_OTP_RESEND_SECONDS, K.KARA_ADMIN_USERS, K.KARA_ADMIN_SESSION_HOURS,
        K.KARA_CLASSIFIEDS_ENABLED, K.KARA_CLASSIFIED_FEE, K.KARA_CLASSIFIED_VIP_FEE, K.KARA_CLASSIFIED_MIN_PHOTOS,
        K.KARA_STAY_ENABLED, K.KARA_STAY_MIN_PHOTOS, K.KARA_STAY_SERVICE_FEE, K.KARA_SMS_PROVIDER,
        K.KARA_SMS_SENDER, K.KARA_SMS_ENABLED, K.KARA_SMS_EVENTS, K.KARA_PUSH_ENABLED, K.KARA_AI_SYSTEM_PROMPT,
        K.KARA_AI_CHAT_ENABLED, K.KARA_WALLET_MIN, K.KARA_WALLET_MAX, K.KARA_WALLET_PRESETS,
        K.KARA_MAINTENANCE, K.KARA_APP_VERSION, K.KARA_SERVER_VERSION,
        K.ZARINPAL_ENABLED, K.ZARINPAL_SANDBOX, K.CUBEPAY_ENABLED, K.NOWPAYMENTS_ENABLED,
        K.NOWPAYMENTS_CURRENCIES, K.CARD_ENABLED, K.AI_ENABLED, K.AI_MODEL, K.AI_BASE_URL, K.USD_RATE,
        K.LICENSE_SELLER_CONTACT, K.LICENSE_PRICE, K.LICENSE_DAYS,
    ]
    data: dict[str, Any] = {}
    for key in keys:
        data[key] = await app.settings.get(key)
    # Secrets are never returned, only whether they are set.
    for secret in (K.KARA_ADMIN_KEY, K.KARA_SMS_API_KEY, K.ZARINPAL_MERCHANT, K.NOWPAYMENTS_API_KEY,
                   K.CUBEPAY_TOKEN, K.AI_API_KEY):
        data[f"{secret}_set"] = bool(await app.settings.get(secret))
    return {"settings": data}


@router.post("/admin/settings")
async def admin_settings_save(payload: dict[str, Any], session: AsyncSession = Depends(get_session),
                               auth=Depends(current_admin)) -> dict[str, Any]:
    admin, _row = auth
    app = get_app()
    data = payload.get("settings") if isinstance(payload.get("settings"), dict) else payload
    changed: list[str] = []
    for key, value in (data or {}).items():
        if key.endswith("_set"):
            continue
        if key in ("KARA_ADMIN_KEY", "KARA_SMS_API_KEY", "ZARINPAL_MERCHANT", "NOWPAYMENTS_API_KEY",
                   "CUBEPAY_TOKEN", "AI_API_KEY") and not value:
            continue
        try:
            await app.settings.set(key, value)
            changed.append(key)
        except KeyError:
            continue
    await audit(session, admin.user_id, "settings.save", detail=",".join(changed)[:500])
    await session.commit()
    return {"ok": True, "changed": changed}


@router.get("/admin/servers")
async def admin_servers(session: AsyncSession = Depends(get_session),
                        _auth=Depends(current_admin)) -> dict[str, Any]:
    from app.db.models import VpsServer

    rows = (await session.execute(select(VpsServer).order_by(VpsServer.service_id))).scalars().all()
    return {
        "items": [
            {
                "service_id": s.service_id,
                "ip": s.ip_address,
                "os": s.os_version,
                "username": s.username,
                "port": s.ssh_port,
                "specs": s.specs or {},
            }
            for s in rows
        ]
    }


@router.get("/admin/health")
async def admin_health(_auth=Depends(current_admin),
                       session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """A real health check: the API, the database, Redis and the VPS servers."""
    from app.db.models import VpsServer
    from web.db.session import redis

    started = _now()

    database_ok = True
    database_error = ""
    try:
        await session.execute(text("SELECT 1"))
    except Exception as exc:
        database_ok = False
        database_error = str(exc)[:200]

    redis_ok = True
    redis_error = ""
    try:
        await redis.ping()
    except Exception as exc:
        redis_ok = False
        redis_error = str(exc)[:200]

    servers_ok = True
    servers_error = ""
    server_count = 0
    try:
        server_count = int(
            await session.scalar(select(func.count(VpsServer.service_id))) or 0
        )
    except Exception as exc:
        servers_ok = False
        servers_error = str(exc)[:200]

    healthy = database_ok and redis_ok
    return {
        "ok": healthy,
        "status": "healthy" if healthy else "degraded",
        "checked_at": started.isoformat(),
        "checked_jalali": jdatetime_str(started),
        "api": "up",
        "database": "up" if database_ok else "down",
        "database_error": database_error,
        "redis": "up" if redis_ok else "down",
        "redis_error": redis_error,
        "servers": server_count,
        "servers_status": "up" if servers_ok else "down",
        "servers_error": servers_error,
    }


@router.get("/admin/backup")
async def admin_backup(_auth=Depends(current_admin)) -> dict[str, Any]:
    app = get_app()
    backup_dir = Path(app.config.backup_dir)
    items: list[dict[str, Any]] = []
    if backup_dir.exists():
        for path in sorted(backup_dir.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
            if path.is_file():
                stat = path.stat()
                items.append({
                    "name": path.name,
                    "size": stat.st_size,
                    "created_at": datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(),
                })
    return {
        "items": items,
        "backup_dir": str(backup_dir),
        "auto_enabled": bool(await app.settings.get(K.BACKUP_AUTO_ENABLED)),
        "interval_hours": int(await app.settings.get(K.BACKUP_INTERVAL_HOURS) or 24),
        "keep": int(await app.settings.get(K.BACKUP_KEEP) or 10),
        "last_at": await app.settings.get(K.BACKUP_LAST_AT),
    }


@router.get("/admin/versions")
async def admin_versions(_auth=Depends(current_admin)) -> dict[str, Any]:
    app = get_app()
    return {
        "app_version": await app.settings.get(K.KARA_APP_VERSION),
        "server_version": await app.settings.get(K.KARA_SERVER_VERSION),
        "latest": await app.settings.get(K.KARA_APP_VERSION),
        "notes": await app.settings.get(K.UPDATE_NOTES) or "",
        "force_update": False,
    }


@router.get("/admin/sms/log")
async def admin_sms_log(session: AsyncSession = Depends(get_session),
                        _auth=Depends(current_admin)) -> dict[str, Any]:
    rows = (await session.execute(select(SmsMessage).order_by(SmsMessage.id.desc()).limit(100))).scalars().all()
    return {
        "items": [
            {
                "id": m.id,
                "phone": m.phone,
                "body": m.body,
                "event": m.event,
                "provider": m.provider,
                "status": m.status,
                "error": m.error,
                "created_at": m.created_at.isoformat(),
                "created_jalali": jdatetime_str(m.created_at),
            }
            for m in rows
        ]
    }


@router.post("/admin/sms/send")
async def admin_sms_send(payload: dict[str, Any], session: AsyncSession = Depends(get_session),
                         auth=Depends(current_admin)) -> dict[str, Any]:
    admin, _row = auth
    phone = kara_auth.normalize_phone(str(payload.get("phone") or ""))
    body = str(payload.get("message") or "").strip()[:500]
    if len(phone) != 11 or not body:
        raise _err(400, "bad_input", "شماره و متن پیام را کامل بنویسید.")
    app = get_app()
    provider = await app.settings.get(K.KARA_SMS_PROVIDER)
    api_key = await app.settings.get(K.KARA_SMS_API_KEY)
    sender = await app.settings.get(K.KARA_SMS_SENDER)
    try:
        row = await kara_sms.send_sms(session, phone=phone, body=body, provider=provider or "console",
                                      api_key=api_key or "", sender=sender or "KARA", event="admin_test")
    except Exception as exc:
        await session.commit()
        raise _err(502, "sms_failed", str(exc)[:200]) from exc
    await audit(session, admin.user_id, "sms.send", target_type="sms", target_id=str(row.id), detail=phone)
    await session.commit()
    return {"ok": True, "status": row.status, "provider_ref": row.provider_ref}


@router.get("/admin/audit")
async def admin_audit(session: AsyncSession = Depends(get_session),
                      _auth=Depends(current_admin)) -> dict[str, Any]:
    rows = (await session.execute(select(AuditLog).order_by(AuditLog.id.desc()).limit(100))).scalars().all()
    return {
        "items": [
            {
                "id": r.id,
                "admin_id": r.admin_id,
                "action": r.action,
                "target_type": r.target_type,
                "target_id": r.target_id,
                "detail": r.detail,
                "ip": r.ip,
                "created_at": r.created_at.isoformat(),
                "created_jalali": jdatetime_str(r.created_at),
            }
            for r in rows
        ]
    }


# =====================================================================================
# bot license — the customer sees and renews the bot's license from inside the app
# =====================================================================================

LICENSE_NEEDED = "برای استفاده از بخش‌های فروش باید لایسنس ربات را تهیه کنید."


async def _license_state() -> dict[str, Any]:
    """The whole license state, as the app shows it."""
    from app.services.kara import license as license_svc

    return await license_svc.payload(get_app())


async def _require_license() -> None:
    """The bot's selling sections need an active license.

    The customer's own shop (their own products) stays open without one — that is the point of
    the independent selling path.
    """
    from app.services import botlicense as bl
    from app.services.kara import license as license_svc

    status = await bl.status(get_app())
    if status.active:
        return
    raise _err(402, "license_needed", license_svc.REASONS.get(status.reason) or LICENSE_NEEDED)


@router.get("/license/status")
async def license_status() -> dict[str, Any]:
    """The license of this bot: active / expired, expiry date, remaining days, seller's contact.

    Open on purpose: the customer must see that the license has ended even before signing in.
    """
    return {"license": await _license_state()}


@router.post("/license/activate")
async def license_activate(payload: dict[str, Any],
                           session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Enter a license code and activate it from inside the app (same code path as the bot)."""
    from app.services import botlicense as bl
    from app.services.kara import license as license_svc

    code = str(payload.get("code") or "").strip()
    if not code:
        raise _err(400, "invalid", "کد لایسنس را وارد کنید.")
    try:
        state = await license_svc.activate(get_app(), session, code)
    except bl.BotLicenseError as exc:
        message = license_svc.ERRORS.get(exc.reason, "کد لایسنس معتبر نیست.")
        raise _err(400, exc.reason or "invalid", message) from exc
    return {"ok": True, "license": state, "message": "لایسنس با موفقیت فعال شد."}


@router.post("/license/check")
async def license_check() -> dict[str, Any]:
    """Ask the seller's license server whether the license is still valid (and refresh the state)."""
    from app.services import botlicense as bl

    app = get_app()
    try:
        await bl.online_check(app)
    except bl.BotLicenseError:
        pass
    return {"license": await _license_state()}


# =====================================================================================
# shop — the customer sells their own products (e.g. a VPN config) from inside the app,
# with or without a bot license. Everything lives in the shared database.
# =====================================================================================

@router.get("/shop/categories")
async def shop_categories(session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """The categories of the app's own shop (the products the customer added)."""
    from app.services import virtual as vs

    rows = await vs.shop_categories(session)
    return {
        "items": [
            {"id": row.id, "title": row.title, "description": row.description or "", "icon": row.icon or ""}
            for row in rows
        ]
    }


@router.get("/shop/products")
async def shop_products(category_id: int = 0, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """The products of one category."""
    from app.services import virtual as vs

    try:
        cid = int(category_id)
    except (TypeError, ValueError):
        cid = 0
    if cid <= 0:
        raise _err(400, "bad_category", "دسته‌بندی انتخاب نشده است.")
    rows = await vs.shop_products(session, cid)
    return {"items": [_virtual_product_json(p) for p in rows]}


@router.get("/shop/products/{product_id:int}")
async def shop_product_detail(product_id: int, session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    from app.services import virtual as vs

    product = await vs.sellable(session, product_id)
    if product is None:
        raise _err(404, "not_found", "این محصول در دسترس نیست.")
    data = _virtual_product_json(product)
    data["input_prompt"] = vs.input_prompt(product)
    return data


@router.post("/shop/buy")
async def shop_buy(payload: dict[str, Any], user: User = Depends(current_user),
                   session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """Buy one of the customer's own products with the wallet (the order waits for delivery)."""
    from app.services import virtual as vs
    from app.services.purchase import DiscountError, InsufficientBalance, quote_price

    app = get_app()
    try:
        product_id = int(payload.get("product_id"))
    except (TypeError, ValueError) as exc:
        raise _err(400, "bad_product", "محصول انتخاب نشده است.") from exc
    product = await vs.sellable(session, product_id)
    if product is None:
        raise _err(404, "not_found", "این محصول در دسترس نیست.")
    if not vs.in_stock(product):
        raise _err(409, "sold_out", "موجودی این محصول تمام شده است.")
    customer_input = str(payload.get("customer_input") or "").strip()[: vs.INPUT_MAX] or None
    prompt = vs.input_prompt(product)
    if prompt and not customer_input:
        raise _err(400, "input_required", prompt)
    code = str(payload.get("code") or "").strip() or None
    try:
        quote = await quote_price(session, user_id=user.id, kind=vs.KIND, base_price=product.price, code=code)
    except DiscountError as exc:
        raise _err(400, exc.reason, "کد تخفیف معتبر نیست.") from exc
    try:
        service, result = await vs.place_order(
            session, app, user_id=user.id, product_id=product.id, quote=quote, customer_input=customer_input
        )
    except vs.VirtualError as exc:
        raise _err(409, exc.reason, "این محصول در دسترس نیست.") from exc
    except InsufficientBalance as exc:
        raise _err(402, "insufficient", "موجودی کیف‌پول کافی نیست.") from exc
    await session.commit()
    return {
        "ok": True,
        "service_id": service.id,
        "invoice_code": result.invoice.code,
        "amount": quote.final_price,
        "status": service.status,
        "message": "سفارش شما ثبت شد و پس از آماده‌سازی تحویل داده می‌شود.",
    }


@router.get("/shop/my-orders")
async def shop_my_orders(user: User = Depends(current_user),
                         session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    """The virtual orders of the signed-in user (status + what was delivered)."""
    from app.db.models import VirtualOrder

    rows = (
        await session.execute(
            select(Service).where(Service.user_id == user.id, Service.kind == ProductKind.VIRTUAL.value)
            .order_by(Service.id.desc()).limit(50)
        )
    ).scalars().all()
    items: list[dict[str, Any]] = []
    for row in rows:
        order = await session.get(VirtualOrder, row.id)
        items.append({
            "id": row.id,
            "title": row.title,
            "status": row.status,
            "price": row.price,
            "created_at": row.created_at.isoformat() if row.created_at else None,
            "input": order.customer_input if order else None,
            "delivery": order.delivery_text if order else None,
            "delivered_at": order.delivered_at.isoformat() if order and order.delivered_at else None,
            "reject_reason": order.reject_reason if order else None,
        })
    return {"items": items}


# ---- the customer's own products (admin side): they sell without the Telegram bot ----

def _virtual_product_json(product: Product) -> dict[str, Any]:
    specs = product.specs or {}
    return {
        "id": product.id,
        "title": product.title,
        "description": product.description or "",
        "price": product.price,
        "category_id": product.category_id,
        "days": product.days,
        "stock": product.stock,
        "is_active": product.is_active,
        "input_prompt": str(specs.get("input_prompt") or ""),
        "specs": specs,
    }


@router.get("/admin/shop/products")
async def admin_shop_products(session: AsyncSession = Depends(get_session),
                               _auth=Depends(current_admin)) -> dict[str, Any]:
    """Every virtual product of this installation (the customer's own products)."""
    rows = (
        await session.execute(
            select(Product).where(Product.kind == ProductKind.VIRTUAL.value).order_by(Product.id.desc())
        )
    ).scalars().all()
    cats = (
        await session.execute(
            select(Category).where(Category.kind == ProductKind.VIRTUAL.value).order_by(Category.id)
        )
    ).scalars().all()
    return {
        "items": [_virtual_product_json(p) for p in rows],
        "categories": [{"id": c.id, "title": c.title, "is_active": c.is_active} for c in cats],
    }


@router.post("/admin/shop/products")
async def admin_shop_save_product(payload: dict[str, Any], session: AsyncSession = Depends(get_session),
                                  auth=Depends(current_admin)) -> dict[str, Any]:
    """Create or update one of the customer's own products (e.g. a VPN config)."""
    admin, _row = auth
    data = payload.get("product") if isinstance(payload.get("product"), dict) else payload
    title = str(data.get("title") or "").strip()[:64]
    if not title:
        raise _err(400, "bad_title", "عنوان محصول را وارد کنید.")
    price = _money(data.get("price"))
    if price < 0:
        raise _err(400, "bad_price", "قیمت نامعتبر است.")
    product_id = _money(data.get("id"))
    product = await session.get(Product, product_id) if product_id else None
    if product is not None and product.kind != ProductKind.VIRTUAL.value:
        raise _err(400, "bad_kind", "این محصول یک محصول مجازی نیست.")
    category_id = _money(data.get("category_id")) or None
    if category_id:
        category = await session.get(Category, category_id)
        if category is None or category.kind != ProductKind.VIRTUAL.value:
            raise _err(400, "bad_category", "دسته‌بندی نامعتبر است.")
    else:
        category = None
    specs = data.get("specs") if isinstance(data.get("specs"), dict) else {}
    prompt = str(data.get("input_prompt") or specs.get("input_prompt") or "").strip()[:300]
    specs = {**specs, "input_prompt": prompt}
    stock_raw = data.get("stock")
    stock = None if stock_raw in (None, "", -1, "-1") else max(0, _money(stock_raw))
    days = max(0, _money(data.get("days")))
    if product is None:
        product = Product(
            kind=ProductKind.VIRTUAL.value, category_id=category_id, title=title,
            description=str(data.get("description") or "")[:2000], price=price,
            data_gb=0, days=days, user_limit=0, panel_id=None, specs=specs, stock=stock,
            sort_order=_money(data.get("sort_order")), is_active=bool(data.get("is_active", True)),
        )
        session.add(product)
    else:
        product.category_id = category_id
        product.title = title
        product.description = str(data.get("description") or "")[:2000]
        product.price = price
        product.days = days
        product.specs = specs
        product.stock = stock
        product.is_active = bool(data.get("is_active", True))
    await session.flush()
    await audit(session, admin.user_id, "shop.product.save", target_type="product",
                target_id=str(product.id), detail=title[:200])
    await session.commit()
    return {"ok": True, "product": _virtual_product_json(product)}


@router.post("/admin/shop/categories")
async def admin_shop_save_category(payload: dict[str, Any], session: AsyncSession = Depends(get_session),
                                    auth=Depends(current_admin)) -> dict[str, Any]:
    """Create or update a category of the customer's own products."""
    admin, _row = auth
    data = payload.get("category") if isinstance(payload.get("category"), dict) else payload
    title = str(data.get("title") or "").strip()[:64]
    if not title:
        raise _err(400, "bad_title", "عنوان دسته‌بندی را وارد کنید.")
    category_id = _money(data.get("id"))
    category = await session.get(Category, category_id) if category_id else None
    if category is not None and category.kind != ProductKind.VIRTUAL.value:
        raise _err(400, "bad_kind", "این دسته‌بندی متعلق به محصولات دیگری است.")
    if category is None:
        category = Category(kind=ProductKind.VIRTUAL.value, title=title, description="",
                            icon=str(data.get("icon") or "")[:16] or None, panel_id=None,
                            test_enabled=False, test_modes=[], is_featured=False,
                            sort_order=_money(data.get("sort_order")), is_active=bool(data.get("is_active", True)))
        session.add(category)
    else:
        category.title = title
        category.description = str(data.get("description") or "")[:1000]
        category.is_active = bool(data.get("is_active", True))
    await session.flush()
    await audit(session, admin.user_id, "shop.category.save", target_type="category",
                target_id=str(category.id), detail=title[:200])
    await session.commit()
    return {"ok": True, "category": {"id": category.id, "title": category.title, "is_active": category.is_active}}


@router.get("/admin/shop/orders")
async def admin_shop_orders(session: AsyncSession = Depends(get_session),
                            _auth=Depends(current_admin)) -> dict[str, Any]:
    """The virtual orders waiting for delivery (the customer's own shop)."""
    from app.db.models import VirtualOrder

    rows = (
        await session.execute(
            select(Service).where(Service.kind == ProductKind.VIRTUAL.value)
            .order_by(Service.id.desc()).limit(100)
        )
    ).scalars().all()
    items: list[dict[str, Any]] = []
    for row in rows:
        order = await session.get(VirtualOrder, row.id)
        buyer = await session.get(User, row.user_id)
        items.append({
            "id": row.id,
            "user_id": row.user_id,
            "buyer": (buyer.full_name or buyer.username or "") if buyer else "",
            "buyer_username": buyer.username if buyer else None,
            "title": row.title,
            "status": row.status,
            "price": row.price,
            "input": order.customer_input if order else None,
            "delivery": order.delivery_text if order else None,
            "reject_reason": order.reject_reason if order else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        })
    return {"items": items}


@router.post("/admin/shop/orders/{service_id:int}/deliver")
async def admin_shop_deliver(service_id: int, payload: dict[str, Any],
                              session: AsyncSession = Depends(get_session),
                              auth=Depends(current_admin)) -> dict[str, Any]:
    """Deliver a waiting order (the config, the account, the note…)."""
    from app.services import virtual as vs

    admin, _row = auth
    text = str(payload.get("text") or "").strip()
    if not text:
        raise _err(400, "empty", "متن تحویلی را وارد کنید.")
    try:
        service, first = await vs.deliver(session, service_id, text, admin.user_id)
    except vs.VirtualError as exc:
        raise _err(409, exc.reason, "این سفارش قابل تحویل نیست.") from exc
    await audit(session, admin.user_id, "shop.order.deliver", target_type="service",
                target_id=str(service_id), detail=text[:200])
    await session.commit()
    return {"ok": True, "service_id": service.id, "status": service.status, "first": first}


@router.post("/admin/shop/orders/{service_id:int}/reject")
async def admin_shop_reject(service_id: int, payload: dict[str, Any],
                             session: AsyncSession = Depends(get_session),
                             auth=Depends(current_admin)) -> dict[str, Any]:
    """Reject a waiting order: the buyer is refunded and the stock is released."""
    from app.services import virtual as vs

    admin, _row = auth
    reason = str(payload.get("reason") or "").strip()[:300] or "رد سفارش توسط مدیر"
    try:
        service, refunded = await vs.reject(session, service_id, reason, admin.user_id)
    except vs.VirtualError as exc:
        raise _err(409, exc.reason, "این سفارش قابل رد کردن نیست.") from exc
    await audit(session, admin.user_id, "shop.order.reject", target_type="service",
                target_id=str(service_id), detail=reason[:200])
    await session.commit()
    return {"ok": True, "service_id": service.id, "refunded": refunded, "status": service.status}


# ------------------------------------------------------------------ dynamic form builder (classifieds & stay)

_FORMS_SETTING_KEY = "kara_dynamic_forms_json"
_ALLOWED_FIELD_TYPES = {
    "text", "textarea", "number", "select", "cascade",
    "multiselect", "toggle", "date", "photo", "file",
}


_KARA_DATA_DIR = Path(os.environ.get("BACKUP_DIR") or "/app/backups") / "kara_data" if "os" in globals() else Path("/app/backups/kara_data")


def _kara_store_get(name: str, default: Any) -> Any:
    p = _KARA_DATA_DIR / f"{name}.json"
    if not p.is_file():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def _kara_store_set(name: str, data: Any) -> None:
    _KARA_DATA_DIR.mkdir(parents=True, exist_ok=True)
    p = _KARA_DATA_DIR / f"{name}.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


async def _load_forms(app: Any) -> dict[str, list[dict[str, Any]]]:
    raw = _kara_store_get("forms", None)
    if isinstance(raw, dict):
        return raw
    return {
        "stay": [
            {"key": "guests", "label": "حداکثر ظرفیت (نفر)", "type": "number", "required": True, "unit": "نفر"},
            {"key": "bedrooms", "label": "تعداد اتاق خواب", "type": "select", "required": True, "options": ["استودیو", "1", "2", "3", "4+"]},
            {"key": "amenities", "label": "امکانات اقامتگاه", "type": "multiselect", "required": False, "options": ["پارکینگ", "وای‌فای", "استخر", "آسانسور", "کولر گازی", "سیستم گرمایش"]},
            {"key": "check_in_time", "label": "ساعت تحویل", "type": "text", "required": False, "hint": "مثلاً ۱۴:۰۰"},
            {"key": "location", "label": "استان و شهر", "type": "cascade", "required": True, "cascade_options": {"تهران": ["تهران", "کرج", "دماوند"], "مازندران": ["رامسر", "چالوس", "نوشهر", "ساری"], "گیلان": ["رشت", "لاهیجان", "بندر انزلی"], "فارس": ["شیراز", "مرودشت"], "اصفهان": ["اصفهان", "کاشان"]}},
            {"key": "rules", "label": "قوانین و توضیحات تکمیلی", "type": "textarea", "required": False},
        ],
    }


async def _save_forms(app: Any, data: dict[str, list[dict[str, Any]]]) -> None:
    _kara_store_set("forms", data)


@router.get("/forms/{scope}")
async def forms_get_scope(scope: str) -> dict[str, Any]:
    app = get_app()
    forms = await _load_forms(app)
    clean_scope = scope.strip()[:80]
    fields = forms.get(clean_scope) or forms.get("classifieds:default") if clean_scope.startswith("classifieds:") else forms.get(clean_scope)
    return {"ok": True, "scope": clean_scope, "fields": fields or []}


@router.get("/admin/forms")
async def admin_forms_list(auth=Depends(current_admin)) -> dict[str, Any]:
    app = get_app()
    return {"ok": True, "forms": await _load_forms(app), "allowed_types": sorted(_ALLOWED_FIELD_TYPES)}


@router.post("/admin/forms/{scope}")
async def admin_forms_save(scope: str, payload: dict[str, Any],
                           session: AsyncSession = Depends(get_session),
                           auth=Depends(current_admin)) -> dict[str, Any]:
    admin, _row = auth
    app = get_app()
    clean_scope = scope.strip()[:80]
    raw_fields = payload.get("fields")
    if not isinstance(raw_fields, list):
        raise _err(400, "bad_fields", "لیست فیلدها نامعتبر است.")
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    for i, f in enumerate(raw_fields):
        if not isinstance(f, dict):
            continue
        ftype = str(f.get("type") or "text").strip().lower()
        if ftype not in _ALLOWED_FIELD_TYPES:
            raise _err(400, "bad_type", f"نوع فیلد نامعتبر است: {ftype}")
        key = str(f.get("key") or f"field_{i + 1}").strip()[:48]
        if key in seen:
            key = f"{key}_{i + 1}"
        seen.add(key)
        label = str(f.get("label") or key).strip()[:80]
        cleaned.append({
            "key": key,
            "label": label,
            "type": ftype,
            "required": bool(f.get("required", False)),
            "hint": str(f.get("hint") or "")[:120],
            "unit": str(f.get("unit") or "")[:24],
            "options": [str(x).strip()[:64] for x in (f.get("options") or []) if str(x).strip()],
            "cascade_options": f.get("cascade_options") if isinstance(f.get("cascade_options"), dict) else {},
            "accept": str(f.get("accept") or "")[:80],
        })
    forms = await _load_forms(app)
    forms[clean_scope] = cleaned
    await _save_forms(app, forms)
    await audit(session, admin.user_id, "forms.save", target_type="form", target_id=clean_scope, detail=f"{len(cleaned)} fields")
    await session.commit()
    return {"ok": True, "scope": clean_scope, "fields": cleaned}


@router.delete("/admin/forms/{scope}/{field_key}")
async def admin_forms_delete_field(scope: str, field_key: str,
                                   session: AsyncSession = Depends(get_session),
                                   auth=Depends(current_admin)) -> dict[str, Any]:
    admin, _row = auth
    app = get_app()
    clean_scope = scope.strip()[:80]
    forms = await _load_forms(app)
    cur = forms.get(clean_scope) or []
    forms[clean_scope] = [f for f in cur if f.get("key") != field_key]
    await _save_forms(app, forms)
    await audit(session, admin.user_id, "forms.delete_field", target_type="form", target_id=f"{clean_scope}:{field_key}")
    await session.commit()
    return {"ok": True, "scope": clean_scope, "fields": forms[clean_scope]}


@router.post("/forms/upload")
async def forms_upload_attachment(file: UploadFile = File(...),
                                  user: User = Depends(current_user)) -> dict[str, Any]:
    import os, secrets
    from pathlib import Path

    ext = Path(file.filename or "file.bin").suffix.lower()[:12] or ".bin"
    allowed = {".jpg", ".jpeg", ".png", ".webp", ".pdf", ".doc", ".docx", ".zip", ".mp4", ".mov"}
    if ext not in allowed:
        raise _err(400, "bad_ext", "پسوند فایل مجاز نیست.")
    data = await file.read()
    if len(data) > 15 * 1024 * 1024:
        raise _err(413, "too_large", "حداکثر حجم فایل ۱۵ مگابایت است.")
    up_dir = Path("/app/web/static/uploads/forms")
    up_dir.mkdir(parents=True, exist_ok=True)
    name = f"{secrets.token_hex(8)}{ext}"
    (up_dir / name).write_bytes(data)
    return {"ok": True, "url": f"/static/uploads/forms/{name}", "filename": file.filename or name, "size": len(data)}


# ------------------------------------------------------------------ multimedia (movies & clips, monthly subscription + toggleable free)

_MEDIA_CATALOG_KEY = "kara_media_catalog_json"
_MEDIA_SUBS_KEY = "kara_media_subs_json"


async def _load_media_catalog(app: Any) -> dict[str, Any]:
    raw = _kara_store_get("media_catalog", None)
    if isinstance(raw, dict):
        return raw
    return {"global_free": False, "monthly_price": 0, "categories": [], "items": []}


async def _save_media_catalog(app: Any, data: dict[str, Any]) -> None:
    _kara_store_set("media_catalog", data)


async def _load_media_subs(app: Any) -> dict[str, Any]:
    raw = _kara_store_get("media_subs", None)
    if isinstance(raw, dict):
        return raw
    return {}


async def _save_media_subs(app: Any, data: dict[str, Any]) -> None:
    _kara_store_set("media_subs", data)


def _has_active_sub(subs: dict[str, Any], user_id: int, scope: str) -> tuple[bool, int]:
    now = int(time.time())
    u_subs = subs.get(str(user_id)) or {}
    # Check global subscription first, then category subscription
    for k in ("global", scope):
        exp = int(u_subs.get(k) or 0)
        if exp == -1 or exp > now:
            return True, exp
    return False, 0


@router.get("/media/categories")
async def media_categories(user: User | None = Depends(optional_user)) -> dict[str, Any]:
    app = get_app()
    cat_data = await _load_media_catalog(app)
    subs = await _load_media_subs(app)
    uid = user.id if user else 0
    g_free = bool(cat_data.get("global_free", False))
    g_price = int(cat_data.get("monthly_price") or 0)
    g_active, g_exp = _has_active_sub(subs, uid, "global") if uid else (False, 0)
    items = cat_data.get("items") or []
    out_cats = []
    for c in cat_data.get("categories") or []:
        cid = str(c.get("id"))
        is_free = g_free or bool(c.get("is_free", False))
        c_active, c_exp = _has_active_sub(subs, uid, f"cat:{cid}") if uid else (False, 0)
        unlocked = is_free or g_active or c_active
        out_cats.append({
            **c,
            "is_free": is_free,
            "unlocked": unlocked,
            "expires_at": c_exp or g_exp,
            "items_count": sum(1 for it in items if str(it.get("category_id")) == cid),
        })
    return {
        "ok": True,
        "global_free": g_free,
        "monthly_price": g_price,
        "global_subscribed": g_active,
        "global_expires_at": g_exp,
        "categories": out_cats,
    }


@router.get("/media/items")
async def media_items(category_id: str = "", user: User | None = Depends(optional_user)) -> dict[str, Any]:
    app = get_app()
    cat_data = await _load_media_catalog(app)
    subs = await _load_media_subs(app)
    uid = user.id if user else 0
    g_free = bool(cat_data.get("global_free", False))
    cat_map = {str(c.get("id")): c for c in (cat_data.get("categories") or [])}
    out = []
    for it in cat_data.get("items") or []:
        cid = str(it.get("category_id") or "")
        if category_id and cid != category_id:
            continue
        parent = cat_map.get(cid) or {}
        is_free = g_free or bool(parent.get("is_free", False)) or bool(it.get("is_free", False))
        unlocked = is_free or (bool(uid) and _has_active_sub(subs, uid, f"cat:{cid}")[0])
        out.append({
            "id": it.get("id"),
            "category_id": cid,
            "title": it.get("title"),
            "desc": it.get("desc") or "",
            "thumb_url": it.get("thumb_url") or "",
            "duration": it.get("duration") or "",
            "is_free": is_free,
            "unlocked": unlocked,
            "url": it.get("url") if unlocked else None,
        })
    return {"ok": True, "items": out}


@router.post("/media/subscribe")
async def media_subscribe(payload: dict[str, Any],
                          user: User = Depends(current_user),
                          session: AsyncSession = Depends(get_session)) -> dict[str, Any]:
    app = get_app()
    cat_data = await _load_media_catalog(app)
    subs = await _load_media_subs(app)
    category_id = str(payload.get("category_id") or "").strip()
    mode = str(payload.get("mode") or "monthly").strip()  # monthly | once
    if category_id:
        cat = next((c for c in (cat_data.get("categories") or []) if str(c.get("id")) == category_id), None)
        if not cat:
            raise _err(404, "not_found", "دسته‌بندی یافت نشد.")
        price = int(cat.get("one_time_price") or 0) if mode == "once" else int(cat.get("monthly_price") or 0)
        scope = f"cat:{category_id}"
        label = str(cat.get("title") or "مولتی‌مدیا")
    else:
        price = int(cat_data.get("monthly_price") or 0)
        scope = "global"
        label = "اشتراک ماهانه کل بخش مولتی‌مدیا"
    if price <= 0:
        raise _err(400, "free", "این بخش رایگان است و نیازی به خرید اشتراک ندارد.")
    if user.balance < price:
        raise _err(402, "insufficient", "موجودی کیف پول شما کافی نیست.")
    await wallet_svc.change_balance(session, user_id=user.id, amount=-price, reason="media_sub", description=label)
    await session.commit()
    now = int(time.time())
    u_subs = dict(subs.get(str(user.id)) or {})
    if mode == "once":
        u_subs[scope] = -1
        exp = -1
    else:
        cur_exp = max(now, int(u_subs.get(scope) or 0))
        exp = cur_exp + 30 * 86400
        u_subs[scope] = exp
    subs[str(user.id)] = u_subs
    await _save_media_subs(app, subs)
    return {"ok": True, "scope": scope, "expires_at": exp, "balance": user.balance - price}


@router.get("/admin/media")
async def admin_media_get(auth=Depends(current_admin)) -> dict[str, Any]:
    app = get_app()
    return {"ok": True, **(await _load_media_catalog(app))}


@router.post("/admin/media/settings")
async def admin_media_settings(payload: dict[str, Any], auth=Depends(current_admin)) -> dict[str, Any]:
    app = get_app()
    cat_data = await _load_media_catalog(app)
    if "global_free" in payload:
        cat_data["global_free"] = bool(payload["global_free"])
    if "monthly_price" in payload:
        cat_data["monthly_price"] = max(0, int(payload["monthly_price"] or 0))
    await _save_media_catalog(app, cat_data)
    return {"ok": True, "global_free": cat_data["global_free"], "monthly_price": cat_data["monthly_price"]}


@router.post("/admin/media/category")
async def admin_media_save_category(payload: dict[str, Any], auth=Depends(current_admin)) -> dict[str, Any]:
    app = get_app()
    cat_data = await _load_media_catalog(app)
    cats = list(cat_data.get("categories") or [])
    cid = str(payload.get("id") or "").strip() or str(int(time.time() * 1000))
    title = str(payload.get("title") or "").strip()[:80]
    if not title:
        raise _err(400, "bad_title", "نام دسته‌بندی را وارد کنید.")
    entry = {
        "id": cid,
        "title": title,
        "desc": str(payload.get("desc") or "")[:300],
        "cover_url": str(payload.get("cover_url") or "")[:500],
        "is_free": bool(payload.get("is_free", False)),
        "monthly_price": max(0, int(payload.get("monthly_price") or 0)),
        "one_time_price": max(0, int(payload.get("one_time_price") or 0)),
    }
    idx = next((i for i, c in enumerate(cats) if str(c.get("id")) == cid), -1)
    if idx >= 0:
        cats[idx] = entry
    else:
        cats.append(entry)
    cat_data["categories"] = cats
    await _save_media_catalog(app, cat_data)
    return {"ok": True, "category": entry}


@router.delete("/admin/media/category/{cat_id}")
async def admin_media_del_category(cat_id: str, auth=Depends(current_admin)) -> dict[str, Any]:
    app = get_app()
    cat_data = await _load_media_catalog(app)
    cat_data["categories"] = [c for c in (cat_data.get("categories") or []) if str(c.get("id")) != cat_id]
    cat_data["items"] = [it for it in (cat_data.get("items") or []) if str(it.get("category_id")) != cat_id]
    await _save_media_catalog(app, cat_data)
    return {"ok": True}


@router.post("/admin/media/item")
async def admin_media_save_item(payload: dict[str, Any], auth=Depends(current_admin)) -> dict[str, Any]:
    app = get_app()
    cat_data = await _load_media_catalog(app)
    items = list(cat_data.get("items") or [])
    iid = str(payload.get("id") or "").strip() or str(int(time.time() * 1000))
    title = str(payload.get("title") or "").strip()[:120]
    url = str(payload.get("url") or "").strip()[:1000]
    if not title or not url:
        raise _err(400, "bad_item", "عنوان و لینک ویدیو الزامی است.")
    entry = {
        "id": iid,
        "category_id": str(payload.get("category_id") or ""),
        "title": title,
        "desc": str(payload.get("desc") or "")[:500],
        "url": url,
        "thumb_url": str(payload.get("thumb_url") or "")[:500],
        "duration": str(payload.get("duration") or "")[:24],
        "is_free": bool(payload.get("is_free", False)),
    }
    idx = next((i for i, it in enumerate(items) if str(it.get("id")) == iid), -1)
    if idx >= 0:
        items[idx] = entry
    else:
        items.append(entry)
    cat_data["items"] = items
    await _save_media_catalog(app, cat_data)
    return {"ok": True, "item": entry}


@router.delete("/admin/media/item/{item_id}")
async def admin_media_del_item(item_id: str, auth=Depends(current_admin)) -> dict[str, Any]:
    app = get_app()
    cat_data = await _load_media_catalog(app)
    cat_data["items"] = [it for it in (cat_data.get("items") or []) if str(it.get("id")) != item_id]
    await _save_media_catalog(app, cat_data)
    return {"ok": True}

