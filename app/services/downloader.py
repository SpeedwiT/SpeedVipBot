"""YouTube & Instagram media downloader service (yt-dlp), quota management, and volume plans."""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextlib
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.context import App
from app.services.settings import K

_YT_RE = re.compile(
    r"https?://(?:www\.|m\.|music\.)?(?:youtube\.com/(?:watch\?[^\s]+|shorts/[^\s/?]+|live/[^\s/?]+)|youtu\.be/[^\s/?]+)",
    re.IGNORECASE,
)
_IG_RE = re.compile(
    r"https?://(?:www\.)?instagram\.com/(?:p|reel|reels|tv|stories)/[^\s]+",
    re.IGNORECASE,
)
URL_EXTRACT_RE = re.compile(r"https?://[^\s]+", re.IGNORECASE)


@dataclass(slots=True)
class FormatOption:
    key: str  # e.g. "v1080", "v720", "a128", "a320", "best"
    label: str  # e.g. "🎥 1080p - 65MB"
    format_id: str
    est_mb: float
    is_audio: bool = False
    bitrate: int = 0


@dataclass(slots=True)
class MediaInfo:
    platform: str  # "youtube" | "instagram"
    url: str
    title: str
    duration_sec: int
    thumbnail: str | None = None
    formats: list[FormatOption] = field(default_factory=list)
    slides: list[dict[str, Any]] = field(default_factory=list)


@dataclass(slots=True)
class DownloadedMedia:
    path: Path
    tmp_dir: Path
    size_mb: float
    media_type: str  # "video" | "audio" | "photo"
    title: str


def extract_supported_url(text: str | None) -> tuple[str, str] | None:
    """Return `(platform, url)` if `text` contains a YouTube or Instagram URL."""
    if not text:
        return None
    for m in URL_EXTRACT_RE.finditer(text.strip()):
        url = m.group(0).rstrip(".,);!؟")
        if _YT_RE.match(url):
            return "youtube", url
        if _IG_RE.match(url):
            return "instagram", url
    return None


def fmt_duration_fa(sec: int) -> str:
    if sec <= 0:
        return "نامشخص"
    mins, rem = divmod(int(sec), 60)
    hours, mins = divmod(mins, 60)
    if hours:
        return f"{hours} ساعت و {mins} دقیقه"
    if mins:
        return f"{mins} دقیقه"
    return f"{rem} ثانیه"


def fmt_mb(mb: float) -> str:
    if mb >= 1024:
        return f"{mb / 1024:.2f} GB"
    if mb >= 10:
        return f"{mb:.0f} MB"
    return f"{mb:.1f} MB"


# ---- Quota & Plans ----


async def _load_quotas(app: App) -> dict[str, dict[str, Any]]:
    raw = await app.settings.get(K.DL_USER_QUOTAS)
    return dict(raw) if isinstance(raw, dict) else {}


async def _save_quotas(app: App, data: dict[str, dict[str, Any]]) -> None:
    await app.settings.set(K.DL_USER_QUOTAS, data)


async def get_user_quota(app: App, user_id: int) -> dict[str, Any]:
    """Return `{limit_mb, used_mb, remaining_mb, test_claimed}` for a user."""
    default_mb = int(await app.settings.get(K.DL_DEFAULT_QUOTA_MB) or 0)
    data = await _load_quotas(app)
    rec = dict(data.get(str(user_id)) or {})
    limit_mb = float(rec.get("limit_mb") if rec.get("limit_mb") is not None else default_mb)
    if default_mb > limit_mb and not rec.get("custom_reset"):
        limit_mb = float(default_mb)
    used_mb = float(rec.get("used_mb") or 0.0)
    rem = max(0.0, round(limit_mb - used_mb, 2))
    free_on = bool(await app.settings.get(K.DL_FREE_ENABLED))
    free_limit = int(await app.settings.get(K.DL_FREE_COUNT) or 0) if free_on else 0
    free_used = int(rec.get("free_used") or 0)
    free_rem = max(0, free_limit - free_used) if free_on else 0
    return {
        "limit_mb": round(limit_mb, 2),
        "used_mb": round(used_mb, 2),
        "remaining_mb": rem,
        "test_claimed": bool(rec.get("test_claimed", False)),
        "free_enabled": free_on,
        "free_limit": free_limit,
        "free_used": free_used,
        "free_remaining": free_rem,
    }


