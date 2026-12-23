"""Render clean 1600x738 scene previews for the README / docs.

The desktop scenes use a synthetic demo desktop so the previews do not expose
the real screen of whoever runs this script.

Usage (from the project root):
    python scripts/render_previews.py
"""

from __future__ import annotations

import math
import sys
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pc"))

from winbar.config import Config, sanitize  # noqa: E402
from winbar.gpu_monitor import GpuReading  # noqa: E402
from winbar.media_bridge import MediaInfo  # noqa: E402
from winbar.media_scene import MediaWallScene  # noqa: E402
from winbar.scenes import (  # noqa: E402
    CommandCenterScene,
    DesktopMirrorScene,
    DesktopStripScene,
    RenderContext,
)
from winbar.system_info import SystemStats  # noqa: E402
from winbar.weather import WeatherInfo  # noqa: E402

WIDTH, HEIGHT = 1600, 738
OUT_DIR = ROOT / "docs" / "screenshots"

STATS = SystemStats(
    cpu_percent=37.5,
    mem_percent=52.0,
    mem_used_gb=8.2,
    mem_total_gb=16.0,
    battery_percent=86.0,
    battery_plugged=True,
    uptime_seconds=9300.0,
    gpus=[
        GpuReading(name="Intel(R) Iris(R) Xe Graphics", short_name="Intel Iris Xe", util_percent=11.2),
        GpuReading(
            name="NVIDIA GeForce GTX 1650",
            short_name="NVIDIA GTX 1650",
            util_percent=0.0,
            mem_used_mb=512.0,
            mem_total_mb=4096.0,
            temp_c=41.0,
        ),
    ],
)
CPU_HISTORY = [22, 28, 25, 34, 30, 41, 38, 46, 42, 39, 48, 52, 44, 40, 43, 49, 46, 50, 47, 44]

DEMO_WEATHER = WeatherInfo(
    ok=True,
    temp_c=27.4,
    feels_c=28.0,
    hi_c=31.0,
    lo_c=19.0,
    code=2,
    kind="partly",
    description="Partly cloudy",
    place="Hemgir, Odisha",
    is_day=True,
)
DEMO_MEDIA = MediaInfo(
    available=True,
    playing=True,
    title="Blinding Lights",
    artist="The Weeknd",
    album="After Hours",
    app="Spotify",
    position=81.0,
    duration=200.0,
)


