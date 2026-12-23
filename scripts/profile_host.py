"""Profile the real CPU and memory cost of the WinBAR PC host.

The script launches a host (the built ``dist\\WinBAR.exe`` by default, or the
dev host with ``--python``), waits for the phone to connect and stream, then
samples at ~50 Hz for a set duration and prints / stores the results.

Unlike a plain "look at WinBAR.exe in Task Manager" reading, the sampler
follows the **whole process tree**: the PyInstaller launcher + app process, the
long-lived PowerShell media helper, and the short-lived ``adb.exe`` /
``nvidia-smi.exe`` helpers. CPU time of short-lived helpers is still counted
because cumulative process CPU time is read whenever a helper is seen alive;
this is why the sampler also reports how many helper processes it observed.

Uses only Win32 APIs through ctypes (no psutil). Windows only.

Examples (run from the project root):

    python scripts/profile_host.py --scenario connected-visible --json docs/profiling/connected-visible.json
    python scripts/profile_host.py --scenario connected-tray --hide --json docs/profiling/connected-tray.json
    python scripts/profile_host.py --scenario idle-no-phone --isolated --json docs/profiling/idle-no-phone.json
    python scripts/profile_host.py --python --scenario dev-python-connected --json docs/profiling/dev-python-connected.json

For --isolated runs the profiler uses a temporary profile, a random TCP port and
disables the host's UDP discovery responder (``WINBAR_NO_DISCOVERY=1``), so
a running phone app cannot discover and auto-connect to the throw-away host;
the run aborts if a client nevertheless connects during sampling.
"""

from __future__ import annotations

import argparse
import bisect
import ctypes
import ctypes.wintypes as wt
import json
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_EXE = ROOT / "dist" / "WinBAR.exe"

IS_WINDOWS = sys.platform == "win32"

# --------------------------------------------------------------------------- Win32
if IS_WINDOWS:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    psapi = ctypes.WinDLL("psapi", use_last_error=True)
    user32 = ctypes.WinDLL("user32", use_last_error=True)

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    PROCESS_QUERY_INFORMATION = 0x0400
    PROCESS_VM_READ = 0x0010
    TH32CS_SNAPPROCESS = 0x00000002
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
    WM_CLOSE = 0x0010
    WM_COMMAND = 0x0111
    ID_QUIT = 2

    class FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", wt.DWORD), ("dwHighDateTime", wt.DWORD)]

    class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
        _fields_ = [
            ("cb", wt.DWORD),
            ("PageFaultCount", wt.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
            ("PrivateUsage", ctypes.c_size_t),
        ]

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wt.DWORD),
            ("cntUsage", wt.DWORD),
            ("th32ProcessID", wt.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wt.DWORD),
            ("cntThreads", wt.DWORD),
            ("th32ParentProcessID", wt.DWORD),
            ("pcPriClassBase", wt.LONG),
            ("dwFlags", wt.DWORD),
            ("szExeFile", wt.WCHAR * 260),
        ]

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", wt.DWORD),
            ("dwMemoryLoad", wt.DWORD),
            ("ullTotalPhys", ctypes.c_uint64),
            ("ullAvailPhys", ctypes.c_uint64),
            ("ullTotalPageFile", ctypes.c_uint64),
            ("ullAvailPageFile", ctypes.c_uint64),
            ("ullTotalVirtual", ctypes.c_uint64),
            ("ullAvailVirtual", ctypes.c_uint64),
            ("ullAvailExtendedVirtual", ctypes.c_uint64),
        ]

    kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    kernel32.OpenProcess.restype = wt.HANDLE
    kernel32.CloseHandle.argtypes = [wt.HANDLE]
    kernel32.CloseHandle.restype = wt.BOOL
    kernel32.GetProcessTimes.argtypes = [wt.HANDLE, ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME)]
    kernel32.GetProcessTimes.restype = wt.BOOL
    kernel32.GetProcessHandleCount.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD)]
    kernel32.GetProcessHandleCount.restype = wt.BOOL
    kernel32.GetSystemTimes.argtypes = [ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME), ctypes.POINTER(FILETIME)]
    kernel32.GetSystemTimes.restype = wt.BOOL
    kernel32.CreateToolhelp32Snapshot.argtypes = [wt.DWORD, wt.DWORD]
    kernel32.CreateToolhelp32Snapshot.restype = wt.HANDLE
    kernel32.Process32FirstW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wt.BOOL
    kernel32.Process32NextW.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wt.BOOL
    kernel32.GlobalMemoryStatusEx.argtypes = [ctypes.POINTER(MEMORYSTATUSEX)]
    kernel32.GlobalMemoryStatusEx.restype = wt.BOOL

    psapi.GetProcessMemoryInfo.argtypes = [wt.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX), wt.DWORD]
    psapi.GetProcessMemoryInfo.restype = wt.BOOL

    user32.EnumWindows.argtypes = [ctypes.c_void_p, wt.LPARAM]
    user32.EnumWindows.restype = wt.BOOL
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
    user32.GetWindowThreadProcessId.restype = wt.DWORD
    user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user32.PostMessageW.restype = wt.BOOL
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL

HOST_IMAGE_NAMES = {"winbar.exe", "python.exe", "pythonw.exe"}
# Process images the host legitimately spawns (directly or as console hosts).
# Traversal is restricted to these so a recycled parent PID in the Windows
# process list can never drag unrelated shell/system processes into the tree.
HELPER_IMAGE_NAMES = {"powershell.exe", "pwsh.exe", "conhost.exe", "adb.exe", "nvidia-smi.exe", "openconsole.exe"}
TREE_IMAGE_NAMES = HOST_IMAGE_NAMES | HELPER_IMAGE_NAMES


def _ft_seconds(ft: "FILETIME") -> float:
    return ((ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 1e7


def _open_process(pid: int):
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
    if not handle:
        handle = kernel32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    return handle or None


def read_process(handle) -> dict | None:
    """Return cumulative CPU seconds, memory and handle/thread info for a handle."""
    creation, exit_, kernel, user = FILETIME(), FILETIME(), FILETIME(), FILETIME()
    if not kernel32.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exit_), ctypes.byref(kernel), ctypes.byref(user)):
        return None
    counters = PROCESS_MEMORY_COUNTERS_EX()
    counters.cb = ctypes.sizeof(counters)
    if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
        return None
    handles = wt.DWORD(0)
    kernel32.GetProcessHandleCount(handle, ctypes.byref(handles))
    return {
        "cpu_s": _ft_seconds(kernel) + _ft_seconds(user),
        "kernel_s": _ft_seconds(kernel),
        "user_s": _ft_seconds(user),
        "working_set": int(counters.WorkingSetSize),
        "private": int(counters.PrivateUsage),
        "peak_working_set": int(counters.PeakWorkingSetSize),
        "handles": int(handles.value),
    }


def snapshot_processes() -> dict[int, tuple[int, str, int]]:
    """pid -> (parent pid, image name, thread count) for every running process."""
    snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID_HANDLE_VALUE:
        return {}
    entries: dict[int, tuple[int, str, int]] = {}
    try:
        pe = PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(pe)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            entries[int(pe.th32ProcessID)] = (int(pe.th32ParentProcessID), pe.szExeFile, int(pe.cntThreads))
            ok = kernel32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        kernel32.CloseHandle(snap)
    return entries


