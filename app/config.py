"""Infrastructure settings, read from environment variables / `.env`.

Only deployment-level values live here (token, admins, database, Redis, secrets, AI key).
Business settings (prices, card numbers, payment gateways, force-join channels, premium emojis, ...)
are stored in the database and edited from the admin panel.
"""

from __future__ import annotations

import base64
import binascii
import re
from functools import lru_cache
from typing import Annotated, Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy import URL

_TOKEN_RE = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_ignore_empty=True,
        extra="ignore",
    )

    # ---- Telegram ----
    bot_token: SecretStr
    admin_ids: Annotated[frozenset[int], NoDecode]

    # ---- PostgreSQL ----
    postgres_host: str = "postgres"
    postgres_port: int = 5432
    postgres_db: str = "vipbot"
    postgres_user: str = "vipbot"
    postgres_password: SecretStr

    # ---- Redis ----
    redis_host: str = "redis"
    redis_port: int = 6379
    redis_password: SecretStr | None = None
    redis_db: int = 0  # FSM storage, cache, throttling
    redis_queue_db: int = 1  # background job queue (arq)

    # ---- Security ----
    # Fernet key used to encrypt secrets stored in the database (panel passwords, API tokens, ...).
    secret_key: SecretStr
    # Seller only: Ed25519 private key that signs bot license codes (see app.core.vendor). Customers leave it
    # empty; their bot then needs a license code to work.
    license_signing_key: SecretStr | None = None
    # Seller only: port of the license server inside the container (customers install from it) and the public
    # address customers use, e.g. http://203.0.113.5:8787 or https://license.example.com
    license_server_port: int = 8787
    license_public_url: str | None = None
    # Customer installations: the license code entered in the installer and the seller's license server
    # (written by the installer; the code can also be sent to the bot in Telegram).
    license_code: str | None = None
    license_server: str | None = None
    license_vendor_bot: str | None = None  # the seller's bot username (written by the installer)
    # Project source as seen in the container (read-only bind mount; packages and update checks use it)
    source_dir: str = "/app/source"
    control_dir: str = "/app/control"  # requests to the host updater (vipbot agent) and its status
    # True for a bot hosted on the seller's server (a managed tenant): it has no host agent of its own,
    # so host-level actions (restart, update) are routed to the provider instead of a local agent.
    managed: bool = False

    # ---- AI (OpenRouter, OpenAI-compatible API) ----
    openrouter_api_key: SecretStr | None = None
    ai_model: str = "openrouter/auto"
    ai_base_url: str = "https://openrouter.ai/api/v1"

    # ---- Misc ----
    # Optional custom Bot API server (e.g. a local telegram-bot-api), like http://telegram-bot-api:8081
    telegram_api_url: str | None = None
    timezone: str = "Asia/Tehran"
    # Backup files (bind-mounted to <install dir>/backups by docker-compose)
    backup_dir: str = "/app/backups"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @field_validator("bot_token")
    @classmethod
    def _check_token(cls, value: SecretStr) -> SecretStr:
        if not _TOKEN_RE.match(value.get_secret_value().strip()):
            raise ValueError("BOT_TOKEN is not a valid Telegram bot token (get one from @BotFather)")
        return SecretStr(value.get_secret_value().strip())

    @field_validator("admin_ids", mode="before")
    @classmethod
    def _parse_admin_ids(cls, value: object) -> frozenset[int]:
        if isinstance(value, (int, str)):
            parts = [p.strip() for p in str(value).split(",")]
        elif isinstance(value, (list, tuple, set, frozenset)):
            parts = [str(p).strip() for p in value]
        else:
            raise ValueError("ADMIN_IDS must be comma-separated numeric Telegram user IDs")
        ids: set[int] = set()
        for part in parts:
            if not part:
                continue
            if not part.isdigit() or int(part) <= 0:
                raise ValueError(f"ADMIN_IDS contains an invalid Telegram user ID: {part!r}")
            ids.add(int(part))
        if not ids:
            raise ValueError("ADMIN_IDS must contain at least one numeric Telegram user ID")
        return frozenset(ids)

    @field_validator("secret_key")
    @classmethod
    def _check_secret_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        try:
            decoded = base64.urlsafe_b64decode(raw.encode())
        except (binascii.Error, ValueError) as exc:
            raise ValueError("SECRET_KEY must be a Fernet key (32 url-safe base64-encoded bytes)") from exc
        if len(decoded) != 32:
            raise ValueError("SECRET_KEY must be a Fernet key (32 url-safe base64-encoded bytes)")
        return SecretStr(raw)

    @field_validator("timezone")
    @classmethod
    def _check_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"TIMEZONE {value!r} is not a valid IANA time zone") from exc
        return value

    @field_validator("ai_base_url")
    @classmethod
    def _strip_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @field_validator("log_level", mode="before")
    @classmethod
    def _upper_log_level(cls, value: object) -> object:
        return value.strip().upper() if isinstance(value, str) else value

    # ---- derived values ----

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )

    def redis_url(self, db: int | None = None) -> str:
        auth = ""
        if self.redis_password is not None:
            auth = ":" + quote(self.redis_password.get_secret_value(), safe="") + "@"
        return f"redis://{auth}{self.redis_host}:{self.redis_port}/{self.redis_db if db is None else db}"

    def redis_kwargs(self) -> dict:
        """Connection options that keep Redis responsive after the bot sits idle for hours.

        Without these, a TCP connection silently dropped by a NAT/firewall during idle isn't noticed
        until the kernel's long retransmit timeout — so the first message after idle could hang for
        minutes. `health_check_interval` pings a connection that has been idle before reusing it,
        `socket_keepalive` keeps the link alive, and the timeouts bound any hung read/connect."""
        return dict(
            health_check_interval=30,
            socket_keepalive=True,
            socket_timeout=15,
            socket_connect_timeout=10,
            retry_on_timeout=True,
        )

    @property
    def ai_enabled(self) -> bool:
        return self.openrouter_api_key is not None

    @property
    def bot_id(self) -> int:
        return int(self.bot_token.get_secret_value().split(":", 1)[0])

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    def is_super_admin(self, user_id: int | None) -> bool:
        """Admins listed in ADMIN_IDS. They always have full access (more admins can be added in the panel)."""
        return user_id is not None and user_id in self.admin_ids


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
