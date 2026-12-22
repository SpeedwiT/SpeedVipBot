"""VPS callback data and keyboards.

Prefixes (feature C1): user `x` (catalogue/purchase), `xs` (server panel), `xr` (requests);
admin `ax` (navigation), `axl` (locations), `axp` (plans), `axs` (servers), `axr` (requests),
`axf` (form engine).
"""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from app.db.enums import RequestStatus, ServiceStatus, VpsAction
from app.db.models import Category, Product, Service, VpsRequest
from app.keyboards.common import AdminCB, MenuCB, ServiceCB
from app.services import vps as svc
from app.texts import common
from app.texts import vps as T
from app.ui.buttons import Kb, blue, green, red
from app.utils.text import fit

# =====================================================================================  callback data


class VpsCB(CallbackData, prefix="x"):
    """Catalogue & purchase. action: loc | plan | soldout | disc | buy | os | pay | mine."""

    action: str
    id: int = 0
    arg: str = ""
    t: str = ""


class XsCB(CallbackData, prefix="xs"):
    """Server panel. action: manage | health | refresh | rdisc | rpay. id = service id."""

    action: str
    id: int
    t: str = ""


class XrCB(CallbackData, prefix="xr"):
    """Server requests. action: new | os | go | skip | send | cancel | list | view."""

    action: str
    sid: int
    rid: int = 0
    arg: str = ""  # VpsAction value
    v: str = ""  # Ubuntu version (rebuild)


class AxCB(CallbackData, prefix="ax"):
    """Admin navigation. action: home | locs | plans | pending | reqs | rlist | servers | search."""

    action: str
    id: int = 0
    arg: str = ""
    page: int = 0


class AxlCB(CallbackData, prefix="axl"):
    """Admin locations. action: view | add | edit | toggle | up | down | del | delok."""

    action: str
    id: int = 0
    arg: str = ""


class AxpCB(CallbackData, prefix="axp"):
    """Admin plans. action: view | add | edit | toggle | dup | del | delok."""

    action: str
    id: int = 0
    arg: str = ""


class AxsCB(CallbackData, prefix="axs"):
    """Admin servers. action: view | deliver | edit | status | extend | reqs | del | delok | refund | refundok."""

    action: str
    id: int
    arg: str = ""


class AxrCB(CallbackData, prefix="axr"):
    """Admin requests. action: view | prog | done | rej | reply | photo."""

    action: str
    id: int


class AxfCB(CallbackData, prefix="axf"):
    """Admin form engine. action: pick | skip | gen | ok."""

    action: str
    idx: int = 0


# =====================================================================================  helpers


def count_label(label: str, count: int) -> str:
    """'درخواست‌ها 🛠' + 3 -> 'درخواست‌ها (3) 🛠' (emoji kept at the end)."""
    if not count:
        return label
    text, _, emoji = label.rpartition(" ")
    return T.COUNT_LABEL.format(label=text or label, count=count, emoji=emoji if text else "").strip()


def panel_cb(service_id: int) -> ServiceCB:
    return ServiceCB(kind="vps", id=service_id, action="view")


# =====================================================================================  user


def shop_home(infos: list[svc.LocationInfo]) -> InlineKeyboardMarkup:
    kb = Kb().rows(
        [blue(f"{info.category.title} {info.category.icon or '📍'}", VpsCB(action="loc", id=info.category.id))
         for info in infos],
        width=2,
    )
    kb.row(blue(T.BTN_MY_SERVERS, VpsCB(action="mine")))
    return kb.back(MenuCB(action="home")).markup()


def shop_empty() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(T.BTN_MY_SERVERS, VpsCB(action="mine")), blue(common.BTN_SUPPORT, MenuCB(action="support")))
        .back(MenuCB(action="home"))
        .markup()
    )


