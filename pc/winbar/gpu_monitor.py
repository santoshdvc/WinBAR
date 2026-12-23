"""GPU utilisation for up to two hardware adapters (iGPU + dGPU).

Windows exposes per-engine utilisation through the PDH counter
``\\GPU Engine(*)\\Utilization Percentage``. Instances are named after the
DXGI adapter LUID, so we enumerate adapters with DXGI to map LUIDs to friendly
names and fall back to ``nvidia-smi`` for extra NVIDIA details (temperature and
memory). Everything is best-effort: on other platforms or when counters are
unavailable the snapshot is simply an empty list.
"""

from __future__ import annotations

import ctypes
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from dataclasses import dataclass

IS_WINDOWS = sys.platform == "win32"


@dataclass
class GpuReading:
    name: str = ""
    short_name: str = ""
    util_percent: float | None = None
    mem_used_mb: float | None = None
    mem_total_mb: float | None = None
    temp_c: float | None = None


def short_gpu_name(name: str) -> str:
    """Turn a DXGI description into a compact display name."""
    text = str(name or "")
    for token in ("(R)", "(TM)", "(tm)", "(r)"):
        text = text.replace(token, " ")
    text = re.sub(r"\b(GeForce|Graphics|Laptop GPU|Mobile|Series)\b", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"\s+", " ", text).strip(" -")
    parts = text.split()
    return " ".join(parts)[:26] if parts else "GPU"


def parse_nvidia_smi(output: str) -> tuple[float | None, float | None, float | None, float | None]:
    """Parse ``utilization.gpu,memory.used,memory.total,temperature.gpu`` CSV."""
    fields = [part.strip() for part in str(output or "").strip().splitlines()[0].split(",")] if str(output or "").strip() else []
    if len(fields) < 4:
        return None, None, None, None

    def number(value: str) -> float | None:
        try:
            return float(value)
        except ValueError:
            return None

    return number(fields[0]), number(fields[1]), number(fields[2]), number(fields[3])


def nvidia_smi_path() -> str | None:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    candidate = r"C:\Windows\System32\nvidia-smi.exe"
    return candidate if shutil.which(candidate) or _exists(candidate) else None


def _exists(path: str) -> bool:
    try:
        with open(path, "rb"):
            return True
    except OSError:
        return False


