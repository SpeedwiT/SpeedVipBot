"""VPS business logic: catalogue queries, ordering, delivery, renewal, the request system and admin ops.

Functions work inside the caller's session/transaction (they flush, never commit). State transitions
that two people may trigger at the same time (delivery, request status, stock, renewal) use row locks
or conditional UPDATEs, so double clicks and two admins acting at once are safe.
"""

from __future__ import annotations

import ipaddress
import re
import secrets
import string
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
UTC = timezone.utc
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Select, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.enums import InvoiceKind, InvoiceStatus, ProductKind, RequestStatus, ServiceStatus, VpsAction
from app.db.models import Category, HostAccount, Invoice, Product, Service, User, VpsRequest, VpsServer
from app.services.expiry import reset_reminders
from app.services.purchase import CheckoutResult, Quote, checkout, create_service, quote_price, refund
from app.services.settings import DEFAULTS, K
from app.texts import vps as T
from app.utils.jalali import jdate, jdatetime_str, remaining_days
from app.utils.text import esc, fit, money

VPS = ProductKind.VPS.value
DEFAULT_DAYS = 30
DETAILS_MIN = 10
DETAILS_MAX = 1500
REPLY_MAX = 1500
NOTES_MAX = 3500
PASSWORD_MIN = 6
PASSWORD_MAX = 128
OPEN_STATUSES = (RequestStatus.PENDING.value, RequestStatus.IN_PROGRESS.value)
SIMPLE_ACTIONS = (VpsAction.RESTART.value, VpsAction.SHUTDOWN.value, VpsAction.START.value)
TEXT_ACTIONS = (VpsAction.SETTINGS.value, VpsAction.PROBLEM.value)
ALL_ACTIONS = tuple(a.value for a in VpsAction)
# Plan values stored in Product columns; everything else lives in Product.specs.
PLAN_COLUMNS = ("category_id", "title", "days", "price", "stock", "description")
SPEC_KEYS = (
    "ptype",  # product type: "vps" (virtual server) or "host" (web hosting)
    # --- VPS (virtual server) ---
    "cpu",
    "ram",
    "disk",
    "disk_type",
    "bandwidth",
    "port_speed",
    "datacenter",
    "datacenter_type",
    "virtualization",
    "ipv4",
    "ipv6",
    # --- Host (web hosting) ---
    "host_panel",
    "host_webserver",
    "host_cpu",
    "host_ram",
    "host_disk",
    "host_disk_type",
    "host_bandwidth",
    "host_domains",
    "host_subdomains",
    "host_databases",
    "host_email",
    "host_ssl",
    "host_cloudflare",
    "host_dns",
    "host_backup",
    "location_note",
)

# Product types a plan can be sold as.
PTYPE_VPS = "vps"
PTYPE_HOST = "host"


def plan_type(product_or_specs: Any) -> str:
    """The product type of a plan ("vps" by default, for rows created before host sales existed)."""
    specs = product_or_specs.specs if hasattr(product_or_specs, "specs") else product_or_specs
    value = str((specs or {}).get("ptype") or "").strip().lower()
    return value if value in (PTYPE_VPS, PTYPE_HOST) else PTYPE_VPS
USERNAME_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")


class VpsError(Exception):
    """Business rule violation; `code` picks the Persian message in the handler."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class OpenRequestExists(VpsError):
    def __init__(self, request: VpsRequest) -> None:
        super().__init__("open_exists")
        self.request = request


def utcnow() -> datetime:
    return datetime.now(UTC)


# =====================================================================================  formatting


def fmt_num(value: Any) -> str:
    """4 -> '4', 4.0 -> '4', 0.5 -> '0.5'."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    return str(int(number)) if number.is_integer() else f"{number:g}"


def period_label(days: int) -> str:
    return T.PERIODS.get(int(days or 0), T.PERIOD_DAYS.format(days=days))


def is_lts(version: str) -> bool:
    major, _, minor = version.partition(".")
    return major.isdigit() and int(major) % 2 == 0 and minor == "04"


# ---- OS options (family + version, each individually toggleable) -------------------------
#
# Each option is stored as a dict {token, family, version, label, description, enabled}.
# `token` is the opaque id written to the DB (VpsServer.os_version). Legacy records that hold
# a bare version string like "22.04" are transparently treated as the matching Ubuntu entry.

OS_FAMILY_UBUNTU = "ubuntu"
OS_FAMILY_WINDOWS = "windows"
OS_FAMILY_DEBIAN = "debian"


def _os_token(family: str, version: str) -> str:
    """Build the storage token: bare version for Ubuntu (back-compat with legacy records), `family-version` otherwise."""
    if family == OS_FAMILY_UBUNTU:
        return version
    return f"{family}-{version}" if version else family


def _parse_os_option(raw: Any) -> dict[str, Any] | None:
    """Normalise one entry of the VPS_OS_OPTIONS list. `raw` may also be a bare version string (legacy)."""
    if isinstance(raw, str):
        version = raw.strip()
        if not version:
            return None
        return {
            "token": version,
            "family": OS_FAMILY_UBUNTU,
            "version": version,
            "label": f"Ubuntu {version}" + (" LTS" if is_lts(version) else ""),
            "description": "",
            "enabled": True,
        }
    if not isinstance(raw, dict):
        return None
    family = str(raw.get("family") or "").strip().lower() or OS_FAMILY_UBUNTU
    version = str(raw.get("version") or "").strip()
    token = str(raw.get("token") or "").strip() or _os_token(family, version)
    label = str(raw.get("label") or "").strip() or (
        f"Ubuntu {version}" + (" LTS" if is_lts(version) else "") if family == OS_FAMILY_UBUNTU else token
    )
    description = str(raw.get("description") or "").strip()
    enabled = bool(raw.get("enabled", True))
    return {
        "token": token,
        "family": family,
        "version": version,
        "label": label,
        "description": description,
        "enabled": enabled,
    }


async def os_options(app: App, *, enabled_only: bool = False) -> list[dict[str, Any]]:
    """Full list of configured OS options (admin view). `enabled_only=True` filters disabled ones."""
    raw = await app.settings.get(K.VPS_OS_OPTIONS)
    if not raw:
        # Fall back to the legacy Ubuntu-only list if no structured options have been saved yet.
        legacy = await app.settings.get(K.VPS_OS_VERSIONS) or DEFAULTS[K.VPS_OS_VERSIONS]
        raw = [{"token": f"ubuntu-{v}", "family": OS_FAMILY_UBUNTU, "version": str(v), "enabled": True} for v in legacy]
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in raw:
        parsed = _parse_os_option(entry)
        if parsed is None or parsed["token"] in seen:
            continue
        if enabled_only and not parsed["enabled"]:
            continue
        seen.add(parsed["token"])
        result.append(parsed)
    return result


def _synth_option(token: str) -> dict[str, Any]:
    """Build a plausible option dict for a token that is no longer in the configured list (e.g. legacy DB value)."""
    token = (token or "").strip()
    if not token:
        token = "24.04"
    head = token.split("-", 1)[0].lower()
    if head in (OS_FAMILY_WINDOWS, OS_FAMILY_DEBIAN, OS_FAMILY_UBUNTU) and "-" in token:
        family, _, version = token.partition("-")
    else:
        family, version = OS_FAMILY_UBUNTU, token  # bare "22.04"
    family = family.lower()
    if family == OS_FAMILY_WINDOWS:
        label = f"Windows Server {version}" if version else "Windows Server"
    elif family == OS_FAMILY_DEBIAN:
        label = f"Debian {version}" if version else "Debian"
    else:
        label = f"Ubuntu {version}" + (" LTS" if is_lts(version) else "") if version else "Ubuntu"
    return {"token": token, "family": family, "version": version, "label": label, "description": "", "enabled": False}


