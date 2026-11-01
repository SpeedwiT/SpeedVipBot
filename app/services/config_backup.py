"""Settings backup: the bot's configuration as one JSON file, restorable on this bot or another one.

Unlike the full backup (the whole database), this file holds only how the bot is set up, so it can move a
shop's look and setup to a fresh installation without users, orders or money:

* every setting changed from its default (texts, button theme and colors, payments, limits, AI, QR, ...),
  optionally with the secrets (gateway keys, AI key, CubePay token) in plain form so they survive a
  different SECRET_KEY;
* every premium emoji (normal emoji -> custom emoji id; works on any bot);
* bank cards, force-join channels, tutorials and the admins added from the panel.

Restoring merges: settings are overwritten, emojis are added/updated, the other items are added when they
do not exist yet (nothing is deleted). Telegram file ids belong to one bot: from another bot's file the
QR background and tutorial media are skipped (tutorial texts are kept).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select

from app.core.context import App
from app.db.models import Admin, EmojiReplacement, ForceJoinChannel, PaymentCard, Setting, Tutorial
from app.services.settings import DEFAULTS, SECRET_KEYS, K

FORMAT = "speedvipbot-settings"
VERSION = 1
MAX_SIZE = 5 * 1024 * 1024

# Runtime state and ids that only mean something on the bot they come from.
NOT_EXPORTED = frozenset({
    K.BOT_LICENSE_CHECK, K.BOT_LICENSE_CLOCK, K.BOT_LOCK_REASON, K.BOT_LOCKED, K.BOT_REMOTE_LOCK,
    K.BOT_VENDOR_BOT, K.CREATOR_IDS, K.UPDATE_PENDING, K.BACKUP_LAST_AT, K.USD_RATE_AT, K.USD_RATE_MARKET,
    K.USD_RATE_SOURCES, K.VPN_CUSTOM_PANEL_ID, K.BOT_LICENSE_VERIFIED_AT, K.BOT_LICENSE_STATE,
    K.BOT_LICENSE_SERVERS, K.LICENSE_DETECTED_IP, K.LICENSE_PUBLIC_URL,
})
BOT_BOUND = frozenset({K.QR_BACKGROUND_FILE_ID})  # Telegram file ids: only on the same bot

SECTIONS = ("settings", "emojis", "cards", "force_join", "tutorials", "admins")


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
    }
    return json.dumps(data, ensure_ascii=False, indent=1, default=str).encode()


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
        await session.commit()
    app.invalidate_admins()
    await app.emoji.reload()
    return applied
