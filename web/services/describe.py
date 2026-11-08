"""Generate a product description with the bot's AI (OpenRouter) — the website's «smart» descriptions.

Reuses the bot's configured AI key (no extra setup). Returns None when AI is not configured, so the
caller can fall back to the deterministic `store.blurb`.
"""

from __future__ import annotations

import logging

from app.services.ai.client import AIError, AINotConfigured, OpenRouterClient
from app.services.settings import K

from web.runtime import get_app
from web.services import store

logger = logging.getLogger("speedshop.describe")


def _facts(product) -> str:
    specs = getattr(product, "specs", None) or {}
    bits = [f"type={product.kind}", f"title={product.title}"]
    for key in ("country", "location", "datacenter", "cpu", "ram", "disk", "bandwidth", "number_app"):
        if specs.get(key):
            bits.append(f"{key}={specs[key]}")
    if getattr(product, "data_gb", 0):
        bits.append(f"data_gb={product.data_gb}")
    if getattr(product, "days", 0):
        bits.append(f"days={product.days}")
    if getattr(product, "user_limit", 0):
        bits.append(f"concurrent={product.user_limit}")
    if getattr(product, "price", 0):
        bits.append(f"price_toman={product.price}")
    return ", ".join(bits)


async def describe_product(product, lang: str = "fa") -> str | None:
    """A short, appealing 1–2 sentence product description. None if AI is not configured/failed."""
    app = get_app()
    vendor_bot = str(await app.settings.get(K.BOT_VENDOR_BOT) or "")
    try:
        client = await OpenRouterClient.for_app(app, bot_username=vendor_bot or None)
    except AINotConfigured:
        return None
    language = "Persian (Farsi)" if lang == "fa" else "English"
    system = (
        "You write concise, appealing e-commerce product descriptions for a hosting/VPN/servers shop. "
        f"Write in {language}. 1 to 2 short sentences, no emojis, no markdown, no price repetition, "
        "accurate to the given facts, friendly and professional. Return only the description text."
    )
    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"Product facts: {_facts(product)}\nWrite the description."},
    ]
    try:
        result = await client.complete(messages, tools=None, tool_choice="none")
    except AIError:
        logger.warning("AI describe failed", exc_info=True)
        return None
    text = (result.content or "").strip().strip('"').strip()
    return text[:600] or None


async def describe_or_blurb(product, lang: str = "fa") -> str:
    """AI description when available, else the deterministic spec-based blurb (never empty)."""
    return (await describe_product(product, lang)) or store.blurb(product, lang)
