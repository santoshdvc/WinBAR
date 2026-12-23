"""Lightweight system telemetry without third-party dependencies.

Uses Win32 APIs via ctypes on Windows and /proc + os.loadavg elsewhere.
Every reading is best-effort: a missing sensor simply reports None or zero.
"""

from __future__ import annotations

import ctypes
import os
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

from .gpu_monitor import GpuMonitor, GpuReading

IS_WINDOWS = sys.platform == "win32"


@dataclass
class SystemStats:
    cpu_percent: float = 0.0
    mem_percent: float = 0.0
    mem_used_gb: float = 0.0
    mem_total_gb: float = 0.0
    battery_percent: float | None = None
    battery_plugged: bool | None = None
    uptime_seconds: float = 0.0
    gpus: list[GpuReading] = field(default_factory=list)


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_uint8),
        ("BatteryFlag", ctypes.c_uint8),
        ("BatteryLifePercent", ctypes.c_uint8),
        ("SystemStatusFlag", ctypes.c_uint8),
        ("BatteryLifeTime", ctypes.c_uint32),
        ("BatteryFullLifeTime", ctypes.c_uint32),
    ]


def _filetime_to_int(ft: _FILETIME) -> int:
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


class SystemMonitor:
    """Collects CPU, memory, battery and uptime, with delta-based CPU usage."""

    def __init__(self, gpu: GpuMonitor | None = None) -> None:
        self._gpu = gpu
        self._last_cpu_times: tuple[int, int, int] | None = None
        self._last_cpu_percent: float = 0.0
        self._last_battery: tuple[float | None, bool | None] = (None, None)
        self._last_sample_time = 0.0
        self._cached: SystemStats | None = None
        if IS_WINDOWS:
            self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            self._kernel32.GetSystemTimes.argtypes = [
                ctypes.POINTER(_FILETIME),
                ctypes.POINTER(_FILETIME),
                ctypes.POINTER(_FILETIME),
            ]
            self._kernel32.GetSystemTimes.restype = ctypes.c_int
            self._kernel32.GetTickCount64.restype = ctypes.c_uint64
        # Prime the CPU delta and battery reading so the first frame looks alive.
        self.sample(force=True)

    # ------------------------------------------------------------------ CPU
    def _read_cpu_times(self) -> tuple[int, int, int] | None:
        if IS_WINDOWS:
            idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
            if not self._kernel32.GetSystemTimes(
                ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
            ):
                return None
            return _filetime_to_int(idle), _filetime_to_int(kernel), _filetime_to_int(user)
        try:
            parts = Path("/proc/stat").read_text(encoding="ascii").splitlines()[0].split()
            values = [int(v) for v in parts[1:9]]
            idle = values[3] + (values[4] if len(values) > 4 else 0)
            total = sum(values)
            return idle, total, 0
        except (OSError, ValueError, IndexError):
            return None

    def _cpu_percent(self) -> float:
        times = self._read_cpu_times()
        if times is None:
            try:
                load = os.getloadavg()[0]
                return min(100.0, 100.0 * load / max(1, os.cpu_count() or 1))
            except (AttributeError, OSError):
                return 0.0
        idle, kernel, user = times
        if self._last_cpu_times is not None:
            if IS_WINDOWS:
                idle_d = idle - self._last_cpu_times[0]
                kernel_d = kernel - self._last_cpu_times[1]
                user_d = user - self._last_cpu_times[2]
                total = kernel_d + user_d  # kernel time already includes idle
                if total > 0:
                    self._last_cpu_percent = max(
                        0.0, min(100.0, 100.0 * (1.0 - idle_d / total))
                    )
            else:
                total_d = kernel - self._last_cpu_times[1]
                idle_d = idle - self._last_cpu_times[0]
                if total_d > 0:
                    self._last_cpu_percent = max(
                        0.0, min(100.0, 100.0 * (1.0 - idle_d / total_d))
                    )
        self._last_cpu_times = times
        return self._last_cpu_percent

    # --------------------------------------------------------------- memory
    @staticmethod
    def _memory() -> tuple[float, float, float]:
        if IS_WINDOWS:
            try:
                mem = _MEMORYSTATUSEX()
                mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
                if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                    total_gb = mem.ullTotalPhys / (1024**3)
                    used_gb = (mem.ullTotalPhys - mem.ullAvailPhys) / (1024**3)
                    return float(mem.dwMemoryLoad), used_gb, total_gb
            except OSError:
                pass
        try:
            info: dict[str, int] = {}
            for line in Path("/proc/meminfo").read_text(encoding="ascii").splitlines():
                key, _, rest = line.partition(":")
                info[key] = int(rest.strip().split()[0]) * 1024
            total = info["MemTotal"]
            avail = info.get("MemAvailable", info.get("MemFree", 0))
            used = total - avail
            return 100.0 * used / total, used / (1024**3), total / (1024**3)
        except (OSError, ValueError, KeyError):
            return 0.0, 0.0, 0.0

    # -------------------------------------------------------------- battery
    def _battery(self) -> tuple[float | None, bool | None]:
        if IS_WINDOWS:
            try:
                status = _SYSTEM_POWER_STATUS()
                if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
                    percent = (
                        float(status.BatteryLifePercent)
                        if status.BatteryLifePercent != 255
                        else None
                    )
                    plugged = status.ACLineStatus == 1 if status.ACLineStatus != 255 else None
                    if percent is not None and percent <= 100:
                        return percent, plugged
                    return None, plugged
            except OSError:
                pass
            return None, None
        for base in sorted(Path("/sys/class/power_supply").glob("BAT*")) if Path(
            "/sys/class/power_supply"
        ).exists() else []:
            try:
                percent = float((base / "capacity").read_text().strip())
                state = (base / "status").read_text().strip().lower()
                return percent, state in ("charging", "full")
            except (OSError, ValueError):
                continue
        return None, None

    # --------------------------------------------------------------- uptime
    @staticmethod
    def _uptime() -> float:
        if IS_WINDOWS:
            try:
                return float(ctypes.windll.kernel32.GetTickCount64()) / 1000.0
            except (OSError, AttributeError):
                return 0.0
        try:
            return float(Path("/proc/uptime").read_text(encoding="ascii").split()[0])
        except (OSError, ValueError, IndexError):
            return time.monotonic()

    def sample(self, force: bool = False, min_interval: float = 0.2) -> SystemStats:
        now = time.monotonic()
        if not force and self._cached is not None and now - self._last_sample_time < min_interval:
            return self._cached
        cpu = self._cpu_percent()
        mem_percent, used_gb, total_gb = self._memory()
        battery, plugged = self._battery()
        if battery is None and self._last_battery[0] is not None:
            battery, plugged = self._last_battery
        elif battery is not None:
            self._last_battery = (battery, plugged)
        self._last_sample_time = now
        self._cached = SystemStats(
            cpu_percent=cpu,
            mem_percent=mem_percent,
            mem_used_gb=used_gb,
            mem_total_gb=total_gb,
            battery_percent=battery,
            battery_plugged=plugged,
            uptime_seconds=self._uptime(),
            gpus=self._gpu.snapshot() if self._gpu is not None else [],
        )
        return self._cached
