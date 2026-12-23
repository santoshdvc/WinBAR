"""Media Wall scene: a cinematic, auto-scrolling row of poster cards.

Uses images from a folder chosen by the user (first 12 images) or a built-in
set of procedurally drawn posters when no folder is set.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from .fontutil import font
from .scenes import (
    AMBER,
    FAINT,
    LINE,
    MINT,
    MUTED,
    PANEL,
    RenderContext,
    TEXT,
    add_glows,
    draw_logo,
    fit_font,
    tracked_text,
    truncate_text,
    vertical_gradient,
    wrap_text,
)

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
MAX_POSTERS = 12


@dataclass(frozen=True)
class _Sample:
    title: str
    tag: str
    top: str
    bottom: str
    accent: str
    style: str


_SAMPLES: list[_Sample] = [
    _Sample("Midnight City", "Featured", "#061A33", "#12305E", "#5EEAD4", "rings"),
    _Sample("Solar Drift", "New Season", "#38150A", "#8F3013", "#FFB454", "sun"),
    _Sample("Afterglow", "Top Pick", "#2A0F33", "#6D1F4B", "#FB7185", "waves"),
    _Sample("Quiet Hours", "Focus", "#06272B", "#0E4E52", "#5EEAD4", "moon"),
    _Sample("Deep Focus", "Essential", "#0B1430", "#1D2F66", "#A78BFA", "grid"),
    _Sample("Neon Bloom", "Trending", "#220A38", "#57177D", "#F472B6", "bloom"),
]


def _rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def _with_alpha(color: tuple[int, int, int], alpha: int) -> tuple[int, int, int, int]:
    return color[0], color[1], color[2], alpha


def _pretty_title(path: Path) -> str:
    stem = path.stem.replace("_", " ").replace("-", " ").strip()
    stem = " ".join(stem.split())
    return stem.title() if stem else "Untitled"


def _sample_cover(sample: _Sample, w: int, h: int) -> Image.Image:
    """Draw a 2x supersampled abstract cover for a built-in poster."""
    W, H = w * 2, h * 2
    accent = _rgb(sample.accent)
    top, bottom = _rgb(sample.top), _rgb(sample.bottom)
    img = add_glows(
        vertical_gradient(W, H, top, bottom),
        [((0.05, -0.25, 1.05, 0.78), _with_alpha(accent, 74))],
        blur=W * 0.28,
    )
    d = ImageDraw.Draw(img, "RGBA")
    style = sample.style

    if style == "rings":
        cx, cy = W * 0.54, H * 0.35
        for i, radius in enumerate((W * 0.15, W * 0.25, W * 0.35, W * 0.46)):
            d.ellipse(
                [cx - radius, cy - radius, cx + radius, cy + radius],
                outline=_with_alpha(accent if i % 2 == 0 else (255, 255, 255), 150 - i * 28),
                width=max(2, W // 90),
            )
        for i in range(-3, 4):
            x = W * 0.5 + i * W * 0.085
            d.line([(x, H * 0.04), (x + W * 0.16, H * 0.62)], fill=(255, 255, 255, 22), width=max(1, W // 220))
        d.ellipse([W * 0.54, H * 0.29, W * 0.54 + W * 0.13, H * 0.29 + W * 0.13], fill=accent)
        d.rectangle([0, H * 0.60, W, H * 0.64], fill=_with_alpha(accent, 70))

    elif style == "sun":
        cx, cy, radius = W * 0.5, H * 0.34, W * 0.29
        # horizontal bands cut through the lower half of the sun
        d.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=accent)
        for i in range(6):
            band_y = cy + radius * (0.18 + i * 0.17)
            gap = H * (0.012 + i * 0.008)
            d.rectangle([0, band_y, W, band_y + gap], fill=top)
        for i, alpha in enumerate((150, 100, 60)):
            r = W * (0.42 + i * 0.1)
            d.arc([cx - r, H * 0.66 - r * 0.46, cx + r, H * 0.66 + r * 0.46], start=195, end=345, fill=_with_alpha(accent, alpha), width=max(2, W // 70))
        d.line([(0, H * 0.66), (W, H * 0.66)], fill=(255, 255, 255, 45), width=max(1, W // 160))

    elif style == "waves":
        for layer, (color, y_base, amp, phase) in enumerate(
            [
                ((255, 180, 84, 120), H * 0.46, H * 0.055, 0.2),
                ((251, 113, 133, 170), H * 0.54, H * 0.07, 1.6),
                ((167, 139, 250, 190), H * 0.63, H * 0.06, 3.1),
            ]
        ):
            points = [(0, H)]
            for px in range(0, W + 1, max(2, W // 80)):
                py = y_base + math.sin(px / W * math.pi * 2.2 + phase) * amp
                points.append((px, py))
            points.append((W, H))
            d.polygon(points, fill=color)
        cx, cy, r = W * 0.68, H * 0.25, W * 0.13
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(255, 240, 210, 215))

    elif style == "moon":
        cx, cy, r = W * 0.56, H * 0.31, W * 0.25
        d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(214, 250, 245, 235))
        off = W * 0.085
        d.ellipse([cx - r + off, cy - r - off * 0.5, cx + r + off, cy + r - off * 0.5], fill=(10, 60, 66, 255))
        for sx, sy, sr in ((0.2, 0.16, 0.008), (0.32, 0.28, 0.005), (0.8, 0.14, 0.007), (0.16, 0.4, 0.004), (0.86, 0.34, 0.005), (0.72, 0.09, 0.004)):
            d.ellipse([W * sx - W * sr, H * sy - W * sr, W * sx + W * sr, H * sy + W * sr], fill=(230, 255, 250, 190))
        for i in range(4):
            y = H * (0.52 + i * 0.045)
            d.line([(W * 0.12, y), (W * (0.72 - i * 0.11), y)], fill=_with_alpha(accent, 100 - i * 18), width=max(2, W // 130))

    elif style == "grid":
        for i in range(0, 11):
            x = W * i / 10
            d.line([(x, 0), (x, H * 0.72)], fill=(167, 139, 250, 34), width=max(1, W // 240))
        for j in range(0, 8):
            y = H * j / 11
            d.line([(0, y), (W, y)], fill=(167, 139, 250, 34), width=max(1, W // 240))
        cx, cy, r = W * 0.5, H * 0.33, W * 0.22
        for k, alpha in enumerate((240, 140, 80)):
            rr = r - k * W * 0.055
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=_with_alpha(accent, alpha), width=max(2, W // 70))
        d.ellipse([cx - W * 0.035, cy - W * 0.035, cx + W * 0.035, cy + W * 0.035], fill=(240, 236, 255, 245))
        d.line([(W * 0.5, 0), (W * 0.5, H * 0.64)], fill=(167, 139, 250, 55), width=max(1, W // 200))

    elif style == "bloom":
        cx, cy = W * 0.52, H * 0.34
        colors = [accent, (244, 114, 182), (167, 139, 250), (96, 165, 250)]
        for i in range(10):
            angle = math.radians(i * 36)
            rx, ry = W * 0.27, W * 0.115
            # Petal approximated by a rotated ellipse through polygon points
            points = []
            for t in range(0, 360, 12):
                a = math.radians(t)
                px = math.cos(a) * rx
                py = math.sin(a) * ry
                points.append((cx + px * math.cos(angle) - py * math.sin(angle), cy + px * math.sin(angle) + py * math.cos(angle)))
            color = colors[i % len(colors)]
            d.polygon(points, outline=_with_alpha(color, 170), fill=None)
        d.ellipse([cx - W * 0.07, cy - W * 0.07, cx + W * 0.07, cy + W * 0.07], fill=(255, 235, 250, 235))
        for i in range(0, 6):
            y = H * (0.57 + i * 0.022)
            d.line([(0, y), (W, y)], fill=(244, 114, 182, 28), width=max(1, W // 220))

    img = img.filter(ImageFilter.GaussianBlur(radius=0.6)).resize((w, h), Image.Resampling.LANCZOS)
    return img.convert("RGB")


def _finish_poster(cover: Image.Image, title: str, tag: str, accent: tuple[int, int, int], w: int, h: int, radius: int) -> Image.Image:
    """Add gradient, tag and title, then round the corners."""
    card = cover.convert("RGBA")
    grad = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grad)
    start = int(h * 0.38)
    for y in range(start, h):
        t = (y - start) / max(1, h - start - 1)
        gd.line([(0, y), (w, y)], fill=(4, 8, 18, int(250 * (t**1.35))))
    card = Image.alpha_composite(card, grad)
    d = ImageDraw.Draw(card)
    pad = int(w * 0.09)
    max_text_w = w - pad * 2

    # Title, up to two lines, shrinking to fit.
    size = int(h * 0.082)
    title_f = font("semibold", size)
    lines = wrap_text(d, title, title_f, max_text_w)
    if len(lines) > 2:
        lines = lines[:1] + [" ".join(lines[1:])]
        lines = wrap_text(d, lines[0] + " " + lines[1], title_f, max_text_w)
        if len(lines) > 2:
            lines = [truncate_text(d, lines[0], title_f, max_text_w), truncate_text(d, lines[1] + "…", title_f, max_text_w)]
    while size > int(h * 0.045) and (len(lines) > 2 or any(d.textlength(line, font=title_f) > max_text_w for line in lines)):
        size -= 1
        title_f = font("semibold", size)
        lines = wrap_text(d, title, title_f, max_text_w)[:2]
    line_h = int(size * 1.16)
    block_h = len(lines) * line_h
    title_top = h - pad - block_h
    tag_size = max(10, int(h * 0.032))
    tag_f = font("semibold", tag_size)
    tag_y = title_top - int(h * 0.065)
    # accent tick + tag
    d.rounded_rectangle([pad, tag_y + tag_size * 0.30, pad + w * 0.055, tag_y + tag_size * 0.42], radius=w * 0.008, fill=accent)
    tracked_text(d, (pad + w * 0.075, tag_y), tag.upper(), tag_f, accent, tracking=max(0.8, h * 0.0045))
    for i, line in enumerate(lines):
        d.text((pad, title_top + i * line_h), line, font=title_f, fill=(250, 251, 255))

    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=radius, fill=255)
    card.putalpha(mask)
    # Soft inner border
    border = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle(
        [0, 0, w - 1, h - 1], radius=radius, outline=(255, 255, 255, 38), width=max(1, int(w * 0.008))
    )
    return Image.alpha_composite(card, border)


class MediaWallScene:
    id = "media"
    title = "Media Wall"
    subtitle = "Poster cards from a folder or samples"
    accent = AMBER

    def __init__(self) -> None:
        self._bg_size: tuple[int, int] | None = None
        self._bg: Image.Image | None = None
        self._cache_key: tuple | None = None
        self._posters: list[Image.Image] = []
        self._source_label = "Sample collection"
        self._last_scan = 0.0
        self._scroll = 0.0
        self._last_time: float | None = None

    def _background(self, w: int, h: int) -> Image.Image:
        if self._bg is not None and self._bg_size == (w, h):
            return self._bg
        base = add_glows(
            vertical_gradient(w, h, (8, 11, 22), (13, 18, 34)),
            [
                ((0.58, -0.55, 1.12, 0.62), (255, 142, 84, 42)),
                ((-0.16, 0.25, 0.36, 1.25), (86, 92, 230, 34)),
            ],
            blur=h * 0.18,
        )
        overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        od = ImageDraw.Draw(overlay)
        for i in range(1, 20):
            x = int(w * i / 20)
            od.line([(x, 0), (x, h)], fill=(190, 205, 255, 5), width=1)
        base = Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")
        self._bg, self._bg_size = base, (w, h)
        return base

    # ----------------------------------------------------------- posters
    def _ensure_posters(self, w: int, h: int, folder: str, card_w: int, card_h: int, radius: int, s: float) -> None:
        now = time.monotonic()
        if self._cache_key is not None and now - self._last_scan < 1.0:
            # Still validate the cheap dimensions/folder part of the key.
            key_head = self._cache_key[:3]
            if key_head == (folder, card_w, card_h):
                return
        self._last_scan = now
        files: list[tuple[Path, int]] = []
        if folder:
            try:
                root = Path(folder)
                for path in sorted(root.iterdir(), key=lambda p: p.name.lower()):
                    if len(files) >= MAX_POSTERS:
                        break
                    try:
                        if path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS:
                            files.append((path, path.stat().st_mtime_ns))
                    except OSError:
                        continue
            except OSError:
                files = []

        key = (folder, card_w, card_h, tuple(files))
        if key == self._cache_key and self._posters:
            return

        posters: list[Image.Image] = []
        if files:
            for path, _mtime in files:
                try:
                    with Image.open(path) as src:
                        src = ImageOps.exif_transpose(src).convert("RGB")
                        cover = ImageOps.fit(src, (card_w, card_h), method=Image.Resampling.LANCZOS, centering=(0.5, 0.4))
                    posters.append(_finish_poster(cover, _pretty_title(path), "From your library", MINT, card_w, card_h, radius))
                except Exception:  # noqa: BLE001 - skip unreadable/corrupt images
                    continue
        if posters:
            self._source_label = Path(folder).name or folder
        else:
            posters = []
            for sample in _SAMPLES:
                cover = _sample_cover(sample, card_w, card_h)
                posters.append(_finish_poster(cover, sample.title, sample.tag, _rgb(sample.accent), card_w, card_h, radius))
            if folder:
                self._source_label = "Samples (no readable images in folder)"
            else:
                self._source_label = "Sample collection"
        self._posters = posters
        self._cache_key = key

    # ------------------------------------------------------------- render
    def render(self, ctx: RenderContext) -> Image.Image:
        w, h = ctx.width, ctx.height
        s = h / 738.0
        img = self._background(w, h).copy()
        d = ImageDraw.Draw(img)
        margin_x = int(48 * s)
        card_h = int(round(h * 0.64))
        card_w = int(round(card_h * 0.70))
        radius = int(18 * s)
        top = int(104 * s)
        gap = int(25 * s)
        step = card_w + gap
        self._ensure_posters(w, h, ctx.config.media_folder.strip(), card_w, card_h, radius, s)

        # ------------------------------------------------------------ top bar
        logo_size = 34 * s
        draw_logo(d, margin_x, int(28 * s), logo_size)
        brand_f = font("semibold", 16 * s)
        brand_right = tracked_text(d, (margin_x + logo_size + 14 * s, int(35 * s)), "WINBAR", brand_f, TEXT, tracking=1.7 * s)
        dot_x = brand_right + 16 * s
        d.ellipse([dot_x, 44 * s, dot_x + 4 * s, 48 * s], fill=AMBER)
        tracked_text(d, (dot_x + 14 * s, int(36 * s)), "PRESENTS", font("semibold", 11.5 * s), FAINT, tracking=1.9 * s)

        clock_f = font("semibold", 18 * s)
        date_f = font("semibold", 11 * s)
        clock_text = ctx.now.strftime("%H:%M")
        date_text = ctx.now.strftime("%a %d %b").upper()
        clock_w = d.textlength(clock_text, font=clock_f)
        d.text((w - margin_x, 31 * s), clock_text, font=clock_f, fill=TEXT, anchor="ra")
        tracked_text(d, (w - margin_x - clock_w - 18 * s, 38 * s), date_text, date_f, MUTED, tracking=1.6 * s, anchor_right=True)
        # thin separator between date and clock
        sep_x = w - margin_x - clock_w - 9 * s
        d.line([(sep_x, 33 * s), (sep_x, 52 * s)], fill=(52, 68, 100), width=max(1, int(s)))

        # ----------------------------------------------------------- posters
        posters = self._posters
        count = len(posters)
        scroll = bool(ctx.config.media_scroll) and count > 0
        now_t = time.monotonic()
        dt = 0.0 if self._last_time is None else min(0.25, max(0.0, now_t - self._last_time))
        self._last_time = now_t

        placements: list[tuple[int, int]] = []
        if count:
            if scroll:
                cycle = step * count
                self._scroll = (self._scroll + 34.0 * s * dt) % cycle
                offset = self._scroll
                k_min = -1
                k_max = count + int(math.ceil(w / step)) + 2
                for k in range(k_min, k_max + 1):
                    x = int(round(k * step - offset))
                    if x + card_w <= 0 or x >= w:
                        continue
                    placements.append((k % count, x))
            else:
                n_show = min(count, max(1, (w + gap) // step))
                total_w = n_show * card_w + (n_show - 1) * gap
                x_start = (w - total_w) // 2
                for k in range(n_show):
                    placements.append((k, x_start + k * step))

        # Big outlined index numerals sit behind the cards.
        if placements:
            overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            od = ImageDraw.Draw(overlay)
            num_f = font("display", 178 * s)
            for idx, x in placements:
                idx_text = f"{idx + 1:02d}" if idx < 99 else "••"
                od.text((x - 18 * s, top + card_h - 142 * s), idx_text, font=num_f, fill=(17, 26, 47, 255), stroke_width=max(2, int(2 * s)), stroke_fill=(122, 146, 188, 62))
            img = Image.alpha_composite(img.convert("RGBA"), overlay).convert("RGB")
            d = ImageDraw.Draw(img)

            # Soft drop shadow then the rounded poster.
            for _idx, x in placements:
                d.rounded_rectangle([x + 5 * s, top + 12 * s, x + card_w + 5 * s, top + card_h + 12 * s], radius=radius, fill=(4, 7, 16))
            for idx, x in placements:
                img.paste(posters[idx], (x, top), posters[idx])
            d = ImageDraw.Draw(img)

            if scroll:
                fade = max(24, int(66 * s))
                edge = Image.new("RGBA", (w, h), (0, 0, 0, 0))
                ed = ImageDraw.Draw(edge)
                for i in range(fade):
                    t = i / max(1, fade - 1)
                    alpha = int(225 * ((1.0 - t) ** 1.6))
                    ed.line([(i, top - 20), (i, top + card_h + 14)], fill=(7, 10, 21, alpha))
                    ed.line([(w - 1 - i, top - 20), (w - 1 - i, top + card_h + 14)], fill=(7, 10, 21, alpha))
                img = Image.alpha_composite(img.convert("RGBA"), edge).convert("RGB")
                d = ImageDraw.Draw(img)

        # ------------------------------------------------ label under posters
        label_y = top + card_h + int(24 * s)
        d.rounded_rectangle([margin_x, label_y + 3 * s, margin_x + 4 * s, label_y + 19 * s], radius=2 * s, fill=AMBER)
        tracked_text(d, (margin_x + 16 * s, label_y), "NOW SHOWING", font("semibold", 12.5 * s), TEXT, tracking=1.9 * s)
        now_w = sum(d.textlength(ch, font=font("semibold", 12.5 * s)) + 1.9 * s for ch in "NOW SHOWING") - 1.9 * s
        source_f = font("regular", 14 * s)
        d.text((margin_x + 16 * s + now_w + 16 * s, label_y - 1 * s), truncate_text(d, self._source_label, source_f, w * 0.42), font=source_f, fill=MUTED)
        meta = f"{count} title{'s' if count != 1 else ''}  ·  {'Auto-scroll' if ctx.config.media_scroll else 'Static'}  ·  {ctx.config.fps} fps"
        d.text((w - margin_x, label_y), meta, font=font("regular", 13 * s), fill=FAINT, anchor="ra")

        # -------------------------------------------------------------- footer
        fy = int(682 * s)
        d.line([(margin_x, fy), (w - margin_x, fy)], fill=LINE, width=1)
        foot_y = int(698 * s)
        tracked_text(d, (margin_x, foot_y), "WINBAR  /  MEDIA WALL", font("semibold", 11.5 * s), MUTED, tracking=1.8 * s)
        ip = ctx.ips[0] if ctx.ips else "127.0.0.1"
        d.text((w - margin_x, foot_y), f"{ctx.hostname}  ·  {ip}:{ctx.port}", font=font("regular", 13 * s), fill=MUTED, anchor="ra")
        return img