async def os_option(app: App, token: str) -> dict[str, Any]:
    """Return the dict for a token, synthesising a fallback label if the option was removed since."""
    for opt in await os_options(app):
        if opt["token"] == token:
            return opt
    return _synth_option(token)


def os_option_sync(options: list[dict[str, Any]], token: str) -> dict[str, Any]:
    """Pure-Python counterpart of `os_option` used by callers that already hold the full list."""
    for opt in options:
        if opt["token"] == token:
            return opt
    return _synth_option(token)


def os_button_label(token: str, current: str | None = None, *, options: list[dict[str, Any]] | None = None) -> str:
    opt = os_option_sync(options or [], token) if options is not None else _synth_option(token)
    label = opt["label"] or token
    if current and token == current:
        return T.OS_BUTTON_CURRENT.format(label=label)
    if opt["family"] == OS_FAMILY_WINDOWS:
        return T.OS_BUTTON_WINDOWS.format(label=label)
    if opt["family"] == OS_FAMILY_DEBIAN:
        return T.OS_BUTTON_DEBIAN.format(label=label)
    return (T.OS_BUTTON_LTS if is_lts(opt["version"]) else T.OS_BUTTON).format(label=label)


def os_display(options: list[dict[str, Any]] | None, token: str) -> str:
    """Human-readable label ('Ubuntu 22.04 LTS', 'Windows Server 2022') for display in cards/notifications."""
    opt = os_option_sync(options or [], token) if options is not None else _synth_option(token)
    return opt["label"] or token


def os_description(options: list[dict[str, Any]] | None, token: str) -> str:
    opt = os_option_sync(options or [], token) if options is not None else _synth_option(token)
    return opt["description"] or ""


async def os_versions(app: App) -> list[str]:
    """Tokens of enabled OS options (back-compat: callers kept the name 'versions')."""
    return [opt["token"] for opt in await os_options(app, enabled_only=True)]


def plan_os_tokens(product: Product) -> list[str]:
    """Explicit OS allow-list the admin set on this plan. Empty / missing = every globally-enabled OS."""
    specs = product.specs or {}
    tokens = specs.get("os_tokens") or []
    return [str(t).strip() for t in tokens if str(t).strip()]


async def plan_os_options(app: App, product: Product) -> list[dict[str, Any]]:
    """OS options the buyer sees for this plan: the per-plan allow-list intersected with globally-enabled OSes.
    If the plan has no allow-list, every globally-enabled OS is offered."""
    globally_enabled = await os_options(app, enabled_only=True)
    allow = plan_os_tokens(product)
    if not allow:
        return globally_enabled
    allowed = set(allow)
    return [opt for opt in globally_enabled if opt["token"] in allowed]


async def save_os_options(app: App, options: list[dict[str, Any]]) -> None:
    """Persist the full list and keep the legacy Ubuntu-only list in sync for old installs."""
    await app.settings.set(K.VPS_OS_OPTIONS, options)
    legacy = [opt["version"] for opt in options if opt["family"] == OS_FAMILY_UBUNTU and opt["enabled"] and opt["version"]]
    if legacy:
        await app.settings.set(K.VPS_OS_VERSIONS, legacy)


def recommended_os(tokens: list[str], options: list[dict[str, Any]] | None = None) -> str:
    """Pick the recommended OS token — the previous Ubuntu LTS if there are several, else the newest enabled."""
    options = options or []
    ubuntu_lts = [t for t in tokens if (opt := os_option_sync(options, t))["family"] == OS_FAMILY_UBUNTU and is_lts(opt["version"])]
    if len(ubuntu_lts) >= 2:
        return ubuntu_lts[-2]
    return (ubuntu_lts or tokens or ["ubuntu-24.04"])[-1]


def spec_summary(specs: dict[str, Any]) -> str:
    """'2 vCPU · 4GB RAM · 80GB NVMe' for a server, or '20GB NVMe · cPanel · ۵ دامنه' for hosting."""
    parts: list[str] = []
    if plan_type(specs) == PTYPE_HOST:
        if specs.get("host_disk") not in (None, ""):
            parts.append(f"{fmt_num(specs['host_disk'])}GB {specs.get('host_disk_type') or ''}".strip())
        if specs.get("host_bandwidth") not in (None, ""):
            parts.append(str(specs["host_bandwidth"]))
        if specs.get("host_panel") not in (None, ""):
            parts.append(str(specs["host_panel"]))
        return " · ".join(parts) or T.EMPTY_VALUE
    if specs.get("cpu") not in (None, ""):
        parts.append(f"{fmt_num(specs['cpu'])} vCPU")
    if specs.get("ram") not in (None, ""):
        parts.append(f"{fmt_num(specs['ram'])}GB RAM")
    if specs.get("disk") not in (None, ""):
        parts.append(f"{fmt_num(specs['disk'])}GB {specs.get('disk_type') or ''}".strip())
    return " · ".join(parts) or T.EMPTY_VALUE


def datacenter_type(product: Product) -> str:
    return str((product.specs or {}).get("datacenter_type") or "").strip()


def datacenter_types(plans: list[Product]) -> list[str]:
    """Distinct datacenter types among the plans, in the order they first appear (cheapest first)."""
    seen: list[str] = []
    for product in plans:
        value = datacenter_type(product)
        if value and value not in seen:
            seen.append(value)
    return seen


def dc_text(specs: dict[str, Any]) -> str:
    """'Hetzner (پرایوت)'"""
    name, kind = specs.get("datacenter") or "", specs.get("datacenter_type") or ""
    if name and kind:
        return f"{name} ({kind})"
    return name or kind or T.EMPTY_VALUE


def compact_price(price: int) -> str:
    """1300000 -> '1.3M', 650000 -> '650K'."""
    if price >= 1_000_000:
        return f"{price / 1_000_000:.2f}".rstrip("0").rstrip(".") + "M"
    if price >= 1_000:
        return f"{price / 1_000:.1f}".rstrip("0").rstrip(".") + "K"
    return str(price)


def in_stock(product: Product) -> bool:
    return product.stock is None or product.stock > 0


def plan_button_label(product: Product) -> str:
    """Short plan button label (≤ 32 chars), most informative variant that fits."""
    specs = product.specs or {}
    if plan_type(specs) == PTYPE_HOST:
        disk = fmt_num(specs.get("host_disk", "?"))
        panel = str(specs.get("host_panel") or "").strip()
        if not in_stock(product):
            candidates = [f"{disk}GB {panel} — {T.SOLD_OUT} 🚫".strip(), f"{disk}GB — {T.SOLD_OUT} 🚫"]
        else:
            price = f"{product.price:,}"
            candidates = [
                f"{disk}GB · {panel} — {price} ⚡".replace(" · ", " · ") if panel else f"{disk}GB — {price} ⚡",
                f"{disk}GB — {price} ⚡",
                f"{disk}GB — {compact_price(product.price)} ⚡",
            ]
        for label in candidates:
            if len(label) <= 32:
                return label
        return fit(candidates[-1], 32)
    cpu, ram, disk = fmt_num(specs.get("cpu", "?")), fmt_num(specs.get("ram", "?")), fmt_num(specs.get("disk", "?"))
    if not in_stock(product):
        candidates = [f"{cpu}CPU · {ram}GB — {T.SOLD_OUT} 🚫", f"{cpu}C {ram}G — {T.SOLD_OUT} 🚫"]
    else:
        price = f"{product.price:,}"
        candidates = [
            f"{cpu}CPU · {ram}GB · {disk}GB — {price} ⚡",
            f"{cpu}CPU · {ram}GB — {price} ⚡",
            f"{cpu}CPU {ram}GB — {compact_price(product.price)} ⚡",
            f"{cpu}C {ram}G — {compact_price(product.price)} ⚡",
        ]
    for label in candidates:
        if len(label) <= 32:
            return label
    return fit(candidates[-1], 32)


