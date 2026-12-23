"""Now-playing info and transport keys for the Command Center.

Track metadata comes from Windows' Global System Media Transport Controls
(GSMTC) — the same API behind the volume/media flyout — polled by one
long-running PowerShell 5.1 helper that prints a compact JSON line every ~1.2s.
Play / pause / next / previous are injected as standard Windows media keys, so
they work with any player (Spotify, browsers, Media Player, VLC, ...).
"""

from __future__ import annotations

import base64
import ctypes
import json
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field

IS_WINDOWS = sys.platform == "win32"

MEDIA_KEYS = {
    "next": 0xB0,
    "prev": 0xB1,
    "stop": 0xB2,
    "toggle": 0xB3,
}

_KEYEVENTF_EXTENDEDKEY = 0x0001
_KEYEVENTF_KEYUP = 0x0002


@dataclass
class MediaInfo:
    available: bool = False
    playing: bool = False
    title: str = ""
    artist: str = ""
    album: str = ""
    app: str = ""
    position: float = 0.0
    duration: float = 0.0
    fetched_at: float = field(default_factory=time.monotonic)
    error: str = ""

    def current_position(self, now_mono: float | None = None) -> float:
        elapsed = max(0.0, (now_mono if now_mono is not None else time.monotonic()) - self.fetched_at)
        position = self.position + (elapsed if self.playing else 0.0)
        if self.duration > 0:
            position = min(position, self.duration)
        return max(0.0, position)

    def progress(self, now_mono: float | None = None) -> float:
        if self.duration <= 0:
            return 0.0
        return max(0.0, min(1.0, self.current_position(now_mono) / self.duration))


def friendly_app(aumid: str) -> str:
    """Map a GSMTC SourceAppUserModelId to a short human name."""
    raw = str(aumid or "").strip()
    if not raw:
        return ""
    lowered = raw.lower()
    if "spotify" in lowered:
        return "Spotify"
    if "zunemusic" in lowered or "media.player" in lowered or "groove" in lowered:
        return "Media Player"
    if "edge" in lowered:
        return "Edge"
    if "chrome" in lowered:
        return "Chrome"
    if "firefox" in lowered:
        return "Firefox"
    if "vlc" in lowered:
        return "VLC"
    if "music.youtube" in lowered or "youtube" in lowered:
        return "YouTube"
    if "copilot" in lowered:
        return "Copilot"
    if "foobar" in lowered:
        return "foobar2000"
    if "aimp" in lowered:
        return "AIMP"
    if "musicbee" in lowered:
        return "MusicBee"
    # Strip a package suffix or ".exe" so "SpotifyAB.SpotifyMusic_...!Spotify" becomes readable.
    name = raw.split("!")[-1].split("\\")[-1].split("/")[-1]
    if name.lower().endswith(".exe"):
        name = name[:-4]
    if "_" in name and name.count("_") >= 2:
        name = name.split("_")[0]
    if "." in name:
        name = name.split(".")[-1]
    return name[:18] or "Media"


