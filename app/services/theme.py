"""Button theme: admins can recolor, rename or give a premium icon to any static button.

Every static button label lives in a `BTN_*` constant of an `app.texts.*` module; those constants are
the catalogue the admin panel offers. Overrides are stored in the `K.BUTTON_THEME` setting keyed by
`normalize_label(label)` and applied to every outgoing keyboard by VipBot.
"""

from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass
from typing import Any

from app.core.context import App
from app.services.settings import K
from app.ui.emoji import STYLES, normalize_label

GROUP_TITLES = {
    "common": "منوی اصلی و عمومی",
    "wallet": "کیف پول و پرداخت",
    "vpn": "فروش VPN",
    "admin_vpn": "مدیریت VPN",
    "vps": "سرور مجازی",
    "domain": "دامنه",
    "reseller": "پنل نمایندگی",
    "support": "پشتیبانی و آموزش",
    "admin": "پنل مدیریت",
    "backup": "پشتیبان‌گیری",
    "data": "مرکز داده",
    "botlicense": "لایسنس ربات",
    "virtual": "خدمات مجازی",
}


@dataclass(frozen=True)
class ButtonInfo:
    group: str  # texts module name, e.g. "wallet"
    key: str  # normalized label (theme key)
    label: str  # default label


def known_buttons() -> list[ButtonInfo]:
    """All static button labels (BTN_* constants) of every texts module, de-duplicated by key."""
    import app.texts as texts_pkg

    seen: set[str] = set()
    buttons: list[ButtonInfo] = []
    for module_info in sorted(pkgutil.iter_modules(texts_pkg.__path__), key=lambda m: (m.name != "common", m.name)):
        module = importlib.import_module(f"app.texts.{module_info.name}")
        for name in sorted(dir(module)):
            value = getattr(module, name)
            if not name.startswith("BTN_") or not isinstance(value, str):
                continue
            key = normalize_label(value)
            if key and key not in seen:
                seen.add(key)
                buttons.append(ButtonInfo(module_info.name, key, value))
    return buttons


def group_title(group: str) -> str:
    return GROUP_TITLES.get(group, group)


async def get_theme(app: App) -> dict[str, dict[str, Any]]:
    return dict(await app.settings.get(K.BUTTON_THEME) or {})


async def set_override(
    app: App,
    label: str,
    *,
    style: str | None = None,
    text: str | None = None,
    icon: str | None = None,
) -> dict[str, Any]:
    """Merge changes into the override of one button (pass "" to clear a field)."""
    if style not in (None, "", *STYLES):
        raise ValueError(f"invalid style {style!r}")
    key = normalize_label(label)
    theme = await get_theme(app)
    entry = dict(theme.get(key, {}))
    for field, value in (("style", style), ("text", text), ("icon", icon)):
        if value is None:
            continue
        if value == "":
            entry.pop(field, None)
        else:
            entry[field] = value
    if entry:
        theme[key] = entry
    else:
        theme.pop(key, None)
    await app.settings.set(K.BUTTON_THEME, theme)
    return entry


async def reset_override(app: App, label: str) -> None:
    theme = await get_theme(app)
    theme.pop(normalize_label(label), None)
    await app.settings.set(K.BUTTON_THEME, theme)


async def reset_all(app: App) -> None:
    await app.settings.set(K.BUTTON_THEME, {})
