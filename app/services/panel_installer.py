"""Linux-only live VPN panel auto-installer service.

Communicates with the Linux host `SpeediT` root agent via `control/panel_install_*.json` and
streams live installation logs into Telegram, with smart error diagnosis and one-tap recovery.
"""

from __future__ import annotations

import contextlib
import json
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.context import App
from app.services import github_updater

SUPPORTED_PANELS = ("marzban", "pasarguard", "xui", "nova")

DEFAULT_PORTS = {
    "marzban": 8000,
    "pasarguard": 8000,
    "xui": 2053,
    "nova": 2053,
}

PANEL_TITLES = {
    "marzban": "مرزبان (Marzban)",
    "pasarguard": "پاسارگاد (Pasarguard)",
    "xui": "ثنایی (3x-ui)",
    "nova": "نوا (Nova-X)",
}


@dataclass
class PanelInstallSpec:
    panel_type: str
    host: str
    port: int
    db_type: str = "sqlite"  # sqlite | mysql | postgres
    ssl_mode: str = "selfsigned"  # letsencrypt | selfsigned | none
    admin_user: str = "admin"
    admin_pass: str = ""


@dataclass
class PanelInstallStatus:
    state: str  # idle | running | done | failed
    panel_type: str = ""
    step: str = ""
    url: str = ""
    username: str = ""
    password: str = ""
    error: str = ""
    log_tail: str = ""


def is_supported_env(app: App) -> bool:
    """Automated panel installation requires a Linux server (not shared hosting)."""
    return not github_updater.is_host_environment(app)


def _ctrl(app: App) -> Path:
    return Path(app.config.control_dir)


def generate_password(length: int = 12) -> str:
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def start_install(app: App, spec: PanelInstallSpec) -> str:
    ctrl = _ctrl(app)
    ctrl.mkdir(parents=True, exist_ok=True)
    req_id = f"pi-{int(time.time())}-{secrets.token_hex(3)}"
    payload = {
        "id": req_id,
        "panel_type": spec.panel_type,
        "host": spec.host.strip(),
        "port": int(spec.port),
        "db_type": spec.db_type,
        "ssl_mode": spec.ssl_mode,
        "admin_user": spec.admin_user.strip() or "admin",
        "admin_pass": spec.admin_pass or generate_password(),
    }
    (ctrl / "panel_install_req.json").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    (ctrl / "panel_install_status.json").write_text(
        json.dumps(
            {
                "id": req_id,
                "state": "running",
                "panel_type": spec.panel_type,
                "step": "در حال ارسال دستور نصب به سرور لینوکس...",
                "url": "",
                "username": payload["admin_user"],
                "password": payload["admin_pass"],
                "error": "",
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (ctrl / "panel_install_log.txt").write_text("Starting panel installation...\n", encoding="utf-8")
    # Trigger SpeediT systemd path unit
    (ctrl / "request.json").write_text(
        json.dumps({"id": req_id, "action": "panel_install", "target": "host"}, ensure_ascii=False),
        encoding="utf-8",
    )
    return req_id


def read_status(app: App) -> PanelInstallStatus:
    ctrl = _ctrl(app)
    status_file = ctrl / "panel_install_status.json"
    if not status_file.is_file():
        return PanelInstallStatus(state="idle")
    try:
        data: dict[str, Any] = json.loads(status_file.read_text(encoding="utf-8"))
    except Exception:
        return PanelInstallStatus(state="idle")

    log_tail = ""
    log_file = ctrl / "panel_install_log.txt"
    if log_file.is_file():
        with contextlib.suppress(OSError):
            lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
            log_tail = "\n".join(lines[-15:])

    return PanelInstallStatus(
        state=str(data.get("state") or "idle"),
        panel_type=str(data.get("panel_type") or ""),
        step=str(data.get("step") or ""),
        url=str(data.get("url") or ""),
        username=str(data.get("username") or ""),
        password=str(data.get("password") or ""),
        error=str(data.get("error") or ""),
        log_tail=log_tail,
    )


def diagnose_error(error: str, log_tail: str = "") -> str:
    combined = f"{error}\n{log_tail}".lower()
    if "port" in combined and ("in use" in combined or "already" in combined or "bind" in combined):
        return "پورت انتخاب‌شده توسط سرویس دیگری اشغال است؛ پورت دیگری انتخاب کنید یا سرویس قبلی را متوقف کنید."
    if "certbot" in combined or "letsencrypt" in combined or "acme" in combined or "challenge" in combined:
        return "صدور گواهی Let's Encrypt ناموفق بود (معمولاً به دلیل ست نبودن DNS دامنه یا بسته بودن پورت ۸۰). می‌توانید با گواهی Self-Signed نصب کنید."
    if "dpkg" in combined or "apt" in combined or "lock" in combined:
        return "مدیریت پکیج لینوکس (apt/dpkg) موقتاً قفل است؛ چند ثانیه صبر کرده و دوباره تلاش کنید."
    if "docker" in combined:
        return "نصب یا اجرای Docker با خطا مواجه شد؛ اتصال اینترنت سرور و وضعیت سرویس Docker را بررسی کنید."
    if "curl" in combined or "timed out" in combined or "resolve" in combined:
        return "خطای شبکه یا دانلود از گیتهاب؛ دسترسی اینترنت سرور به گیتهاب را بررسی کرده و مجدداً تلاش کنید."
    return error or "خطای نامشخص هنگام نصب؛ جزئیات لاگ را بررسی و مجدداً تلاش کنید."