async def add_user_quota(app: App, user_id: int, add_mb: float, *, mark_test: bool = False) -> dict[str, Any]:
    data = await _load_quotas(app)
    key = str(user_id)
    cur = await get_user_quota(app, user_id)
    new_limit = round(cur["limit_mb"] + float(add_mb), 2)
    rec = dict(data.get(key) or {})
    rec["limit_mb"] = new_limit
    rec["used_mb"] = cur["used_mb"]
    if mark_test:
        rec["test_claimed"] = True
    data[key] = rec
    await _save_quotas(app, data)
    return await get_user_quota(app, user_id)


async def consume_quota(app: App, user_id: int, used_add_mb: float) -> dict[str, Any]:
    data = await _load_quotas(app)
    key = str(user_id)
    cur = await get_user_quota(app, user_id)
    rec = dict(data.get(key) or {})
    rec["limit_mb"] = cur["limit_mb"]
    rec["used_mb"] = round(cur["used_mb"] + float(used_add_mb), 2)
    data[key] = rec
    await _save_quotas(app, data)
    return await get_user_quota(app, user_id)


async def consume_free_download(app: App, user_id: int) -> dict[str, Any]:
    data = await _load_quotas(app)
    key = str(user_id)
    cur = await get_user_quota(app, user_id)
    rec = dict(data.get(key) or {})
    rec["limit_mb"] = cur["limit_mb"]
    rec["used_mb"] = cur["used_mb"]
    rec["free_used"] = int(cur["free_used"]) + 1
    data[key] = rec
    await _save_quotas(app, data)
    return await get_user_quota(app, user_id)


async def reset_user_quota(app: App, user_id: int) -> None:
    data = await _load_quotas(app)
    key = str(user_id)
    default_mb = int(await app.settings.get(K.DL_DEFAULT_QUOTA_MB) or 0)
    data[key] = {"limit_mb": default_mb, "used_mb": 0.0, "test_claimed": False, "free_used": 0, "custom_reset": True}
    await _save_quotas(app, data)


async def list_plans(app: App) -> list[dict[str, Any]]:
    raw = await app.settings.get(K.DL_PLANS)
    return [dict(x) for x in raw] if isinstance(raw, list) else []


async def save_plans(app: App, plans: list[dict[str, Any]]) -> None:
    await app.settings.set(K.DL_PLANS, plans)


async def add_plan(app: App, *, title: str, mb: int, price: int, desc: str = "") -> dict[str, Any]:
    plans = await list_plans(app)
    next_id = max((int(p.get("id") or 0) for p in plans), default=0) + 1
    plan = {"id": next_id, "title": title.strip()[:40], "mb": int(mb), "price": int(price), "desc": desc.strip()[:300]}
    plans.append(plan)
    await save_plans(app, plans)
    return plan


async def update_plan(app: App, plan_id: int, **fields: Any) -> dict[str, Any] | None:
    plans = await list_plans(app)
    updated = None
    for p in plans:
        if int(p.get("id") or 0) == int(plan_id):
            p.update(fields)
            updated = dict(p)
            break
    if updated is not None:
        await save_plans(app, plans)
    return updated


async def delete_plan(app: App, plan_id: int) -> bool:
    plans = await list_plans(app)
    new_plans = [p for p in plans if int(p.get("id") or 0) != int(plan_id)]
    if len(new_plans) == len(plans):
        return False
    await save_plans(app, new_plans)
    return True


# ---- yt-dlp Extraction & Download ----


def _estimate_size_mb(fmt: dict[str, Any], duration_sec: int) -> float:
    sz = fmt.get("filesize") or fmt.get("filesize_approx")
    if sz:
        return max(0.5, round(float(sz) / (1024 * 1024), 1))
    tbr = fmt.get("tbr") or fmt.get("vbr") or fmt.get("abr") or 0
    if tbr and duration_sec:
        return max(0.5, round((float(tbr) * 1000 / 8) * duration_sec / (1024 * 1024), 1))
    return 0.0


