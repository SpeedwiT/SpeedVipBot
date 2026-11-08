"""Web admin panel: dashboard, site branding, products/categories, top-up approvals."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession

from web.core.templating import page
from web.db.session import get_session
from app.db.models import Category, Product
from web.services import admin as adm
from web.services import store

router = APIRouter(prefix="/admin")


async def _guard(request: Request, session: AsyncSession) -> RedirectResponse | None:
    # The secret /panel/<code> entry grants admin for the session without a linked user.
    if getattr(request.state, "is_admin", False):
        return None
    user = getattr(request.state, "user", None)
    if user is None:
        request.session["next"] = str(request.url.path)
        return RedirectResponse("/login", status_code=303)
    if not await adm.is_admin(session, user.id):
        return RedirectResponse("/", status_code=303)
    return None


def _int(v: str, default: int = 0) -> int:
    try:
        return int("".join(ch for ch in str(v) if ch.isdigit() or ch == "-") or default)
    except ValueError:
        return default


@router.get("", response_class=HTMLResponse)
async def dashboard(request: Request, session: AsyncSession = Depends(get_session)):
    if (r := await _guard(request, session)):
        return r
    return page(request, "admin/dashboard.html", stats=await adm.dashboard(session), admin=True)


# ------------------------------------------------------------------- branding

BRAND_FIELDS = ("site_brand", "site_brand_fa", "site_tagline", "site_primary", "site_accent", "site_logo",
                "site_hero_note", "site_support", "shop_name", "site_font", "site_logo_preset", "site_enamad")
CONTACT_FIELDS = ("email", "channel", "shop_bot", "admin")


@router.get("/branding", response_class=HTMLResponse)
async def branding(request: Request, saved: int = 0, session: AsyncSession = Depends(get_session)):
    if (r := await _guard(request, session)):
        return r
    from web.services import branding as br
    values = {k: await store.get_setting(session, k, "") for k in BRAND_FIELDS}
    contact = await store.get_setting(session, "site_contact", {}) or {}
    sections = await store.get_setting(session, "site_sections", {}) or {}
    stats = await store.get_setting(session, "site_stats", {}) or {}
    stats = {"uptime": stats.get("uptime", "99.9"), "orders": stats.get("orders", 0),
             "users": stats.get("users", 0), "auto": bool(stats.get("auto", True))}
    return page(request, "admin/branding.html", values=values, contact=contact,
                sections={s: bool(sections.get(s, True)) for s in br.SECTIONS},
                fonts=br.FONTS, presets=br.LOGO_PRESETS, all_sections=br.SECTIONS,
                palettes=br.PALETTES, stats=stats, saved=bool(saved), admin=True)


@router.post("/branding", response_class=HTMLResponse)
async def save_branding(request: Request, session: AsyncSession = Depends(get_session)):
    if (r := await _guard(request, session)):
        return r
    from web.services import branding as br
    form = await request.form()
    for key in BRAND_FIELDS:
        await adm.set_setting(session, key, (form.get(key) or "").strip() or None)
    # Optional logo file upload -> saved under /static/uploads and used as site_logo.
    upload = form.get("logo_file")
    if upload is not None and getattr(upload, "filename", ""):
        import time as _t
        from pathlib import Path as _P
        ext = _P(upload.filename).suffix.lower()[:6] or ".png"
        if ext in (".png", ".jpg", ".jpeg", ".webp", ".svg", ".gif"):
            updir = _P("web/static/uploads")
            updir.mkdir(parents=True, exist_ok=True)
            fname = f"logo-{int(_t.time())}{ext}"
            (updir / fname).write_bytes(await upload.read())
            await adm.set_setting(session, "site_logo", f"/static/uploads/{fname}")
            await adm.set_setting(session, "site_logo_preset", None)  # a custom logo overrides a preset
    contact = {k: (form.get(f"contact_{k}") or "").strip() for k in CONTACT_FIELDS}
    await adm.set_setting(session, "site_contact", {k: v for k, v in contact.items() if v})
    sections = {s: (form.get(f"section_{s}") == "on") for s in br.SECTIONS}
    await adm.set_setting(session, "site_sections", sections)
    # Hero stats: owner-set numbers + an "auto-sync from real orders/users" switch.
    await adm.set_setting(session, "site_stats", {
        "uptime": (form.get("stats_uptime") or "99.9").strip()[:8],
        "orders": _int(form.get("stats_orders", "0")),
        "users": _int(form.get("stats_users", "0")),
        "auto": form.get("stats_auto") == "on",
    })
    await session.commit()
    return RedirectResponse("/admin/branding?saved=1", status_code=303)


# ------------------------------------------------------------------- products

@router.get("/products", response_class=HTMLResponse)
async def products(request: Request, session: AsyncSession = Depends(get_session)):
    if (r := await _guard(request, session)):
        return r
    return page(request, "admin/products.html", products=await adm.all_products(session),
                cats=await adm.all_categories(session), admin=True)


@router.get("/product/new", response_class=HTMLResponse)
@router.get("/product/{product_id:int}", response_class=HTMLResponse)
async def product_form(request: Request, product_id: int = 0, session: AsyncSession = Depends(get_session)):
    if (r := await _guard(request, session)):
        return r
    item = await session.get(Product, product_id) if product_id else None
    return page(request, "admin/product_form.html", item=item, cats=await adm.all_categories(session),
                kinds=store.SHOP_KINDS, kind_meta=store.KIND_META, admin=True)


@router.post("/product/save", response_class=HTMLResponse)
async def product_save(request: Request, session: AsyncSession = Depends(get_session)):
    if (r := await _guard(request, session)):
        return r
    f = await request.form()
    pid = _int(f.get("id", "0"))
    item = await session.get(Product, pid) if pid else Product(kind="vpn", title="", price=0)
    item.kind = (f.get("kind") or "vpn").strip()
    item.title = (f.get("title") or "").strip()[:64]
    item.description = (f.get("description") or "").strip()
    item.price = _int(f.get("price", "0"))
    item.category_id = _int(f.get("category_id", "0")) or None
    item.data_gb = _int(f.get("data_gb", "0"))
    item.days = _int(f.get("days", "0"))
    item.user_limit = _int(f.get("user_limit", "0"))
    item.stock = _int(f.get("stock", "-1"))
    item.stock = None if item.stock < 0 else item.stock
    specs: dict = dict(item.specs or {})
    for key in ("cpu", "ram", "disk", "datacenter", "location", "bandwidth", "number_app", "country"):
        val = (f.get(f"spec_{key}") or "").strip()
        if val:
            specs[key] = val
        else:
            specs.pop(key, None)
    item.specs = specs
    item.is_active = f.get("is_active") == "on"
    try:
        item.price_usd = Decimal(f.get("price_usd")) if (f.get("price_usd") or "").strip() else None
    except (InvalidOperation, TypeError):
        item.price_usd = None
    if not pid:
        session.add(item)
    await session.commit()
    return RedirectResponse("/admin/products", status_code=303)


@router.post("/product/{product_id}/toggle")
async def product_toggle(product_id: int, request: Request, session: AsyncSession = Depends(get_session)):
    if (r := await _guard(request, session)):
        return r
    item = await session.get(Product, product_id)
    if item is not None:
        item.is_active = not item.is_active
        await session.commit()
    return RedirectResponse("/admin/products", status_code=303)


# ------------------------------------------------------------- AI product descriptions

@router.post("/product/{product_id}/describe")
async def product_describe(product_id: int, request: Request, session: AsyncSession = Depends(get_session)):
    """Generate a description for one product with the bot's AI (falls back to the smart blurb)."""
    if (r := await _guard(request, session)):
        return r
    from web.services import describe
    item = await session.get(Product, product_id)
    if item is not None:
        lang = getattr(request.state, "lang", "fa")
        item.description = await describe.describe_or_blurb(item, lang)
        await session.commit()
    return RedirectResponse(f"/admin/product/{product_id}?saved=1", status_code=303)