def location_plans(plans: list[Product], category_id: int = 0, *, types: list[str] | None = None,
                   selected: str = "") -> InlineKeyboardMarkup:
    kb = Kb()
    types = types or []
    if len(types) >= 2:
        chips = [green(T.BTN_DC_ALL, VpsCB(action="loc", id=category_id)) if not selected
                 else blue(T.BTN_DC_ALL, VpsCB(action="loc", id=category_id))]
        for dc in types:
            mark = "✅ " if dc == selected else ""
            style = green if dc == selected else blue
            chips.append(style(f"{mark}{dc}", VpsCB(action="loc", id=category_id, arg=dc)))
        kb.grid(chips, max_width=2)
    kb.grid(
        [
            blue(svc.plan_button_label(product), VpsCB(action="plan" if svc.in_stock(product) else "soldout", id=product.id))
            for product in plans
        ]
    )
    return kb.back(MenuCB(action="vps")).markup()


def host_shop(plans: list[Product]) -> InlineKeyboardMarkup:
    """Flat catalogue of web-hosting plans (dedicated 'Buy Host' section)."""
    kb = Kb().grid(
        [
            blue(svc.plan_button_label(product), VpsCB(action="plan" if svc.in_stock(product) else "soldout", id=product.id))
            for product in plans
        ]
    )
    kb.row(blue(T.BTN_MY_HOSTS, VpsCB(action="hmine")))
    return kb.back(MenuCB(action="home")).markup()


def host_empty() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(T.BTN_MY_HOSTS, VpsCB(action="hmine")), blue(common.BTN_SUPPORT, MenuCB(action="support")))
        .back(MenuCB(action="home"))
        .markup()
    )


def plan_details(product: Product) -> InlineKeyboardMarkup:
    is_host = svc.plan_type(product) == svc.PTYPE_HOST
    kb = Kb()
    if svc.in_stock(product):
        kb.row(green(T.BTN_BUY_HOST_PLAN if is_host else T.BTN_BUY_SERVER, VpsCB(action="buy", id=product.id)))
    kb.row(blue(common.BTN_DISCOUNT, VpsCB(action="disc", id=product.id)))
    # Hosting plans go back to the flat Buy-Host list; VPS plans to their location.
    back = MenuCB(action="host") if is_host else VpsCB(action="loc", id=product.category_id or 0)
    return kb.back(back).markup()


def choose_os(product_id: int, tokens: list[str], options: list[dict] | None = None) -> InlineKeyboardMarkup:
    kb = Kb()
    for token in tokens:
        kb.row(blue(svc.os_button_label(token, options=options), VpsCB(action="os", id=product_id, arg=token)))
    return kb.back(VpsCB(action="plan", id=product_id)).markup()


def os_details(product_id: int, token: str) -> InlineKeyboardMarkup:
    """Shown after the user taps an OS button — rich description, confirm or go back to the list."""
    return (
        Kb()
        .row(green(T.BTN_OS_CONFIRM, VpsCB(action="osok", id=product_id, arg=token)))
        .row(blue(T.BTN_OS_BACK, VpsCB(action="buy", id=product_id)))
        .markup()
    )


def confirm_order(product_id: int, version: str, token: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(T.BTN_PAY_ORDER, VpsCB(action="pay", id=product_id, arg=version, t=token)))
        .back(VpsCB(action="buy", id=product_id))
        .markup()
    )


def confirm_host_order(product_id: int, token: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(T.BTN_PAY_ORDER, VpsCB(action="hpay", id=product_id, t=token)))
        .back(VpsCB(action="plan", id=product_id))
        .markup()
    )


def order_done(service_id: int, *, is_host: bool = False) -> InlineKeyboardMarkup:
    btn = T.BTN_OPEN_HOST if is_host else T.BTN_OPEN_PANEL
    mine_btn = T.BTN_MY_HOSTS if is_host else T.BTN_MY_SERVERS
    mine_action = "hmine" if is_host else "mine"
    return (
        Kb()
        .row(blue(btn, panel_cb(service_id)))
        .row(blue(mine_btn, VpsCB(action=mine_action)))
        .row(red(common.BTN_HOME, MenuCB(action="home")))
        .markup()
    )


def cancel_to(callback: CallbackData) -> InlineKeyboardMarkup:
    return Kb().cancel(callback).markup()


