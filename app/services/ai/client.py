"""OpenRouter client (OpenAI-compatible chat completions API).

    client = OpenRouterClient.from_app(app, bot_username="SpeedVipBot")
    result = await client.complete(messages, tools=TOOLS)
    result.content, result.tool_calls, result.usage

`POST {ai_base_url}/chat/completions` with `Authorization: Bearer <key>`, `HTTP-Referer:
https://t.me/<bot>` and `X-Title: SpeedVipBot`. 429 / 5xx answers and connection errors are retried
(2 retries with exponential backoff, honouring Retry-After); every failure ends in an `AIError`.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any

import aiohttp

from app.core.context import App
from app.services.settings import K

logger = logging.getLogger(__name__)

TIMEOUT = 60  # seconds per request
RETRIES = 2  # extra attempts after a 429 / 5xx / connection error
BACKOFF = 1.5  # seconds; doubled on every retry
MAX_RETRY_AFTER = 10.0
MAX_TOKENS = 1200
TITLE = "SpeedVipBot"


class AIError(Exception):
    """The AI provider could not produce an answer."""


class AINotConfigured(AIError):
    def __init__(self) -> None:
        super().__init__("OPENROUTER_API_KEY is not configured")


@dataclass
class AiSettings:
    """What the AI client uses: values set in the bot win over the .env ones."""

    api_key: str
    base_url: str
    model: str
    key_source: str  # "bot" | "env" | ""


async def ai_settings(app: App) -> AiSettings:
    key = str(await app.settings.get(K.AI_API_KEY) or "").strip()
    source = "bot" if key else ""
    if not key and app.config.openrouter_api_key is not None:
        key = app.config.openrouter_api_key.get_secret_value().strip()
        source = "env" if key else ""
    base_url = str(await app.settings.get(K.AI_BASE_URL) or "").strip() or app.config.ai_base_url
    model = str(await app.settings.get(K.AI_MODEL) or "").strip() or app.config.ai_model
    return AiSettings(api_key=key, base_url=base_url.rstrip("/"), model=model, key_source=source)


async def ai_configured(app: App) -> bool:
    return bool((await ai_settings(app)).api_key)


class AIHTTPError(AIError):
    def __init__(self, status: int, message: str, retry_after: float | None = None) -> None:
        super().__init__(f"HTTP {status}: {message}")
        self.status = status
        self.message = message
        self.retry_after = retry_after


class AITimeout(AIError):
    def __init__(self) -> None:
        super().__init__(f"no answer within {TIMEOUT} seconds")


class AIConnectionError(AIError):
    pass


class AIBadResponse(AIError):
    pass


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text as returned by the model

    def parsed(self) -> dict[str, Any]:
        """Arguments as a dict ({} when they are not valid JSON)."""
        try:
            value = json.loads(self.arguments or "{}")
        except (TypeError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def to_api(self) -> dict[str, Any]:
        return {"id": self.id, "type": "function", "function": {"name": self.name, "arguments": self.arguments}}


@dataclass
class Usage:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    requests: int = 0

    def add(self, raw: dict[str, Any] | None) -> None:
        self.requests += 1
        if not isinstance(raw, dict):
            return
        prompt = int(raw.get("prompt_tokens") or 0)
        completion = int(raw.get("completion_tokens") or 0)
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.total_tokens += int(raw.get("total_tokens") or (prompt + completion))


@dataclass
class ChatResult:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    model: str = ""
    finish_reason: str | None = None
    usage: dict[str, Any] = field(default_factory=dict)
    raw_message: dict[str, Any] = field(default_factory=dict)

    def assistant_message(self) -> dict[str, Any]:
        """The assistant turn to append before the tool results (OpenAI tool-calling protocol)."""
        message: dict[str, Any] = {"role": "assistant", "content": self.content or None}
        if self.tool_calls:
            message["tool_calls"] = [call.to_api() for call in self.tool_calls]
        if "reasoning_details" in self.raw_message:  # OpenRouter: keep reasoning across tool rounds
            message["reasoning_details"] = self.raw_message["reasoning_details"]
        return message


def _text_content(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):  # content parts
        parts = []
        for part in value:
            if isinstance(part, dict) and part.get("type") in (None, "text"):
                parts.append(str(part.get("text") or ""))
            elif isinstance(part, str):
                parts.append(part)
        return "".join(parts)
    return ""


def parse_response(data: Any) -> ChatResult:
    if not isinstance(data, dict):
        raise AIBadResponse("response is not a JSON object")
    if data.get("error"):
        error = data["error"]
        message = error.get("message") if isinstance(error, dict) else str(error)
        code = error.get("code") if isinstance(error, dict) else None
        raise AIHTTPError(int(code) if isinstance(code, int) else 502, str(message or "provider error"))
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        raise AIBadResponse("response has no choices")
    choice = choices[0]
    message = choice.get("message") or {}
    if not isinstance(message, dict):
        raise AIBadResponse("choice has no message")
    calls: list[ToolCall] = []
    for index, raw in enumerate(message.get("tool_calls") or []):
        if not isinstance(raw, dict):
            continue
        function = raw.get("function") or {}
        name = function.get("name")
        if not name:
            continue
        arguments = function.get("arguments")
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments or {}, ensure_ascii=False)
        calls.append(ToolCall(id=str(raw.get("id") or f"call_{index}"), name=str(name), arguments=arguments))
    return ChatResult(
        content=_text_content(message.get("content")).strip(),
        tool_calls=calls,
        model=str(data.get("model") or ""),
        finish_reason=choice.get("finish_reason"),
        usage=data.get("usage") or {},
        raw_message=message,
    )


def _error_message(body: str) -> str:
    try:
        data = json.loads(body)
    except ValueError:
        return body[:200] or "empty response"
    if isinstance(data, dict) and isinstance(data.get("error"), dict):
        return str(data["error"].get("message") or data["error"])[:200]
    return body[:200]


def _retry_after(response: aiohttp.ClientResponse) -> float | None:
    value = response.headers.get("Retry-After")
    try:
        return min(float(value), MAX_RETRY_AFTER) if value else None
    except ValueError:
        return None


class OpenRouterClient:
    def __init__(
        self,
        http: aiohttp.ClientSession,
        *,
        api_key: str,
        base_url: str,
        model: str,
        referer: str = "",
        title: str = TITLE,
        timeout: float = TIMEOUT,
        retries: int = RETRIES,
        backoff: float | None = None,
    ) -> None:
        if not api_key:
            raise AINotConfigured()
        self.http = http
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.referer = referer
        self.title = title
        self.timeout = timeout
        self.retries = retries
        self.backoff = BACKOFF if backoff is None else backoff

    @classmethod
    def from_app(cls, app: App, *, bot_username: str | None = None) -> OpenRouterClient:
        key = app.config.openrouter_api_key
        if key is None or not key.get_secret_value().strip():
            raise AINotConfigured()
        referer = f"https://t.me/{bot_username}" if bot_username else "https://t.me"
        return cls(
            app.http,
            api_key=key.get_secret_value().strip(),
            base_url=app.config.ai_base_url,
            model=app.config.ai_model,
            referer=referer,
        )

    @classmethod
    async def for_app(cls, app: App, *, bot_username: str | None = None) -> OpenRouterClient:
        """Client with the settings made in the bot (falling back to .env)."""
        settings = await ai_settings(app)
        if not settings.api_key:
            raise AINotConfigured()
        referer = f"https://t.me/{bot_username}" if bot_username else "https://t.me"
        return cls(app.http, api_key=settings.api_key, base_url=settings.base_url, model=settings.model, referer=referer)

    async def check_key(self) -> None:
        """Cheap check of the key and address (`GET /models`, no tokens used). Raises AIError."""
        try:
            async with self.http.get(
                f"{self.base_url}/models", headers=self._headers(), timeout=aiohttp.ClientTimeout(total=20)
            ) as response:
                text = await response.text()
                if response.status >= 400:
                    raise AIHTTPError(response.status, _error_message(text))
        except TimeoutError as exc:
            raise AITimeout() from exc
        except aiohttp.ClientError as exc:
            raise AIConnectionError(str(exc) or exc.__class__.__name__) from exc

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": self.referer,
            "X-Title": self.title,
        }

    async def complete(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str = "auto",
        max_tokens: int = MAX_TOKENS,
    ) -> ChatResult:
        body: dict[str, Any] = {"model": self.model, "messages": messages, "max_tokens": max_tokens}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = tool_choice
        url = f"{self.base_url}/chat/completions"
        last_error: AIError | None = None
        for attempt in range(self.retries + 1):
            if attempt:
                delay = self.backoff * (2 ** (attempt - 1))
                if isinstance(last_error, AIHTTPError) and last_error.retry_after:
                    delay = max(delay, last_error.retry_after)
                await asyncio.sleep(delay)
            try:
                async with self.http.post(
                    url, json=body, headers=self._headers(), timeout=aiohttp.ClientTimeout(total=self.timeout)
                ) as response:
                    text = await response.text()
                    if response.status == 429 or response.status >= 500:
                        last_error = AIHTTPError(response.status, _error_message(text), _retry_after(response))
                        logger.warning("OpenRouter %s (attempt %s): %s", response.status, attempt + 1, last_error.message)
                        continue
                    if response.status >= 400:
                        raise AIHTTPError(response.status, _error_message(text))
                    try:
                        data = json.loads(text)
                    except ValueError as exc:
                        raise AIBadResponse("response is not JSON") from exc
                    return parse_response(data)
            except TimeoutError as exc:
                raise AITimeout() from exc
            except aiohttp.ClientError as exc:
                last_error = AIConnectionError(str(exc) or exc.__class__.__name__)
                logger.warning("OpenRouter connection error (attempt %s): %s", attempt + 1, exc)
                continue
        assert last_error is not None
        raise last_error


__all__ = [
    "AIBadResponse",
    "AIConnectionError",
    "AIError",
    "AIHTTPError",
    "AINotConfigured",
    "AITimeout",
    "AiSettings",
    "ChatResult",
    "OpenRouterClient",
    "ToolCall",
    "Usage",
    "ai_configured",
    "ai_settings",
    "parse_response",
]
