"""Fixtures for the tests that need neither PostgreSQL nor Redis.

These live outside `tests/` on purpose: the session-wide conftest there trims the
database before every test, so a test that only exercises pure logic cannot live under
it. The CI job that runs the database-backed suite still runs everything in `tests/`.
"""

from __future__ import annotations

import os

from cryptography.fernet import Fernet

# The settings are read when a module is imported, and the router imports them, so the
# environment has to be in place before any test module is loaded.
os.environ.update(
    {
        "BOT_TOKEN": "123456789:AAEexampleTokenForTestsOnly0123456789",
        "ADMIN_IDS": "1000",
        "POSTGRES_HOST": "127.0.0.1",
        "POSTGRES_PORT": "5433",
        "POSTGRES_DB": "vipbot_test",
        "POSTGRES_USER": "vipbot",
        "POSTGRES_PASSWORD": "vipbot",
        "REDIS_HOST": "127.0.0.1",
        "REDIS_PORT": "6380",
        "REDIS_DB": "15",
        "SECRET_KEY": Fernet.generate_key().decode(),
        "OPENROUTER_API_KEY": "",
    }
)