def _write_ig_cookiefile(raw_cookies: str) -> str | None:
    raw = (raw_cookies or "").strip()
    if not raw:
        return None
    if "\t" in raw and ".instagram.com" in raw:
        content = raw if raw.startswith("# Netscape") else "# Netscape HTTP Cookie File\n" + raw
    else:
        # Treat as raw `sessionid` value
        sid = raw.removeprefix("sessionid=").strip()
        exp = str(int(time.time()) + 365 * 86400)
        content = f"# Netscape HTTP Cookie File\n.instagram.com\tTRUE\t/\tTRUE\t{exp}\tsessionid\t{sid}\n"
    fd, path = tempfile.mkstemp(prefix="vipbot_ig_", suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(content)
    return path


def _yt_opts_base() -> dict[str, Any]:
    return {
        "quiet": True,
        "no_warnings": True,
        "retries": 5,
        "fragment_retries": 5,
        "http_headers": {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        },
    }


def _extract_ig_slides(url: str, ig_cookies: str = "") -> tuple[str, str | None, list[dict[str, Any]]]:
    """Extract all photo & video slide URLs from an Instagram post/carousel via yt-dlp's InstagramIE."""
    import yt_dlp
    from yt_dlp.extractor.instagram import InstagramIE

    cookiefile = _write_ig_cookiefile(ig_cookies)
    opts: dict[str, Any] = {
        **_yt_opts_base(),
        "skip_download": True,
        "noplaylist": False,
        "ignoreerrors": True,
    }
    if cookiefile:
        opts["cookiefile"] = cookiefile

    captured: list[dict[str, Any]] = []
    orig = InstagramIE._extract_product_media

    def _spy(self_ie: Any, pm: dict[str, Any]) -> Any:
        if isinstance(pm, dict):
            captured.append(pm)
        return orig(self_ie, pm)

    InstagramIE._extract_product_media = _spy  # type: ignore[method-assign]
    info: dict[str, Any] = {}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            res = ydl.extract_info(url, download=False)
            if isinstance(res, dict):
                info = res
    finally:
        InstagramIE._extract_product_media = orig  # type: ignore[method-assign]
        if cookiefile:
            with contextlib.suppress(OSError):
                os.unlink(cookiefile)

    slides: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for pm in captured:
        pid = str(pm.get("pk") or pm.get("id") or pm.get("code") or len(slides))
        if pid in seen_ids:
            continue
        seen_ids.add(pid)
        vids = pm.get("video_versions") or []
        cands = (pm.get("image_versions2") or {}).get("candidates") or []
        best_i = max(cands, key=lambda c: int(c.get("width") or 0) * int(c.get("height") or 0)) if cands else None
        thumb_url = (best_i or {}).get("url") or pm.get("display_url") or pm.get("display_uri")
        if vids:
            best_v = max(vids, key=lambda v: int(v.get("width") or 0) * int(v.get("height") or 0))
            if best_v.get("url"):
                slides.append({"url": best_v["url"], "media_type": "video", "ext": "mp4", "thumb": thumb_url})
                continue
        if best_i and best_i.get("url"):
            slides.append({"url": best_i["url"], "media_type": "photo", "ext": "jpg", "thumb": best_i["url"]})
            continue
        if thumb_url:
            slides.append({"url": str(thumb_url), "media_type": "photo", "ext": "jpg", "thumb": str(thumb_url)})

    title = str(info.get("title") or "Instagram Media")[:140]
    thumb = info.get("thumbnail") or next((s["url"] for s in slides if s["media_type"] == "photo"), None)
    return title, thumb, slides


def _sync_fetch_info(platform: str, url: str, ig_cookies: str = "") -> MediaInfo:
    import yt_dlp

    cookiefile = _write_ig_cookiefile(ig_cookies) if platform == "instagram" else None
    opts: dict[str, Any] = {
        **_yt_opts_base(),
        "skip_download": True,
        "noplaylist": (platform != "instagram"),
    }
    if cookiefile:
        opts["cookiefile"] = cookiefile
    info: dict[str, Any] = {}
    ig_photo_fallback = False
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False) or {}
    except Exception as exc:
        if platform == "instagram" and "No video formats found" in str(exc):
            ig_photo_fallback = True
        else:
            raise
    finally:
        if cookiefile:
            with contextlib.suppress(OSError):
                os.unlink(cookiefile)

    if ig_photo_fallback:
        title, thumb, slides = _extract_ig_slides(url, ig_cookies)
        if not slides:
            raise RuntimeError("No media found in Instagram post")
        est = round(len(slides) * 1.5, 1)
        label = (
            f"📦 دانلود همه ({len(slides)} فایل)"
            if len(slides) > 1
            else "📥 دانلود تصویر"
        )
        return MediaInfo(
            platform=platform,
            url=url,
            title=title,
            duration_sec=0,
            thumbnail=thumb,
            formats=[FormatOption(key="ig_best", label=label, format_id="ig_slides", est_mb=est)],
            slides=slides,
        )

    entries = [e for e in (info.get("entries") or []) if e] if isinstance(info, dict) else []
    if entries and platform == "youtube":
        info = entries[0]
        entries = []

    title = str(info.get("title") or ("Instagram Media" if platform == "instagram" else "YouTube Video"))[:140]
    duration = int(info.get("duration") or 0)
    thumb = info.get("thumbnail") or (entries[0].get("thumbnail") if entries else None)
    formats_out: list[FormatOption] = []

    ig_slides_out: list[dict[str, Any]] = []
    if platform == "youtube":
        raw_fmts = info.get("formats") or []
        best_audio = None
        for f in raw_fmts:
            if f.get("vcodec") == "none" and f.get("acodec") != "none":
                if best_audio is None or (f.get("abr") or 0) > (best_audio.get("abr") or 0):
                    best_audio = f
        audio_mb_base = _estimate_size_mb(best_audio, duration) if best_audio else max(1.0, round(duration * 16 / 1024, 1))

        seen_h: dict[int, dict[str, Any]] = {}
        for f in raw_fmts:
            h = int(f.get("height") or 0)
            if h not in (1080, 720, 480, 360, 240, 144):
                continue
            if f.get("vcodec") in (None, "none"):
                continue
            ext = f.get("ext") or ""
            prev = seen_h.get(h)
            def _fmt_score(fmt: dict[str, Any] | None) -> int:
                if not fmt:
                    return -1
                has_sz = 20 if (fmt.get("filesize") or fmt.get("filesize_approx")) else 0
                is_mp4 = 10 if (fmt.get("ext") == "mp4") else 0
                is_avc = 5 if "avc" in str(fmt.get("vcodec") or "").lower() else 0
                has_aud = 2 if (fmt.get("acodec") not in (None, "none")) else 0
                return has_sz + is_mp4 + is_avc + has_aud
            if prev is None or _fmt_score(f) > _fmt_score(prev):
                seen_h[h] = f

        has_ffmpeg = bool(shutil.which("ffmpeg"))
        for h in sorted(seen_h.keys(), reverse=True):
            f = seen_h[h]
            v_mb = _estimate_size_mb(f, duration)
            has_audio = f.get("acodec") not in (None, "none")
            est_mb = round(v_mb + (0 if has_audio else audio_mb_base), 1)
            if has_audio:
                fmt_spec = str(f["format_id"])
            elif has_ffmpeg:
                fmt_spec = f"{f['format_id']}+bestaudio/best[height<={h}]/best"
            else:
                fmt_spec = f"best[height<={h}][ext=mp4]/best[height<={h}]/best"
            sz_txt = f"{est_mb:.0f}MB" if est_mb >= 1 else "1MB"
            formats_out.append(
                FormatOption(
                    key=f"v{h}",
                    label=f"🎥 {h}p - {sz_txt}",
                    format_id=fmt_spec,
                    est_mb=est_mb or 5.0,
                )
            )
        if not formats_out:
            formats_out.append(FormatOption(key="best", label="🎥 بهترین کیفیت", format_id="best", est_mb=10.0))

        # Audio options 128K & 320K
        mb_128 = max(1.0, round((128 * 1000 / 8) * duration / (1024 * 1024), 1)) if duration else 1.0
        mb_320 = max(1.0, round((320 * 1000 / 8) * duration / (1024 * 1024), 1)) if duration else 3.0
        formats_out.append(FormatOption(key="a128", label=f"🎵 128K · {mb_128:.0f}MB", format_id="bestaudio/best", est_mb=mb_128, is_audio=True, bitrate=128))
        formats_out.append(FormatOption(key="a320", label=f"🎵 320K · {mb_320:.0f}MB", format_id="bestaudio/best", est_mb=mb_320, is_audio=True, bitrate=320))
    else:
        if entries and len(entries) > 1:
            _, _, ig_slides_out = _extract_ig_slides(url, ig_cookies)
            n_files = len(ig_slides_out) if ig_slides_out else len(entries)
            est = sum(_estimate_size_mb(e, int(e.get("duration") or 0)) or 3.0 for e in entries)
            formats_out.append(
                FormatOption(
                    key="ig_best",
                    label=f"📦 دانلود همه ({n_files} فایل)",
                    format_id="ig_slides" if ig_slides_out else "best",
                    est_mb=est,
                )
            )
        else:
            target = entries[0] if entries else info
            est = _estimate_size_mb(target, duration) or 5.0
            formats_out.append(FormatOption(key="ig_best", label="📥 دانلود با بهترین کیفیت", format_id="best", est_mb=est))

    return MediaInfo(
        platform=platform, url=url, title=title, duration_sec=duration, thumbnail=thumb, formats=formats_out, slides=ig_slides_out
    )


