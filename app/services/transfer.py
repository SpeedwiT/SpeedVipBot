"""Bot ownership transfer: the current owner hands the bot to another person, who becomes the admin,
while the old owner becomes a normal user.

Flow: the owner generates a one-time code (OWN-XXXXXX). The new person opens the bot and sends the
code; after they confirm, they are promoted (Admin table) and set as the owner, and the old owner is
demoted (added to BOT_DEMOTED, which app.is_admin() excludes). The old owner is demoted only AFTER the
new owner claims the code, so a wrong id can never lock the bot out. The demotion lives in the bot's
own database, so it survives restarts and (for hosted bots) re-provisioning.
"""

from __future__ import annotations

import secrets
import time

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.context import App
from app.db.models import Admin
from app.services.settings import K

PREFIX = "OWN-"
CODE_LEN = 6
TTL = 1800  # a pending transfer is valid for 30 minutes
_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"  # no ambiguous chars


def make_code() -> str:
    return PREFIX + "".join(secrets.choice(_ALPHABET) for _ in range(CODE_LEN))


def normalize_code(text: str | None) -> str | None:
    value = (text or "").strip().upper()
    if value.startswith(PREFIX) and len(value) == len(PREFIX) + CODE_LEN:
        return value
    return None


async def owner_id(app: App) -> int | None:
    """The current owner: BOT_OWNER if set, else the lowest .env super admin."""
    stored = int(await app.settings.get(K.BOT_OWNER) or 0)
    if stored:
        return stored
    return min(app.config.admin_ids) if app.config.admin_ids else None


async def is_owner(app: App, user_id: int | None) -> bool:
    return user_id is not None and user_id == await owner_id(app)


async def start(app: App, owner: int) -> str:
    code = make_code()
    await app.settings.set(K.BOT_TRANSFER, {"code": code, "from": int(owner), "at": int(time.time())})
    return code


async def cancel(app: App) -> None:
    await app.settings.set(K.BOT_TRANSFER, {})


async def pending(app: App) -> dict | None:
    data = await app.settings.get(K.BOT_TRANSFER) or {}
    if not isinstance(data, dict) or not data.get("code"):
        return None
    if int(time.time()) - int(data.get("at") or 0) > TTL:
        await app.settings.set(K.BOT_TRANSFER, {})
        return None
    return data


async def match(app: App, text: str | None, claimer_id: int) -> dict | None:
    """The pending transfer if `text` is its code and the claimer is not the initiator; else None."""
    code = normalize_code(text)
    if not code:
        return None
    data = await pending(app)
    if not data or data.get("code") != code:
        return None
    if int(data.get("from") or 0) == int(claimer_id):
        return None  # cannot transfer to yourself
    return data


async def finalize(app: App, session: AsyncSession, *, new_owner: int, old_owner: int) -> None:
    """Promote new_owner to admin/owner and demote old_owner to a normal user."""
    new_owner, old_owner = int(new_owner), int(old_owner)
    # Promote the new owner (idempotent) and make sure they are never on the demoted list.
    await session.execute(
        pg_insert(Admin).values(user_id=new_owner, added_by=old_owner).on_conflict_do_nothing(index_elements=[Admin.user_id])
    )
    # Demote the old owner: drop any Admin row and exclude them (covers .env super admins too).
    await session.execute(delete(Admin).where(Admin.user_id == old_owner))
    await session.commit()

    demoted = {int(x) for x in (await app.settings.get(K.BOT_DEMOTED) or [])}
    demoted.discard(new_owner)  # the new owner is never excluded
    if old_owner in app.config.admin_ids:
        demoted.add(old_owner)  # a .env super admin: only the exclusion list can demote them
    else:
        demoted.discard(old_owner)  # was only a panel admin; the deleted row is enough
    await app.settings.set(K.BOT_DEMOTED, sorted(demoted))
    await app.settings.set(K.BOT_OWNER, new_owner)
    await app.settings.set(K.BOT_TRANSFER, {})
    app.invalidate_admins()
