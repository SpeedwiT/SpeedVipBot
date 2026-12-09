"""Write the KARA settings into the shared settings table.

The installer and the admin panel both use this, so the app, the bot and the website always
read the same values. Secrets (the SMS API key, the admin key) are stored encrypted by the
settings service — they are never written to a file and never printed.

Usage (inside the container):

    python -m app.tools.kara_setup --api-base https://kara.example.com \
        --sms-provider kavenegar --sms-api-key KEY --sms-sender 10008566

Every option is optional; an option that is not given is left as it is, unless --clear is used.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from typing import Any

from app.services.settings import K, SettingsService


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="app.tools.kara_setup", description="Set the KARA settings.")
    p.add_argument("--api-base", help="the public address of the KARA API")
    p.add_argument("--brand", help="the brand name in English")
    p.add_argument("--brand-fa", help="the brand name in Persian")
    p.add_argument("--support-phone", help="the support phone number")
    p.add_argument("--support-email", help="the support email address")
    p.add_argument("--telegram", help="the Telegram channel")
    p.add_argument("--instagram", help="the Instagram account")
    p.add_argument("--admin-users", help="comma-separated admin usernames")
    p.add_argument("--admin-password", help="the admin panel password (hashed before it is stored)")
    p.add_argument("--otp-enabled", choices=["yes", "no"], help="sign in with an SMS code")
    p.add_argument("--google-enabled", choices=["yes", "no"], help="sign in with Google")
    p.add_argument("--sms-provider", help="kavenegar | niazpak | melipayamak | smsir | console")
    p.add_argument("--sms-api-key", help="the SMS panel API key")
    p.add_argument("--sms-sender", help="the SMS sender number or id")
    p.add_argument("--sms-enabled", choices=["yes", "no"], help="turn the SMS service on")
    p.add_argument("--sms-events", help="the events that send an SMS, as a JSON object")
    p.add_argument("--license-price", type=int, help="the price of a bot license (Toman)")
    p.add_argument("--license-days", type=int, help="the length of one bot license (days)")
    p.add_argument("--seller-telegram", help="the seller's Telegram, for buying a new license")
    p.add_argument("--seller-phone", help="the seller's phone number")
    p.add_argument("--seller-email", help="the seller's email address")
    p.add_argument("--seller-site", help="the seller's website")
    p.add_argument("--seller-note", help="a note shown next to the seller's contact details")
    p.add_argument("--clear", action="append", default=[], help="the key of a setting to clear")
    return p.parse_args()


def _truthy(value: str | None) -> bool | None:
    if value is None:
        return None
    return value.strip().lower() in ("yes", "true", "1", "on")


def _collect(args: argparse.Namespace) -> dict[str, Any]:
    """The settings to write, taken from the arguments that were actually given."""
    values: dict[str, Any] = {}

    def put(key: str, value: Any) -> None:
        if value is not None:
            values[key] = value

    put(K.KARA_API_BASE, args.api_base)
    put(K.KARA_BRAND, args.brand)
    put(K.KARA_BRAND_FA, args.brand_fa)
    put(K.KARA_SUPPORT_PHONE, args.support_phone)
    put(K.KARA_SUPPORT_EMAIL, args.support_email)
    put(K.KARA_TELEGRAM, args.telegram)
    put(K.KARA_INSTAGRAM, args.instagram)
    put(K.KARA_ADMIN_USERS, args.admin_users)
    put(K.KARA_OTP_ENABLED, _truthy(args.otp_enabled))
    put(K.KARA_GOOGLE_ENABLED, _truthy(args.google_enabled))
    put(K.KARA_SMS_PROVIDER, args.sms_provider)
    put(K.KARA_SMS_API_KEY, args.sms_api_key)
    put(K.KARA_SMS_SENDER, args.sms_sender)
    put(K.KARA_SMS_ENABLED, _truthy(args.sms_enabled))

    if args.sms_events:
        try:
            events = json.loads(args.sms_events)
        except json.JSONDecodeError as exc:
            raise SystemExit(f"--sms-events is not valid JSON: {exc}") from exc
        if not isinstance(events, dict):
            raise SystemExit("--sms-events must be a JSON object.")
        values[K.KARA_SMS_EVENTS] = {str(k): bool(v) for k, v in events.items()}

    put(K.LICENSE_PRICE, args.license_price)
    put(K.LICENSE_DAYS, args.license_days)

    if any(v is not None for v in (args.seller_telegram, args.seller_phone, args.seller_email,
                                    args.seller_site, args.seller_note)):
        values[K.LICENSE_SELLER_CONTACT] = {
            "telegram": args.seller_telegram or "",
            "phone": args.seller_phone or "",
            "email": args.seller_email or "",
            "site": args.seller_site or "",
            "note": args.seller_note or "",
        }

    return values


async def main() -> int:
    args = _parse_args()
    values = _collect(args)

    if args.admin_password:
        from app.services.kara.auth import hash_password

        values[K.KARA_ADMIN_PASSWORD_HASH] = hash_password(args.admin_password)

    for key in args.clear:
        values[key] = ""

    if not values:
        print("Nothing to change.", file=sys.stderr)
        return 0

    from app.config import get_settings
    from app.core.context import build_app
    from app.db.session import create_engine, create_session_factory
    from redis.asyncio import Redis

    config = get_settings()
    engine = create_engine(config)
    session_factory = create_session_factory(engine)
    redis = Redis.from_url(config.redis_url(), **config.redis_kwargs())
    app = build_app(config=config, session_factory=session_factory, redis=redis, queue=None)
    service: SettingsService = app.settings
    changed: list[str] = []
    for key, value in values.items():
        try:
            await service.set(key, value)
        except KeyError:
            print(f"Unknown setting: {key}", file=sys.stderr)
            continue
        changed.append(key)

    print("The following settings were written:")
    for key in changed:
        # Never print the value of a secret.
        print(f"  - {key}")
    return 0


def run() -> None:
    raise SystemExit(asyncio.run(main()))


if __name__ == "__main__":
    run()