def my_servers(services: list[Service], *, is_host: bool = False) -> InlineKeyboardMarkup:
    kb = Kb()
    for service in services:
        icon = T.STATUS.get(service.status, "•").split(" ")[0]
        if svc.is_host_service(service):
            host = service.host
            name = (host.domain if host and host.domain else None) or (host.username if host and host.username else None) or service.title
            template = T.HOST_BUTTON
        else:
            ip = service.vps.ip_address if service.vps is not None and service.vps.ip_address else None
            name = ip or service.title
            template = T.SERVER_BUTTON
        kb.row(blue(fit(template.format(icon=icon, id=service.id, name=name), 32), panel_cb(service.id)))
    back_action = "host" if is_host else "vps"
    if not services:
        kb.row(green(T.BTN_BUY_HOST_PLAN if is_host else T.BTN_BUY_SERVER, MenuCB(action=back_action)))
    return kb.back(MenuCB(action=back_action)).markup()


def server_panel(service: Service, password: str) -> InlineKeyboardMarkup:
    kb = Kb()
    status = service.status
    delivered = svc.is_delivered(service)
    is_host = svc.is_host_service(service)
    if status in (ServiceStatus.ACTIVE.value, ServiceStatus.EXPIRED.value) and delivered:
        kb.row(green(common.BTN_RENEW_SERVICE, ServiceCB(kind="vps", id=service.id, action="renew")))
    if status == ServiceStatus.ACTIVE.value and delivered:
        kb.row(blue(T.BTN_MANAGE, XsCB(action="manage", id=service.id)))
    if status in (ServiceStatus.ACTIVE.value, ServiceStatus.EXPIRED.value) and delivered:
        if is_host:
            host = service.host
            assert host is not None
            kb.row(
                blue(T.BTN_COPY_PASSWORD, copy_text=password) if password else None,
                blue(T.BTN_COPY_HOST_USER, copy_text=host.username) if host.username else None,
            )
            if host.panel_url:
                kb.row(blue(T.BTN_COPY_HOST_URL, copy_text=host.panel_url))
        else:
            kb.row(blue(T.BTN_HEALTH, XsCB(action="health", id=service.id)))
            server = service.vps
            assert server is not None
            kb.row(
                blue(T.BTN_COPY_PASSWORD, copy_text=password) if password else None,
                blue(T.BTN_COPY_SSH, copy_text=svc.ssh_command(server.username, server.ip_address or "", server.ssh_port)),
            )
    if status in (ServiceStatus.PENDING.value, ServiceStatus.SUSPENDED.value):
        kb.row(blue(common.BTN_SUPPORT, MenuCB(action="support")))
    if status != ServiceStatus.CANCELLED.value:
        kb.row(blue(T.BTN_REFRESH, XsCB(action="refresh", id=service.id)))
    return kb.back(MenuCB(action="services")).markup()


def manage(service_id: int, *, is_host: bool = False) -> InlineKeyboardMarkup:
    def new(action: VpsAction) -> XrCB:
        return XrCB(action="new", sid=service_id, arg=action.value)

    if is_host:
        return (
            Kb()
            .row(blue(T.BTN_REQ_SETTINGS, new(VpsAction.SETTINGS)), blue(T.BTN_REQ_PROBLEM, new(VpsAction.PROBLEM)))
            .row(blue(T.BTN_MY_REQUESTS, XrCB(action="list", sid=service_id)))
            .back(panel_cb(service_id))
            .markup()
        )
    return (
        Kb()
        .row(green(T.BTN_REQ_REBUILD, new(VpsAction.REBUILD)), blue(T.BTN_REQ_RESTART, new(VpsAction.RESTART)))
        .row(red(T.BTN_REQ_SHUTDOWN, new(VpsAction.SHUTDOWN)), green(T.BTN_REQ_START, new(VpsAction.START)))
        .row(blue(T.BTN_REQ_SETTINGS, new(VpsAction.SETTINGS)), blue(T.BTN_REQ_PROBLEM, new(VpsAction.PROBLEM)))
        .row(blue(T.BTN_MY_REQUESTS, XrCB(action="list", sid=service_id)))
        .back(panel_cb(service_id))
        .markup()
    )


def open_request(service_id: int, request: VpsRequest) -> InlineKeyboardMarkup:
    kb = Kb()
    if request.status == RequestStatus.PENDING.value:
        kb.row(red(T.BTN_CANCEL_REQUEST, XrCB(action="cancel", sid=service_id, rid=request.id)))
    kb.row(blue(T.BTN_MY_REQUESTS, XrCB(action="list", sid=service_id)))
    return kb.back(XsCB(action="manage", id=service_id)).markup()


