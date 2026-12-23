# WinBAR — turn a Galaxy M31 into a live strip display

<p align="center">
  <img src="docs/branding/winbar-banner.png" alt="WinBAR — phone strip display logo" width="760">
</p>

WinBAR is a two-part app that turns a Samsung Galaxy M31 (or any Android phone) lying in landscape into a stretched bar / long-strip secondary display under your monitor.

- **WinBAR host (PC)** renders a wide dashboard at the phone's native landscape aspect, streams it as live JPEG frames, and controls everything from a custom Tkinter GUI.
- **WinBAR M31 (Android)** is a tiny plain-Java app (≈80 KB APK, zero libraries) that shows the stream edge-to-edge, remembers your PC, and can forward touches back to the Windows desktop.
- They talk over **Wi-Fi** (direct LAN WebSocket + UDP discovery) or **USB** (`adb reverse`, no Wi-Fi needed).

![WinBAR host on Windows with a live display connected](docs/screenshots/pc-host.png)

> The host and phone screenshots in this README were captured with the WinBAR build running against the Android 16 emulator (`sdk_gphone64_x86_64`, 2400×1080) over the LAN WebSocket: the host renders 1600×720 frames for that device. On a real Galaxy M31 the camera cutout leaves 2257×1080 of usable width, so the host renders 1600×766 frames instead; the app UI and stream are the same.

---

## Scenes

| **Command Center** | Media Wall |
| --- | --- |
| ![Command Center](docs/screenshots/scene-command-center.png) | ![Media Wall](docs/screenshots/scene-media-wall.png) |
| Three columns: clock + live weather (top left) and CPU / MEM / GPU 1 / GPU 2 load (bottom left); six configurable app-launch buttons (middle); now-playing media, master volume and Windows Copilot controls (right). Every button is tappable on the phone. | Rounded poster cards with auto-scroll. Uses six built-in procedural posters or the first 12 images (`.jpg .jpeg .png .webp .bmp`) from a folder you choose. |
| **Desktop Strip** | **Whole Desktop** |
| ![Desktop Strip](docs/screenshots/scene-desktop-strip.png) | ![Whole Desktop](docs/screenshots/scene-whole-desktop.png) |
| Live crop of a band of your primary desktop matching the phone's aspect ratio, with Pan horizontally / Pan vertically sliders. | Live capture of the whole primary desktop, stretched to fill the strip. |

The output resolution follows the **phone's reported landscape aspect**. The M31 reports its actual usable content size (2257×1080, inset by the camera cutout on the left), so frames are rendered at about 1600×766; a 2400×1080 phone gets 1600×720. Frame rate (4–24 fps) and JPEG quality (45–95) are adjustable live.

---

## What you need

- **PC:** Windows 10/11. Either run the ready-made **`dist\WinBAR.exe`** (no Python needed — single file, runs in the system tray) or run from source with Python 3.10+ (tested on 3.12) with Tkinter, using the packages in `pc/requirements.txt` (`fastapi`, `uvicorn`, `pillow`); `Start WinBAR.bat` installs them automatically if missing. Windows is required for touch passthrough, desktop capture, the system tray, and the Win32 CPU / memory / battery telemetry.
- **Phone:** Galaxy M31 (or any Android 8.0+ phone) on the same Wi-Fi network, or connected by USB with USB debugging enabled.
- **Optional:** Android platform-tools (`adb`) on `PATH`, or under `ANDROID_HOME` / `ANDROID_SDK_ROOT` / `%LOCALAPPDATA%\Android\Sdk`, for one-click USB linking from the PC app.
- **Ready-made builds:** [`dist\WinBAR.exe`](dist/WinBAR.exe) (Windows host) and [`dist/WinBAR-M31-debug.apk`](dist/WinBAR-M31-debug.apk) (Android app).

---

## Quick start

### 1. Start the PC host

Double-click **`dist\WinBAR.exe`** — the standalone Windows executable (no console window, no Python install needed). It opens the host window and puts the WinBAR icon in the system tray. The first launch may show a Windows Firewall prompt for *WinBAR.exe*; allow it on your network so the phone can connect.

