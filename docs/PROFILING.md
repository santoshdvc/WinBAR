# WinBAR PC host — CPU & memory profiling report

**Measured:** 23 December 2026 · **Target:** `dist\WinBAR.exe` (v1.0.0, 33.5 MB, windowed PyInstaller one-file build) and, for comparison, the Python dev host (`python pc\run_host.py`) · **Client:** Android 16 emulator (`sdk_gphone64_x86_64`, 2400×1080) streaming the Command Center over the LAN WebSocket.

## Headline numbers

Each scenario was sampled for **60 seconds at 50 Hz** (~2,880 samples) after a 2.5 s warm-up, with the **Command Center** scene at the default 12 fps / JPEG 78 settings on a 2400?1080 client. The host rendered **1600?720** frames and delivered **10.6 fps** to the one connected client. A phone with a camera cutout (2257?1080 usable width ? 1600?766 frames) draws the same scene at the same settings; the frame size is ~6 % larger.

| Scenario | Host process CPU ¹ | Whole process tree CPU ² | Host working set (avg / peak) | Host private bytes (avg) | Whole tree working set (avg / max) | Stream |
| --- | --- | --- | --- | --- | --- | --- |
| **Connected, window visible** | **33.1 %** of one core · **4.1 %** of all CPUs | 36.2 % of one core · 4.5 % of all CPUs | **113.1 MB** / 117.6 MB | **73.8 MB** | 211.1 MB / 259.6 MB | 10.6 fps, 629 frames/min |
| **Connected, hidden in system tray** | **35.5 %** of one core · **4.4 %** of all CPUs | 38.7 % of one core · 4.8 % of all CPUs | **112.9 MB** / 117.7 MB | **73.6 MB** | 211.0 MB / 263.4 MB | 10.7 fps, 638 frames/min |
| **No phone connected (idle)** | **16.6 %** of one core · **2.1 %** of all CPUs | 19.5 % of one core · 2.4 % of all CPUs | **110.5 MB** / 115.7 MB | **72.2 MB** | 222.1 MB / 275.1 MB | none |
| **Dev host from source (`python.exe`), connected** | **33.9 %** of one core · **4.2 %** of all CPUs | 37.2 % of one core · 4.7 % of all CPUs | **95.4 MB** / 100.2 MB | **67.0 MB** | 193.1 MB / 241.6 MB | 10.3 fps, 615 frames/min |

¹ `WinBAR.exe` as shown in Task Manager: the one-file launcher plus the actual app process (2 processes, one image). The dev host is a single `python.exe`.
² Adds every helper the host starts: the persistent PowerShell media helper, short-lived `adb.exe` / `nvidia-smi.exe`, and their console hosts.

**In Task Manager terms** (its CPU column is a percentage of *all* logical CPUs): expect about **4.1–4.4 % CPU** and **~73.8 MB private memory** for `WinBAR.exe` while streaming, dropping to about **2.1 % CPU** and **~72.2 MB** when no phone is connected. This PC has 8 logical CPUs (4 cores / 8 threads), so "33.1 % of one core" is 4.1 % of total capacity; on a 16-thread machine the same work reads as ~2.1 % in Task Manager.

full machine: Windows 11 (build 26300), Intel Core i5-11300H @ 3.10 GHz (4 cores / 8 logical processors), 15.8 GB RAM. The client connected to the host over the local network; the desktop was in normal use while the runs were sampled (system-wide busy 45–61 %).

## What the numbers mean

- **Streaming is the main cost, and it scales with frame rate.** Serving a frame cost the host process **31.6 ms of CPU** (≈ 34.5 ms including helpers) at 1600×720. Delivering 10.6 fps therefore keeps one core about one-third busy. Lowering the *Frame rate* slider is the direct lever: at 31.6 ms per frame, 6 fps would cost roughly ~19 % of one core and 4 fps ~13 % (extrapolated from the per-frame cost, not separately measured); the cost is mostly the scene render + JPEG encode per frame.
- **Hidden in the tray costs about the same as the visible window** (35.5 % vs 33.1 % — within run-to-run noise for a 60 s sample). The host keeps rendering and encoding frames for the phone while hidden; the Tk preview is only a tiny part of the cost.
- **Idle with no phone still uses ~17 % of one core.** With no client connected the host keeps re-rendering the scene at ~4 fps for the live preview and polling telemetry. That is the floor while the host is open.
- **Helpers add ~3 percentage points of one core and ~98 MB of working set:**

