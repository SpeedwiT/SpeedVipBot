"""Sign in / sign up: Google OAuth, Telegram login widget, email + password."""

from __future__ import annotations

import re

from authlib.integrations.starlette_client import OAuth
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from web.core.config import get_settings
from web.core.templating import page
from web.db.session import get_session
from web.services import auth as svc

router = APIRouter()
settings = get_settings()

# The registered Google client is rebuilt whenever the credentials change, so updating the client
# id/secret from the bot takes effect without restarting the website.
_google_state: dict = {"cid": "", "sec": "", "oauth": None}


def _google_oauth(client_id: str, client_secret: str):
    """Return an OAuth instance with Google registered for these creds (rebuilt when they change)."""
    if not (client_id and client_secret):
        return None
    if _google_state["oauth"] is not None and _google_state["cid"] == client_id and _google_state["sec"] == client_secret:
        return _google_state["oauth"]
    o = OAuth()
    o.register(
        name="google",
        client_id=client_id,
        client_secret=client_secret,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )
    _google_state.update(cid=client_id, sec=client_secret, oauth=o)
    return o

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _login_user(request: Request, user_id: int) -> None:
    request.session["uid"] = str(user_id)


def _redirect_after(request: Request) -> RedirectResponse:
    nxt = request.session.pop("next", None) or "/account"
    return RedirectResponse(nxt, status_code=303)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, next: str = "/account", error: str = ""):
    from web.services import socialcfg
    if next and next.startswith("/"):
        request.session["next"] = next
    tg_bot = await socialcfg.telegram_bot_username()
    site_url = settings.site_url or str(request.base_url).rstrip("/")
    return page(request, "auth/login.html", error=error,
                google_on=await socialcfg.google_enabled(),
                telegram_on=bool(settings.telegram_bot_token and tg_bot),
                telegram_bot=tg_bot, site_url=site_url)


@router.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)


# ------------------------------------------------------------------ forgot / reset password

@router.get("/forgot", response_class=HTMLResponse)
async def forgot_page(request: Request, sent: int = 0):
    return page(request, "auth/forgot.html", sent=bool(sent), smtp=settings.smtp_enabled)


@router.post("/forgot")
async def forgot_submit(request: Request, email: str = Form(...), session: AsyncSession = Depends(get_session)):
    from web.services import mail, reset
    made = await reset.create(session, email)
    if made is not None:
        token, identity = made
        base = settings.site_url or str(request.base_url).rstrip("/")
        link = f"{base}/reset?token={token}"
        brand = getattr(request.state, "brand", {}).get("site_brand", "SpeedShop")
        html = (f"<p>برای بازنشانی رمز عبور حساب خود در {brand} روی لینک زیر بزنید:</p>"
                f"<p><a href=\"{link}\">{link}</a></p><p>این لینک تا یک ساعت معتبر است.</p>")
        text = f"Reset your {brand} password: {link} (valid for one hour)"
        await mail.send(identity.email or email, f"{brand} — بازنشانی رمز عبور", html, text)
    # Always show the same neutral confirmation (do not reveal whether the email exists).
    return RedirectResponse("/forgot?sent=1", status_code=303)


@router.get("/reset", response_class=HTMLResponse)
async def reset_page(request: Request, token: str = ""):
    from web.services import reset
    ok = bool(await reset.identity_id(token)) if token else False
    return page(request, "auth/reset.html", token=token, valid=ok)


@router.post("/reset")
async def reset_submit(request: Request, token: str = Form(...), password: str = Form(...),
                       session: AsyncSession = Depends(get_session)):
    from web.services import reset
    if len(password) < 6:
        return RedirectResponse(f"/reset?token={token}&error=short", status_code=303)
    ident_id = await reset.identity_id(token)
    if not ident_id:
        return RedirectResponse("/login?error=reset_expired", status_code=303)
    identity = await session.get(svc.WebIdentity, ident_id)
    if identity is None:
        return RedirectResponse("/login?error=reset_expired", status_code=303)
    identity.password_hash = svc.hash_password(password)
    await session.commit()
    await reset.consume(token)
    _login_user(request, identity.user_id)
    return RedirectResponse("/account", status_code=303)


# ------------------------------------------------------------------ admin secret-code entry

@router.get("/panel/{code}")
async def admin_code_entry(code: str, request: Request):
    """A private entry the owner/creator can use to reach the web admin with a code set in the bot."""
    from app.services.settings import K
    from web.runtime import get_app
    stored = str(await get_app().settings.get(K.SITE_ADMIN_CODE) or "")
    if stored and secrets_compare(code, stored):
        request.session["web_admin"] = True
        return RedirectResponse("/admin", status_code=303)
    return RedirectResponse("/login?error=bad_code", status_code=303)


