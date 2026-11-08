"""Website branding: brand name (per language), fonts, preset animated logos, contact links, sections.

All values live in the shared `settings` table (so they can also be set from the bot). This module resolves
them into a single `brand` context used by every template.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from web.services.store import SITE_DEFAULTS, get_setting

# Persian fonts bundled in web/static/fonts (self-hosted; no external CDN).
FONTS: dict[str, dict[str, str]] = {
    "vazirmatn": {"label": "وزیرمتن", "family": "Vazirmatn"},
    "estedad": {"label": "استعداد", "family": "Estedad"},
    "lalezar": {"label": "لاله‌زار", "family": "Lalezar"},
}
DEFAULT_FONT = "vazirmatn"

# Optional sections the owner can switch off (home page). Default: all on.
SECTIONS = ("trust", "stats", "steps")

# Preset animated logo keys (rendered by the `preset_logo` macro in partials/logos.html).
LOGO_PRESETS = ("spark", "orbit", "shield", "hexa", "wave", "pulse", "cube", "bolt", "globe")

# Ready-made colour palettes the owner can switch between in the admin (primary + accent).
PALETTES: list[dict[str, str]] = [
    {"key": "emerald", "label": "زمرّدی", "primary": "#10b981", "accent": "#e8b85c"},
    {"key": "azure", "label": "آبی اقیانوسی", "primary": "#2563eb", "accent": "#38bdf8"},
    {"key": "royal", "label": "بنفش سلطنتی", "primary": "#7c3aed", "accent": "#22d3ee"},
    {"key": "aurora", "label": "شفق قطبی", "primary": "#a855f7", "accent": "#ec4899"},
    {"key": "sunset", "label": "غروب", "primary": "#f43f5e", "accent": "#fb923c"},
    {"key": "gold", "label": "اونیکس طلایی", "primary": "#f59e0b", "accent": "#fcd34d"},
    {"key": "teal", "label": "فیروزه‌ای", "primary": "#0d9488", "accent": "#2dd4bf"},
    {"key": "crimson", "label": "یاقوتی", "primary": "#e11d48", "accent": "#f59e0b"},
    {"key": "cyber", "label": "سایبری", "primary": "#06b6d4", "accent": "#a3e635"},
    {"key": "midnight", "label": "نیلی", "primary": "#6366f1", "accent": "#818cf8"},
]


def font_family(key: str) -> str:
    return FONTS.get(key, FONTS[DEFAULT_FONT])["family"]


async def resolve(session: AsyncSession, lang: str) -> dict[str, Any]:
    """Full brand context for templates (name follows the language)."""
    data: dict[str, Any] = {}
    for key, default in SITE_DEFAULTS.items():
        data[key] = await get_setting(session, key, default)

    brand_en = data.get("site_brand") or await get_setting(session, "shop_name", "SpeedShop")
    brand_fa = await get_setting(session, "site_brand_fa", "") or brand_en
    # The brand name matches the selected language (fixes "English name with Persian UI").
    data["site_brand"] = brand_fa if lang == "fa" else brand_en
    data["site_brand_en"] = brand_en
    data["site_brand_fa"] = brand_fa

    if not data.get("site_support"):
        data["site_support"] = await get_setting(session, "support_username", None)

    font = await get_setting(session, "site_font", DEFAULT_FONT)
    data["font_key"] = font if font in FONTS else DEFAULT_FONT
    data["font_family"] = font_family(data["font_key"])

    data["logo_preset"] = await get_setting(session, "site_logo_preset", "") or ""
    data["enamad"] = await get_setting(session, "site_enamad", "") or ""
    data["contact"] = await get_setting(session, "site_contact", {}) or {}

    sections = await get_setting(session, "site_sections", {}) or {}
    data["sections"] = {s: bool(sections.get(s, True)) for s in SECTIONS}

    nav = await get_setting(session, "site_bottom_nav", True)
    data["bottom_nav"] = True if nav is None else bool(nav)
    return data
