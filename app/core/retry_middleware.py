"""Retry middleware for the Telegram HTTP session.

The default aiogram session surfaces every transient network blip (a dropped TCP connection, a
bad gateway, a read timeout mid-call) as a ``TelegramNetworkError`` straight to the handler.
These are the errors the seller sees in the diagnostics journal as
``TelegramNetworkError: HTTP Client says - Request timeout error``; they almost always clear up
within a second or two because the panel/Telegram link to the container is unstable, not because
anything is actually broken.

This middleware re-runs the call a few times with a short exponential backoff before giving up,
so handlers almost never see those blips. The backoff is tight (0.3 → 0.6 → 1.2 s) so the user
keeps seeing instant responses on every other tap. Long-poll ``getUpdates`` is excluded —
aiogram's own polling loop already retries it, and sitting in a retry loop here would stall the
update dispatch.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING

from aiogram.client.session.middlewares.base import BaseRequestMiddleware, NextRequestMiddlewareType
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
    TelegramUnauthorizedError,
)

if TYPE_CHECKING:
    from aiogram import Bot
    from aiogram.methods import Response, TelegramMethod
    from aiogram.methods.base import TelegramType

logger = logging.getLogger(__name__)


class RetryRequestMiddleware(BaseRequestMiddleware):
    """Retry transient Telegram HTTP errors with a short exponential backoff."""

    #: Methods we never retry. ``getUpdates`` is driven by aiogram's long-poll loop (it has its
    #: own retry/backoff and holds the whole pipeline when it stalls); retrying it here would
    #: double-dispatch updates on the next real response. The rest are safe to retry.
    SKIP_RETRY_METHODS = frozenset({"getUpdates"})

    #: Delays between the 1st/2nd/3rd attempts (seconds). Short enough to keep the UI snappy
    #: when the network is only briefly flapping, and we give up if the network stays down.
    BACKOFFS = (0.3, 0.6, 1.2)

    async def __call__(
        self,
        make_request: NextRequestMiddlewareType[TelegramType],
        bot: Bot,
        method: TelegramMethod[TelegramType],
    ) -> Response[TelegramType]:
        if method.__class__.__name__ == "GetUpdates" or getattr(method, "__api_method__", "") in self.SKIP_RETRY_METHODS:
            return await make_request(bot, method)

        last_exc: BaseException | None = None
        for attempt, delay in enumerate((*self.BACKOFFS, None)):
            try:
                return await make_request(bot, method)
            except TelegramRetryAfter as exc:
                # Honour the server's own retry-after rather than our arbitrary backoff.
                last_exc = exc
                wait = max(0.5, float(getattr(exc, "retry_after", 1)))
                if delay is None or wait > 10:
                    raise
                logger.info("Telegram asked to retry after %ss (%s); honouring", wait, method.__class__.__name__)
                await asyncio.sleep(wait)
            except TelegramServerError as exc:
                # 5xx from Telegram ("bad gateway", "temporarily unavailable"). Retry.
                last_exc = exc
                if delay is None:
                    raise
                logger.warning("Telegram server error on %s (attempt %d/%d): %s — retrying in %.1fs",
                               method.__class__.__name__, attempt + 1, len(self.BACKOFFS) + 1, exc, delay)
                await asyncio.sleep(delay)
            except TelegramNetworkError as exc:
                # Network blip (timeout, connection reset, server disconnected). Retry.
                last_exc = exc
                if delay is None:
                    raise
                logger.warning("Telegram network blip on %s (attempt %d/%d): %s — retrying in %.1fs",
                               method.__class__.__name__, attempt + 1, len(self.BACKOFFS) + 1, exc, delay)
                await asyncio.sleep(delay)
            except (TelegramBadRequest, TelegramUnauthorizedError, TelegramForbiddenError, TelegramAPIError):
                # Real logic errors (chat not found, user blocked us, bad argument) — never retry.
                raise
        assert last_exc is not None
        raise last_exc


__all__ = ["RetryRequestMiddleware"]
