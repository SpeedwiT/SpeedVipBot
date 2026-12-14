"""Branded Check-Host network diagnostic report image renderer (Pillow).

Clean high-contrast layout: Black & Gold header with custom geometric emblem + crisp light-slate body,
with automatic bot name & @username branding.
"""

from __future__ import annotations

import io
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONTS_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
EMOJI_FONT_PATH = Path("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf")


def _cc_to_flag(cc: str) -> str:
    code = (cc or "").strip().upper()
    if len(code) != 2 or not code.isalpha():
        return "🌐"
    return chr(0x1F1E6 + ord(code[0]) - ord("A")) + chr(0x1F1E6 + ord(code[1]) - ord("A"))


def _clean_brand(text: str, fallback: str = "Speed iT") -> str:
    """Normalize stylized Unicode letters (e.g. mathematical bold) and strip unsupported symbols."""
    norm = unicodedata.normalize("NFKC", text or "").strip()
    cleaned = "".join(
        ch for ch in norm
        if ch.isascii() and ch.isprintable() or ("\u0600" <= ch <= "\u06FF") or ch in " ·-_"
    ).strip()
    return cleaned or fallback


def _draw_brand_text(
    draw: ImageDraw.ImageDraw,
    pos: tuple[int, int],
    text: str,
    size: int,
    fill: str,
    *,
    uppercase: bool = False,
) -> int:
    """Draw brand name using Vazirmatn for Persian/Arabic or Outfit for Latin; return text width."""
    txt = _clean_brand(text)
    has_persian = any("\u0600" <= ch <= "\u06FF" for ch in txt)
    if has_persian:
        try:
            import arabic_reshaper
            from bidi.algorithm import get_display
            from app.utils.qrcard import _font_bytes

            shaped = get_display(arabic_reshaper.reshape(txt))
            vf = ImageFont.truetype(io.BytesIO(_font_bytes("Vazirmatn-Bold")), size=size)
            draw.text(pos, shaped, font=vf, fill=fill)
            return int(draw.textbbox((0, 0), shaped, font=vf)[2])
        except Exception:
            pass
    latin = txt.upper() if uppercase else txt
    f = _font("Outfit-Bold.ttf", size, 700)
    draw.text(pos, latin, font=f, fill=fill)
    return int(draw.textbbox((0, 0), latin, font=f)[2])


