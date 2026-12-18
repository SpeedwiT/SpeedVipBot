"""VPN shop keyboards and callback data (prefixes: vc, vp, vf, vt, vr).

  vc  VCatCB    plans of a category
  vp  VPlanCB   a product: view details / buy / discount
  vf  VFlowCB   order steps: custom plan, presets, random username, discount, confirm, pay
  vt  VTestCB   test account in a category
  vr  VRenewCB  renewal: list other plans / pick one
A user's VPN service itself uses the shared ServiceCB(kind="vpn", id, action) with actions
view | refresh | qr | links | renew.
"""

from __future__ import annotations

from collections.abc import Sequence

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardMarkup

from app.db.models import Category, Product, Service, VpnAccount
from app.keyboards.common import MenuCB, ServiceCB
from app.texts import common
from app.texts import vpn as texts
from app.ui.buttons import MAX_LABEL, Kb, blue, green, red
from app.utils.text import fit, money

COPY_TEXT_LIMIT = 256  # Telegram limit for copy_text buttons


class VCatCB(CallbackData, prefix="vc"):
    id: int
    home: int = 0  # 1 = opened from a featured main-menu button (back returns to the main menu)


class VPlanCB(CallbackData, prefix="vp"):
    id: int
    action: str = "view"  # view | buy | gift | disc


class VFlowCB(CallbackData, prefix="vf"):
    action: str  # custom | gb | days | rnd | gift | ungift | disc | confirm | pay
    v: int = 0
    n: str = ""  # confirm-screen nonce (pay)


class VTestCB(CallbackData, prefix="vt"):
    id: int  # category id
    mode: str = ""  # Nova test flow only: "xray" | "openvpn" | "wireguard" (empty = category pick)


class VRenewCB(CallbackData, prefix="vr"):
    id: int  # service id
    action: str = "plans"  # plans | pick
    arg: int = 0  # product id (pick)


# ---------------------------------------------------------------- labels


def category_label(category: Category) -> str:
    return fit(f"{category.title} {category.icon or ''}".strip(), MAX_LABEL)


def plan_label(product: Product, price: int | None = None) -> str:
    price_text = money(product.price if price is None else price)
    room = MAX_LABEL - len(price_text) - 1
    return f"{fit(product.title, max(room, 4))} {price_text}"


def service_label(service: Service) -> str:
    icon = common.SERVICE_KIND.get(service.kind, "•")
    status = common.SERVICE_STATUS.get(service.status, service.status).split(" ")[0]
    return fit(f"{status} {service.title} {icon}", MAX_LABEL)


# ---------------------------------------------------------------- buy


def categories(
    items: Sequence[Category],
    custom_enabled: bool,
    *,
    first_offer_label: str | None = None,
    quota_count: int = 0,
) -> InlineKeyboardMarkup:
    kb = Kb()
    if first_offer_label:
        kb.row(green(first_offer_label, VFlowCB(action="first_offer")))
    if quota_count > 0:
        kb.row(green(f"🎯 محصولات سهمیه‌بندی ({quota_count})", VFlowCB(action="quota")))
    for category in items:
        kb.row(blue(category_label(category), VCatCB(id=category.id)))
    if custom_enabled:
        kb.row(green(texts.BTN_CUSTOM_PLAN, VFlowCB(action="custom")))
    return kb.back(MenuCB(action="home"), texts.BTN_BACK).markup()


def plans(products: Sequence[Product], back: CallbackData) -> InlineKeyboardMarkup:
    kb = Kb()
    for product in products:
        kb.row(blue(plan_label(product), VPlanCB(id=product.id)))
    return kb.back(back, texts.BTN_BACK).markup()


def other_kind(kind: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_SEE_PRODUCTS, MenuCB(action=kind)))
        .back(MenuCB(action="home"), texts.BTN_BACK)
        .markup()
    )


def product_details(product: Product, *, discount_applied: bool) -> InlineKeyboardMarkup:
    kb = Kb().row(
        green(texts.BTN_BUY, VPlanCB(id=product.id, action="buy")),
        green(texts.BTN_GIFT, VPlanCB(id=product.id, action="gift")),
    )
    if not discount_applied:
        kb.row(blue(common.BTN_DISCOUNT, VPlanCB(id=product.id, action="disc")))
    back = VCatCB(id=product.category_id) if product.category_id else MenuCB(action="buy")
    return kb.back(back, texts.BTN_BACK).markup()


def cancel(callback: CallbackData) -> InlineKeyboardMarkup:
    return Kb().cancel(callback, texts.BTN_CANCEL).markup()