def plan_line(product: Product) -> str:
    specs = product.specs or {}
    if not in_stock(product):
        return T.PLAN_LINE_SOLD_OUT.format(title=esc(product.title), specs=esc(spec_summary(specs)))
    dc = dc_text(specs)
    return T.PLAN_LINE.format(
        title=esc(product.title),
        specs=esc(spec_summary(specs)),
        dc=f" · {esc(dc)}" if dc != T.EMPTY_VALUE else "",
        price=money(product.price),
        period=period_label(product.days or DEFAULT_DAYS),
    )


def price_lines(quote: Quote) -> str:
    if quote.discount_amount:
        return "\n".join(
            [
                T.PRICE_LINE.format(price=money(quote.base_price)),
                T.PRICE_DISCOUNT_LINE.format(code=esc(quote.code or ""), amount=money(quote.discount_amount)),
                T.PRICE_FINAL_LINE.format(price=money(quote.final_price)),
            ]
        )
    return T.PRICE_FINAL_LINE.format(price=money(quote.final_price))


def plan_card(product: Product, category: Category, versions: list[str], quote: Quote | None = None,
              *, options: list[dict[str, Any]] | None = None) -> str:
    specs = product.specs or {}
    lines = [T.CARD_TITLE.format(title=esc(product.title))]
    lines.append(T.CARD_LOCATION.format(flag=category.icon or "📍", location=esc(category.title)))
    if dc_text(specs) != T.EMPTY_VALUE:
        name, kind = specs.get("datacenter") or "", specs.get("datacenter_type") or ""
        lines.append(T.CARD_DC.format(dc=esc(" · ".join(x for x in (name, kind) if x))))
    lines.append(T.SEP)
    if plan_type(specs) == PTYPE_HOST:
        if specs.get("host_panel"):
            lines.append(T.CARD_HOST_PANEL.format(panel=esc(specs["host_panel"])))
        if specs.get("host_webserver"):
            lines.append(T.CARD_HOST_WEBSERVER.format(webserver=esc(specs["host_webserver"])))
        if specs.get("host_cpu") not in (None, ""):
            lines.append(T.CARD_HOST_CPU.format(cpu=esc(str(specs["host_cpu"]))))
        if specs.get("host_ram") not in (None, ""):
            lines.append(T.CARD_HOST_RAM.format(ram=esc(str(specs["host_ram"]))))
        if specs.get("host_disk") not in (None, ""):
            lines.append(T.CARD_HOST_DISK.format(disk=fmt_num(specs["host_disk"]), disk_type=esc(specs.get("host_disk_type") or "")))
        if specs.get("host_bandwidth"):
            lines.append(T.CARD_HOST_BANDWIDTH.format(bandwidth=esc(specs["host_bandwidth"])))
        if specs.get("host_domains"):
            lines.append(T.CARD_HOST_DOMAINS.format(domains=esc(str(specs["host_domains"]))))
        if specs.get("host_subdomains"):
            lines.append(T.CARD_HOST_SUBDOMAINS.format(subdomains=esc(str(specs["host_subdomains"]))))
        if specs.get("host_databases"):
            lines.append(T.CARD_HOST_DATABASES.format(databases=esc(str(specs["host_databases"]))))
        if specs.get("host_email"):
            lines.append(T.CARD_HOST_EMAIL.format(email=esc(str(specs["host_email"]))))
        lines.append(T.CARD_HOST_SSL.format(ssl=T.YES if specs.get("host_ssl") else T.NO))
        if specs.get("host_cloudflare"):
            lines.append(T.CARD_HOST_CLOUDFLARE)
        if specs.get("host_dns"):
            lines.append(T.CARD_HOST_DNS)
        if specs.get("host_backup"):
            lines.append(T.CARD_HOST_BACKUP)
    else:
        if specs.get("cpu") not in (None, ""):
            lines.append(T.CARD_CPU.format(cpu=fmt_num(specs["cpu"])))
        if specs.get("ram") not in (None, ""):
            lines.append(T.CARD_RAM.format(ram=fmt_num(specs["ram"])))
        if specs.get("disk") not in (None, ""):
            lines.append(T.CARD_DISK.format(disk=fmt_num(specs["disk"]), disk_type=esc(specs.get("disk_type") or "")))
        if specs.get("bandwidth"):
            lines.append(T.CARD_BANDWIDTH.format(bandwidth=esc(specs["bandwidth"])))
        if specs.get("port_speed"):
            lines.append(T.CARD_PORT.format(port=esc(specs["port_speed"])))
        if specs.get("ipv4") not in (None, "") or specs.get("ipv6"):
            lines.append(
                T.CARD_IP.format(ipv4=fmt_num(specs.get("ipv4") or 1), ipv6=T.CARD_IPV6 if specs.get("ipv6") else "")
            )
        if specs.get("virtualization"):
            lines.append(T.CARD_VIRT.format(virt=esc(specs["virtualization"])))
        lines.append(T.CARD_OS.format(versions=" / ".join(os_display(options, t) for t in versions)))
    lines.append(T.SEP)
    days = product.days or DEFAULT_DAYS
    lines.append(T.CARD_PERIOD.format(days=days, period=period_label(days)))
    if quote is not None and quote.discount_amount:
        lines.append(T.CARD_PRICE_OLD.format(price=money(quote.base_price)))
        lines.append(T.CARD_DISCOUNT.format(code=esc(quote.code or ""), amount=money(quote.discount_amount)))
        lines.append(T.CARD_FINAL.format(price=money(quote.final_price)))
    else:
        lines.append(T.CARD_PRICE.format(price=money(product.price)))
    if product.stock is not None:
        lines.append(T.CARD_STOCK.format(stock=product.stock))
    lines.append(T.CARD_DELIVERY)
    if specs.get("location_note"):
        lines.append(T.CARD_NOTE.format(note=esc(specs["location_note"])))
    if product.description:
        lines.append(T.CARD_DESCRIPTION.format(description=esc(product.description)))
    return "\n".join(lines)


def user_display(user: User | None, user_id: int) -> str:
    if user is None:
        return f'<a href="tg://user?id={user_id}">{user_id}</a>'
    name = esc(user.full_name or str(user.id))
    mention = f" (@{esc(user.username)})" if user.username else ""
    return f'<a href="tg://user?id={user.id}">{name}</a>{mention}'


def is_host_service(service: Service) -> bool:
    return service.host is not None and service.vps is None


def server_specs(service: Service) -> dict[str, Any]:
    if service.vps is not None:
        return dict(service.vps.specs or {})
    if service.host is not None:
        return dict(service.host.specs or {})
    return {}


def location_name(specs: dict[str, Any]) -> str:
    return esc(specs.get("location") or T.EMPTY_VALUE)


def flag_of(specs: dict[str, Any]) -> str:
    return specs.get("flag") or "🌍"


def ssh_command(username: str, ip: str, port: int) -> str:
    return T.SSH_COMMAND.format(user=username, ip=ip, port=port)


def server_password(app: App, server: VpsServer | None) -> str:
    if server is None or not server.password_enc:
        return ""
    try:
        return app.cipher.decrypt(server.password_enc)
    except ValueError:
        return ""


def host_password(app: App, host: HostAccount | None) -> str:
    if host is None or not host.password_enc:
        return ""
    try:
        return app.cipher.decrypt(host.password_enc)
    except ValueError:
        return ""


def is_delivered(service: Service) -> bool:
    if service.vps is not None:
        return bool(service.vps.ip_address)
    if service.host is not None:
        return bool(service.host.panel_url)
    return False


