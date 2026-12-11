"""Settings backup: the bot's configuration as one JSON file, restorable on this bot or another one.

Unlike the full backup (the whole database), this file holds only how the bot is set up, so it can move a
shop's look and setup to a fresh installation without users, orders or money:

* every setting changed from its default (texts, button theme and colors, payments, limits, AI, QR, ...),
  optionally with the secrets (gateway keys, AI key, CubePay token) in plain form so they survive a
  different SECRET_KEY;
* every premium emoji (normal emoji -> custom emoji id; works on any bot);
* bank cards, force-join channels, tutorials and the admins added from the panel;
* the shop's catalogue, one section per product kind (VPN, server, virtual service, domain,
  reseller), so a kind's plans can be copied to another bot on their own — each product
  carries its category with it, and VPN panels are a section of their own.

Restoring merges: settings are overwritten, emojis are added/updated, the other items are added when they
do not exist yet (nothing is deleted). Telegram file ids belong to one bot: from another bot's file the
QR background and tutorial media are skipped (tutorial texts are kept).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
UTC = timezone.utc
from typing import Any

from sqlalchemy import select

from app.core.context import App
from app.db.models import (
    Admin,
    Category,
    DomainTld,
    EmojiReplacement,
    ForceJoinChannel,
    Panel,
    PaymentCard,
    Product,
    Setting,
    Tutorial,
)
from app.services.settings import DEFAULTS, SECRET_KEYS, K

FORMAT = "speedvipbot-settings"
VERSION = 1
MAX_SIZE = 5 * 1024 * 1024

# Runtime state and ids that only mean something on the bot they come from.
NOT_EXPORTED = frozenset({
    K.BOT_LICENSE_CHECK, K.BOT_LICENSE_CLOCK, K.BOT_LOCK_REASON, K.BOT_LOCKED, K.BOT_REMOTE_LOCK,
    K.BOT_VENDOR_BOT, K.CREATOR_IDS, K.UPDATE_PENDING, K.UPDATE_NOTES, K.BACKUP_LAST_AT, K.USD_RATE_AT, K.USD_RATE_MARKET,
    K.USD_RATE_SOURCES, K.VPN_CUSTOM_PANEL_ID, K.BOT_LICENSE_VERIFIED_AT, K.BOT_LICENSE_STATE,
    K.BOT_LICENSE_SERVERS, K.LICENSE_DETECTED_IP, K.LICENSE_PUBLIC_URL,
    K.MANAGED_SITE_DOMAIN, K.MANAGED_SITE_STATE, K.MANAGED_SITE_SERVER_IP,
})
BOT_BOUND = frozenset({K.QR_BACKGROUND_FILE_ID})  # Telegram file ids: only on the same bot

# Catalogue kinds that have products worth copying between bots. A bot licence is issued by its
# own flow and has no catalogue entry, so it is not here.
CATALOG_KINDS = ("vpn", "vps", "virtual", "domain", "reseller")


def product_section(kind: str) -> str:
    return f"products_{kind}"


PRODUCT_SECTIONS = tuple(product_section(k) for k in CATALOG_KINDS)
SECTIONS = (
    "settings", "emojis", "cards", "force_join", "tutorials", "admins",
    "panels", *PRODUCT_SECTIONS, "tlds",
)


class ConfigBackupError(Exception):
    """reason: size | format | version"""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass
class Summary:
    counts: dict[str, int] = field(default_factory=dict)
    secrets: bool = False
    same_bot: bool = True
    created_at: str = ""


async def export(app: App, bot_id: int, *, with_secrets: bool, sections: set[str] | None = None) -> bytes:
    """`sections` limits which parts are included (None = all). "settings" maps to the settings block;
    "force_join" to the channels block; the rest match their key."""
    want = set(SECTIONS) if sections is None else set(sections)
    async with app.session_factory() as session:
        stored = {row.key for row in (await session.execute(select(Setting))).scalars()}
        emojis = list((await session.execute(select(EmojiReplacement).order_by(EmojiReplacement.id))).scalars())
        cards = list((await session.execute(select(PaymentCard).order_by(PaymentCard.sort_order, PaymentCard.id))).scalars())
        channels = list((await session.execute(select(ForceJoinChannel).order_by(ForceJoinChannel.id))).scalars())
        tutorials = list((await session.execute(select(Tutorial).order_by(Tutorial.sort_order, Tutorial.id))).scalars())
        admins = list((await session.execute(select(Admin))).scalars())
        panels = list((await session.execute(select(Panel).order_by(Panel.id))).scalars())
        categories = list((await session.execute(select(Category).order_by(Category.sort_order, Category.id))).scalars())
        products = list((await session.execute(select(Product).order_by(Product.sort_order, Product.id))).scalars())
        tlds = list((await session.execute(select(DomainTld).order_by(DomainTld.tld))).scalars())
    panel_names = {p.id: p.name for p in panels}
    by_id = {c.id: c for c in categories}
    settings: dict[str, Any] = {}
    if "settings" in want:
        for key in sorted(stored):
            if key not in DEFAULTS or key in NOT_EXPORTED or (key in SECRET_KEYS and not with_secrets):
                continue
            settings[key] = await app.settings.get(key)
    data = {
        "format": FORMAT,
        "version": VERSION,
        "created_at": datetime.now(UTC).isoformat(),
        "bot_id": bot_id,
        "secrets": with_secrets,
        "settings": settings,
        "emojis": [{"emoji": e.emoji, "custom_emoji_id": e.custom_emoji_id} for e in emojis] if "emojis" in want else [],
        "cards": [
            {"card_number": c.card_number, "holder_name": c.holder_name, "bank_name": c.bank_name,
             "is_active": c.is_active, "sort_order": c.sort_order}
            for c in cards
        ] if "cards" in want else [],
        "force_join": [
            {"chat_id": c.chat_id, "title": c.title, "invite_link": c.invite_link, "is_active": c.is_active}
            for c in channels
        ] if "force_join" in want else [],
        "tutorials": [
            {"title": t.title, "text": t.text, "media_type": t.media_type, "file_id": t.file_id,
             "sort_order": t.sort_order, "is_active": t.is_active}
            for t in tutorials
        ] if "tutorials" in want else [],
        "admins": [{"user_id": a.user_id} for a in admins] if "admins" in want else [],
        # A panel's password and API token are encrypted with this bot's SECRET_KEY, so they are
        # useless on another bot unless they travel in plain — which only happens with secrets on.
        "panels": [
            {
                "name": p.name, "type": p.type, "base_url": p.base_url, "username": p.username,
                "sub_url": p.sub_url, "options": p.options or {}, "is_active": p.is_active,
                **(
                    {"password": app.cipher.decrypt(p.password_enc),
                     "api_token": app.cipher.decrypt(p.api_token_enc)}
                    if with_secrets
                    else {}
                ),
            }
            for p in panels
        ] if "panels" in want else [],
        "tlds": [
            {"tld": d.tld, "register_price": d.register_price, "renew_price": d.renew_price,
             "is_active": d.is_active}
            for d in tlds
        ] if "tlds" in want else [],
        **{
            product_section(kind): [
                _product_dict(product, by_id.get(product.category_id), panel_names)
                for product in products
                if product.kind == kind
            ]
            if product_section(kind) in want
            else []
            for kind in CATALOG_KINDS
        },
    }
    return json.dumps(data, ensure_ascii=False, indent=1, default=str).encode()


def _product_dict(
    product: Product, category: Category | None, panel_names: dict[int, str]
) -> dict[str, Any]:
    """One product, with its category inlined so a kind's plans restore on their own.

    Ids mean nothing on another bot, so the category and the panel travel by name and are matched
    (or the category created) on restore. A category with no products is not carried: there would
    be nothing to sell in it."""
    data: dict[str, Any] = {
        "title": product.title,
        "description": product.description or "",
        "price": product.price,
        "price_usd": str(product.price_usd) if product.price_usd is not None else None,
        "data_gb": product.data_gb,
        "days": product.days,
        "user_limit": product.user_limit,
        "specs": product.specs or {},
        "stock": product.stock,
        "sort_order": product.sort_order,
        "is_active": product.is_active,
        "panel": panel_names.get(product.panel_id) if product.panel_id else None,
    }
    if category is not None:
        data["category"] = {
            "title": category.title,
            "description": category.description or "",
            "icon": category.icon,
            "panel": panel_names.get(category.panel_id) if category.panel_id else None,
            "test_enabled": category.test_enabled,
            "is_featured": category.is_featured,
            "sort_order": category.sort_order,
            "is_active": category.is_active,
        }
    return data


def parse(raw: bytes, bot_id: int) -> tuple[dict[str, Any], Summary]:
    if len(raw) > MAX_SIZE:
        raise ConfigBackupError("size")
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ConfigBackupError("format") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise ConfigBackupError("format")
    if int(data.get("version") or 0) > VERSION:
        raise ConfigBackupError("version")
    counts = {name: len(data.get(name) or {}) for name in SECTIONS}
    summary = Summary(counts, bool(data.get("secrets")), int(data.get("bot_id") or 0) == bot_id,
                      str(data.get("created_at") or ""))
    return data, summary


async def restore(app: App, data: dict[str, Any], bot_id: int) -> dict[str, int]:
    """Merge a parsed file into this bot. Returns how many items of each section were applied."""
    same_bot = int(data.get("bot_id") or 0) == bot_id
    applied = dict.fromkeys(SECTIONS, 0)
    for key, value in (data.get("settings") or {}).items():
        if key not in DEFAULTS or key in NOT_EXPORTED or (key in BOT_BOUND and not same_bot):
            continue
        await app.settings.set(key, value)
        applied["settings"] += 1
    for item in data.get("emojis") or []:
        emoji, custom_id = str(item.get("emoji") or ""), str(item.get("custom_emoji_id") or "")
        if emoji and custom_id:
            await app.emoji.upsert(emoji, custom_id)
            applied["emojis"] += 1
    async with app.session_factory() as session:
        existing_cards = {c.card_number for c in (await session.execute(select(PaymentCard))).scalars()}
        for item in data.get("cards") or []:
            number = str(item.get("card_number") or "")
            if number and number not in existing_cards and item.get("holder_name"):
                session.add(PaymentCard(card_number=number, holder_name=str(item["holder_name"])[:128],
                                        bank_name=item.get("bank_name"), is_active=bool(item.get("is_active", True)),
                                        sort_order=int(item.get("sort_order") or 0)))
                existing_cards.add(number)
                applied["cards"] += 1
        existing_chats = {c.chat_id for c in (await session.execute(select(ForceJoinChannel))).scalars()}
        for item in data.get("force_join") or []:
            chat_id = int(item.get("chat_id") or 0)
            if chat_id and chat_id not in existing_chats and item.get("invite_link"):
                session.add(ForceJoinChannel(chat_id=chat_id, title=str(item.get("title") or chat_id)[:128],
                                             invite_link=str(item["invite_link"])[:256],
                                             is_active=bool(item.get("is_active", True))))
                existing_chats.add(chat_id)
                applied["force_join"] += 1
        existing_titles = {t.title for t in (await session.execute(select(Tutorial))).scalars()}
        for item in data.get("tutorials") or []:
            title = str(item.get("title") or "")[:64]
            if not title or title in existing_titles:
                continue
            media = item.get("media_type") if same_bot else None
            session.add(Tutorial(title=title, text=str(item.get("text") or ""), media_type=media,
                                 file_id=item.get("file_id") if media else None,
                                 sort_order=int(item.get("sort_order") or 0), is_active=bool(item.get("is_active", True))))
            existing_titles.add(title)
            applied["tutorials"] += 1
        existing_admins = {a.user_id for a in (await session.execute(select(Admin))).scalars()}
        for item in data.get("admins") or []:
            user_id = int(item.get("user_id") or 0)
            if user_id and user_id not in existing_admins:
                session.add(Admin(user_id=user_id))
                existing_admins.add(user_id)
                applied["admins"] += 1
        await _restore_catalog(app, session, data, applied)
        await session.commit()
    app.invalidate_admins()
    await app.emoji.reload()
    return applied


# ---------------------------------------------------------------- catalogue


async def _restore_catalog(
    app: App, session: Any, data: dict[str, Any], applied: dict[str, int]
) -> None:
    """Add the panels, products and TLD prices the file carries.

    Matching is by name, because ids belong to the bot the file came from: a panel with the same
    name, a category of the same kind and title, or a product of the same kind and title is taken
    as the same thing and left untouched. Nothing is deleted or overwritten, so restoring the same
    file twice changes nothing the second time.
    """
    panels = {p.name: p for p in (await session.execute(select(Panel))).scalars()}
    for item in data.get("panels") or []:
        name = str(item.get("name") or "")[:64]
        if not name or name in panels:
            continue
        password = str(item.get("password") or "")
        panel = Panel(
            name=name,
            type=str(item.get("type") or "")[:16],
            base_url=str(item.get("base_url") or "")[:256],
            username=str(item.get("username") or "")[:128],
            password_enc=app.cipher.encrypt(password),
            api_token_enc=app.cipher.encrypt(str(item["api_token"])) if item.get("api_token") else None,
            sub_url=(str(item["sub_url"])[:256] if item.get("sub_url") else None),
            options=item.get("options") or {},
            # Without the password the panel cannot be reached, so it arrives switched off rather
            # than looking ready and failing on the first sale.
            is_active=bool(item.get("is_active", True)) and bool(password),
        )
        session.add(panel)
        panels[name] = panel
        applied["panels"] += 1
    await session.flush()

    categories = {
        (c.kind, c.title): c for c in (await session.execute(select(Category))).scalars()
    }
    products = {(p.kind, p.title) for p in (await session.execute(select(Product))).scalars()}
    for kind in CATALOG_KINDS:
        section = product_section(kind)
        for item in data.get(section) or []:
            title = str(item.get("title") or "")[:64]
            if not title or (kind, title) in products:
                continue
            category = await _category_for(session, categories, panels, kind, item.get("category"))
            panel = panels.get(str(item.get("panel") or ""))
            session.add(
                Product(
                    kind=kind,
                    category_id=category.id if category is not None else None,
                    title=title,
                    description=str(item.get("description") or ""),
                    price=int(item.get("price") or 0),
                    price_usd=_decimal(item.get("price_usd")),
                    data_gb=int(item.get("data_gb") or 0),
                    days=int(item.get("days") or 0),
                    user_limit=int(item.get("user_limit") or 0),
                    panel_id=panel.id if panel is not None else None,
                    specs=item.get("specs") or {},
                    stock=int(item["stock"]) if item.get("stock") is not None else None,
                    sort_order=int(item.get("sort_order") or 0),
                    is_active=bool(item.get("is_active", True)),
                )
            )
            products.add((kind, title))
            applied[section] += 1

    tlds = {d.tld for d in (await session.execute(select(DomainTld))).scalars()}
    for item in data.get("tlds") or []:
        tld = str(item.get("tld") or "").strip().lower()[:32]
        if not tld or tld in tlds:
            continue
        session.add(
            DomainTld(
                tld=tld,
                register_price=int(item.get("register_price") or 0),
                renew_price=int(item.get("renew_price") or 0),
                is_active=bool(item.get("is_active", True)),
            )
        )
        tlds.add(tld)
        applied["tlds"] += 1


async def _category_for(
    session: Any,
    categories: dict[tuple[str, str], Category],
    panels: dict[str, Panel],
    kind: str,
    raw: Any,
) -> Category | None:
    """The product's category on this bot: the one with the same kind and title, else a new one."""
    if not isinstance(raw, dict):
        return None
    title = str(raw.get("title") or "")[:64]
    if not title:
        return None
    found = categories.get((kind, title))
    if found is not None:
        return found
    panel = panels.get(str(raw.get("panel") or ""))
    category = Category(
        kind=kind,
        title=title,
        description=str(raw.get("description") or ""),
        icon=(str(raw["icon"])[:16] if raw.get("icon") else None),
        panel_id=panel.id if panel is not None else None,
        test_enabled=bool(raw.get("test_enabled", False)),
        is_featured=bool(raw.get("is_featured", False)),
        sort_order=int(raw.get("sort_order") or 0),
        is_active=bool(raw.get("is_active", True)),
    )
    session.add(category)
    await session.flush()
    categories[(kind, title)] = category
    return category


def _decimal(value: Any) -> Any:
    from decimal import Decimal, InvalidOperation

    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
