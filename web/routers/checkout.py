"""Checkout (buy with wallet) and wallet top-up (card-to-card)."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from web.core.money import toman
from web.core.templating import page
from web.db.session import get_session
from web.services import checkout as co
from web.services import provision, store

router = APIRouter()
UPLOADS = Path("web/static/uploads")


def _require(request: Request) -> RedirectResponse | None:
    if getattr(request.state, "user", None) is None:
        request.session["next"] = str(request.url.path)
        return RedirectResponse("/login", status_code=303)
    return None


@router.get("/checkout/{product_id}", response_class=HTMLResponse)
async def checkout_page(product_id: int, request: Request, session: AsyncSession = Depends(get_session)):
    if (r := _require(request)):
        return r
    product = await store.product(session, product_id)
    if product is None:
        return RedirectResponse("/", status_code=303)
    user = request.state.user
    suggested = await co.free_username(session, product.panel_id) if product.kind == "vpn" else ""
    return page(request, "shop/checkout.html", product=product, suggested=suggested,
                enough=user.balance >= product.price, meta=store.KIND_META.get(product.kind),
                auto=product.kind == "vpn")


@router.post("/checkout/{product_id}", response_class=HTMLResponse)
async def do_checkout(product_id: int, request: Request, username: str = Form(""),
                      session: AsyncSession = Depends(get_session)):
    if (r := _require(request)):
        return r
    product = await store.product(session, product_id)
    if product is None:
        return RedirectResponse("/", status_code=303)
    user = request.state.user
    if product.kind != "vpn":
        # non-VPN kinds are delivered by an admin in the bot for now
        return page(request, "shop/checkout.html", product=product, suggested="", enough=user.balance >= product.price,
                    meta=store.KIND_META.get(product.kind), auto=False,
                    notice="خرید این محصول فعلاً از داخل ربات انجام می‌شود؛ به‌زودی از سایت هم فعال می‌شود.")
    name = (username or "").strip() or await co.free_username(session, product.panel_id)
    try:
        service = await co.buy_vpn(session, user_id=user.id, product=product, username=name)
        await session.commit()
    except co.CheckoutError as exc:
        await session.rollback()
        if exc.code == "insufficient":
            return RedirectResponse(f"/wallet/topup?need={product.price}", status_code=303)
        return page(request, "shop/checkout.html", product=product, suggested=name,
                    enough=True, meta=store.KIND_META.get(product.kind), auto=True, error=exc.message)
    # Provision the panel user right now, in-process, so the config is ready even if the bot is down.
    with __import__("contextlib").suppress(Exception):
        await provision.provision_service(session, service.id)
    # Tell the bot owner about the website order (user details + Jalali date/time).
    with __import__("contextlib").suppress(Exception):
        from web.core.money import toman
        from web.services.orders import notify_purchase
        await notify_purchase(kind="vpn", title=product.title, price=toman(product.price),
                              user_name=user.full_name or str(user.id), user_id=user.id, service_id=service.id)
    return RedirectResponse(f"/account/order/{service.id}?new=1", status_code=303)


# --------------------------------------------------------------------- wallet top-up (card-to-card)

@router.get("/wallet/topup", response_class=HTMLResponse)
async def topup_page(request: Request, need: int = 0, session: AsyncSession = Depends(get_session)):
    if (r := _require(request)):
        return r
    cards = await store.active_cards(session)
    return page(request, "account/topup.html", cards=cards, need=need)


@router.post("/wallet/topup", response_class=HTMLResponse)
async def do_topup(request: Request, amount: str = Form(...), card_id: str = Form(""),
                   receipt: UploadFile | None = None, session: AsyncSession = Depends(get_session)):
    if (r := _require(request)):
        return r
    try:
        value = int("".join(ch for ch in amount if ch.isdigit()))
    except ValueError:
        value = 0
    if value < 10000:
        return RedirectResponse("/wallet/topup?err=amount", status_code=303)
    receipt_url = None
    if receipt is not None and receipt.filename:
        UPLOADS.mkdir(parents=True, exist_ok=True)
        ext = Path(receipt.filename).suffix.lower()[:6] or ".jpg"
        fname = f"r{request.state.user.id}-{int(time.time())}{ext}"
        (UPLOADS / fname).write_bytes(await receipt.read())
        receipt_url = f"/static/uploads/{fname}"
    await co.topup_request(session, user_id=request.state.user.id, amount=value,
                           card_id=int(card_id) if card_id.isdigit() else None, receipt_url=receipt_url)
    await session.commit()
    # Tell the bot owner so they can approve/reject it from «پرداخت‌ها ← رسیدهای در انتظار».
    with __import__("contextlib").suppress(Exception):
        from web.services.orders import notify_topup
        user = request.state.user
        await notify_topup(amount=toman(value), user_name=user.full_name or str(user.id),
                           user_id=user.id, has_receipt=bool(receipt_url))
    return page(request, "account/topup_done.html", amount=toman(value))
