"""Shared plumbing for the VPN panel API clients (Marzban, 3x-ui, Pasarguard).

* `request()` - one HTTP call with a 20 s timeout, the panel's `verify_ssl` option and every network /
  TLS failure turned into a short `PanelError` (never containing passwords or tokens).
* Auth cache - login tokens / session cookies are cached per panel at module level (keyed by panel id,
  URL, username and the encrypted secrets, so editing a panel invalidates its cache automatically).
* `BearerPanelClient` - common base of the FastAPI panels (Marzban, Pasarguard): `POST /api/admin/token`
  login, bearer / API-key auth, one automatic re-login on HTTP 401/403, FastAPI error messages.
* Conversions: unix seconds / milliseconds / ISO strings <-> aware UTC datetimes, relative -> absolute
  subscription URLs, status normalisation.
"""

from __future__ import annotations

import asyncio
import base64
import functools
import hashlib
import json
import logging
import re
import secrets
import string
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
UTC = timezone.utc
from typing import TYPE_CHECKING, Any
from urllib.parse import quote, urlsplit

import aiohttp

from app.services.panels.base import PanelClient, PanelError, PanelTimeout

if TYPE_CHECKING:
    from app.core.context import App
    from app.db.models import Panel

logger = logging.getLogger("app.services.panels")

REQUEST_TIMEOUT = 20.0  # seconds, whole request
CONNECT_TIMEOUT = 10.0
DEFAULT_AUTH_TTL = 30 * 60.0  # reuse a login this long when the panel does not say when it expires
MAX_AUTH_TTL = 12 * 3600.0
AUTH_MARGIN = 60.0  # refresh this many seconds before a token's own expiry

STATUSES = ("active", "disabled", "limited", "expired", "on_hold")
_STATUS_ALIASES = {"onhold": "on_hold", "on-hold": "on_hold", "hold": "on_hold", "depleted": "limited"}


# --------------------------------------------------------------------------------------------- options


def bool_option(options: Mapping[str, Any] | None, key: str, default: bool) -> bool:
    value = (options or {}).get(key, default)
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off", ""}
    return bool(value) if value is not None else default


def int_list(value: Any) -> list[int]:
    """[1, "2", " 3 "] -> [1, 2, 3]; invalid items are dropped, order kept, duplicates removed."""
    if value is None:
        return []
    if isinstance(value, (int, str)):
        value = [value]
    result: list[int] = []
    for item in value:
        try:
            number = int(str(item).strip())
        except (TypeError, ValueError):
            continue
        if number not in result:
            result.append(number)
    return result


def normalize_base_url(url: str) -> str:
    url = (url or "").strip()
    if url and "://" not in url:
        url = "https://" + url
    return url.rstrip("/")


def path_quote(value: str) -> str:
    """Quote one path segment (usernames / emails go into URLs)."""
    return quote(str(value), safe="")


# ------------------------------------------------------------------------------------------ conversions


def to_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def to_unix(value: datetime | None) -> int:
    """Aware/naive(UTC) datetime -> unix seconds; None -> 0 (the panels' "never")."""
    return 0 if value is None else int(to_utc(value).timestamp())


def to_ms(value: datetime | None) -> int:
    return 0 if value is None else int(to_utc(value).timestamp() * 1000)


def _safe_fromtimestamp(seconds: float) -> datetime | None:
    # Python datetime supports years 1..9999 (~253402300799 unix seconds).
    # Panels like Nova/3x-ui can store huge expiry timestamps (e.g. 999999+ days).
    if seconds <= 0 or seconds >= 253402300799:
        return None
    try:
        return datetime.fromtimestamp(seconds, UTC)
    except (ValueError, OverflowError, OSError):
        return None


