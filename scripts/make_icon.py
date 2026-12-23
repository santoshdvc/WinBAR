"""Generate the WinBAR brand assets (app icon, tray icon, full logo, Android launcher).

Every asset is drawn procedurally with Pillow from the WinBAR brand sheet:
a cyan-to-purple rounded tile holding a phone-and-bar glyph with a Windows
logo, clock, cloud, music note and signal bars, plus the "WinBAR" wordmark.

Outputs
-------
pc/winbar/assets/winbar.ico, winbar-256.png, winbar-512.png, winbar-64.png, winbar-logo.png
pc/winbar/assets/winbar-tray.ico, winbar-tray-64.png
docs/branding/winbar-logo.png, winbar-icon-512.png, winbar-tray-64.png
android/app/src/main/res/drawable-nodpi/ic_launcher_foreground.png
android/app/src/main/res/drawable/ic_launcher_background.xml

Usage (from the project root):
    python scripts/make_icon.py
"""

from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "pc" / "winbar" / "assets"
DOCS_BRAND = ROOT / "docs" / "branding"
RES = ROOT / "android" / "app" / "src" / "main" / "res"
FONT_BOLD = ROOT / "scripts" / "fonts" / "Poppins-Bold.ttf"

ICO_SIZES = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)]

# Brand palette sampled from the WinBAR brand sheet.
CYAN = (0, 229, 255)
SKY = (34, 173, 255)
BLUE = (74, 124, 255)
VIOLET = (150, 78, 253)
PURPLE = (176, 74, 250)
NAVY_TOP = (7, 27, 51)
NAVY_BOTTOM = (21, 11, 57)

# Glyph geometry uses the 409 px reference tile coordinates, scaled to 1024.
REF = 409.0
SC = 1024.0 / REF  # logical 1024-space units per reference unit

# Bounding box of the phone + bar glyph inside the 1024 logical tile.
GLYPH_BBOX = (
    int(29 * SC),
    int(107 * SC),
    int(round(380 * SC)),
    int(round(302 * SC)),
)


# --------------------------------------------------------------------------- helpers
def _rgb(color: tuple[int, int, int]) -> tuple[int, int, int]:
    return (int(color[0]), int(color[1]), int(color[2]))


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (int(round(a[0] + (b[0] - a[0]) * t)), int(round(a[1] + (b[1] - a[1]) * t)), int(round(a[2] + (b[2] - a[2]) * t)))


