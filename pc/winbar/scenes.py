"""Scene renderers for WinBAR.

Every scene paints directly into the target device aspect ratio, so the phone
shows an edge-to-edge dashboard instead of a letterboxed desktop.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from PIL import Image, ImageDraw, ImageFilter

from .app_launcher import compact_target
from .capture import make_desktop_mirror, make_desktop_strip
from .config import Config
from .fontutil import font
from .media_bridge import MediaInfo, format_time
from .system_info import SystemStats
from .weather import WeatherInfo

# Brand palette
INK = (8, 12, 24)
PANEL = (14, 22, 40)
PANEL_2 = (19, 29, 50)
LINE = (34, 48, 76)
TEXT = (243, 247, 252)
MUTED = (142, 156, 184)
FAINT = (92, 108, 138)
MINT = (94, 234, 212)
AMBER = (255, 180, 84)
LILAC = (167, 139, 250)
CORAL = (251, 113, 133)
GREEN = (74, 222, 128)
SKY = (96, 165, 250)


@dataclass
class RenderContext:
    width: int
    height: int
    now: datetime
    hostname: str
    ips: list[str]
    port: int
    pin: str
    version: str
    stats: SystemStats
    cpu_history: list[float]
    clients: list[dict] = field(default_factory=list)
    config: Config = field(default_factory=Config)
    grab: Callable[[], Image.Image | None] | None = None
    grab_error: Callable[[], str] | str = ""
    frames_published: int = 0
    weather: WeatherInfo = field(default_factory=WeatherInfo)
    media: MediaInfo = field(default_factory=MediaInfo)
    volume: float = 0.0
    muted: bool = False
    audio_available: bool = False
    notice: str = ""
    notice_id: str = ""
    notice_error: bool = False
    hotspots: list[dict] = field(default_factory=list)


def grab_error_text(ctx: RenderContext) -> str:
    error = ctx.grab_error
    if callable(error):
        try:
            return error() or ""
        except Exception:  # noqa: BLE001
            return ""
    return error or ""


# --------------------------------------------------------------------------- helpers
def lerp(a: float, b: float, t: float) -> int:
    return int(round(a + (b - a) * t))


def lerp_color(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (lerp(c1[0], c2[0], t), lerp(c1[1], c2[1], t), lerp(c1[2], c2[2], t))


def hex_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return (int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16))


def vertical_gradient(w: int, h: int, top: tuple[int, int, int], bottom: tuple[int, int, int]) -> Image.Image:
    img = Image.new("RGB", (w, h), top)
    draw = ImageDraw.Draw(img)
    for y in range(h):
        draw.line([(0, y), (w, y)], fill=lerp_color(top, bottom, y / max(1, h - 1)))
    return img


def add_glows(
    base: Image.Image,
    blobs: list[tuple[tuple[float, float, float, float], tuple[int, int, int, int]]],
    blur: float,
) -> Image.Image:
    """Composite soft colored blobs onto base; rectangles are fractions of w/h."""
    w, h = base.size
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for (x0, y0, x1, y1), color in blobs:
        gd.ellipse([x0 * w, y0 * h, x1 * w, y1 * h], fill=color)
    if blur > 0:
        glow = glow.filter(ImageFilter.GaussianBlur(radius=blur))
    return Image.alpha_composite(base.convert("RGBA"), glow).convert("RGB")


def tracked_text(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    fnt,
    fill,
    tracking: float = 0.0,
    anchor_right: bool = False,
) -> float:
    """Draw text with letter spacing; returns the right edge x."""
    if anchor_right:
        widths = [draw.textlength(ch, font=fnt) for ch in text]
        total = sum(widths) + tracking * max(0, len(text) - 1)
        x = xy[0] - total
    else:
        x = xy[0]
    y = xy[1]
    for ch in text:
        draw.text((x, y), ch, font=fnt, fill=fill)
        x += draw.textlength(ch, font=fnt) + tracking
    return x - (tracking if text else 0)


def fit_font(draw: ImageDraw.ImageDraw, text: str, role: str, start_size: float, max_width: float, min_size: float = 10):
    size = float(start_size)
    while size > min_size:
        candidate = font(role, size)
        if draw.textlength(text, font=candidate) <= max_width:
            return candidate
        size -= max(1.0, size * 0.03)
    return font(role, min_size)


def truncate_text(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: float) -> str:
    if draw.textlength(text, font=fnt) <= max_width:
        return text
    ellipsis = "…"
    while text and draw.textlength(text + ellipsis, font=fnt) > max_width:
        text = text[:-1]
    return text.rstrip() + ellipsis


def wrap_text(draw: ImageDraw.ImageDraw, text: str, fnt, max_width: float) -> list[str]:
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if draw.textlength(trial, font=fnt) <= max_width or not current:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def draw_progress(
    draw: ImageDraw.ImageDraw,
    x: float,
    y: float,
    w: float,
    h: float,
    fraction: float,
    color: tuple[int, int, int],
    track: tuple[int, int, int] = (24, 36, 60),
) -> None:
    radius = h / 2
    draw.rounded_rectangle([x, y, x + w, y + h], radius=radius, fill=track)
    fraction = max(0.0, min(1.0, fraction))
    if fraction > 0.005:
        min_w = min(w, h)
        fill_w = max(min_w, w * fraction)
        draw.rounded_rectangle([x, y, x + fill_w, y + h], radius=radius, fill=color)


def format_uptime(seconds: float) -> str:
    seconds = int(max(0, seconds))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    if days > 0:
        return f"{days}d {hours}h"
    if hours > 0:
        return f"{hours}h {minutes}m"
    return f"{minutes}m"


def draw_logo(draw: ImageDraw.ImageDraw, x: float, y: float, size: float) -> None:
    """WinBAR tile mark: gradient-bordered rounded square with the phone-and-bar glyph."""
    k = size / 409.0

    def p(u: float, v: float) -> tuple[float, float]:
        return (x + u * k, y + v * k)

    edge = max(1, int(round(size * 0.055)))
    draw.rounded_rectangle([x, y, x + size, y + size], radius=size * 0.22, fill=(8, 23, 50), outline=(40, 162, 255), width=edge)

    # Phone body and outline.
    draw.rounded_rectangle([p(82, 107), p(327, 240)], radius=48 * k, fill=(7, 24, 48), outline=(44, 144, 255), width=max(1, int(round(14 * k))))
    draw.ellipse([p(197, 142.5), p(212, 157.5)], fill=(86, 124, 230))

    # Stretched bar over the lower phone edge.
    draw.rounded_rectangle([p(29, 193), p(380, 302)], radius=50 * k, fill=(7, 20, 44), outline=(104, 104, 255), width=max(1, int(round(14 * k))))

    # Windows logo panes.
    cyan = (30, 214, 255)
    for x0, y0, x1, y1 in ((62, 231, 84, 248), (88, 227, 110, 245), (61, 251, 83, 268), (88, 249, 110, 266)):
        draw.rectangle([p(x0, y0), p(x1, y1)], fill=cyan)

    # Separator + clock + cloud.
    draw.rounded_rectangle([p(132.5, 224), p(136.3, 272)], radius=max(1, 1.9 * k), fill=(112, 235, 250))
    draw.ellipse([p(155.5, 228.5), p(194.5, 267.5)], outline=(240, 238, 255), width=max(1, int(round(4.4 * k))))
    draw.line([p(174.5, 237.5), p(174.5, 249.5), p(185.5, 259.0)], fill=(240, 238, 255), width=max(1, int(round(4.4 * k))), joint="curve")
    draw.ellipse([p(223, 231.5), p(249.5, 254.5)], outline=(232, 230, 255), width=max(1, int(round(4.1 * k))))
    draw.rounded_rectangle([p(207, 249), p(256, 268)], radius=9.5 * k, outline=(232, 230, 255), width=max(1, int(round(4.1 * k))))

    # Music note + signal bars.
    lavender = (201, 184, 255)
    note_w = max(1, int(round(6.2 * k)))
    draw.ellipse([p(274, 251), p(288, 265)], fill=lavender)
    draw.ellipse([p(291.5, 247.5), p(305.5, 261.5)], fill=lavender)
    draw.line([p(283, 258), p(283, 231)], fill=lavender, width=note_w)
    draw.line([p(300.5, 254.5), p(300.5, 226)], fill=lavender, width=note_w)
    draw.line([p(283, 232), p(300.5, 226)], fill=lavender, width=note_w)
    for bx, top in ((319.5, 250), (330.5, 242), (341.5, 234), (352.5, 224)):
        draw.rounded_rectangle([p(bx, top), p(bx + 6.6, 267)], radius=3.3 * k, fill=lavender)


def error_frame(w: int, h: int, title: str, detail: str, hint: str = "") -> Image.Image:
    s = h / 738.0
    img = add_glows(
        vertical_gradient(w, h, (14, 14, 26), (8, 12, 24)),
        [((0.62, -0.4, 1.1, 0.6), (255, 150, 80, 46))],
        blur=h * 0.15,
    )
    d = ImageDraw.Draw(img)
    px, py, pw, ph = int(w * 0.08), int(h * 0.14), int(w * 0.84), int(h * 0.72)
    d.rounded_rectangle([px, py, px + pw, py + ph], radius=26 * s, fill=(18, 22, 38), outline=(54, 48, 74), width=max(1, int(2 * s)))
    cx, cy = px + pw // 2, py + int(ph * 0.27)
    radius = int(34 * s)
    d.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=(48, 34, 30), outline=AMBER, width=max(2, int(3 * s)))
    bang = font("black", 42 * s)
    d.text((cx, cy - 2 * s), "!", font=bang, fill=AMBER, anchor="mm")
    tf = fit_font(d, title, "semibold", 34 * s, pw * 0.84)
    d.text((cx, cy + 70 * s), title, font=tf, fill=TEXT, anchor="mm")
    df = font("regular", 19 * s)
    lines = wrap_text(d, detail, df, pw * 0.8)[:2]
    for i, line in enumerate(lines):
        d.text((cx, cy + (122 + i * 28) * s), line, font=df, fill=MUTED, anchor="mm")
    if hint:
        hf = font("regular", 17 * s)
        for i, line in enumerate(wrap_text(d, hint, hf, pw * 0.82)[:2]):
            d.text((cx, py + ph - (72 - i * 25) * s), line, font=hf, fill=(214, 170, 112), anchor="mm")
    return img


# --------------------------------------------------------------------------- command center
class CommandCenterScene:
    id = "command"
    title = "Command Center"
    subtitle = "Clock, weather, apps, media, volume & Copilot"
    accent = MINT

    APP_COLORS = (MINT, AMBER, LILAC, CORAL, GREEN, SKY)

    def __init__(self) -> None:
        self._bg_size: tuple[int, int] | None = None
        self._bg: Image.Image | None = None

    def _background(self, w: int, h: int) -> Image.Image:
        if self._bg is not None and self._bg_size == (w, h):
            return self._bg
        s = h / 738.0
        base = add_glows(
            vertical_gradient(w, h, (8, 13, 27), (11, 18, 37)),
            [
                ((-0.14, -0.55, 0.36, 0.92), (24, 170, 158, 64)),
                ((0.72, -0.42, 1.14, 0.72), (118, 86, 245, 52)),
                ((0.36, 0.52, 0.72, 1.42), (255, 148, 64, 24)),
            ],
            blur=h * 0.16,
        )
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        for i in range(1, 16):
            x = int(w * i / 16)
            od.line([(x, 0), (x, h)], fill=(173, 198, 255, 8), width=1)
        for j in range(1, 8):
            y = int(h * j / 8)
            od.line([(0, y), (w, y)], fill=(173, 198, 255, 6), width=1)
        for i in (2, 6, 10, 14):
            od.line([(w * i / 16, 0), (w * i / 16, h)], fill=(173, 198, 255, 11), width=max(1, int(s)))
        base = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")
        self._bg, self._bg_size = base, (w, h)
        return base

    # ------------------------------------------------------------------ entry
    def render(self, ctx: RenderContext) -> Image.Image:
        w, h = ctx.width, ctx.height
        s = h / 738.0
        ctx.hotspots.clear()
        img = self._background(w, h).copy()
        d = ImageDraw.Draw(img)

        mx = w * 0.014
        gap = w * 0.0105
        inner_w = w - 2 * mx
        usable = inner_w - 2 * gap
        w_left = usable * 0.287
        w_mid = usable * 0.287
        w_right = usable - w_left - w_mid
        x_left = mx
        x_mid = x_left + w_left + gap
        x_right = x_mid + w_mid + gap
        top = 18 * s
        bottom = h - 18 * s
        inner_h = bottom - top

        # ------------------------------------------------ left: clock + PC load
        clock_h = 362 * s
        left_gap = 14 * s
        self._draw_clock_card(d, ctx, x_left, top, w_left, clock_h, s)
        self._draw_load_card(d, ctx, x_left, top + clock_h + left_gap, w_left, inner_h - clock_h - left_gap, s)

        # ------------------------------------------------ middle: app buttons
        self._draw_apps(d, ctx, x_mid, top, w_mid, inner_h, s)

        # -------------------------------------- right: media, volume, Copilot
        media_h = 252 * s
        volume_h = 142 * s
        right_gap = 12 * s
        y = top
        self._draw_media_card(d, ctx, x_right, y, w_right, media_h, s)
        y += media_h + right_gap
        self._draw_volume_card(d, ctx, x_right, y, w_right, volume_h, s)
        y += volume_h + right_gap
        self._draw_copilot_card(d, ctx, x_right, y, w_right, bottom - y, s)

        if ctx.notice:
            self._draw_toast(d, ctx, x_mid, w_mid, h, s)
        return img

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _card(d, x, y, w, h, s, fill=PANEL, outline=LINE, radius=20.0) -> None:
        d.rounded_rectangle(
            [x, y, x + w, y + h],
            radius=radius * s,
            fill=fill,
            outline=outline,
            width=max(1, int(round(1.6 * s))),
        )

    @staticmethod
    def _hot(ctx: RenderContext, hid: str, x: float, y: float, w: float, h: float) -> None:
        frame_w = max(1, ctx.width)
        frame_h = max(1, ctx.height)
        nx = max(0.0, min(1.0, x / frame_w))
        ny = max(0.0, min(1.0, y / frame_h))
        nw = max(0.0, min(1.0 - nx, w / frame_w))
        nh = max(0.0, min(1.0 - ny, h / frame_h))
        ctx.hotspots.append(
            {"id": hid, "x": round(nx, 5), "y": round(ny, 5), "w": round(nw, 5), "h": round(nh, 5)}
        )

    @staticmethod
    def _is_active(ctx: RenderContext, hid: str) -> bool:
        return bool(ctx.notice) and ctx.notice_id == hid

    # ---------------------------------------------------------------- clock
    def _draw_clock_card(self, d, ctx: RenderContext, x: float, y: float, w: float, h: float, s: float) -> None:
        self._card(d, x, y, w, h, s)
        pad = 22 * s
        inner_w = w - 2 * pad

        # header: LOCAL TIME + live pill
        cy = y + 27 * s
        dot_r = 4 * s
        d.ellipse([x + pad, cy - dot_r, x + pad + 2 * dot_r, cy + dot_r], fill=MINT)
        tracked_text(
            d, (x + pad + 15 * s, y + 19 * s), "LOCAL TIME", font("semibold", 11.5 * s), MUTED, tracking=1.9 * s
        )

        live = len(ctx.clients) > 0
        pill_color = MINT if live else AMBER
        link_name = str(ctx.clients[0].get("link", "Wi-Fi")) if live else ""
        pill_text = f"LIVE · {link_name}".upper() if live else "OFFLINE"
        pf = font("semibold", 10 * s)
        tracking = 2.0 * s
        text_w = d.textlength(pill_text, font=pf) + tracking * max(0, len(pill_text) - 1)
        right = x + w - pad
        tracked_text(d, (right, y + 20 * s), pill_text, pf, pill_color, tracking=tracking, anchor_right=True)
        pdot = 3.5 * s
        px = right - text_w - 12 * s
        d.ellipse([px - pdot, cy - pdot, px + pdot, cy + pdot], fill=pill_color)

        # big clock
        clock_text = ctx.now.strftime("%H:%M")
        clock_f = fit_font(d, clock_text, "display", 130 * s, inner_w - 58 * s)
        clock_x, clock_y = x + pad - 4 * s, y + 40 * s
        d.text((clock_x, clock_y), clock_text, font=clock_f, fill=TEXT)
        bbox = d.textbbox((clock_x, clock_y), clock_text, font=clock_f)
        clock_right, clock_bottom = bbox[2], bbox[3]
        sec_f = font("semibold", 29 * s)
        sec_x = min(clock_right + 10 * s, x + w - pad - 44 * s)
        d.text((sec_x, clock_bottom - 38 * s), ctx.now.strftime("%S"), font=sec_f, fill=MINT)
        d.text((sec_x + 2 * s, clock_bottom - 6 * s), "SEC", font=font("semibold", 9.5 * s), fill=FAINT)

        date_text = ctx.now.strftime("%A, %d %B %Y")
        date_f = fit_font(d, date_text, "semibold", 19 * s, inner_w)
        d.text((x + pad, y + 182 * s), date_text, font=date_f, fill=(228, 235, 248))

        div_y = y + 220 * s
        d.line([(x + pad, div_y), (x + w - pad, div_y)], fill=(30, 44, 70), width=max(1, int(1.2 * s)))
        self._draw_weather_block(d, ctx, x + pad, div_y + 12 * s, inner_w, y + h - div_y - 22 * s, s)

    def _draw_weather_block(self, d, ctx: RenderContext, x: float, y: float, w: float, h: float, s: float) -> None:
        info = ctx.weather
        icon_r = 27 * s
        icx = x + icon_r + 2 * s
        icy = y + h / 2
        right_x = x + icon_r * 2 + 18 * s
        right_w = max(24 * s, x + w - right_x)

        if info is not None and info.ok:
            self._weather_icon(d, icx, icy, icon_r, info.kind or "cloud", s, PANEL)
            temp_text = f"{round(info.temp_c):d}°" if info.temp_c is not None else "--°"
            temp_f = font("bold", 42 * s)
            temp_y = y + 2 * s
            d.text((right_x, temp_y), temp_text, font=temp_f, fill=TEXT)
            temp_w = d.textlength(temp_text, font=temp_f)
            desc = info.description or "Weather"
            desc_x = right_x + temp_w + 12 * s
            desc_w = max(24 * s, x + w - desc_x)
            desc_f = fit_font(d, desc, "semibold", 15.5 * s, desc_w)
            d.text((desc_x, y + 18 * s), desc, font=desc_f, fill=MINT)
            place = info.place or "Current location"
            place_f = font("regular", 13.5 * s)
            d.text((right_x, y + 58 * s), truncate_text(d, place, place_f, right_w), font=place_f, fill=MUTED)
            parts: list[str] = []
            if info.hi_c is not None and info.lo_c is not None:
                parts.append(f"H {round(info.hi_c)}°")
                parts.append(f"L {round(info.lo_c)}°")
            if info.feels_c is not None:
                parts.append(f"Feels {round(info.feels_c)}°")
            detail = "  ·  ".join(parts) or "Open-Meteo forecast"
            detail_f = fit_font(d, detail, "semibold", 12.5 * s, right_w)
            d.text((right_x, y + 82 * s), detail, font=detail_f, fill=AMBER)
            return

        self._weather_icon(d, icx, icy, icon_r, (info.kind if info is not None and info.kind else "cloud"), s, PANEL)
        d.text((right_x, y + 12 * s), "Weather", font=font("semibold", 16 * s), fill=TEXT)
        error = (info.error if info is not None else "") or "Loading weather…"
        msg_f = font("regular", 12.5 * s)
        for i, line in enumerate(wrap_text(d, error, msg_f, right_w)[:2]):
            d.text((right_x, y + 40 * s + i * 19 * s), line, font=msg_f, fill=MUTED)
        hint_f = font("regular", 11.5 * s)
        hint = "Set a place in the PC app  ·  empty = auto (IP)"
        d.text((right_x, y + 82 * s), truncate_text(d, hint, hint_f, right_w), font=hint_f, fill=FAINT)

    def _weather_icon(self, d, cx: float, cy: float, r: float, kind: str, s: float, bg) -> None:
        stroke = max(2, int(round(2.6 * s)))
        if kind == "sun":
            d.ellipse([cx - r * 0.52, cy - r * 0.52, cx + r * 0.52, cy + r * 0.52], fill=AMBER)
            for i in range(8):
                ang = i * math.pi / 4
                x1, y1 = cx + math.cos(ang) * r * 0.74, cy + math.sin(ang) * r * 0.74
                x2, y2 = cx + math.cos(ang) * r * 1.0, cy + math.sin(ang) * r * 1.0
                d.line([(x1, y1), (x2, y2)], fill=AMBER, width=stroke)
            return
        if kind == "moon":
            d.ellipse([cx - r * 0.7, cy - r * 0.7, cx + r * 0.7, cy + r * 0.7], fill=(250, 224, 140))
            d.ellipse(
                [cx - r * 0.7 + r * 0.42, cy - r * 0.7 - r * 0.14, cx + r * 0.7 + r * 0.42, cy + r * 0.7 - r * 0.14],
                fill=bg,
            )
            return
        if kind == "fog":
            for yoff, half in ((-0.32, 0.8), (0.0, 1.0), (0.32, 0.66)):
                d.rounded_rectangle(
                    [cx - r * half, cy + r * yoff - stroke * 0.75, cx + r * half, cy + r * yoff + stroke * 0.75],
                    radius=stroke,
                    fill=(166, 186, 216),
                )
            return

        cloud = (182, 200, 228)
        low = kind in ("partly", "rain", "snow", "storm")
        ox, oy = cx, cy + (r * 0.24 if low else r * 0.02)
        if kind == "partly":
            sx, sy, sr = cx - r * 0.38, cy - r * 0.34, r * 0.4
            d.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=AMBER)
            for i in range(8):
                ang = i * math.pi / 4
                d.line(
                    [
                        (sx + math.cos(ang) * sr * 1.25, sy + math.sin(ang) * sr * 1.25),
                        (sx + math.cos(ang) * sr * 1.58, sy + math.sin(ang) * sr * 1.58),
                    ],
                    fill=AMBER,
                    width=max(2, stroke - 1),
                )
        d.ellipse([ox - r * 0.86, oy - r * 0.12, ox - r * 0.16, oy + r * 0.5], fill=cloud)
        d.ellipse([ox - r * 0.44, oy - r * 0.56, ox + r * 0.34, oy + r * 0.3], fill=cloud)
        d.ellipse([ox + r * 0.06, oy - r * 0.24, ox + r * 0.82, oy + r * 0.5], fill=cloud)
        d.rounded_rectangle([ox - r * 0.7, oy + r * 0.16, ox + r * 0.66, oy + r * 0.52], radius=r * 0.18, fill=cloud)
        if kind == "rain":
            for dx in (-0.36, 0.0, 0.36):
                d.line(
                    [(cx + dx * r + r * 0.08, cy + r * 0.62), (cx + dx * r - r * 0.04, cy + r * 0.98)],
                    fill=SKY,
                    width=stroke,
                )
        elif kind == "snow":
            for dx in (-0.38, 0.0, 0.38):
                rr = r * 0.1
                d.ellipse([cx + dx * r - rr, cy + r * 0.76 - rr, cx + dx * r + rr, cy + r * 0.76 + rr], fill=TEXT)
        elif kind == "storm":
            pts = [
                (cx + r * 0.08, cy + r * 0.46),
                (cx - r * 0.22, cy + r * 0.46),
                (cx + r * 0.04, cy + r * 0.74),
                (cx - r * 0.14, cy + r * 0.74),
                (cx + r * 0.2, cy + r * 1.08),
                (cx + r * 0.08, cy + r * 0.8),
                (cx + r * 0.3, cy + r * 0.8),
            ]
            d.polygon(pts, fill=AMBER)

    # -------------------------------------------------------------- PC load
    def _draw_load_card(self, d, ctx: RenderContext, x: float, y: float, w: float, h: float, s: float) -> None:
        self._card(d, x, y, w, h, s)
        pad = 22 * s
        inner_w = w - 2 * pad
        tracked_text(d, (x + pad, y + 15 * s), "PC LOAD", font("semibold", 11.5 * s), MUTED, tracking=1.9 * s)
        host_f = font("regular", 10.5 * s)
        d.text(
            (x + w - pad, y + 16 * s),
            truncate_text(d, ctx.hostname, host_f, inner_w * 0.5),
            font=host_f,
            fill=FAINT,
            anchor="ra",
        )

        stats = ctx.stats
        gpus = list(getattr(stats, "gpus", None) or [])
        rows: list[tuple[str, float, float, str, tuple[int, int, int]]] = []
        rows.append(("CPU", stats.cpu_percent, stats.cpu_percent / 100.0, "Total processor load", MINT))
        mem_note = (
            f"{stats.mem_used_gb:.1f} of {stats.mem_total_gb:.1f} GB used"
            if stats.mem_total_gb > 0
            else "Memory information unavailable"
        )
        rows.append(("MEM", stats.mem_percent, stats.mem_percent / 100.0, mem_note, AMBER))
        for i in range(2):
            label = f"GPU {i + 1}"
            color = LILAC if i == 0 else CORAL
            if i < len(gpus):
                gpu = gpus[i]
                util = gpu.util_percent
                value = float(util) if util is not None else None
                bits = [gpu.short_name or gpu.name or "Graphics"]
                if gpu.mem_used_mb and gpu.mem_total_mb:
                    bits.append(f"{gpu.mem_used_mb / 1024:.1f} / {gpu.mem_total_mb / 1024:.1f} GB")
                elif gpu.mem_total_mb:
                    bits.append(f"{gpu.mem_total_mb / 1024:.1f} GB")
                if gpu.temp_c is not None:
                    bits.append(f"{gpu.temp_c:.0f}°C")
                note = "  ·  ".join(bits)
                if util is None:
                    note = "Usage unavailable  ·  " + note
                rows.append((label, value if value is not None else -1.0, max(0.0, min(1.0, (value or 0.0) / 100.0)), note, color))
            else:
                rows.append((label, None, 0.0, "Not detected", color))

        row_top = y + 46 * s
        step = (h - 46 * s - 12 * s) / 4.0
        for i, (label, value, frac, note, color) in enumerate(rows):
            ry = row_top + i * step
            tracked_text(d, (x + pad, ry + 2 * s), label, font("semibold", 10.5 * s), FAINT, tracking=1.5 * s)
            value_text = f"{value:.0f}%" if value is not None and value >= 0 else "—"
            d.text((x + w - pad, ry - 6 * s), value_text, font=font("bold", 22 * s), fill=TEXT, anchor="ra")
            draw_progress(d, x + pad, ry + 27 * s, inner_w, 7 * s, max(0.0, min(1.0, frac)), color)
            note_f = font("regular", 11.5 * s)
            d.text(
                (x + pad, ry + 39 * s),
                truncate_text(d, note, note_f, inner_w),
                font=note_f,
                fill=MUTED,
            )

    # ---------------------------------------------------------- app buttons
    def _draw_apps(self, d, ctx: RenderContext, x: float, y: float, w: float, h: float, s: float) -> None:
        col_gap = 14 * s
        row_gap = 14 * s
        bw = (w - col_gap) / 2.0
        bh = (h - 2 * row_gap) / 3.0
        apps = list(getattr(ctx.config, "apps", None) or [])
        for i in range(6):
            col, row = i % 2, i // 2
            bx = x + col * (bw + col_gap)
            by = y + row * (bh + row_gap)
            app = apps[i] if i < len(apps) and isinstance(apps[i], dict) else {"label": f"Shortcut {i + 1}", "target": ""}
            label = str(app.get("label") or f"Shortcut {i + 1}")[:20]
            target = str(app.get("target") or "")
            accent = self.APP_COLORS[i % len(self.APP_COLORS)]
            active = self._is_active(ctx, f"app:{i}")
            fill = (24, 40, 66) if active else PANEL_2
            outline = accent if active else (40, 56, 88)
            self._card(d, bx, by, bw, bh, s, fill=fill, outline=outline, radius=20.0)
            if active:
                d.rounded_rectangle(
                    [bx, by, bx + bw, by + bh], radius=20 * s, outline=accent, width=max(2, int(round(2.6 * s)))
                )

            pad = 18 * s
            badge = 60 * s
            ix, iy = bx + pad, by + 20 * s
            tint = (lerp(accent[0], 14, 0.72), lerp(accent[1], 14, 0.72), lerp(accent[2], 14, 0.72))
            edge = (lerp(accent[0], 40, 0.35), lerp(accent[1], 40, 0.35), lerp(accent[2], 40, 0.35))
            d.rounded_rectangle(
                [ix, iy, ix + badge, iy + badge], radius=17 * s, fill=tint, outline=edge, width=max(1, int(1.4 * s))
            )
            self._app_glyph(d, ix + badge / 2, iy + badge / 2, badge * 0.44, label, target, accent, s)

            tracked_text(
                d, (bx + bw - pad, by + 18 * s), f"{i + 1:02d}", font("semibold", 10.5 * s), FAINT,
                tracking=1.3 * s, anchor_right=True,
            )

            label_y = by + bh - 97 * s
            label_f = fit_font(d, label, "bold", 19 * s, bw - 2 * pad)
            d.text((bx + pad, label_y), label, font=label_f, fill=TEXT)
            sub_f = font("regular", 12.5 * s)
            sub = compact_target(target)
            d.text(
                (bx + pad, label_y + 31 * s),
                truncate_text(d, sub, sub_f, bw - 2 * pad),
                font=sub_f,
                fill=MUTED if target else FAINT,
            )
            self._hot(ctx, f"app:{i}", bx, by, bw, bh)

    def _app_glyph(self, d, cx: float, cy: float, r: float, label: str, target: str, color, s: float) -> None:
        text = f"{label} {target}".lower()
        cut = (14, 26, 44)
        stroke = max(2, int(round(2.6 * s)))

        if any(k in text for k in ("explorer", "folder", "files", "this pc")):
            d.rounded_rectangle([cx - r, cy - r * 0.86, cx - r * 0.1, cy - r * 0.34], radius=r * 0.16, fill=color)
            d.rounded_rectangle([cx - r, cy - r * 0.6, cx + r, cy + r * 0.72], radius=r * 0.2, fill=color)
            d.line([(cx - r * 0.72, cy - r * 0.16), (cx + r * 0.72, cy - r * 0.16)], fill=cut, width=max(2, stroke - 1))
            return
        if any(k in text for k in ("youtube", "video", "media", "film", "movie")):
            d.rounded_rectangle([cx - r, cy - r * 0.76, cx + r, cy + r * 0.76], radius=r * 0.34, fill=color)
            d.polygon(
                [(cx - r * 0.26, cy - r * 0.36), (cx - r * 0.26, cy + r * 0.36), (cx + r * 0.42, cy)], fill=cut
            )
            return
        if any(k in text for k in ("notepad", "note", "word", "docs", "editor", "txt")):
            d.rounded_rectangle([cx - r * 0.76, cy - r, cx + r * 0.76, cy + r], radius=r * 0.2, fill=color)
            for i in range(3):
                yy = cy - r * 0.4 + i * r * 0.38
                x2 = cx + r * (0.38 if i < 2 else -0.02)
                d.line([(cx - r * 0.38, yy), (x2, yy)], fill=cut, width=max(2, int(round(2.2 * s))))
            return
        if any(k in text for k in ("calc", "math")):
            d.rounded_rectangle([cx - r * 0.74, cy - r, cx + r * 0.74, cy + r], radius=r * 0.22, fill=color)
            d.rounded_rectangle([cx - r * 0.46, cy - r * 0.74, cx + r * 0.46, cy - r * 0.34], radius=r * 0.09, fill=cut)
            for gy in (0.04, 0.46):
                for gx in (-0.4, 0.0, 0.4):
                    rr = r * 0.1
                    d.ellipse(
                        [cx + gx * r - rr, cy + gy * r - rr, cx + gx * r + rr, cy + gy * r + rr], fill=cut
                    )
            return
        if any(k in text for k in ("terminal", "cmd", "powershell", "pwsh", "wt.exe", "command")):
            d.line(
                [(cx - r * 0.72, cy - r * 0.44), (cx - r * 0.14, cy + r * 0.02), (cx - r * 0.72, cy + r * 0.48)],
                fill=color, width=stroke + 1, joint="curve",
            )
            d.line([(cx + r * 0.02, cy + r * 0.48), (cx + r * 0.74, cy + r * 0.48)], fill=color, width=stroke + 1)
            return
        if any(k in text for k in ("spotify", "music", "song", "audio")):
            d.ellipse([cx - r * 0.78, cy + r * 0.22, cx - r * 0.06, cy + r * 0.86], fill=color)
            d.ellipse([cx + r * 0.06, cy - r * 0.1, cx + r * 0.78, cy + r * 0.54], fill=color)
            d.rectangle([cx - r * 0.18, cy - r * 0.76, cx + r * 0.0, cy + r * 0.56], fill=color)
            d.rectangle([cx + r * 0.6, cy - r * 0.94, cx + r * 0.78, cy + r * 0.24], fill=color)
            d.polygon(
                [
                    (cx - r * 0.18, cy - r * 0.76),
                    (cx + r * 0.78, cy - r * 0.96),
                    (cx + r * 0.78, cy - r * 0.64),
                    (cx - r * 0.18, cy - r * 0.44),
                ],
                fill=color,
            )
            return
        if any(k in text for k in ("mail", "outlook", "gmail", "inbox")):
            d.rounded_rectangle([cx - r, cy - r * 0.66, cx + r, cy + r * 0.66], radius=r * 0.18, fill=color)
            d.line(
                [(cx - r * 0.84, cy - r * 0.48), (cx, cy + r * 0.14), (cx + r * 0.84, cy - r * 0.48)],
                fill=cut, width=max(2, stroke), joint="curve",
            )
            return
        if any(k in text for k in ("setting", "control", "gear", "config")):
            d.ellipse([cx - r * 0.6, cy - r * 0.6, cx + r * 0.6, cy + r * 0.6], outline=color, width=stroke + 1)
            d.ellipse([cx - r * 0.2, cy - r * 0.2, cx + r * 0.2, cy + r * 0.2], fill=color)
            for i in range(8):
                ang = i * math.pi / 4
                d.line(
                    [
                        (cx + math.cos(ang) * r * 0.62, cy + math.sin(ang) * r * 0.62),
                        (cx + math.cos(ang) * r * 0.95, cy + math.sin(ang) * r * 0.95),
                    ],
                    fill=color, width=stroke + 1,
                )
            return
        if any(k in text for k in ("http://", "https://", "chrome", "edge", "firefox", "browser", "www.", ".com", ".org", ".net")):
            d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=stroke)
            d.ellipse([cx - r * 0.45, cy - r, cx + r * 0.45, cy + r], outline=color, width=max(1, stroke - 1))
            d.line([(cx - r, cy), (cx + r, cy)], fill=color, width=max(1, stroke - 1))
            return

        # Generic shortcut: monogram of the label.
        letter = next((ch.upper() for ch in label if ch.isalnum()), "?")
        d.text((cx, cy - 1 * s), letter, font=font("bold", r * 1.6), fill=color, anchor="mm")

    # --------------------------------------------------------------- media
    def _draw_media_card(self, d, ctx: RenderContext, x: float, y: float, w: float, h: float, s: float) -> None:
        self._card(d, x, y, w, h, s)
        pad = 22 * s
        inner_w = w - 2 * pad
        tracked_text(d, (x + pad, y + 14 * s), "NOW PLAYING", font("semibold", 11.5 * s), MUTED, tracking=1.9 * s)
        media = ctx.media
        available = bool(media is not None and media.available)
        playing = bool(available and media.playing)
        app_name = (media.app if media is not None else "") or ""
        if app_name:
            af = font("regular", 11 * s)
            d.text(
                (x + w - pad, y + 15 * s),
                truncate_text(d, app_name, af, inner_w * 0.4),
                font=af,
                fill=FAINT,
                anchor="ra",
            )

        art = 116 * s
        ax, ay = x + pad, y + 42 * s
        d.rounded_rectangle(
            [ax, ay, ax + art, ay + art], radius=16 * s, fill=(21, 32, 56), outline=(44, 60, 94),
            width=max(1, int(1.4 * s)),
        )
        self._music_note(d, ax + art / 2, ay + art / 2, art * 0.24, AMBER if playing else (120, 136, 164), s)
        if playing:
            for i, bh in enumerate((0.1, 0.19, 0.13)):
                bxx = ax + 12 * s + i * 6 * s
                byy = ay + art - 12 * s
                d.rounded_rectangle(
                    [bxx, byy - bh * art, bxx + 3.4 * s, byy], radius=1.7 * s, fill=MINT
                )

        tx = ax + art + 20 * s
        tw = max(40 * s, x + w - pad - tx)
        if available:
            title = media.title or "Unknown track"
            title_f = fit_font(d, title, "bold", 21 * s, tw)
            d.text((tx, y + 40 * s), title, font=title_f, fill=TEXT)
            artist = media.artist or media.album or "Unknown artist"
            artist_f = font("regular", 14.5 * s)
            d.text((tx, y + 72 * s), truncate_text(d, artist, artist_f, tw), font=artist_f, fill=MUTED)
            cyy = y + 104 * s
            status_color = MINT if playing else AMBER
            rr = 4 * s
            d.ellipse([tx, cyy + 4 * s - rr, tx + 2 * rr, cyy + 4 * s + rr], fill=status_color)
            status = "PLAYING" if playing else "PAUSED"
            st_f = font("semibold", 11 * s)
            st_track = 1.6 * s
            end_x = tracked_text(d, (tx + 15 * s, cyy - 3 * s), status, st_f, status_color, tracking=st_track)
            if app_name:
                meta = f"  ·  {app_name}"
                d.text(
                    (end_x + 4 * s, cyy - 3 * s),
                    truncate_text(d, meta, st_f, max(10 * s, x + w - pad - end_x - 4 * s)),
                    font=st_f,
                    fill=FAINT,
                )
        else:
            title = "Nothing playing"
            d.text((tx, y + 40 * s), title, font=font("bold", 21 * s), fill=(186, 200, 224))
            msg_f = font("regular", 13 * s)
            msg = "Play something on your PC — Spotify, YouTube or Media Player — and it shows up here."
            for i, line in enumerate(wrap_text(d, msg, msg_f, tw)[:3]):
                d.text((tx, y + 74 * s + i * 19 * s), line, font=msg_f, fill=MUTED)

        now_mono = time.monotonic()
        pos = media.current_position(now_mono) if available else 0.0
        dur = media.duration if available else 0.0
        frac = media.progress(now_mono) if available else 0.0
        bar_y = y + 168 * s
        draw_progress(d, x + pad, bar_y, inner_w, 6 * s, frac, (150, 160, 180) if not available else AMBER, track=(26, 38, 64))
        time_f = font("regular", 10.5 * s)
        d.text((x + pad, bar_y + 11 * s), format_time(pos), font=time_f, fill=MUTED)
        d.text(
            (x + w - pad, bar_y + 11 * s),
            format_time(dur) if dur > 0 else "--:--",
            font=time_f,
            fill=MUTED,
            anchor="ra",
        )

        # transport controls
        cx = x + w / 2.0
        cyb = y + 222 * s
        prev_x = cx - 64 * s
        next_x = cx + 64 * s
        tr = 17 * s

        # previous
        on = self._is_active(ctx, "media:prev")
        d.ellipse(
            [prev_x - tr, cyb - tr, prev_x + tr, cyb + tr], fill=(30, 46, 78) if on else PANEL_2,
            outline=MINT if on else (46, 64, 98), width=max(1, int(1.6 * s)),
        )
        d.rounded_rectangle(
            [prev_x - tr * 0.56, cyb - tr * 0.42, prev_x - tr * 0.56 + tr * 0.13, cyb + tr * 0.42],
            radius=tr * 0.05, fill=TEXT,
        )
        d.polygon(
            [
                (prev_x - tr * 0.34, cyb),
                (prev_x + tr * 0.46, cyb - tr * 0.38),
                (prev_x + tr * 0.46, cyb + tr * 0.38),
            ],
            fill=TEXT,
        )
        self._hot(ctx, "media:prev", prev_x - tr - 6 * s, cyb - tr - 6 * s, 2 * (tr + 6 * s), 2 * (tr + 6 * s))

        # next
        on = self._is_active(ctx, "media:next")
        d.ellipse(
            [next_x - tr, cyb - tr, next_x + tr, cyb + tr], fill=(30, 46, 78) if on else PANEL_2,
            outline=MINT if on else (46, 64, 98), width=max(1, int(1.6 * s)),
        )
        d.rounded_rectangle(
            [next_x + tr * 0.56 - tr * 0.13, cyb - tr * 0.42, next_x + tr * 0.56, cyb + tr * 0.42],
            radius=tr * 0.05, fill=TEXT,
        )
        d.polygon(
            [
                (next_x + tr * 0.34, cyb),
                (next_x - tr * 0.46, cyb - tr * 0.38),
                (next_x - tr * 0.46, cyb + tr * 0.38),
            ],
            fill=TEXT,
        )
        self._hot(ctx, "media:next", next_x - tr - 6 * s, cyb - tr - 6 * s, 2 * (tr + 6 * s), 2 * (tr + 6 * s))

        # play / pause
        br = 21.5 * s
        on = self._is_active(ctx, "media:toggle")
        fill = (255, 202, 126) if on else AMBER
        d.ellipse(
            [cx - br, cyb - br, cx + br, cyb + br], fill=fill, outline=(255, 226, 176) if on else (255, 196, 110),
            width=max(2, int(round(2.4 * s))),
        )
        icon_c = (42, 25, 3)
        if playing:
            bw = br * 0.24
            gap = br * 0.16
            hh = br * 0.5
            d.rounded_rectangle(
                [cx - gap / 2 - bw, cyb - hh, cx - gap / 2, cyb + hh], radius=bw * 0.3, fill=icon_c
            )
            d.rounded_rectangle(
                [cx + gap / 2, cyb - hh, cx + gap / 2 + bw, cyb + hh], radius=bw * 0.3, fill=icon_c
            )
        else:
            d.polygon(
                [(cx - br * 0.26, cyb - br * 0.42), (cx - br * 0.26, cyb + br * 0.42), (cx + br * 0.46, cyb)],
                fill=icon_c,
            )
        self._hot(ctx, "media:toggle", cx - br - 6 * s, cyb - br - 6 * s, 2 * (br + 6 * s), 2 * (br + 6 * s))

    def _music_note(self, d, cx: float, cy: float, r: float, color, s: float) -> None:
        d.ellipse([cx - r * 0.9, cy + r * 0.28, cx - r * 0.1, cy + r * 1.0], fill=color)
        d.ellipse([cx + r * 0.1, cy - r * 0.2, cx + r * 0.9, cy + r * 0.52], fill=color)
        d.rectangle([cx - r * 0.24, cy - r * 0.9, cx - r * 0.02, cy + r * 0.62], fill=color)
        d.rectangle([cx + r * 0.68, cy - r * 1.12, cx + r * 0.9, cy + r * 0.24], fill=color)
        d.polygon(
            [
                (cx - r * 0.24, cy - r * 0.9),
                (cx + r * 0.9, cy - r * 1.14),
                (cx + r * 0.9, cy - r * 0.74),
                (cx - r * 0.24, cy - r * 0.5),
            ],
            fill=color,
        )

    # -------------------------------------------------------------- volume
    def _draw_volume_card(self, d, ctx: RenderContext, x: float, y: float, w: float, h: float, s: float) -> None:
        self._card(d, x, y, w, h, s)
        pad = 22 * s
        tracked_text(d, (x + pad, y + 14 * s), "VOLUME", font("semibold", 11.5 * s), MUTED, tracking=1.9 * s)
        level = max(0.0, min(1.0, float(ctx.volume)))
        available = bool(ctx.audio_available)
        muted = bool(ctx.muted and available)
        pct_text = f"{round(level * 100)}%" if available else "—"
        pct_f = font("bold", 17 * s)
        d.text((x + w - pad, y + 8 * s), pct_text, font=pct_f, fill=TEXT if available else FAINT, anchor="ra")
        if muted:
            pct_w = d.textlength(pct_text, font=pct_f)
            d.text((x + w - pad - pct_w - 10 * s, y + 13 * s), "MUTED", font=font("semibold", 10.5 * s), fill=AMBER, anchor="ra")

        cy = y + 84 * s
        # mute
        mute_cx = x + pad + 20 * s
        mr = 18 * s
        on = self._is_active(ctx, "vol:mute")
        if muted:
            d.ellipse(
                [mute_cx - mr, cy - mr, mute_cx + mr, cy + mr], fill=AMBER, outline=(255, 228, 178) if on else AMBER,
                width=max(2 if on else 1, int(round((2.4 if on else 1.6) * s))),
            )
            icon_c = (42, 25, 3)
        else:
            d.ellipse(
                [mute_cx - mr, cy - mr, mute_cx + mr, cy + mr], fill=(20, 40, 56) if on else PANEL_2,
                outline=MINT if on else (46, 64, 98), width=max(2 if on else 1, int(round((2.4 if on else 1.6) * s))),
            )
            icon_c = TEXT
        self._speaker_icon(d, mute_cx, cy, mr, icon_c, muted, s)
        self._hot(ctx, "vol:mute", mute_cx - mr - 5 * s, cy - mr - 5 * s, 2 * (mr + 5 * s), 2 * (mr + 5 * s))

        # minus / plus
        sr = 15.5 * s
        down_cx = mute_cx + mr + 15 * s + sr
        up_cx = x + w - pad - sr
        for hid, ccx, plus in (("vol:down", down_cx, False), ("vol:up", up_cx, True)):
            on = self._is_active(ctx, hid)
            d.ellipse(
                [ccx - sr, cy - sr, ccx + sr, cy + sr], fill=(30, 46, 78) if on else PANEL_2,
                outline=MINT if on else (46, 64, 98), width=max(2 if on else 1, int(round((2.4 if on else 1.5) * s))),
            )
            arm = sr * 0.42
            lw = max(2, int(round(2.3 * s)))
            d.line([(ccx - arm, cy), (ccx + arm, cy)], fill=TEXT, width=lw)
            if plus:
                d.line([(ccx, cy - arm), (ccx, cy + arm)], fill=TEXT, width=lw)
            self._hot(ctx, hid, ccx - sr - 6 * s, cy - sr - 6 * s, 2 * (sr + 6 * s), 2 * (sr + 6 * s))

        # slider
        sx0 = down_cx + sr + 14 * s
        sx1 = up_cx - sr - 14 * s
        sw = max(10 * s, sx1 - sx0)
        track_h = 8 * s
        fill_color = (150, 160, 180) if muted else MINT
        draw_progress(d, sx0, cy - track_h / 2, sw, track_h, level, fill_color, track=(24, 36, 62))
        kx = sx0 + sw * level
        kr = 8.5 * s
        d.ellipse([kx - kr, cy - kr, kx + kr, cy + kr], fill=(248, 251, 255), outline=fill_color, width=max(2, int(2.2 * s)))
        if self._is_active(ctx, "vol:slider"):
            d.rounded_rectangle(
                [sx0 - 5 * s, cy - 16 * s, sx1 + 5 * s, cy + 16 * s], radius=16 * s, outline=MINT,
                width=max(2, int(1.8 * s)),
            )
        self._hot(ctx, "vol:slider", sx0, cy - 18 * s, sw, 36 * s)

        hint_f = font("regular", 11.5 * s)
        if not available:
            hint = "Audio output unavailable"
        elif muted:
            hint = "Muted  ·  tap the speaker to unmute"
        else:
            hint = "Tap  −  /  +  or tap the bar to jump  ·  default playback device"
        d.text((x + pad, y + h - 27 * s), truncate_text(d, hint, hint_f, w - 2 * pad), font=hint_f, fill=FAINT)

    def _speaker_icon(self, d, cx: float, cy: float, r: float, color, muted: bool, s: float) -> None:
        stroke = max(2, int(round(2.2 * s)))
        bx = cx - r * 0.56
        d.rounded_rectangle([bx, cy - r * 0.2, bx + r * 0.36, cy + r * 0.2], radius=r * 0.06, fill=color)
        d.polygon(
            [
                (bx + r * 0.32, cy - r * 0.2),
                (bx + r * 0.82, cy - r * 0.52),
                (bx + r * 0.82, cy + r * 0.52),
                (bx + r * 0.32, cy + r * 0.2),
            ],
            fill=color,
        )
        if muted:
            d.line([(cx + r * 0.1, cy - r * 0.24), (cx + r * 0.5, cy + r * 0.24)], fill=color, width=stroke)
            d.line([(cx + r * 0.5, cy - r * 0.24), (cx + r * 0.1, cy + r * 0.24)], fill=color, width=stroke)
        else:
            center = cx + r * 0.08
            for rad in (0.42, 0.68):
                rr = r * rad
                d.arc([center - rr + r * 0.12, cy - rr, center + rr + r * 0.12, cy + rr], start=-48, end=48, fill=color, width=stroke)

    # -------------------------------------------------------------- Copilot
    def _draw_copilot_card(self, d, ctx: RenderContext, x: float, y: float, w: float, h: float, s: float) -> None:
        self._card(d, x, y, w, h, s)
        pad = 22 * s
        inner_w = w - 2 * pad
        tracked_text(d, (x + pad, y + 14 * s), "COPILOT", font("semibold", 11.5 * s), MUTED, tracking=1.9 * s)
        d.text((x + w - pad, y + 15 * s), "Windows Copilot", font=font("regular", 11 * s), fill=FAINT, anchor="ra")

        # primary: Ask Copilot
        bx, by, bw, bh = x + pad, y + 40 * s, inner_w, 76 * s
        on = self._is_active(ctx, "copilot:open")
        d.rounded_rectangle(
            [bx, by, bx + bw, by + bh], radius=18 * s, fill=(20, 64, 66) if on else (16, 48, 54),
            outline=(150, 252, 236) if on else MINT, width=max(2, int(round((2.8 if on else 1.8) * s))),
        )
        self._sparkle(d, bx + 44 * s, by + bh / 2, 17 * s, MINT)
        d.text(
            (bx + 82 * s, by + 11 * s), "Ask Copilot",
            font=fit_font(d, "Ask Copilot", "bold", 24 * s, bw - 160 * s), fill=TEXT,
        )
        d.text(
            (bx + 82 * s, by + 44 * s), "Open the Copilot app on this PC",
            font=font("regular", 12.5 * s), fill=(170, 216, 210),
        )
        ax, ay = bx + bw - 40 * s, by + bh / 2
        arr = 15 * s
        d.ellipse([ax - arr, ay - arr, ax + arr, ay + arr], fill=(18, 34, 44), outline=(48, 104, 102), width=max(1, int(1.4 * s)))
        d.line([(ax - 5.5 * s, ay + 5.5 * s), (ax + 5.5 * s, ay - 5.5 * s)], fill=MINT, width=max(2, int(2.4 * s)))
        d.line(
            [(ax - 3 * s, ay - 5.5 * s), (ax + 5.5 * s, ay - 5.5 * s), (ax + 5.5 * s, ay + 3 * s)],
            fill=MINT, width=max(2, int(2.4 * s)), joint="curve",
        )
        self._hot(ctx, "copilot:open", bx - 2 * s, by - 2 * s, bw + 4 * s, bh + 4 * s)

        # secondary: New chat / Voice
        gap = 12 * s
        sw = (inner_w - gap) / 2
        shy = y + 130 * s
        shh = 56 * s
        for i, (hid, label, glyph) in enumerate((("copilot:new", "New chat", "chat"), ("copilot:voice", "Voice", "mic"))):
            bx2 = x + pad + i * (sw + gap)
            on = self._is_active(ctx, hid)
            d.rounded_rectangle(
                [bx2, shy, bx2 + sw, shy + shh], radius=16 * s, fill=(26, 42, 70) if on else PANEL_2,
                outline=MINT if on else (44, 60, 94), width=max(2 if on else 1, int(round((2.2 if on else 1.5) * s))),
            )
            gx, gy = bx2 + 30 * s, shy + shh / 2
            if glyph == "chat":
                self._plus_icon(d, gx, gy, 10.5 * s, MINT, s)
            else:
                self._mic_icon(d, gx, gy, 10 * s, MINT, s)
            lf = fit_font(d, label, "semibold", 16 * s, sw - 70 * s)
            d.text((bx2 + 52 * s, shy + shh / 2 - 1 * s), label, font=lf, fill=TEXT, anchor="lm")
            self._hot(ctx, hid, bx2, shy, sw, shh)

        # hint text
        hint_y = shy + shh + 11 * s
        hint = "Starts a fresh conversation, or begins a voice chat with the Windows Copilot app."
        hint_f = font("regular", 12.5 * s)
        for i, line in enumerate(wrap_text(d, hint, hint_f, inner_w)[:2]):
            d.text((x + pad, hint_y + i * 18 * s), line, font=hint_f, fill=MUTED)

        # status pill
        pill_h = 30 * s
        pill_y = y + h - pill_h - 14 * s
        d.rounded_rectangle(
            [x + pad, pill_y, x + w - pad, pill_y + pill_h], radius=pill_h / 2, fill=(13, 26, 40),
            outline=(34, 60, 76), width=max(1, int(1.2 * s)),
        )
        r = 3.5 * s
        d.ellipse([x + pad + 15 * s - r, pill_y + pill_h / 2 - r, x + pad + 15 * s + r, pill_y + pill_h / 2 + r], fill=GREEN)
        status_f = font("regular", 11.5 * s)
        status = "Connected to Windows Copilot  ·  ms-copilot:"
        d.text(
            (x + pad + 27 * s, pill_y + pill_h / 2 - 1 * s),
            truncate_text(d, status, status_f, inner_w - 44 * s),
            font=status_f,
            fill=MUTED,
            anchor="lm",
        )

    def _sparkle(self, d, cx: float, cy: float, r: float, color) -> None:
        for (sx, sy, sr) in ((cx, cy, r), (cx + r * 0.78, cy - r * 0.72, r * 0.32)):
            pts = []
            for i in range(8):
                ang = -math.pi / 2 + i * math.pi / 4
                rad = sr if i % 2 == 0 else sr * 0.28
                pts.append((sx + math.cos(ang) * rad, sy + math.sin(ang) * rad))
            d.polygon(pts, fill=color)

    def _plus_icon(self, d, cx: float, cy: float, r: float, color, s: float) -> None:
        stroke = max(2, int(round(2.2 * s)))
        d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=color, width=stroke)
        arm = r * 0.44
        d.line([(cx - arm, cy), (cx + arm, cy)], fill=color, width=stroke)
        d.line([(cx, cy - arm), (cx, cy + arm)], fill=color, width=stroke)

    def _mic_icon(self, d, cx: float, cy: float, r: float, color, s: float) -> None:
        stroke = max(2, int(round(2.2 * s)))
        d.rounded_rectangle([cx - r * 0.34, cy - r * 1.0, cx + r * 0.34, cy + r * 0.26], radius=r * 0.34, fill=color)
        d.arc([cx - r * 0.78, cy - r * 0.44, cx + r * 0.78, cy + r * 0.8], start=12, end=168, fill=color, width=stroke)
        d.line([(cx, cy + r * 0.64), (cx, cy + r * 1.04)], fill=color, width=stroke)
        d.line([(cx - r * 0.42, cy + r * 1.04), (cx + r * 0.42, cy + r * 1.04)], fill=color, width=stroke)

    # ---------------------------------------------------------------- toast
    def _draw_toast(self, d, ctx: RenderContext, x_mid: float, w_mid: float, h: float, s: float) -> None:
        text = str(ctx.notice or "")[:72]
        if not text:
            return
        f = font("semibold", 13 * s)
        tw = d.textlength(text, font=f)
        pw = min(w_mid - 16 * s, tw + 52 * s)
        tone = CORAL if ctx.notice_error else MINT
        ph = 36 * s
        px = x_mid + (w_mid - pw) / 2.0
        py = h - 58 * s
        d.rounded_rectangle(
            [px, py, px + pw, py + ph], radius=ph / 2, fill=(9, 20, 34),
            outline=(214, 92, 112) if ctx.notice_error else (70, 180, 170),
            width=max(1, int(1.6 * s)),
        )
        r = 4 * s
        d.ellipse([px + 17 * s - r, py + ph / 2 - r, px + 17 * s + r, py + ph / 2 + r], fill=tone)
        shown = truncate_text(d, text, f, pw - 48 * s)
        d.text((px + 29 * s, py + ph / 2 - 1 * s), shown, font=f, fill=TEXT, anchor="lm")


# --------------------------------------------------------------------------- desktop scenes
class DesktopStripScene:
    id = "desktop_strip"
    title = "Desktop Strip"
    subtitle = "Crop a live wide strip from your desktop"
    accent = CORAL

    def render(self, ctx: RenderContext) -> Image.Image:
        source = ctx.grab() if ctx.grab is not None else None
        if source is None:
            return error_frame(
                ctx.width,
                ctx.height,
                "Desktop capture unavailable",
                grab_error_text(ctx) or "Windows did not return a screenshot.",
                "If the PC is locked or showing a secure prompt, switch to Command Center or Media Wall until you are back at the desktop.",
            )
        return make_desktop_strip(source, ctx.width, ctx.height, ctx.config.pan_x, ctx.config.pan_y)


class DesktopMirrorScene:
    id = "desktop_mirror"
    title = "Whole Desktop"
    subtitle = "Stretch the entire desktop into the strip"
    accent = LILAC

    def render(self, ctx: RenderContext) -> Image.Image:
        source = ctx.grab() if ctx.grab is not None else None
        if source is None:
            return error_frame(
                ctx.width,
                ctx.height,
                "Desktop capture unavailable",
                grab_error_text(ctx) or "Windows did not return a screenshot.",
                "If the PC is locked or showing a secure prompt, switch to Command Center or Media Wall until you are back at the desktop.",
            )
        return make_desktop_mirror(source, ctx.width, ctx.height)