def from_unix(value: Any) -> datetime | None:
    """Unix seconds (0 / None / negative = never) -> aware UTC datetime."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number <= 0:
        return None
    if number > 1e11:  # milliseconds slipped in
        number /= 1000
    return _safe_fromtimestamp(number)


def from_ms(value: Any) -> datetime | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return _safe_fromtimestamp(number / 1000)


def parse_datetime(value: Any) -> datetime | None:
    """ISO string (naive = UTC, trailing Z ok), unix seconds or ms -> aware UTC datetime; empty -> None."""
    if value in (None, "", 0):
        return None
    if isinstance(value, datetime):
        return to_utc(value)
    if isinstance(value, (int, float)):
        return from_unix(value)
    text = str(value).strip()
    if re.fullmatch(r"-?\d+(\.\d+)?", text):
        return from_unix(float(text))
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        return to_utc(datetime.fromisoformat(text))
    except ValueError:
        return None


def to_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def limit_or_none(value: Any) -> int | None:
    """Panel data limit (0 / None / negative = unlimited) -> bytes or None."""
    number = to_int(value, 0)
    return number if number > 0 else None


def normalize_status(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = _STATUS_ALIASES.get(text, text)
    return text if text in STATUSES else "disabled"


def absolute_url(url: Any, panel: Panel) -> str | None:
    """Subscription URL as the panel returned it -> absolute URL.

    Absolute URLs are kept. Relative ones (Marzban/Pasarguard without a URL prefix return
    `/sub/<token>`) are joined to the panel's public `sub_url`, or to `base_url` when it has none.
    """
    text = str(url or "").strip()
    if not text:
        return None
    if re.match(r"^[a-z][a-z0-9+.-]*://", text, re.I):
        return text
    if text.startswith("//"):
        return "https:" + text
    base = normalize_base_url(panel.sub_url or "") or normalize_base_url(panel.base_url)
    return f"{base}/{text.lstrip('/')}"


_CLIENT_SUB_ID = re.compile(r"^[a-z0-9]{16}$")  # 3x-ui subIds: 16 lowercase letters/digits


def strip_client_sub_id(url: str) -> str:
    """A Sub URL base without a client's subId at the end.

    Admins often paste one client's full subscription link (e.g. `https://d.com:2096/link/0sldi88t9ydpvisw`)
    as the base; the subId of every new client would then be appended after it. A base path is at least
    one segment (3x-ui's random `subPath` is one 16-char segment), so only a 16-char lowercase/digit
    segment after another segment is dropped."""
    value = (url or "").strip()
    try:
        parts = urlsplit(value)
    except ValueError:
        return value
    segments = [s for s in parts.path.split("/") if s]
    if len(segments) < 2 or not _CLIENT_SUB_ID.match(segments[-1]) or not any(c.isdigit() for c in segments[-1]):
        return value
    path = "/" + "/".join(segments[:-1]) + "/"
    return parts._replace(path=path, query="", fragment="").geturl()


def random_sub_id(length: int = 16) -> str:
    """Subscription id in 3x-ui's own style (lowercase letters and digits)."""
    alphabet = string.ascii_lowercase + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(length))


def jwt_expiry(token: str) -> float | None:
    """`exp` claim (unix seconds) of a JWT, without verifying it; None if absent / not a JWT."""
    parts = token.split(".")
    if len(parts) != 3:
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "=" * (-len(parts[1]) % 4)))
        exp = payload.get("exp")
        return float(exp) if exp else None
    except (ValueError, TypeError, AttributeError):
        return None


def auth_deadline(expires_at_unix: float | None = None, default_ttl: float = DEFAULT_AUTH_TTL) -> float:
    """Monotonic deadline until which a fresh login may be reused."""
    ttl = default_ttl
    if expires_at_unix:
        ttl = min(max(expires_at_unix - time.time() - AUTH_MARGIN, 0.0), MAX_AUTH_TTL)
    return time.monotonic() + ttl


# ------------------------------------------------------------------------------------------ auth cache


@dataclass
class AuthState:
    """A login the panel accepted: bearer token and/or session cookies (+ CSRF token for 3x-ui v3)."""

    token: str | None = None
    cookies: dict[str, str] = field(default_factory=dict)
    csrf: str | None = None
    expires_at: float = 0.0  # time.monotonic() deadline
    via_api_token: bool = False

    @property
    def valid(self) -> bool:
        return time.monotonic() < self.expires_at


_AUTH: dict[tuple[Any, ...], AuthState] = {}
_LOCKS: dict[tuple[Any, ...], asyncio.Lock] = {}
_FACTS: dict[tuple[Any, ...], dict[str, Any]] = {}


def auth_key(panel: Panel) -> tuple[Any, ...]:
    digest = hashlib.sha256(f"{panel.password_enc or ''}|{panel.api_token_enc or ''}".encode()).hexdigest()[:16]
    return (panel.type, panel.id, normalize_base_url(panel.base_url), panel.username or "", digest)