def secrets_compare(a: str, b: str) -> bool:
    import hmac
    return hmac.compare_digest(a, b)


# ------------------------------------------------------------------ Google

def _google_redirect_uri(request: Request) -> str:
    # Prefer the configured public site URL; fall back to the forwarded host (behind Caddy/tunnel).
    base = (settings.site_url or "").rstrip("/")
    if not base:
        proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
        base = f"{proto}://{host}"
    return base + "/auth/google/callback"


@router.get("/auth/google")
async def google_start(request: Request):
    import logging
    from web.services import socialcfg
    cid, sec = await socialcfg.google_creds()
    client = _google_oauth(cid, sec)
    if client is None:
        return RedirectResponse("/login?error=google_off", status_code=303)
    redirect_uri = _google_redirect_uri(request)
    try:
        return await client.google.authorize_redirect(request, redirect_uri)
    except Exception:
        logging.getLogger("speedshop.auth").exception(
            "google authorize_redirect failed. This exact redirect URI must be added under "
            "'Authorized redirect URIs' in the Google Cloud OAuth client: %s", redirect_uri)
        return RedirectResponse("/login?error=google_failed", status_code=303)


@router.get("/auth/google/callback")
async def google_callback(request: Request, session: AsyncSession = Depends(get_session)):
    import logging
    err = request.query_params.get("error")
    if err:  # Google returned an error (user cancelled, or app not approved)
        logging.getLogger("speedshop.auth").warning("google oauth returned error=%s", err)
        return RedirectResponse("/login?error=google_failed", status_code=303)
    from web.services import socialcfg
    cid, sec = await socialcfg.google_creds()
    client = _google_oauth(cid, sec)
    if client is None:
        return RedirectResponse("/login?error=google_off", status_code=303)
    try:
        token = await client.google.authorize_access_token(request)
        info = token.get("userinfo") or await client.google.userinfo(token=token)
    except Exception:
        logging.getLogger("speedshop.auth").exception(
            "google callback failed. Add this exact redirect URI in the Google OAuth client and make sure "
            "SITE_URL matches the address users open: %s", _google_redirect_uri(request))
        return RedirectResponse("/login?error=google_failed", status_code=303)
    sub = str(info.get("sub") or "")
    if not sub:
        return RedirectResponse("/login?error=google_failed", status_code=303)
    user, _ = await svc.resolve(
        session, provider="google", subject=sub, email=info.get("email"),
        display_name=info.get("name"), avatar_url=info.get("picture"),
    )
    await session.commit()
    _login_user(request, user.id)
    return _redirect_after(request)


# ------------------------------------------------------------------ Telegram login widget

@router.get("/auth/telegram/callback")
async def telegram_callback(request: Request, session: AsyncSession = Depends(get_session)):
    data = {k: v for k, v in request.query_params.items()}
    if not svc.verify_telegram_login(data, settings.telegram_bot_token):
        return RedirectResponse("/login?error=telegram_failed", status_code=303)
    tg_id = int(data["id"])
    name = " ".join(x for x in (data.get("first_name"), data.get("last_name")) if x) or data.get("username")
    user, _ = await svc.resolve(
        session, provider="telegram", subject=str(tg_id), telegram_id=tg_id,
        display_name=name, avatar_url=data.get("photo_url"),
    )
    if data.get("username") and not user.username:
        user.username = data["username"]
    await session.commit()
    _login_user(request, user.id)
    return _redirect_after(request)


# ------------------------------------------------------------------ email + password

@router.post("/auth/email")
async def email_auth(
    request: Request, mode: str = Form("login"), email: str = Form(...), password: str = Form(...),
    name: str = Form(""), session: AsyncSession = Depends(get_session),
):
    email = email.strip().lower()
    if not EMAIL_RE.match(email) or len(password) < 6:
        return RedirectResponse("/login?error=bad_input", status_code=303)
    identity = await svc._by_identity(session, "email", email)
    if mode == "register":
        if identity is not None:
            return RedirectResponse("/login?error=email_taken", status_code=303)
        user, _ = await svc.resolve(
            session, provider="email", subject=email, email=email,
            display_name=name or email.split("@")[0], password_hash=svc.hash_password(password),
        )
        await session.commit()
        _login_user(request, user.id)
        return _redirect_after(request)
    # login
    if identity is None or not svc.verify_password(password, identity.password_hash):
        return RedirectResponse("/login?error=bad_credentials", status_code=303)
    identity.last_login_at = __import__("datetime").datetime.now(__import__("datetime").timezone.utc)
    await session.commit()
    _login_user(request, identity.user_id)
    return _redirect_after(request)