@router.post("/products/describe")
async def products_describe_missing(request: Request, session: AsyncSession = Depends(get_session)):
    """Fill in a description for every product that has none, using the bot's AI."""
    if (r := await _guard(request, session)):
        return r
    from web.services import describe
    lang = getattr(request.state, "lang", "fa")
    items = await adm.all_products(session)
    done = 0
    for item in items:
        if not (item.description or "").strip():
            item.description = await describe.describe_or_blurb(item, lang)
            done += 1
    await session.commit()
    return RedirectResponse(f"/admin/products?described={done}", status_code=303)


# ------------------------------------------------------------------- top-ups

@router.get("/topups", response_class=HTMLResponse)
async def topups(request: Request, session: AsyncSession = Depends(get_session)):
    if (r := await _guard(request, session)):
        return r
    return page(request, "admin/topups.html", rows=await adm.pending_topups(session), admin=True)


@router.post("/topup/{invoice_id}/{action}")
async def topup_action(invoice_id: int, action: str, request: Request, session: AsyncSession = Depends(get_session)):
    if (r := await _guard(request, session)):
        return r
    await adm.approve_topup(session, invoice_id, request.state.user.id, approve=(action == "approve"))
    await session.commit()
    return RedirectResponse("/admin/topups", status_code=303)