def cached_auth(key: tuple[Any, ...]) -> AuthState | None:
    state = _AUTH.get(key)
    return state if state is not None and state.valid else None


def store_auth(key: tuple[Any, ...], state: AuthState) -> None:
    _AUTH[key] = state


def drop_auth(key: tuple[Any, ...], state: AuthState | None = None) -> None:
    """Forget a login (only if it is still the given one, so a newer login by another task survives)."""
    if state is None or _AUTH.get(key) is state:
        _AUTH.pop(key, None)


def auth_lock(key: tuple[Any, ...]) -> asyncio.Lock:
    lock = _LOCKS.get(key)
    if lock is None:
        lock = _LOCKS[key] = asyncio.Lock()
    return lock


def panel_facts(key: tuple[Any, ...]) -> dict[str, Any]:
    """Per-panel facts learnt at runtime (e.g. which 3x-ui API generation it speaks)."""
    return _FACTS.setdefault(key, {})


def clear_cache() -> None:
    """Forget every cached login and detected fact (tests, or after editing panels in bulk)."""
    _AUTH.clear()
    _LOCKS.clear()
    _FACTS.clear()


# ------------------------------------------------------------------------------------------------ HTTP


@dataclass
class Response:
    method: str
    path: str  # path relative to the panel base URL (safe for logs: no host, no web base path)
    status: int
    body: bytes
    content_type: str
    location: str | None = None
    cookies: dict[str, str] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300

    @property
    def is_html(self) -> bool:
        return "html" in self.content_type or self.body.lstrip()[:1] == b"<"

    def text(self) -> str:
        return self.body.decode("utf-8", "replace")

    def json(self) -> Any:
        if not self.body.strip():
            raise PanelError(f"{self.method} {self.path}: empty response (HTTP {self.status})")
        try:
            return json.loads(self.body)
        except ValueError:
            hint = " (got an HTML page - check the panel URL / path)" if self.is_html else ""
            raise PanelError(f"{self.method} {self.path}: invalid JSON response (HTTP {self.status}){hint}") from None

    def json_or_none(self) -> Any:
        try:
            return json.loads(self.body) if self.body.strip() else None
        except ValueError:
            return None

    def detail(self) -> str:
        """Short human-readable error text from the body (FastAPI `detail`, 3x-ui `msg`, plain text)."""
        return error_detail(self.json_or_none()) or ("" if self.is_html else _shorten(self.text()))

    def error(self, action: str | None = None) -> PanelError:
        detail = self.detail()
        message = f"{action or f'{self.method} {self.path}'}: HTTP {self.status}"
        return PanelError(f"{message} - {detail}" if detail else message)


def _shorten(text: str, limit: int = 200) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def error_detail(payload: Any) -> str:
    if isinstance(payload, dict):
        detail = payload.get("detail", payload.get("msg", payload.get("message", payload.get("error"))))
        if isinstance(detail, list):  # FastAPI / pydantic validation errors
            parts = []
            for item in detail:
                if isinstance(item, dict):
                    loc = [str(p) for p in item.get("loc", []) if p not in ("body", "query", "path")]
                    msg = str(item.get("msg", "")).removeprefix("Value error, ")
                    parts.append(f"{'.'.join(loc)}: {msg}" if loc else msg)
                else:
                    parts.append(str(item))
            return _shorten("; ".join(parts), 300)
        if isinstance(detail, dict):
            return _shorten(json.dumps(detail, ensure_ascii=False))
        if detail not in (None, ""):
            return _shorten(str(detail))
    elif isinstance(payload, str):
        return _shorten(payload)
    return ""


