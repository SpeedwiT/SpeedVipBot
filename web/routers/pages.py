"""Public pages: home and the shop (category → product list)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.ext.asyncio import AsyncSession

from web.core.templating import page
from web.db.session import get_session
from web.services import store

router = APIRouter()


@router.get("/", response_class=HTMLResponse)
async def home(request: Request, session: AsyncSession = Depends(get_session)):
    kinds = await store.home_kinds(session)
    # A handful of products to showcase on the home page (cheapest first across kinds).
    featured = []
    for k in kinds:
        if k == "domain":
            continue
        items = await store.products(session, kind=k)
        featured.extend(items[:2])
    featured = sorted(featured, key=lambda p: p.price)[:6]
    stats = await _hero_stats(session)
    return page(request, "home.html", shop_kinds=kinds or list(store.SHOP_KINDS), featured=featured, stats=stats)


async def _hero_stats(session: AsyncSession) -> dict:
    """Hero numbers: owner-set values, or live counts synced from real orders/users when 'auto' is on."""
    from app.services.settings import K
    from web.runtime import get_app
    cfg = {}
    try:
        cfg = dict(await get_app().settings.get(K.SITE_STATS) or {})
    except Exception:
        cfg = {}
    uptime = str(cfg.get("uptime") or "99.9")
    orders = int(cfg.get("orders") or 0)
    users = int(cfg.get("users") or 0)
    if cfg.get("auto", True):
        live = await store.live_stats(session)
        # Show whichever is larger so a freshly-installed site still looks established, then grows for real.
        orders = max(orders, live["orders"])
        users = max(users, live["users"])
    return {"uptime": uptime, "orders": orders, "users": users}


@router.get("/license", response_class=HTMLResponse)
async def license_required(request: Request):
    """Shown when the website add-on is not licensed for this bot (gated in the middleware)."""
    from web.services import license as lic
    st = await lic.status()
    return page(request, "license.html", st=st)


@router.get("/shop/{kind}", response_class=HTMLResponse)
async def shop(kind: str, request: Request, session: AsyncSession = Depends(get_session)):
    if kind not in store.SHOP_KINDS:
        return page(request, "shop/list.html", kind=None, cats=[], prods=[], meta=None)
    if kind == "domain":
        from app.services import domains as dsvc
        tlds = await dsvc.active_tlds(session)
        return page(request, "shop/domain.html", kind=kind, meta=store.KIND_META[kind], tlds=tlds,
                    err=request.query_params.get("err", ""))
    cats = await store.categories(session, kind)
    prods = await store.products(session, kind=kind)
    by_cat: dict[int | None, list] = {}
    for p in prods:
        by_cat.setdefault(p.category_id, []).append(p)
    return page(request, "shop/list.html", kind=kind, meta=store.KIND_META[kind], cats=cats,
                prods=prods, by_cat=by_cat)


@router.get("/product/{product_id}", response_class=HTMLResponse)
async def product_page(product_id: int, request: Request, session: AsyncSession = Depends(get_session)):
    item = await store.product(session, product_id)
    if item is None:
        return page(request, "shop/not_found.html")
    cat = None
    if item.category_id:
        from app.db.models import Category
        cat = await session.get(Category, item.category_id)
    return page(request, "shop/product.html", product=item, category=cat, meta=store.KIND_META.get(item.kind))
