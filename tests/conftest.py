"""Test fixtures: real PostgreSQL + Redis (local test instances), mocked Telegram.

Defaults expect PostgreSQL on 127.0.0.1:5433 (db vipbot_test, user/pass vipbot) and Redis on
127.0.0.1:6380; override with TEST_POSTGRES_* / TEST_REDIS_* environment variables.
"""

from __future__ import annotations

import os
from typing import Any

import base64

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


# Tests sign bot licenses with their own key; by default the bot runs as the seller's bot (licensed).
TEST_SIGNING_KEY = Ed25519PrivateKey.generate()
TEST_PRIVATE = _b64(
    TEST_SIGNING_KEY.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
)
TEST_PUBLIC = _b64(TEST_SIGNING_KEY.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))

os.environ.update(
    {
        "BOT_TOKEN": "123456789:AAEexampleTokenForTestsOnly0123456789",
        "ADMIN_IDS": "1000",
        "POSTGRES_HOST": os.getenv("TEST_POSTGRES_HOST", "127.0.0.1"),
        "POSTGRES_PORT": os.getenv("TEST_POSTGRES_PORT", "5433"),
        "POSTGRES_DB": os.getenv("TEST_POSTGRES_DB", "vipbot_test"),
        "POSTGRES_USER": os.getenv("TEST_POSTGRES_USER", "vipbot"),
        "POSTGRES_PASSWORD": os.getenv("TEST_POSTGRES_PASSWORD", "vipbot"),
        "REDIS_HOST": os.getenv("TEST_REDIS_HOST", "127.0.0.1"),
        "REDIS_PORT": os.getenv("TEST_REDIS_PORT", "6380"),
        "REDIS_DB": os.getenv("TEST_REDIS_DB", "15"),
        "SECRET_KEY": Fernet.generate_key().decode(),
        "OPENROUTER_API_KEY": "",
        "LICENSE_SIGNING_KEY": TEST_PRIVATE,
    }
)

import pytest  # noqa: E402
from aiogram.fsm.storage.memory import MemoryStorage  # noqa: E402
from redis.asyncio import Redis  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine  # noqa: E402

from app.bot_setup import create_bot, create_dispatcher  # noqa: E402
from app.config import Settings  # noqa: E402
from app.core.context import App, build_app  # noqa: E402
from app.db import models  # noqa: E402,F401
from app.db.base import Base  # noqa: E402
from app.db.session import create_session_factory  # noqa: E402
from tests.tg import MockSession, TgClient  # noqa: E402
from app.core import vendor  # noqa: E402

vendor.VENDOR_PUBLIC_KEY = TEST_PUBLIC

ADMIN_ID = 1000
USER_ID = 5001


class FakeQueue:
    """Records background jobs instead of sending them to Redis/arq."""

    def __init__(self) -> None:
        self.jobs: list[tuple[str, tuple[Any, ...], dict[str, Any]]] = []

    async def enqueue_job(self, function: str, *args: Any, **kwargs: Any) -> None:
        self.jobs.append((function, args, kwargs))


@pytest.fixture(scope="session")
def config() -> Settings:
    return Settings(_env_file=None)  # type: ignore[call-arg]


@pytest.fixture(scope="session")
async def engine(config: Settings):
    engine = create_async_engine(config.database_url)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture(scope="session")
async def redis(config: Settings):
    client = Redis.from_url(config.redis_url())
    yield client
    await client.aclose()


@pytest.fixture(autouse=True)
async def _clean(engine, redis):
    tables = ", ".join(f'"{t.name}"' for t in reversed(Base.metadata.sorted_tables))
    async with engine.begin() as conn:
        await conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    await redis.flushdb()
    yield


@pytest.fixture
def session_factory(engine):
    return create_session_factory(engine)


@pytest.fixture
async def session(session_factory):
    async with session_factory() as s:
        yield s


@pytest.fixture
def queue() -> FakeQueue:
    return FakeQueue()


@pytest.fixture
async def app(config: Settings, session_factory, redis, queue) -> App:
    application = build_app(config, session_factory, redis, queue)
    yield application
    await application.close()


@pytest.fixture
def mock_session() -> MockSession:
    return MockSession()


@pytest.fixture
def bot(app: App, mock_session: MockSession):
    return create_bot(app, session=mock_session)


@pytest.fixture
def dp(app: App):
    # Routers are module-level singletons and can be attached to one dispatcher at a time;
    # detach them from the previous test's dispatcher.
    from app.handlers import get_routers

    for router in get_routers():
        router._parent_router = None
    return create_dispatcher(app, MemoryStorage(), throttle=False, button_loading=False)


@pytest.fixture
def tg(dp, bot, mock_session) -> TgClient:
    """A regular user (id 5001) talking to the bot in a private chat."""
    return TgClient(dp, bot, mock_session, user_id=USER_ID, first_name="Ali", username="ali")


@pytest.fixture
def admin(tg: TgClient) -> TgClient:
    """The super admin (id 1000, from ADMIN_IDS)."""
    return tg.as_user(ADMIN_ID, first_name="Admin", username="boss")


async def refresh(session: AsyncSession, obj: Any) -> Any:
    await session.refresh(obj)
    return obj