Alternatively, run from source: double-click **`Start WinBAR.bat`** or run

```powershell
python pc\run_host.py
```

On first run the host creates `%USERPROFILE%\.winbar\config.json` with a random **4-digit pairing code** and starts the WebSocket server on TCP `8765` and the Wi-Fi discovery responder on UDP `8766`.

If Windows Firewall asks, allow Python (or WinBAR.exe) on your network (needed for Wi-Fi connections and discovery).

#### Minimising to the system tray

The host keeps running and streaming while it is tucked away in the tray:

- **Minimise** the window or click its **X** — the window disappears and a one-time notification says WinBAR is still running. Your M31 keeps receiving frames.
- **Left-click the tray icon** (or right-click → **Open WinBAR**) to bring the window back.
- **Right-click → Quit WinBAR** to really exit. (If the tray icon is ever unavailable, the X button closes the app as usual.)
- Because the host runs as a single instance, starting `WinBAR.exe` again while it is in the tray shows a message that port 8765 is already in use — check the tray instead.
- In the windowed executable, `stdout` / `stderr` are written to `%USERPROFILE%\.winbar\host.log` instead of a console.

### 2. Install the Android app

With USB debugging on and the phone plugged in:

```powershell
adb install -r dist\WinBAR-M31-debug.apk
```

Or copy `dist\WinBAR-M31-debug.apk` to the phone (e.g. via USB storage or a file transfer) and open it on the device, allowing "install unknown apps" for the file manager. The launcher icon is called **WinBAR**.

### 3. Connect

#### Over Wi-Fi

1. Put the M31 on the **same Wi-Fi network** as the PC (a phone hotspot with the PC joined also works).
2. Open WinBAR on the phone. It starts in landscape and scans for the PC.
   - If the PC is found, it appears under **FOUND** and its address is filled in automatically.
   - Otherwise type the **PC address** shown in the PC app (e.g. `192.168.1.24`), keep port `8765`, and enter the **4-digit pairing code**.
3. Tap **CONNECT**. The card switches to *LIVE CONNECTION*, then hides itself after a second and the dashboard fills the screen edge to edge.

#### Over USB (no Wi-Fi needed)

1. On the M31 enable **Developer options → USB debugging**, plug it into the PC and accept the RSA prompt.
2. In the PC app's **Connect your M31** card, click **Link over USB**. This runs `adb reverse tcp:8765 tcp:8765` and opens WinBAR on the phone. The log shows *USB link active on port 8765*.
3. On the phone the address is switched to `127.0.0.1:8765` and the pairing-code field is focused. Type the **4-digit pairing code** from the PC app and press the keyboard's ✓ (or tap **CONNECT**).

> `adb reverse` does not survive unplugging the cable, rebooting the phone, or restarting adb. If the stream stops, click **Link over USB** again and reconnect (the app retries automatically once the port is back).

---

## Using it on the phone

| Pairing screen | Live Command Center | Live Media Wall | Connected controls |
| --- | --- | --- | --- |
| ![Pairing screen](docs/screenshots/android-pairing.png) | ![Command Center on the phone](docs/screenshots/android-command-center.png) | ![Media Wall on the phone](docs/screenshots/android-media-wall.png) | ![Connected controls](docs/screenshots/android-controls.png) |

