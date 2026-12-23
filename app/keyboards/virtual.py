"""Keyboards and callback data of the virtual services shop (prefixes `gs` user, `ags` admin)."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.db.models import Category, Product
from app.keyboards.common import AdminCB, AdminListCB, MenuCB, ServiceCB
from app.texts import common
from app.texts import virtual as t
from app.ui.buttons import Kb, blue, green, red
from app.utils.text import fit, money


class GsCB(CallbackData, prefix="gs"):
    """User: action = home | cat | prod | disc | buy | pay | code (id = service: request a login code) |
    search (id = category: ask for a country name). arg = sort ("c" cheapest / "e" most expensive). page = 0-based."""

    action: str
    id: int = 0
    arg: str = ""
    page: int = 0


class AgsCB(CallbackData, prefix="ags"):
    """Admin: action = home | cats | cat | cat_add | cat_toggle | cat_del | cat_del_ok | prods | prod | prod_add |
    prod_toggle | prod_number | prod_del | prod_del_ok | edit (arg = field) | skip | clear | ok | pending | order |
    deliver | reject | code (send a virtual number's login code)."""

    action: str
    id: int = 0
    arg: str = ""


# ---------------------------------------------------------------------------- user


def home(categories: list[Category]) -> InlineKeyboardMarkup:
    kb = Kb().grid(
        [blue(f"{c.icon or '✨'} {c.title}", GsCB(action="cat", id=c.id)) for c in categories],
        max_width=2,
    )
    return kb.back(MenuCB(action="home")).markup()


PAGE = 10


def category(products: list[Product], category_id: int = 0, *, sort: str = "c", page: int = 0,
             pages: int = 1, searching: bool = False, number_shop: bool = False,
             subcategories: list[Category] | None = None, parent_id: int | None = None) -> InlineKeyboardMarkup:
    """Product & subcategory list of a virtual category.

    For a virtual-number shop (`number_shop`) it is a 3-column table [country+flag · price · stock];
    for every other virtual category (Telegram Premium, AI subscriptions, …) it is a normal one
    button-per-product list. Every row/cell opens that product; the price header toggles the sort."""
    from app.services import virtual as vs
    from app.utils.flags import flag_emoji

    kb = Kb()
    if subcategories and not searching:
        kb.grid(
            [blue(f"{sub.icon or '📁'} {sub.title}", GsCB(action="cat", id=sub.id)) for sub in subcategories],
            max_width=2,
        )
    if number_shop:
        if products or searching:
            next_sort = "e" if sort == "c" else "c"
            arrow = " ↑" if sort == "c" else " ↓"
            kb.row(
                red(t.VS_COL_COUNTRY, GsCB(action="cat", id=category_id, arg=sort, page=page)),
                red(t.VS_COL_PRICE + arrow, GsCB(action="cat", id=category_id, arg=next_sort)),
                red(t.VS_COL_STATUS, GsCB(action="cat", id=category_id, arg=sort, page=page)),
            )
        for product in products:
            avail = vs.in_stock(product)
            has_flag = any(0x1F1E6 <= ord(ch) <= 0x1F1FF for ch in (product.title or ""))
            title = (product.title or "") if has_flag else f"{flag_emoji(product.title)} {product.title or ''}"
            kb.row(
                blue(fit(title, 20), GsCB(action="prod", id=product.id)),
                blue(f"{product.price:,}", GsCB(action="prod", id=product.id)),
                (green if avail else red)(t.VS_CELL_IN if avail else t.VS_CELL_OUT, GsCB(action="prod", id=product.id)),
            )
    else:
        # normal categories: sort row + one button per product
        if len(products) + (1 if searching else 0) > 0 and (pages > 1 or searching or len(products) > 1):
            cheapest = ("✅ " if sort == "c" else "") + t.BTN_VS_CHEAPEST
            priciest = ("✅ " if sort == "e" else "") + t.BTN_VS_PRICIEST
            kb.row(green(cheapest, GsCB(action="cat", id=category_id, arg="c")),
                   blue(priciest, GsCB(action="cat", id=category_id, arg="e")))
        for product in products:
            label = f"{product.title} · {product.price:,} ت"
            kb.row(blue(fit(label, 34), GsCB(action="prod", id=product.id)))
    if pages > 1:
        kb.row(
            blue(common.BTN_PREV, GsCB(action="cat", id=category_id, arg=sort, page=page - 1)) if page > 0 else None,
            blue(t.VS_PAGE.format(page=page + 1, pages=pages), GsCB(action="cat", id=category_id, arg=sort, page=page)),
            blue(common.BTN_NEXT, GsCB(action="cat", id=category_id, arg=sort, page=page + 1)) if page + 1 < pages else None,
        )
    if number_shop:
        kb.row(blue(t.BTN_VS_SEARCH, GsCB(action="search", id=category_id)))
    if searching:
        kb.row(green(t.BTN_VS_SEARCH_CLEAR, GsCB(action="cat", id=category_id, arg=sort)))
    back = GsCB(action="cat", id=parent_id) if parent_id else GsCB(action="home")
    return kb.back(back).markup()


def product(
    product: Product,
    available: bool,
    *,
    photo_index: int = 0,
    photo_count: int = 0,
) -> InlineKeyboardMarkup:
    kb = Kb()
    if photo_count > 1:
        prev_idx = (photo_index - 1) % photo_count
        next_idx = (photo_index + 1) % photo_count
        kb.row(
            blue("⏮", GsCB(action="prod", id=product.id, page=prev_idx)),
            blue(f"{photo_index + 1}/{photo_count}", GsCB(action="prod", id=product.id, page=photo_index)),
            blue("⏭", GsCB(action="prod", id=product.id, page=next_idx)),
        )
    if available:
        kb.row(green(t.BTN_VS_BUY, GsCB(action="buy", id=product.id)), blue(t.BTN_VS_DISCOUNT, GsCB(action="disc", id=product.id)))
    back = GsCB(action="cat", id=product.category_id) if product.category_id else GsCB(action="home")
    return kb.back(back).markup()


def cancel_to(back: CallbackData) -> InlineKeyboardMarkup:
    return Kb().cancel(back).markup()


def confirm(product_id: int) -> InlineKeyboardMarkup:
    return Kb().row(green(t.BTN_VS_PAY, GsCB(action="pay", id=product_id))).back(GsCB(action="prod", id=product_id)).markup()


def order_registered(service_id: int, *, download_url: str = "") -> InlineKeyboardMarkup:
    kb = Kb()
    if download_url:
        kb.row(green("🔗 دانلود مستقیم", url=download_url))
    return (
        kb
        .row(blue(t.BTN_VS_VIEW_ORDER, ServiceCB(kind="virtual", id=service_id)))
        .row(blue(common.BTN_HOME, MenuCB(action="home")))
        .markup()
    )


def order_view(
    service_id: int = 0, *, get_code: bool = False, has_file: bool = False, download_url: str = ""
) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green("🔗 دانلود مستقیم", url=download_url) if download_url else None)
        .row(green(t.BTN_VS_GET_CODE, GsCB(action="code", id=service_id)) if get_code else None)
        .row(blue(t.BTN_VS_GET_FILE, GsCB(action="file", id=service_id)) if has_file else None)
        .row(blue(t.BTN_VS_SUPPORT, MenuCB(action="support")))
        .back(MenuCB(action="services"))
        .markup()
    )