def tree_pids(entries: dict[int, tuple[int, str, int]], roots: set[int]) -> dict[int, tuple[str, int]]:
    """Host processes and helper descendants, mapped to (lower image name, threads).

    Only images in TREE_IMAGE_NAMES are followed (apart from the root PIDs), so
    the result is immune to Windows recycling a parent PID that still appears
    as the parent of unrelated system processes.
    """
    children: dict[int, list[int]] = {}
    for pid, (ppid, _name, _threads) in entries.items():
        children.setdefault(ppid, []).append(pid)
    result: dict[int, tuple[str, int]] = {}
    stack = list(roots)
    while stack:
        pid = stack.pop()
        if pid in result:
            continue
        entry = entries.get(pid)
        if entry is None:
            continue
        name = entry[1].lower()
        if pid not in roots and name not in TREE_IMAGE_NAMES:
            continue
        result[pid] = (name, entry[2])
        stack.extend(children.get(pid, ()))
    return result


def window_handles() -> list[tuple[int, str, str, int, bool]]:
    """(hwnd, title, class, pid, visible) for every top-level window."""
    found: list[tuple[int, str, str, int, bool]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def _cb(hwnd, _lparam):
        title = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, title, 512)
        if title.value:
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cls, 256)
            pid = wt.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            found.append((int(hwnd), title.value, cls.value, int(pid.value), bool(user32.IsWindowVisible(hwnd))))
        return True

    user32.EnumWindows(_cb, 0)
    return found


def system_times() -> tuple[float, float]:
    """(idle seconds, total busy+idle seconds) summed over all logical CPUs."""
    idle, kernel, user = FILETIME(), FILETIME(), FILETIME()
    kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
    return _ft_seconds(idle), _ft_seconds(kernel) + _ft_seconds(user)


def machine_info() -> dict:
    info: dict = {
        "os": platform.platform(),
        "python": platform.python_version(),
        "logical_cpus": os.cpu_count() or 1,
    }
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0") as key:
            info["cpu"] = str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
    except OSError:
        info["cpu"] = platform.processor()
    try:
        mem = MEMORYSTATUSEX()
        mem.dwLength = ctypes.sizeof(mem)
        if kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            info["ram_gb"] = round(mem.ullTotalPhys / (1024**3), 1)
    except Exception:  # noqa: BLE001
        pass
    return info


# --------------------------------------------------------------------------- host control
def http_json(url: str, timeout: float = 1.0) -> dict | None:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except Exception:  # noqa: BLE001
        return None


def find_tree_window(pids: set[int], *, title_part: str = "", class_name: str = "") -> int | None:
    for hwnd, title, cls, pid, _visible in window_handles():
        if pid not in pids:
            continue
        if title_part and title_part not in title:
            continue
        if class_name and cls != class_name:
            continue
        return hwnd
    return None


def stop_host(launcher: subprocess.Popen, roots: set[int]) -> None:
    """Quit via the tray menu (clean shutdown); force-kill only if that fails."""
    entries = snapshot_processes()
    pids = set(tree_pids(entries, roots).keys())
    tray = find_tree_window(pids, class_name="WinBARTrayHost")
    if tray:
        user32.PostMessageW(tray, WM_COMMAND, ID_QUIT, 0)
    deadline = time.time() + 5.0
    while time.time() < deadline and launcher.poll() is None:
        time.sleep(0.1)
    if launcher.poll() is None:
        subprocess.run(["taskkill", "/PID", str(launcher.pid), "/T", "/F"], capture_output=True, text=True)
    # Wait for any remaining descendant (e.g. the onefile child) to disappear.
    for _ in range(40):
        time.sleep(0.1)
        left = tree_pids(snapshot_processes(), roots)
        if not left:
            break
        for pid in left:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, text=True)


def free_tcp_port() -> int:
    """An unused local TCP port (used for isolated no-phone profiling runs)."""
    probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])
    finally:
        probe.close()


def prepare_profile(port: int) -> tuple[Path, dict]:
    """Temp USERPROFILE with its own config (isolated port) for no-phone runs.

    Discovery is disabled for isolated runs so the phone cannot find and
    auto-connect to the throw-away host through UDP 8766.
    """
    home = Path(tempfile.mkdtemp(prefix="winbar-profile-"))
    cfg_dir = home / ".winbar"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "config.json").write_text(json.dumps({"port": port, "scene": "command"}), encoding="utf-8")
    env = os.environ.copy()
    env["USERPROFILE"] = str(home)
    env["HOME"] = str(home)
    env["WINBAR_NO_DISCOVERY"] = "1"
    return home, env