- **Landscape, edge to edge:** the app locks to sensor landscape, hides the status and navigation bars, and keeps the screen awake while open. It never letterboxes the frame.
- **Controls:** while connected, **tap the screen once** outside the Command Center buttons to open the controls card. Use **HIDE CONTROLS** to return to the stream, or **DISCONNECT** to go back to the pairing form.
- **Command Center buttons:** tapping an app tile, media button, volume control or Copilot button on the strip sends a small `tap` message to the PC and triggers that action directly — no touch passthrough needed. The volume bar can also be dragged.
- **Back button:** closes the controls card when it is open, or opens it when you are viewing the stream. With the pairing form open and not connected, Back exits the app.
- **Touch passthrough ON:** taps outside hotspots and drags go to the PC (taps on Command Center buttons still act as shortcuts). **Two-finger tap** on the phone, or the **Back** button, reopens the controls; **HIDE CONTROLS**, **DISCONNECT**, **Back** and the system **Back gesture/button** all keep working.
- **Reconnects:** after a successful connection the phone stores host, port, pairing code and `auto_connect`. On the next launch it connects by itself; if the PC goes away it shows *Connection lost — reconnecting…* and retries about every two seconds. **DISCONNECT** clears auto-connect.
- **Wrong code / errors:** the host rejects a bad or missing pairing code with HTTP 403 and the phone shows *"Wrong pairing code. Check the 4-digit code shown in the PC app."* Unreachable hosts, timeouts and refused connections each get a plain-language message on the card.
- **USB MODE button:** fills in `127.0.0.1:8765`. If a 4-digit code is already entered it connects immediately; otherwise it focuses the code field.
- **Keyboard in landscape:** the form scrolls itself above the on-screen keyboard, so fields and CONNECT stay visible.

---

## Command Center (what's on the strip)

The default scene is a three-column control panel built to sit under your monitor:

| Column | Top | Bottom |
| --- | --- | --- |
| **Left** | Big local clock, date, live `LIVE · WI-FI` pill and current weather: temperature, condition, place, high / low and "feels like". Weather comes from Open-Meteo (no API key); with an empty place it locates you by IP (`ip-api.com`), or set a city in the PC app. | **PC load:** CPU %, memory % (used / total GB), GPU 1 and GPU 2 utilisation with short adapter names, plus NVIDIA memory and temperature when `nvidia-smi` is available. |
| **Middle** | Two rows of three big **app buttons**. Each tile shows an icon, the label and the target. Tap to open an app, file, folder, URL or Windows setting on the PC. Configure all six in the PC app under **Edit 6 app buttons…**. | |
| **Right** | **Now playing:** current track title, artist, player app, live progress bar and previous / play-pause / next buttons (GSMTC metadata + standard Windows media keys). Shows "Nothing playing" when no session is active. | **Volume** (mute, −, + and a tappable / draggable slider for the default playback device), then **Copilot**: **Ask Copilot** (opens / focuses the Windows Copilot app), **New chat** (presses Copilot's New control) and **Voice** (starts a Copilot voice chat / Windows voice typing). |

Every tap gives quick feedback: the pressed control lights up and a short toast appears above the app grid. Weather refreshes every 15 minutes in the background; GPU, volume and media refresh several times a second without blocking the render loop.

**App button targets** accept anything Windows can open from *Run*: `explorer.exe`, `chrome.exe`, `notepad.exe`, `calc.exe`, `wt.exe`, `https://www.youtube.com`, `ms-settings:`, a quoted path with arguments such as `"C:\Program Files\VideoLAN\VLC\vlc.exe"`, or a file / folder path. Use **Browse…** in the editor to pick an executable or script.

> Copilot controls need the built-in Windows Copilot app (`ms-copilot:`). If Windows has replaced Copilot with the Edge sidebar / web app on your build, **Ask Copilot** still opens it via the protocol; **Voice** falls back to Windows voice typing (`Win+H`).

---

## Touch passthrough (Windows only)

Turn on **Touch passthrough** in the PC app's *Touch & session* card. The phone shows a short confirmation toast.

- Single **taps**, **press-and-drag** and releases on the phone are forwarded over the WebSocket and replayed on the PC with Win32 `SendInput` (mouse down / move / up).
- Coordinates are mapped through what the phone is actually showing: whole-screen scenes map the full primary display; **Desktop Strip** maps into the cropped band selected by the pan sliders.
- Touch passthrough moves the real PC cursor — only enable it when you want taps on the phone to control the PC.
- It works on the normal interactive desktop. It cannot operate the lock screen, UAC secure prompts or Ctrl+Alt+Del.
- Two-finger taps are detected on the phone and only reopen the controls; they are not sent to the PC.
- **Hotspot taps are separate from touch passthrough.** The host sends the Command Center button rectangles as normalized hotspots; the phone checks each tap locally. A tap on a hotspot sends `{"type":"tap","id":…}`, which is handled even while touch passthrough is off. A tap outside hotspots with touch off opens the controls overlay; with touch on it is forwarded as a normal touch.

---

## PC host reference

- **Scenes:** click a card in the left sidebar. Scene-specific options appear below the cards (Command Center: **Weather place** + **Edit 6 app buttons…**; Media Wall: folder picker, Samples, Auto-scroll poster cards; Desktop scenes: Pan horizontally / Pan vertically).
- **Stream to M31:** FPS and JPEG quality sliders, with the output resolution and aspect shown underneath.
- **Live preview:** the exact frame being sent, refreshed live.
- **Connect your M31:** Wi-Fi address with a **Copy** button, pairing code, ADB device status and **Link over USB**.
- **Touch & session:** touch toggle, live client stats and a running event log.
- **System tray:** the icon lives in the Windows notification area. Closing or minimising the window hides it while the server and stream keep running; left-click reopens it, right-click offers **Open WinBAR** / **Quit WinBAR**. A single-instance check refuses to start a second copy on the same port.
- **Resource use:** a 60-second measurement of `WinBAR.exe` streaming the Command Center to a connected display (12 fps setting, ~10.6 fps delivered, 1600×720 frames) used **33.1 % of one CPU core (4.1 % of all 8 logical CPUs)** and **113.1 MB working set** (~74 MB private bytes) for the host process; **36.2 % of one core** and **211 MB working set** including its PowerShell media helper and short-lived `adb` / `nvidia-smi` helpers. With no phone connected it settles to **16.6 % of one core** and **110.5 MB**. Full numbers, methodology and ideas for lowering it are in [`docs/PROFILING.md`](docs/PROFILING.md).
- **Multiple phones:** the host tracks each connected client separately and streams the same scene to every phone. The frame size follows the first connected phone's reported usable aspect (the M31's 2257×1080 content area gives 1600×766); the card is written for one M31.

