"""Build the standalone WinBAR Windows executable (dist/WinBAR.exe).

Requirements: Python 3.12 with pc/requirements.txt installed plus PyInstaller
(`python -m pip install pyinstaller`). Run from anywhere:

    python scripts/build_exe.py

The result is a single windowed .exe (no console window) that minimises to the
system tray. Build intermediates go to build/WinBAR/; the existing APK in
dist/ is left untouched.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "WinBAR.spec"
OUT = ROOT / "dist" / "WinBAR.exe"


def main() -> int:
    for rel in ("pc/winbar/assets/winbar.ico", "packaging/version_info.txt"):
        if not (ROOT / rel).is_file():
            print(f"missing {rel} - run scripts/make_icon.py first", file=sys.stderr)
            return 1
    if not SPEC.is_file():
        print(f"missing {SPEC}", file=sys.stderr)
        return 1

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--distpath",
        str(ROOT / "dist"),
        "--workpath",
        str(ROOT / "build" / "WinBAR"),
        str(SPEC),
    ]
    started = time.perf_counter()
    result = subprocess.run(cmd, cwd=str(ROOT))
    if result.returncode != 0:
        return result.returncode
    if not OUT.is_file():
        print(f"build finished but {OUT} was not produced", file=sys.stderr)
        return 1
    elapsed = time.perf_counter() - started
    size_mb = OUT.stat().st_size / (1024 * 1024)
    print(f"\nBuilt {OUT}  ({size_mb:.1f} MB) in {elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
