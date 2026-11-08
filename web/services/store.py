"""Reads the shared catalogue, branding and a user's services from the bot's database."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Category, PaymentCard, Product, Service, Setting, User

# Site-specific settings live in the shared `settings` table under a "site_" prefix so the bot never
# touches them. Brand name falls back to the bot's shop_name.
SITE_DEFAULTS: dict[str, Any] = {
    "site_brand": None,            # falls back to shop_name
    "site_tagline": None,   # falls back to the translated tagline
    "site_primary": "#e5e5e5",     # monochrome (theme-aware black & white design)
    "site_accent": "#a3a3a3",      # neutral grey accent
    "site_logo": None,             # URL
    "site_hero_note": None, # falls back to the translated note
    "site_support": None,          # support link/username; falls back to the bot's support_username
}

# Icons are rendered as inline SVG via the `kind_icon` macro (no emoji in the UI).
KIND_META = {
    "vpn": {"title": "خرید اشتراک VPN", "desc": "کانفیگ پرسرعت و پایدار با تحویل آنی"},
    "vps": {"title": "سرور مجازی", "desc": "سرور اختصاصی با دیتاسنترهای متنوع"},
    "domain": {"title": "ثبت دامنه", "desc": "ثبت و تمدید انواع پسوند دامنه"},
    "reseller": {"title": "پنل نمایندگی", "desc": "پنل اختصاصی برای فروش به مشتریان شما"},
    "virtual": {"title": "خدمات مجازی", "desc": "شماره مجازی، اکانت‌ها و خدمات دیگر"},
}
SHOP_KINDS = ("vpn", "vps", "domain", "reseller", "virtual")


async def get_setting(session: AsyncSession, key: str, default: Any = None) -> Any:
    row = await session.get(Setting, key)
    if row is not None and row.value is not None:
        return row.value
    return default


async def brand(session: AsyncSession) -> dict[str, Any]:
    data = {}
    for key, default in SITE_DEFAULTS.items():
        data[key] = await get_setting(session, key, default)
    if not data["site_brand"]:
        data["site_brand"] = await get_setting(session, "shop_name", "SpeedShop")
    if not data["site_support"]:
        data["site_support"] = await get_setting(session, "support_username", None)
    return data


async def kinds_in_stock(session: AsyncSession) -> list[str]:
    """Which product kinds actually have something to sell (an active category with active products)."""
    rows = (
        await session.execute(
            select(Product.kind).where(Product.is_active.is_(True)).distinct()
        )
    ).scalars().all()
    return [k for k in SHOP_KINDS if k in set(rows)]


async def categories(session: AsyncSession, kind: str) -> list[Category]:
    rows = await session.execute(
        select(Category)
        .where(Category.kind == kind, Category.is_active.is_(True))
        .order_by(Category.sort_order, Category.id)
    )
    return list(rows.scalars().all())


async def products(session: AsyncSession, *, kind: str | None = None, category_id: int | None = None) -> list[Product]:
    query = select(Product).where(Product.is_active.is_(True))
    if kind is not None:
        query = query.where(Product.kind == kind)
    if category_id is not None:
        query = query.where(Product.category_id == category_id)
    rows = await session.execute(query.order_by(Product.price, Product.sort_order, Product.id))
    return list(rows.scalars().all())


async def product(session: AsyncSession, product_id: int) -> Product | None:
    item = await session.get(Product, product_id)
    return item if item is not None and item.is_active else None


async def active_cards(session: AsyncSession) -> list[PaymentCard]:
    rows = await session.execute(
        select(PaymentCard).where(PaymentCard.is_active.is_(True)).order_by(PaymentCard.sort_order, PaymentCard.id)
    )
    return list(rows.scalars().all())


async def user_services(session: AsyncSession, user_id: int) -> list[Service]:
    rows = await session.execute(
        select(Service).where(Service.user_id == user_id).order_by(Service.id.desc())
    )
    return list(rows.scalars().all())


def type_label(kind: str, lang: str = "fa") -> str:
    """Short product-type label shown as a badge on cards."""
    fa = {"vpn": "اشتراک VPN", "vps": "سرور مجازی", "domain": "دامنه", "reseller": "پنل نمایندگی", "virtual": "خدمات مجازی"}
    en = {"vpn": "VPN", "vps": "VPS Server", "domain": "Domain", "reseller": "Reseller", "virtual": "Virtual"}
    return (fa if lang == "fa" else en).get(kind, kind)


def blurb(product, lang: str = "fa") -> str:
    """A readable description built from the product's kind + specs — used when the admin left the
    description empty, so every product reads well on the site."""
    from web.core import money
    money.set_lang(lang)
    k = getattr(product, "kind", "")
    specs = getattr(product, "specs", None) or {}
    loc = specs.get("country") or specs.get("location") or specs.get("datacenter")
    sep = "، " if lang == "fa" else ", "
    join = lambda parts: sep.join(p for p in parts if p)  # noqa: E731
    dash = " — "
    if k == "vpn":
        bits = []
        if getattr(product, "data_gb", 0):
            bits.append(money.gb(product.data_gb))
        if getattr(product, "days", 0):
            bits.append(money.days(product.days))
        if getattr(product, "user_limit", 0):
            bits.append(f"{product.user_limit} کاربر هم‌زمان" if lang == "fa" else f"{product.user_limit} devices")
        core = join(bits)
        base = "اشتراک پرسرعت و پایدار VPN با تحویل آنی پس از پرداخت" if lang == "fa" \
            else "Fast, stable VPN delivered instantly after payment"
        return base + (dash + core if core else "") + ("." if lang != "fa" else "؛ قابل استفاده روی همهٔ دستگاه‌ها.")
    if k == "vps":
        bits = []
        if specs.get("cpu"):
            bits.append(f"{specs['cpu']} هسته" if lang == "fa" else f"{specs['cpu']} vCPU")
        if specs.get("ram"):
            bits.append(f"{specs['ram']} رم" if lang == "fa" else f"{specs['ram']} RAM")
        if specs.get("disk"):
            bits.append(str(specs["disk"]))
        if specs.get("bandwidth"):
            bits.append(str(specs["bandwidth"]))
        if getattr(product, "days", 0):
            bits.append(money.days(product.days))
        core = join(bits)
        where = (f" دیتاسنتر {loc}" if lang == "fa" else f" in {loc}") if loc else ""
        base = f"سرور مجازی اختصاصی{where} با دسترسی کامل روت و تحویل آنی و خودکار" if lang == "fa" \
            else f"Dedicated VPS{where} with full root access and instant automated delivery"
        return base + (dash + core if core else "") + "."
    if k == "domain":
        return "ثبت و تمدید دامنه با پشتیبانی کامل و مدیریت از پنل کاربری." if lang == "fa" \
            else "Register and renew your domain with full support and panel management."
    if k == "reseller":
        return "پنل نمایندگی اختصاصی برای فروش سرویس به مشتریان خودتان، با تحویل و مدیریت ساده." if lang == "fa" \
            else "Your own reseller panel to sell services to your customers, with easy delivery and management."
    if k == "virtual":
        if specs.get("number_app"):
            where = (f" کشور {loc}" if lang == "fa" else f" ({loc})") if loc else ""
            return f"شماره مجازی{where} برای دریافت کد تأیید؛ تحویل پس از پرداخت." if lang == "fa" \
                else f"Virtual number{where} for receiving verification codes; delivered after payment."
        return "خدمت دیجیتال با تحویل پس از پرداخت و پشتیبانی." if lang == "fa" \
            else "Digital service delivered after payment, with support."
    return ""


async def domain_selling(session: AsyncSession) -> bool:
    """Domains are sold by TLD search (not by stocked products), so the shop shows the domain card
    whenever at least one TLD is active — independent of whether any `domain` product exists."""
    try:
        from app.services import domains as dsvc
        return bool(await dsvc.active_tlds(session))
    except Exception:
        return False


async def home_kinds(session: AsyncSession) -> list[str]:
    """Kinds to show on the home page: everything in stock, plus `domain` when TLD selling is on."""
    kinds = await kinds_in_stock(session)
    if "domain" not in kinds and await domain_selling(session):
        kinds = [*kinds, "domain"]
    # keep the canonical order
    return [k for k in SHOP_KINDS if k in set(kinds)]


async def live_stats(session: AsyncSession) -> dict[str, int]:
    """Real counts for the hero stats, synced from the shared database."""
    from app.db.models import Invoice
    orders = (await session.execute(
        select(func.count()).select_from(Invoice).where(Invoice.kind == "purchase", Invoice.status == "paid")
    )).scalar_one() or 0
    users = (await session.execute(select(func.count()).select_from(User))).scalar_one() or 0
    return {"orders": int(orders), "users": int(users)}


async def featured(session: AsyncSession) -> list[Category]:
    rows = await session.execute(
        select(Category).where(Category.is_featured.is_(True), Category.is_active.is_(True))
        .order_by(Category.sort_order, Category.id)
    )
    return list(rows.scalars().all())