### Configuration file

`%USERPROFILE%\.winbar\config.json` is created on first run and saved whenever you change a setting:

```json
{
  "scene": "command",
  "fps": 12,
  "quality": 78,
  "output_width": 1600,
  "port": 8765,
  "pin": "4821",
  "touch_enabled": false,
  "media_folder": "",
  "media_scroll": true,
  "pan_x": 0.5,
  "pan_y": 0.5,
  "apps": [
    {"label": "Explorer", "target": "explorer.exe"},
    {"label": "Chrome", "target": "chrome.exe"},
    {"label": "YouTube", "target": "https://www.youtube.com"},
    {"label": "Notepad", "target": "notepad.exe"},
    {"label": "Calculator", "target": "calc.exe"},
    {"label": "Terminal", "target": "wt.exe"}
  ],
  "weather_place": ""
}
```

- Delete the file (or edit `pin`) to get a new pairing code. `output_width` is the preferred width; the height always follows the connected phone's aspect (1600 is used as the fallback when no phone is connected).
- `media_folder` is the folder of posters for Media Wall; leave it empty to use the built-in samples.
- `apps` holds the six Command Center shortcut slots (`label` up to 20 characters, `target` up to 300). `weather_place` (up to 80 characters) pins the weather to a city or region; leave it empty to detect the location from your public IP.

### Protocol (for tinkerers)

