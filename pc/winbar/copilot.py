"""Controls for the Windows built-in Copilot app.

Uses the ``ms-copilot:`` protocol to open / focus the app and UI Automation
(through a short PowerShell helper) to press its real "New" and "Start a new
voice chat" controls. Keyboard fallbacks (Ctrl+N, Win+H) are used if the
accessibility tree is unavailable. Every action runs off the Tk thread.
"""

from __future__ import annotations

import base64
import json
import subprocess
import sys
import threading
from typing import Callable

IS_WINDOWS = sys.platform == "win32"

ACTION_LABELS = {
    "open": "Opening Copilot…",
    "new": "New Copilot chat…",
    "voice": "Starting Copilot voice…",
}

_PS_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$action = '__ACTION__'
Add-Type -AssemblyName UIAutomationClient
Add-Type -AssemblyName UIAutomationTypes
Add-Type @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class CopilotNative {
  public delegate bool EnumProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool EnumChildWindows(IntPtr parent, EnumProc cb, IntPtr lParam);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetWindowText(IntPtr hWnd, StringBuilder sb, int max);
  [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr hWnd, StringBuilder sb, int max);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr hWnd, int cmd);
  [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
  [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool attach);
  [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hWnd);
  [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
  [DllImport("shell32.dll", CharSet=CharSet.Unicode)] public static extern IntPtr ShellExecute(IntPtr hwnd, string op, string file, string args, string dir, int show);
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
  public static IntPtr FindCopilot() {
    IntPtr found = IntPtr.Zero;
    EnumWindows((h, l) => {
      var t = new StringBuilder(128); GetWindowText(h, t, 128);
      var c = new StringBuilder(128); GetClassName(h, c, 128);
      string title = t.ToString(); string cls = c.ToString();
      if (cls == "Chrome_WidgetWin_1" && title.StartsWith("Copilot")) { found = h; return false; }
      if (cls.IndexOf("Copilot", StringComparison.OrdinalIgnoreCase) >= 0) { found = h; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static IntPtr FindRenderChild(IntPtr parent) {
    IntPtr found = IntPtr.Zero;
    EnumChildWindows(parent, (h, l) => {
      var c = new StringBuilder(128); GetClassName(h, c, 128);
      if (c.ToString() == "Chrome_RenderWidgetHostHWND") { found = h; return false; }
      return true;
    }, IntPtr.Zero);
    return found;
  }
  public static bool Focus(IntPtr hwnd) {
    ShowWindow(hwnd, 9);
    IntPtr fg = GetForegroundWindow();
    uint pid; uint fgThread = GetWindowThreadProcessId(fg, out pid);
    uint cur = GetCurrentThreadId();
    AttachThreadInput(cur, fgThread, true);
    BringWindowToTop(hwnd);
    SetForegroundWindow(hwnd);
    AttachThreadInput(cur, fgThread, false);
    return GetForegroundWindow() == hwnd;
  }
  public static void Keys(byte[] vks) {
    foreach (var vk in vks) keybd_event(vk, 0, 0, UIntPtr.Zero);
    Array.Reverse(vks);
    foreach (var vk in vks) keybd_event(vk, 0, 2, UIntPtr.Zero);
  }
}
"@
function Result($ok, $msg) {
  $o = @{ ok = $ok; msg = "$msg" }
  Write-Output ($o | ConvertTo-Json -Compress)
  exit 0
}
try {
  $h = [CopilotNative]::FindCopilot()
  if ($h -eq [IntPtr]::Zero) {
    [void][CopilotNative]::ShellExecute([IntPtr]::Zero, "open", "ms-copilot:", $null, $null, 1)
    for ($i = 0; $i -lt 24 -and $h -eq [IntPtr]::Zero; $i++) {
      Start-Sleep -Milliseconds 250
      $h = [CopilotNative]::FindCopilot()
    }
  }
  if ($h -eq [IntPtr]::Zero) { Result $false "Copilot window not found" }
  $focused = [CopilotNative]::Focus($h)
  Start-Sleep -Milliseconds 400
  if ($action -eq "open") { Result $true "Copilot ready" }
  $child = [CopilotNative]::FindRenderChild($h)
  if ($child -ne [IntPtr]::Zero) {
    $root = [System.Windows.Automation.AutomationElement]::FromHandle($child)
    $all = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, [System.Windows.Automation.Condition]::TrueCondition)
    $target = $null
    foreach ($el in $all) {
      $c = $el.Current
      $n = $c.Name
      if (-not $n) { continue }
      if ($action -eq "new" -and $n -eq "New" -and $c.ControlType.ProgrammaticName -match 'Hyperlink|Button') { $target = $el; break }
      if ($action -eq "voice" -and $n -eq "Start a new voice chat" -and $c.ControlType.ProgrammaticName -match 'Button') { $target = $el; break }
    }
    if ($null -ne $target) {
      try {
        $p = $target.GetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern)
        $p.Invoke()
        Start-Sleep -Milliseconds 900
        if ($action -eq "new") { Result $true "New Copilot chat" } else { Result $true "Copilot voice chat" }
      } catch { }
    }
  }
  if ($focused) {
    if ($action -eq "new") { [CopilotNative]::Keys([byte[]](0x11, 0x4E)); Start-Sleep -Milliseconds 300; Result $true "New Copilot chat" }
    if ($action -eq "voice") { [CopilotNative]::Keys([byte[]](0x5B, 0x48)); Start-Sleep -Milliseconds 300; Result $true "Copilot voice typing" }
  }
  Result $false "Could not control Copilot"
} catch { Result $false "$($_.Exception.Message)" }
"""


class CopilotController:
    """Drives the Windows Copilot app; never raises."""

    def trigger(
        self,
        action: str,
        on_done: Callable[[bool, str], None] | None = None,
    ) -> tuple[bool, str]:
        """Run ``open`` / ``new`` / ``voice``.

        With ``on_done`` the work happens on a background thread and the
        returned message is an immediate placeholder notice.
        """
        if action not in ACTION_LABELS:
            return False, "Unknown Copilot action"
        if not IS_WINDOWS:
            return False, "Copilot controls need Windows"
        if on_done is not None:
            def worker() -> None:
                ok, message = self._run_action(action)
                try:
                    on_done(ok, message)
                except Exception:  # noqa: BLE001
                    pass

            threading.Thread(target=worker, name="winbar-copilot", daemon=True).start()
            return True, ACTION_LABELS[action]
        return self._run_action(action)

    def _run_action(self, action: str) -> tuple[bool, str]:
        script = _PS_SCRIPT.replace("__ACTION__", action)
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            result = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-EncodedCommand",
                    encoded,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=18,
                creationflags=flags,
            )
            line = next(
                (row.strip() for row in reversed((result.stdout or "").splitlines()) if row.strip().startswith("{")),
                "",
            )
            if line:
                data = json.loads(line)
                message = str(data.get("msg") or "")
                ok = bool(data.get("ok"))
                if not ok and not message.startswith("Copilot"):
                    message = f"Copilot: {message}" if message else "Copilot did not respond"
                return ok, message or ("Copilot ready" if ok else "Copilot did not respond")
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            return False, f"Copilot error: {exc.__class__.__name__}"
        return False, "Copilot did not respond"
