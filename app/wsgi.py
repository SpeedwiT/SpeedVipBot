"""WSGI application engine for Phusion Passenger / CloudLinux Python Selector / DirectAdmin.

For CloudLinux cPanel "Setup Python App", set:
  - Application startup file: `app/wsgi.py`
  - Application Entry point:  `application`

This avoids CloudLinux overwriting `passenger_wsgi.py` with a self-importing `imp.load_source` loop.
"""

from __future__ import annotations

import atexit
import asyncio
import json
import os
import sys
import threading
from http import HTTPStatus
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class _RuntimeBridge:
    """Holds one persistent asyncio loop thread + initialized HostApplication across WSGI requests."""

    def __init__(self, root: Path | None = None) -> None:
        self._root = root
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._host: Any = None
        self._init_error: str | None = None

    @property
    def root(self) -> Path:
        return self._root or ROOT

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        if self._loop is not None and not self._loop.is_closed():
            return self._loop
        loop = asyncio.new_event_loop()
        ready = threading.Event()

        def _runner() -> None:
            asyncio.set_event_loop(loop)
            ready.set()
            loop.run_forever()

        thread = threading.Thread(target=_runner, name="speedit-wsgi-loop", daemon=True)
        thread.start()
        ready.wait(timeout=10)
        self._loop = loop
        self._thread = thread
        return loop

    def _ensure_host(self) -> tuple[asyncio.AbstractEventLoop, Any | None, str | None]:
        with self._lock:
            loop = self._ensure_loop()
            if self._host is not None or self._init_error is not None:
                return loop, self._host, self._init_error
            app_dir = self.root
            os.chdir(app_dir)
            env_file = app_dir / ".env"
            if not env_file.is_file() and not os.getenv("BOT_TOKEN"):
                return loop, None, "SETUP_REQUIRED"
            try:
                from app.config import get_settings
                from app.core.logging import setup_logging
                from app.web_host import startup_host

                cfg = get_settings()
                setup_logging(cfg.log_level)
                fut = asyncio.run_coroutine_threadsafe(startup_host(cfg, sync_webhook=True), loop)
                self._host = fut.result(timeout=30)
            except Exception as exc:
                self._init_error = f"{type(exc).__name__}: {exc}"
            return loop, self._host, self._init_error

    def dispatch(self, environ: dict[str, Any]) -> tuple[int, list[tuple[str, str]], bytes]:
        method = str(environ.get("REQUEST_METHOD") or "GET").upper()
        path = str(environ.get("PATH_INFO") or "/")
        query = str(environ.get("QUERY_STRING") or "")
        scheme = str(environ.get("wsgi.url_scheme") or environ.get("HTTP_X_FORWARDED_PROTO") or "https")
        host_hdr = str(environ.get("HTTP_HOST") or environ.get("SERVER_NAME") or "")
        remote = str(environ.get("HTTP_X_FORWARDED_FOR") or environ.get("REMOTE_ADDR") or "127.0.0.1")

        headers: dict[str, str] = {}
        for k, v in environ.items():
            if k.startswith("HTTP_") and isinstance(v, str):
                name = k[5:].replace("_", "-").title()
                headers[name] = v
        if isinstance(environ.get("CONTENT_TYPE"), str):
            headers["Content-Type"] = environ["CONTENT_TYPE"]

        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except (TypeError, ValueError):
            length = 0
        body = b""
        if length > 0 and environ.get("wsgi.input") is not None:
            body = environ["wsgi.input"].read(min(length, 50 * 1024 * 1024))

        loop, host, err = self._ensure_host()
        if err == "SETUP_REQUIRED":
            from app.setup_wizard import handle_setup_http

            fut = asyncio.run_coroutine_threadsafe(
                handle_setup_http(
                    self.root,
                    method=method,
                    path=path,
                    query=query,
                    headers=headers,
                    body=body,
                    scheme=scheme,
                    host=host_hdr,
                ),
                loop,
            )
            return fut.result(timeout=120)
        if err is not None or host is None:
            payload = json.dumps({"ok": False, "error": err or "init_failed"}, ensure_ascii=False).encode("utf-8")
            return 500, [("Content-Type", "application/json; charset=utf-8")], payload

        fut = asyncio.run_coroutine_threadsafe(
            host.handle_http(
                method=method,
                path=path,
                query=query,
                headers=headers,
                body=body,
                remote=remote,
                scheme=scheme,
                host=host_hdr,
            ),
            loop,
        )
        return fut.result(timeout=60)

    def shutdown(self) -> None:
        with self._lock:
            if self._loop is None or self._loop.is_closed():
                return
            if self._host is not None:
                try:
                    asyncio.run_coroutine_threadsafe(self._host.close(), self._loop).result(timeout=10)
                except Exception:
                    pass
                self._host = None
            self._loop.call_soon_threadsafe(self._loop.stop)
            if self._thread is not None:
                self._thread.join(timeout=5)
            self._loop.close()


_BRIDGE = _RuntimeBridge()
atexit.register(_BRIDGE.shutdown)


def application(environ: dict[str, Any], start_response: Callable[[str, list[tuple[str, str]]], Any]) -> list[bytes]:
    status_code, headers, body = _BRIDGE.dispatch(environ)
    try:
        phrase = HTTPStatus(status_code).phrase
    except ValueError:
        phrase = "OK"
    headers = [(k, v) for k, v in headers if k.lower() != "content-length"]
    headers.append(("Content-Length", str(len(body))))
    start_response(f"{status_code} {phrase}", headers)
    return [body]
