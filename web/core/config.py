"""Web-only settings for the SpeedShop storefront.

The site is part of the SpeedVipBot repository and shares the bot's database, Redis and encryption key.
Those shared values are NOT duplicated here — they are read from the bot's own `Settings`
(`app.config.get_settings`), so the website is configured by the very same `.env` the bot uses and runs
independently of the bot *process*: it can read the catalogue, take payments and provision panels on its
own. Only values that are specific to the website (session signing, OAuth providers, the public URL and
the extra web admins) live here, read from the environment / `.env` with a `WEB_` friendly prefix.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.config import Settings as BotSettings
from app.config import get_settings as get_bot_settings


class WebSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ---- web session signing (independent of the bot's SECRET_KEY) ----
    session_secret: str = Field(default="", validation_alias="WEB_SESSION_SECRET")
    session_days: int = Field(default=30, validation_alias="WEB_SESSION_DAYS")

    # ---- site ----
    site_url: str = Field(default="", validation_alias="SITE_URL")  # public base URL (OAuth redirects, Telegram widget)
    debug: bool = Field(default=False, validation_alias="WEB_DEBUG")

    # ---- auth providers (all optional) ----
    google_client_id: str = Field(default="", validation_alias="GOOGLE_CLIENT_ID")
    google_client_secret: str = Field(default="", validation_alias="GOOGLE_CLIENT_SECRET")
    # Telegram login reuses the bot's own token/username; these override only if set.
    telegram_bot_token_override: str = Field(default="", validation_alias="WEB_TELEGRAM_BOT_TOKEN")
    telegram_bot_username_override: str = Field(default="", validation_alias="WEB_TELEGRAM_BOT_USERNAME")

    # comma-separated emails or shared user-ids that are web admins (in addition to bot admins)
    site_admins: str = Field(default="", validation_alias="SITE_ADMINS")

    # ---- outgoing email (password reset, notifications); optional ----
    smtp_host: str = Field(default="", validation_alias="SMTP_HOST")
    smtp_port: int = Field(default=587, validation_alias="SMTP_PORT")
    smtp_user: str = Field(default="", validation_alias="SMTP_USER")
    smtp_password: str = Field(default="", validation_alias="SMTP_PASSWORD")
    smtp_from: str = Field(default="", validation_alias="SMTP_FROM")
    smtp_tls: bool = Field(default=True, validation_alias="SMTP_TLS")

    # ---- bot (shared) settings, loaded once ----
    @property
    def bot(self) -> BotSettings:
        return get_bot_settings()

    # ---- derived / shared ----
    def database_url(self) -> str:
        return self.bot.database_url.render_as_string(hide_password=False)

    def redis_url(self, db: int | None = None) -> str:
        return self.bot.redis_url(db)

    @property
    def redis_queue_db(self) -> int:
        return self.bot.redis_queue_db

    @property
    def secret_key(self) -> str:
        return self.bot.secret_key.get_secret_value()

    @property
    def effective_session_secret(self) -> str:
        # Fall back to a deterministic value derived from the bot's secret so a fresh install still works.
        return self.session_secret or (self.secret_key + "::web-session")

    @property
    def telegram_bot_token(self) -> str:
        return self.telegram_bot_token_override or self.bot.bot_token.get_secret_value()

    @property
    def telegram_bot_username(self) -> str:
        # Resolved lazily elsewhere (from the running bot's getMe) and cached in settings; override wins.
        return self.telegram_bot_username_override

    @property
    def google_enabled(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_bot_username)

    @property
    def smtp_enabled(self) -> bool:
        return bool(self.smtp_host and self.smtp_from)


@lru_cache(maxsize=1)
def get_settings() -> WebSettings:
    return WebSettings()  # type: ignore[call-arg]