# ---------------------------------------------------------------------------- admin


def section(pending: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(t.BTN_AVS_PENDING.format(count=pending), AgsCB(action="pending")))
        .row(blue(t.BTN_AVS_CATEGORIES, AgsCB(action="cats")))
        .row(blue(t.BTN_AVS_ALL_ORDERS, AdminListCB(what="orders", f="vir.all")))
        .back(AdminCB(section="home"))
        .markup()
    )


def back_to_section() -> InlineKeyboardMarkup:
    return Kb().back(AgsCB(action="home"), t.BTN_AVS_BACK_SECTION).markup()


def categories(items: list[tuple[Category, int]], *, parent_id: int = 0) -> InlineKeyboardMarkup:
    kb = Kb()
    for cat, count in items:
        label = t.CATEGORY_BUTTON.format(mark="" if cat.is_active else "⏸ ", icon=cat.icon or "✨", title=cat.title, count=count)
        kb.row(blue(fit(label, 40), AgsCB(action="cat", id=cat.id)))
    add_label = "➕ افزودن زیردسته" if parent_id else t.BTN_AVS_ADD_CATEGORY
    kb.row(green(add_label, AgsCB(action="cat_add", id=parent_id)))
    back = AgsCB(action="cat", id=parent_id) if parent_id else AgsCB(action="home")
    back_label = None if parent_id else t.BTN_AVS_BACK_SECTION
    return kb.back(back, back_label).markup()


