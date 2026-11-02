"""The signed-in area: account overview, my services (with sub link / QR), wallet."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from web.core.templating import page
from web.db.session import get_session
from app.db.models import Invoice, Service, VpnAccount, WalletTransaction
from web.services import store

router = APIRouter()


def _require(request: Request) -> RedirectResponse | None:
    if getattr(request.state, "user", None) is None:
        request.session["next"] = str(request.url.path)
        return RedirectResponse("/login", status_code=303)
    return None


@router.get("/account", response_class=HTMLResponse)
async def account(request: Request, session: AsyncSession = Depends(get_session)):
    if (r := _require(request)):
        return r
    user = request.state.user
    services = await store.user_services(session, user.id)
    active = [s for s in services if s.status == "active"]
    return page(request, "account/index.html", services=services, active=active)


@router.get("/account/services", response_class=HTMLResponse)
async def services(request: Request, session: AsyncSession = Depends(get_session)):
    if (r := _require(request)):
        return r
    rows = await store.user_services(session, request.state.user.id)
    return page(request, "account/services.html", services=rows)


@router.get("/wallet", response_class=HTMLResponse)
async def wallet(request: Request, session: AsyncSession = Depends(get_session)):
    if (r := _require(request)):
        return r
    uid = request.state.user.id
    txns = (await session.execute(
        select(WalletTransaction).where(WalletTransaction.user_id == uid)
        .order_by(WalletTransaction.id.desc()).limit(30)
    )).scalars().all()
    invoices = (await session.execute(
        select(Invoice).where(Invoice.user_id == uid).order_by(Invoice.id.desc()).limit(20)
    )).scalars().all()
    return page(request, "account/wallet.html", txns=txns, invoices=invoices)


@router.get("/account/order/{service_id}", response_class=HTMLResponse)
async def order_detail(service_id: int, request: Request, new: int = 0, session: AsyncSession = Depends(get_session)):
    if (r := _require(request)):
        return r
    service = await session.get(Service, service_id)
    if service is None or service.user_id != request.state.user.id:
        return RedirectResponse("/account", status_code=303)
    account = await session.get(VpnAccount, service_id) if service.kind == "vpn" else None
    return page(request, "account/order.html", service=service, account=account, is_new=bool(new))


@router.get("/account/service/{service_id}/qr.png")
async def service_qr(service_id: int, request: Request, session: AsyncSession = Depends(get_session)):
    if getattr(request.state, "user", None) is None:
        return Response(status_code=403)
    account = await session.get(VpnAccount, service_id)
    service = await session.get(Service, service_id)
    if account is None or service is None or service.user_id != request.state.user.id:
        return Response(status_code=404)
    # Encode the subscription URL when there is one, otherwise the first config link.
    data = account.sub_url or (account.links[0] if account.links else "")
    if not data:
        return Response(status_code=404)
    import io

    import segno

    buf = io.BytesIO()
    # 'h' error-correction for short links keeps it scannable even behind a logo overlay.
    segno.make(data, error="h" if len(data) <= 120 else "m").save(buf, kind="png", scale=8, border=2)
    return Response(buf.getvalue(), media_type="image/png",
                    headers={"Cache-Control": "no-store"})