- `GET http://<pc>:8765/health` → `{"ok": true, "clients": n, "frames": n}`.
- `ws://<pc>:8765/ws?pin=<4 digits>&name=<phone>&w=<px>&h=<px>&app=<version>` — the handshake returns HTTP 403 when the PIN is wrong. `w` / `h` are the phone's real laid-out content size, which can be smaller than the panel because of the camera cutout.
- Server → phone: a text `welcome` message, a text `touch_mode` message (`{"type":"touch_mode","enabled":true|false}`), a text `hotspots` message (`{"type":"hotspots","items":[{"id":"app:0","x":0.30,"y":0.02,"w":0.13,"h":0.30}, …]}`), then binary JPEG frames (newest frame wins; old frames are skipped). Hotspots use normalized 0..1 frame coordinates, are re-sent only when they change, and are sent again to every newly connected phone. Non-interactive scenes send an empty list.
- Phone → server: `hello` (device / model / Android version / size / link), `touch` (`{"type":"touch","action":"tap"|"down"|"move"|"up","x":0..1,"y":0..1}` — forwarded only while touch mode is on), and `tap` (`{"type":"tap","id":"app:1"|"media:toggle"|"vol:slider"|"copilot:open"|…,"x":0..1,"y":0..1}` — always accepted). Hotspot ids: `app:0`..`app:5`, `media:prev|toggle|next`, `vol:mute|down|up|slider`, `copilot:open|new|voice`. For `vol:slider`, `x` is converted to a level with `(x - rect.x) / rect.w`.
- UDP `8766`: the phone broadcasts `{"service":"winbar","type":"discover","v":1}`; the PC answers with the host name, IP, port and version.

---

## Branding

The WinBAR name, icon and wordmark follow the brand sheet in [`docs/branding/winbar-brand-sheet.png`](docs/branding/winbar-brand-sheet.png):

- **App icon** — a cyan → blue → purple gradient rounded tile holding the phone-and-bar glyph (Windows logo, clock, cloud, music note and signal bars). It is used for `dist\WinBAR.exe`, `dist\WinBAR-M31-debug.apk` and the Android adaptive icon.
- **Full logo** — the gradient glyph, a thin divider and the **WinBAR** wordmark (`Win` in white, `BAR` in the brand gradient), shown above and in [`docs/branding/winbar-banner.png`](docs/branding/winbar-banner.png).
- **Tray icon** — a white outline phone-and-bar glyph on a transparent background for the Windows notification area.

Every asset is drawn procedurally by [`scripts/make_icon.py`](scripts/make_icon.py) with Pillow and the Poppins Bold typeface (SIL Open Font License, [`scripts/fonts/OFL.txt`](scripts/fonts/OFL.txt)); re-run the script after changing the artwork and rebuild the exe/APK. The host UI, Android idle screen and Media Wall draw the same mark from the bundled PNG/vector code (`pc/winbar/assets/`, `BrandMark.java`, `scenes.py`).

---

## Project layout

