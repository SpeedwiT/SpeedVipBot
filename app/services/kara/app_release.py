"""The newest version of the KARA app, and where to get it.

The app asks the server what the newest build is, so the customer never has to look
up a download link by hand. The answer is cached for an hour: the check reaches out to
GitHub, and the app asks on every start.

The release is published in the `SpeedwiT/KARA` repository. A customer who forked the
app can point the check at their own repository with `KARA_APP_RELEASE_REPO` in `.env`.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import Any

import aiohttp

logger = logging.getLogger(__name__)

# Where the app is published. A fork changes this.
DEFAULT_RELEASE_REPO = "SpeedwiT/KARA"
# The asset the app downloads.
APK_ASSET = "KARA.apk"

# How long a fetched answer stays good.
CACHE_SECONDS = 3600

_TIMEOUT = aiohttp.ClientTimeout(total=12)


@dataclass
class ReleaseInfo:
    """The newest published build."""

    version: str = ""
    notes: str = ""
    url: str = ""
    published_at: str = ""
    forced: bool = False
    fetched_at: float = field(default_factory=time.monotonic)

    @property
    def cached(self) -> bool:
        return bool(self.version) and (time.monotonic() - self.fetched_at) < CACHE_SECONDS


def _repo() -> str:
    from app.services.settings import K

    return K.KARA_APP_RELEASE_REPO or DEFAULT_RELEASE_REPO


def _compare(left: str, right: str) -> int:
    """Compare two dotted version numbers. Returns -1, 0 or 1."""
    def parts(value: str) -> list[int]:
        out: list[int] = []
        for chunk in (value or "").split("."):
            digits = ""
            for ch in chunk:
                if ch.isdigit():
                    digits += ch
                else:
                    break
            out.append(int(digits) if digits else 0)
        return out or [0]

    a, b = parts(left), parts(right)
    for x, y in zip(a + [0] * 8, b + [0] * 8):
        if x != y:
            return -1 if x < y else 1
    return 0


def is_newer(latest: str, current: str) -> bool:
    """True when [latest] is a newer version than [current]."""
    if not latest:
        return False
    if not current:
        return True
    return _compare(latest, current) > 0


async def _fetch_release(repo: str) -> dict[str, Any]:
    url = f"https://api.github.com/repos/{repo}/releases/latest"
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "KARA-App-Version-Check"}
    async with aiohttp.ClientSession(timeout=_TIMEOUT) as session:
        async with session.get(url, headers=headers) as resp:
            if resp.status != 200:
                raise RuntimeError(f"GitHub answered {resp.status}")
            return await resp.json(content_type=None)


async def latest_release(*, force: bool = False) -> ReleaseInfo:
    """The newest published build, from the cache when it is still good."""
    global _cache

    cached = _cache
    if not force and cached.cached:
        return cached

    repo = _repo()
    try:
        data = await _fetch_release(repo)
    except Exception as exc:
        logger.warning("[kara] the app version check failed: %s", exc)
        # A failed check must not break the app: the last known answer is still good
        # enough to show, and the app carries on with it.
        if cached.version:
            return cached
        return ReleaseInfo()

    assets = data.get("assets") or []
    url = ""
    for asset in assets:
        if str(asset.get("name") or "").lower() == APK_ASSET.lower():
            url = str(asset.get("browser_download_url") or "")
            break
    if not url:
        for asset in assets:
            if str(asset.get("name") or "").lower().endswith(".apk"):
                url = str(asset.get("browser_download_url") or "")
                break

    info = ReleaseInfo(
        version=str(data.get("tag_name") or "").lstrip("vV"),
        notes=str(data.get("body") or ""),
        url=url or f"https://github.com/{repo}/releases/latest",
        published_at=str(data.get("published_at") or ""),
    )
    _cache = info
    return info


_cache = ReleaseInfo()


def clear_cache() -> None:
    global _cache
    _cache = ReleaseInfo()