def renewal_price(product: Product | None, service: Service) -> int:
    if product is not None:
        return product.price
    specs = server_specs(service)
    return int(specs.get("base_price") or service.price or 0)


def renewal_days(product: Product | None, service: Service) -> int:
    if product is not None and product.days:
        return product.days
    return int(server_specs(service).get("period_days") or DEFAULT_DAYS)


def random_password(length: int = 16) -> str:
    """Strong password with letters, digits and a couple of shell-safe symbols (no quotes/spaces)."""
    alphabet = string.ascii_letters + string.digits
    while True:
        chars = [secrets.choice(alphabet) for _ in range(length - 2)] + [secrets.choice("@#%+=_") for _ in range(2)]
        secrets.SystemRandom().shuffle(chars)
        password = "".join(chars)
        if any(c.islower() for c in password) and any(c.isupper() for c in password) and any(c.isdigit() for c in password):
            return password


def valid_ip(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value.strip().strip("[]")))
    except ValueError:
        return None


def append_note(existing: str | None, text: str, tz: ZoneInfo | None) -> str:
    entry = T.NOTE_ENTRY.format(date=jdatetime_str(utcnow(), tz), text=text)
    combined = f"{existing}\n\n{entry}" if existing else entry
    return combined[-NOTES_MAX:]


def panel_text(
    app: App,
    service: Service,
    *,
    open_req: VpsRequest | None,
    renew_price: int,
    renew_days: int,
) -> str:
    """The professional server panel (login info as tap-to-copy <code>)."""
    tz = app.config.tz
    server = service.vps
    host = service.host
    specs = server_specs(service)
    status = service.status
    header = T.PANEL_HOST_HEADER if host else T.PANEL_HEADER
    lines = [header.format(id=service.id, flag=flag_of(specs), location=location_name(specs))]
    summary = spec_summary(specs)
    if specs.get("datacenter_type"):
        summary = f"{specs['datacenter_type']} · {summary}"
    lines.append(T.PANEL_SPECS.format(specs=esc(summary)))
    lines.append(T.SEP)
    lines.append(T.PANEL_STATUS.format(status=T.STATUS.get(status, status)))
    if status != ServiceStatus.PENDING.value and service.expires_at is not None:
        days = remaining_days(service.expires_at) or 0
        if days > 0:
            lines.append(T.PANEL_REMAINING.format(days=days, date=jdate(service.expires_at, tz)))
        else:
            lines.append(T.PANEL_EXPIRED_AT.format(date=jdate(service.expires_at, tz)))
    if status in (ServiceStatus.ACTIVE.value, ServiceStatus.EXPIRED.value):
        lines.append(T.PANEL_RENEW_PRICE.format(price=money(renew_price), period=period_label(renew_days)))
    lines.append(T.SEP)
    show_login = is_delivered(service) and status in (ServiceStatus.ACTIVE.value, ServiceStatus.EXPIRED.value)
    if show_login:
        if server is not None:
            password = server_password(app, server)
            lines.append(T.PANEL_LOGIN_TITLE)
            lines.append(T.PANEL_IP.format(ip=esc(server.ip_address)))
            lines.append(T.PANEL_USER_PASS.format(user=esc(server.username), password=esc(password or T.EMPTY_VALUE)))
            lines.append(T.PANEL_SSH.format(ssh=esc(ssh_command(server.username, server.ip_address or "", server.ssh_port))))
            lines.append(T.PANEL_OS.format(os=esc(os_display(None, server.os_version))))
        elif host is not None:
            password = host_password(app, host)
            lines.append(T.PANEL_HOST_LOGIN_TITLE)
            lines.append(T.PANEL_HOST_URL.format(url=esc(host.panel_url)))
            lines.append(T.PANEL_USER_PASS.format(user=esc(host.username or T.EMPTY_VALUE), password=esc(password or T.EMPTY_VALUE)))
            lines.append(T.PANEL_HOST_DOMAIN.format(domain=esc(host.domain or T.EMPTY_VALUE)))
    elif status == ServiceStatus.PENDING.value:
        lines.append(T.PANEL_PREPARING)
    if server is not None and server.admin_note:
        lines.append(T.PANEL_NOTE.format(note=esc(server.admin_note)))
    elif host is not None and host.admin_note:
        lines.append(T.PANEL_NOTE.format(note=esc(host.admin_note)))
    if open_req is not None:
        lines.append(
            T.PANEL_OPEN_REQUEST.format(
                action=T.ACTION.get(open_req.action, open_req.action),
                status=T.REQ_STATUS.get(open_req.status, open_req.status),
            )
        )
    hint = {
        ServiceStatus.EXPIRED.value: T.PANEL_EXPIRED_HINT,
        ServiceStatus.SUSPENDED.value: T.PANEL_SUSPENDED_HINT,
        ServiceStatus.CANCELLED.value: T.PANEL_CANCELLED_HINT,
    }.get(status)
    if hint:
        lines.append("")
        lines.append(hint)
    return "\n".join(lines)


def delivered_text(app: App, service: Service, password: str) -> str:
    server = service.vps
    assert server is not None
    specs = server_specs(service)
    days = remaining_days(service.expires_at) or 0
    return T.DELIVERED.format(
        id=service.id,
        flag=flag_of(specs),
        location=location_name(specs),
        specs=esc(spec_summary(specs)),
        ip=esc(server.ip_address),
        port=server.ssh_port,
        user=esc(server.username),
        password=esc(password),
        ssh=esc(ssh_command(server.username, server.ip_address or "", server.ssh_port)),
        os=esc(server.os_version),
        date=jdate(service.expires_at, app.config.tz),
        days=days,
        note=T.DELIVERED_NOTE.format(note=esc(server.admin_note)) if server.admin_note else "",
    )


def host_delivered_text(app: App, service: Service, password: str) -> str:
    host = service.host
    assert host is not None
    specs = server_specs(service)
    days = remaining_days(service.expires_at) or 0
    return T.HOST_DELIVERED.format(
        id=service.id,
        flag=flag_of(specs),
        location=location_name(specs),
        specs=esc(spec_summary(specs)),
        url=esc(host.panel_url or T.EMPTY_VALUE),
        user=esc(host.username or T.EMPTY_VALUE),
        password=esc(password),
        domain=esc(host.domain or T.EMPTY_VALUE),
        date=jdate(service.expires_at, app.config.tz),
        days=days,
        note=T.DELIVERED_NOTE.format(note=esc(host.admin_note)) if host.admin_note else "",
    )


async def deliver_host(
    session: AsyncSession,
    app: App,
    *,
    service_id: int,
    panel_url: str,
    username: str,
    password: str,
    domain: str | None,
    note: str | None,
) -> Service:
    """Store the hosting login info and activate the service."""
    service = await lock_server(session, service_id)
    if service is None:
        raise VpsError("not_found")
    if service.status in (ServiceStatus.CANCELLED.value, ServiceStatus.FAILED.value):
        raise VpsError("cancelled")
    if service.status != ServiceStatus.PENDING.value or service.host is not None and service.host.panel_url:
        raise VpsError("delivered")
    host = service.host
    if host is None:
        host = HostAccount(service_id=service.id, specs={})
        session.add(host)
    host.panel_url = panel_url
    host.username = username
    host.password_enc = app.cipher.encrypt(password)
    host.domain = domain
    host.admin_note = note or None
    product = await server_product(session, service)
    days = renewal_days(product, service)
    service.expires_at = utcnow() + timedelta(days=days)
    service.status = ServiceStatus.ACTIVE.value
    reset_reminders(service)
    await session.flush()
    await session.refresh(service, ["host"])
    return service