async def fetch_info(app: App, platform: str, url: str) -> MediaInfo:
    ig_cookies = str(await app.settings.get(K.DL_IG_COOKIES) or "") if platform == "instagram" else ""
    try:
        return await asyncio.to_thread(_sync_fetch_info, platform, url, ig_cookies)
    except Exception as exc:
        msg = str(exc)
        if platform == "instagram" and ("log in" in msg.lower() or "cookies" in msg.lower()):
            raise RuntimeError("برای دانلود استوری اینستاگرام، کوکی/سشن اینستاگرام باید در پنل مدیریت دانلودر ثبت شود.") from exc
        raise


def format_progress_bar(pct: float, downloaded_mb: float, total_mb: float, stage: str = "downloading") -> str:
    pct = max(0.0, min(100.0, pct))
    filled = int(round((pct / 100.0) * 12))
    bar = "▓" * filled + "░" * (12 - filled)
    if stage == "processing":
        return f"⚙️ <b>در حال پردازش و ارسال به تلگرام...</b>\n<code>[{bar}] 100%</code>"
    size_part = f"📦 <b>{downloaded_mb:.1f} MB</b>" + (f" / {total_mb:.1f} MB" if total_mb > 0 else "")
    return f"<code>[{bar}] {pct:.0f}%</code>\n{size_part}"