# --------------------------------------------------------------------------- stats helpers
def pct(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * q))))
    return float(ordered[idx])


def window_rates(times: list[float], values: list[float], window: float = 1.0) -> list[float]:
    """CPU rate (% of one core) over sliding ~1 s windows."""
    rates: list[float] = []
    for i in range(len(times)):
        # Earliest sample that is at least `window` seconds older than times[i].
        lo = bisect.bisect_right(times, times[i] - window) - 1
        if lo < 0 or i - lo < 2:
            continue
        if times[i] - times[lo] > window * 1.35:
            continue
        rates.append((values[i] - values[lo]) / (times[i] - times[lo]) * 100.0)
    return rates


def rate_summary(times: list[float], values: list[float], ncpu: int) -> dict:
    if len(times) < 3:
        return {}
    mean_one_core = (values[-1] - values[0]) / max(1e-9, times[-1] - times[0]) * 100.0
    rates = window_rates(times, values)
    return {
        "mean_pct_one_core": round(mean_one_core, 2),
        "mean_pct_all_cpus": round(mean_one_core / ncpu, 3),
        "median_pct_one_core": round(statistics.median(rates), 2) if rates else round(mean_one_core, 2),
        "p95_pct_one_core": round(pct(rates, 0.95), 2),
        "max_pct_one_core": round(max(rates), 2) if rates else round(mean_one_core, 2),
        "max_pct_all_cpus": round((max(rates) if rates else mean_one_core) / ncpu, 3),
        "cpu_seconds": round(values[-1] - values[0], 3),
    }