def login_updated_text(app: App, service: Service) -> str:
    if is_host_service(service):
        host = service.host
        assert host is not None
        return T.HOST_LOGIN_UPDATED.format(
            id=service.id,
            url=esc(host.panel_url or T.EMPTY_VALUE),
            user=esc(host.username or T.EMPTY_VALUE),
            password=esc(host_password(app, host) or T.EMPTY_VALUE),
            domain=esc(host.domain or T.EMPTY_VALUE),
        )
    server = service.vps
    assert server is not None
    return T.LOGIN_UPDATED.format(
        id=service.id,
        ip=esc(server.ip_address),
        port=server.ssh_port,
        user=esc(server.username),
        password=esc(server_password(app, server) or T.EMPTY_VALUE),
        ssh=esc(ssh_command(server.username, server.ip_address or "", server.ssh_port)),
    )


def request_label(request: VpsRequest) -> tuple[str, str]:
    return T.ACTION_ICON.get(request.action, "•"), T.ACTION.get(request.action, request.action)


# =====================================================================================  catalogue


@dataclass
class LocationInfo:
    category: Category
    plans: int
    available: int
    min_price: int | None


async def shop_locations(session: AsyncSession) -> list[LocationInfo]:
    """Active VPS locations that have at least one active plan (sold-out ones included)."""
    categories = (
        await session.execute(
            select(Category)
            .where(Category.kind == VPS, Category.is_active.is_(True))
            .order_by(Category.sort_order, Category.id)
        )
    ).scalars().all()
    if not categories:
        return []
    products = (
        await session.execute(
            select(Product).where(
                Product.kind == VPS,
                Product.is_active.is_(True),
                Product.category_id.in_([c.id for c in categories]),
            )
        )
    ).scalars().all()
    infos = []
    for category in categories:
        # Only virtual-server plans belong in the VPS shop; hosting has its own section.
        plans = [p for p in products if p.category_id == category.id and plan_type(p) != PTYPE_HOST]
        if not plans:
            continue
        available = [p for p in plans if in_stock(p)]
        infos.append(
            LocationInfo(category, len(plans), len(available), min((p.price for p in available), default=None))
        )
    return infos


async def location_plans(session: AsyncSession, category_id: int) -> list[Product]:
    rows = (
        await session.execute(
            select(Product)
            .where(Product.kind == VPS, Product.is_active.is_(True), Product.category_id == category_id)
            .order_by(Product.price, Product.sort_order, Product.id)  # cheapest first
        )
    ).scalars()
    return [p for p in rows if plan_type(p) != PTYPE_HOST]  # VPS shop excludes hosting plans


async def host_plans(session: AsyncSession) -> list[Product]:
    """All active web-hosting plans (ptype=host) across active locations, cheapest first — the flat
    catalogue shown in the dedicated 'Buy Host' section."""
    active_locations = (
        await session.execute(select(Category.id).where(Category.kind == VPS, Category.is_active.is_(True)))
    ).scalars().all()
    if not active_locations:
        return []
    rows = (
        await session.execute(
            select(Product)
            .where(
                Product.kind == VPS,
                Product.is_active.is_(True),
                Product.category_id.in_(list(active_locations)),
            )
            .order_by(Product.price, Product.sort_order, Product.id)
        )
    ).scalars()
    return [p for p in rows if plan_type(p) == PTYPE_HOST]


async def has_host_plans(session: AsyncSession) -> bool:
    return bool(await host_plans(session))


async def get_location(session: AsyncSession, category_id: int, *, active_only: bool = True) -> Category | None:
    category = await session.get(Category, category_id)
    if category is None or category.kind != VPS or (active_only and not category.is_active):
        return None
    return category


async def get_plan(session: AsyncSession, product_id: int) -> tuple[Product, Category] | None:
    """An active plan in an active location (what users may see and buy)."""
    product = await session.get(Product, product_id)
    if product is None or product.kind != VPS or not product.is_active or product.category_id is None:
        return None
    category = await get_location(session, product.category_id)
    if category is None:
        return None
    return product, category


# =====================================================================================  servers


def _vps_services() -> Select[tuple[Service]]:
    return select(Service).where(Service.kind == VPS)


async def user_servers(
    session: AsyncSession, user_id: int, limit: int = 30, *, host: bool | None = None
) -> list[Service]:
    query = _vps_services().where(Service.user_id == user_id, Service.status != ServiceStatus.CANCELLED.value)
    if host is True:
        query = query.where(Service.host.has(), ~Service.vps.has())
    elif host is False:
        query = query.where(Service.vps.has())
    return list((await session.execute(query.order_by(Service.id.desc()).limit(limit))).scalars())


async def get_server(session: AsyncSession, service_id: int) -> Service | None:
    service = await session.get(Service, service_id)
    return service if service is not None and service.kind == VPS else None


async def get_own_server(session: AsyncSession, user_id: int, service_id: int) -> Service | None:
    """Never trust callback data: the service must exist, be a VPS and belong to this user."""
    service = await get_server(session, service_id)
    return service if service is not None and service.user_id == user_id else None