def _classify_path(p: Path, *, is_audio: bool, title: str, tmp_dir: Path) -> DownloadedMedia:
    size_mb = round(p.stat().st_size / (1024 * 1024), 2)
    ext = p.suffix.lower()
    if is_audio or ext in (".mp3", ".m4a", ".ogg", ".opus", ".aac"):
        mtype = "audio"
    elif ext in (".jpg", ".jpeg", ".png", ".webp"):
        mtype = "photo"
    else:
        mtype = "video"
    return DownloadedMedia(path=p, tmp_dir=tmp_dir, size_mb=size_mb, media_type=mtype, title=title)


def _sync_download_list(
    url: str,
    format_id: str,
    *,
    is_audio: bool = False,
    bitrate: int = 192,
    loop: asyncio.AbstractEventLoop | None = None,
    on_progress: Callable[[float, float, float, str], Awaitable[None]] | None = None,
    ig_cookies: str = "",
    ig_slides: list[dict[str, Any]] | None = None,
) -> list[DownloadedMedia]:
    import yt_dlp

    is_ig = "instagram.com" in url.lower()
    tmp_dir = Path(tempfile.mkdtemp(prefix=f"vipbot_dl_{uuid.uuid4().hex[:8]}_"))
    out_tmpl = str(tmp_dir / "%(playlist_index|1)02d_%(title).50s.%(ext)s")
    has_ffmpeg = bool(shutil.which("ffmpeg"))
    cookiefile = _write_ig_cookiefile(ig_cookies) if is_ig else None
    last_emit = {"t": 0.0, "pct": -10.0}

    def _hook(d: dict[str, Any]) -> None:
        if on_progress is None or loop is None:
            return
        st = d.get("status")
        now = time.monotonic()
        if st == "downloading":
            dl_b = float(d.get("downloaded_bytes") or 0)
            tot_b = float(d.get("total_bytes") or d.get("total_bytes_estimate") or 0)
            pct = (dl_b / tot_b * 100.0) if tot_b > 0 else 0.0
            if (now - last_emit["t"] >= 1.5) or (pct - last_emit["pct"] >= 12.0):
                last_emit["t"] = now
                last_emit["pct"] = pct
                loop.call_soon_threadsafe(
                    lambda p=pct, db=dl_b / (1024 * 1024), tb=tot_b / (1024 * 1024): asyncio.create_task(
                        on_progress(p, db, tb, "downloading")
                    )
                )
        elif st == "finished":
            if now - last_emit["t"] >= 0.3:
                last_emit["t"] = now
                loop.call_soon_threadsafe(
                    lambda: asyncio.create_task(on_progress(100.0, 0.0, 0.0, "processing"))
                )

    opts: dict[str, Any] = {
        **_yt_opts_base(),
        "noplaylist": (not is_ig),
        "format": format_id or "best",
        "outtmpl": out_tmpl,
        "progress_hooks": [_hook],
    }
    if cookiefile:
        opts["cookiefile"] = cookiefile
    if has_ffmpeg and not is_audio:
        opts["merge_output_format"] = "mp4"
    if is_audio:
        opts["format"] = "bestaudio/best"
        if has_ffmpeg:
            opts["postprocessors"] = [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": str(bitrate or 192)}]

    if format_id == "ig_slides" and is_ig:
        if ig_slides:
            title = "Instagram Media"
            slides = ig_slides
        else:
            title, _, slides = _extract_ig_slides(url, ig_cookies)
        if not slides:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise RuntimeError("No media found in Instagram post")
        import urllib.request
        total_slides = len(slides)
        for idx_s, s in enumerate(slides, 1):
            out_path = tmp_dir / f"{idx_s:02d}_ig.{s['ext']}"
            req = urllib.request.Request(
                s["url"],
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36"},
            )
            with urllib.request.urlopen(req, timeout=30) as resp, open(out_path, "wb") as fp:
                fp.write(resp.read())
            if on_progress is not None and loop is not None:
                pct = idx_s / total_slides * 100.0
                loop.call_soon_threadsafe(
                    lambda p=pct: asyncio.create_task(on_progress(p, 0.0, 0.0, "downloading"))
                )
        files = sorted((p for p in tmp_dir.iterdir() if p.is_file()), key=lambda p: p.name)
        return [_classify_path(p, is_audio=False, title=title[:120], tmp_dir=tmp_dir) for p in files]

    try:
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(url, download=True)
        except Exception as exc:
            if is_ig and "No video formats found" in str(exc):
                shutil.rmtree(tmp_dir, ignore_errors=True)
                return _sync_download_list(
                    url, "ig_slides", is_audio=False, bitrate=bitrate, loop=loop, on_progress=on_progress, ig_cookies=ig_cookies
                )
            if "403" in str(exc) and not is_ig:
                # Retry YouTube with native android_vr client (must drop desktop Chrome UA so GVS doesn't 403)
                for part_f in tmp_dir.glob("*"):
                    with contextlib.suppress(OSError):
                        part_f.unlink()
                h_match = re.search(r"height<=(\d+)", str(format_id or ""))
                h_val = h_match.group(1) if h_match else "1080"
                opts.pop("http_headers", None)
                opts["extractor_args"] = {"youtube": {"player_client": ["android_vr"]}}
                if not is_audio:
                    opts["format"] = f"bestvideo[height<={h_val}]+bestaudio/best[height<={h_val}]/best"
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(url, download=True)
            else:
                raise
        title = str((info or {}).get("title") or "Media")[:120]
    finally:
        if cookiefile:
            with contextlib.suppress(OSError):
                os.unlink(cookiefile)

    files = sorted((p for p in tmp_dir.iterdir() if p.is_file()), key=lambda p: p.name)
    if not files:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise RuntimeError("No file downloaded")
    return [_classify_path(p, is_audio=is_audio, title=title, tmp_dir=tmp_dir) for p in files]


async def download_media_list(
    app: App,
    url: str,
    format_id: str,
    *,
    is_audio: bool = False,
    bitrate: int = 192,
    on_progress: Callable[[float, float, float, str], Awaitable[None]] | None = None,
    ig_slides: list[dict[str, Any]] | None = None,
) -> list[DownloadedMedia]:
    loop = asyncio.get_running_loop()
    ig_cookies = str(await app.settings.get(K.DL_IG_COOKIES) or "") if "instagram.com" in url.lower() else ""
    return await asyncio.to_thread(
        _sync_download_list,
        url,
        format_id,
        is_audio=is_audio,
        bitrate=bitrate,
        loop=loop,
        on_progress=on_progress,
        ig_cookies=ig_cookies,
        ig_slides=ig_slides,
    )


def _sync_compress_to_fit(media: DownloadedMedia, target_mb: float = 46.5) -> DownloadedMedia:
    """Compress video with ffmpeg ultrafast so it fits cleanly under Telegram's 50 MB Bot API limit."""
    if media.media_type != "video" or media.size_mb <= TG_MAX_UPLOAD_MB:
        return media
    if not shutil.which("ffmpeg"):
        return media
    dur = 0.0
    if shutil.which("ffprobe"):
        try:
            out = subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(media.path)],
                stderr=subprocess.DEVNULL,
                timeout=10,
            ).decode().strip()
            dur = float(out or 0)
        except Exception:
            dur = 0.0
    if dur <= 1.0:
        dur = max(30.0, media.size_mb * 2.5)
    total_kbps = max(220, int((target_mb * 8 * 1024) / dur))
    audio_kbps = 96 if total_kbps > 350 else 64
    video_kbps = max(150, total_kbps - audio_kbps)
    out_path = media.tmp_dir / f"tg_{media.path.stem}.mp4"
    cmd = [
        "ffmpeg", "-y", "-i", str(media.path),
        "-c:v", "libx264", "-preset", "ultrafast",
        "-b:v", f"{video_kbps}k", "-maxrate", f"{int(video_kbps * 1.25)}k", "-bufsize", f"{video_kbps * 2}k",
        "-vf", "scale='min(1280,iw)':-2",
        "-c:a", "aac", "-b:a", f"{audio_kbps}k",
        "-movflags", "+faststart",
        str(out_path),
    ]
    subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=300)
    if out_path.is_file() and out_path.stat().st_size > 0:
        new_mb = round(out_path.stat().st_size / (1024 * 1024), 2)
        return DownloadedMedia(path=out_path, tmp_dir=media.tmp_dir, size_mb=new_mb, media_type="video", title=media.title)
    return media