def category_card(cat: Category, *, sub_count: int = 0) -> InlineKeyboardMarkup:
    back = AgsCB(action="subcats", id=cat.parent_id) if cat.parent_id else AgsCB(action="cats")
    return (
        Kb()
        .row(green(t.BTN_AVS_PRODUCTS, AgsCB(action="prods", id=cat.id)))
        .row(blue(f"📁 زیردسته‌ها ({sub_count})", AgsCB(action="subcats", id=cat.id)),
             green("➕ افزودن زیردسته", AgsCB(action="cat_add", id=cat.id)))
        .row(blue(t.BTN_AVS_EDIT_TITLE, AgsCB(action="edit", id=cat.id, arg="ctitle")),
             blue(t.BTN_AVS_EDIT_ICON, AgsCB(action="edit", id=cat.id, arg="cicon")))
        .row(blue(t.BTN_AVS_EDIT_DESC, AgsCB(action="edit", id=cat.id, arg="cdesc")))
        .row(blue(t.BTN_AVS_DEACTIVATE if cat.is_active else t.BTN_AVS_ACTIVATE, AgsCB(action="cat_toggle", id=cat.id)),
             red(t.BTN_AVS_DELETE, AgsCB(action="cat_del", id=cat.id)))
        .back(back)
        .markup()
    )


def products(cat_id: int, items: list[Product]) -> InlineKeyboardMarkup:
    kb = Kb()
    for item in items:
        label = t.PRODUCT_ADMIN_BUTTON.format(mark="" if item.is_active else "⏸ ", title=item.title, price=money(item.price))
        kb.row(blue(fit(label, 40), AgsCB(action="prod", id=item.id)))
    kb.row(green(t.BTN_AVS_ADD_PRODUCT, AgsCB(action="prod_add", id=cat_id)))
    return kb.back(AgsCB(action="cat", id=cat_id)).markup()


def product_card(item: Product) -> InlineKeyboardMarkup:
    def edit(label: str, field: str) -> object:
        return blue(label, AgsCB(action="edit", id=item.id, arg=field))

    specs = item.specs or {}
    is_instant = str(specs.get("delivery_mode") or "").lower() == "instant" or bool(
        specs.get("delivery_file_id") or specs.get("delivery_url") or specs.get("delivery_note")
    )
    has_file = bool(specs.get("delivery_file_id"))
    back = AgsCB(action="prods", id=item.category_id) if item.category_id else AgsCB(action="cats")
    kb = (
        Kb()
        .row(edit(t.BTN_AVS_EDIT_TITLE, "title"), edit(t.BTN_AVS_EDIT_PRICE, "price"))
        .row(edit(t.BTN_AVS_EDIT_DAYS, "days"), edit(t.BTN_AVS_EDIT_STOCK, "stock"))
        .row(edit(t.BTN_AVS_EDIT_PROMPT, "prompt"), edit(t.BTN_AVS_EDIT_PHOTO, "photo"))
        .row(edit(t.BTN_AVS_EDIT_DESC, "desc"), blue("📁 تغییر دسته", AgsCB(action="prod_cat", id=item.id)))
        .row(blue(t.BTN_AVS_MODE_INSTANT if is_instant else t.BTN_AVS_MODE_MANUAL, AgsCB(action="prod_mode", id=item.id)))
        .row(blue(t.BTN_AVS_DFILE, AgsCB(action="dfile", id=item.id)), edit(t.BTN_AVS_DURL, "durl"))
        .row(edit(t.BTN_AVS_DNOTE, "dnote"),
             green(t.BTN_AVS_TO_LINK, AgsCB(action="prod_to_link", id=item.id)) if has_file else None)
        .row(blue(t.BTN_AVS_NUMBER_ON if specs.get("number_app") else t.BTN_AVS_NUMBER_OFF,
                  AgsCB(action="prod_number", id=item.id)))
        .row(blue(t.BTN_AVS_DEACTIVATE if item.is_active else t.BTN_AVS_ACTIVATE, AgsCB(action="prod_toggle", id=item.id)),
             red(t.BTN_AVS_DELETE, AgsCB(action="prod_del", id=item.id)))
        .back(back)
    )
    return kb.markup()


