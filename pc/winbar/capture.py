"""Screen capture helpers for the desktop-backed scenes."""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass

from PIL import Image

IS_WINDOWS = sys.platform == "win32"

_dpi_done = False


def enable_dpi_awareness() -> None:
    """Make Tk geometry and screen grabs agree on high-DPI Windows displays."""
    global _dpi_done
    if _dpi_done or not IS_WINDOWS:
        return
    _dpi_done = True
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor aware
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass


@dataclass(frozen=True)
class CropBox:
    left: float
    top: float
    width: float
    height: float


def strip_crop_box(src_w: float, src_h: float, aspect: float, pan_x: float, pan_y: float) -> CropBox:
    """Largest rectangle of the requested aspect inside the source, panned 0..1."""
    src_w, src_h = max(1.0, float(src_w)), max(1.0, float(src_h))
    aspect = max(0.2, float(aspect))
    if src_w / src_h > aspect:
        crop_h = src_h
        crop_w = src_h * aspect
    else:
        crop_w = src_w
        crop_h = src_w / aspect
    crop_w = min(src_w, max(1.0, crop_w))
    crop_h = min(src_h, max(1.0, crop_h))
    left = (src_w - crop_w) * max(0.0, min(1.0, pan_x))
    top = (src_h - crop_h) * max(0.0, min(1.0, pan_y))
    return CropBox(left=left, top=top, width=crop_w, height=crop_h)


def make_desktop_strip(source: Image.Image, out_w: int, out_h: int, pan_x: float, pan_y: float) -> Image.Image:
    box = strip_crop_box(source.width, source.height, out_w / out_h, pan_x, pan_y)
    left, top = int(round(box.left)), int(round(box.top))
    right, bottom = int(round(box.left + box.width)), int(round(box.top + box.height))
    right = max(left + 1, min(source.width, right))
    bottom = max(top + 1, min(source.height, bottom))
    crop = source.crop((left, top, right, bottom))
    return crop.resize((out_w, out_h), Image.Resampling.BILINEAR).convert("RGB")


def make_desktop_mirror(source: Image.Image, out_w: int, out_h: int) -> Image.Image:
    """Squash the whole primary desktop into the strip's aspect ratio."""
    return source.resize((out_w, out_h), Image.Resampling.BILINEAR).convert("RGB")


class ScreenGrabber:
    """Grabs the primary monitor; returns None with last_error set on failure."""

    def __init__(self) -> None:
        self.last_error: str = ""

    def grab_primary(self) -> Image.Image | None:
        try:
            from PIL import ImageGrab

            image = ImageGrab.grab()
            if image.mode != "RGB":
                image = image.convert("RGB")
            self.last_error = ""
            return image
        except Exception as exc:  # noqa: BLE001 - capture can fail for many OS reasons
            self.last_error = f"{exc.__class__.__name__}: {exc}"
            return None


def get_primary_screen_size() -> tuple[int, int]:
    if IS_WINDOWS:
        try:
            user32 = ctypes.windll.user32
            width, height = int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))
            if width > 0 and height > 0:
                return width, height
        except (AttributeError, OSError):
            pass
    try:
        from PIL import ImageGrab

        with ImageGrab.grab() as image:
            return image.width, image.height
    except Exception:  # noqa: BLE001
        return 1920, 1080