async def request(
    app: App,
    panel: Panel,
    method: str,
    path: str,
    *,
    headers: Mapping[str, str] | None = None,
    params: Mapping[str, Any] | None = None,
    json_body: Any = None,
    form: Mapping[str, Any] | None = None,
    allow_redirects: bool = True,
    isolated: bool = False,
    timeout_s: float | None = None,
) -> Response:
    """One HTTP request to the panel (`path` is appended to `panel.base_url`).

    `isolated=True` sends it through a cookie-less session that shares the app's connection pool:
    3x-ui session cookies are then managed per panel by the client itself (the shared cookie jar would
    refuse cookies from IP-address hosts and mix up two panels on one host).
    """
    url = normalize_base_url(panel.base_url) + path
    ssl: bool = bool_option(panel.options, "verify_ssl", True)
    total = timeout_s or REQUEST_TIMEOUT
    timeout = aiohttp.ClientTimeout(total=total, connect=CONNECT_TIMEOUT)
    kwargs: dict[str, Any] = {
        "headers": dict(headers or {}),
        "params": {k: v for k, v in (params or {}).items() if v is not None} or None,
        "timeout": timeout,
        "ssl": ssl,
        "allow_redirects": allow_redirects,
    }
    if json_body is not None:
        kwargs["json"] = json_body
    elif form is not None:
        kwargs["data"] = dict(form)
    started = time.monotonic()
    session: aiohttp.ClientSession | None = None
    try:
        if isolated:
            session = aiohttp.ClientSession(
                connector=app.http.connector, connector_owner=False, cookie_jar=aiohttp.DummyCookieJar()
            )
        client = session or app.http
        async with client.request(method, url, **kwargs) as resp:
            body = await resp.read()
            result = Response(
                method=method,
                path=path.split("?")[0],
                status=resp.status,
                body=body,
                content_type=resp.headers.get("Content-Type", "").lower(),
                location=resp.headers.get("Location"),
                cookies={name: morsel.value for name, morsel in resp.cookies.items()},
            )
    except TimeoutError:
        raise PanelTimeout(f"{method} {path}: no response within {total:.0f}s") from None
    except (aiohttp.ClientConnectorCertificateError, aiohttp.ClientSSLError) as exc:
        raise PanelError(
            f"TLS error ({exc.__class__.__name__}); for a self-signed certificate turn SSL verification off"
        ) from None
    except aiohttp.ClientConnectorError as exc:
        host = urlsplit(url).netloc
        raise PanelError(f"cannot connect to {host}: {exc.os_error or exc}") from None
    except aiohttp.InvalidURL:
        raise PanelError("invalid panel URL") from None
    except aiohttp.ClientError as exc:
        raise PanelError(f"{method} {path}: {exc.__class__.__name__}: {_shorten(str(exc), 150)}") from None
    finally:
        if session is not None:
            await session.close()
    logger.debug(
        "panel #%s %s %s -> %s (%.0f ms)", panel.id, method, result.path, result.status,
        (time.monotonic() - started) * 1000,
    )
    return result


# ------------------------------------------------------------------------------------------ base client


CONTRACT_METHODS = (
    "test_connection", "create_user", "get_user", "renew_user", "delete_user",
    "system_status", "list_inbounds", "create_admin", "delete_admin",
)


def _guarded(name: str, func: Any) -> Any:
    """Turn a malformed-payload crash (KeyError, TypeError, ...) into a PanelError, as the contract promises."""

    @functools.wraps(func)
    async def wrapper(self: HttpPanelClient, *args: Any, **kwargs: Any) -> Any:
        try:
            return await func(self, *args, **kwargs)
        except PanelError:
            raise
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
            logger.warning("Panel #%s %s: unexpected response", self.panel.id, name, exc_info=True)
            raise PanelError(f"{name}: unexpected response from the panel ({exc.__class__.__name__})") from exc

    wrapper._panel_guarded = True  # type: ignore[attr-defined]
    return wrapper


class HttpPanelClient(PanelClient):
    """Helpers shared by every HTTP panel client."""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        for name in CONTRACT_METHODS:
            func = cls.__dict__.get(name)
            if func is not None and not getattr(func, "_panel_guarded", False):
                setattr(cls, name, _guarded(name, func))

    def __init__(self, panel: Panel, app: App) -> None:
        super().__init__(panel, app)
        self.key = auth_key(panel)
        self.options: dict[str, Any] = dict(panel.options or {})

    def _secret(self, value: str | None, what: str) -> str:
        try:
            return self.app.cipher.decrypt(value)
        except ValueError:
            raise PanelError(f"cannot decrypt the panel {what} (SECRET_KEY changed?)") from None

    @property
    def password(self) -> str:
        return self._secret(self.panel.password_enc, "password")

    @property
    def api_token(self) -> str:
        return self._secret(self.panel.api_token_enc, "API token").strip()

    def dashboard_url(self) -> str:
        path = str(self.options.get("dashboard_path") or "/dashboard/")
        return f"{normalize_base_url(self.panel.base_url)}/{path.strip('/')}/"

    async def _raw(self, method: str, path: str, **kwargs: Any) -> Response:
        return await request(self.app, self.panel, method, path, **kwargs)


