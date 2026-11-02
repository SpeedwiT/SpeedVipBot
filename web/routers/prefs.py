"""Switch language and theme (stored in cookies, applied server-side and client-side)."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import RedirectResponse

from web.core.i18n import LANGS

router = APIRouter()


def _back(request: Request) -> str:
    ref = request.headers.get("referer")
    return ref if ref and ref.startswith(str(request.base_url)) else "/"


@router.get("/lang/{code}")
async def set_lang(code: str, request: Request):
    resp = RedirectResponse(_back(request), status_code=303)
    resp.set_cookie("lang", code if code in LANGS else "fa", max_age=31536000, samesite="lax")
    return resp


@router.get("/theme/{mode}")
async def set_theme(mode: str, request: Request):
    resp = RedirectResponse(_back(request), status_code=303)
    resp.set_cookie("theme", "light" if mode == "light" else "dark", max_age=31536000, samesite="lax")
    return resp
