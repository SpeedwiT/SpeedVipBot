"""SpeedShop — the web storefront for the SpeedVipBot products (shared database)."""

from __future__ import annotations

import contextlib

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from web.core.config import get_settings
from app.db.base import Base
from web.db.session import Session, engine
from app.db.models import WebIdentity
from web.routers import account, admin, auth, checkout, pages, prefs
from web.services import store

settings = get_settings()


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    # The bot owns the shared schema; the site only creates its own `web_identities` table if missing.
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[WebIdentity.__table__]))
    yield


async def load_context(request: Request) -> None:
    """Dependency: attach the brand and the signed-in user to request.state (runs inside the request, so
    request.session set by SessionMiddleware is available)."""
    async with Session() as session:
        request.state.brand = await store.brand(session)
        request.state.user = None
        request.state.lang = request.cookies.get("lang", "fa")
        request.state.theme = request.cookies.get("theme", "dark")
        from web.core.money import set_lang
        set_lang(request.state.lang)
        request.state.is_admin = False
        uid = request.session.get("uid")
        if uid:
            from app.db.models import User
            from web.services import admin as adm
            with contextlib.suppress(Exception):
                request.state.user = await session.get(User, int(uid))
                if request.state.user is not None:
                    request.state.is_admin = await adm.is_admin(session, request.state.user.id)


app = FastAPI(title="SpeedShop", lifespan=lifespan, debug=settings.debug)
app.add_middleware(SessionMiddleware, secret_key=settings.effective_session_secret, https_only=False,
                   max_age=settings.session_days * 86400, same_site="lax")
app.mount("/static", StaticFiles(directory="web/static"), name="static")


from fastapi import Depends  # noqa: E402

app.include_router(prefs.router)
app.include_router(pages.router, dependencies=[Depends(load_context)])
app.include_router(auth.router, dependencies=[Depends(load_context)])
app.include_router(account.router, dependencies=[Depends(load_context)])
app.include_router(checkout.router, dependencies=[Depends(load_context)])
app.include_router(admin.router, dependencies=[Depends(load_context)])


@app.get("/healthz")
async def healthz():
    return {"ok": True}