# --------------------------------------------------------------------------- sampler
def profile(args: argparse.Namespace) -> dict:
    if not IS_WINDOWS:
        raise SystemExit("profile_host.py uses Win32 APIs and only runs on Windows.")
    if args.python_mode:
        target_cmd = [sys.executable, str(ROOT / "pc" / "run_host.py")]
        target_label = "python pc/run_host.py"
    else:
        target_cmd = [str(Path(args.exe))]
        target_label = str(Path(args.exe))
    port = args.port
    if port is None:
        port = free_tcp_port() if args.isolated else 8765

    isolated_home: Path | None = None
    env = os.environ.copy()
    if args.isolated:
        isolated_home, env = prepare_profile(port)

    health_url = f"http://127.0.0.1:{port}/health"
    cwd = str(ROOT)
    launch_t0 = time.perf_counter()
    launcher = subprocess.Popen(target_cmd, cwd=cwd, env=env)
    root_pid = launcher.pid

    startup: dict = {"launch_epoch": time.time()}
    try:
        # --- startup: wait for the HTTP server, the phone, and first frames
        health_ok_at = None
        deadline = time.time() + 30
        while time.time() < deadline:
            if launcher.poll() is not None:
                raise SystemExit(f"host exited during startup with code {launcher.returncode}")
            if (http_json(health_url) or {}).get("ok"):
                health_ok_at = time.perf_counter() - launch_t0
                break
            time.sleep(0.05)
        if health_ok_at is None:
            raise SystemExit("host did not answer /health within 30s")
        startup["health_ready_s"] = round(health_ok_at, 2)

        client_at = None
        frame_at = None
        if not args.isolated:
            deadline = time.time() + 25
            while time.time() < deadline:
                h = http_json(health_url) or {}
                if h.get("clients", 0) >= 1:
                    if client_at is None:
                        client_at = time.perf_counter() - launch_t0
                    if h.get("frames", 0) > 0:
                        frame_at = time.perf_counter() - launch_t0
                        break
                time.sleep(0.1)
            if client_at is None:
                raise SystemExit("the phone did not connect within 25s (is another host holding the port?)")
            startup["client_connected_s"] = round(client_at, 2)
            startup["first_frame_s"] = round(frame_at, 2) if frame_at is not None else None

        # --- optionally close the window to the system tray
        if args.hide:
            entries = snapshot_processes()
            pids = set(tree_pids(entries, {root_pid}).keys())
            hwnd = find_tree_window(pids, title_part="strip display host")
            if not hwnd:
                raise SystemExit("host window not found; cannot minimise to tray")
            user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
            time.sleep(0.8)
            startup["hidden_in_tray"] = not bool(user32.IsWindowVisible(hwnd))
            if not startup["hidden_in_tray"]:
                raise SystemExit("host window did not hide to tray")
        else:
            startup["hidden_in_tray"] = False

        time.sleep(max(0.0, args.warmup))
        h_before = http_json(health_url) or {}

        # --- sampling loop
        sys_idle_0, sys_total_0 = system_times()
        sys_idle_1, sys_total_1 = sys_idle_0, sys_total_0
        handles: dict[int, int] = {}
        tracked: dict[int, dict] = {}  # pid -> {name, cpu_s, peak_ws}
        seen_names: dict[str, int] = {}  # pid count per image name (processes observed)
        samples: list[dict] = []
        health_samples: list[tuple[float, int, int]] = []
        t_start = time.perf_counter()
        next_health = t_start
        last_h = h_before

        while True:
            now = time.perf_counter()
            if now - t_start >= args.duration:
                break
            entries = snapshot_processes()
            alive = tree_pids(entries, {root_pid})
            # close handles of processes that have exited
            for pid in list(handles):
                if pid not in alive:
                    kernel32.CloseHandle(handles.pop(pid))
            row = {
                "t": round(now - t_start, 4),
                "ws_host": 0, "ws_helper": 0, "priv_host": 0, "priv_helper": 0,
                "ws_by_name": {}, "threads_host": 0, "handles_host": 0, "procs": 0,
            }
            for pid, (name, threads) in alive.items():
                handle = handles.get(pid)
                if handle is None:
                    handle = _open_process(pid)
                    if not handle:
                        continue
                    handles[pid] = handle
                info = read_process(handle)
                if info is None:
                    continue
                rec = tracked.get(pid)
                if rec is None:
                    rec = {"name": name, "pid": pid, "cpu_s": 0.0, "peak_ws": 0, "tracked_s": now - t_start}
                    tracked[pid] = rec
                    seen_names[name] = seen_names.get(name, 0) + 1
                rec["cpu_s"] = max(rec["cpu_s"], info["cpu_s"])
                rec["peak_ws"] = max(rec["peak_ws"], info["peak_working_set"])
                rec["last_seen"] = now - t_start
                is_host = name in HOST_IMAGE_NAMES
                if is_host:
                    row["ws_host"] += info["working_set"]
                    row["priv_host"] += info["private"]
                    row["threads_host"] += threads
                    row["handles_host"] += info["handles"]
                else:
                    row["ws_helper"] += info["working_set"]
                    row["priv_helper"] += info["private"]
                row["ws_by_name"][name] = row["ws_by_name"].get(name, 0) + info["working_set"]
                row["procs"] += 1

            def cumulative(category: str) -> float:
                total = 0.0
                for rec in tracked.values():
                    if (rec["name"] in HOST_IMAGE_NAMES) == (category == "host"):
                        total += rec["cpu_s"]
                return total

            row["t_abs"] = now
            # Baseline for per-image CPU: processes already running at the first
            # sample contribute only what they use inside the sampling window;
            # helpers that start later contribute everything since their start.
            for rec in tracked.values():
                if "cpu_at_start" not in rec:
                    rec["cpu_at_start"] = rec["cpu_s"] if not samples else 0.0
            row["cum_host"] = cumulative("host")
            row["cum_helper"] = cumulative("helper")
            row["cum_tree"] = row["cum_host"] + row["cum_helper"]

            if now >= next_health:
                h = http_json(health_url) or last_h
                last_h = h
                health_samples.append((now - t_start, int(h.get("frames", 0)), int(h.get("clients", 0))))
                next_health = now + 1.0
            samples.append(row)
            time.sleep(max(0.0, args.interval - (time.perf_counter() - now)))
        t_end = time.perf_counter()
        sys_idle_1, sys_total_1 = system_times()
        h_after = http_json(health_url) or last_h
        duration = t_end - t_start
        startup["total_launch_to_sampling_end_s"] = round(time.perf_counter() - launch_t0, 2)

        if args.isolated and any(clients > 0 for _t, _f, clients in health_samples):
            raise SystemExit(
                "a client connected during the --isolated run (phone found the host or "
                "was relaunched); restart the run after closing WinBAR on the phone"
            )

        # PeakWorkingSetSize right before shutdown (lifetime peak, includes startup).
        peak_by_name: dict[str, int] = {}
        ws_by_name_avg_acc: dict[str, float] = {}
        for row in samples:
            for name, ws in row["ws_by_name"].items():
                ws_by_name_avg_acc[name] = ws_by_name_avg_acc.get(name, 0.0) + ws
        n_samples = max(1, len(samples))
        ws_by_name_avg = {name: round(total / n_samples / (1024 * 1024), 2) for name, total in ws_by_name_avg_acc.items()}
    finally:
        # collect lifetime peaks while the processes are still alive
        try:
            entries = snapshot_processes()
            for pid in tree_pids(entries, {root_pid}):
                handle = _open_process(pid)
                if handle:
                    info = read_process(handle)
                    if info:
                        name = tracked.get(pid, {}).get("name", "?")
                        peak_by_name[name] = peak_by_name.get(name, 0) + info["peak_working_set"]
                    kernel32.CloseHandle(handle)
        except Exception:  # noqa: BLE001
            pass
        stop_host(launcher, {root_pid})
        if isolated_home is not None:
            shutil.rmtree(isolated_home, ignore_errors=True)

    # ------------------------------------------------------------------ analyse
    m = machine_info()
    ncpu = int(m["logical_cpus"])
    times = [row["t_abs"] - samples[0]["t_abs"] for row in samples] if samples else []
    host_cum = [row["cum_host"] for row in samples]
    helper_cum = [row["cum_helper"] for row in samples]
    tree_cum = [row["cum_tree"] for row in samples]

    host_cpu = rate_summary(times, host_cum, ncpu)
    helper_cpu = rate_summary(times, helper_cum, ncpu)
    tree_cpu = rate_summary(times, tree_cum, ncpu)
    sys_total = sys_total_1 - sys_total_0
    sys_idle = sys_idle_1 - sys_idle_0
    system_busy_pct = round((sys_total - sys_idle) / max(1e-9, sys_total) * 100.0, 1) if sys_total > 0 else None

    # CPU by image name during the sampling window (cumulative seconds per
    # observed process, including short-lived helpers that already exited).
    cpu_by_name_sec: dict[str, float] = {}
    for rec in tracked.values():
        used = max(0.0, rec["cpu_s"] - rec.get("cpu_at_start", 0.0))
        cpu_by_name_sec[rec["name"]] = cpu_by_name_sec.get(rec["name"], 0.0) + used
    cpu_by_name = {
        name: {
            "cpu_seconds": round(sec, 3),
            "mean_pct_one_core": round(sec / max(1e-9, duration) * 100.0, 2),
            "processes_observed": seen_names.get(name, 0),
            "avg_working_set_mb": ws_by_name_avg.get(name, 0.0),
        }
        for name, sec in sorted(cpu_by_name_sec.items(), key=lambda kv: -kv[1])
    }

    def mem_stats(ws_key: str, priv_key: str) -> dict:
        ws = [row[ws_key] / (1024 * 1024) for row in samples]
        pv = [row[priv_key] / (1024 * 1024) for row in samples]
        if not ws:
            return {}
        return {
            "working_set_avg_mb": round(statistics.mean(ws), 1),
            "working_set_max_mb": round(max(ws), 1),
            "private_avg_mb": round(statistics.mean(pv), 1),
            "private_max_mb": round(max(pv), 1),
        }

    host_mem = mem_stats("ws_host", "priv_host")
    helper_mem = mem_stats("ws_helper", "priv_helper")
    host_mem["lifetime_peak_working_set_mb"] = round(
        sum(v for k, v in peak_by_name.items() if k in HOST_IMAGE_NAMES) / (1024 * 1024), 1
    )
    tree_mem = {
        "working_set_avg_mb": round(host_mem.get("working_set_avg_mb", 0) + helper_mem.get("working_set_avg_mb", 0), 1),
        "working_set_max_mb": round(max((row["ws_host"] + row["ws_helper"]) / (1024 * 1024) for row in samples), 1),
        "private_avg_mb": round(host_mem.get("private_avg_mb", 0) + helper_mem.get("private_avg_mb", 0), 1),
        "private_max_mb": round(max((row["priv_host"] + row["priv_helper"]) / (1024 * 1024) for row in samples), 1),
    }

    # Frames served while client connected
    frames_series = [(t, f) for t, f, c in health_samples if c > 0] or [(t, f) for t, f, _ in health_samples]
    frames_delta = frames_series[-1][1] - frames_series[0][1] if len(frames_series) >= 2 else 0
    frames_dt = frames_series[-1][0] - frames_series[0][0] if len(frames_series) >= 2 else 0.0
    fps = round(frames_delta / frames_dt, 2) if frames_dt > 0 else 0.0
    frame_info = {
        "frames_published_during_sampling": int(frames_delta),
        "fps": fps,
        "clients_at_end": int(h_after.get("clients", 0)),
        "clients_at_start": int(h_before.get("clients", 0)),
        "host_cpu_ms_per_frame": round(host_cpu.get("cpu_seconds", 0) / frames_delta * 1000, 2) if frames_delta else None,
        "tree_cpu_ms_per_frame": round(tree_cpu.get("cpu_seconds", 0) / frames_delta * 1000, 2) if frames_delta else None,
    }

    threads = [row["threads_host"] for row in samples if row["threads_host"]]
    handles_n = [row["handles_host"] for row in samples if row["handles_host"]]
    result = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "scenario": args.scenario,
        "target": target_label,
        "mode": "python" if args.python_mode else "exe",
        "isolated_profile": bool(args.isolated),
        "port": port,
        "duration_s": round(duration, 2),
        "sample_interval_ms": int(args.interval * 1000),
        "samples": len(samples),
        "startup": startup,
        "machine": m,
        "cpu": {
            "host_process": host_cpu,
            "helper_processes": helper_cpu,
            "whole_tree": tree_cpu,
            "by_image": cpu_by_name,
            "system_busy_pct_during_run": system_busy_pct,
        },
        "memory_mb": {
            "host_process": host_mem,
            "helper_processes": helper_mem,
            "whole_tree": tree_mem,
        },
        "frames": frame_info,
        "threads_host_avg": round(statistics.mean(threads), 1) if threads else None,
        "threads_host_max": max(threads) if threads else None,
        "handles_host_avg": round(statistics.mean(handles_n), 1) if handles_n else None,
        "handles_host_max": max(handles_n) if handles_n else None,
        "processes_observed": dict(sorted(seen_names.items())),
        "lifetime_peak_working_set_mb_by_image": {
            k: round(v / (1024 * 1024), 1) for k, v in sorted(peak_by_name.items())
        },
    }
    return result