| Helper (connected, visible run) | CPU, % of one core | CPU seconds / 60 s | Processes seen / 60 s | Avg working set |
| --- | --- | --- | --- | --- |
| `winbar.exe` (launcher + app) | 33.10 % | 19.86 s | 2 | 113.0 MB |
| `nvidia-smi.exe` | 1.43 % | 0.86 s | 21 | 6.1 MB (transient) |
| `conhost.exe` | 1.02 % | 0.61 s | 41 | 8.9 MB |
| `adb.exe` | 0.55 % | 0.33 s | 19 | 0.1 MB (transient) |
| `powershell.exe` | 0.13 % | 0.08 s | 1 | **83.0 MB** |
| **Whole tree** | **36.23 %** | **21.73 s** | — | **211.1 MB** |

  The PowerShell helper is almost free on CPU but is the single largest helper by memory (~83 MB working set for the whole run). `nvidia-smi` is the most expensive helper on CPU, at ~1.43 % of one core for polling every ~2.5 s. If you do not need NVIDIA VRAM / temperature on the strip, this is the one helper worth slowing down; if RAM matters more than track title/artist, the media helper is the one to look at.

- **Memory detail (connected, visible):**

| | Avg working set | Max working set | Peak (lifetime) | Avg private bytes | Max private bytes |
| --- | --- | --- | --- | --- | --- |
| Host process | 113.1 MB | 117.6 MB | 133.3 MB | 73.8 MB | 77.9 MB |
| All helpers | 98.0 MB | 147.5 MB | — | 68.0 MB | 90.5 MB |
| Whole tree | 211.1 MB | 259.6 MB | — | 141.8 MB | 166.2 MB |

  Working set counts shared DLL pages and is what Task Manager's *Details* tab shows; private bytes are memory committed uniquely to the process. Task Manager's default *Processes* tab ("Memory") is the active private working set, which for this app sits around ~70–80 MB — not the 113.1 MB working set, and not the 211.1 MB tree total.
- **Threads / handles:** host averages 21 threads (max 25) and ~516 handles (max 535). The dev Python host is similar in CPU (33.9 %) with ~18 MB less working set (fewer bundled libraries than the frozen build: 95.4 MB vs 113.1 MB).
- **Startup (launch → first frame):**

| Scenario | `/health` ready | Client connected | First frame |
| --- | --- | --- | --- |
| Connected, window visible | 3.24 s | 3.56 s | 3.66 s |
| Connected, hidden in system tray | 3.76 s | 3.97 s | 4.28 s |
| No phone connected (idle) | 4.28 s | — | — |
| Dev host from source | 2.69 s | 3.64 s | 3.97 s |

  `WinBAR.exe` answers `/health` in **3.2–4.3 s** after launch (the one-file bootloader unpacks first); a client that already knows the host connects about 0.2–1 s later. The source/dev host answers in 2.7 s. Code, threads and steady-state memory are identical once running. (The first *connected-visible* attempt in an earlier session took 24 s to reconnect because the client had auto-discovered a throw-away profiling host on another port and had to fall back to UDP discovery — not a normal startup cost.)

## Method