```text
WinBAR/
├─ Start WinBAR.bat          Launcher for the PC host from source (installs missing packages)
├─ WinBAR.spec               PyInstaller spec for the Windows executable
├─ dist/
│  ├─ WinBAR.exe             Standalone Windows host (windowed, system tray)
│  └─ WinBAR-M31-debug.apk   Installable Android build
├─ pc/
│  ├─ run_host.py               Entry point: python pc\run_host.py
│  ├─ requirements.txt          fastapi, uvicorn, pillow
│  ├─ requirements-dev.txt      host dependencies + pytest
│  ├─ requirements-build.txt    pyinstaller (only needed to rebuild the exe)
│  ├─ winbar/
│  │  ├─ app.py                 Tkinter GUI (custom canvas widgets, preview, tray integration)
│  │  ├─ tray.py                Win32 notification-area icon + Open/Quit menu (pure ctypes)
│  │  ├─ assets/                winbar.ico, winbar-tray.ico, winbar-64/256/512.png, winbar-logo.png
│  │  ├─ server.py              FastAPI/uvicorn WebSocket server + UDP discovery responder
│  │  ├─ hub.py                 Connected clients, frame fan-out, events
│  │  ├─ scenes.py              Command Center, Desktop Strip, Whole Desktop, error frames
│  │  ├─ media_scene.py         Media Wall poster loader + procedural sample posters
│  │  ├─ capture.py             Desktop screenshot + aspect crop / stretch
│  │  ├─ input_control.py       Touch mapping + Win32 SendInput replay
│  │  ├─ app_launcher.py        Opens Command Center shortcut targets (ShellExecute)
│  │  ├─ weather.py             Open-Meteo forecast + IP location, 15 min cache
│  │  ├─ gpu_monitor.py         DXGI adapters + PDH GPU Engine counters + nvidia-smi
│  │  ├─ media_bridge.py        GSMTC now-playing poller + media key injection
│  │  ├─ audio_control.py       Core Audio master volume get / set / mute
│  │  ├─ copilot.py             Windows Copilot open / new chat / voice (UIA + keys)
│  │  ├─ adb.py                 adb device detection, adb reverse, launch app
│  │  ├─ system_info.py         Win32 CPU / memory / battery telemetry
│  │  ├─ netutil.py, fontutil.py, config.py
│  └─ tests/                    48 pytest tests (config, services, scenes, protocol, discovery, hotspots…)
├─ packaging/
│  └─ version_info.txt          Windows version resource embedded in WinBAR.exe
├─ android/
│  ├─ gradlew.bat, gradlew      Gradle 8.11.1 wrapper
│  └─ app/src/main/java/com/winbar/m31/
│     ├─ MainActivity.java      Lifecycle, connect/reconnect, frame decode, hotspots, controls overlay
│     ├─ SetupOverlay.java      Pairing + connected controls UI, all built in code
│     ├─ DisplayView.java       Edge-to-edge frame painting, idle dashboard, touch & hotspot handling
│     ├─ BrandMark.java         Canvas drawing of the WinBAR icon tile used by the app UI
│     ├─ WsClient.java          Dependency-free RFC 6455 WebSocket client
│     ├─ DiscoveryClient.java   UDP discovery broadcast/listener
│     └─ Ui.java                Colors, typefaces, dp helper
├─ scripts/
│  ├─ render_previews.py        Regenerates docs/screenshots/scene-*.png (synthetic desktop)
│  ├─ make_icon.py              Draws the WinBAR app icon, tray icon, full logo and Android icon
│  ├─ fonts/                    Poppins-Bold.ttf + OFL.txt (used for the wordmark)
│  ├─ build_exe.py              Builds dist\WinBAR.exe with PyInstaller
│  └─ profile_host.py           Measures CPU / memory of the running host (JSON + summary)
└─ docs/
   ├─ PROFILING.md              CPU & memory profiling report
   ├─ branding/                 WinBAR logo, app icon, tray icon and brand sheet
   ├─ profiling/                Raw JSON results for each profiled scenario
   └─ screenshots/              Images used in this README
```

---

## Building from source

### Android APK

Requirements: JDK 17 or newer (verified with the JDK bundled with Android Studio), Android SDK with **Platform 35** and **Build-Tools 35.0.0**. Point Gradle at your SDK with the `ANDROID_HOME` environment variable or an `android/local.properties` file containing `sdk.dir=...`.

```powershell
cd android
.\gradlew.bat assembleDebug
```

The first build downloads Gradle 8.11.1 and the Android Gradle Plugin (8.7.3) plus its dependencies. The APK is written to `android\app\build\outputs\apk\debug\app-debug.apk`; copy it over `dist\WinBAR-M31-debug.apk` if you want to refresh the shipped build. `.\gradlew.bat assembleRelease` produces a debug-signed release build (the MVP ships as a debug-signed APK; add your own keystore in `app/build.gradle` for a store build).

The Android client has **no third-party dependencies** — no AndroidX, no OkHttp, no layout XML. Everything is framework Java: a raw WebSocket client on `java.net.Socket`, UDP discovery on `DatagramSocket`, and views built in code.

### PC host

```powershell
python -m pip install -r pc\requirements.txt
python pc\run_host.py
```

### Windows executable

```powershell
python -m pip install -r pc\requirements.txt -r pc\requirements-build.txt
python scripts\make_icon.py      # only needed if you change the icon artwork
python scripts\build_exe.py      # -> dist\WinBAR.exe (~33 MB)
```