class BearerPanelClient(HttpPanelClient):
    """FastAPI panels (Marzban, Pasarguard): `POST /api/admin/token` + `Authorization: Bearer`."""

    token_path = "/api/admin/token"

    def _api_token_headers(self, token: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {token}"}

    def _auth_headers(self, auth: AuthState) -> dict[str, str]:
        if auth.via_api_token:
            return self._api_token_headers(auth.token or "")
        return {"Authorization": f"Bearer {auth.token}"}

    async def _login(self) -> AuthState:
        username = self.panel.username or ""
        password = self.password
        if not username or not password:
            raise PanelError("panel username/password are not set")
        resp = await self._raw(
            "POST",
            self.token_path,
            form={"username": username, "password": password, "grant_type": "password"},
            headers={"Accept": "application/json"},
        )
        if resp.status in (401, 403):
            raise PanelError(f"login failed: {resp.detail() or 'wrong username or password'}")
        if resp.status == 404:
            raise PanelError("login endpoint not found (HTTP 404) - check the panel URL and type")
        if not resp.ok:
            raise resp.error("login")
        data = resp.json()
        token = data.get("access_token") if isinstance(data, dict) else None
        if not token:
            raise PanelError("login failed: the panel returned no access token")
        logger.info("Logged in to panel #%s (%s)", self.panel.id, self.panel.type)
        return AuthState(token=str(token), expires_at=auth_deadline(jwt_expiry(str(token))))

    async def _auth(self, *, refresh: bool = False, stale: AuthState | None = None) -> tuple[AuthState, bool]:
        """(auth, fresh). With `refresh`, the stale login is replaced by a new password login."""
        if not refresh:
            state = cached_auth(self.key)
            if state is not None:
                return state, False
        async with auth_lock(self.key):
            state = cached_auth(self.key)
            if state is not None and state is not stale:
                return state, False  # another task logged in meanwhile
            facts = panel_facts(self.key)
            api_token = self.api_token
            if api_token and not facts.get("api_token_rejected"):
                state = AuthState(token=api_token, via_api_token=True, expires_at=time.monotonic() + MAX_AUTH_TTL)
            else:
                state = await self._login()
            store_auth(self.key, state)
            return state, True

    async def _call(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: Mapping[str, Any] | None = None,
        timeout_s: float | None = None,
    ) -> Response:
        """Authenticated API call; on 401/403 with a reused login, logs in again and retries once."""
        auth, fresh = await self._auth()
        headers = {"Accept": "application/json", **self._auth_headers(auth)}
        resp = await self._raw(method, path, headers=headers, json_body=json_body, params=params, timeout_s=timeout_s)
        if resp.status in (401, 403) and (not fresh or (auth.via_api_token and resp.status == 401)):
            if auth.via_api_token and resp.status == 401:
                if not (self.panel.username and self.password):
                    raise PanelError("the panel rejected the API token (HTTP 401)")
                logger.warning("Panel #%s rejected its API token; falling back to password login", self.panel.id)
                panel_facts(self.key)["api_token_rejected"] = True
            drop_auth(self.key, auth)
            auth, _ = await self._auth(refresh=True, stale=auth)
            headers = {"Accept": "application/json", **self._auth_headers(auth)}
            resp = await self._raw(method, path, headers=headers, json_body=json_body, params=params, timeout_s=timeout_s)
        if resp.status == 401:
            drop_auth(self.key, auth)
            raise PanelError(f"{method} {path}: not authorised (HTTP 401) - {resp.detail() or 'login rejected'}")
        return resp

    def _expect(self, resp: Response, action: str, *ok: int) -> Any:
        """JSON body of a successful response, or a PanelError naming the action."""
        if resp.status == 403:
            raise PanelError(f"{action}: permission denied (HTTP 403) - {resp.detail() or 'admin lacks rights'}")
        if not (resp.status in ok if ok else resp.ok):
            raise resp.error(action)
        return resp.json_or_none() if resp.status == 204 else resp.json()