def format_time(seconds: float) -> str:
    total = int(max(0, round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def send_media_key(action: str) -> bool:
    """Inject a Windows media key (toggle/next/prev/stop)."""
    vk = MEDIA_KEYS.get(str(action))
    if vk is None or not IS_WINDOWS:
        return False
    try:
        user32 = ctypes.windll.user32
        scan = user32.MapVirtualKeyW(vk, 0)
        user32.keybd_event(vk, scan, _KEYEVENTF_EXTENDEDKEY, 0)
        time.sleep(0.02)
        user32.keybd_event(vk, scan, _KEYEVENTF_EXTENDEDKEY | _KEYEVENTF_KEYUP, 0)
        return True
    except Exception:  # noqa: BLE001
        return False


def parse_session_line(line: str) -> MediaInfo | None:
    """Parse one JSON line printed by the GSMTC helper."""
    try:
        data = json.loads(line)
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or not data.get("ok", False):
        return None
    if not data.get("has"):
        return MediaInfo(available=False, fetched_at=time.monotonic())
    try:
        position = float(data.get("pos") or 0.0)
        duration = float(data.get("dur") or 0.0)
    except (TypeError, ValueError):
        position, duration = 0.0, 0.0
    return MediaInfo(
        available=True,
        playing=str(data.get("status") or "") == "Playing",
        title=str(data.get("title") or "").strip()[:120],
        artist=str(data.get("artist") or "").strip()[:120],
        album=str(data.get("album") or "").strip()[:120],
        app=friendly_app(str(data.get("app") or "")),
        position=max(0.0, position),
        duration=max(0.0, duration),
        fetched_at=time.monotonic(),
        error=str(data.get("error") or "")[:120],
    )


_PS_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try {
  [void][Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
} catch {}
$mgr = $null
while ($null -eq $mgr) {
  try { $mgr = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync().GetAwaiter().GetResult() } catch { $mgr = $null }
  if ($null -eq $mgr) { Start-Sleep -Milliseconds 1500 }
}
while ($true) {
  $out = @{ ok = $true; has = $false }
  try {
    $sessions = @($mgr.GetSessions())
    $pick = $null
    foreach ($s in $sessions) {
      try { if ($s.GetPlaybackInfo().PlaybackStatus -eq 'Playing') { $pick = $s; break } } catch {}
    }
    if ($null -eq $pick) { try { $pick = $mgr.GetCurrentSession() } catch {} }
    if ($null -eq $pick -and $sessions.Count -gt 0) { $pick = $sessions[0] }
    if ($null -ne $pick) {
      $info = $pick.GetPlaybackInfo()
      $props = $pick.TryGetMediaPropertiesAsync().GetAwaiter().GetResult()
      $tl = $pick.GetTimelineProperties()
      $dur = 0.0
      try { $dur = ($tl.EndTime - $tl.StartTime).TotalSeconds } catch {}
      $out.has = $true
      $out.status = "$($info.PlaybackStatus)"
      $out.title = "$($props.Title)"
      $out.artist = "$($props.Artist)"
      $out.album = "$($props.AlbumTitle)"
      $out.app = "$($pick.SourceAppUserModelId)"
      try { $out.pos = [double]$tl.Position.TotalSeconds } catch { $out.pos = 0.0 }
      $out.dur = [double]$dur
    }
  } catch { $out.error = "$($_.Exception.Message)" }
  $json = ''
  try { $json = $out | ConvertTo-Json -Compress -Depth 3 } catch { $json = '{"ok":false}' }
  try { [Console]::Out.WriteLine($json); [Console]::Out.Flush() } catch {}
  Start-Sleep -Milliseconds 1100
}
"""


class MediaService:
    """Keeps the newest MediaInfo snapshot from a persistent PowerShell helper."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._info = MediaInfo()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._proc: subprocess.Popen | None = None

    def start(self) -> None:
        if not IS_WINDOWS or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="winbar-media", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        proc = self._proc
        if proc is not None:
            try:
                proc.terminate()
            except OSError:
                pass
        thread = self._thread
        if thread is not None:
            thread.join(timeout=2.0)
        self._thread = None
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass
        self._proc = None

    def snapshot(self) -> MediaInfo:
        with self._lock:
            info = self._info
            return MediaInfo(**{**info.__dict__, "fetched_at": info.fetched_at})

    def control(self, action: str) -> bool:
        return send_media_key(action)

    # ------------------------------------------------------------------ worker
    def _run(self) -> None:
        encoded = base64.b64encode(_PS_SCRIPT.encode("utf-16-le")).decode("ascii")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        while not self._stop.is_set():
            proc: subprocess.Popen | None = None
            try:
                proc = subprocess.Popen(
                    [
                        "powershell.exe",
                        "-NoProfile",
                        "-NonInteractive",
                        "-ExecutionPolicy",
                        "Bypass",
                        "-EncodedCommand",
                        encoded,
                    ],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                    creationflags=flags,
                )
                self._proc = proc
                assert proc.stdout is not None
                for line in proc.stdout:
                    if self._stop.is_set():
                        break
                    line = line.strip()
                    if not line.startswith("{"):
                        continue
                    info = parse_session_line(line)
                    if info is not None:
                        with self._lock:
                            self._info = info
            except (OSError, ValueError):
                pass
            finally:
                if proc is not None:
                    try:
                        proc.terminate()
                    except OSError:
                        pass
                    self._proc = None
                if not self._stop.is_set():
                    self._stop.wait(2.0)
