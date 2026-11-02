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

oauth = OAuth()
if settings.google_enabled:
    oauth.register(
        name="google",
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _login_user(request: Request, user_id: int) -> None:
    request.session["uid"] = str(user_id)


def _redirect_after(request: Request) -> RedirectResponse:
    nxt = request.session.pop("next", None) or "/account"
    return RedirectResponse(nxt, status_code=303)


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request, next: str = "/account", error: str = ""):
    if next and next.startswith("/"):
        request.session["next"] = next
    return page(request, "auth/login.html", error=error,
                google=settings.google_enabled, telegram=settings.telegram_enabled,
                telegram_bot=settings.telegram_bot_username, site_url=settings.site_url)


@router.get("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)


# ------------------------------------------------------------------ Google

@router.get("/auth/google")
async def google_start(request: Request):
    if not settings.google_enabled:
        return RedirectResponse("/login?error=google_off", status_code=303)
    redirect_uri = (settings.site_url or str(request.base_url).rstrip("/")) + "/auth/google/callback"
    return await oauth.google.authorize_redirect(request, redirect_uri)


@router.get("/auth/google/callback")
async def google_callback(request: Request, session: AsyncSession = Depends(get_session)):
    try:
        token = await oauth.google.authorize_access_token(request)
        info = token.get("userinfo") or await oauth.google.userinfo(token=token)
    except Exception:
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