async def compress_to_fit(media: DownloadedMedia, target_mb: float = 46.5) -> DownloadedMedia:
    return await asyncio.to_thread(_sync_compress_to_fit, media, target_mb)


async def download_media(
    app: App,
    url: str,
    format_id: str,
    *,
    is_audio: bool = False,
    bitrate: int = 192,
    on_progress: Callable[[float, float, float, str], Awaitable[None]] | None = None,
) -> DownloadedMedia:
    items = await download_media_list(app, url, format_id, is_audio=is_audio, bitrate=bitrate, on_progress=on_progress)
    return items[0]


def cleanup_media(media: DownloadedMedia | list[DownloadedMedia] | None) -> None:
    if media is None:
        return
    items = media if isinstance(media, list) else [media]
    for item in items:
        shutil.rmtree(item.tmp_dir, ignore_errors=True)


TG_MAX_UPLOAD_MB = 49.0


async def get_history(app: App, user_id: int) -> list[dict[str, Any]]:
    raw = await app.settings.get(K.DL_USER_HISTORY)
    if not isinstance(raw, dict):
        return []
    items = raw.get(str(user_id))
    return [dict(x) for x in items] if isinstance(items, list) else []


async def add_history(
    app: App,
    user_id: int,
    *,
    file_id: str,
    media_type: str,
    title: str,
    size_mb: float,
    url: str = "",
    format_id: str = "",
) -> int:
    if not file_id:
        return -1
    raw = await app.settings.get(K.DL_USER_HISTORY)
    data: dict[str, list[dict[str, Any]]] = dict(raw) if isinstance(raw, dict) else {}
    key = str(user_id)
    cur = [dict(x) for x in (data.get(key) or []) if isinstance(x, dict)]
    cur.append({
        "file_id": file_id,
        "media_type": media_type,
        "title": title[:120],
        "size_mb": round(float(size_mb), 2),
        "url": url[:400],
        "format_id": format_id[:80],
        "ts": int(time.time()),
    })
    cur = cur[-50:]
    data[key] = cur
    await app.settings.set(K.DL_USER_HISTORY, data)
    return 0  # index 0 in reversed (latest-first) list