- **Tool:** [`scripts/profile_host.py`](../scripts/profile_host.py) launches the host, waits for `GET /health`, waits for the client and the first streamed frame, warms up, then samples every 20 ms for 60 s and exits the host through its own tray **Quit** so it shuts down cleanly.
- **CPU:** `GetProcessTimes` kernel + user time per process (100 ns resolution), aggregated over the host process tree. "Mean % of one core" = CPU seconds ÷ wall seconds; `p95` / `max` come from sliding 1-second windows. "% of all CPUs" divides by the 8 logical processors.
- **Memory, threads, handles:** `GetProcessMemoryInfo` (`WorkingSetSize`, `PrivateUsage`, `PeakWorkingSetSize`), the Toolhelp process snapshot, and `GetProcessHandleCount`, summed over the processes alive at each 20 ms tick.
- **Process tree:** the launcher and app `WinBAR.exe` processes, plus helper images (`powershell.exe`, `adb.exe`, `nvidia-smi.exe`, `conhost.exe`) parented under them. Short-lived helpers are counted by reading their cumulative CPU time while they are alive — the sampler saw 19 `adb.exe` starts in 60 s (3 s polling) and 21 `nvidia-smi.exe` starts (~2.5 s polling). A helper that starts and exits entirely inside one 20 ms sampling gap could be missed, so helper CPU is a slight lower bound; the 20 ms cadence makes that unlikely for these processes.
- **Idle baseline:** the profiler creates a temporary `USERPROFILE` with its own `config.json`, uses a random unused TCP port and sets `WINBAR_NO_DISCOVERY=1` so the phone cannot find and auto-connect to the throw-away host over UDP 8766. The run aborts if any client appears; the result showed 0 clients for the whole window. Your own config and phone pairing were not modified.
- **Client:** the connected runs were measured with the Android 16 emulator (`sdk_gphone64_x86_64`, 2400×1080) running the WinBAR APK and streaming the Command Center over the LAN WebSocket. In these runs `dev-python-connected.json` was measured with `--python` against the same client; `idle-no-phone.json` runs in its own isolated profile.
- **Reproducibility:** run-to-run variation between the visible and tray runs is about ±1–2 percentage points of host CPU and ±1 MB of working set; helper polling dominates that spread (the Tk window itself is negligible). The desktop was in normal use (system-wide busy 45–61 %), which does not change per-process CPU time beyond scheduling noise. The idle run was sampled while the Android emulator was also running on the same PC, which accounts for its higher system-wide busy figure.

## Limitations

- **GPU load was not measured** (the scene is drawn with Pillow on the CPU and encoded to JPEG; the GPU is only used by the desktop compositor).
- **Network traffic was not measured.** Frames are JPEG-compressed 1600×720 images sent over the LAN to the client.
- **The phone's own CPU / battery use is out of scope** — this report covers the PC host only.
- **Only the Command Center scene was profiled.** Desktop Strip / Whole Desktop add desktop capture to the same pipeline; Media Wall depends on your poster images.
- **Connected runs used the Android 16 emulator.** No physical phone was connected during this measurement session; the in-app profiling script, frame count and helper polling are independent of the client's identity.
- **Mix of CPU and memory is per process image**, so two `WinBAR.exe` processes cannot be separated in the by-image view; aggregate host process metrics are launcher + app together.

## If you want to lower the footprint

These are suggestions, not changes made now:

1. **Lower the Frame rate slider** (4–24 fps). CPU is dominated by ~32 ms per frame, so 6 fps is roughly half the streaming CPU of 12 fps. JPEG quality changes only the encode tail.
2. **Pause rendering when no phone is connected** would drop idle CPU from ~17 % of one core to ~1–2 %. Today the preview keeps re-rendering at ~4 fps even with zero clients. Hiding to the tray does not currently save CPU; it could also skip preview work if desired.
3. **Slow the GPU poll or make it optional** — `nvidia-smi` every ~2.5 s costs ~1.43 % of one core plus transient memory; polling every 10 s would cut that to ~0.4 %.
4. **The media helper** costs almost no CPU but holds ~83 MB; if RAM is tight, starting it lazily only when the Media card needs metadata is the saving.

## Reproduce

```powershell
# from the project root, with nothing else listening on 8765
python scripts\profile_host.py --scenario connected-visible --duration 60 --json docs\profiling\connected-visible.json
python scripts\profile_host.py --scenario connected-tray --hide --duration 60 --json docs\profiling\connected-tray.json
python scripts\profile_host.py --scenario idle-no-phone --isolated --duration 60 --json docs\profiling\idle-no-phone.json
python scripts\profile_host.py --python --scenario dev-python-connected --duration 60 --json docs\profiling\dev-python-connected.json
```

Raw results: [`docs/profiling/connected-visible.json`](profiling/connected-visible.json), [`connected-tray.json`](profiling/connected-tray.json), [`idle-no-phone.json`](profiling/idle-no-phone.json), [`dev-python-connected.json`](profiling/dev-python-connected.json).