def rebuild_os(service_id: int, tokens: list[str], current: str | None, options: list[dict] | None = None) -> InlineKeyboardMarkup:
    kb = Kb()
    for token in tokens:
        kb.row(blue(svc.os_button_label(token, current, options=options), XrCB(action="osdetails", sid=service_id, v=token)))
    return kb.back(XsCB(action="manage", id=service_id)).markup()


def rebuild_os_details(service_id: int, token: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(T.BTN_OS_CONFIRM, XrCB(action="os", sid=service_id, v=token)))
        .row(blue(T.BTN_OS_BACK, XrCB(action="new", sid=service_id, arg=VpsAction.REBUILD.value)))
        .markup()
    )


def confirm_request(service_id: int, action: str, version: str = "") -> InlineKeyboardMarkup:
    label = T.BTN_CONFIRM_REBUILD if action == VpsAction.REBUILD.value else T.BTN_SUBMIT_REQUEST
    return (
        Kb()
        .row(green(label, XrCB(action="go", sid=service_id, arg=action, v=version)))
        .cancel(XsCB(action="manage", id=service_id))
        .markup()
    )


def ask_photo(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(common.BTN_SKIP, XrCB(action="skip", sid=service_id)))
        .cancel(XsCB(action="manage", id=service_id))
        .markup()
    )


def send_request(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(T.BTN_SUBMIT_REQUEST, XrCB(action="send", sid=service_id)))
        .cancel(XsCB(action="manage", id=service_id))
        .markup()
    )


def request_created(service_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(T.BTN_MY_REQUESTS, XrCB(action="list", sid=service_id)))
        .back(panel_cb(service_id))
        .markup()
    )


def my_requests(service_id: int, requests: list[VpsRequest]) -> InlineKeyboardMarkup:
    kb = Kb()
    for request in requests:
        icon = T.REQ_STATUS_ICON.get(request.status, "•")
        label = T.REQUEST_BUTTON.format(icon=icon, rid=request.id, action=T.ACTION.get(request.action, request.action))
        kb.row(blue(fit(label, 32), XrCB(action="view", sid=service_id, rid=request.id)))
    return kb.back(XsCB(action="manage", id=service_id)).markup()


def request_detail(service_id: int, request: VpsRequest) -> InlineKeyboardMarkup:
    kb = Kb()
    if request.status == RequestStatus.PENDING.value:
        kb.row(red(T.BTN_CANCEL_REQUEST, XrCB(action="cancel", sid=service_id, rid=request.id)))
    return kb.back(XrCB(action="list", sid=service_id)).markup()


def health(service: Service, verdict: str | None) -> InlineKeyboardMarkup:
    kb = Kb().row(blue(T.BTN_HEALTH_AGAIN, XsCB(action="health", id=service.id)))
    if verdict in ("filtered", "down") and service.status == ServiceStatus.ACTIVE.value:
        kb.row(blue(T.BTN_REQ_PROBLEM, XrCB(action="new", sid=service.id, arg=VpsAction.PROBLEM.value)))
    return kb.back(panel_cb(service.id)).markup()


def renew(service_id: int, token: str) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(T.BTN_PAY_RENEW, XsCB(action="rpay", id=service_id, t=token)))
        .row(blue(common.BTN_DISCOUNT, XsCB(action="rdisc", id=service_id)))
        .back(panel_cb(service_id))
        .markup()
    )


def renew_done(service_id: int, *, is_host: bool = False) -> InlineKeyboardMarkup:
    btn = T.BTN_OPEN_HOST if is_host else T.BTN_OPEN_PANEL
    return Kb().row(blue(btn, panel_cb(service_id))).row(red(common.BTN_HOME, MenuCB(action="home"))).markup()


def back_to_panel(service_id: int) -> InlineKeyboardMarkup:
    return Kb().back(panel_cb(service_id)).markup()


def notify_server(service_id: int, *, is_host: bool = False) -> InlineKeyboardMarkup:
    """Attached to messages sent to the user (delivery, status changes, renewals)."""
    btn = T.BTN_OPEN_HOST if is_host else T.BTN_OPEN_PANEL
    return Kb().row(blue(btn, panel_cb(service_id))).markup()


