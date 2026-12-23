"""Persistent host settings stored in ~/.winbar/config.json."""

from __future__ import annotations

import json
import random
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

DEFAULT_PORT = 8765
DISCOVERY_PORT = 8766
DEFAULT_FPS = 12
DEFAULT_QUALITY = 78
DEFAULT_OUTPUT_WIDTH = 1600
DEFAULT_ASPECT = 2340 / 1080  # typical 19.5:9 Android phone in landscape

SCENE_IDS = ("command", "media", "desktop_strip", "desktop_mirror")

APP_SLOTS = 6

DEFAULT_APPS: tuple[dict[str, str], ...] = (
    {"label": "Explorer", "target": "explorer.exe"},
    {"label": "Chrome", "target": "chrome.exe"},
    {"label": "YouTube", "target": "https://www.youtube.com"},
    {"label": "Notepad", "target": "notepad.exe"},
    {"label": "Calculator", "target": "calc.exe"},
    {"label": "Terminal", "target": "wt.exe"},
)


def default_apps() -> list[dict[str, str]]:
    """A fresh copy of the six default quick-launch slots."""
    return [dict(item) for item in DEFAULT_APPS]


def _clean_label(value: object, fallback: str = "") -> str:
    text = " ".join(str(value or "").split())
    return text[:20] or fallback


def _clean_target(value: object) -> str:
    return str(value or "").strip()[:300]


def sanitize_apps(raw: object) -> list[dict[str, str]]:
    """Normalise the six app slots, filling gaps with the defaults."""
    defaults = default_apps()
    result: list[dict[str, str]] = []
    source = raw if isinstance(raw, list) else []
    for index in range(APP_SLOTS):
        fallback = defaults[index]
        item = source[index] if index < len(source) and isinstance(source[index], dict) else None
        if item is None:
            result.append(fallback)
            continue
        target = _clean_target(item.get("target"))
        label = _clean_label(item.get("label"), fallback["label"] if target else f"Shortcut {index + 1}")
        result.append({"label": label, "target": target})
    return result


@dataclass
class Config:
    scene: str = "command"
    fps: int = DEFAULT_FPS
    quality: int = DEFAULT_QUALITY
    output_width: int = DEFAULT_OUTPUT_WIDTH
    port: int = DEFAULT_PORT
    pin: str = ""
    touch_enabled: bool = False
    media_folder: str = ""
    media_scroll: bool = True
    pan_x: float = 0.5
    pan_y: float = 0.5
    apps: list[dict[str, str]] = field(default_factory=default_apps)
    weather_place: str = ""


_lock = threading.Lock()


def config_path() -> Path:
    return Path.home() / ".winbar" / "config.json"


def generate_pin() -> str:
    return f"{random.SystemRandom().randint(0, 9999):04d}"


def sanitize(cfg: Config) -> Config:
    """Keep configuration values inside safe, sensible ranges."""
    if cfg.scene not in SCENE_IDS:
        cfg.scene = "command"
    cfg.fps = max(4, min(24, int(cfg.fps)))
    cfg.quality = max(45, min(95, int(cfg.quality)))
    cfg.output_width = max(960, min(2340, int(cfg.output_width)))
    cfg.port = max(1024, min(65535, int(cfg.port)))
    if not (isinstance(cfg.pin, str) and len(cfg.pin) == 4 and cfg.pin.isdigit()):
        cfg.pin = generate_pin()
    cfg.touch_enabled = bool(cfg.touch_enabled)
    cfg.media_folder = str(cfg.media_folder or "")
    cfg.media_scroll = bool(cfg.media_scroll)
    cfg.pan_x = max(0.0, min(1.0, float(cfg.pan_x)))
    cfg.pan_y = max(0.0, min(1.0, float(cfg.pan_y)))
    cfg.apps = sanitize_apps(getattr(cfg, "apps", None))
    cfg.weather_place = " ".join(str(getattr(cfg, "weather_place", "") or "").split())[:80]
    return cfg


def load_config(path: Path | None = None) -> Config:
    path = path or config_path()
    cfg = Config()
    try:
        with _lock:
            raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            known = {f.name for f in fields(Config)}
            for key, value in raw.items():
                if key in known:
                    setattr(cfg, key, value)
    except (OSError, ValueError, TypeError):
        pass
    is_new = not cfg.pin
    cfg = sanitize(cfg)
    if is_new:
        save_config(cfg, path)
    return cfg


def save_config(cfg: Config, path: Path | None = None) -> None:
    path = path or config_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(asdict(sanitize(cfg)), indent=2)
        tmp = path.with_suffix(".json.tmp")
        with _lock:
            tmp.write_text(payload, encoding="utf-8")
            tmp.replace(path)
    except OSError:
        # A read-only home directory should never prevent streaming.
        pass
