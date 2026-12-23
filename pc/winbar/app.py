"""WinBAR PC host: a Tkinter control room for streaming to an Android phone."""

from __future__ import annotations

import io
import os
import queue
import socket
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from collections import deque
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, messagebox

from PIL import Image, ImageDraw, ImageTk

from . import APP_NAME, VERSION
from .adb import AdbManager
from .app_launcher import launch_target
from .copilot import CopilotController
from .audio_control import AudioService
from .capture import ScreenGrabber, enable_dpi_awareness
from .config import (
    APP_SLOTS,
    DEFAULT_ASPECT,
    Config,
    load_config,
    sanitize_apps,
    save_config,
)
from .gpu_monitor import GpuMonitor
from .hub import Hub
from .input_control import InputController, touch_supported
from .media_bridge import MediaService
from .media_scene import MediaWallScene
from .netutil import get_lan_ips, get_primary_ip
from .scenes import (
    AMBER,
    CommandCenterScene,
    DesktopMirrorScene,
    DesktopStripScene,
    RenderContext,
    error_frame,
)
from .server import HostServer
from .system_info import SystemMonitor
from .tray import DEFAULT_TOOLTIP, TrayIcon, asset_path, icon_file
from .weather import WeatherService

# --------------------------------------------------------------------------- palette
BG = "#070B14"
SIDEBAR = "#0B1120"
CARD = "#0F1728"
CARD_LIGHT = "#131D32"
FIELD = "#0A1220"
BORDER = "#1E2B45"
BORDER_SOFT = "#182338"
TEXT = "#F3F7FC"
MUTED = "#8B98B3"
FAINT = "#5F6E8C"
ACCENT = "#5EEAD4"
ACCENT_HOVER = "#83F3E2"
AMBER_HEX = "#FFB454"
CORAL_HEX = "#FB7185"
LILAC_HEX = "#A78BFA"
GREEN_HEX = "#4ADE80"

SCENES = [
    ("command", "Command Center", "Clock, weather, apps, media, volume & Copilot", ACCENT, "#113B39"),
    ("media", "Media Wall", "Poster cards from a folder or samples", AMBER_HEX, "#3A2B18"),
    ("desktop_strip", "Desktop Strip", "Crop a live wide strip from your desktop", CORAL_HEX, "#3A2028"),
    ("desktop_mirror", "Whole Desktop", "Stretch the entire desktop into the strip", LILAC_HEX, "#2A2347"),
]


def round_rect_points(x1: float, y1: float, x2: float, y2: float, radius: float) -> list[float]:
    radius = max(0.0, min(radius, (x2 - x1) / 2, (y2 - y1) / 2))
    return [
        x1 + radius, y1,
        x2 - radius, y1,
        x2, y1,
        x2, y1 + radius,
        x2, y2 - radius,
        x2, y2,
        x2 - radius, y2,
        x1 + radius, y2,
        x1, y2,
        x1, y2 - radius,
        x1, y1 + radius,
        x1, y1,
    ]


def draw_round_rect(canvas: tk.Canvas, x1, y1, x2, y2, radius, **kwargs) -> int:
    return canvas.create_polygon(round_rect_points(x1, y1, x2, y2, radius), smooth=True, splinesteps=32, **kwargs)