async def lock_server(session: AsyncSession, service_id: int) -> Service | None:
    service = (
        await session.execute(
            _vps_services()
            .where(Service.id == service_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if service is not None and service.vps is not None:
        await session.refresh(service.vps)
    if service is not None and service.host is not None:
        await session.refresh(service.host)
    return service


async def open_request(session: AsyncSession, service_id: int) -> VpsRequest | None:
    return (
        await session.execute(
            select(VpsRequest)
            .where(VpsRequest.service_id == service_id, VpsRequest.status.in_(OPEN_STATUSES))
            .order_by(VpsRequest.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def server_product(session: AsyncSession, service: Service) -> Product | None:
    return await session.get(Product, service.product_id) if service.product_id else None


# =====================================================================================  ordering


@dataclass
class Order:
    service: Service
    server: VpsServer
    product: Product
    category: Category
    quote: Quote
    result: CheckoutResult
    days: int


async def place_order(
    session: AsyncSession, app: App, *, user_id: int, product_id: int, os_version: str, code: str | None
) -> Order:
    """Charge the wallet and create a PENDING VPS service (+ VpsServer) for the admins to deliver.

    Raises VpsError (unavailable | sold_out | bad_os), DiscountError or InsufficientBalance. The caller
    must run this inside a savepoint so a failed checkout leaves nothing behind.
    """
    product = (
        await session.execute(
            select(Product).where(Product.id == product_id).with_for_update().execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if product is None or product.kind != VPS or not product.is_active or product.category_id is None:
        raise VpsError("unavailable")
    category = await get_location(session, product.category_id)
    if category is None:
        raise VpsError("unavailable")
    if not in_stock(product):
        raise VpsError("sold_out")
    allowed = [o["token"] for o in await plan_os_options(app, product)]
    if os_version not in allowed:
        raise VpsError("bad_os")
    quote = await quote_price(session, user_id=user_id, kind=ProductKind.VPS, base_price=product.price, code=code, app=app)
    result = await checkout(
        session,
        app,
        user_id=user_id,
        kind=ProductKind.VPS,
        quote=quote,
        title=f"خرید سرور مجازی {product.title} ({category.title})",
        product_id=product.id,
    )
    days = product.days or DEFAULT_DAYS
    service = await create_service(
        session,
        user_id=user_id,
        kind=ProductKind.VPS,
        title=fit(f"{product.title} - {category.title}", 128),
        price=quote.final_price,
        product_id=product.id,
        status=ServiceStatus.PENDING,
        expires_at=utcnow() + timedelta(days=days),
    )
    specs = dict(product.specs or {})
    specs.update(
        location=category.title,
        flag=category.icon or "",
        plan_title=product.title,
        period_days=days,
        base_price=product.price,
    )
    server = VpsServer(service_id=service.id, os_version=os_version, specs=specs)
    session.add(server)
    if product.stock is not None:
        product.stock -= 1
    result.invoice.service_id = service.id
    await session.flush()
    await session.refresh(service, ["vps"])
    return Order(service, server, product, category, quote, result, days)


async def place_host_order(
    session: AsyncSession, app: App, *, user_id: int, product_id: int, code: str | None
) -> Order:
    """Charge the wallet and create a PENDING hosting service (+ HostAccount) for the admins to deliver.

    Raises VpsError (unavailable | sold_out), DiscountError or InsufficientBalance. The caller
    must run this inside a savepoint so a failed checkout leaves nothing behind.
    """
    product = (
        await session.execute(
            select(Product).where(Product.id == product_id).with_for_update().execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if product is None or product.kind != VPS or not product.is_active or product.category_id is None:
        raise VpsError("unavailable")
    if plan_type(product) != PTYPE_HOST:
        raise VpsError("unavailable")
    category = await get_location(session, product.category_id)
    if category is None:
        raise VpsError("unavailable")
    if not in_stock(product):
        raise VpsError("sold_out")
    quote = await quote_price(session, user_id=user_id, kind=ProductKind.VPS, base_price=product.price, code=code, app=app)
    result = await checkout(
        session,
        app,
        user_id=user_id,
        kind=ProductKind.VPS,
        quote=quote,
        title=f"خرید هاست {product.title} ({category.title})",
        product_id=product.id,
    )
    days = product.days or DEFAULT_DAYS
    service = await create_service(
        session,
        user_id=user_id,
        kind=ProductKind.VPS,
        title=fit(f"{product.title} - {category.title}", 128),
        price=quote.final_price,
        product_id=product.id,
        status=ServiceStatus.PENDING,
        expires_at=utcnow() + timedelta(days=days),
    )
    specs = dict(product.specs or {})
    specs.update(
        location=category.title,
        flag=category.icon or "",
        plan_title=product.title,
        period_days=days,
        base_price=product.price,
    )
    host = HostAccount(service_id=service.id, specs=specs)
    session.add(host)
    if product.stock is not None:
        product.stock -= 1
    result.invoice.service_id = service.id
    await session.flush()
    await session.refresh(service, ["host"])
    return Order(service, host, product, category, quote, result, days)


# =====================================================================================  renewal


def renew_block_reason(service: Service) -> str | None:
    if service.status in (ServiceStatus.CANCELLED.value, ServiceStatus.FAILED.value):
        return "cancelled"
    if service.status == ServiceStatus.SUSPENDED.value:
        return "suspended"
    if service.status == ServiceStatus.PENDING.value or not is_delivered(service):
        return "pending"
    return None


@dataclass
class Renewal:
    service: Service
    quote: Quote
    result: CheckoutResult
    days: int
    was_expired: bool


async def renewal_terms(
    session: AsyncSession, *, user_id: int, service: Service, code: str | None, app: App | None = None
) -> tuple[Quote, int]:
    product = await server_product(session, service)
    quote = await quote_price(
        session, user_id=user_id, kind=ProductKind.VPS, base_price=renewal_price(product, service), code=code, app=app
    )
    return quote, renewal_days(product, service)


async def renew_server(
    session: AsyncSession, app: App, *, user_id: int, service_id: int, code: str | None
) -> Renewal:
    """Charge the wallet and extend the server by one period. Raises VpsError / DiscountError /
    InsufficientBalance (run inside a savepoint)."""
    service = await lock_server(session, service_id)
    if service is None or service.user_id != user_id:
        raise VpsError("not_found")
    reason = renew_block_reason(service)
    if reason:
        raise VpsError(reason)
    product = await server_product(session, service)
    quote, days = await renewal_terms(session, user_id=user_id, service=service, code=code)
    result = await checkout(
        session,
        app,
        user_id=user_id,
        kind=ProductKind.VPS,
        quote=quote,
        title=f"تمدید سرور مجازی #{service.id}",
        product_id=product.id if product else None,
        service_id=service.id,
        invoice_kind=InvoiceKind.RENEWAL,
    )
    now = utcnow()
    base = max(now, service.expires_at or now)
    service.expires_at = base + timedelta(days=days)
    was_expired = service.status == ServiceStatus.EXPIRED.value
    service.status = ServiceStatus.ACTIVE.value
    reset_reminders(service)
    await session.flush()
    return Renewal(service, quote, result, days, was_expired)


# =====================================================================================  delivery


async def deliver_server(
    session: AsyncSession,
    app: App,
    *,
    service_id: int,
    ip: str,
    port: int,
    username: str,
    password: str,
    note: str | None,
) -> Service:
    """Store the login info and activate the server. The period starts at delivery time.

    Raises VpsError: not_found | delivered | cancelled (two admins delivering at once: the second one
    waits for the row lock and then gets `delivered`)."""
    service = await lock_server(session, service_id)
    if service is None:
        raise VpsError("not_found")
    if service.status in (ServiceStatus.CANCELLED.value, ServiceStatus.FAILED.value):
        raise VpsError("cancelled")
    if service.status != ServiceStatus.PENDING.value or is_delivered(service):
        raise VpsError("delivered")
    server = service.vps
    if server is None:
        versions = await os_versions(app)
        server = VpsServer(service_id=service.id, os_version=versions[-1] if versions else "24.04", specs={})
        session.add(server)
    server.ip_address = ip
    server.ssh_port = port
    server.username = username
    server.password_enc = app.cipher.encrypt(password)
    server.admin_note = note or None
    product = await server_product(session, service)
    days = renewal_days(product, service)
    service.expires_at = utcnow() + timedelta(days=days)
    service.status = ServiceStatus.ACTIVE.value
    reset_reminders(service)
    await session.flush()
    await session.refresh(service, ["vps"])
    return service


# =====================================================================================  requests


async def create_request(
    session: AsyncSession,
    *,
    service_id: int,
    user_id: int,
    action: str,
    os_version: str | None = None,
    details: str | None = None,
    file_id: str | None = None,
) -> VpsRequest:
    """One open request per server: the service row is locked so two submissions cannot both pass."""
    if action not in ALL_ACTIONS:
        raise VpsError("bad_action")
    service = await lock_server(session, service_id)
    if service is None or service.user_id != user_id:
        raise VpsError("not_found")
    if service.status != ServiceStatus.ACTIVE.value or not is_delivered(service):
        raise VpsError("not_active")
    existing = await open_request(session, service_id)
    if existing is not None:
        raise OpenRequestExists(existing)
    request = VpsRequest(
        service_id=service_id,
        user_id=user_id,
        action=action,
        os_version=os_version,
        details=details,
        file_id=file_id,
        status=RequestStatus.PENDING.value,
    )
    session.add(request)
    await session.flush()
    return request


async def _reload_request(session: AsyncSession, request_id: int) -> VpsRequest | None:
    return (
        await session.execute(
            select(VpsRequest).where(VpsRequest.id == request_id).execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def cancel_request(session: AsyncSession, *, request_id: int, user_id: int) -> VpsRequest | None:
    """Withdraw a request while it is still pending (conditional update). None if not allowed."""
    changed = (
        await session.execute(
            update(VpsRequest)
            .where(
                VpsRequest.id == request_id,
                VpsRequest.user_id == user_id,
                VpsRequest.status == RequestStatus.PENDING.value,
            )
            .values(status=RequestStatus.CANCELLED.value, handled_at=utcnow())
            .returning(VpsRequest.id)
        )
    ).scalar_one_or_none()
    return await _reload_request(session, request_id) if changed else None


async def start_request(session: AsyncSession, *, request_id: int, admin_id: int) -> VpsRequest | None:
    changed = (
        await session.execute(
            update(VpsRequest)
            .where(VpsRequest.id == request_id, VpsRequest.status == RequestStatus.PENDING.value)
            .values(status=RequestStatus.IN_PROGRESS.value, handled_by=admin_id, handled_at=utcnow())
            .returning(VpsRequest.id)
        )
    ).scalar_one_or_none()
    return await _reload_request(session, request_id) if changed else None


async def finish_request(
    session: AsyncSession,
    app: App,
    *,
    request_id: int,
    admin_id: int,
    status: RequestStatus,
    note: str | None = None,
    password: str | None = None,
) -> VpsRequest | None:
    """Close an open request as DONE or REJECTED. A finished rebuild also stores the new OS version and
    password on the server. Returns None when the request is no longer open (another admin acted)."""
    if status not in (RequestStatus.DONE, RequestStatus.REJECTED):
        raise ValueError("status must be DONE or REJECTED")
    request = (
        await session.execute(
            select(VpsRequest)
            .where(VpsRequest.id == request_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if request is None or request.status not in OPEN_STATUSES:
        return None
    request.status = status.value
    request.handled_by = admin_id
    request.handled_at = utcnow()
    if note:
        template = T.NOTE_DONE if status == RequestStatus.DONE else T.NOTE_REJECTED
        request.admin_note = append_note(request.admin_note, template.format(text=note), app.config.tz)
    if status == RequestStatus.DONE and request.action == VpsAction.REBUILD.value:
        service = await lock_server(session, request.service_id)
        if service is not None and service.vps is not None:
            if request.os_version:
                service.vps.os_version = request.os_version
            if password:
                service.vps.password_enc = app.cipher.encrypt(password)
    await session.flush()
    return request


async def reply_request(
    session: AsyncSession, app: App, *, request_id: int, admin_id: int, text: str
) -> VpsRequest | None:
    request = (
        await session.execute(
            select(VpsRequest)
            .where(VpsRequest.id == request_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if request is None or request.status == RequestStatus.CANCELLED.value:
        return None
    request.admin_note = append_note(request.admin_note, text, app.config.tz)
    if request.status in OPEN_STATUSES:
        request.handled_by = admin_id
        request.handled_at = utcnow()
    await session.flush()
    return request


async def user_requests(session: AsyncSession, service_id: int, limit: int = 10) -> list[VpsRequest]:
    return list(
        (
            await session.execute(
                select(VpsRequest)
                .where(VpsRequest.service_id == service_id)
                .order_by(VpsRequest.id.desc())
                .limit(limit)
            )
        ).scalars()
    )


async def request_counts(session: AsyncSession) -> dict[str, int]:
    rows = (await session.execute(select(VpsRequest.status, func.count()).group_by(VpsRequest.status))).all()
    counts = {s.value: 0 for s in RequestStatus}
    counts.update({status: count for status, count in rows})
    return counts


# =====================================================================================  admin: servers


async def admin_counts(session: AsyncSession) -> dict[str, int]:
    locations = (
        await session.execute(
            select(func.count(), func.count().filter(Category.is_active.is_(True))).where(Category.kind == VPS)
        )
    ).one()
    plans = (
        await session.execute(
            select(func.count(), func.count().filter(Product.is_active.is_(True))).where(Product.kind == VPS)
        )
    ).one()
    statuses = dict(
        (
            await session.execute(
                select(Service.status, func.count()).where(Service.kind == VPS).group_by(Service.status)
            )
        ).all()
    )
    requests = await request_counts(session)
    return {
        "locations": locations[0],
        "locations_active": locations[1],
        "plans": plans[0],
        "plans_active": plans[1],
        "active": statuses.get(ServiceStatus.ACTIVE.value, 0),
        "pending": statuses.get(ServiceStatus.PENDING.value, 0),
        "expired": statuses.get(ServiceStatus.EXPIRED.value, 0),
        "requests": requests[RequestStatus.PENDING.value] + requests[RequestStatus.IN_PROGRESS.value],
    }


async def pending_orders(session: AsyncSession, limit: int = 30) -> list[Service]:
    return list(
        (
            await session.execute(
                _vps_services()
                .where(Service.status == ServiceStatus.PENDING.value)
                .order_by(Service.id)
                .limit(limit)
            )
        ).scalars()
    )


async def search_servers(session: AsyncSession, query: str, limit: int = 20) -> list[Service]:
    """'#173' -> server id; digits -> server id or user id; anything else -> IP, domain, or username."""
    text = query.strip()
    stmt = (
        _vps_services()
        .join(VpsServer, VpsServer.service_id == Service.id, isouter=True)
        .join(HostAccount, HostAccount.service_id == Service.id, isouter=True)
    )
    if text.startswith("#") and text[1:].isdigit():
        stmt = stmt.where(Service.id == int(text[1:]))
    elif text.isdigit():
        number = int(text)
        stmt = stmt.where(or_(Service.id == number, Service.user_id == number, VpsServer.ip_address.contains(text)))
    else:
        pattern = f"%{text.strip('[]')}%"
        stmt = stmt.where(
            or_(
                VpsServer.ip_address.ilike(pattern),
                HostAccount.domain.ilike(pattern),
                HostAccount.username.ilike(pattern),
            )
        )
    return list((await session.execute(stmt.order_by(Service.id.desc()).limit(limit))).scalars().unique())


async def set_server_status(session: AsyncSession, *, service_id: int, status: ServiceStatus) -> tuple[Service, bool]:
    service = await lock_server(session, service_id)
    if service is None:
        raise VpsError("not_found")
    if service.status == ServiceStatus.PENDING.value or not is_delivered(service):
        raise VpsError("not_delivered")
    if service.status == status.value:
        return service, False
    if status == ServiceStatus.ACTIVE and service.expires_at is not None and service.expires_at <= utcnow():
        raise VpsError("needs_extend")
    service.status = status.value
    await session.flush()
    return service, True


async def extend_server(session: AsyncSession, *, service_id: int, days: int) -> Service:
    service = await lock_server(session, service_id)
    if service is None:
        raise VpsError("not_found")
    if service.status == ServiceStatus.PENDING.value or not is_delivered(service):
        raise VpsError("not_delivered")
    now = utcnow()
    service.expires_at = max(now, service.expires_at or now) + timedelta(days=days)
    if service.status == ServiceStatus.EXPIRED.value:
        service.status = ServiceStatus.ACTIVE.value
    reset_reminders(service)
    await session.flush()
    return service


async def update_server_field(session: AsyncSession, app: App, *, service_id: int, key: str, value: Any) -> Service:
    service = await lock_server(session, service_id)
    if service is None:
        raise VpsError("not_found")
    if is_host_service(service):
        host = service.host
        assert host is not None
        if key == "password":
            host.password_enc = app.cipher.encrypt(str(value))
        elif key == "note":
            host.admin_note = value or None
        elif key == "domain":
            host.domain = value or None
        elif key in ("panel_url", "username"):
            setattr(host, key, value)
        else:
            raise ValueError(key)
        await session.flush()
        return service
    if service.vps is None:
        raise VpsError("not_found")
    server = service.vps
    if key == "password":
        server.password_enc = app.cipher.encrypt(str(value))
    elif key == "note":
        server.admin_note = value or None
    elif key in ("ip_address", "ssh_port", "username", "os_version"):
        setattr(server, key, value)
    else:
        raise ValueError(key)
    await session.flush()
    return service


async def refund_order(session: AsyncSession, *, service_id: int, admin_id: int) -> tuple[Service, Invoice | None]:
    """Cancel an undelivered order: money back to the wallet, stock back to the plan."""
    service = await lock_server(session, service_id)
    if service is None:
        raise VpsError("not_found")
    if service.status != ServiceStatus.PENDING.value or is_delivered(service):
        raise VpsError("not_pending")
    invoice = (
        await session.execute(
            select(Invoice)
            .where(
                Invoice.service_id == service.id,
                Invoice.kind == InvoiceKind.PURCHASE.value,
                Invoice.status == InvoiceStatus.PAID.value,
            )
            .order_by(Invoice.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    refund_invoice = None
    if invoice is not None and invoice.amount > 0:
        refund_invoice = await refund(session, invoice, reason="لغو سفارش سرور مجازی", admin_id=admin_id)
    if service.product_id:
        product = (
            await session.execute(select(Product).where(Product.id == service.product_id).with_for_update())
        ).scalar_one_or_none()
        if product is not None and product.stock is not None:
            product.stock += 1
    service.status = ServiceStatus.CANCELLED.value
    await session.flush()
    return service, refund_invoice


async def purchase_amount(session: AsyncSession, service_id: int) -> int:
    value = (
        await session.execute(
            select(Invoice.amount)
            .where(
                Invoice.service_id == service_id,
                Invoice.kind == InvoiceKind.PURCHASE.value,
                Invoice.status == InvoiceStatus.PAID.value,
            )
            .limit(1)
        )
    ).scalar_one_or_none()
    return int(value or 0)


# =====================================================================================  admin: catalogue


async def all_locations(session: AsyncSession) -> list[tuple[Category, int, int]]:
    """(location, plans, active plans) ordered for display."""
    categories = (
        await session.execute(select(Category).where(Category.kind == VPS).order_by(Category.sort_order, Category.id))
    ).scalars().all()
    counts = dict(
        (
            await session.execute(
                select(Product.category_id, func.count())
                .where(Product.kind == VPS)
                .group_by(Product.category_id)
            )
        ).all()
    )
    active = dict(
        (
            await session.execute(
                select(Product.category_id, func.count())
                .where(Product.kind == VPS, Product.is_active.is_(True))
                .group_by(Product.category_id)
            )
        ).all()
    )
    return [(c, counts.get(c.id, 0), active.get(c.id, 0)) for c in categories]


async def create_location(session: AsyncSession, *, title: str, icon: str | None, description: str | None) -> Category:
    top = (
        await session.execute(select(func.coalesce(func.max(Category.sort_order), 0)).where(Category.kind == VPS))
    ).scalar_one()
    category = Category(kind=VPS, title=title, icon=icon or None, description=description or "", sort_order=top + 1)
    session.add(category)
    await session.flush()
    return category


async def move_location(session: AsyncSession, category_id: int, direction: int) -> bool:
    """Swap the location with its neighbour (direction -1 = up, +1 = down); renumbers sort_order."""
    categories = list(
        (
            await session.execute(
                select(Category).where(Category.kind == VPS).order_by(Category.sort_order, Category.id).with_for_update()
            )
        ).scalars()
    )
    index = next((i for i, c in enumerate(categories) if c.id == category_id), None)
    if index is None:
        return False
    target = index + direction
    if not 0 <= target < len(categories):
        return False
    categories[index], categories[target] = categories[target], categories[index]
    for position, category in enumerate(categories, start=1):
        category.sort_order = position
    await session.flush()
    return True


async def location_plan_count(session: AsyncSession, category_id: int) -> int:
    return (
        await session.execute(select(func.count()).select_from(Product).where(Product.category_id == category_id))
    ).scalar_one()


async def delete_location(session: AsyncSession, category_id: int) -> int:
    """Delete an empty location. Returns 0 on success, otherwise the number of plans blocking it."""
    category = await get_location(session, category_id, active_only=False)
    if category is None:
        return -1
    plans = await location_plan_count(session, category_id)
    if plans:
        return plans
    await session.delete(category)
    await session.flush()
    return 0


async def admin_plans(session: AsyncSession, category_id: int = 0, *, only_host: bool | None = None) -> list[Product]:
    """VPS/host plans for the admin. only_host: None=all, True=host plans only, False=VPS plans only."""
    stmt = select(Product).where(Product.kind == VPS)
    if category_id:
        stmt = stmt.where(Product.category_id == category_id)
    rows = list((await session.execute(stmt.order_by(Product.category_id, Product.sort_order, Product.price, Product.id))).scalars())
    if only_host is True:
        return [p for p in rows if plan_type(p) == PTYPE_HOST]
    if only_host is False:
        return [p for p in rows if plan_type(p) != PTYPE_HOST]
    return rows


async def admin_host_plans(session: AsyncSession) -> list[Product]:
    """All web-hosting plans (any location), for the dedicated host-products admin section."""
    rows = list(
        (
            await session.execute(
                select(Product).where(Product.kind == VPS).order_by(Product.sort_order, Product.price, Product.id)
            )
        ).scalars()
    )
    return [p for p in rows if plan_type(p) == PTYPE_HOST]


async def get_admin_plan(session: AsyncSession, product_id: int) -> Product | None:
    product = await session.get(Product, product_id)
    return product if product is not None and product.kind == VPS else None


def plan_value(product: Product, key: str) -> Any:
    if key in PLAN_COLUMNS:
        return getattr(product, key)
    return (product.specs or {}).get(key)


def set_plan_value(product: Product, key: str, value: Any) -> None:
    if key in PLAN_COLUMNS:
        setattr(product, key, value)
    elif key in SPEC_KEYS:
        specs = dict(product.specs or {})
        if value in (None, ""):
            specs.pop(key, None)
        else:
            specs[key] = value
        product.specs = specs  # new dict so the JSON column is marked dirty
    else:
        raise ValueError(key)


async def create_plan(session: AsyncSession, values: dict[str, Any]) -> Product:
    top = (
        await session.execute(
            select(func.coalesce(func.max(Product.sort_order), 0)).where(
                Product.kind == VPS, Product.category_id == values.get("category_id")
            )
        )
    ).scalar_one()
    product = Product(kind=VPS, title=values["title"], price=values["price"], specs={}, sort_order=top + 1)
    for key, value in values.items():
        if key in PLAN_COLUMNS or key in SPEC_KEYS:
            set_plan_value(product, key, value)
    product.description = product.description or ""
    session.add(product)
    await session.flush()
    return product


async def duplicate_plan(session: AsyncSession, product_id: int) -> Product | None:
    source = await get_admin_plan(session, product_id)
    if source is None:
        return None
    copy = Product(
        kind=VPS,
        category_id=source.category_id,
        title=fit(source.title + T.PLAN_COPY_SUFFIX, 64),
        description=source.description,
        price=source.price,
        days=source.days,
        specs=dict(source.specs or {}),
        stock=source.stock,
        sort_order=source.sort_order + 1,
        is_active=False,
    )
    session.add(copy)
    await session.flush()
    return copy


async def plan_sales(session: AsyncSession, product_id: int) -> int:
    return (
        await session.execute(
            select(func.count()).select_from(Service).where(Service.kind == VPS, Service.product_id == product_id)
        )
    ).scalar_one()


async def server_requests(session: AsyncSession, service_id: int, limit: int = 15) -> list[VpsRequest]:
    return await user_requests(session, service_id, limit)


async def admin_request_list(
    session: AsyncSession, status: str, *, offset: int = 0, limit: int = 10
) -> list[VpsRequest]:
    order = VpsRequest.id if status in OPEN_STATUSES else VpsRequest.id.desc()
    return list(
        (
            await session.execute(
                select(VpsRequest).where(VpsRequest.status == status).order_by(order).offset(offset).limit(limit)
            )
        ).scalars()
    )


async def admin_server_list(session: AsyncSession, *, offset: int = 0, limit: int = 10) -> tuple[list[Service], int]:
    total = (await session.execute(select(func.count()).select_from(Service).where(Service.kind == VPS))).scalar_one()
    rows = (
        await session.execute(_vps_services().order_by(Service.id.desc()).offset(offset).limit(limit))
    ).scalars().all()
    return list(rows), total