def notify_request(service_id: int, request_id: int) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(T.BTN_VIEW_REQUEST, XrCB(action="view", sid=service_id, rid=request_id)))
        .row(blue(T.BTN_OPEN_PANEL, panel_cb(service_id)))
        .markup()
    )


# =====================================================================================  admin


def admin_home(counts: dict[str, int]) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(T.BTN_ADM_LOCATIONS, AxCB(action="locs")), blue(T.BTN_ADM_PLANS, AxCB(action="plans")))
        .row(
            blue(count_label(T.BTN_ADM_PENDING, counts.get("pending", 0)), AxCB(action="pending")),
            blue(count_label(T.BTN_ADM_REQUESTS, counts.get("requests", 0)), AxCB(action="reqs")),
        )
        .row(blue(T.BTN_ADM_SERVERS, AxCB(action="servers")), blue(T.BTN_ADM_OSES, AxoCB(action="list")))
        .back(AdminCB(section="home"))
        .markup()
    )


# =====================================================================================  admin OS management


class AxoCB(CallbackData, prefix="axo"):
    """Admin OS options. action: list | item | toggle | del | delok | add | family | editl | editd."""

    action: str
    token: str = ""
    arg: str = ""


def admin_oses(options: list[dict]) -> InlineKeyboardMarkup:
    kb = Kb()
    for opt in options:
        state = T.ADMIN_OS_STATE_ON if opt["enabled"] else T.ADMIN_OS_STATE_OFF
        kb.row(blue(f"{state} {opt['label']}", AxoCB(action="item", token=opt["token"])))
    kb.row(green(T.BTN_OS_ADD, AxoCB(action="add")))
    kb.back(AxCB(action="home"))
    return kb.markup()


def admin_os_item(opt: dict) -> InlineKeyboardMarkup:
    toggle = T.BTN_OS_TOGGLE_OFF if opt["enabled"] else T.BTN_OS_TOGGLE_ON
    toggle_btn = red(toggle, AxoCB(action="toggle", token=opt["token"])) if opt["enabled"] else green(toggle, AxoCB(action="toggle", token=opt["token"]))
    return (
        Kb()
        .row(toggle_btn)
        .row(blue(T.BTN_OS_EDIT_LABEL, AxoCB(action="editl", token=opt["token"])),
             blue(T.BTN_OS_EDIT_DESC, AxoCB(action="editd", token=opt["token"])))
        .row(red(T.BTN_OS_DEL, AxoCB(action="del", token=opt["token"])))
        .back(AxoCB(action="list"))
        .markup()
    )


def admin_os_del(token: str) -> InlineKeyboardMarkup:
    return confirm_delete(AxoCB(action="delok", token=token), AxoCB(action="item", token=token))


def admin_os_family_pick() -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(blue(T.BTN_OS_FAMILY_UBUNTU, AxoCB(action="family", arg=svc.OS_FAMILY_UBUNTU)))
        .row(blue(T.BTN_OS_FAMILY_WINDOWS, AxoCB(action="family", arg=svc.OS_FAMILY_WINDOWS)))
        .row(blue(T.BTN_OS_FAMILY_DEBIAN, AxoCB(action="family", arg=svc.OS_FAMILY_DEBIAN)))
        .cancel(AxoCB(action="list"))
        .markup()
    )


def admin_os_add_back() -> InlineKeyboardMarkup:
    return Kb().cancel(AxoCB(action="list")).markup()


def admin_back_home() -> InlineKeyboardButton:
    return red(common.BTN_BACK, AxCB(action="home"))


def admin_locations(rows: list[tuple[Category, int, int]]) -> InlineKeyboardMarkup:
    kb = Kb()
    for category, _, _ in rows:
        prefix = "" if category.is_active else "⛔️ "
        kb.row(blue(fit(f"{prefix}{category.title} {category.icon or '📍'}", 32), AxlCB(action="view", id=category.id)))
    kb.row(green(T.BTN_ADD_LOCATION, AxlCB(action="add")))
    return kb.row(admin_back_home()).markup()