# --------------------------------------------------------------------------- Win32 plumbing
if IS_WINDOWS:
    from ctypes import wintypes

    class _LUID(ctypes.Structure):
        _fields_ = [("LowPart", ctypes.c_uint32), ("HighPart", ctypes.c_int32)]

    class _DXGI_ADAPTER_DESC1(ctypes.Structure):
        _fields_ = [
            ("Description", ctypes.c_wchar * 128),
            ("VendorId", ctypes.c_uint32),
            ("DeviceId", ctypes.c_uint32),
            ("SubSysId", ctypes.c_uint32),
            ("Revision", ctypes.c_uint32),
            ("DedicatedVideoMemory", ctypes.c_size_t),
            ("DedicatedSystemMemory", ctypes.c_size_t),
            ("SharedSystemMemory", ctypes.c_size_t),
            ("AdapterLuid", _LUID),
            ("Flags", ctypes.c_uint32),
        ]

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class _PDH_FMT_COUNTERVALUE(ctypes.Structure):
        _fields_ = [("CStatus", ctypes.c_uint32), ("doubleValue", ctypes.c_double)]

    class _PDH_FMT_COUNTERVALUE_ITEM_W(ctypes.Structure):
        _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", _PDH_FMT_COUNTERVALUE)]

    _PDH_FMT_DOUBLE = 0x00000200
    _PDH_MORE_DATA = -2147481646  # 0x800007D2 as signed HRESULT
    _PDH_CSTATUS_VALID_DATA = 0x00000000
    _PDH_CSTATUS_NEW_DATA = 0x00000001
    _LUID_PATTERN = re.compile(r"luid_(0x[0-9a-fA-F]+)_(0x[0-9a-fA-F]+)_phys_")

    def _guid(text: str) -> "_GUID":
        value = uuid.UUID(text)
        result = _GUID()
        result.Data1, result.Data2, result.Data3 = value.fields[0], value.fields[1], value.fields[2]
        for index, byte in enumerate(value.bytes[8:]):
            result.Data4[index] = byte
        return result

    def enumerate_adapters() -> list[dict]:
        """Return hardware DXGI adapters in enumeration order (GPU 1, GPU 2, ...)."""
        adapters: list[dict] = []
        try:
            dxgi = ctypes.WinDLL("dxgi")
            iid = _guid("770aae78-f26f-4dba-a829-253c83d1b387")
            factory = ctypes.c_void_p()
            hr = dxgi.CreateDXGIFactory1(ctypes.byref(iid), ctypes.byref(factory))
            if hr != 0 or not factory.value:
                return adapters
            try:
                vtable = ctypes.cast(factory, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                enum_adapters = ctypes.WINFUNCTYPE(
                    ctypes.c_long, ctypes.c_void_p, ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)
                )(vtable[12])
                release_factory = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])
                index = 0
                while index < 8:
                    adapter = ctypes.c_void_p()
                    if enum_adapters(factory, index, ctypes.byref(adapter)) != 0 or not adapter.value:
                        break
                    try:
                        avtable = ctypes.cast(adapter, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
                        get_desc = ctypes.WINFUNCTYPE(
                            ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(_DXGI_ADAPTER_DESC1)
                        )(avtable[10])
                        release_adapter = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(avtable[2])
                        desc = _DXGI_ADAPTER_DESC1()
                        if get_desc(adapter, ctypes.byref(desc)) == 0:
                            # Flag 2 marks software adapters such as the Basic Render Driver.
                            if not (int(desc.Flags) & 2):
                                name = (desc.Description or "").strip()
                                adapters.append(
                                    {
                                        "name": name,
                                        "short_name": short_gpu_name(name),
                                        "hi": int(desc.AdapterLuid.HighPart) & 0xFFFFFFFF,
                                        "lo": int(desc.AdapterLuid.LowPart) & 0xFFFFFFFF,
                                        "vram_mb": round(desc.DedicatedVideoMemory / (1024 * 1024), 1),
                                    }
                                )
                        release_adapter(adapter)
                    finally:
                        pass
                    index += 1
                release_factory(factory)
            finally:
                pass
        except Exception:  # noqa: BLE001 - telemetry must never crash the host
            pass
        return adapters


class GpuMonitor:
    """Background poller exposing the latest GPU readings without blocking rendering."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._readings: list[GpuReading] = []
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.available = IS_WINDOWS

    def start(self) -> None:
        if not IS_WINDOWS or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="winbar-gpu", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=1.2)
        self._thread = None

    def snapshot(self) -> list[GpuReading]:
        with self._lock:
            return [GpuReading(**reading.__dict__) for reading in self._readings]

    def _publish(self, readings: list[GpuReading]) -> None:
        with self._lock:
            self._readings = readings

    # ------------------------------------------------------------------ worker
    def _run(self) -> None:
        try:
            self._run_windows()
        except Exception:  # noqa: BLE001
            pass

    def _query_nvidia_smi(self, exe: str) -> tuple[float | None, float | None, float | None, float | None]:
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            result = subprocess.run(
                [
                    exe,
                    "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=3,
                creationflags=flags,
            )
            if result.returncode == 0:
                return parse_nvidia_smi(result.stdout)
        except (OSError, subprocess.SubprocessError):
            pass
        return None, None, None, None

    def _run_windows(self) -> None:
        adapters = enumerate_adapters()[:2]
        self._publish(
            [GpuReading(name=a["name"], short_name=a["short_name"], util_percent=None) for a in adapters]
        )
        if not adapters:
            return

        pdh = ctypes.WinDLL("pdh")
        pdh.PdhOpenQueryW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
        pdh.PdhOpenQueryW.restype = ctypes.c_long
        pdh.PdhAddEnglishCounterW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_wchar_p,
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_void_p),
        ]
        pdh.PdhAddEnglishCounterW.restype = ctypes.c_long
        pdh.PdhCollectQueryData.argtypes = [ctypes.c_void_p]
        pdh.PdhCollectQueryData.restype = ctypes.c_long
        pdh.PdhGetFormattedCounterArrayW.argtypes = [
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_void_p,
        ]
        pdh.PdhGetFormattedCounterArrayW.restype = ctypes.c_long
        pdh.PdhCloseQuery.argtypes = [ctypes.c_void_p]
        pdh.PdhCloseQuery.restype = ctypes.c_long

        query = ctypes.c_void_p()
        counter = ctypes.c_void_p()
        counter_ok = False
        try:
            if pdh.PdhOpenQueryW(None, None, ctypes.byref(query)) == 0:
                rc = pdh.PdhAddEnglishCounterW(
                    query, r"\GPU Engine(*)\Utilization Percentage", None, ctypes.byref(counter)
                )
                counter_ok = rc == 0
        except Exception:  # noqa: BLE001
            counter_ok = False

        smi = nvidia_smi_path() if any("nvidia" in a["name"].lower() for a in adapters) else None
        nvidia = {"util": None, "used": None, "total": None, "temp": None}
        last_smi = 0.0

        if counter_ok:
            pdh.PdhCollectQueryData(query)
        next_smi = 0.0
        try:
            while not self._stop.is_set():
                now = time.monotonic()
                if smi and now >= next_smi:
                    util, used, total, temp = self._query_nvidia_smi(smi)
                    if util is not None or temp is not None:
                        nvidia = {"util": util, "used": used, "total": total, "temp": temp}
                        last_smi = now
                    next_smi = now + 2.5
                time.sleep(0.75)
                if self._stop.is_set():
                    break
                util_by_adapter: dict[tuple[int, int], float] = {}
                if counter_ok and pdh.PdhCollectQueryData(query) == 0:
                    size = ctypes.c_uint32(0)
                    count = ctypes.c_uint32(0)
                    rc = pdh.PdhGetFormattedCounterArrayW(
                        counter, _PDH_FMT_DOUBLE, ctypes.byref(size), ctypes.byref(count), None
                    )
                    if size.value > 0:
                        buffer = (ctypes.c_ubyte * size.value)()
                        rc = pdh.PdhGetFormattedCounterArrayW(
                            counter,
                            _PDH_FMT_DOUBLE,
                            ctypes.byref(size),
                            ctypes.byref(count),
                            buffer,
                        )
                        if rc == 0 and count.value > 0:
                            items = ctypes.cast(buffer, ctypes.POINTER(_PDH_FMT_COUNTERVALUE_ITEM_W))
                            for index in range(count.value):
                                item = items[index]
                                name = item.szName or ""
                                match = _LUID_PATTERN.search(name)
                                if not match:
                                    continue
                                status = item.FmtValue.CStatus
                                value = item.FmtValue.doubleValue
                                if status not in (_PDH_CSTATUS_VALID_DATA, _PDH_CSTATUS_NEW_DATA):
                                    continue
                                if value != value:  # NaN
                                    continue
                                key = (int(match.group(1), 16), int(match.group(2), 16))
                                util_by_adapter[key] = util_by_adapter.get(key, 0.0) + max(0.0, value)
                readings: list[GpuReading] = []
                for adapter in adapters:
                    total_util = util_by_adapter.get((adapter["hi"], adapter["lo"]))
                    if total_util is not None:
                        total_util = max(0.0, min(100.0, total_util))
                    reading = GpuReading(
                        name=adapter["name"],
                        short_name=adapter["short_name"],
                        util_percent=round(total_util, 1) if total_util is not None else None,
                    )
                    if "nvidia" in adapter["name"].lower() and nvidia["util"] is not None:
                        reading.util_percent = round(max(0.0, min(100.0, nvidia["util"])), 1)
                        reading.mem_used_mb = nvidia["used"]
                        reading.mem_total_mb = nvidia["total"]
                        reading.temp_c = nvidia["temp"]
                    elif adapter.get("vram_mb", 0) and "nvidia" in adapter["name"].lower():
                        reading.mem_total_mb = adapter["vram_mb"]
                    readings.append(reading)
                self._publish(readings)
        finally:
            try:
                pdh.PdhCloseQuery(query)
            except Exception:  # noqa: BLE001
                pass