`WinBAR.spec` bundles the `winbar` package, the tray/window icon and the version resource into one windowed executable (no console window, no Python needed on the target PC). The PyInstaller build takes about a minute. Startup takes about 3–4 s (the source host answers in ~2.7 s) because the one-file bootloader unpacks into `%TEMP%` first; runtime output goes to `%USERPROFILE%\.winbar\host.log`.

### Tests, previews and profiling

```powershell
python -m pytest pc\tests -q          # 48 tests
python scripts\render_previews.py     # regenerate the four scene preview images

# CPU / memory measurements (see docs\PROFILING.md); phone on Wi-Fi for connected runs
python scripts\profile_host.py --scenario connected-visible --duration 60 --json docs\profiling\connected-visible.json
python scripts\profile_host.py --scenario connected-tray --hide --duration 60 --json docs\profiling\connected-tray.json
# idle baseline (temporary profile, random port, discovery disabled - the phone is not needed)
python scripts\profile_host.py --scenario idle-no-phone --isolated --duration 60 --json docs\profiling\idle-no-phone.json
```

The host test suite runs entirely offline (it uses a temporary `~/.winbar` and a fake desktop grab) and covers config loading/sanitizing (including app slots and weather place), all four scene renderers, Command Center hotspots, the weather / GPU / media / volume / Copilot helpers and app-launcher target parsing, Media Wall folder loading and sample fallback, desktop crop/mirror geometry, capture-error frames, touch coordinate mapping, WebSocket PIN rejection with 403, welcome / `touch_mode` / `hotspots` / frame ordering, hotspot change broadcasts, `tap` forwarding, touch gating, UDP discovery, health endpoint and port-in-use reporting. It does not drive the Tk GUI or the Android app.

---

## Verification status

Verified on Windows 11 with the **WinBAR** builds and an Android 16 emulator (`sdk_gphone64_x86_64`, 2400×1080) acting as the display, plus the host unit tests:

- **APK build and install:** `android\gradlew.bat assembleDebug` (JDK 21, offline) builds `dist\WinBAR-M31-debug.apk` (≈80 KB); the APK installs and launches on the emulator as **WinBAR** with the new adaptive icon and pairing card.
- **Streaming and scenes:** the app connects automatically using the saved host / port / pairing code, reports its 2400×1080 content size, and the host renders **1600×720** Command Center frames at 12 fps / JPEG 78 (about 10.6 fps actually delivered). The stream fills the screen edge to edge; a host scene change to **Media Wall** renders the poster strip, and the connected **controls card** opens by tapping the strip and closes with the system **Back** button. The four README phone screenshots and the PC host screenshot were recaptured from this build.
- **Windows executable and tray:** `dist\WinBAR.exe` (33.5 MB, windowed PyInstaller build) answers `/health` ~3.2–4.3 s after launch, shows the WinBAR window icon and tray icon, and registers Windows Firewall allow rules for TCP 8765 / UDP 8766. With a display connected, closing the window with **X** hides it to the tray while frames keep flowing; the tray **Open WinBAR** command restores the window; the tray **Quit WinBAR** command exits cleanly with no leftover processes.
- **CPU / memory profile:** four fresh 60-second runs of the final executable and the dev host (`docs/PROFILING.md`): connected and shown = **33.1 %** of one core / **113.1 MB** working set for the host process (36.2 % / 211 MB including helpers); hidden in tray = 35.5 % / 112.9 MB; no client connected = 16.6 % / 110.5 MB; the Python dev host uses 33.9 % and ~18 MB less RAM.
- **Host unit tests:** 48 passed.

Earlier development rounds verified the same app code (before the rebrand) end-to-end on a **real Samsung Galaxy M31** (SM-M315F, Android 12 / API 31) over Wi-Fi: 2257×1080 usable content size → 1600×766 frames, live Command Center hotspots and toasts, controls overlay, Wi-Fi UDP auto-discovery, and the tray behaviour. The Android emulator was also used earlier to check USB `adb reverse` + `127.0.0.1:8765`, the pairing form, **USB MODE**, **SCAN WI-FI**, keyboard-in-landscape scrolling, wrong pairing code → HTTP 403, touch passthrough mapping, **Link over USB** and the FPS slider.