def print_summary(r: dict) -> None:
    hc = r["cpu"]["host_process"]
    tc = r["cpu"]["whole_tree"]
    hm = r["memory_mb"]["host_process"]
    tm = r["memory_mb"]["whole_tree"]
    fr = r["frames"]
    print(f"\n=== {r['scenario']}  ({r['target']}, {r['duration_s']} s, {r['machine']['logical_cpus']} logical CPUs) ===")
    print(f"startup: health {r['startup'].get('health_ready_s')}s, phone {r['startup'].get('client_connected_s')}s, first frame {r['startup'].get('first_frame_s')}s")
    print(f"host process CPU : mean {hc.get('mean_pct_one_core')}% of one core ({hc.get('mean_pct_all_cpus')}% of all CPUs), "
          f"p95 {hc.get('p95_pct_one_core')}%, max {hc.get('max_pct_one_core')}%")
    print(f"whole tree CPU   : mean {tc.get('mean_pct_one_core')}% of one core ({tc.get('mean_pct_all_cpus')}% of all CPUs), "
          f"p95 {tc.get('p95_pct_one_core')}%, max {tc.get('max_pct_one_core')}%")
    for name, info in r["cpu"]["by_image"].items():
        print(f"   - {name:<16} {info['mean_pct_one_core']:>5.2f}% of one core, {info['cpu_seconds']:>6.2f} cpu-s, "
              f"{info['processes_observed']:>3} proc(s), avg WS {info['avg_working_set_mb']:.1f} MB")
    print(f"host memory      : working set avg {hm.get('working_set_avg_mb')} MB (max {hm.get('working_set_max_mb')}, peak {hm.get('lifetime_peak_working_set_mb')}), "
          f"private avg {hm.get('private_avg_mb')} MB (max {hm.get('private_max_mb')})")
    print(f"whole tree memory: working set avg {tm.get('working_set_avg_mb')} MB (max {tm.get('working_set_max_mb')}), "
          f"private avg {tm.get('private_avg_mb')} MB (max {tm.get('private_max_mb')})")
    print(f"frames: {fr['fps']} fps, clients {fr['clients_at_start']}->{fr['clients_at_end']}, "
          f"host cpu/frame {fr['host_cpu_ms_per_frame']} ms, tree cpu/frame {fr['tree_cpu_ms_per_frame']} ms")
    print(f"threads {r['threads_host_avg']} avg / {r['threads_host_max']} max, handles {r['handles_host_avg']} avg / {r['handles_host_max']} max; "
          f"system busy {r['cpu']['system_busy_pct_during_run']}%")
    print(f"processes observed: {r['processes_observed']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Profile the CPU and memory cost of the WinBAR PC host.")
    parser.add_argument("--exe", default=str(DEFAULT_EXE), help="path to WinBAR.exe")
    parser.add_argument("--python", dest="python_mode", action="store_true", help="profile `python pc/run_host.py` instead of the exe")
    parser.add_argument("--scenario", default="connected-visible", help="label for this run")
    parser.add_argument("--isolated", action="store_true", help="use a temp profile/port so the phone does not connect (idle baseline)")
    parser.add_argument("--port", type=int, default=None, help="override the host port used for /health")
    parser.add_argument("--hide", action="store_true", help="close the host window to the system tray after connecting")
    parser.add_argument("--duration", type=float, default=30.0, help="seconds of steady-state sampling")
    parser.add_argument("--warmup", type=float, default=2.5, help="seconds to wait after connecting before sampling")
    parser.add_argument("--interval", type=float, default=0.02, help="sampling interval in seconds")
    parser.add_argument("--json", default="", help="write the raw results to this JSON file")
    args = parser.parse_args(argv)

    if not args.python_mode and not Path(args.exe).is_file():
        print(f"not found: {args.exe} (build it with scripts/build_exe.py)", file=sys.stderr)
        return 2
    result = profile(args)
    print_summary(result)
    if args.json:
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
