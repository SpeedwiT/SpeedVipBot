"""Website AI assistant (the floating "need help?" chat).

Reuses the bot's AI configuration and knowledge base, but calls the model directly (no aiogram Bot and no
tool loop): the web chat is advisory. When the visitor needs a human, they open a support ticket, which
the bot owner answers from Telegram (or the web admin answers on the site).
"""

from __future__ import annotations

import logging

from app.services.ai.assistant import system_prompt
from app.services.ai.client import AIError, AINotConfigured, OpenRouterClient
from app.services.ai.knowledge import build_knowledge
from app.services.settings import K

from web.runtime import get_app

logger = logging.getLogger("speedshop.aichat")

MAX_HISTORY = 8


async def available() -> bool:
    app = get_app()
    try:
        enabled = await app.settings.get(K.AI_ENABLED)
    except Exception:
        return False
    return bool(enabled)


async def chat(history: list[dict[str, str]], question: str, *, customer_name: str, customer_id: int) -> str | None:
    """Return the assistant's answer, or None when AI is not configured."""
    app = get_app()
    vendor_bot = str(await app.settings.get(K.BOT_VENDOR_BOT) or "")
    try:
        client = await OpenRouterClient.for_app(app, bot_username=vendor_bot or None)
    except AINotConfigured:
        return None
    knowledge = await build_knowledge(app)
    shop = await app.settings.get(K.SHOP_NAME)
    messages = [
        {"role": "system", "content": system_prompt(shop, knowledge, customer_name, customer_id)},
        *history[-MAX_HISTORY:],
        {"role": "user", "content": question},
    ]
    try:
        result = await client.complete(messages, tools=None, tool_choice="none")
    except AIError:
        logger.warning("web AI chat failed", exc_info=True)
        return "در حال حاضر دستیار هوشمند در دسترس نیست. لطفاً از طریق تیکت با پشتیبانی در ارتباط باشید."
    return (result.content or "").strip() or "متوجه نشدم، لطفاً سؤال را کامل‌تر بپرسید."
