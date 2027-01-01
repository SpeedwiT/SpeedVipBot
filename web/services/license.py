"""Website licensing gate.

The website is a paid add-on. The seller turns it on per customer by flipping `site_enabled` on that
customer's bot license; the signed license check carries the flag to the customer bot, which stores it in
the shared `settings` table (`bot_site_enabled`). The website reads that flag here. Because it lives in the
database, the website stays correctly licensed even while the bot process is down — the flag only changes
when the bot receives a fresh signed answer. The seller's own bot (vendor mode, i.e. it holds the license
signing key) always has the website enabled.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.services.settings import K

from web.runtime import get_app


@dataclass
class SiteLicense:
    enabled: bool
    vendor: bool  # the seller's own site (always licensed)
    verified_at: int  # unix time the flag was last confirmed by a signed answer (0 = never)


async def status() -> SiteLicense:
    app = get_app()
    # The seller's own installation holds the license signing key and is always licensed.
    vendor = bool(app.config.license_signing_key and app.config.license_signing_key.get_secret_value())
    if vendor:
        raw = await app.settings.get(K.SITE_ENABLED)
        enabled = True if raw is None else bool(raw)
        return SiteLicense(enabled=enabled, vendor=True, verified_at=0)
    enabled = bool(await app.settings.get(K.BOT_SITE_ENABLED))
    verified_at = int(await app.settings.get(K.BOT_SITE_VERIFIED_AT) or 0)
    return SiteLicense(enabled=enabled, vendor=False, verified_at=verified_at)


async def is_enabled() -> bool:
    return (await status()).enabled
