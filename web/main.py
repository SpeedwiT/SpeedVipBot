"""SpeedShop — the web storefront for the SpeedVipBot products (shared database)."""

from __future__ import annotations

import contextlib

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from web.core.config import get_settings
from app.db.base import Base
from web.db.session import Session, engine
from app.db.models import WebIdentity
from web.routers import account, admin, auth, checkout, domain, kara_api, pages, prefs, support

settings = get_settings()


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    # The bot owns the shared schema; the site only creates its own `web_identities` table if missing.
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[WebIdentity.__table__]))
    # Keep the public site address in sync with the bot: whatever `kara web` wrote to SITE_URL in .env
    # is mirrored into the shared settings so the bot's «open website» button and admin show the real URL.
    with contextlib.suppress(Exception):
        if settings.site_url:
            from app.services.settings import K
            from web.runtime import get_app
            bot_app = get_app()
            if (await bot_app.settings.get(K.SITE_URL)) != settings.site_url:
                await bot_app.settings.set(K.SITE_URL, settings.site_url)
    yield


async def load_context(request: Request) -> None:
    """Dependency: attach the brand and the signed-in user to request.state (runs inside the request, so
    request.session set by SessionMiddleware is available)."""
    async with Session() as session:
        request.state.lang = request.cookies.get("lang", "fa")
        request.state.theme = request.cookies.get("theme", "dark")
        from web.services import branding
        request.state.brand = await branding.resolve(session, request.state.lang)
        request.state.user = None
        from web.core.money import set_lang
        set_lang(request.state.lang)
        # A visitor who entered via the secret /panel/<code> link is an admin for this session.
        request.state.is_admin = bool(request.session.get("web_admin"))
        uid = request.session.get("uid")
        if uid:
            from app.db.models import User
            from web.services import admin as adm
            with contextlib.suppress(Exception):
                request.state.user = await session.get(User, int(uid))
                if request.state.user is not None and not request.state.is_admin:
                    request.state.is_admin = await adm.is_admin(session, request.state.user.id)


app = FastAPI(title="SpeedShop", lifespan=lifespan, debug=settings.debug)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(SessionMiddleware, secret_key=settings.effective_session_secret, https_only=False,
                   max_age=settings.session_days * 86400, same_site="lax")
app.mount("/static", StaticFiles(directory="web/static"), name="static")

# Paths that stay reachable even when the website add-on is not licensed.
# `/api` is the KARA mobile app's JSON API: the app is a separate product from the website
# add-on, so a customer whose bot has no website license must still be able to use the app.
_LICENSE_EXEMPT = ("/static", "/healthz", "/license", "/lang/", "/theme/")


def _license_exempt(path: str) -> bool:
    """True when the path stays reachable without the website add-on."""
    if path == "/api" or path.startswith("/api/"):
        return True
    return any(path == p or path.startswith(p) for p in _LICENSE_EXEMPT)


@app.middleware("http")
async def no_cache_html(request: Request, call_next):
    """Never let a browser or CDN (Cloudflare) serve a stale HTML page.

    The site's colours, layout and sections change from the admin/bot at any time, so a cached
    page would show the old design after an update. Static assets (/static/*) keep their own
    caching — only HTML documents are marked no-store."""
    response = await call_next(request)
    ctype = response.headers.get("content-type", "")
    if ctype.startswith("text/html"):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


@app.middleware("http")
async def license_gate(request: Request, call_next):
    """Block the storefront when the seller has not enabled the website add-on for this bot."""
    path = request.url.path
    if _license_exempt(path):
        return await call_next(request)
    from web.services import license as lic
    try:
        ok = await lic.is_enabled()
    except Exception:
        ok = True  # never hard-fail the site because of a settings hiccup
    if not ok:
        from fastapi.responses import RedirectResponse as _RR
        return _RR("/license", status_code=307)
    return await call_next(request)


from fastapi import Depends  # noqa: E402

app.include_router(prefs.router)
app.include_router(pages.router, dependencies=[Depends(load_context)])
app.include_router(auth.router, dependencies=[Depends(load_context)])
app.include_router(account.router, dependencies=[Depends(load_context)])
app.include_router(checkout.router, dependencies=[Depends(load_context)])
app.include_router(domain.router, dependencies=[Depends(load_context)])
app.include_router(support.router, dependencies=[Depends(load_context)])
# The KARA mobile app's JSON API (mounted at /api).
app.include_router(kara_api.router)
app.include_router(admin.router, dependencies=[Depends(load_context)])


@app.get("/healthz")
async def healthz():
    return {"ok": True}