def _vector_flag(cc: str, w: int = 22, h: int = 16) -> Image.Image | None:
    """Crisp fallback mini-flag for environments without NotoColorEmoji.ttf (e.g. cPanel)."""
    code = (cc or "").strip().upper()
    im = Image.new("RGBA", (w, h), (226, 232, 240, 255))
    d = ImageDraw.Draw(im)
    # Horizontal 3-band flags
    h_tri = {
        "DE": ("#111827", "#DC2626", "#FACC15"),
        "IR": ("#16A34A", "#FFFFFF", "#DC2626"),
        "HU": ("#DC2626", "#FFFFFF", "#16A34A"),
        "BG": ("#FFFFFF", "#16A34A", "#DC2626"),
        "AT": ("#DC2626", "#FFFFFF", "#DC2626"),
        "NL": ("#DC2626", "#FFFFFF", "#1D4ED8"),
        "RU": ("#FFFFFF", "#1D4ED8", "#DC2626"),
        "ES": ("#DC2626", "#FACC15", "#DC2626"),
        "AZ": ("#0284C7", "#DC2626", "#16A34A"),
        "IN": ("#F97316", "#FFFFFF", "#16A34A"),
        "RS": ("#DC2626", "#1D4ED8", "#FFFFFF"),
        "SI": ("#FFFFFF", "#1D4ED8", "#DC2626"),
        "LU": ("#DC2626", "#FFFFFF", "#38BDF8"),
    }
    # Vertical 3-band flags
    v_tri = {
        "FR": ("#1D4ED8", "#FFFFFF", "#DC2626"),
        "IT": ("#16A34A", "#FFFFFF", "#DC2626"),
        "RO": ("#1D4ED8", "#FACC15", "#DC2626"),
        "MD": ("#1D4ED8", "#FACC15", "#DC2626"),
        "BE": ("#111827", "#FACC15", "#DC2626"),
        "IE": ("#16A34A", "#FFFFFF", "#F97316"),
        "CA": ("#DC2626", "#FFFFFF", "#DC2626"),
    }
    if code in h_tri:
        c1, c2, c3 = h_tri[code]
        b = h // 3
        d.rectangle((0, 0, w, b), fill=c1)
        d.rectangle((0, b, w, b * 2), fill=c2)
        d.rectangle((0, b * 2, w, h), fill=c3)
        return im
    if code in v_tri:
        c1, c2, c3 = v_tri[code]
        b = w // 3
        d.rectangle((0, 0, b, h), fill=c1)
        d.rectangle((b, 0, b * 2, h), fill=c2)
        d.rectangle((b * 2, 0, w, h), fill=c3)
        return im
    if code in ("PL", "ID", "MC", "SG"):
        top = "#FFFFFF" if code == "PL" else "#DC2626"
        bot = "#DC2626" if code == "PL" else "#FFFFFF"
        d.rectangle((0, 0, w, h // 2), fill=top)
        d.rectangle((0, h // 2, w, h), fill=bot)
        return im
    if code == "UA":
        d.rectangle((0, 0, w, h // 2), fill="#0284C7")
        d.rectangle((0, h // 2, w, h), fill="#FACC15")
        return im
    if code in ("SE", "FI", "NO", "DK", "CH", "GB"):
        bg = {"SE": "#0284C7", "FI": "#FFFFFF", "NO": "#DC2626", "DK": "#DC2626", "CH": "#DC2626", "GB": "#1E3A8A"}[code]
        fg = {"SE": "#FACC15", "FI": "#1D4ED8", "NO": "#FFFFFF", "DK": "#FFFFFF", "CH": "#FFFFFF", "GB": "#DC2626"}[code]
        d.rectangle((0, 0, w, h), fill=bg)
        if code == "CH":
            d.rectangle((w // 2 - 2, 3, w // 2 + 2, h - 3), fill=fg)
            d.rectangle((6, h // 2 - 2, w - 6, h // 2 + 2), fill=fg)
        else:
            d.rectangle((6, 0, 9, h), fill=fg)
            d.rectangle((0, h // 2 - 2, w, h // 2 + 2), fill=fg)
        return im
    if code in ("TR", "VN", "HK", "CN"):
        d.rectangle((0, 0, w, h), fill="#DC2626")
        col = "#FFFFFF" if code in ("TR", "HK") else "#FACC15"
        d.ellipse((w // 2 - 4, h // 2 - 4, w // 2 + 4, h // 2 + 4), fill=col)
        return im
    if code == "JP":
        d.rectangle((0, 0, w, h), fill="#FFFFFF")
        d.ellipse((w // 2 - 4, h // 2 - 4, w // 2 + 4, h // 2 + 4), fill="#DC2626")
        return im
    if code == "US":
        for i in range(0, h, 2):
            d.rectangle((0, i, w, i + 1), fill="#DC2626" if (i // 2) % 2 == 0 else "#FFFFFF")
        d.rectangle((0, 0, w // 2, h // 2), fill="#1E3A8A")
        return im
    if code == "BR":
        d.rectangle((0, 0, w, h), fill="#16A34A")
        d.polygon([(w // 2, 2), (w - 3, h // 2), (w // 2, h - 2), (3, h // 2)], fill="#FACC15")
        d.ellipse((w // 2 - 3, h // 2 - 3, w // 2 + 3, h // 2 + 3), fill="#1D4ED8")
        return im
    if code in ("PT", "KZ", "IL", "AE"):
        bg = {"PT": "#16A34A", "KZ": "#0EA5E9", "IL": "#FFFFFF", "AE": "#16A34A"}[code]
        d.rectangle((0, 0, w, h), fill=bg)
        if code == "IL":
            d.rectangle((0, 2, w, 4), fill="#1D4ED8")
            d.rectangle((0, h - 4, w, h - 2), fill="#1D4ED8")
        elif code == "PT":
            d.rectangle((0, 0, w // 3, h), fill="#16A34A")
            d.rectangle((w // 3, 0, w, h), fill="#DC2626")
        return im
    return None


@lru_cache(maxsize=128)
def _flag_icon(cc: str, w: int = 22, h: int = 16) -> Image.Image | None:
    if EMOJI_FONT_PATH.exists():
        try:
            ef = ImageFont.truetype(str(EMOJI_FONT_PATH), size=109)
            tmp = Image.new("RGBA", (160, 130), (0, 0, 0, 0))
            d = ImageDraw.Draw(tmp)
            d.text((0, 0), _cc_to_flag(cc), font=ef, embedded_color=True)
            bbox = tmp.getbbox()
            if bbox:
                return tmp.crop(bbox).resize((w, h), Image.Resampling.LANCZOS)
        except Exception:
            pass
    return _vector_flag(cc, w, h)


def _font(name: str, size: int, weight: int | None = None) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = FONTS_DIR / name
    if not path.exists():
        fallback = FONTS_DIR / ("DejaVuSans-Bold.ttf" if (weight or 400) >= 600 else "DejaVuSans.ttf")
        path = fallback
    if path.exists():
        f = ImageFont.truetype(str(path), size=size)
        if weight is not None:
            try:
                f.set_variation_by_axes([weight])
            except Exception:
                pass
        return f
    return ImageFont.load_default()


@dataclass(slots=True)
class NodeResult:
    region: str  # "EUROPE" | "ASIA & MIDDLE EAST" | "AMERICAS" | "OTHER"
    cc: str
    label: str
    avg_ms: float | None
    ok_blocks: int
    total_blocks: int = 4


@dataclass(slots=True)
class CheckHostReport:
    target: str
    target_kind: str        # "DOMAIN" | "IP"
    probe_label: str        # "ICMP PING" | "HTTP" | "TCP · 443" | "UDP · 53" | "DNS"
    resolved_ip: str
    network_name: str
    asn: str
    country: str
    prefix: str
    risk_label: str         # e.g. "LOW  0/100"
    timestamp_str: str      # e.g. "2026-12-14 · 20:42 UTC"
    brand_name: str         # auto-detected bot name (uppercased in header)
    bot_handle: str         # auto-detected @username
    elapsed_sec: float
    nodes: list[NodeResult]


def _latency_color(ms: float | None, ok_blocks: int) -> str:
    if ok_blocks == 0 or ms is None or ms >= 250:
        return "#EF4444"  # Red: timeout / high latency
    if ms < 100:
        return "#10B981"  # Green: optimal
    return "#F59E0B"      # Yellow/Amber: moderate


def _draw_rrect(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    radius: int,
    fill: str | None = None,
    outline: str | None = None,
    width: int = 1,
) -> None:
    draw.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def _draw_pill(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    *,
    bg: str,
    fg: str,
    border: str | None = None,
    px: int = 12,
    py: int = 5,
) -> int:
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    w, h = tw + px * 2, th + py * 2 + 2
    _draw_rrect(draw, (x, y, x + w, y + h), radius=8, fill=bg, outline=border, width=1)
    draw.text((x + px, y + py - 1), text, font=font, fill=fg)
    return x + w


def _draw_fixed_emblem(draw: ImageDraw.ImageDraw, x: int, y: int, size: int = 40) -> None:
    """Draw a sleek minimal Black & Gold twin-chevron speed crest next to the brand name."""
    _draw_rrect(draw, (x, y, x + size, y + size), radius=11, fill="#F59E0B", outline="#FDE68A", width=1)
    _draw_rrect(draw, (x + 3, y + 3, x + size - 3, y + size - 3), radius=8, fill="#111111")
    cx, cy = x + size // 2, y + size // 2
    # Twin golden speed chevrons (>>)
    c1 = [
        (cx - 10, cy - 8),
        (cx - 5, cy - 8),
        (cx + 1, cy),
        (cx - 5, cy + 8),
        (cx - 10, cy + 8),
        (cx - 4, cy),
    ]
    c2 = [
        (cx - 1, cy - 8),
        (cx + 4, cy - 8),
        (cx + 10, cy),
        (cx + 4, cy + 8),
        (cx - 1, cy + 8),
        (cx + 5, cy),
    ]
    draw.polygon(c1, fill="#F59E0B")
    draw.polygon(c2, fill="#FDE68A")


def render_report_png(report: CheckHostReport) -> bytes:
    """Render the Check-Host report PNG with a Black & Gold header and crisp 3-column body."""
    W = 1600
    PAD = 36

    # Fonts (Outfit + Plus Jakarta Sans + IBM Plex Mono)
    f_brand = _font("Outfit-Bold.ttf", 20, 700)
    f_sub_brand = _font("PlusJakartaSans.ttf", 12, 600)
    f_title = _font("Outfit-Bold.ttf", 46, 700)
    f_pill = _font("PlusJakartaSans.ttf", 12, 700)
    f_card_lbl = _font("PlusJakartaSans.ttf", 11, 700)
    f_card_val = _font("Outfit-Bold.ttf", 16, 700)
    f_kpi_lbl = _font("PlusJakartaSans.ttf", 11, 700)
    f_kpi_val = _font("Outfit-Bold.ttf", 31, 700)
    f_kpi_sub = _font("PlusJakartaSans.ttf", 12, 500)
    f_sec_hdr = _font("Outfit-Bold.ttf", 15, 700)
    f_sec_sub = _font("IBMPlexMono-Bold.ttf", 12)
    f_node = _font("PlusJakartaSans.ttf", 13, 500)
    f_node_cc = _font("IBMPlexMono-Bold.ttf", 11)
    f_node_ms = _font("IBMPlexMono-Bold.ttf", 13)
    f_legend = _font("PlusJakartaSans.ttf", 12, 600)
    f_footer = _font("PlusJakartaSans.ttf", 12, 500)

    # Group nodes into 3 balanced columns
    eu = [n for n in report.nodes if n.region == "EUROPE"]
    asia = [n for n in report.nodes if n.region == "ASIA & MIDDLE EAST"]
    amer = [n for n in report.nodes if n.region in ("AMERICAS", "OTHER")]

    col1_blocks: list[tuple[str, list[NodeResult]]] = []
    col2_blocks: list[tuple[str, list[NodeResult]]] = []
    col3_blocks: list[tuple[str, list[NodeResult]]] = []

    if len(eu) > 14:
        target_col = max(14, (len(eu) + len(asia) + len(amer) + 2) // 3)
        split = min(len(eu), max((len(eu) + 1) // 2, target_col))
        col1_blocks.append(("EUROPE", eu[:split]))
        if asia:
            col2_blocks.append(("ASIA & MIDDLE EAST", asia))
        if split < len(eu):
            col3_blocks.append(("EUROPE (CONT.)", eu[split:]))
        if amer:
            col3_blocks.append(("AMERICAS", amer))
    else:
        if eu:
            col1_blocks.append(("EUROPE", eu))
        if asia:
            col2_blocks.append(("ASIA & MIDDLE EAST", asia))
        if amer:
            col3_blocks.append(("AMERICAS", amer))

    ROW_H = 31
    SEC_HDR_H = 34

    def _col_height(blocks: list[tuple[str, list[NodeResult]]]) -> int:
        if not blocks:
            return 0
        h = 0
        for idx, (_, items) in enumerate(blocks):
            if idx > 0:
                h += 18
            h += SEC_HDR_H + len(items) * ROW_H + 10
        return h

    grid_h = max(_col_height(col1_blocks), _col_height(col2_blocks), _col_height(col3_blocks), 160)

    HEADER_H = 228
    KPI_H = 172
    FOOTER_H = 52
    H = HEADER_H + KPI_H + grid_h + FOOTER_H + 24

    img = Image.new("RGBA", (W, H), "#F1F5F9")
    draw = ImageDraw.Draw(img)

    # ------------------------------------------------------------ 1. Black & Gold Header
    for y in range(HEADER_H):
        t = y / max(HEADER_H - 1, 1)
        r = int(9 + (24 - 9) * t)
        g = int(9 + (20 - 9) * t)
        b = int(11 + (15 - 11) * t)
        draw.line([(0, y), (W, y)], fill=(r, g, b))

    # Gold top accent bar + subtle gold bottom border on header
    draw.rectangle((0, 0, W, 4), fill="#F59E0B")
    draw.line([(0, HEADER_H - 1), (W, HEADER_H - 1)], fill="#D97706", width=2)

    # Fixed sleek logo + auto-detected brand name (supports Latin, stylized Unicode, and Persian)
    _draw_fixed_emblem(draw, PAD, 20, size=38)
    bt_w = _draw_brand_text(draw, (PAD + 50, 22), report.brand_name, 20, "#FDE68A", uppercase=True)
    draw.text((PAD + 50 + bt_w + 16, 27), "NETWORK REPORT  ·  CHECK-HOST", font=f_sub_brand, fill="#A8A29E")

    # Timestamp (top-right)
    ts_bbox = draw.textbbox((0, 0), report.timestamp_str, font=f_sub_brand)
    draw.text((W - PAD - (ts_bbox[2] - ts_bbox[0]), 27), report.timestamp_str, font=f_sub_brand, fill="#D6D3D1")

    # Target Hostname / IP
    draw.text((PAD, 76), report.target[:36], font=f_title, fill="#FFFFFF")

    # Status pills under target
    ok_nodes = [n for n in report.nodes if n.ok_blocks > 0 and n.avg_ms is not None]
    total_nodes = len(report.nodes)
    reach_pct = int(round((len(ok_nodes) / total_nodes) * 100)) if total_nodes else 0
    healthy = reach_pct >= 80

    px = PAD
    py = 148
    px = _draw_pill(draw, px, py, report.target_kind, f_pill, bg="#292524", fg="#FDE68A", border="#D97706") + 10
    px = _draw_pill(draw, px, py, report.probe_label, f_pill, bg="#1C1917", fg="#F59E0B", border="#78350F") + 10
    px = _draw_pill(
        draw,
        px,
        py,
        "● HEALTHY" if healthy else "● DEGRADED",
        f_pill,
        bg="#064E3B" if healthy else "#7F1D1D",
        fg="#6EE7B7" if healthy else "#FCA5A5",
        border="#10B981" if healthy else "#EF4444",
    ) + 10
    if report.resolved_ip:
        _draw_pill(draw, px, py, f"→ {report.resolved_ip}", f_pill, bg="#1C1917", fg="#E7E5E4", border="#44403C")

    # Right-side 2x2 Black & Gold Info Cards in Header
    card_w1, card_w2 = 340, 210
    card_h = 64
    gx2 = W - PAD - card_w2
    gx1 = gx2 - 14 - card_w1
    gy1, gy2 = 68, 68 + card_h + 12

    info_cards = [
        (gx1, gy1, card_w1, "NETWORK / ISP", report.network_name[:32] or "—"),
        (gx2, gy1, card_w2, "IP RISK", report.risk_label),
        (gx1, gy2, card_w1, "LOCATION & ASN", f"{report.country}  ·  {report.asn}"[:32]),
        (gx2, gy2, card_w2, "PREFIX", report.prefix[:22] or "—"),
    ]
    for cx, cy, cw, lbl, val in info_cards:
        _draw_rrect(draw, (cx, cy, cx + cw, cy + card_h), radius=12, fill="#181512", outline="#78350F", width=1)
        draw.text((cx + 14, cy + 11), lbl, font=f_card_lbl, fill="#A8A29E")
        val_color = "#34D399" if lbl == "IP RISK" and "LOW" in val else "#FEF3C7"
        draw.text((cx + 14, cy + 31), val, font=f_card_val, fill=val_color)

    # ------------------------------------------------------------ 2. KPI Summary Strip
    ky = HEADER_H + 18
    _draw_rrect(draw, (PAD, ky, W - PAD, ky + KPI_H - 18), radius=14, fill="#FFFFFF", outline="#E2E8F0", width=1)

    # Reachability Donut Ring
    cx, cy, r_out = PAD + 66, ky + 58, 36
    ring_color = "#10B981" if reach_pct >= 80 else ("#F59E0B" if reach_pct >= 40 else "#EF4444")
    draw.arc((cx - r_out, cy - r_out, cx + r_out, cy + r_out), start=0, end=360, fill="#E2E8F0", width=8)
    if reach_pct > 0:
        end_angle = -90 + int(360 * (reach_pct / 100.0))
        draw.arc((cx - r_out, cy - r_out, cx + r_out, cy + r_out), start=-90, end=end_angle, fill=ring_color, width=8)
    pct_txt = f"{reach_pct}%"
    pb = draw.textbbox((0, 0), pct_txt, font=_font("SpaceGrotesk-Bold.ttf", 19, 700))
    draw.text((cx - (pb[2] - pb[0]) // 2, cy - (pb[3] - pb[1]) // 2 - 2), pct_txt, font=_font("SpaceGrotesk-Bold.ttf", 19, 700), fill="#0F172A")

    rx = PAD + 122
    draw.text((rx, ky + 22), "REACHABLE", font=f_kpi_lbl, fill="#64748B")
    draw.text((rx, ky + 40), f"{len(ok_nodes)}", font=f_kpi_val, fill="#0F172A")
    ok_w = draw.textbbox((0, 0), f"{len(ok_nodes)}", font=f_kpi_val)[2]
    draw.text((rx + ok_w + 6, ky + 52), f"/ {total_nodes}", font=_font("Inter-Regular.ttf", 16, 500), fill="#64748B")
    failed_cnt = total_nodes - len(ok_nodes)
    draw.text((rx, ky + 80), f"{failed_cnt} failed · {len(ok_nodes)} online", font=f_kpi_sub, fill="#94A3B8")

    latencies = sorted(n.avg_ms for n in ok_nodes if n.avg_ms is not None)
    avg_ms = sum(latencies) / len(latencies) if latencies else 0.0
    med_ms = latencies[len(latencies) // 2] if latencies else 0.0
    total_pkts = sum(n.total_blocks for n in report.nodes)
    ok_pkts = sum(n.ok_blocks for n in report.nodes)
    loss_pct = ((total_pkts - ok_pkts) / total_pkts * 100.0) if total_pkts else 0.0

    ax = PAD + 340
    draw.text((ax, ky + 22), "AVERAGE", font=f_kpi_lbl, fill="#64748B")
    draw.text((ax, ky + 40), f"{avg_ms:.1f} ms" if latencies else "—", font=f_kpi_val, fill="#0F172A")
    draw.text((ax, ky + 80), f"Median {med_ms:.1f} ms" if latencies else "No replies", font=f_kpi_sub, fill="#94A3B8")

    lx = PAD + 610
    draw.text((lx, ky + 22), "PACKET LOSS", font=f_kpi_lbl, fill="#64748B")
    draw.text((lx, ky + 40), f"{loss_pct:.1f}%", font=f_kpi_val, fill="#0F172A" if loss_pct < 5 else "#EF4444")
    draw.text((lx, ky + 80), f"{ok_pkts}/{total_pkts} probes ok", font=f_kpi_sub, fill="#94A3B8")

    ex = PAD + 830
    draw.text((ex, ky + 22), "ELAPSED", font=f_kpi_lbl, fill="#64748B")
    draw.text((ex, ky + 40), f"{report.elapsed_sec:.1f} s", font=f_kpi_val, fill="#0F172A")
    draw.text((ex, ky + 80), "Measurement duration", font=f_kpi_sub, fill="#94A3B8")

    fastest = min(ok_nodes, key=lambda n: n.avg_ms or 999999) if ok_nodes else None
    slowest = max(ok_nodes, key=lambda n: n.avg_ms or 0) if ok_nodes else None
    fx = W - PAD - 470
    _draw_rrect(draw, (fx, ky + 18, W - PAD - 18, ky + 56), radius=8, fill="#ECFDF5", outline="#A7F3D0", width=1)
    draw.text((fx + 14, ky + 30), "FASTEST", font=f_card_lbl, fill="#059669")
    if fastest and fastest.avg_ms is not None:
        draw.text((fx + 90, ky + 28), fastest.label[:24], font=_font("Inter-Regular.ttf", 13, 700), fill="#065F46")
        ms_s = f"{fastest.avg_ms:.1f} ms"
        mb = draw.textbbox((0, 0), ms_s, font=f_node_ms)
        draw.text((W - PAD - 32 - (mb[2] - mb[0]), ky + 29), ms_s, font=f_node_ms, fill="#059669")

    _draw_rrect(draw, (fx, ky + 64, W - PAD - 18, ky + 102), radius=8, fill="#FFFBEB", outline="#FDE68A", width=1)
    draw.text((fx + 14, ky + 76), "SLOWEST", font=f_card_lbl, fill="#D97706")
    if slowest and slowest.avg_ms is not None:
        draw.text((fx + 90, ky + 74), slowest.label[:24], font=_font("Inter-Regular.ttf", 13, 700), fill="#92400E")
        ms_s = f"{slowest.avg_ms:.1f} ms"
        mb = draw.textbbox((0, 0), ms_s, font=f_node_ms)
        draw.text((W - PAD - 32 - (mb[2] - mb[0]), ky + 75), ms_s, font=f_node_ms, fill="#D97706")

    # Segmented 3-state status meter (Green / Yellow / Red)
    b_green = sum(1 for n in ok_nodes if (n.avg_ms or 0) < 100)
    b_yellow = sum(1 for n in ok_nodes if 100 <= (n.avg_ms or 0) < 250)
    b_red = sum(1 for n in report.nodes if n.ok_blocks == 0 or n.avg_ms is None or (n.avg_ms or 0) >= 250)

    bar_x1, bar_x2 = PAD + 20, W - PAD - 20
    bar_y = ky + 114
    bar_w = bar_x2 - bar_x1
    _draw_rrect(draw, (bar_x1, bar_y, bar_x2, bar_y + 10), radius=5, fill="#E2E8F0")

    segments = [
        (b_green, "#10B981", "#ECFDF5", "#065F46", "#A7F3D0", f"OPTIMAL < 100ms  ·  {b_green}"),
        (b_yellow, "#F59E0B", "#FFFBEB", "#92400E", "#FDE68A", f"MODERATE 100–250ms  ·  {b_yellow}"),
        (b_red, "#EF4444", "#FEF2F2", "#991B1B", "#FECACA", f"HIGH / LOSS >= 250ms  ·  {b_red}"),
    ]
    cur_x = bar_x1
    denom = max(total_nodes, 1)
    active_segs = [(cnt, col) for cnt, col, *_ in segments if cnt > 0]
    for idx, (cnt, col) in enumerate(active_segs):
        seg_w = int(bar_w * (cnt / denom)) if idx < len(active_segs) - 1 else (bar_x2 - cur_x)
        seg_w = max(seg_w, 8)
        _draw_rrect(draw, (cur_x, bar_y, min(cur_x + seg_w - 2, bar_x2), bar_y + 10), radius=5, fill=col)
        cur_x += seg_w

    leg_x = bar_x1
    leg_y = ky + 129
    for _, col, bg, fg, bdr, lbl in segments:
        lb = draw.textbbox((0, 0), lbl, font=f_legend)
        pw = (lb[2] - lb[0]) + 32
        _draw_rrect(draw, (leg_x, leg_y - 2, leg_x + pw, leg_y + 20), radius=6, fill=bg, outline=bdr, width=1)
        draw.ellipse((leg_x + 9, leg_y + 5, leg_x + 17, leg_y + 13), fill=col)
        draw.text((leg_x + 22, leg_y + 1), lbl, font=f_legend, fill=fg)
        leg_x += pw + 12

    # ------------------------------------------------------------ 3. Regional Node Columns
    gy = ky + KPI_H
    col_gap = 22
    col_w = (W - PAD * 2 - gap * 2 if (gap := col_gap) else 0) // 3
    cols = [col1_blocks, col2_blocks, col3_blocks]

    for c_idx, blocks in enumerate(cols):
        if not blocks:
            continue
        x0 = PAD + c_idx * (col_w + col_gap)
        y0 = gy
        _draw_rrect(draw, (x0, y0, x0 + col_w, y0 + grid_h), radius=14, fill="#FFFFFF", outline="#E2E8F0", width=1)

        cur_y = y0 + 12
        for b_idx, (title, items) in enumerate(blocks):
            if b_idx > 0:
                cur_y += 14
            ok_in_reg = [n for n in items if n.ok_blocks > 0 and n.avg_ms is not None]
            reg_avg = (sum(n.avg_ms or 0 for n in ok_in_reg) / len(ok_in_reg)) if ok_in_reg else 0.0
            draw.text((x0 + 16, cur_y), title, font=f_sec_hdr, fill="#0F172A")
            stat_s = f"{len(ok_in_reg)}/{len(items)} OK · avg {reg_avg:.1f} ms" if ok_in_reg else f"0/{len(items)} OK"
            sb = draw.textbbox((0, 0), stat_s, font=f_sec_sub)
            draw.text((x0 + col_w - 16 - (sb[2] - sb[0]), cur_y + 1), stat_s, font=f_sec_sub, fill="#64748B")
            draw.line([(x0 + 16, cur_y + 24), (x0 + col_w - 16, cur_y + 24)], fill="#E2E8F0", width=1)
            cur_y += SEC_HDR_H

            for r_idx, node in enumerate(items):
                if r_idx % 2 == 1:
                    _draw_rrect(draw, (x0 + 10, cur_y - 2, x0 + col_w - 10, cur_y + ROW_H - 4), radius=6, fill="#F8FAFC")
                col = _latency_color(node.avg_ms, node.ok_blocks)
                draw.ellipse((x0 + 18, cur_y + 9, x0 + 25, cur_y + 16), fill=col)
                flag_im = _flag_icon(node.cc, 22, 16)
                if flag_im is not None:
                    img.alpha_composite(flag_im, (x0 + 34, cur_y + 4))
                else:
                    _draw_rrect(draw, (x0 + 34, cur_y + 3, x0 + 58, cur_y + 21), radius=4, fill="#E2E8F0")
                    cc_txt = (node.cc or "--")[:2].upper()
                    cb = draw.textbbox((0, 0), cc_txt, font=f_node_cc)
                    draw.text((x0 + 46 - (cb[2] - cb[0]) // 2, cur_y + 5), cc_txt, font=f_node_cc, fill="#334155")
                draw.text((x0 + 66, cur_y + 5), node.label[:28], font=f_node, fill="#1E293B")
                ms_txt = f"{node.avg_ms:.1f} ms" if (node.avg_ms is not None and node.ok_blocks > 0) else "timeout"
                mb = draw.textbbox((0, 0), ms_txt, font=f_node_ms)
                blocks_x = x0 + col_w - 16 - (node.total_blocks * 9)
                draw.text((blocks_x - 12 - (mb[2] - mb[0]), cur_y + 5), ms_txt, font=f_node_ms, fill=col)
                for bi in range(node.total_blocks):
                    bx = blocks_x + bi * 9
                    bfill = col if bi < node.ok_blocks else "#E2E8F0"
                    _draw_rrect(draw, (bx, cur_y + 6, bx + 6, cur_y + 19), radius=2, fill=bfill)
                cur_y += ROW_H

    # ------------------------------------------------------------ 4. Footer (auto bot handle & brand)
    fy = H - FOOTER_H + 10
    draw.line([(PAD, fy - 8), (W - PAD, fy - 8)], fill="#CBD5E1", width=1)
    handle = report.bot_handle if report.bot_handle.startswith("@") else f"@{report.bot_handle}"
    hw = _draw_brand_text(draw, (PAD, fy + 4), f"{handle}  ·  {_clean_brand(report.brand_name)}", 12, "#334155")
    _ = hw
    legend_right = "● dot = latency status   ·   ▪▪▪▪ blocks = packets received (of 4)   ·   network diagnostics"
    rb = draw.textbbox((0, 0), legend_right, font=f_footer)
    draw.text((W - PAD - (rb[2] - rb[0]), fy + 4), legend_right, font=f_footer, fill="#64748B")

    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="PNG", optimize=True)
    return buf.getvalue()