def _color_at(stops: list[tuple[float, tuple[int, int, int]]], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    if t <= stops[0][0]:
        return _rgb(stops[0][1])
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        if t <= t1:
            span = t1 - t0
            return _mix(c0, c1, 0.0 if span <= 0 else (t - t0) / span)
    return _rgb(stops[-1][1])


def _linear_gradient(size: tuple[int, int], stops: list[tuple[float, tuple[int, int, int]]], p0=(0.0, 0.0), p1=(1.0, 1.0)) -> Image.Image:
    """RGB linear gradient rendered on a coarse grid then smoothly enlarged."""
    w, h = size
    gw, gh = 128, 128
    small = Image.new("RGB", (gw, gh))
    px = small.load()
    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
    denom = dx * dx + dy * dy or 1.0
    for y in range(gh):
        v = (y + 0.5) / gh
        for x in range(gw):
            u = (x + 0.5) / gw
            px[x, y] = _color_at(stops, ((u - p0[0]) * dx + (v - p0[1]) * dy) / denom)
    return small.resize((w, h), Image.Resampling.BICUBIC)


def _gradient_masks(stops, p0=(0.0, 0.0), p1=(1.0, 1.0)):
    return [(t, _rgb(c)) for t, c in stops]


def _paint(base: Image.Image, mask: Image.Image, gradient: Image.Image) -> None:
    layer = gradient.convert("RGBA")
    layer.putalpha(mask)
    base.alpha_composite(layer)


def _radial_glow(base: Image.Image, center: tuple[float, float], radius: float, color: tuple[int, int, int], strength: float) -> None:
    """Add a soft radial colour glow to an RGBA/RGB image (same size)."""
    w, h = base.size
    small = 128
    alpha = Image.new("L", (small, small))
    px = alpha.load()
    cx, cy = center[0] * small, center[1] * small
    rr = radius * small
    for y in range(small):
        for x in range(small):
            dist = ((x + 0.5 - cx) ** 2 + (y + 0.5 - cy) ** 2) ** 0.5 / rr
            if dist < 1.0:
                fall = (1.0 - dist) ** 2
                px[x, y] = int(round(255 * strength * fall))
    mask = alpha.resize((w, h), Image.Resampling.BICUBIC)
    layer = Image.new("RGBA", (w, h), color + (255,))
    layer.putalpha(mask)
    base.alpha_composite(layer)


class GlyphCanvas:
    """Draws the phone + bar glyph in reference (409 tile) coordinates at any master scale."""

    def __init__(self, master: int, *, mono: bool = False, fill_bar: bool = True, fill_phone: bool = False) -> None:
        self.size = master
        self.k = master / 1024.0
        self.u = SC * self.k  # master pixels per reference unit
        self.mono = mono
        self.fill_bar = fill_bar
        self.fill_phone = fill_phone
        self.img = Image.new("RGBA", (master, master), (0, 0, 0, 0))

    # ---- geometry helpers (reference units)
    def _new_mask(self) -> Image.Image:
        return Image.new("L", (self.size, self.size), 0)

    def _rr_mask(self, box, radius: float) -> Image.Image:
        m = self._new_mask()
        d = ImageDraw.Draw(m)
        u = self.u
        x0, y0, x1, y1 = [v * u for v in box]
        d.rounded_rectangle([x0, y0, x1, y1], radius=radius * u, fill=255)
        return m

    def _ellipse_mask(self, cx: float, cy: float, rx: float, ry: float | None = None) -> Image.Image:
        m = self._new_mask()
        d = ImageDraw.Draw(m)
        u = self.u
        ry = rx if ry is None else ry
        d.ellipse([(cx - rx) * u, (cy - ry) * u, (cx + rx) * u, (cy + ry) * u], fill=255)
        return m

    def _poly_mask(self, pts) -> Image.Image:
        m = self._new_mask()
        d = ImageDraw.Draw(m)
        u = self.u
        d.polygon([(x * u, y * u) for x, y in pts], fill=255)
        return m

    def _line_mask(self, pts, width: float) -> Image.Image:
        m = self._new_mask()
        d = ImageDraw.Draw(m)
        u = self.u
        w = max(1, int(round(width * u)))
        pixels = [(x * u, y * u) for x, y in pts]
        d.line(pixels, fill=255, width=w, joint="curve")
        r = w / 2.0
        for x, y in pixels:
            d.ellipse([x - r, y - r, x + r, y + r], fill=255)
        return m

    @staticmethod
    def _ring(outer: Image.Image, inner: Image.Image) -> Image.Image:
        return ImageChops.subtract(outer, inner)

    @staticmethod
    def _union(*masks: Image.Image) -> Image.Image:
        out = masks[0]
        for m in masks[1:]:
            out = ImageChops.lighter(out, m)
        return out

    # ---- paints
    def _outline_gradient(self) -> Image.Image:
        if self.mono:
            return Image.new("RGB", (self.size, self.size), (255, 255, 255))
        return _linear_gradient(
            (self.size, self.size),
            [
                (0.0, (14, 224, 250)),
                (0.38, (40, 166, 255)),
                (0.68, (102, 106, 255)),
                (1.0, (170, 80, 253)),
            ],
            p0=(0.10, 0.55),
            p1=(0.90, 0.45),
        )

    def _icon_gradient(self) -> Image.Image:
        if self.mono:
            return Image.new("RGB", (self.size, self.size), (255, 255, 255))
        return _linear_gradient((self.size, self.size), [(0.0, (247, 245, 255)), (0.55, (232, 235, 255)), (1.0, (196, 164, 255))], p0=(0.3, 0.1), p1=(0.7, 1.0))

    def _lavender_gradient(self) -> Image.Image:
        if self.mono:
            return Image.new("RGB", (self.size, self.size), (255, 255, 255))
        return _linear_gradient((self.size, self.size), [(0.0, (245, 238, 255)), (0.6, (220, 203, 255)), (1.0, (180, 134, 255))], p0=(0.3, 0.1), p1=(0.7, 1.0))

    def _cyan_gradient(self) -> Image.Image:
        if self.mono:
            return Image.new("RGB", (self.size, self.size), (255, 255, 255))
        return _linear_gradient((self.size, self.size), [(0.0, (62, 228, 255)), (1.0, (12, 200, 244))], p0=(0.3, 0.0), p1=(0.7, 1.0))

    # ---- draw
    def render(self) -> Image.Image:
        # phone outline
        phone_outer = self._rr_mask((82, 107, 327, 240), 48)
        phone_inner = self._rr_mask((96, 121, 313, 226), 34)
        phone_mask = self._ring(phone_outer, phone_inner)

        if self.fill_phone:
            _paint(self.img, self._rr_mask((82, 107, 327, 240), 48), _linear_gradient((self.size, self.size), [(0.0, (7, 24, 48)), (1.0, (18, 12, 54))]))
        _paint(self.img, phone_mask, self._outline_gradient())

        # camera dot
        dot_color = (255, 255, 255) if self.mono else (70, 108, 210)
        _paint(self.img, self._ellipse_mask(204.5, 150, 7.6), Image.new("RGB", (self.size, self.size), dot_color))

        # bar interior (covers the phone outline behind it)
        bar_outer = self._rr_mask((29, 193, 380, 302), 50)
        if self.fill_bar:
            bar_fill = _linear_gradient((self.size, self.size), [(0.0, (9, 28, 54)), (0.5, (7, 17, 40)), (1.0, (15, 12, 48))], p0=(0.05, 0.1), p1=(0.95, 0.8))
            _paint(self.img, bar_outer, bar_fill)
        bar_inner = self._rr_mask((43, 207, 366, 288), 36)
        _paint(self.img, self._ring(bar_outer, bar_inner), self._outline_gradient())

        # ------------------------------------------------------------ bar icons
        # Windows logo (slightly slanted four panes)
        panes = [
            [(63, 232), (84, 229), (84, 247), (62, 248)],
            [(88, 228), (112, 224), (110, 244), (88, 246)],
            [(60, 251), (83, 250), (83, 269), (59, 270)],
            [(88, 249), (110, 247), (110, 266), (88, 268)],
        ]
        win_mask = self._union(*[self._poly_mask(p) for p in panes])
        _paint(self.img, win_mask, self._cyan_gradient())

        # separator
        sep_mask = self._rr_mask((132.5, 224, 136.3, 272), 1.9)
        sep_color = (255, 255, 255) if self.mono else (112, 235, 250)
        _paint(self.img, sep_mask, Image.new("RGB", (self.size, self.size), sep_color))

        # clock
        clock_ring = self._ring(self._ellipse_mask(175, 248, 19.5), self._ellipse_mask(175, 248, 15.3))
        hand = self._line_mask([(174.5, 237.5), (174.5, 249.5), (185.5, 259.0)], 4.2)
        _paint(self.img, self._union(clock_ring, hand), self._icon_gradient())

        # cloud (filled silhouette minus an eroded copy gives a clean outline)
        cloud_shapes = [
            self._rr_mask((207, 249, 256, 268), 9.5),
            self._ellipse_mask(220, 254, 11.5),
            self._ellipse_mask(235.5, 243, 13.5),
            self._ellipse_mask(247.5, 254, 10.5),
        ]
        silhouette = self._union(*cloud_shapes)
        cloud_stroke = 4.1
        erode_px = max(1, int(round(cloud_stroke * self.u)))
        eroded = silhouette.filter(ImageFilter.MinFilter(2 * erode_px + 1))
        cloud_mask = self._ring(silhouette, eroded)
        _paint(self.img, cloud_mask, self._icon_gradient())

        # music note (beamed pair of eighth notes)
        music_parts = [
            self._ellipse_mask(281.0, 258.0, 7.2),
            self._ellipse_mask(298.5, 254.5, 7.2),
            self._rr_mask((280.2, 231.5, 286.4, 258.0), 3.1),
            self._rr_mask((297.7, 226.0, 303.9, 254.5), 3.1),
            self._poly_mask([(280.2, 229.0), (303.9, 222.0), (303.9, 230.4), (280.2, 237.4)]),
        ]
        _paint(self.img, self._union(*music_parts), self._lavender_gradient())

        # signal bars
        bars = [(319.5, 250), (330.5, 242), (341.5, 234), (352.5, 224)]
        bar_masks = []
        for i, (bx, top) in enumerate(bars):
            bar_masks.append(self._rr_mask((bx, top, bx + 6.6, 267), 3.3))
        _paint(self.img, self._union(*bar_masks), self._lavender_gradient())
        return self.img


def _glyph_master(master: int, *, mono: bool = False, fill_phone: bool = True) -> Image.Image:
    return GlyphCanvas(master, mono=mono, fill_bar=True, fill_phone=fill_phone).render()


def _crop_glyph(master_img: Image.Image) -> Image.Image:
    s = master_img.width / 1024.0
    box = tuple(int(round(v * s)) for v in GLYPH_BBOX)
    return master_img.crop(box)


# --------------------------------------------------------------------------- app icon
def draw_icon(master: int = 2048) -> Image.Image:
    """The WinBAR app icon (rounded tile with the phone-and-bar glyph)."""
    k = master / 1024.0
    r = int(round(236 * k))
    tile_box = [0, 0, master - 1, master - 1]
    tile_mask = Image.new("L", (master, master), 0)
    ImageDraw.Draw(tile_mask).rounded_rectangle(tile_box, radius=r, fill=255)

    # tile fill: deep navy gradients with soft cyan / violet glows
    img = Image.new("RGBA", (master, master), (0, 0, 0, 0))
    fill = _linear_gradient(
        (master, master),
        [(0.0, (6, 28, 50)), (0.45, (8, 22, 50)), (0.78, (17, 15, 58)), (1.0, (24, 10, 62))],
        p0=(0.08, 0.06),
        p1=(0.94, 0.96),
    )
    _paint(img, tile_mask, fill)
    _radial_glow(img, (0.30, 0.30), 0.42, (0, 150, 210), 0.22)
    _radial_glow(img, (0.80, 0.55), 0.48, (110, 55, 240), 0.30)
    _radial_glow(img, (0.52, 0.98), 0.42, (40, 70, 220), 0.20)
    # glows must not spill outside the rounded tile
    img.putalpha(tile_mask)

    # tile border
    stroke = int(round(38 * k))
    inner = Image.new("L", (master, master), 0)
    ImageDraw.Draw(inner).rounded_rectangle([stroke, stroke, master - 1 - stroke, master - 1 - stroke], radius=max(1, r - stroke), fill=255)
    border_mask = ImageChops.subtract(tile_mask, inner)
    border = _linear_gradient(
        (master, master),
        [(0.0, (0, 228, 252)), (0.30, (18, 174, 255)), (0.62, (78, 118, 255)), (0.84, (150, 70, 253)), (1.0, (177, 74, 250))],
        p0=(0.10, 0.08),
        p1=(0.90, 0.92),
    )
    _paint(img, border_mask, border)

    glyph = GlyphCanvas(master, fill_bar=True, fill_phone=False).render()
    img.alpha_composite(glyph)
    return img


def draw_tray_icon(master: int = 1024) -> Image.Image:
    """Simplified white-on-transparent tray glyph (phone + bar + Windows logo)."""
    u = master / 380.0  # proportions measured from the 380 px tray reference cell
    img = Image.new("RGBA", (master, master), (0, 0, 0, 0))
    white = Image.new("RGB", (master, master), (255, 255, 255))

    def rr(box, radius):
        m = Image.new("L", (master, master), 0)
        ImageDraw.Draw(m).rounded_rectangle([v * u for v in box], radius=radius * u, fill=255)
        return m

    # phone outline
    phone_outer = rr((76, 79, 246, 205), 36)
    phone_inner = rr((90, 93, 232, 191), 22)
    phone_mask = ImageChops.subtract(phone_outer, phone_inner)

    # bar
    bar_outer = rr((42, 152, 280, 251), 46)
    bar_inner = rr((57, 167, 265, 236), 31)
    bar_mask = ImageChops.subtract(bar_outer, bar_inner)
    glyph_mask = ImageChops.lighter(ImageChops.subtract(phone_mask, bar_outer), bar_mask)

    # camera dot
    dot = Image.new("L", (master, master), 0)
    ImageDraw.Draw(dot).ellipse([(155 * u), (108 * u), (167 * u), (120 * u)], fill=255)
    glyph_mask = ImageChops.lighter(glyph_mask, dot)

    # Windows logo (4 panes) inside the bar
    panes = [
        [(133, 184), (156, 181), (156, 197), (133, 199)],
        [(160, 180), (188, 177), (188, 195), (160, 197)],
        [(130, 202), (154, 200), (154, 216), (130, 218)],
        [(158, 199), (187, 197), (187, 215), (158, 217)],
    ]
    win = Image.new("L", (master, master), 0)
    wd = ImageDraw.Draw(win)
    for pane in panes:
        wd.polygon([(x * u, y * u) for x, y in pane], fill=255)
    glyph_mask = ImageChops.lighter(glyph_mask, win)

    _paint(img, glyph_mask, white)
    return img


# --------------------------------------------------------------------------- full logo
def _text_mask(text: str, font: ImageFont.FreeTypeFont, pad: int = 24) -> Image.Image:
    tmp = Image.new("L", (10, 10))
    d = ImageDraw.Draw(tmp)
    box = d.textbbox((0, 0), text, font=font)
    w = int(box[2] - box[0]) + pad * 2
    h = int(box[3] - box[1]) + pad * 2
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).text((pad - box[0], pad - box[1]), text, font=font, fill=255)
    return m


