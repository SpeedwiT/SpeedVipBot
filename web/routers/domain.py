"""Domain shop on the website: list TLDs, check availability (WHOIS), and buy — using the bot's own
domain service, so an order appears in the bot for the seller to fulfil exactly like a bot order."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.services import domains as dsvc
from app.services.purchase import InsufficientBalance

from web.core.templating import page
from web.db.session import get_session
from web.runtime import get_app

router = APIRouter()


@router.post("/shop/domain/check")
async def domain_check(request: Request, session: AsyncSession = Depends(get_session)):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "bad_request"}, status_code=400)
    raw = str(body.get("domain") or "").strip()
    try:
        domain = dsvc.normalize_domain(raw)
    except dsvc.DomainInputError:
        return JSONResponse({"ok": False, "error": "invalid"})
    tld = await dsvc.find_tld(session, domain)
    if tld is None:
        return JSONResponse({"ok": False, "error": "tld", "domain": dsvc.to_unicode(domain)})
    app = get_app()
    try:
        result = await dsvc.whois_lookup(app, domain)
        available = result.available
    except Exception:
        available = None
    return JSONResponse({
        "ok": True, "domain": dsvc.to_unicode(domain), "ascii": domain,
        "available": available, "tld": dsvc.to_unicode(tld.tld),
        "price": dsvc.order_price(tld, 1),
    })


@router.post("/shop/domain/buy")
async def domain_buy(request: Request, domain: str = Form(...), years: int = Form(1),
                     session: AsyncSession = Depends(get_session)):
    user = getattr(request.state, "user", None)
    if user is None:
        request.session["next"] = "/shop/domain"
        return RedirectResponse("/login", status_code=303)
    try:
        norm = dsvc.normalize_domain(domain)
    except dsvc.DomainInputError:
        return RedirectResponse("/shop/domain?err=invalid", status_code=303)
    app = get_app()
    years = years if years in dsvc.YEARS_OPTIONS else 1
    try:
        result = await dsvc.create_order(session, app, user_id=user.id, domain=norm, years=years)
        await session.commit()
    except InsufficientBalance:
        await session.rollback()
        return RedirectResponse("/wallet/topup", status_code=303)
    except dsvc.DomainStateError as exc:
        await session.rollback()
        return RedirectResponse(f"/shop/domain?err={exc.args[0] if exc.args else 'error'}", status_code=303)
    except Exception:
        await session.rollback()
        return RedirectResponse("/shop/domain?err=error", status_code=303)
    # notify the bot owner about the website order
    with __import__("contextlib").suppress(Exception):
        from web.core.money import toman
        from web.services.orders import notify_purchase
        await notify_purchase(kind="domain", title=dsvc.to_unicode(norm), price=toman(result.service.price),
                              user_name=user.full_name or str(user.id), user_id=user.id, service_id=result.service.id)
    return RedirectResponse(f"/account/order/{result.service.id}?new=1", status_code=303)