def username_step(cancel_cb: CallbackData) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_RANDOM_NAME, VFlowCB(action="rnd")))
        .cancel(cancel_cb, texts.BTN_CANCEL)
        .markup()
    )


def presets(action: str, values: Sequence[int], unit: str) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.rows([blue(unit.format(n=value), VFlowCB(action=action, v=value)) for value in values], width=2)
    return kb.cancel(MenuCB(action="buy"), texts.BTN_CANCEL).markup()


def confirm(
    nonce: str,
    *,
    allow_discount: bool,
    cancel_cb: CallbackData,
    is_gift: bool = False,
    allow_gift: bool = True,
) -> InlineKeyboardMarkup:
    kb = Kb().row(green(texts.BTN_PAY, VFlowCB(action="pay", n=nonce)))
    if allow_discount:
        kb.row(blue(common.BTN_DISCOUNT, VFlowCB(action="disc")))
    if is_gift:
        kb.row(
            blue(texts.BTN_GIFT_CHANGE, VFlowCB(action="gift")),
            blue(texts.BTN_GIFT_SELF, VFlowCB(action="ungift")),
        )
    elif allow_gift:
        kb.row(blue(texts.BTN_GIFT, VFlowCB(action="gift")))
    return kb.cancel(cancel_cb, texts.BTN_CANCEL).markup()


def delivered(
    service_id: int, link: str | None, *, has_config_file: bool = False
) -> InlineKeyboardMarkup:
    from app.texts import monitor as mon_texts
    kb = Kb()
    if link and len(link) <= COPY_TEXT_LIMIT:
        kb.row(blue(texts.BTN_COPY_SUB, copy_text=link))
    if has_config_file:
        kb.row(blue(texts.BTN_CONFIG_FILE, ServiceCB(kind="vpn", id=service_id, action="file")))
    kb.row(
        blue(texts.BTN_VIEW_SERVICE, ServiceCB(kind="vpn", id=service_id, action="view")),
        blue(texts.BTN_TUTORIAL, MenuCB(action="tutorials")),
    )
    kb.row(green(mon_texts.BTN_USER_MONITOR, ServiceCB(kind="vpn", id=service_id, action="monitor")))
    return kb.row(red(texts.BTN_HOME, MenuCB(action="home"))).markup()


def after_order() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_MY_SERVICES, MenuCB(action="services")))
        .row(red(texts.BTN_HOME, MenuCB(action="home")))
        .markup()
    )


def after_renew(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_VIEW_SERVICE, ServiceCB(kind="vpn", id=service_id, action="view")))
        .row(red(texts.BTN_HOME, MenuCB(action="home")))
        .markup()
    )


def failed_order() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_BUY_SUBSCRIPTION, MenuCB(action="buy")))
        .row(blue(texts.BTN_SUPPORT, MenuCB(action="support")))
        .row(red(texts.BTN_HOME, MenuCB(action="home")))
        .markup()
    )


def back_only(callback: CallbackData) -> InlineKeyboardMarkup:
    return Kb().back(callback, texts.BTN_BACK).markup()


# ---------------------------------------------------------------- test account


def test_categories(items: Sequence[Category]) -> InlineKeyboardMarkup:
    kb = Kb()
    for category in items:
        kb.row(blue(category_label(category), VTestCB(id=category.id)))
    return kb.back(MenuCB(action="home"), texts.BTN_BACK).markup()


# ---------------------------------------------------------------- service view


