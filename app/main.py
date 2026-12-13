"""Bot process entry point: `python -m app.main` (polling or webhook, auto-detected)."""

from __future__ import annotations

import asyncio
import contextlib
import logging

from app.bot_setup import create_bot, create_dispatcher, set_commands
from app.config import get_settings
from app.core.context import build_app
from app.core.logging import setup_logging
from app.core.runtime import close_runtime, resolve_runtime
from app.services import botlicense, licserver, license_watch

logger = logging.getLogger(__name__)


async def main() -> None:
    config = get_settings()
    setup_logging(config.log_level)

    runtime = await resolve_runtime(config)
    app = build_app(config, runtime.session_factory, runtime.redis, runtime.queue)
    logger.info(
        "Runtime resolved: db=%s redis=%s mode=%s",
        runtime.db_backend,
        runtime.redis_backend,
        runtime.run_mode,
    )

    bot = create_bot(app)
    dp = create_dispatcher(app, runtime.storage)
    license_server = None
    watcher = None
    try:
        me = await bot.get_me()
        if me.username:
            from app.services.settings import K as _K

            with contextlib.suppress(Exception):
                if (await app.settings.get(_K.BOT_USERNAME)) != me.username:
                    await app.settings.set(_K.BOT_USERNAME, me.username)
        license_server = await licserver.start(app, me.username or "", bot=bot)
        watcher = license_watch.start(app, bot)
        await bot.delete_webhook(drop_pending_updates=False)

        async def _post_start() -> None:
            with contextlib.suppress(Exception):
                await botlicense.auto_activate(app, me.username)
            with contextlib.suppress(Exception):
                await set_commands(bot, app)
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
        await close_runtime(runtime)


if __name__ == "__main__":
    asyncio.run(main())
