"""Optional touch-passthrough: turns taps on the phone into Windows mouse input."""

from __future__ import annotations

import ctypes
import sys
import threading
import time

from .capture import get_primary_screen_size, strip_crop_box

IS_WINDOWS = sys.platform == "win32"

_MOUSEEVENTF_LEFTDOWN = 0x0002
_MOUSEEVENTF_LEFTUP = 0x0004


def touch_supported() -> bool:
    return IS_WINDOWS


def map_touch_for_aspect(
    nx: float,
    ny: float,
    scene_id: str,
    pan_x: float,
    pan_y: float,
    aspect: float,
    screen_size: tuple[int, int] | None = None,
) -> tuple[int, int]:
    nx = max(0.0, min(1.0, float(nx)))
    ny = max(0.0, min(1.0, float(ny)))
    sw, sh = screen_size or get_primary_screen_size()
    if scene_id == "desktop_strip":
        box = strip_crop_box(sw, sh, aspect, pan_x, pan_y)
        return int(round(box.left + nx * box.width)), int(round(box.top + ny * box.height))
    return int(round(nx * sw)), int(round(ny * sh))


class InputController:
    """Applies touch messages from the phone to the local Windows desktop."""

    def __init__(self) -> None:
        self._dragging = False
        self._lock = threading.Lock()
        self.last_error: str = ""

    def handle_touch(self, message: dict, scene_id: str, pan_x: float, pan_y: float, aspect: float) -> bool:
        if not IS_WINDOWS:
            return False
        action = message.get("action")
        try:
            nx = float(message.get("x", 0.0))
            ny = float(message.get("y", 0.0))
        except (TypeError, ValueError):
            return False
        x, y = map_touch_for_aspect(nx, ny, scene_id, pan_x, pan_y, aspect)
        with self._lock:
            try:
                user32 = ctypes.windll.user32
                if action == "tap":
                    user32.SetCursorPos(x, y)
                    user32.mouse_event(_MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
                    time.sleep(0.018)
                    user32.mouse_event(_MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
                    self._dragging = False
                elif action == "down":
                    user32.SetCursorPos(x, y)
                    if not self._dragging:
                        user32.mouse_event(_MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
                        self._dragging = True
                elif action == "move":
                    if self._dragging:
                        user32.SetCursorPos(x, y)
                elif action == "up":
                    if self._dragging:
                        user32.SetCursorPos(x, y)
                        user32.mouse_event(_MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
                        self._dragging = False
                else:
                    return False
                self.last_error = ""
                return True
            except (AttributeError, OSError) as exc:
                self.last_error = str(exc)
                return False

    def release(self) -> None:
        """Release a held mouse button, e.g. when touch mode is switched off."""
        if not IS_WINDOWS:
            return
        with self._lock:
            if self._dragging:
                try:
                    ctypes.windll.user32.mouse_event(_MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
                except (AttributeError, OSError):
                    pass
                self._dragging = False
