"""The bot runtime, built for use *inside the website process*.

The website is independent of the bot process but reuses the bot's code. To provision panels, read
encrypted secrets and talk to the panel APIs, the site builds its own `App` (the bot's shared context)
from the same `.env`. This `App` has no Telegram bot and no arq queue attached — it is only used for the
service layer (panel clients, the cipher, settings and Redis). Delivery to the customer happens on the
website's own pages, not via Telegram, so `bot` is never needed here.
"""

from __future__ import annotations

from functools import lru_cache

from app.config import get_settings as get_bot_settings
from app.core.context import App, build_app

from web.db.session import Session, redis


@lru_cache(maxsize=1)
def get_app() -> App:
    """A process-wide bot `App` with no Telegram bot / queue, for the service layer."""
    return build_app(
        config=get_bot_settings(),
        session_factory=Session,
        redis=redis,
        queue=None,
    )
