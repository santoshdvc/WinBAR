"""Open apps, files and URLs from Command Center buttons.

Targets are plain ShellExecute strings: ``explorer.exe``, ``chrome.exe``,
``https://www.youtube.com``, ``ms-settings:`` or even a quoted path with
arguments. ``ShellExecuteW`` handles executables, documents, folders, URLs and
registered protocol handlers, which is exactly what quick-launch buttons need.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import sys
import urllib.parse
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"

SW_SHOWNORMAL = 1


def split_command(target: str) -> tuple[str, str]:
    """Split ``target`` into ``(file, arguments)`` without breaking quoted paths."""
    text = str(target or "").strip()
    if not text:
        return "", ""
    # A bare existing path (even with spaces) is passed through untouched.
    try:
        if Path(text).exists():
            return text, ""
    except (OSError, ValueError):
        pass
    if len(text) >= 2 and text[0] == text[-1] == '"':
        inner = text[1:-1].strip()
        if inner:
            return inner, ""
    try:
        parts = shlex.split(text, posix=False)
    except ValueError:
        return text, ""
    if not parts:
        return text, ""
    first = parts[0]
    if len(first) >= 2 and first[0] == first[-1] == '"':
        first = first[1:-1]
    return first, " ".join(parts[1:]).strip()


def compact_target(target: str) -> str:
    """A short human-friendly subtitle for an app button (domain or file name)."""
    text = str(target or "").strip()
    if not text:
        return "Not configured"
    lowered = text.lower()
    if lowered.startswith(("http://", "https://")):
        try:
            parsed = urllib.parse.urlparse(text)
            host = parsed.netloc or parsed.path
            host = host[4:] if host.startswith("www.") else host
            path = parsed.path.rstrip("/")
            if path and path != "":
                label = host + path
            else:
                label = host
            return label[:42]
        except ValueError:
            return text[:42]
    # Protocol handlers such as ms-settings: or shell:appsFolder
    if ":" in text and "\\" not in text and "/" not in text and " " not in text:
        return text[:42].rstrip(":")
    first, _rest = split_command(text)
    name = os.path.basename(first.rstrip("\\/")) or first
    if name.lower().endswith(".exe"):
        name = name[:-4]
    return name[:42] or text[:42]


def launch_target(target: str) -> tuple[bool, str]:
    """Launch an app, file or URL. Returns ``(ok, message)``; never raises."""
    cleaned = str(target or "").strip()
    if not cleaned:
        return False, "No app set for this button"
    file_part, params = split_command(cleaned)
    if not file_part:
        return False, "No app set for this button"
    if IS_WINDOWS:
        try:
            import ctypes

            shell32 = ctypes.windll.shell32
            shell32.ShellExecuteW.restype = ctypes.c_void_p
            result = shell32.ShellExecuteW(
                None,
                "open",
                file_part,
                params or None,
                None,
                SW_SHOWNORMAL,
            )
            code = int(result or 0)
            if code > 32:
                return True, f"Opening {compact_target(cleaned)}"
            if code == 2:
                return False, "File or app not found"
            if code == 5:
                return False, "Access denied"
            if code == 31:
                return False, "No app can open this target"
            return False, "Could not open target"
        except Exception as exc:  # noqa: BLE001 - launcher must never crash the host
            return False, f"Launch error: {exc.__class__.__name__}"
    try:
        command = cleaned if not params else f"{shlex.quote(file_part)} {params}"
        subprocess.Popen(command, shell=True)
        return True, f"Opening {compact_target(cleaned)}"
    except (OSError, ValueError):
        return False, "Could not open target"
