"""Windows master volume get/set/mute through Core Audio (no dependencies).

A dedicated worker thread owns the COM interfaces (apartment-bound) and polls
the default playback endpoint a few times per second. The Tk UI only reads the
cached state and enqueues commands, so rendering never blocks on COM.
"""

from __future__ import annotations

import ctypes
import queue
import sys
import threading
import time
import uuid
from typing import Any

IS_WINDOWS = sys.platform == "win32"

_CLSID_MMDEVICE_ENUMERATOR = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_IID_IMMDEVICE_ENUMERATOR = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_IID_IAUDIO_ENDPOINT_VOLUME = "5CDF2C82-841E-4546-9722-0CF74078229A"

_CLSCTX_ALL = 23
_E_RENDER = 0
_E_CONSOLE = 0
_COINIT_MULTITHREADED = 0x0


if IS_WINDOWS:
    from ctypes import wintypes

    class _GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    def _guid(text: str) -> "_GUID":
        value = uuid.UUID(text)
        result = _GUID()
        result.Data1, result.Data2, result.Data3 = value.fields[0], value.fields[1], value.fields[2]
        for index, byte in enumerate(value.bytes[8:]):
            result.Data4[index] = byte
        return result

    def _vtable(pointer: ctypes.c_void_p) -> Any:
        return ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents


class AudioService:
    """Cached master-volume state with a command queue to the audio worker."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._volume = 0.0
        self._muted = False
        self._available = False
        self._commands: "queue.Queue[tuple[str, float]]" = queue.Queue()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------- public API
    def start(self) -> None:
        if not IS_WINDOWS or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="winbar-audio", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout=1.5)
        self._thread = None

    def state(self) -> tuple[float, bool, bool]:
        """Return ``(volume 0..1, muted, available)``."""
        with self._lock:
            return self._volume, self._muted, self._available

    def set_level(self, level: float) -> float:
        value = max(0.0, min(1.0, float(level)))
        with self._lock:
            self._volume = value
        self._send(("set", value))
        return value

    def step(self, delta: float) -> float:
        with self._lock:
            value = max(0.0, min(1.0, self._volume + float(delta)))
            self._volume = value
            if self._muted:
                self._muted = False
                self._send(("mute", 0.0))
        self._send(("set", value))
        return value

    def toggle_mute(self) -> bool:
        with self._lock:
            self._muted = not self._muted
            muted = self._muted
        self._send(("mute", 1.0 if muted else 0.0))
        return muted

    # --------------------------------------------------------------- internals
    def _send(self, command: tuple[str, float]) -> None:
        if not IS_WINDOWS:
            return
        self._commands.put(command)
        self._wake.set()

    def _run(self) -> None:
        ole32 = ctypes.WinDLL("ole32")
        ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        ole32.CoInitializeEx.restype = ctypes.c_long
        ole32.CoCreateInstance.argtypes = [
            ctypes.POINTER(_GUID),
            ctypes.c_void_p,
            ctypes.c_uint32,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        ole32.CoCreateInstance.restype = ctypes.c_long
        ole32.CoUninitialize.argtypes = []
        ole32.CoUninitialize.restype = None

        initialized = ole32.CoInitializeEx(None, _COINIT_MULTITHREADED) in (0, 1)
        enumerator = ctypes.c_void_p()
        device = ctypes.c_void_p()
        volume = ctypes.c_void_p()
        try:
            if initialized:
                # IMMDeviceEnumerator
                iid = _guid(_IID_IMMDEVICE_ENUMERATOR)
                hr = ole32.CoCreateInstance(
                    ctypes.byref(_guid(_CLSID_MMDEVICE_ENUMERATOR)),
                    None,
                    _CLSCTX_ALL,
                    ctypes.byref(iid),
                    ctypes.byref(enumerator),
                )
            while not self._stop.is_set():
                if not enumerator.value:
                    self._wake.wait(1.2)
                    self._wake.clear()
                    continue
                if not volume.value:
                    if not self._open_endpoint(ole32, enumerator, device, volume):
                        with self._lock:
                            self._available = False
                        self._wake.wait(1.5)
                        self._wake.clear()
                        continue
                    with self._lock:
                        self._available = True
                self._apply_commands(volume)
                self._read_state(volume)
                self._wake.wait(0.22)
                self._wake.clear()
        except Exception:  # noqa: BLE001 - audio is optional
            with self._lock:
                self._available = False
        finally:
            try:
                for item in (volume, device, enumerator):
                    if item.value:
                        vtable = _vtable(item)
                        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])(item)
            except Exception:  # noqa: BLE001
                pass
            if initialized:
                try:
                    ole32.CoUninitialize()
                except Exception:  # noqa: BLE001
                    pass

    def _open_endpoint(self, ole32, enumerator, device, volume) -> bool:
        try:
            evt = _vtable(enumerator)
            get_default = ctypes.WINFUNCTYPE(
                ctypes.c_long, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)
            )(evt[4])
            release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
            if device.value:
                old_vt = _vtable(device)
                release(old_vt[2])(device)
                device.value = None
            if get_default(enumerator, _E_RENDER, _E_CONSOLE, ctypes.byref(device)) != 0 or not device.value:
                return False
            dvt = _vtable(device)
            activate = ctypes.WINFUNCTYPE(
                ctypes.c_long,
                ctypes.c_void_p,
                ctypes.POINTER(_GUID),
                ctypes.c_uint32,
                ctypes.c_void_p,
                ctypes.POINTER(ctypes.c_void_p),
            )(dvt[3])
            iid = _guid(_IID_IAUDIO_ENDPOINT_VOLUME)
            if activate(device, ctypes.byref(iid), _CLSCTX_ALL, None, ctypes.byref(volume)) != 0 or not volume.value:
                volume.value = None
                return False
            return True
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _volume_methods(volume):
        vt = _vtable(volume)
        set_scalar = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_float)(vt[7])
        get_scalar = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_float))(vt[9])
        set_mute = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.c_int)(vt[14])
        get_mute = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, ctypes.POINTER(ctypes.c_int))(vt[15])
        return set_scalar, get_scalar, set_mute, get_mute

    def _apply_commands(self, volume) -> None:
        set_scalar, _get_scalar, set_mute, _get_mute = self._volume_methods(volume)
        while True:
            try:
                kind, value = self._commands.get_nowait()
            except queue.Empty:
                break
            try:
                if kind == "set":
                    set_scalar(volume, ctypes.c_float(max(0.0, min(1.0, value))))
                elif kind == "mute":
                    set_mute(volume, 1 if value >= 0.5 else 0)
            except Exception:  # noqa: BLE001
                pass

    def _read_state(self, volume) -> None:
        _set_scalar, get_scalar, _set_mute, get_mute = self._volume_methods(volume)
        level = ctypes.c_float()
        muted = ctypes.c_int()
        try:
            ok_level = get_scalar(volume, ctypes.byref(level)) == 0
            ok_mute = get_mute(volume, ctypes.byref(muted)) == 0
        except Exception:  # noqa: BLE001
            return
        with self._lock:
            if ok_level:
                self._volume = max(0.0, min(1.0, float(level.value)))
            if ok_mute:
                self._muted = bool(muted.value)