Not verified in this round:

- **The physical Galaxy M31 with the WinBAR-branded build.** The phone was offline during this session, so the new package (`com.winbar.m31`) was not installed on it; the M31-specific size, hot-spot tap and Wi-Fi discovery checks above were done before the rebrand with otherwise unchanged streaming and input code.
- **Live media metadata.** No media session was active while testing, so the "Now playing" card was only seen idle (the GSMTC poller and media-key injection are unit-tested).
- **Hotspot and Copilot button taps from a phone in this round.** The hotspot rectangles, button ids, `tap` forwarding and Copilot helpers are covered by unit tests; tapping Command Center controls (including Ask Copilot / New chat) was last exercised on the physical phone before the rebrand. In this round a non-hotspot tap on the emulator opened the controls card.
- **Touch passthrough in this round.** Coordinate mapping and `SendInput` replay are unit-tested; passthrough was verified on the emulator before the rebrand and was not re-run here.

---

## Limitations and notes

- **Local-network trust:** the stream is plain `ws://` with no TLS and uses a 4-digit pairing code. That is fine on a home LAN or over USB, but don't expose ports 8765/8766 to the internet. The PIN only gates the WebSocket handshake; anyone on your network who knows it can view the strip (not control the PC unless touch passthrough is on).
- **Debug-signed APK:** fine for sideloading; Android will warn about installing from an unknown source. Not set up for Play Store distribution.
- **Windows-only extras:** touch passthrough and desktop telemetry target Windows. Desktop capture uses Pillow's `ImageGrab` and shows an explanatory frame on the phone if the screen is locked or a secure prompt is up.
- **Desktop scenes are live mirrors:** if the WinBAR window (or the phone's mirror preview) is on the captured desktop, it appears in the strip — that "infinite mirror" is expected.
- **Primary display only:** desktop scenes capture the primary monitor as one image, then crop (Desktop Strip) or stretch (Whole Desktop).
- **IPv6 hosts:** enter an IPv4 address or hostname; IPv6 literals are rejected by the address validation.
- **No audio, no keyboard input from the phone:** only video frames and optional touch/mouse input are supported.

---

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Phone cannot reach the PC on Wi-Fi | Same network? Windows Firewall allowing Python on private networks (TCP 8765 and UDP 8766)? Try the IP address shown in the PC app; some routers isolate Wi-Fi clients (guest networks / AP isolation). |
| "Could not reach …:8765" over USB | Click **Link over USB** in the PC app again (runs `adb reverse`), keep USB debugging authorized, and make sure the phone is set to **USB MODE** (`127.0.0.1`). |
| "Wrong pairing code" | Use the 4-digit **PAIRING CODE** shown in the PC app's Connect card; the code is stored in `%USERPROFILE%\.winbar\config.json` and persists between runs. |
| PC app exits saying port 8765 is already in use | Another WinBAR or app is using the port. Close it, or change `"port"` in `config.json` and use the same port on the phone. |
| `Link over USB` says adb not found | Install Android platform-tools and put `adb` on `PATH`, or set `ANDROID_HOME` / `ANDROID_SDK_ROOT` (or install to `%LOCALAPPDATA%\Android\Sdk`). |
| Phone shows "Desktop capture unavailable" | The desktop is locked, on a UAC/secure prompt, or capture was denied — switch to Command Center / Media Wall until the desktop is available again. |
| Stream freezes after locking the phone/PC | On the phone, tap the screen → **DISCONNECT** → **CONNECT**; on USB click **Link over USB** first. |
| `gradlew.bat` cannot download Gradle | The wrapper needs internet access to `services.gradle.org` the first time, or an existing Gradle 8.11.1 distribution in `~/.gradle/wrapper/dists`. |