def service_view(service: Service, account: VpnAccount | None, *, speedtest_url: str | None = None) -> InlineKeyboardMarkup:
    from app.services.vpn import is_config_capable, service_link, share_links

    kb = Kb()
    # A Nova OpenVPN / WireGuard account carries its config file inside `links[]`. That is not a
    # link: it must never reach a QR code, a copy button or the links screen.
    link = service_link(account) if account is not None else None
    links = share_links(account) if account is not None else []
    has_file = is_config_capable(account) if account is not None else False
    if link or links:
        kb.row(
            blue(texts.BTN_QR, ServiceCB(kind="vpn", id=service.id, action="qr")),
            blue(texts.BTN_REFRESH, ServiceCB(kind="vpn", id=service.id, action="refresh")),
        )
    else:
        kb.row(blue(texts.BTN_REFRESH, ServiceCB(kind="vpn", id=service.id, action="refresh")))

    mid_buttons = [
        btn
        for btn in (
            blue("📋 کپی لینک", copy_text=link) if (link and len(link) <= COPY_TEXT_LIMIT) else None,
            blue("📥 فایل کانفیگ", ServiceCB(kind="vpn", id=service.id, action="file")) if has_file else None,
            blue("🔗 لینک‌های اتصال", ServiceCB(kind="vpn", id=service.id, action="links")) if links else None,
            blue("📊 مانیتورینگ", ServiceCB(kind="vpn", id=service.id, action="monitor")) if (link or links) else None,
            green("⚡️ اسپید تست", web_app=speedtest_url) if (speedtest_url and (link or links or (account is not None and account.panel_id))) else None,
            blue("🏓 پینگ سرور", ServiceCB(kind="vpn", id=service.id, action="pinghost")) if (link or links or (account is not None and account.panel_id)) else None,
            green(texts.BTN_RENEW, ServiceCB(kind="vpn", id=service.id, action="renew")) if (account is not None and not account.is_test and service.status in ("active", "expired")) else None,
        )
        if btn is not None
    ]
    kb.rows(mid_buttons, width=2)
    return kb.back(MenuCB(action="services"), texts.BTN_BACK).markup()


def service_simple(service_id: int) -> InlineKeyboardMarkup:
    """Pending / failed service: refresh + back."""
    return (
        Kb()
        .row(blue(texts.BTN_REFRESH, ServiceCB(kind="vpn", id=service_id, action="view")))
        .back(MenuCB(action="services"), texts.BTN_BACK)
        .markup()
    )


def back_to_service(service_id: int) -> InlineKeyboardMarkup:
    return Kb().back(ServiceCB(kind="vpn", id=service_id, action="view"), texts.BTN_BACK).markup()


# ---------------------------------------------------------------- renew


def renew_list(services: Sequence[Service], page: int, has_more: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    for service in services:
        kb.row(blue(service_label(service), ServiceCB(kind=service.kind, id=service.id, action="renew")))
    kb.row(
        blue(common.BTN_PREV, MenuCB(action="renew", arg=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, MenuCB(action="renew", arg=page + 1)) if has_more else None,
    )
    return kb.back(MenuCB(action="home"), texts.BTN_BACK).markup()


def renew_empty() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_BUY_SUBSCRIPTION, MenuCB(action="buy")))
        .back(MenuCB(action="home"), texts.BTN_BACK)
        .markup()
    )


def renew_plans(service_id: int, products: Sequence[Product]) -> InlineKeyboardMarkup:
    kb = Kb()
    for product in products:
        kb.row(blue(plan_label(product), VRenewCB(id=service_id, action="pick", arg=product.id)))
    return kb.back(ServiceCB(kind="vpn", id=service_id, action="view"), texts.BTN_BACK).markup()


def renew_confirm(
    service_id: int, nonce: str, *, allow_discount: bool, other_plans: bool
) -> InlineKeyboardMarkup:
    kb = Kb().row(green(texts.BTN_PAY, VFlowCB(action="pay", n=nonce)))
    if allow_discount:
        kb.row(blue(common.BTN_DISCOUNT, VFlowCB(action="disc")))
    if other_plans:
        kb.row(blue(texts.BTN_OTHER_PLAN, VRenewCB(id=service_id, action="plans")))
    return kb.cancel(ServiceCB(kind="vpn", id=service_id, action="view"), texts.BTN_CANCEL).markup()


def support_only(back: CallbackData) -> InlineKeyboardMarkup:
    return Kb().row(blue(texts.BTN_SUPPORT, MenuCB(action="support"))).back(back, texts.BTN_BACK).markup()


def renew_test() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(texts.BTN_BUY_SUBSCRIPTION, MenuCB(action="buy")))
        .back(MenuCB(action="services"), texts.BTN_BACK)
        .markup()
    )


# ---------------------------------------------------------------- worker notifications


def renew_shortcut(service: Service, is_test: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    if is_test:
        kb.row(green(texts.BTN_BUY_SUBSCRIPTION, MenuCB(action="buy")))
    else:
        kb.row(green(texts.BTN_RENEW, ServiceCB(kind="vpn", id=service.id, action="renew")))
    return kb.row(blue(texts.BTN_VIEW_SERVICE, ServiceCB(kind="vpn", id=service.id, action="view"))).markup()


def support_shortcut(service: Service) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(texts.BTN_SUPPORT, MenuCB(action="support")))
        .row(blue(texts.BTN_VIEW_SERVICE, ServiceCB(kind="vpn", id=service.id, action="view")))
        .markup()
    )