def draw_logo(master_glyph: int = 2048) -> Image.Image:
    """Horizontal WinBAR logo: glyph | WinBAR wordmark, transparent background."""
    glyph = _crop_glyph(_glyph_master(master_glyph, fill_phone=True))
    target_h = 420
    glyph = glyph.resize((round(glyph.width * target_h / glyph.height), target_h), Image.Resampling.LANCZOS)

    font_size = 292
    font = ImageFont.truetype(str(FONT_BOLD), font_size)
    pad = 24
    m_win = _text_mask("Win", font, pad)
    m_bar = _text_mask("BAR", font, pad)
    cap_top = m_win.getbbox()[1]
    cap_bottom = m_win.getbbox()[3]
    word_h = cap_bottom - cap_top
    word_w = m_win.width + m_bar.width - pad * 2

    gap = 46
    divider_w = 8
    divider_h = 250
    margin = 20
    width = margin + glyph.width + gap + divider_w + gap + word_w + margin
    height = glyph.height + margin * 2
    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))

    # glyph
    gy = (height - glyph.height) // 2
    canvas.alpha_composite(glyph, (margin, gy))

    # divider
    dx = margin + glyph.width + gap
    dy = (height - divider_h) // 2
    divider_mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(divider_mask).rounded_rectangle([dx, dy, dx + divider_w - 1, dy + divider_h - 1], radius=divider_w // 2, fill=255)
    divider_grad = _linear_gradient((width, height), [(0.0, (32, 212, 250)), (0.45, (62, 142, 255)), (1.0, (164, 86, 255))], p0=(dx / width, dy / height), p1=(dx / width, (dy + divider_h) / height))
    _paint(canvas, divider_mask, divider_grad)

    # wordmark: baseline aligns the visible cap height with the glyph centre
    wx = dx + divider_w + gap
    wy = (height - word_h) // 2 - cap_top
    white_mask = Image.new("L", (width, height), 0)
    white_mask.paste(m_win, (wx, wy))
    white_grad = Image.new("RGB", (width, height), (244, 247, 253))
    _paint(canvas, white_mask, white_grad)

    bar_mask = Image.new("L", (width, height), 0)
    bar_mask.paste(m_bar, (wx + m_win.width - pad * 2, wy))
    bar_bbox = bar_mask.getbbox()
    bar_grad = _linear_gradient(
        (width, height),
        [(0.0, (40, 208, 252)), (0.35, (60, 160, 255)), (0.65, (110, 104, 255)), (0.86, (165, 82, 251)), (1.0, (183, 76, 248))],
        p0=(bar_bbox[0] / width, 0.35),
        p1=(bar_bbox[2] / width, 0.65),
    )
    _paint(canvas, bar_mask, bar_grad)
    return canvas


# --------------------------------------------------------------------------- Android assets
def _write_android(glyph_master: Image.Image) -> None:
    bg_xml = """<?xml version="1.0" encoding="utf-8"?>
<vector xmlns:android="http://schemas.android.com/apk/res/android"
    xmlns:aapt="http://schemas.android.com/aapt"
    android:width="108dp"
    android:height="108dp"
    android:viewportWidth="108"
    android:viewportHeight="108">
    <path android:pathData="M0,0h108v108h-108z">
        <aapt:attr name="android:fillColor">
            <gradient
                android:type="linear"
                android:startX="0"
                android:startY="0"
                android:endX="108"
                android:endY="108">
                <item android:offset="0.0" android:color="#FF071B33" />
                <item android:offset="0.55" android:color="#FF0A1736" />
                <item android:offset="1.0" android:color="#FF180C3C" />
            </gradient>
        </aapt:attr>
    </path>
</vector>
"""
    (RES / "drawable").mkdir(parents=True, exist_ok=True)
    (RES / "drawable" / "ic_launcher_background.xml").write_text(bg_xml, encoding="utf-8")
    old_fg = RES / "drawable" / "ic_launcher_foreground.xml"
    if old_fg.exists():
        old_fg.unlink()

    # adaptive foreground: 432x432 transparent, glyph kept inside the 66dp safe zone
    size = 432
    fg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    glyph = _crop_glyph(glyph_master)
    target_w = 236
    glyph = glyph.resize((target_w, round(glyph.height * target_w / glyph.width)), Image.Resampling.LANCZOS)
    fg.alpha_composite(glyph, ((size - glyph.width) // 2, (size - glyph.height) // 2))
    nodpi = RES / "drawable-nodpi"
    nodpi.mkdir(parents=True, exist_ok=True)
    fg.save(nodpi / "ic_launcher_foreground.png", format="PNG")


# --------------------------------------------------------------------------- build
def _save_png(img: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG")


def _save_ico(master: Image.Image, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Pillow writes multi-size ICOs from a square master.
    base = master.resize((256, 256), Image.Resampling.LANCZOS)
    base.save(path, format="ICO", sizes=ICO_SIZES)


def build_all() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    DOCS_BRAND.mkdir(parents=True, exist_ok=True)

    icon_master = draw_icon(2048)
    icon_512 = icon_master.resize((512, 512), Image.Resampling.LANCZOS)
    icon_256 = icon_master.resize((256, 256), Image.Resampling.LANCZOS)
    icon_64 = icon_master.resize((64, 64), Image.Resampling.LANCZOS)
    _save_png(icon_512, ASSETS / "winbar-512.png")
    _save_png(icon_256, ASSETS / "winbar-256.png")
    _save_png(icon_64, ASSETS / "winbar-64.png")
    _save_ico(icon_master, ASSETS / "winbar.ico")

    tray_master = draw_tray_icon(1024)
    _save_png(tray_master.resize((64, 64), Image.Resampling.LANCZOS), ASSETS / "winbar-tray-64.png")
    _save_ico(tray_master, ASSETS / "winbar-tray.ico")

    glyph_master = _glyph_master(2048, fill_phone=True)
    logo = draw_logo()
    _save_png(logo, ASSETS / "winbar-logo.png")

    _save_png(logo, DOCS_BRAND / "winbar-logo.png")
    _save_png(icon_512, DOCS_BRAND / "winbar-icon-512.png")
    _save_png(tray_master.resize((128, 128), Image.Resampling.LANCZOS), DOCS_BRAND / "winbar-tray-128.png")
    # dark-background preview used in the README header
    preview = Image.new("RGBA", (logo.width + 80, logo.height + 80), (7, 11, 20, 255))
    preview.alpha_composite(logo, (40, 40))
    _save_png(preview, DOCS_BRAND / "winbar-banner.png")

    _write_android(glyph_master)

    for p in sorted(ASSETS.glob("winbar*")):
        print(f"wrote {p.relative_to(ROOT)}  ({p.stat().st_size:,} bytes)")


if __name__ == "__main__":
    build_all()
