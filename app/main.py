"""Bot process entry point: `python -m app.main`."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from aiogram.fsm.storage.redis import DefaultKeyBuilder, RedisStorage
from arq import create_pool
from redis.asyncio import Redis

from app.bot_setup import create_bot, create_dispatcher, set_commands
from app.config import get_settings
from app.core.context import build_app
from app.core.logging import setup_logging
from app.db.session import create_engine, create_session_factory
from app.services import botlicense, licserver, license_watch
from app.worker import redis_settings

logger = logging.getLogger(__name__)


async def main() -> None:
    config = get_settings()
    setup_logging(config.log_level)

    redis = Redis.from_url(config.redis_url(), **config.redis_kwargs())
    storage = RedisStorage(redis=redis, key_builder=DefaultKeyBuilder(with_destiny=True))
    engine = create_engine(config)
    queue = await create_pool(redis_settings(config))
    app = build_app(config, create_session_factory(engine), redis, queue)

    bot = create_bot(app)
    dp = create_dispatcher(app, storage)
    license_server = None
    watcher = None
    try:
        me = await bot.get_me()
        # Remember our own @username so the website's Telegram-login widget can use it (shared settings).
        if me.username:
            from app.services.settings import K as _K
            with contextlib.suppress(Exception):
                if (await app.settings.get(_K.BOT_USERNAME)) != me.username:
                    await app.settings.set(_K.BOT_USERNAME, me.username)
        license_server = await licserver.start(app, me.username or "")  # seller's bot only (binds a local port, fast)
        watcher = license_watch.start(app, bot)  # online license checks / the seller's public IP (background task)
        await bot.delete_webhook(drop_pending_updates=False)

        # Everything below used to run BEFORE polling, so a slow network call (license activation to an
        # unreachable server, up to tens of seconds) made the bot unresponsive right after start. Run it
        # in the background instead, so the bot answers the instant Telegram + the database are ready.
        async def _post_start() -> None:
            with contextlib.suppress(Exception):
                await botlicense.auto_activate(app, me.username)  # LICENSE_CODE from the installer
            with contextlib.suppress(Exception):
                await set_commands(bot, app)
            # If we just restarted because of an update, report the result to the admin who asked — so an
            # update always reports back (even though the process that started it is gone), with a changelog.
            with contextlib.suppress(Exception):
                from app.handlers.admin.updater import notify_finished
                await notify_finished(app, bot, me.username)

        startup_task = asyncio.create_task(_post_start())
        logger.info("Starting polling as @%s", me.username)
        try:
            await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
        finally:
            startup_task.cancel()
            with contextlib.suppress(Exception, asyncio.CancelledError):
                await startup_task
    finally:
        await license_watch.stop(watcher)
        if license_server is not None:
            await license_server.cleanup()
        await bot.session.close()
        await app.close()
        await queue.aclose()
        await storage.close()  # also closes the Redis connection pool
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