def admin_location(category: Category) -> InlineKeyboardMarkup:
    cid = category.id
    toggle = (
        red(T.BTN_DEACTIVATE, AxlCB(action="toggle", id=cid))
        if category.is_active
        else green(T.BTN_ACTIVATE, AxlCB(action="toggle", id=cid))
    )
    return (
        Kb()
        .row(blue(T.BTN_EDIT_NAME, AxlCB(action="edit", id=cid, arg="title")), blue(T.BTN_EDIT_FLAG, AxlCB(action="edit", id=cid, arg="icon")))
        .row(blue(T.BTN_EDIT_DESC, AxlCB(action="edit", id=cid, arg="description")))
        .row(blue(T.BTN_MOVE_UP, AxlCB(action="up", id=cid)), blue(T.BTN_MOVE_DOWN, AxlCB(action="down", id=cid)))
        .row(toggle)
        .row(blue(T.BTN_LOCATION_PLANS, AxCB(action="plans", id=cid)))
        .row(green(T.BTN_ADD_PLAN_HERE, AxpCB(action="add", id=cid)))
        .row(red(T.BTN_DELETE, AxlCB(action="del", id=cid)))
        .back(AxCB(action="locs"))
        .markup()
    )


def confirm_delete(yes: CallbackData, no: CallbackData, label: str = T.BTN_DELETE_CONFIRM) -> InlineKeyboardMarkup:
    return Kb().row(red(label, yes)).cancel(no).markup()


