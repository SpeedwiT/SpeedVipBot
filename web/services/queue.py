"""Fallback: enqueue a delivery job onto the bot worker's shared arq queue (Redis db = redis_queue_db).

The site provisions panels itself (see `web.services.provision`); this queue is only a safety net, used
when in-process provisioning could not complete, so the bot worker can retry later if it is running."""

from __future__ import annotations

from arq import create_pool
from arq.connections import RedisSettings

from app.config import get_settings as get_bot_settings

_settings = get_bot_settings()


def _redis_settings() -> RedisSettings:
    pw = _settings.redis_password.get_secret_value() if _settings.redis_password else None
    return RedisSettings(
        host=_settings.redis_host, port=_settings.redis_port,
        password=pw, database=_settings.redis_queue_db,
    )


async def enqueue_vpn_delivery(service_id: int) -> None:
    pool = await create_pool(_redis_settings())
    try:
        await pool.enqueue_job("vpn_retry_delivery", service_id, attempt=1, _job_id=f"web-vpn-{service_id}")
    finally:
        await pool.aclose()
