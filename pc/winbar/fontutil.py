"""Font lookup for the rendered scenes.

Uses Windows system fonts when available and falls back to common Linux/macOS
fonts or Pillow's bundled default so the host still runs anywhere.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

_FONT_DIRS = [
    Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
    Path("/usr/share/fonts/truetype/dejavu"),
    Path("/usr/share/fonts/truetype/liberation"),
    Path("/usr/share/fonts/truetype/noto"),
    Path("/usr/share/fonts"),
    Path("/Library/Fonts"),
    Path("/System/Library/Fonts/Supplemental"),
]

_CANDIDATES: dict[str, list[str]] = {
    "regular": ["segoeui.ttf", "SegoeUI.ttf", "DejaVuSans.ttf", "LiberationSans-Regular.ttf", "Arial.ttf"],
    "semibold": ["seguisb.ttf", "SegoeUI-Semibold.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "Arial Bold.ttf"],
    "bold": ["segoeuib.ttf", "segoeuiz.ttf", "DejaVuSans-Bold.ttf", "LiberationSans-Bold.ttf", "Arial Bold.ttf"],
    "black": ["seguibl.ttf", "seguibli.ttf", "DejaVuSans-Bold.ttf", "Arial Black.ttf"],
    "display": ["bahnschrift.ttf", "seguibl.ttf", "DejaVuSans-Bold.ttf", "Arial Bold.ttf"],
    "mono": ["CascadiaMono.ttf", "consola.ttf", "DejaVuSansMono.ttf", "LiberationMono-Regular.ttf"],
}

_VARIATIONS = {"display": ["Bold", "SemiBold", "Semi Bold", "Regular"]}


def _find_font_file(role: str) -> str | None:
    for name in _CANDIDATES.get(role, _CANDIDATES["regular"]):
        for folder in _FONT_DIRS:
            candidate = folder / name
            try:
                if candidate.is_file():
                    return str(candidate)
            except OSError:
                continue
    return None


@lru_cache(maxsize=256)
def _load(role: str, size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    path = _find_font_file(role)
    if path:
        try:
            font = ImageFont.truetype(path, size=size)
            if role in _VARIATIONS and hasattr(font, "set_variation_by_name"):
                for variation in _VARIATIONS[role]:
                    try:
                        font.set_variation_by_name(variation)
                        break
                    except (OSError, ValueError):
                        continue
            return font
        except OSError:
            pass
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def font(role: str, size: float) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    role = role if role in _CANDIDATES else "regular"
    return _load(role, max(6, int(round(size))))


def font_file(role: str) -> str | None:
    return _find_font_file(role)