def demo_desktop(width: int = 1920, height: int = 1080) -> Image.Image:
    """A synthetic desktop wallpaper with a few app-like panels."""
    base = Image.new("RGB", (width, height), (14, 20, 38))
    px = base.load()
    for y in range(height):
        t = y / (height - 1)
        for x in range(0, width, 4):
            u = x / (width - 1)
            r = int(16 + 22 * u + 10 * math.sin(t * 3.1))
            g = int(28 + 70 * (1 - t) * (0.4 + 0.6 * u) + 18 * math.sin(u * 5 + t * 2))
            b = int(62 + 70 * (1 - u) + 30 * t)
            for k in range(4):
                if x + k < width:
                    px[x + k, y] = (r, g, b)

    glow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([width * 0.52, -height * 0.35, width * 1.12, height * 0.55], fill=(88, 220, 205, 120))
    gd.ellipse([-width * 0.18, height * 0.45, width * 0.42, height * 1.25], fill=(118, 96, 240, 110))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=150))
    base = Image.alpha_composite(base.convert("RGBA"), glow).convert("RGB")
    draw = ImageDraw.Draw(base)

    # Window 1: light analytics panel.
    wx, wy, ww, wh = 180, 150, 760, 520
    draw.rounded_rectangle([wx + 10, wy + 16, wx + ww + 10, wy + wh + 16], radius=22, fill=(6, 10, 22))
    draw.rounded_rectangle([wx, wy, wx + ww, wy + wh], radius=22, fill=(244, 247, 252))
    draw.ellipse([wx + 24, wy + 22, wx + 40, wy + 38], fill=(251, 113, 133))
    draw.ellipse([wx + 48, wy + 22, wx + 64, wy + 38], fill=(255, 196, 84))
    draw.ellipse([wx + 72, wy + 22, wx + 88, wy + 38], fill=(74, 222, 128))
    draw.line([(wx, wy + 58), (wx + ww, wy + 58)], fill=(222, 228, 238), width=2)
    draw.text((wx + 34, wy + 84), "Weekly overview", fill=(22, 32, 52))
    draw.rounded_rectangle([wx + 34, wy + 118, wx + 250, wy + 124], radius=3, fill=(206, 214, 226))
    colors = [(45, 190, 176), (96, 118, 236), (255, 180, 84), (251, 113, 133), (45, 190, 176), (96, 118, 236)]
    for i, color in enumerate(colors):
        bh = 90 + (i * 53) % 150
        bx = wx + 46 + i * 112
        draw.rounded_rectangle([bx, wy + wh - 60 - bh, bx + 66, wy + wh - 60], radius=12, fill=color)
    # Line chart card.
    cx, cy, cw, ch = 880, 150, 860, 520
    draw.rounded_rectangle([cx + 10, cy + 16, cx + cw + 10, cy + ch + 16], radius=22, fill=(6, 10, 22))
    draw.rounded_rectangle([cx, cy, cx + cw, cy + ch], radius=22, fill=(17, 25, 44))
    draw.text((cx + 34, cy + 30), "Realtime signal", fill=(196, 210, 232))
    points = []
    for i in range(36):
        u = i / 35
        val = 0.52 + 0.22 * math.sin(u * 7.5) + 0.12 * math.sin(u * 19 + 1.3) + 0.08 * math.cos(u * 3.1)
        points.append((cx + 44 + u * (cw - 88), cy + ch - 70 - val * (ch - 170)))
    draw.line(points, fill=(94, 234, 212), width=6, joint="curve")
    for i in range(1, 5):
        gy = cy + 110 + i * 78
        draw.line([(cx + 40, gy), (cx + cw - 40, gy)], fill=(34, 48, 76), width=2)
    draw.rounded_rectangle([cx + 40, cy + ch - 62, cx + 300, cy + ch - 30], radius=8, fill=(26, 38, 64))
    draw.rounded_rectangle([cx + 316, cy + ch - 62, cx + 470, cy + ch - 30], radius=8, fill=(26, 38, 64))
    # Small clock widget bottom-left.
    kx, ky, kw, kh = 180, 720, 520, 220
    draw.rounded_rectangle([kx, ky, kx + kw, ky + kh], radius=26, fill=(11, 18, 34))
    draw.rounded_rectangle([kx, ky, kx + kw, ky + kh], radius=26, outline=(52, 74, 112), width=2)
    draw.text((kx + 34, ky + 34), "20:41", fill=(243, 247, 252))
    draw.rounded_rectangle([kx + 34, ky + 140, kx + 330, ky + 150], radius=5, fill=(70, 92, 130))
    draw.rounded_rectangle([kx + 34, ky + 166, kx + 240, ky + 176], radius=5, fill=(46, 64, 96))

    # Taskbar.
    draw.rectangle([0, height - 56, width, height], fill=(10, 15, 28))
    draw.line([(0, height - 56), (width, height - 56)], fill=(34, 48, 76), width=2)
    for i, color in enumerate([(94, 234, 212), (255, 180, 84), (167, 139, 250), (251, 113, 133), (243, 247, 252)]):
        tx = 28 + i * 62
        draw.rounded_rectangle([tx, height - 44, tx + 36, height - 8], radius=10, fill=color)
    draw.text((width - 150, height - 38), "20:41", fill=(200, 212, 232))
    return base


def make_ctx(**overrides) -> RenderContext:
    clients = [dict(id=1, name="Android phone", width=2257, height=1080, link="Wi-Fi", frames_sent=1240)]
    defaults = dict(
        width=WIDTH,
        height=HEIGHT,
        now=datetime(2026, 12, 22, 20, 41, 8),
        hostname="DESKTOP-STUDIO",
        ips=["192.168.1.24"],
        port=8765,
        pin="4821",
        version="1.0.0",
        stats=STATS,
        cpu_history=CPU_HISTORY,
        clients=clients,
        config=sanitize(Config(pin="4821", media_scroll=False)),
        frames_published=1240,
    )
    defaults.update(overrides)
    return RenderContext(**defaults)


def main() -> int:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    desktop = demo_desktop()

    renders = {
        "scene-command-center.png": CommandCenterScene().render(
            make_ctx(weather=DEMO_WEATHER, media=DEMO_MEDIA, volume=0.43, audio_available=True)
        ),
        "scene-media-wall.png": MediaWallScene().render(make_ctx()),
        "scene-desktop-strip.png": DesktopStripScene().render(make_ctx(grab=lambda: desktop)),
        "scene-whole-desktop.png": DesktopMirrorScene().render(make_ctx(grab=lambda: desktop)),
    }
    for name, image in renders.items():
        target = OUT_DIR / name
        image.save(target, optimize=True)
        print(f"wrote {target.relative_to(ROOT)}  {image.size[0]}x{image.size[1]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