# ---- Instagram Interactive Login (Username / Password + 2FA / Challenge OTP) ----

_IG_PENDING: dict[int, dict[str, Any]] = {}


def _export_cl_cookies(cl: Any) -> str:
    """Export all cookies (including sessionid) from instagrapi Client to Netscape cookies.txt."""
    lines = ["# Netscape HTTP Cookie File"]
    exp = str(int(time.time()) + 365 * 86400)
    try:
        for c in cl.cookie_jar:
            domain = c.domain or ".instagram.com"
            if not domain.startswith("."):
                domain = "." + domain
            lines.append(f"{domain}\tTRUE\t{c.path or '/'}\t{'TRUE' if c.secure else 'FALSE'}\t{c.expires or exp}\t{c.name}\t{c.value}")
    except Exception:
        pass
    sid = getattr(cl, "sessionid", "") or ""
    if sid and f"\tsessionid\t{sid}" not in "\n".join(lines):
        lines.append(f".instagram.com\tTRUE\t/\tTRUE\t{exp}\tsessionid\t{sid}")
    return "\n".join(lines) + "\n"


def _sync_ig_login(
    admin_id: int,
    username: str,
    password: str,
    loop: asyncio.AbstractEventLoop,
    on_need_code: Callable[[str], Awaitable[None]],
    twofa_code: str | None = None,
) -> tuple[str, str]:
    """Return `(status, payload)` where status is `'ok' | '2fa' | 'error'`."""
    from instagrapi import Client
    from instagrapi.exceptions import TwoFactorRequired

    existing = _IG_PENDING.get(admin_id)
    cl = existing["cl"] if (twofa_code and existing and existing.get("cl")) else Client()
    cl.delay_range = [1, 2]

    def _challenge_handler(uname: str, choice: Any) -> str:
        fut: concurrent.futures.Future[str] = concurrent.futures.Future()
        _IG_PENDING[admin_id] = {"cl": cl, "mode": "challenge", "fut": fut, "user": username, "pass": password}
        ch_label = "ایمیل" if "email" in str(choice).lower() else "پیامک / واتساپ"
        loop.call_soon_threadsafe(lambda: asyncio.create_task(on_need_code(ch_label)))
        return fut.result(timeout=180)

    cl.challenge_code_handler = _challenge_handler
    try:
        if twofa_code:
            cl.login(username, password, verification_code=twofa_code)
        else:
            cl.login(username, password)
        _IG_PENDING.pop(admin_id, None)
        return "ok", _export_cl_cookies(cl)
    except TwoFactorRequired:
        _IG_PENDING[admin_id] = {"cl": cl, "mode": "2fa", "user": username, "pass": password}
        return "2fa", ""
    except Exception as exc:
        _IG_PENDING.pop(admin_id, None)
        return "error", str(exc)


async def ig_login_attempt(
    admin_id: int,
    username: str,
    password: str,
    on_need_code: Callable[[str], Awaitable[None]],
    twofa_code: str | None = None,
) -> tuple[str, str]:
    loop = asyncio.get_running_loop()
    return await asyncio.to_thread(_sync_ig_login, admin_id, username, password, loop, on_need_code, twofa_code)


def ig_submit_challenge_code(admin_id: int, code: str) -> str | None:
    """Resolve pending challenge future or return `'2fa'` if waiting for 2FA."""
    pend = _IG_PENDING.get(admin_id)
    if not pend:
        return None
    if pend.get("mode") == "2fa":
        return "2fa"
    fut = pend.get("fut")
    if fut is not None and not fut.done():
        fut.set_result(code.strip())
        return "challenge"
    return None


def ig_pending_creds(admin_id: int) -> tuple[str, str] | None:
    pend = _IG_PENDING.get(admin_id)
    if pend and pend.get("user") and pend.get("pass"):
        return pend["user"], pend["pass"]
    return None
