"""USB helper: drives `adb reverse` so the phone can reach the host on 127.0.0.1."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"
APP_ACTIVITY = "com.winbar.app/.MainActivity"


@dataclass(frozen=True)
class AdbDevice:
    serial: str
    state: str
    model: str = ""

    @property
    def online(self) -> bool:
        return self.state == "device"

    @property
    def label(self) -> str:
        if self.model:
            return self.model
        return self.serial


def find_adb() -> str | None:
    """Locate adb from PATH, ANDROID_HOME/ANDROID_SDK_ROOT or common install dirs."""
    found = shutil.which("adb")
    if found:
        return found
    env_roots = [os.environ.get("ANDROID_HOME"), os.environ.get("ANDROID_SDK_ROOT")]
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    candidates: list[Path] = []
    for root in env_roots:
        if root:
            candidates.append(Path(root) / "platform-tools" / ("adb.exe" if IS_WINDOWS else "adb"))
    if IS_WINDOWS and local_app_data:
        candidates.append(Path(local_app_data) / "Android" / "Sdk" / "platform-tools" / "adb.exe")
    candidates.extend(
        [
            Path("C:/Android/Sdk/platform-tools/adb.exe"),
            Path("G:/Android/Sdk/platform-tools/adb.exe"),
            Path.home() / "Library/Android/sdk/platform-tools/adb",
            Path("/usr/bin/adb"),
            Path("/usr/local/bin/adb"),
        ]
    )
    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


class AdbManager:
    def __init__(self) -> None:
        self.adb_path = find_adb()

    def _run(self, args: list[str], timeout: float = 8.0) -> subprocess.CompletedProcess:
        assert self.adb_path is not None
        kwargs: dict = {}
        if IS_WINDOWS:
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.run(
            [self.adb_path, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **kwargs,
        )

    def list_devices(self) -> list[AdbDevice]:
        """Return attached devices. Never raises; errors give an empty list."""
        if not self.adb_path:
            return []
        try:
            result = self._run(["devices", "-l"])
        except (OSError, subprocess.SubprocessError):
            return []
        if result.returncode != 0:
            return []
        devices: list[AdbDevice] = []
        for raw_line in result.stdout.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("List of devices") or line.startswith("*"):
                continue
            parts = line.split()
            if len(parts) < 2:
                continue
            serial, state = parts[0], parts[1]
            model = ""
            for token in parts[2:]:
                if token.startswith("model:"):
                    model = token.split(":", 1)[1].replace("_", " ")
            devices.append(AdbDevice(serial=serial, state=state, model=model))
        return devices

    def link(self, port: int) -> tuple[bool, str, list[AdbDevice]]:
        """Reverse-forward the server port on every online device and open the app."""
        if not self.adb_path:
            return (
                False,
                "adb was not found. Install Android platform-tools or Android Studio, then reopen WinBAR.",
                [],
            )
        devices = self.list_devices()
        online = [d for d in devices if d.online]
        if not online:
            if any(d.state == "unauthorized" for d in devices):
                return (
                    False,
                    "Phone found but not authorized. Unlock the phone and tap Allow on the USB debugging prompt.",
                    devices,
                )
            if any(d.state == "offline" for d in devices):
                return False, "Phone is offline. Reconnect the USB cable and try again.", devices
            return (
                False,
                "No USB device found. Connect an Android phone, enable USB debugging and accept the RSA prompt.",
                devices,
            )
        success_labels: list[str] = []
        errors: list[str] = []
        for device in online:
            try:
                reverse = self._run(["-s", device.serial, "reverse", f"tcp:{port}", f"tcp:{port}"])
            except (OSError, subprocess.SubprocessError) as exc:
                errors.append(f"{device.label}: {exc}")
                continue
            if reverse.returncode != 0:
                detail = (reverse.stderr or reverse.stdout).strip().splitlines()
                errors.append(f"{device.label}: {detail[-1] if detail else 'adb reverse failed'}")
                continue
            # Bring the phone app to the foreground; harmless if it is not installed yet.
            try:
                self._run(["-s", device.serial, "shell", "am", "start", "-n", APP_ACTIVITY], timeout=6.0)
            except (OSError, subprocess.SubprocessError):
                pass
            success_labels.append(device.label)
        if success_labels:
            return (
                True,
                f"USB link active on {'port'} for {', '.join(success_labels)}. Open WinBAR on the phone and tap USB.",
                devices,
            )
        return False, "; ".join(errors) or "Could not create the USB link.", devices