# --------------------------------------------------------------------------- custom widgets
class LogoMark(tk.Canvas):
    """WinBAR app-icon tile rendered from the bundled brand asset."""

    def __init__(self, parent, size: int = 40, bg: str = SIDEBAR) -> None:
        super().__init__(parent, width=size, height=size, bg=bg, highlightthickness=0, bd=0)
        self._photo = None
        try:
            asset = Image.open(asset_path("winbar-64.png")).convert("RGBA")
            if asset.size != (size, size):
                asset = asset.resize((size, size), Image.Resampling.LANCZOS)
            self._photo = ImageTk.PhotoImage(asset)
            self.create_image(size // 2, size // 2, image=self._photo)
        except Exception:  # noqa: BLE001 - fall back to a flat drawn tile
            draw_round_rect(self, 1, 1, size - 1, size - 1, size * 0.22, fill="#0B1B33", outline="#2BB8FF", width=max(1, int(size * 0.05)))
            draw_round_rect(self, size * 0.22, size * 0.36, size * 0.78, size * 0.74, size * 0.18, fill="#07142A", outline="#4F8CFF", width=max(1, int(size * 0.06)))
            for i, (bx, by, bw, bh) in enumerate(((0.28, 0.47, 0.09, 0.07), (0.39, 0.47, 0.09, 0.07), (0.28, 0.56, 0.09, 0.07), (0.39, 0.56, 0.09, 0.07))):
                self.create_rectangle(size * bx, size * by, size * (bx + bw), size * (by + bh), fill="#22D3EE", outline="")


class RoundedButton(tk.Canvas):
    """Canvas-drawn rounded button that expands horizontally in pack/grid."""

    KINDS = {
        "primary": dict(bg=ACCENT, fg="#05201D", hover=ACCENT_HOVER, outline=ACCENT, down="#47C9B7"),
        "amber": dict(bg="#FFB454", fg="#2A1903", hover="#FFC879", outline="#FFB454", down="#E09B3F"),
        "secondary": dict(bg="#17233A", fg=TEXT, hover="#223255", outline="#2A3C5F", down="#111B2E"),
        "ghost": dict(bg=SIDEBAR, fg=MUTED, hover="#152036", outline="#22314E", down="#0E1729"),
    }

    def __init__(
        self,
        parent,
        text: str,
        command=None,
        kind: str = "primary",
        width: int | None = None,
        height: int = 36,
        font=None,
        radius: int = 10,
    ) -> None:
        parent_bg = parent.cget("bg")
        super().__init__(
            parent,
            width=width or 120,
            height=height,
            bg=parent_bg,
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.text = text
        self.command = command
        self.kind = self.KINDS.get(kind, self.KINDS["primary"])
        self.font = font or ("Segoe UI", 10, "bold")
        self.radius = radius
        self._hover = False
        self._pressed = False
        self._disabled = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)

    def _on_enter(self, _event) -> None:
        if not self._disabled:
            self._hover = True
            self._draw()

    def _on_leave(self, _event) -> None:
        self._hover = False
        self._pressed = False
        self._draw()

    def _on_press(self, _event) -> None:
        if not self._disabled:
            self._pressed = True
            self._draw()

    def _on_release(self, event) -> None:
        if self._disabled:
            return
        was_pressed = self._pressed
        self._pressed = False
        self._draw()
        inside = 0 <= event.x <= self.winfo_width() and 0 <= event.y <= self.winfo_height()
        if was_pressed and inside and self.command is not None:
            self.command()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 2 or h <= 2:
            return
        if self._disabled:
            fill, fg, outline = "#172135", "#56657F", "#1E2B42"
        elif self._pressed:
            fill, fg, outline = self.kind["down"], self.kind["fg"], self.kind["outline"]
        elif self._hover:
            fill, fg, outline = self.kind["hover"], self.kind["fg"], self.kind["outline"]
        else:
            fill, fg, outline = self.kind["bg"], self.kind["fg"], self.kind["outline"]
        draw_round_rect(self, 1, 1, w - 2, h - 2, self.radius, fill=fill, outline=outline, width=1)
        self.create_text(w / 2, h / 2 - 1, text=self.text, fill=fg, font=self.font)

    def set_text(self, text: str) -> None:
        self.text = text
        self._draw()

    def set_disabled(self, disabled: bool) -> None:
        self._disabled = bool(disabled)
        self.configure(cursor="arrow" if disabled else "hand2")
        self._draw()


class ToggleSwitch(tk.Canvas):
    def __init__(self, parent, value: bool = False, command=None, bg: str | None = None) -> None:
        super().__init__(
            parent,
            width=46,
            height=24,
            bg=bg or parent.cget("bg"),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.value = bool(value)
        self.command = command
        self.bind("<Button-1>", self._toggle)
        self.bind("<Configure>", lambda _e: self._draw())
        self._draw()

    def _toggle(self, _event=None) -> None:
        self.value = not self.value
        self._draw()
        if self.command is not None:
            self.command(self.value)

    def set(self, value: bool, notify: bool = False) -> None:
        self.value = bool(value)
        self._draw()
        if notify and self.command is not None:
            self.command(self.value)

    def _draw(self) -> None:
        self.delete("all")
        draw_round_rect(self, 1, 2, 45, 22, 10, fill=ACCENT if self.value else "#22314A", outline=ACCENT if self.value else "#2C3C59", width=1)
        cx = 34 if self.value else 12
        self.create_oval(cx - 8, 4, cx + 8, 20, fill="#F8FBFF" if self.value else "#9AA8C2", outline="")


class Slider(tk.Canvas):
    """Compact Canvas slider with a filled track and a draggable knob."""

    def __init__(self, parent, minimum: float, maximum: float, value: float, command, bg: str | None = None) -> None:
        super().__init__(
            parent,
            width=150,
            height=24,
            bg=bg or parent.cget("bg"),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.minimum = float(minimum)
        self.maximum = float(maximum)
        self.value = max(self.minimum, min(self.maximum, float(value)))
        self.command = command
        self._dragging = False
        self.bind("<Configure>", lambda _e: self._draw())
        self.bind("<Button-1>", self._on_press)
        self.bind("<B1-Motion>", self._on_drag)
        self.bind("<ButtonRelease-1>", self._on_release)
        self._draw()

    def _pad(self) -> float:
        return 8.0

    def _value_from_x(self, x: float) -> float:
        w = max(1, self.winfo_width())
        pad = self._pad()
        usable = max(1.0, w - 2 * pad)
        frac = max(0.0, min(1.0, (x - pad) / usable))
        return self.minimum + frac * (self.maximum - self.minimum)

    def _apply_x(self, x: float) -> None:
        value = self._value_from_x(x)
        if abs(value - self.value) < 1e-9:
            return
        self.value = value
        self._draw()
        if self.command is not None:
            self.command(self.value)

    def _on_press(self, event) -> None:
        self._dragging = True
        self._apply_x(event.x)

    def _on_drag(self, event) -> None:
        if self._dragging:
            self._apply_x(event.x)

    def _on_release(self, _event) -> None:
        self._dragging = False

    def set_value(self, value: float) -> None:
        self.value = max(self.minimum, min(self.maximum, float(value)))
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 20 or h <= 4:
            return
        pad = self._pad()
        x1, x2 = pad, w - pad
        cy = h / 2
        draw_round_rect(self, x1, cy - 3, x2, cy + 3, 3, fill="#1A2941", outline="")
        frac = (self.value - self.minimum) / max(1e-9, self.maximum - self.minimum)
        kx = x1 + (x2 - x1) * max(0.0, min(1.0, frac))
        if kx > x1 + 2:
            draw_round_rect(self, x1, cy - 3, kx, cy + 3, 3, fill=ACCENT, outline="")
        active = "#F7FFFD" if self._dragging else "#D9F8F2"
        self.create_oval(kx - 7, cy - 7, kx + 7, cy + 7, fill=active, outline=ACCENT, width=2)


class StatusPill(tk.Canvas):
    def __init__(self, parent, bg: str = BG) -> None:
        super().__init__(parent, width=210, height=30, bg=bg, highlightthickness=0, bd=0)
        self.font = ("Segoe UI", 9, "bold")
        self._text = ""
        self._fg = MUTED
        self._fill = CARD_LIGHT
        self.bind("<Configure>", lambda _e: self._draw())

    def set(self, text: str, fg: str, fill: str) -> None:
        self._text, self._fg, self._fill = text, fg, fill
        width = tkfont.Font(font=self.font).measure(text) + 34
        if int(self.cget("width")) != width:
            self.configure(width=width)
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 2:
            return
        draw_round_rect(self, 1, 1, w - 2, h - 2, 13, fill=self._fill, outline=self._fg, width=1)
        self.create_text(w / 2, h / 2 - 1, text=self._text, fill=self._fg, font=self.font)


class SceneCard(tk.Canvas):
    HEIGHT = 56

    def __init__(self, parent, scene: tuple, command, width: int = 340) -> None:
        super().__init__(
            parent,
            width=width,
            height=self.HEIGHT,
            bg=parent.cget("bg"),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.scene_id, self.title, self.subtitle, self.accent, self.tint = scene
        self.command = command
        self.selected = False
        self.hover = False
        self.bind("<Button-1>", lambda _e: self.command(self.scene_id))
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Configure>", lambda _e: self._draw())
        self._draw()

    def _on_enter(self, _event) -> None:
        self.hover = True
        self._draw()

    def _on_leave(self, _event) -> None:
        self.hover = False
        self._draw()

    def set_selected(self, selected: bool) -> None:
        self.selected = bool(selected)
        self._draw()

    def _draw(self) -> None:
        self.delete("all")
        w, h = self.winfo_width(), self.HEIGHT
        if w <= 2:
            return
        if self.selected:
            fill, outline, outline_w = "#16233C", self.accent, 2
        elif self.hover:
            fill, outline, outline_w = "#111B2F", "#2C3E61", 1
        else:
            fill, outline, outline_w = "#0E1729", BORDER_SOFT, 1
        draw_round_rect(self, 1, 1, w - 2, h - 2, 13, fill=fill, outline=outline, width=outline_w)

        # icon tile
        ix, iy, isz = 12, (h - 32) / 2, 32
        draw_round_rect(self, ix, iy, ix + isz, iy + isz, 9, fill=self.tint, outline=self.accent, width=1)
        cx, cy = ix + isz / 2, iy + isz / 2
        if self.scene_id == "command":
            self.create_oval(cx - 8, cy - 8, cx + 8, cy + 8, outline=self.accent, width=2)
            self.create_line(cx, cy, cx, cy - 5, fill=self.accent, width=2)
            self.create_line(cx, cy, cx + 4, cy + 2, fill=self.accent, width=2)
        elif self.scene_id == "media":
            for j, bh in enumerate((14, 20, 11)):
                px = cx - 8 + j * 6.5
                self.create_rectangle(px, cy + 9 - bh, px + 4, cy + 9, fill=self.accent if j != 1 else "#FFFFFF", outline="")
        elif self.scene_id == "desktop_strip":
            self.create_rectangle(cx - 10, cy - 7, cx + 10, cy + 7, outline=self.accent, width=2)
            self.create_rectangle(cx - 7, cy - 2, cx + 7, cy + 2, fill=self.accent, outline="")
        else:
            self.create_rectangle(cx - 6, cy - 5, cx + 6, cy + 5, outline=self.accent, width=2)
            for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1)):
                self.create_line(cx + dx * 7, cy + dy * 6, cx + dx * 10, cy + dy * 6, fill=self.accent, width=2)
                self.create_line(cx + dx * 7, cy + dy * 6, cx + dx * 7, cy + dy * 9, fill=self.accent, width=2)

        self.create_text(54, 19, text=self.title, anchor="w", fill=TEXT, font=("Segoe UI", 11, "bold"))
        self.create_text(54, 38, text=self.subtitle, anchor="w", fill=MUTED, font=("Segoe UI", 8))
        rx, ry = w - 23, h / 2
        if self.selected:
            self.create_oval(rx - 8, ry - 8, rx + 8, ry + 8, fill=self.accent, outline=self.accent)
            self.create_oval(rx - 3, ry - 3, rx + 3, ry + 3, fill="#0D1729", outline="")
        else:
            self.create_oval(rx - 7, ry - 7, rx + 7, ry + 7, outline="#3A4B6B", width=1)


# --------------------------------------------------------------------------- main app
class WinBARApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.ui_font, self.mono_font = self._pick_fonts()
        enable_dpi_awareness()

        self.cfg: Config = load_config()
        self.hostname = socket.gethostname() or "This PC"
        self.lan_ips = get_lan_ips()
        self.lan_ip = self.lan_ips[0] if self.lan_ips else get_primary_ip()
        self.events: queue.Queue = queue.Queue()
        self.hub = Hub(pin=self.cfg.pin, hostname=self.hostname, version=VERSION, events=self.events)
        self.hub.touch_enabled = self.cfg.touch_enabled
        self.hub.scene_title = self._scene_title(self.cfg.scene)
        # WINBAR_NO_DISCOVERY is a diagnostic hook (used by scripts/profile_host.py
        # for no-phone baseline runs); normal launches always answer UDP discovery.
        no_discovery = os.environ.get("WINBAR_NO_DISCOVERY", "").strip().lower() in ("1", "true", "yes")
        self.server = HostServer(self.hub, port=self.cfg.port, start_discovery=not no_discovery)
        self.gpu_monitor = GpuMonitor()
        self.monitor = SystemMonitor(gpu=self.gpu_monitor)
        self.weather = WeatherService(place=self.cfg.weather_place)
        self.media = MediaService()
        self.audio = AudioService()
        self.copilot = CopilotController()
        self.cpu_history: deque[float] = deque([0.0] * 36, maxlen=48)
        self.grabber = ScreenGrabber()
        self.input = InputController()
        self.adb = AdbManager()
        self._notice = ""
        self._notice_id = ""
        self._notice_until = 0.0
        self._notice_error = False
        self._apps_dialog: tk.Toplevel | None = None
        self._app_editor_rows: list[tuple[tk.StringVar, tk.StringVar]] = []

        self.scenes = {
            "command": CommandCenterScene(),
            "media": MediaWallScene(),
            "desktop_strip": DesktopStripScene(),
            "desktop_mirror": DesktopMirrorScene(),
        }
        self.clients: list[dict] = []
        self._client_names: dict[int, str] = {}
        self._log_lines: deque[str] = deque(maxlen=4)
        self._links = {cid: c[3] for cid, c in ((s[0], s) for s in SCENES)}
        self._scene_cards: dict[str, SceneCard] = {}
        self._preview_photo: ImageTk.PhotoImage | None = None
        self._last_frame: Image.Image | None = None
        self._last_preview_time = 0.0
        self._error_logged = ""
        self._linking = False
        self._adb_devices: list = []
        self._save_job: str | None = None
        self._closed = False
        self._frame_count = 0
        self._tick_job: str | None = None
        self._poll_job: str | None = None
        self._adb_job: str | None = None
        self._tray: TrayIcon | None = None
        self._tray_queue: queue.Queue[str] = queue.Queue()
        self._tray_hidden = False
        self._tray_hint_shown = False

        self.server.start()  # raises RuntimeError if the port is busy
        self.gpu_monitor.start()
        self.weather.start()
        self.media.start()
        self.audio.start()

        self._build_window()
        self._build_ui()
        self._select_scene(self.cfg.scene, log=False, save=False)
        self._update_status()
        self._log(f"Host ready on port {self.cfg.port}  ·  Wi-Fi {self.lan_ip}:{self.cfg.port}")
        self._log("Waiting for your phone - open WinBAR on the phone to pair.")
        if self.cfg.media_folder:
            pass
        self._init_tray()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close_requested)
        self.root.bind("<Unmap>", self._on_root_unmap, add="+")
        self._poll_events()
        self._tick_render()
        self.root.after(250, self._refresh_adb_async)
        self._adb_job = self.root.after(2600, self._periodic_adb)

    # ------------------------------------------------------------------ tray
    def _init_tray(self) -> None:
        """Create the notification-area icon (Windows only; optional)."""
        if sys.platform != "win32":
            return
        try:
            tray = TrayIcon(
                tooltip=DEFAULT_TOOLTIP,
                on_show=lambda: self._tray_queue.put("show"),
                on_quit=lambda: self._tray_queue.put("quit"),
            )
            if tray.start():
                self._tray = tray
            else:
                if tray.error:
                    self._log(f"Tray icon unavailable: {tray.error}")
        except Exception as exc:  # noqa: BLE001 - the host still works without a tray icon
            self._tray = None
            self._log(f"Tray icon unavailable: {exc}")

    def _on_root_unmap(self, event) -> None:
        # Tk sends <Unmap> when the window is minimized; tuck it away in the tray.
        if event.widget is not self.root or self._tray is None or self._closed or self._tray_hidden:
            return
        try:
            minimized = self.root.state() == "iconic"
        except tk.TclError:
            return
        if minimized:
            self.root.after(1, self._hide_to_tray)

    def _on_close_requested(self) -> None:
        # The X button parks the host in the tray instead of killing the stream;
        # Quit lives in the tray icon's context menu.
        if self._tray is not None:
            self._hide_to_tray()
        else:
            self.close()

    def _hide_to_tray(self) -> None:
        if self._closed or self._tray_hidden or self._tray is None:
            return
        self._tray_hidden = True
        try:
            self.root.withdraw()
        except tk.TclError:
            return
        self._tray.set_tooltip(f"{APP_NAME} — running in the system tray")
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            self._tray.notify(
                f"{APP_NAME} is still running",
                "It keeps streaming to your phone. Click the tray icon to reopen it, or right-click it and choose Quit WinBAR.",
            )
        self._log("Minimized to the system tray (click the tray icon to reopen)")

    def _restore_from_tray(self) -> None:
        if self._closed:
            return
        self._tray_hidden = False
        try:
            self.root.deiconify()
            self.root.state("normal")
            self.root.lift()
            self.root.focus_force()
        except tk.TclError:
            return
        if self._tray is not None:
            self._tray.set_tooltip(DEFAULT_TOOLTIP)

    def _poll_tray(self) -> None:
        try:
            while True:
                command = self._tray_queue.get_nowait()
                if command == "show":
                    self._restore_from_tray()
                elif command == "quit":
                    self.close()
                    return
        except queue.Empty:
            pass

    # --------------------------------------------------------------- window
    def _pick_fonts(self) -> tuple[str, str]:
        try:
            families = set(tkfont.families(self.root))
        except tk.TclError:
            families = set()
        ui = next((f for f in ("Segoe UI", "Inter", "Helvetica Neue", "DejaVu Sans", "Arial") if f in families), "TkDefaultFont")
        mono = next((f for f in ("Cascadia Mono", "Consolas", "DejaVu Sans Mono", "Courier New") if f in families), "TkFixedFont")
        return ui, mono

    def _build_window(self) -> None:
        self.root.title(f"{APP_NAME}  ·  Android strip display host")
        self.root.configure(bg=BG)
        self.root.configure(highlightthickness=0)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w = min(1320, max(1080, sw - 120))
        h = min(870, max(690, sh - 110))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 12)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(1080, 690)
        try:
            self._set_icon()
        except Exception:  # noqa: BLE001 - icon is cosmetic
            pass
        self._enable_dark_titlebar()

    def _enable_dark_titlebar(self) -> None:
        """Ask Windows 10/11 to draw a dark title bar that matches the app."""
        if sys.platform != "win32":
            return
        try:
            import ctypes

            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            if not hwnd:
                hwnd = self.root.winfo_id()
            value = ctypes.c_int(1)
            for attribute in (20, 19):  # DWMWA_USE_IMMERSIVE_DARK_MODE (20H1+ then older builds)
                result = ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(value), ctypes.sizeof(value))
                if result == 0:
                    break
        except Exception:  # noqa: BLE001 - purely cosmetic, older Windows may not support it
            pass

    def _set_icon(self) -> None:
        try:
            icon = Image.open(asset_path("winbar-256.png")).convert("RGBA")
        except Exception:  # noqa: BLE001 - drawn fallback
            icon = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            d = ImageDraw.Draw(icon)
            d.rounded_rectangle([1, 1, 62, 62], radius=14, fill=(8, 24, 48, 255), outline=(42, 184, 255, 255), width=3)
            d.rounded_rectangle([14, 22, 50, 46], radius=10, fill=(7, 20, 42, 255), outline=(86, 130, 255, 255), width=3)
            d.rectangle([22, 30, 27, 36], fill=(26, 214, 255, 255))
            d.rectangle([29, 30, 34, 36], fill=(26, 214, 255, 255))
        self._icon_photo = ImageTk.PhotoImage(icon)
        self.root.iconphoto(True, self._icon_photo)
        try:
            self.root.iconbitmap(default=str(icon_file()))
        except tk.TclError:
            pass

    # ------------------------------------------------------------------- UI
    def _build_ui(self) -> None:
        self.sidebar = tk.Frame(self.root, bg=SIDEBAR, width=388, highlightthickness=0)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)
        self._build_sidebar()

        self.main = tk.Frame(self.root, bg=BG)
        self.main.pack(side="left", fill="both", expand=True)
        self._build_main()

    def _build_sidebar(self) -> None:
        inner = tk.Frame(self.sidebar, bg=SIDEBAR)
        inner.pack(fill="both", expand=True, padx=22, pady=16)

        # brand
        brand = tk.Frame(inner, bg=SIDEBAR)
        brand.pack(fill="x")
        LogoMark(brand, 40, SIDEBAR).pack(side="left")
        brand_text = tk.Frame(brand, bg=SIDEBAR)
        brand_text.pack(side="left", padx=(11, 0), fill="x", expand=True)
        wordmark = tk.Frame(brand_text, bg=SIDEBAR)
        wordmark.pack(anchor="w")
        tk.Label(wordmark, text="Win", bg=SIDEBAR, fg=TEXT, font=(self.ui_font, 18, "bold"), padx=0, bd=0).pack(side="left")
        tk.Label(wordmark, text="BAR", bg=SIDEBAR, fg="#3FC4FF", font=(self.ui_font, 18, "bold"), padx=0, bd=0).pack(side="left")
        tk.Label(brand_text, text="ANDROID STRIP DISPLAY HOST", bg=SIDEBAR, fg=FAINT, font=(self.ui_font, 8, "bold")).pack(anchor="w")
        tk.Label(brand, text=f"v{VERSION}", bg=SIDEBAR, fg=FAINT, font=(self.ui_font, 8)).pack(side="right", anchor="n", pady=(3, 0))

        tk.Frame(inner, bg=BORDER_SOFT, height=1).pack(fill="x", pady=(13, 10))

        # scenes heading
        head = tk.Frame(inner, bg=SIDEBAR)
        head.pack(fill="x", pady=(0, 7))
        tk.Label(head, text="SCENE", bg=SIDEBAR, fg=FAINT, font=(self.ui_font, 8, "bold")).pack(side="left")
        tk.Label(head, text="4 modes", bg=SIDEBAR, fg=FAINT, font=(self.ui_font, 8)).pack(side="right")

        for scene in SCENES:
            card = SceneCard(inner, scene, self._on_scene_clicked, width=340)
            card.pack(fill="x", pady=(0, 6))
            self._scene_cards[scene[0]] = card

        self.options_frame = tk.Frame(inner, bg=SIDEBAR)
        self.options_frame.pack(fill="x", pady=(0, 2))

        tk.Frame(inner, bg=BORDER_SOFT, height=1).pack(fill="x", pady=(9, 9))

        # stream settings
        stream_head = tk.Frame(inner, bg=SIDEBAR)
        stream_head.pack(fill="x", pady=(0, 4))
        tk.Label(stream_head, text="STREAM TO PHONE", bg=SIDEBAR, fg=FAINT, font=(self.ui_font, 8, "bold")).pack(side="left")
        tk.Label(stream_head, text="auto aspect", bg=SIDEBAR, fg=FAINT, font=(self.ui_font, 8)).pack(side="right")

        self.fps_value = self.cfg.fps
        self.quality_value = self.cfg.quality
        self._make_slider_row(inner, "Frame rate", self.cfg.fps, 4, 24, self._on_fps_changed, lambda v: f"{int(round(v))} fps")
        self._make_slider_row(inner, "JPEG quality", self.cfg.quality, 45, 95, self._on_quality_changed, lambda v: f"{int(round(v))}")

        self.output_label = tk.Label(
            inner,
            text="Output 1600 × 738  ·  matches your phone",
            bg=SIDEBAR,
            fg=FAINT,
            font=(self.ui_font, 8),
            anchor="w",
            justify="left",
            wraplength=336,
        )
        self.output_label.pack(fill="x", pady=(4, 0))

        # footer
        footer = tk.Frame(inner, bg=SIDEBAR)
        footer.pack(side="bottom", fill="x", pady=(8, 0))
        tk.Frame(footer, bg=BORDER_SOFT, height=1).pack(fill="x", pady=(0, 8))
        self.server_label = tk.Label(footer, text="", bg=SIDEBAR, fg=FAINT, font=(self.ui_font, 8), anchor="w")
        self.server_label.pack(side="left")
        self.server_label.configure(text=f"Listening on 0.0.0.0:{self.cfg.port}  ·  UDP {self.cfg.port + 1}")
        tk.Label(footer, text="USB + Wi-Fi", bg=SIDEBAR, fg=FAINT, font=(self.ui_font, 8)).pack(side="right")
        tk.Label(
            footer,
            text="Minimizing or closing keeps the host running in the system tray.",
            bg=SIDEBAR,
            fg=FAINT,
            font=(self.ui_font, 8),
            anchor="w",
        ).pack(fill="x", pady=(4, 0))

    def _make_slider_row(self, parent, label: str, value: float, lo: float, hi: float, callback, formatter) -> None:
        row = tk.Frame(parent, bg=SIDEBAR)
        row.pack(fill="x", pady=2)
        tk.Label(row, text=label, bg=SIDEBAR, fg=MUTED, font=(self.ui_font, 9), width=11, anchor="w").pack(side="left")
        value_label = tk.Label(row, text=formatter(value), bg=SIDEBAR, fg=TEXT, font=(self.ui_font, 9, "bold"), width=7, anchor="e")

        def on_change(raw):
            value_label.configure(text=formatter(raw))
            callback(raw)

        scale = Slider(row, lo, hi, value, on_change, bg=SIDEBAR)
        scale.pack(side="left", fill="x", expand=True, padx=(0, 8))
        value_label.pack(side="right")
        if label == "Frame rate":
            self.fps_slider = scale
        elif label == "JPEG quality":
            self.quality_slider = scale

    def _build_main(self) -> None:
        pad = tk.Frame(self.main, bg=BG)
        pad.pack(fill="both", expand=True, padx=26, pady=(18, 18))

        # header
        header = tk.Frame(pad, bg=BG)
        header.pack(fill="x")
        titles = tk.Frame(header, bg=BG)
        titles.pack(side="left", fill="x", expand=True)
        tk.Label(titles, text="Live preview", bg=BG, fg=TEXT, font=(self.ui_font, 20, "bold")).pack(anchor="w")
        self.preview_subtitle = tk.Label(
            titles,
            text="This is exactly what your phone is showing, edge to edge.",
            bg=BG,
            fg=MUTED,
            font=(self.ui_font, 10),
        )
        self.preview_subtitle.pack(anchor="w", pady=(1, 0))

        right = tk.Frame(header, bg=BG)
        right.pack(side="right", anchor="ne")
        self.status_pill = StatusPill(right, bg=BG)
        self.status_pill.pack(anchor="e")
        self.meta_label = tk.Label(right, text="", bg=BG, fg=FAINT, font=(self.ui_font, 8), anchor="e")
        self.meta_label.pack(anchor="e", pady=(4, 0))

        # preview card
        preview_card = tk.Frame(pad, bg="#090F1B", highlightbackground=BORDER, highlightthickness=1)
        preview_card.pack(fill="both", expand=True, pady=(13, 13))
        self.preview = tk.Canvas(preview_card, bg="#050810", highlightthickness=0, bd=0)
        self.preview.pack(fill="both", expand=True, padx=11, pady=11)
        self.preview.bind("<Configure>", self._on_preview_resize)

        # bottom row
        bottom = tk.Frame(pad, bg=BG, height=222)
        bottom.pack(fill="x")
        bottom.pack_propagate(False)
        bottom.grid_columnconfigure(0, weight=11, uniform="bottom")
        bottom.grid_columnconfigure(1, weight=9, uniform="bottom")
        bottom.grid_rowconfigure(0, weight=1)
        self._build_connect_card(bottom)
        self._build_session_card(bottom)

    def _build_connect_card(self, parent) -> None:
        card = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        body = tk.Frame(card, bg=CARD)
        body.pack(fill="both", expand=True, padx=17, pady=13)

        head = tk.Frame(body, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text="Connect your phone", bg=CARD, fg=TEXT, font=(self.ui_font, 12, "bold")).pack(side="left")
        tk.Label(head, text="two ways to link", bg=CARD, fg=FAINT, font=(self.ui_font, 8)).pack(side="right")

        cols = tk.Frame(body, bg=CARD)
        cols.pack(fill="both", expand=True, pady=(10, 0))
        cols.grid_columnconfigure(0, weight=52, uniform="conn")
        cols.grid_columnconfigure(1, weight=3)
        cols.grid_columnconfigure(2, weight=43, uniform="conn")
        cols.grid_rowconfigure(0, weight=1)

        # ---- Wi-Fi column
        wifi = tk.Frame(cols, bg=CARD)
        wifi.grid(row=0, column=0, sticky="nsew")
        tk.Label(wifi, text="WI-FI  ·  SAME NETWORK", bg=CARD, fg=FAINT, font=(self.ui_font, 8, "bold")).pack(anchor="w")
        addr_row = tk.Frame(wifi, bg=CARD)
        addr_row.pack(fill="x", pady=(5, 6))
        self.address_var = tk.StringVar(value=f"{self.lan_ip}:{self.cfg.port}")
        addr_box = tk.Frame(addr_row, bg=FIELD, highlightbackground=BORDER, highlightthickness=1)
        addr_box.pack(side="left", fill="x", expand=True)
        tk.Label(addr_box, textvariable=self.address_var, bg=FIELD, fg=TEXT, font=(self.mono_font, 11, "bold"), anchor="w", padx=9, pady=6).pack(fill="x")
        RoundedButton(addr_row, "Copy", self._copy_address, kind="secondary", width=58, height=32, font=(self.ui_font, 8, "bold")).pack(side="left", padx=(6, 0))

        code_row = tk.Frame(wifi, bg=CARD)
        code_row.pack(fill="x")
        tk.Label(code_row, text="PAIRING CODE", bg=CARD, fg=FAINT, font=(self.ui_font, 8, "bold")).pack(side="left")
        self.code_label = tk.Label(code_row, text=self.cfg.pin, bg=CARD, fg=AMBER_HEX, font=(self.mono_font, 18, "bold"))
        self.code_label.pack(side="right", padx=(6, 0))
        tk.Label(wifi, text="Enter this address and code once in the phone app.", bg=CARD, fg=MUTED, font=(self.ui_font, 8), anchor="w").pack(fill="x", pady=(4, 0))

        tk.Frame(cols, bg=BORDER_SOFT, width=1).grid(row=0, column=1, sticky="ns", pady=2)

        # ---- USB column
        usb = tk.Frame(cols, bg=CARD)
        usb.grid(row=0, column=2, sticky="nsew", padx=(13, 0))
        tk.Label(usb, text="USB CABLE  ·  NO WI-FI NEEDED", bg=CARD, fg=FAINT, font=(self.ui_font, 8, "bold")).pack(anchor="w")
        dev_row = tk.Frame(usb, bg=CARD)
        dev_row.pack(fill="x", pady=(6, 6))
        self.adb_dot = tk.Canvas(dev_row, width=12, height=12, bg=CARD, highlightthickness=0, bd=0)
        self.adb_dot.pack(side="left", pady=(2, 0))
        self.adb_dot.create_oval(2, 2, 10, 10, fill=AMBER_HEX, outline="", tags="dot")
        self.adb_label = tk.Label(dev_row, text="Checking for USB devices…", bg=CARD, fg=TEXT, font=(self.ui_font, 9, "bold"), anchor="w", justify="left", wraplength=190)
        self.adb_label.pack(side="left", padx=(6, 0), fill="x", expand=True)
        self.link_btn = RoundedButton(usb, "Link over USB", self._link_usb_clicked, kind="primary", height=34, font=(self.ui_font, 9, "bold"))
        self.link_btn.pack(fill="x")
        tk.Label(
            usb,
            text="Runs adb reverse and opens the app. Needs USB debugging on the phone.",
            bg=CARD,
            fg=FAINT,
            font=(self.ui_font, 8),
            anchor="w",
            justify="left",
            wraplength=200,
        ).pack(fill="x", pady=(5, 0))

    def _build_session_card(self, parent) -> None:
        card = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        card.grid(row=0, column=1, sticky="nsew", padx=(7, 0))
        body = tk.Frame(card, bg=CARD)
        body.pack(fill="both", expand=True, padx=17, pady=13)

        head = tk.Frame(body, bg=CARD)
        head.pack(fill="x")
        tk.Label(head, text="Touch & session", bg=CARD, fg=TEXT, font=(self.ui_font, 12, "bold")).pack(side="left")
        self.touch_state_label = tk.Label(head, text="OFF", bg=CARD, fg=FAINT, font=(self.ui_font, 8, "bold"))
        self.touch_state_label.pack(side="right")

        touch_row = tk.Frame(body, bg=CARD)
        touch_row.pack(fill="x", pady=(10, 8))
        self.touch_switch = ToggleSwitch(touch_row, self.cfg.touch_enabled, self._on_touch_toggled, bg=CARD)
        self.touch_switch.pack(side="left", anchor="n", pady=(2, 0))
        touch_text = tk.Frame(touch_row, bg=CARD)
        touch_text.pack(side="left", padx=(10, 0), fill="x", expand=True)
        touch_title = "Touch passthrough" if touch_supported() else "Touch passthrough (Windows only)"
        tk.Label(touch_text, text=touch_title, bg=CARD, fg=TEXT, font=(self.ui_font, 10, "bold"), anchor="w").pack(fill="x")
        hint = "Tap and drag on the phone to control the PC cursor. Two-finger tap on the phone reopens its controls."
        if not touch_supported():
            hint = "This build forwards touches only on Windows."
            self.touch_switch.configure(cursor="arrow")
        tk.Label(touch_text, text=hint, bg=CARD, fg=MUTED, font=(self.ui_font, 8), anchor="w", justify="left", wraplength=280).pack(fill="x", pady=(1, 0))

        self.session_stats = tk.Label(body, text="No display connected", bg=CARD, fg=ACCENT, font=(self.ui_font, 8, "bold"), anchor="w")
        self.session_stats.pack(fill="x", pady=(0, 5))

        tk.Frame(body, bg=BORDER_SOFT, height=1).pack(fill="x", pady=(0, 6))
        self.log_label = tk.Label(body, text="", bg=CARD, fg=MUTED, font=(self.mono_font, 8), anchor="nw", justify="left", wraplength=300)
        self.log_label.pack(fill="both", expand=True)

    # -------------------------------------------------------------- logging
    def _log(self, message: str) -> None:
        stamp = datetime.now().strftime("%H:%M")
        self._log_lines.append(f"{stamp}  {message}")
        if hasattr(self, "log_label"):
            self.log_label.configure(text="\n".join(self._log_lines))

    # ----------------------------------------------------------- helpers/ui
    def _scene_title(self, scene_id: str) -> str:
        for sid, title, *_ in SCENES:
            if sid == scene_id:
                return title
        return "Command Center"

    def _schedule_save(self) -> None:
        if self._save_job is not None:
            try:
                self.root.after_cancel(self._save_job)
            except tk.TclError:
                pass
        self._save_job = self.root.after(500, self._save_now)

    def _save_now(self) -> None:
        self._save_job = None
        save_config(self.cfg)

    def _copy_address(self) -> None:
        text = f"{self.lan_ip}:{self.cfg.port}"
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._log(f"Copied Wi-Fi address {text}")

    # ------------------------------------------------------------- callbacks
    def _on_scene_clicked(self, scene_id: str) -> None:
        if scene_id != self.cfg.scene:
            self._select_scene(scene_id)
        elif scene_id == "media":
            pass

    def _select_scene(self, scene_id: str, log: bool = True, save: bool = True) -> None:
        if scene_id not in self.scenes:
            scene_id = "command"
        self.cfg.scene = scene_id
        self.hub.scene_title = self._scene_title(scene_id)
        for sid, card in self._scene_cards.items():
            card.set_selected(sid == scene_id)
        self._rebuild_options()
        self._update_status()
        if save:
            self._schedule_save()
        if log:
            self._log(f"Scene: {self._scene_title(scene_id)}")

    def _rebuild_options(self) -> None:
        for child in self.options_frame.winfo_children():
            child.destroy()
        parent = self.options_frame
        scene = self.cfg.scene
        if scene == "command":
            tk.Label(
                parent,
                text="Clock and weather, live CPU / memory / GPU load, six app shortcuts, media, volume and Copilot controls.",
                bg=SIDEBAR,
                fg=MUTED,
                font=(self.ui_font, 9),
                justify="left",
                anchor="w",
                wraplength=336,
            ).pack(fill="x", pady=(2, 6))
            self._build_command_options(parent)
        elif scene == "media":
            self._build_media_options(parent)
        elif scene == "desktop_strip":
            self._build_pan_options(parent)
        else:
            tk.Label(
                parent,
                text="Mirrors your whole primary display, resized to the phone's wider aspect. Desktop Strip keeps natural proportions instead.",
                bg=SIDEBAR,
                fg=MUTED,
                font=(self.ui_font, 9),
                justify="left",
                anchor="w",
                wraplength=336,
            ).pack(fill="x", pady=(4, 2))

    def _build_command_options(self, parent) -> None:
        row = tk.Frame(parent, bg=SIDEBAR)
        row.pack(fill="x", pady=(0, 2))
        tk.Label(row, text="Weather place", bg=SIDEBAR, fg=MUTED, font=(self.ui_font, 9), width=11, anchor="w").pack(side="left")
        self.weather_var = tk.StringVar(value=self.cfg.weather_place)
        entry = tk.Entry(
            row,
            textvariable=self.weather_var,
            bg=FIELD,
            fg=TEXT,
            insertbackground=TEXT,
            bd=0,
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            highlightcolor=ACCENT,
            font=(self.ui_font, 9),
        )
        entry.pack(side="left", fill="x", expand=True, ipady=4)
        entry.bind("<Return>", lambda _e: self._apply_weather_place())
        entry.bind("<FocusOut>", lambda _e: self._apply_weather_place())
        tk.Label(
            parent,
            text="City or region, like Hemgir or London. Leave empty to detect from your IP.",
            bg=SIDEBAR,
            fg=FAINT,
            font=(self.ui_font, 8),
            anchor="w",
            justify="left",
            wraplength=336,
        ).pack(fill="x", pady=(2, 6))
        RoundedButton(
            parent,
            "Edit 6 app buttons…",
            self._open_apps_editor,
            kind="ghost",
            height=32,
            font=(self.ui_font, 8, "bold"),
        ).pack(fill="x")

    def _apply_weather_place(self) -> None:
        var = getattr(self, "weather_var", None)
        if var is None:
            return
        try:
            raw = var.get()
        except tk.TclError:
            return
        self._set_weather_place(raw)

    def _set_weather_place(self, raw: str) -> None:
        cleaned = " ".join(str(raw or "").split())[:80]
        if cleaned == self.cfg.weather_place:
            return
        self.cfg.weather_place = cleaned
        self.weather.set_place(cleaned)
        self._save_now()
        if cleaned:
            self._log(f"Weather place: {cleaned}")
        else:
            self._log("Weather place: automatic (IP lookup)")

    def _open_apps_editor(self) -> None:
        if self._apps_dialog is not None:
            try:
                self._apps_dialog.lift()
                self._apps_dialog.focus_force()
                return
            except tk.TclError:
                self._apps_dialog = None
        dialog = tk.Toplevel(self.root)
        self._apps_dialog = dialog
        dialog.title("Command Center  ·  app buttons")
        dialog.configure(bg=SIDEBAR)
        dialog.resizable(False, False)
        dialog.transient(self.root)
        try:
            dialog.attributes("-topmost", True)
        except tk.TclError:
            pass

        body = tk.Frame(dialog, bg=SIDEBAR)
        body.pack(fill="both", expand=True, padx=22, pady=18)
        tk.Label(body, text="Six shortcut buttons", bg=SIDEBAR, fg=TEXT, font=(self.ui_font, 14, "bold")).pack(anchor="w")
        tk.Label(
            body,
            text="Each button opens an app, file, folder, website or Windows setting on this PC.",
            bg=SIDEBAR,
            fg=MUTED,
            font=(self.ui_font, 9),
            anchor="w",
            justify="left",
            wraplength=660,
        ).pack(anchor="w", pady=(2, 12))

        header = tk.Frame(body, bg=SIDEBAR)
        header.pack(fill="x", pady=(0, 4))
        tk.Label(header, text="#", bg=SIDEBAR, fg=FAINT, font=(self.ui_font, 8, "bold"), width=3, anchor="w").pack(side="left")
        tk.Label(header, text="BUTTON LABEL", bg=SIDEBAR, fg=FAINT, font=(self.ui_font, 8, "bold"), width=18, anchor="w").pack(side="left")
        tk.Label(
            header,
            text="OPENS (APP, FILE, URL OR SETTING)",
            bg=SIDEBAR,
            fg=FAINT,
            font=(self.ui_font, 8, "bold"),
            anchor="w",
        ).pack(side="left", fill="x", expand=True)

        apps = sanitize_apps(self.cfg.apps)
        self._app_editor_rows = []
        first_entry = None
        for i, slot in enumerate(apps[:APP_SLOTS]):
            row = tk.Frame(body, bg=SIDEBAR)
            row.pack(fill="x", pady=3)
            tk.Label(row, text=str(i + 1), bg=SIDEBAR, fg=FAINT, font=(self.ui_font, 10, "bold"), width=3, anchor="w").pack(side="left")
            label_var = tk.StringVar(value=slot.get("label", ""))
            target_var = tk.StringVar(value=slot.get("target", ""))
            label_entry = tk.Entry(
                row,
                textvariable=label_var,
                bg=FIELD,
                fg=TEXT,
                insertbackground=TEXT,
                bd=0,
                relief="flat",
                highlightthickness=1,
                highlightbackground=BORDER,
                highlightcolor=ACCENT,
                font=(self.ui_font, 10),
                width=18,
            )
            label_entry.pack(side="left", ipady=6, padx=(0, 8))
            target_entry = tk.Entry(
                row,
                textvariable=target_var,
                bg=FIELD,
                fg=TEXT,
                insertbackground=TEXT,
                bd=0,
                relief="flat",
                highlightthickness=1,
                highlightbackground=BORDER,
                highlightcolor=ACCENT,
                font=(self.ui_font, 10),
                width=42,
            )
            target_entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 8))
            RoundedButton(
                row,
                "Browse…",
                lambda tv=target_var: self._browse_app_target(tv),
                kind="ghost",
                width=76,
                height=30,
                font=(self.ui_font, 8, "bold"),
            ).pack(side="left")
            self._app_editor_rows.append((label_var, target_var))
            if first_entry is None:
                first_entry = label_entry

        tk.Label(
            body,
            text="Examples:  explorer.exe   ·   chrome.exe   ·   notepad.exe   ·   https://www.youtube.com   ·   ms-settings:   ·   calc.exe   ·   wt.exe",
            bg=SIDEBAR,
            fg=FAINT,
            font=(self.ui_font, 8),
            anchor="w",
            justify="left",
            wraplength=660,
        ).pack(fill="x", pady=(10, 12))

        actions = tk.Frame(body, bg=SIDEBAR)
        actions.pack(fill="x")
        RoundedButton(
            actions, "Cancel", self._close_apps_editor, kind="ghost", width=100, height=36, font=(self.ui_font, 9, "bold")
        ).pack(side="right")
        RoundedButton(
            actions, "Save buttons", self._save_apps_editor, kind="primary", width=140, height=36, font=(self.ui_font, 9, "bold")
        ).pack(side="right", padx=(0, 8))

        dialog.protocol("WM_DELETE_WINDOW", self._close_apps_editor)
        dialog.bind("<Escape>", lambda _e: self._close_apps_editor())
        dialog.update_idletasks()
        dw = max(720, dialog.winfo_reqwidth())
        dh = dialog.winfo_reqheight()
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        rw, rh = self.root.winfo_width(), self.root.winfo_height()
        dialog.geometry(f"{dw}x{dh}+{rx + max(0, (rw - dw) // 2)}+{ry + max(0, (rh - dh) // 2)}")
        try:
            dialog.grab_set()
        except tk.TclError:
            pass
        if first_entry is not None:
            dialog.after(60, lambda: self._focus_editor_entry(first_entry))

    @staticmethod
    def _focus_editor_entry(entry) -> None:
        try:
            if entry.winfo_exists():
                entry.focus_set()
        except tk.TclError:
            pass

    def _browse_app_target(self, var: tk.StringVar) -> None:
        chosen = filedialog.askopenfilename(
            parent=self._apps_dialog or self.root,
            title="Choose an app or file",
            filetypes=[("Programs", "*.exe *.bat *.cmd *.lnk"), ("All files", "*.*")],
        )
        if chosen:
            var.set(f'"{chosen}"')

    def _save_apps_editor(self) -> None:
        raw = [{"label": lv.get(), "target": tv.get()} for lv, tv in self._app_editor_rows]
        self.cfg.apps = sanitize_apps(raw)
        self._save_now()
        self._close_apps_editor()
        self._log("Updated the 6 Command Center buttons")
        self._last_preview_time = 0.0

    def _close_apps_editor(self) -> None:
        dialog = self._apps_dialog
        self._apps_dialog = None
        self._app_editor_rows = []
        if dialog is None:
            return
        try:
            dialog.grab_release()
        except tk.TclError:
            pass
        try:
            dialog.destroy()
        except tk.TclError:
            pass

    def _build_media_options(self, parent) -> None:
        label_text = f"Folder: {Path(self.cfg.media_folder).name}" if self.cfg.media_folder else "Using sample posters"
        tk.Label(parent, text=label_text, bg=SIDEBAR, fg=MUTED, font=(self.ui_font, 9), anchor="w").pack(fill="x", pady=(1, 5))
        row = tk.Frame(parent, bg=SIDEBAR)
        row.pack(fill="x", pady=(0, 6))
        RoundedButton(row, "Choose folder…", self._choose_media_folder, kind="ghost", height=32, font=(self.ui_font, 8, "bold")).pack(side="left", fill="x", expand=True)
        RoundedButton(row, "Samples", self._use_sample_posters, kind="ghost", width=82, height=32, font=(self.ui_font, 8, "bold")).pack(side="left", padx=(6, 0))
        scroll_row = tk.Frame(parent, bg=SIDEBAR)
        scroll_row.pack(fill="x", pady=(1, 0))
        tk.Label(scroll_row, text="Auto-scroll poster cards", bg=SIDEBAR, fg=MUTED, font=(self.ui_font, 9)).pack(side="left")
        self.media_scroll_switch = ToggleSwitch(scroll_row, self.cfg.media_scroll, self._on_media_scroll_toggled, bg=SIDEBAR)
        self.media_scroll_switch.pack(side="right")

    def _build_pan_options(self, parent) -> None:
        self._pan_labels: dict[str, tk.Label] = {}
        for key, label, value in (("pan_x", "Pan horizontally", self.cfg.pan_x), ("pan_y", "Pan vertically", self.cfg.pan_y)):
            row = tk.Frame(parent, bg=SIDEBAR)
            row.pack(fill="x", pady=2)
            tk.Label(row, text=label, bg=SIDEBAR, fg=MUTED, font=(self.ui_font, 9), width=14, anchor="w").pack(side="left")
            value_label = tk.Label(row, text=f"{int(round(value * 100))}%", bg=SIDEBAR, fg=TEXT, font=(self.ui_font, 9, "bold"), width=5, anchor="e")

            def on_change(raw, key=key, value_label=value_label):
                pct = float(raw)
                setattr(self.cfg, key, max(0.0, min(1.0, pct / 100.0)))
                value_label.configure(text=f"{int(round(pct))}%")
                self._schedule_save()

            Slider(row, 0, 100, value * 100, on_change, bg=SIDEBAR).pack(side="left", fill="x", expand=True, padx=(0, 8))
            value_label.pack(side="right")
            self._pan_labels[key] = value_label
        tk.Label(parent, text="Crops a live band at the phone's aspect. Pan to choose which part of the desktop shows.", bg=SIDEBAR, fg=FAINT, font=(self.ui_font, 8), anchor="w", justify="left", wraplength=336).pack(fill="x", pady=(4, 0))

    def _choose_media_folder(self) -> None:
        initial = self.cfg.media_folder if self.cfg.media_folder and Path(self.cfg.media_folder).is_dir() else str(Path.home())
        chosen = filedialog.askdirectory(parent=self.root, title="Choose a folder of posters or photos", initialdir=initial, mustexist=True)
        if chosen:
            self.cfg.media_folder = chosen.replace("\\", "/")
            self._save_now()
            self._rebuild_options()
            self._log(f"Poster folder: {Path(chosen).name}")
            self._last_preview_time = 0.0

    def _use_sample_posters(self) -> None:
        self.cfg.media_folder = ""
        self._save_now()
        self._rebuild_options()
        self._log("Media Wall: using sample posters")

    def _on_media_scroll_toggled(self, value: bool) -> None:
        self.cfg.media_scroll = bool(value)
        self._schedule_save()

    def _on_fps_changed(self, value: float) -> None:
        self.cfg.fps = max(4, min(24, int(round(value))))
        self._schedule_save()
        self._update_status()

    def _on_quality_changed(self, value: float) -> None:
        self.cfg.quality = max(45, min(95, int(round(value))))
        self._schedule_save()
        self._update_status()

    def _on_touch_toggled(self, value: bool) -> None:
        if not touch_supported():
            self.touch_switch.set(False)
            return
        self.cfg.touch_enabled = bool(value)
        self.hub.set_touch_enabled(self.cfg.touch_enabled)
        if not value:
            self.input.release()
        self.touch_state_label.configure(text="ON" if value else "OFF", fg=ACCENT if value else FAINT)
        self._log("Touch passthrough enabled" if value else "Touch passthrough disabled")
        self._save_now()

    # ------------------------------------------------------------------ ADB
    def _refresh_adb_async(self) -> None:
        if self._linking or self._closed:
            return
        threading.Thread(target=self._adb_worker, args=(False,), name="winbar-adb", daemon=True).start()

    def _periodic_adb(self) -> None:
        if self._closed:
            return
        self._refresh_adb_async()
        self._adb_job = self.root.after(3000, self._periodic_adb)

    def _adb_worker(self, link: bool) -> None:
        try:
            if link:
                ok, msg, devices = self.adb.link(self.cfg.port)
                self.events.put(("adb_link", (ok, msg, devices)))
            else:
                self.events.put(("adb", self.adb.list_devices()))
        except Exception as exc:  # noqa: BLE001
            if link:
                self.events.put(("adb_link", (False, f"USB helper error: {exc}", [])))
            else:
                self.events.put(("adb", []))

    def _link_usb_clicked(self) -> None:
        if self._linking:
            return
        self._linking = True
        self.link_btn.set_disabled(True)
        self.link_btn.set_text("Linking…")
        self._log("Linking over USB (adb reverse)…")
        threading.Thread(target=self._adb_worker, args=(True,), name="winbar-adb-link", daemon=True).start()

    def _apply_adb_devices(self, devices: list) -> None:
        self._adb_devices = devices
        dot = self.adb_dot.find_withtag("dot")
        if not self.adb.adb_path:
            self.adb_label.configure(text="adb not found — install Android platform-tools", fg="#FFB07A")
            self.adb_dot.itemconfigure(dot, fill=CORAL_HEX)
            return
        online = [d for d in devices if d.online]
        if online:
            names = ", ".join(dict.fromkeys(d.label for d in online))
            self.adb_label.configure(text=f"{names} detected", fg=TEXT)
            self.adb_dot.itemconfigure(dot, fill=GREEN_HEX)
        elif any(d.state == "unauthorized" for d in devices):
            self.adb_label.configure(text="Phone found — allow USB debugging on the phone", fg=AMBER_HEX)
            self.adb_dot.itemconfigure(dot, fill=AMBER_HEX)
        else:
            self.adb_label.configure(text="No USB device detected", fg=MUTED)
            self.adb_dot.itemconfigure(dot, fill="#56657F")

    # -------------------------------------------------------------- events
    def _poll_events(self) -> None:
        if self._closed:
            return
        self._poll_tray()
        if self._closed:
            return
        try:
            for _ in range(40):
                kind, payload = self.events.get_nowait()
                self._handle_event(kind, payload)
        except queue.Empty:
            pass
        self._poll_job = self.root.after(85, self._poll_events)

    def _handle_event(self, kind: str, payload) -> None:
        if kind == "clients":
            self._on_clients_changed(payload)
        elif kind == "adb":
            self._apply_adb_devices(payload)
        elif kind == "adb_link":
            ok, msg, devices = payload
            self._linking = False
            self.link_btn.set_disabled(False)
            self.link_btn.set_text("Link over USB")
            self._apply_adb_devices(devices)
            self._log(msg)
        elif kind == "touch":
            if self.cfg.touch_enabled:
                _, _, aspect = self._output_spec()
                ok = self.input.handle_touch(payload, self.cfg.scene, self.cfg.pan_x, self.cfg.pan_y, aspect)
                if not ok and self.input.last_error and self.input.last_error != self._error_logged:
                    self._error_logged = self.input.last_error
                    self._log(f"Touch input error: {self.input.last_error}")
        elif kind == "tap":
            self._handle_tap(payload)
        elif kind == "notice":
            hid, message, error = payload
            self._flash_notice(message, hid, error=error)
        elif kind == "log":
            self._log(str(payload))

    # ------------------------------------------------------- command center
    def _flash_notice(self, message: str, hotspot_id: str = "", error: bool = False) -> None:
        self._notice = str(message or "").strip()[:80]
        self._notice_id = str(hotspot_id or "")
        self._notice_error = bool(error)
        self._notice_until = time.monotonic() + (3.4 if error else 2.4)

    def _handle_tap(self, payload) -> None:
        if not isinstance(payload, dict):
            return
        hid = str(payload.get("id") or "")
        try:
            x = float(payload.get("x", 0.0))
            y = float(payload.get("y", 0.0))
        except (TypeError, ValueError):
            x = y = 0.0
        if hid.startswith("app:"):
            self._tap_app(hid, hid.split(":", 1)[1])
        elif hid in ("media:prev", "media:toggle", "media:next"):
            action = hid.split(":", 1)[1]
            ok = self.media.control(action)
            caption = {"prev": "Previous track", "toggle": "Play / pause", "next": "Next track"}[action]
            self._flash_notice(caption if ok else "Media keys unavailable", hid, error=not ok)
        elif hid == "vol:mute":
            if not self.audio.state()[2]:
                self._flash_notice("Audio output unavailable", hid, error=True)
                return
            muted = self.audio.toggle_mute()
            self._flash_notice("Muted" if muted else "Unmuted", hid)
        elif hid in ("vol:down", "vol:up"):
            if not self.audio.state()[2]:
                self._flash_notice("Audio output unavailable", hid, error=True)
                return
            level = self.audio.step(-0.05 if hid == "vol:down" else 0.05)
            self._flash_notice(f"Volume {round(level * 100)}%", hid)
        elif hid == "vol:slider":
            if not self.audio.state()[2]:
                self._flash_notice("Audio output unavailable", hid, error=True)
                return
            rect = next((item for item in self.hub.hotspots if item.get("id") == "vol:slider"), None)
            if not rect or float(rect.get("w", 0.0)) <= 0.0:
                return
            level = self.audio.set_level((x - float(rect["x"])) / float(rect["w"]))
            self._flash_notice(f"Volume {round(level * 100)}%", hid)
        elif hid.startswith("copilot:"):
            action = hid.split(":", 1)[1]

            def done(ok: bool, message: str, target_id: str = hid) -> None:
                self.events.put(("notice", (target_id, message, not ok)))

            ok, message = self.copilot.trigger(action, on_done=done)
            self._flash_notice(message, hid, error=not ok)
            if not ok:
                self._log(f"Copilot: {message}")

    def _tap_app(self, hid: str, raw_index: str) -> None:
        try:
            index = int(raw_index)
        except (TypeError, ValueError):
            return
        if not (0 <= index < len(self.cfg.apps)):
            return
        slot = self.cfg.apps[index]
        target = str(slot.get("target") or "").strip()
        label = str(slot.get("label") or f"Shortcut {index + 1}")
        if not target:
            self._flash_notice(f"{label}: no app set — edit in the PC app", hid, error=True)
            return
        self._flash_notice(f"Opening {label}", hid)

        def work() -> None:
            ok, message = launch_target(target)
            if ok:
                self.events.put(("log", f"Opened {label}  ·  {target[:60]}"))
            else:
                self.events.put(("notice", (hid, f"{label}: {message}", True)))
                self.events.put(("log", f"Could not open {label}: {message}"))

        threading.Thread(target=work, name="winbar-launch", daemon=True).start()

    def _on_clients_changed(self, clients: list) -> None:
        self.clients = list(clients)
        current = {int(c["id"]): str(c["name"]) for c in self.clients}
        for cid, name in current.items():
            if cid not in self._client_names:
                client = next(c for c in self.clients if int(c["id"]) == cid)
                self._log(f"{name} connected over {client['link']}  ·  {client['width']} × {client['height']}")
        for cid, name in self._client_names.items():
            if cid not in current:
                self._log(f"{name} disconnected")
        self._client_names = current
        self._update_status()
        self._last_preview_time = 0.0

    def _output_spec(self) -> tuple[int, int, float]:
        aspect = DEFAULT_ASPECT
        if self.clients:
            c = self.clients[0]
            try:
                aspect = float(c["width"]) / float(max(1, c["height"]))
            except (TypeError, ValueError, ZeroDivisionError):
                aspect = DEFAULT_ASPECT
        aspect = max(0.8, min(4.0, aspect))
        out_w = int(self.cfg.output_width)
        out_h = int(round(out_w / aspect))
        out_h = max(2, out_h - (out_h % 2))
        return out_w, out_h, aspect

    def _update_status(self) -> None:
        out_w, out_h, aspect = self._output_spec()
        count = len(self.clients)
        if count:
            label = "1 DISPLAY CONNECTED" if count == 1 else f"{count} DISPLAYS CONNECTED"
            self.status_pill.set(f"●  {label}", "#7DF3DF", "#102A27")
            c = self.clients[0]
            self.preview_subtitle.configure(text=f"{c['name']}  ·  {c['link']}  ·  showing {self._scene_title(self.cfg.scene)}")
            frames = int(c.get("frames_sent", 0))
            self.session_stats.configure(text=f"{c['name']}  ·  {c['link']}  ·  {frames:,} frames sent", fg=ACCENT)
        else:
            self.status_pill.set("●  WAITING FOR PHONE", "#FFC46E", "#2B2415")
            self.preview_subtitle.configure(text="This is exactly what your phone will show, edge to edge.")
            self.session_stats.configure(text="No display connected yet", fg=FAINT)
        self.meta_label.configure(text=f"Output {out_w} × {out_h}  ·  {self.cfg.fps} fps  ·  JPEG {self.cfg.quality}")
        self.output_label.configure(text=f"Output {out_w} × {out_h}  ·  {'live phone aspect' if count else 'phone landscape 19.5:9'}")
        self.touch_state_label.configure(text="ON" if self.cfg.touch_enabled else "OFF", fg=ACCENT if self.cfg.touch_enabled else FAINT)

    # -------------------------------------------------------------- rendering
    def _tick_render(self) -> None:
        if self._closed:
            return
        started = time.perf_counter()
        out_w, out_h, aspect = self._output_spec()
        stats = self.monitor.sample()
        self.cpu_history.append(stats.cpu_percent)
        volume, muted, audio_available = self.audio.state()
        notice_active = bool(self._notice) and time.monotonic() < self._notice_until
        ctx = RenderContext(
            width=out_w,
            height=out_h,
            now=datetime.now(),
            hostname=self.hostname,
            ips=self.lan_ips,
            port=self.cfg.port,
            pin=self.cfg.pin,
            version=VERSION,
            stats=stats,
            cpu_history=list(self.cpu_history),
            clients=[dict(c) for c in self.clients],
            config=self.cfg,
            grab=self.grabber.grab_primary,
            grab_error=lambda: self.grabber.last_error,
            frames_published=self.hub.frames_published,
            weather=self.weather.current(),
            media=self.media.snapshot(),
            volume=volume,
            muted=muted,
            audio_available=audio_available,
            notice=self._notice if notice_active else "",
            notice_id=self._notice_id if notice_active else "",
            notice_error=self._notice_error if notice_active else False,
        )
        scene = self.scenes.get(self.cfg.scene) or self.scenes["command"]
        try:
            frame = scene.render(ctx)
            if frame.size != (out_w, out_h):
                frame = frame.resize((out_w, out_h), Image.Resampling.BILINEAR)
        except Exception as exc:  # noqa: BLE001 - keep the app alive even if a scene fails
            ctx.hotspots.clear()
            message = f"{exc.__class__.__name__}: {exc}"
            if message != self._error_logged:
                self._error_logged = message
                self._log(f"Scene error: {message}")
            frame = error_frame(out_w, out_h, f"{scene.title} hit a snag", message, "Pick another scene or restart WinBAR if this keeps happening.")
        self.hub.set_hotspots(ctx.hotspots)
        self._last_frame = frame
        self._frame_count += 1

        if self.hub.client_count > 0:
            buffer = io.BytesIO()
            frame.save(buffer, format="JPEG", quality=self.cfg.quality, optimize=False)
            self.hub.publish_frame(buffer.getvalue())

        now = time.monotonic()
        preview_interval = 1.0 / 10.0 if self.hub.client_count > 0 else 0.0
        if now - self._last_preview_time >= preview_interval:
            self._last_preview_time = now
            self._update_preview(frame)

        # Refresh counters once a second-ish.
        if self._frame_count % max(1, self.cfg.fps) == 0:
            self._update_live_counters()

        elapsed = time.perf_counter() - started
        if self.hub.client_count > 0:
            target = 1.0 / max(4, self.cfg.fps)
            delay_ms = int(max(0.008, target - elapsed) * 1000)
        else:
            delay_ms = int(max(0.05, 0.24 - elapsed) * 1000)
        self._tick_job = self.root.after(delay_ms, self._tick_render)

    def _update_live_counters(self) -> None:
        out_w, out_h, _aspect = self._output_spec()
        count = len(self.clients)
        if count:
            c = self.clients[0]
            frames = int(c.get("frames_sent", 0))
            self.session_stats.configure(text=f"{c['name']}  ·  {c['link']}  ·  {frames:,} frames sent", fg=ACCENT)
        self.meta_label.configure(text=f"Output {out_w} × {out_h}  ·  {self.cfg.fps} fps  ·  JPEG {self.cfg.quality}")

    def _update_preview(self, frame: Image.Image, force: bool = False) -> None:
        if not hasattr(self, "preview"):
            return
        cw, ch = self.preview.winfo_width(), self.preview.winfo_height()
        if cw < 30 or ch < 30:
            return
        avail_w, avail_h = cw - 30, ch - 30
        scale = min(avail_w / frame.width, avail_h / frame.height)
        tw, th = max(1, int(frame.width * scale)), max(1, int(frame.height * scale))
        try:
            preview = frame.resize((tw, th), Image.Resampling.BILINEAR)
            photo = ImageTk.PhotoImage(preview)
        except Exception:  # noqa: BLE001
            return
        self._preview_photo = photo
        self.preview.delete("all")
        x = (cw - tw) // 2
        y = (ch - th) // 2
        self.preview.create_rectangle(x + 5, y + 8, x + tw + 5, y + th + 8, fill="#02040A", outline="")
        self.preview.create_image(x, y, anchor="nw", image=photo)
        self.preview.create_rectangle(x, y, x + tw - 1, y + th - 1, outline="#24334F", width=1)

    def _on_preview_resize(self, _event) -> None:
        if self._last_frame is not None:
            self._update_preview(self._last_frame, force=True)

    # ------------------------------------------------------------------ close
    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._save_now()
        tray = self._tray
        self._tray = None
        if tray is not None:
            try:
                tray.stop()
            except Exception:  # noqa: BLE001
                pass
        for attr in ("_tick_job", "_poll_job", "_adb_job"):
            job = getattr(self, attr, None)
            if job is not None:
                try:
                    self.root.after_cancel(job)
                except tk.TclError:
                    pass
        try:
            self._close_apps_editor()
        except Exception:  # noqa: BLE001
            pass
        self.input.release()
        for service in (self.weather, self.media, self.audio, self.gpu_monitor):
            try:
                service.stop()
            except Exception:  # noqa: BLE001
                pass
        try:
            self.server.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def _ensure_console_streams() -> None:
    """A windowed .exe has no console; send stdout/stderr to a log file instead."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    stream = None
    try:
        log_dir = Path(os.environ.get("USERPROFILE") or str(Path.home())) / ".winbar"
        log_dir.mkdir(parents=True, exist_ok=True)
        stream = open(log_dir / "host.log", "a", buffering=1, encoding="utf-8", errors="replace")
    except OSError:
        try:
            stream = open(os.devnull, "w", encoding="utf-8")
        except OSError:
            return
    if sys.stdout is None:
        sys.stdout = stream
    if sys.stderr is None:
        sys.stderr = stream


def main() -> int:
    _ensure_console_streams()
    enable_dpi_awareness()
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        print(f"WinBAR needs a graphical desktop: {exc}", file=sys.stderr)
        return 1
    try:
        WinBARApp(root)
    except RuntimeError as exc:
        root.withdraw()
        messagebox.showerror("WinBAR could not start", str(exc))
        try:
            root.destroy()
        except tk.TclError:
            pass
        return 1
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