def confirm_delete(action: str, item_id: int, back: AgsCB) -> InlineKeyboardMarkup:
    return Kb().row(red(t.BTN_AVS_DELETE_OK, AgsCB(action=action, id=item_id))).back(back).markup()


def form_step(back: AgsCB, *, skip: bool = False, clear: bool = False) -> InlineKeyboardMarkup:
    kb = Kb()
    if skip:
        kb.row(blue(t.BTN_AVS_SKIP, AgsCB(action="skip")))
    if clear:
        kb.row(blue(t.BTN_AVS_CLEAR, AgsCB(action="clear")))
    return kb.cancel(back).markup()


def form_confirm(back: AgsCB) -> InlineKeyboardMarkup:
    return Kb().row(green(t.BTN_AVS_CONFIRM, AgsCB(action="ok"))).cancel(back).markup()


def pending(items: list[tuple[str, int]], page: int, pages: int) -> InlineKeyboardMarkup:
    kb = Kb()
    for label, service_id in items:
        kb.row(blue(fit(label, 40), AgsCB(action="order", id=service_id)))
    kb.row(
        blue(common.BTN_PREV, AgsCB(action="pending", id=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, AgsCB(action="pending", id=page + 1)) if page + 1 < pages else None,
    )
    return kb.back(AgsCB(action="home"), t.BTN_AVS_BACK_SECTION).markup()


def order_card(service_id: int, user_id: int, status: str, *, number: bool = False) -> InlineKeyboardMarkup:
    kb = Kb()
    if number and status in ("active", "expired"):
        kb.row(green(t.BTN_AVS_SEND_CODE, AgsCB(action="code", id=service_id)))
    if status == "pending":
        kb.row(green(t.BTN_AVS_DELIVER, AgsCB(action="deliver", id=service_id)))
        kb.row(red(t.BTN_AVS_REJECT, AgsCB(action="reject", id=service_id)))
    elif status in ("active", "expired"):
        kb.row(blue(t.BTN_AVS_EDIT_DELIVERY, AgsCB(action="deliver", id=service_id)))
    kb.row(blue(t.BTN_AVS_USER, AdminListCB(what="user", id=user_id)))
    return kb.back(AgsCB(action="pending")).markup()


def code_request(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(t.BTN_AVS_SEND_CODE, AgsCB(action="code", id=service_id)))
        .row(blue(t.BTN_VS_VIEW_ORDER, AgsCB(action="order", id=service_id)))
        .markup()
    )


def notify_order(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(t.BTN_AVS_DELIVER, AgsCB(action="deliver", id=service_id)),
             red(t.BTN_AVS_REJECT, AgsCB(action="reject", id=service_id)))
        .row(blue(t.BTN_VS_VIEW_ORDER, AgsCB(action="order", id=service_id)))
        .markup()
    )


def photo_gallery_step(
    back: AgsCB,
    count: int = 0,
    *,
    is_edit: bool = False,
    item_id: int = 0,
) -> InlineKeyboardMarkup:
    kb = Kb()
    if count > 0 or is_edit:
        kb.row(green("✅ ثبت و ادامه", AgsCB(action="photos_done", id=item_id)))
    if count > 0:
        kb.row(red("🗑 حذف آخرین عکس", AgsCB(action="photo_pop", id=item_id)))
    if is_edit:
        kb.row(red(t.BTN_AVS_CLEAR, AgsCB(action="clear")))
    elif count == 0:
        kb.row(blue(t.BTN_AVS_SKIP, AgsCB(action="skip")))
    return kb.back(back).markup()