def admin_plans(plans: list[Product], locations: dict[int, Category], category_id: int, page: int, more: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    for product in plans:
        state = "✅" if product.is_active else "⛔️"
        flag = locations[product.category_id].icon if product.category_id in locations else "📍"
        label = T.ADMIN_PLAN_BUTTON.format(state=state, title=product.title, flag=flag or "📍")
        kb.row(blue(fit(label, 32), AxpCB(action="view", id=product.id)))
    kb.row(
        blue(common.BTN_PREV, AxCB(action="plans", id=category_id, page=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, AxCB(action="plans", id=category_id, page=page + 1)) if more else None,
    )
    kb.row(green(T.BTN_ADD_PLAN, AxpCB(action="add", id=category_id)))
    back = AxlCB(action="view", id=category_id) if category_id else AxCB(action="home")
    return kb.back(back).markup()


def admin_plan(product: Product, field_buttons: list[tuple[str, str]], os_pick: bool = True) -> InlineKeyboardMarkup:
    kb = Kb()
    kb.rows([blue(label, AxpCB(action="edit", id=product.id, arg=key)) for key, label in field_buttons], width=2)
    if os_pick:
        kb.row(blue(T.BTN_PLAN_OS_PICK, AxpCB(action="os", id=product.id)))
    toggle = (
        red(T.BTN_DEACTIVATE, AxpCB(action="toggle", id=product.id))
        if product.is_active
        else green(T.BTN_ACTIVATE, AxpCB(action="toggle", id=product.id))
    )
    kb.row(toggle, blue(T.BTN_DUPLICATE, AxpCB(action="dup", id=product.id)))
    kb.row(red(T.BTN_DELETE, AxpCB(action="del", id=product.id)))
    # Host plans belong to the dedicated host-products section; VPS plans to their location list.
    if svc.plan_type(product) == svc.PTYPE_HOST:
        return kb.back(AdminCB(section="host")).markup()
    return kb.back(AxCB(action="plans", id=product.category_id or 0)).markup()


def admin_host_home(plans: list[Product]) -> InlineKeyboardMarkup:
    """The dedicated host-products admin screen: every host plan, plus add."""
    kb = Kb()
    for product in plans:
        state = "✅" if product.is_active else "⛔️"
        label = T.ADMIN_HOST_PLAN_BUTTON.format(state=state, title=product.title, price=f"{product.price:,}")
        kb.row(blue(fit(label, 40), AxpCB(action="view", id=product.id)))
    kb.row(green(T.BTN_ADD_HOST_PLAN, AxCB(action="hostadd")))
    return kb.back(AdminCB(section="home")).markup()


def admin_plan_os_pick(product: Product, options: list[dict], selected: list[str] | None) -> InlineKeyboardMarkup:
    """Multi-select screen for the OSes available on one plan. Empty allow-list = every globally-enabled OS is offered."""
    selected_set = set(selected or [])
    all_mode = not selected
    kb = Kb()
    for opt in options:
        marker = "🟢" if (all_mode or opt["token"] in selected_set) else "⚪️"
        label = f"{marker} {opt['label']}"
        kb.row(blue(label, AxpCB(action="ostog", id=product.id, arg=opt["token"])))
    kb.row(green(T.BTN_PLAN_OS_ALL, AxpCB(action="osall", id=product.id)))
    kb.back(AxpCB(action="view", id=product.id))
    return kb.markup()


def admin_pending(services: list[Service]) -> InlineKeyboardMarkup:
    kb = Kb()
    for service in services:
        specs = svc.server_specs(service)
        label = T.ADMIN_PENDING_BUTTON.format(id=service.id, plan=specs.get("plan_title") or service.title, flag=svc.flag_of(specs))
        kb.row(blue(fit(label, 32), AxsCB(action="view", id=service.id)))
    return kb.row(admin_back_home()).markup()


def admin_server_list(services: list[Service], page: int, more: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    for service in services:
        kb.row(blue(admin_server_label(service), AxsCB(action="view", id=service.id)))
    kb.row(
        blue(common.BTN_PREV, AxCB(action="servers", page=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, AxCB(action="servers", page=page + 1)) if more else None,
    )
    kb.row(blue(T.BTN_ADM_SEARCH, AxCB(action="search")))
    return kb.row(admin_back_home()).markup()


def admin_server_label(service: Service) -> str:
    icon = T.STATUS.get(service.status, "•").split(" ")[0]
    if svc.is_host_service(service):
        host = service.host
        name = (host.domain if host and host.domain else None) or (host.username if host and host.username else None) or svc.server_specs(service).get("plan_title") or service.title
    else:
        name = service.vps.ip_address if service.vps is not None and service.vps.ip_address else svc.server_specs(service).get("plan_title") or service.title
    return fit(T.ADMIN_SERVER_BUTTON.format(icon=icon, id=service.id, name=name, user_id=service.user_id), 32)


def admin_search_results(services: list[Service]) -> InlineKeyboardMarkup:
    kb = Kb()
    for service in services:
        kb.row(blue(admin_server_label(service), AxsCB(action="view", id=service.id)))
    return kb.back(AxCB(action="servers")).markup()


def admin_server(service: Service, back: CallbackData | None = None) -> InlineKeyboardMarkup:
    sid = service.id
    kb = Kb()
    status = service.status
    is_host = svc.is_host_service(service)
    if status == ServiceStatus.PENDING.value:
        kb.row(green(T.BTN_HOST_DELIVER if is_host else T.BTN_DELIVER, AxsCB(action="deliver", id=sid)))
        kb.row(red(T.BTN_REFUND_ORDER, AxsCB(action="refund", id=sid)))
    elif svc.is_delivered(service):

        def edit(key: str) -> AxsCB:
            return AxsCB(action="edit", id=sid, arg=key)

        if is_host:
            kb.row(blue(T.BTN_HS_PANEL_URL, edit("panel_url")), blue(T.BTN_HS_DOMAIN, edit("domain")))
            kb.row(blue(T.BTN_HS_USER, edit("username")), blue(T.BTN_HS_PASS, edit("password")))
            kb.row(blue(T.BTN_HS_NOTE, edit("note")))
        else:
            kb.row(blue(T.BTN_SF_IP, edit("ip_address")), blue(T.BTN_SF_PORT, edit("ssh_port")))
            kb.row(blue(T.BTN_SF_USER, edit("username")), blue(T.BTN_SF_PASS, edit("password")))
            kb.row(blue(T.BTN_SF_NOTE, edit("note")), blue(T.BTN_SF_OS, edit("os_version")))
        statuses = [
            (ServiceStatus.ACTIVE.value, T.BTN_ST_ACTIVE, green),
            (ServiceStatus.SUSPENDED.value, T.BTN_ST_SUSPEND, red),
            (ServiceStatus.EXPIRED.value, T.BTN_ST_EXPIRED, blue),
        ]
        kb.rows([maker(label, AxsCB(action="status", id=sid, arg=value)) for value, label, maker in statuses if value != status], width=2)
        kb.row(green(T.BTN_EXTEND, AxsCB(action="extend", id=sid)))
    kb.row(blue(T.BTN_SERVER_REQUESTS, AxsCB(action="reqs", id=sid)))
    kb.row(red(T.BTN_DELETE_SERVER, AxsCB(action="del", id=sid)))
    return kb.back(back or AxCB(action="servers")).markup()


def admin_new_order(service_id: int, *, is_host: bool = False) -> InlineKeyboardMarkup:
    return (
        Kb()
        .row(green(T.BTN_HOST_DELIVER if is_host else T.BTN_DELIVER, AxsCB(action="deliver", id=service_id)))
        .row(blue(T.BTN_SERVER_DETAILS, AxsCB(action="view", id=service_id)))
        .markup()
    )


def admin_server_button(service_id: int) -> InlineKeyboardMarkup:
    return Kb().row(blue(T.BTN_SERVER_DETAILS, AxsCB(action="view", id=service_id))).markup()


def admin_requests_home(counts: dict[str, int]) -> InlineKeyboardMarkup:
    def item(label: str, status: RequestStatus) -> InlineKeyboardButton:
        return blue(count_label(label, counts.get(status.value, 0)), AxCB(action="rlist", arg=status.value))

    return (
        Kb()
        .row(item(T.BTN_RF_PENDING, RequestStatus.PENDING), item(T.BTN_RF_PROGRESS, RequestStatus.IN_PROGRESS))
        .row(item(T.BTN_RF_DONE, RequestStatus.DONE), item(T.BTN_RF_REJECTED, RequestStatus.REJECTED))
        .row(admin_back_home())
        .markup()
    )


def admin_request_list(requests: list[VpsRequest], status: str, page: int, more: bool) -> InlineKeyboardMarkup:
    kb = Kb()
    for request in requests:
        kb.row(blue(admin_request_label(request), AxrCB(action="view", id=request.id)))
    kb.row(
        blue(common.BTN_PREV, AxCB(action="rlist", arg=status, page=page - 1)) if page > 0 else None,
        blue(common.BTN_NEXT, AxCB(action="rlist", arg=status, page=page + 1)) if more else None,
    )
    return kb.back(AxCB(action="reqs")).markup()


def admin_request_label(request: VpsRequest) -> str:
    label = T.ADMIN_REQUEST_BUTTON.format(
        icon=T.REQ_STATUS_ICON.get(request.status, "•"),
        rid=request.id,
        action=T.ACTION.get(request.action, request.action),
        id=request.service_id,
    )
    return fit(label, 32)


def admin_server_requests(service_id: int, requests: list[VpsRequest]) -> InlineKeyboardMarkup:
    kb = Kb()
    for request in requests:
        kb.row(blue(admin_request_label(request), AxrCB(action="view", id=request.id)))
    return kb.back(AxsCB(action="view", id=service_id)).markup()


def admin_request_actions(request: VpsRequest, *, with_back: bool = True) -> InlineKeyboardMarkup:
    rid = request.id
    kb = Kb()
    if request.status == RequestStatus.PENDING.value:
        kb.row(blue(T.BTN_REQ_PROGRESS, AxrCB(action="prog", id=rid)), green(T.BTN_REQ_DONE, AxrCB(action="done", id=rid)))
    elif request.status == RequestStatus.IN_PROGRESS.value:
        kb.row(green(T.BTN_REQ_DONE, AxrCB(action="done", id=rid)))
    if request.status in svc.OPEN_STATUSES:
        kb.row(red(T.BTN_REQ_REJECT, AxrCB(action="rej", id=rid)), blue(T.BTN_REQ_REPLY, AxrCB(action="reply", id=rid)))
    elif request.status != RequestStatus.CANCELLED.value:
        kb.row(blue(T.BTN_REQ_REPLY, AxrCB(action="reply", id=rid)))
    if request.file_id:
        kb.row(blue(T.BTN_REQ_PHOTO, AxrCB(action="photo", id=rid)))
    kb.row(blue(T.BTN_SERVER_DETAILS, AxsCB(action="view", id=request.service_id)))
    if with_back:
        kb.back(AxCB(action="rlist", arg=request.status))
    return kb.markup()


def admin_photo_back(request_id: int) -> InlineKeyboardMarkup:
    return Kb().back(AxrCB(action="view", id=request_id)).markup()
