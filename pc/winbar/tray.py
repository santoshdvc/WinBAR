"""System-tray icon for the Windows notification area (pure ctypes).

The tray icon runs its own hidden window and Win32 message loop on a daemon
thread, so it never blocks Tkinter's main loop. Left-clicking (or
double-clicking) the icon and the "Open WinBAR" menu item call ``on_show``;
"Quit WinBAR" calls ``on_quit``. Callbacks run on the tray thread, so the
app should marshal them to its UI thread (for example with a queue).

Everything is best-effort: on non-Windows systems, or if the shell refuses the
icon, ``start()`` returns False and the host keeps working without a tray icon.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys
import threading
from pathlib import Path

IS_WINDOWS = sys.platform == "win32"

CLASS_NAME = "WinBARTrayHost"
WINDOW_TITLE = "WinBAR Tray"
ICON_ID = 1

WM_NULL = 0x0000
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_CONTEXTMENU = 0x007B
TRAY_CALLBACK = 0x8000 + 1  # WM_APP + 1

NIM_ADD = 0
NIM_MODIFY = 1
NIM_DELETE = 2
NIF_MESSAGE = 0x0001
NIF_ICON = 0x0002
NIF_TIP = 0x0004
NIF_INFO = 0x0010
NIIF_INFO = 0x0001

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x0010
SM_CXSMICON = 49
SM_CYSMICON = 50
ERROR_CLASS_ALREADY_EXISTS = 1410

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080
TPM_RIGHTBUTTON = 0x0002
TPM_BOTTOMALIGN = 0x0020

ID_SHOW = 1
ID_QUIT = 2

DEFAULT_TOOLTIP = "WinBAR — Android strip display host"


def asset_path(*parts: str) -> Path:
    """Path to a bundled asset, both from source and inside a PyInstaller build."""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / "winbar" / "assets" / Path(*parts)
    return Path(__file__).resolve().parent / "assets" / Path(*parts)


def icon_file() -> Path:
    return asset_path("winbar.ico")


def tray_icon_file() -> Path:
    return asset_path("winbar-tray.ico")


if IS_WINDOWS:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", wt.DWORD),
            ("Data2", wt.WORD),
            ("Data3", wt.WORD),
            ("Data4", ctypes.c_ubyte * 8),
        ]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.DWORD),
            ("hWnd", wt.HWND),
            ("uID", wt.UINT),
            ("uFlags", wt.UINT),
            ("uCallbackMessage", wt.UINT),
            ("hIcon", wt.HICON),
            ("szTip", wt.WCHAR * 128),
            ("dwState", wt.DWORD),
            ("dwStateMask", wt.DWORD),
            ("szInfo", wt.WCHAR * 256),
            ("uVersion", wt.UINT),
            ("szInfoTitle", wt.WCHAR * 64),
            ("dwInfoFlags", wt.DWORD),
            ("guidItem", GUID),
            ("hBalloonIcon", wt.HICON),
        ]

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.UINT),
            ("style", wt.UINT),
            ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int),
            ("cbWndExtra", ctypes.c_int),
            ("hInstance", wt.HINSTANCE),
            ("hIcon", wt.HICON),
            ("hCursor", wt.HANDLE),
            ("hbrBackground", wt.HBRUSH),
            ("lpszMenuName", wt.LPCWSTR),
            ("lpszClassName", wt.LPCWSTR),
            ("hIconSm", wt.HICON),
        ]

    _user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    _user32.DefWindowProcW.restype = LRESULT
    _user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    _user32.RegisterClassExW.restype = wt.ATOM
    _user32.UnregisterClassW.argtypes = [wt.LPCWSTR, wt.HINSTANCE]
    _user32.UnregisterClassW.restype = wt.BOOL
    _user32.CreateWindowExW.argtypes = [
        wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
        wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
    ]
    _user32.CreateWindowExW.restype = wt.HWND
    _user32.DestroyWindow.argtypes = [wt.HWND]
    _user32.DestroyWindow.restype = wt.BOOL
    _user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
    _user32.GetMessageW.restype = ctypes.c_int
    _user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
    _user32.TranslateMessage.restype = wt.BOOL
    _user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
    _user32.DispatchMessageW.restype = LRESULT
    _user32.PostQuitMessage.argtypes = [ctypes.c_int]
    _user32.PostQuitMessage.restype = None
    _user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    _user32.PostMessageW.restype = wt.BOOL
    _user32.RegisterWindowMessageW.argtypes = [wt.LPCWSTR]
    _user32.RegisterWindowMessageW.restype = wt.UINT
    _user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
    _user32.LoadImageW.restype = wt.HANDLE
    _user32.LoadIconW.argtypes = [wt.HINSTANCE, wt.LPCWSTR]
    _user32.LoadIconW.restype = wt.HICON
    _user32.DestroyIcon.argtypes = [wt.HICON]
    _user32.DestroyIcon.restype = wt.BOOL
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
    _user32.GetCursorPos.restype = wt.BOOL
    _user32.CreatePopupMenu.argtypes = []
    _user32.CreatePopupMenu.restype = wt.HMENU
    _user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
    _user32.AppendMenuW.restype = wt.BOOL
    _user32.SetMenuDefaultItem.argtypes = [wt.HMENU, wt.UINT, wt.UINT]
    _user32.SetMenuDefaultItem.restype = wt.BOOL
    _user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.LPVOID]
    _user32.TrackPopupMenu.restype = ctypes.c_int
    _user32.DestroyMenu.argtypes = [wt.HMENU]
    _user32.DestroyMenu.restype = wt.BOOL
    _user32.SetForegroundWindow.argtypes = [wt.HWND]
    _user32.SetForegroundWindow.restype = wt.BOOL
    _shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    _shell32.Shell_NotifyIconW.restype = wt.BOOL
    _kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
    _kernel32.GetModuleHandleW.restype = wt.HMODULE


class TrayIcon:
    """Windows notification-area icon with a small Show / Quit context menu."""

    def __init__(self, tooltip: str = DEFAULT_TOOLTIP, on_show=None, on_quit=None, icon_path: Path | None = None) -> None:
        self.tooltip = (tooltip or DEFAULT_TOOLTIP)[:127]
        self._on_show = on_show
        self._on_quit = on_quit
        self._icon_path = Path(icon_path) if icon_path is not None else tray_icon_file()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self.error: str | None = None
        self.hwnd: int | None = None
        self._hicon: int | None = None
        self._owns_icon = False
        self._icon_added = False
        self._taskbar_created = 0
        self._wndproc_ref = None  # keep the ctypes callback alive
        self._ready_event = threading.Event()

    # ------------------------------------------------------------- lifecycle
    def start(self) -> bool:
        """Create the tray thread and icon. Returns True when the icon is ready."""
        if not IS_WINDOWS or self._thread is not None:
            return self._thread is not None and self._ready_event.is_set() and self.error is None
        self._thread = threading.Thread(target=self._run, name="winbar-tray", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=4.0)
        return self._ready_event.is_set() and self.error is None

    def stop(self) -> None:
        """Remove the icon and stop the tray thread."""
        hwnd = self.hwnd
        if hwnd and IS_WINDOWS:
            try:
                _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            except Exception:  # noqa: BLE001
                pass
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)
        self._thread = None

    # --------------------------------------------------------------- public
    def set_tooltip(self, text: str) -> None:
        self.tooltip = (text or DEFAULT_TOOLTIP)[:127]
        if not IS_WINDOWS or not self.hwnd:
            return
        with self._lock:
            nid = self._base_nid()
            nid.uFlags = NIF_TIP
            nid.szTip = self.tooltip
            try:
                _shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
            except Exception:  # noqa: BLE001
                pass

    def notify(self, title: str, message: str) -> None:
        """Show a balloon / toast from the tray icon."""
        if not IS_WINDOWS or not self.hwnd:
            return
        with self._lock:
            nid = self._base_nid()
            nid.uFlags = NIF_INFO
            nid.szInfoTitle = (title or "")[:63]
            nid.szInfo = (message or "")[:255]
            nid.dwInfoFlags = NIIF_INFO
            try:
                _shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))
            except Exception:  # noqa: BLE001
                pass

    # -------------------------------------------------------------- thread
    def _run(self) -> None:
        hinst = _kernel32.GetModuleHandleW(None)
        class_atom = 0
        try:
            self._wndproc_ref = WNDPROC(self._wndproc)
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = self._wndproc_ref
            wc.hInstance = hinst
            wc.lpszClassName = CLASS_NAME
            ctypes.set_last_error(0)
            class_atom = _user32.RegisterClassExW(ctypes.byref(wc))
            if not class_atom and ctypes.get_last_error() != ERROR_CLASS_ALREADY_EXISTS:
                self.error = f"RegisterClassExW failed ({ctypes.get_last_error()})"
                self._ready.set()
                return

            self._taskbar_created = _user32.RegisterWindowMessageW("TaskbarCreated")
            hwnd = _user32.CreateWindowExW(
                0, CLASS_NAME, WINDOW_TITLE, 0, 0, 0, 0, 0, None, None, hinst, None
            )
            if not hwnd:
                self.error = f"CreateWindowExW failed ({ctypes.get_last_error()})"
                self._ready.set()
                return
            self.hwnd = int(hwnd)
            self._load_icon()
            with self._lock:
                self._add_icon_locked()
                self._ready_event.set()
                self._ready.set()

            msg = wt.MSG()
            while True:
                result = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if result <= 0:
                    break
                _user32.TranslateMessage(ctypes.byref(msg))
                _user32.DispatchMessageW(ctypes.byref(msg))
        except Exception as exc:  # noqa: BLE001 - never let the tray crash the app
            self.error = str(exc)
            self._ready.set()
        finally:
            self.hwnd = None
            with self._lock:
                self._delete_icon_locked()
            if self._hicon and self._owns_icon:
                try:
                    _user32.DestroyIcon(self._hicon)
                except Exception:  # noqa: BLE001
                    pass
            self._hicon = None
            if class_atom:
                try:
                    _user32.UnregisterClassW(CLASS_NAME, hinst)
                except Exception:  # noqa: BLE001
                    pass

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == TRAY_CALLBACK:
                event = int(lparam) & 0xFFFF
                if event in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self._fire(self._on_show)
                elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._show_menu(hwnd)
                return 0
            if msg == WM_COMMAND:
                command = int(wparam) & 0xFFFF
                if command == ID_SHOW:
                    self._fire(self._on_show)
                elif command == ID_QUIT:
                    self._fire(self._on_quit)
                return 0
            if self._taskbar_created and msg == self._taskbar_created:
                # Explorer restarted: put the icon back.
                with self._lock:
                    self._icon_added = False
                    self._add_icon_locked()
                return 0
            if msg == WM_CLOSE:
                _user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                _user32.PostQuitMessage(0)
                return 0
        except Exception:  # noqa: BLE001
            pass
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _fire(self, callback) -> None:
        if callback is None:
            return
        try:
            callback()
        except Exception:  # noqa: BLE001
            pass

    # --------------------------------------------------------------- icon
    def _load_icon(self) -> None:
        hicon = None
        try:
            if self._icon_path.is_file():
                cx = _user32.GetSystemMetrics(SM_CXSMICON) or 16
                cy = _user32.GetSystemMetrics(SM_CYSMICON) or 16
                hicon = _user32.LoadImageW(None, str(self._icon_path), IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
        except Exception:  # noqa: BLE001
            hicon = None
        if hicon:
            self._hicon = int(hicon)
            self._owns_icon = True
        else:
            try:
                self._hicon = int(_user32.LoadIconW(None, ctypes.c_wchar_p(32512))) or None  # IDI_APPLICATION
            except Exception:  # noqa: BLE001
                self._hicon = None
            self._owns_icon = False

    def _base_nid(self) -> "NOTIFYICONDATAW":
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = ICON_ID
        nid.uCallbackMessage = TRAY_CALLBACK
        return nid

    def _add_icon_locked(self) -> None:
        for attempt in range(5):
            nid = self._base_nid()
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
            nid.hIcon = self._hicon or 0
            nid.szTip = self.tooltip
            try:
                if _shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid)):
                    self._icon_added = True
                    return
            except Exception:  # noqa: BLE001
                return
            if attempt < 4:
                threading.Event().wait(0.25)
        # Already added (for example after a TaskbarCreated race): try modify.
        try:
            nid = self._base_nid()
            nid.uFlags = NIF_ICON | NIF_TIP
            nid.hIcon = self._hicon or 0
            nid.szTip = self.tooltip
            if _shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid)):
                self._icon_added = True
        except Exception:  # noqa: BLE001
            pass

    def _delete_icon_locked(self) -> None:
        if not self.hwnd or not self._icon_added:
            self._icon_added = False
            return
        try:
            nid = self._base_nid()
            _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
        except Exception:  # noqa: BLE001
            pass
        self._icon_added = False

    def _show_menu(self, hwnd) -> None:
        point = wt.POINT()
        _user32.GetCursorPos(ctypes.byref(point))
        menu = _user32.CreatePopupMenu()
        if not menu:
            return
        try:
            _user32.AppendMenuW(menu, MF_STRING, ID_SHOW, "Open WinBAR")
            _user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(menu, MF_STRING, ID_QUIT, "Quit WinBAR")
            _user32.SetMenuDefaultItem(menu, ID_SHOW, 0)
            _user32.SetForegroundWindow(hwnd)
            command = _user32.TrackPopupMenu(
                menu,
                TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON | TPM_BOTTOMALIGN,
                point.x,
                point.y,
                0,
                hwnd,
                None,
            )
            _user32.PostMessageW(hwnd, WM_NULL, 0, 0)
        finally:
            _user32.DestroyMenu(menu)
        if command == ID_SHOW:
            self._fire(self._on_show)
        elif command == ID_QUIT:
            self._fire(self._on_quit)
