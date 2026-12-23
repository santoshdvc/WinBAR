# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for the WinBAR Windows host (single windowed .exe).

Build from the project root:
    python scripts/build_exe.py
or directly:
    pyinstaller --noconfirm --clean WinBAR.spec
"""

from pathlib import Path

ROOT = Path(SPECPATH)
ASSETS = ROOT / "pc" / "winbar" / "assets"

# uvicorn imports its loop/protocol/lifespan implementations dynamically, so
# list them explicitly to be safe across PyInstaller hook versions.
hiddenimports = [
    "uvicorn.logging",
    "uvicorn.loops",
    "uvicorn.loops.auto",
    "uvicorn.loops.asyncio",
    "uvicorn.protocols",
    "uvicorn.protocols.http",
    "uvicorn.protocols.http.auto",
    "uvicorn.protocols.http.h11_impl",
    "uvicorn.protocols.websockets",
    "uvicorn.protocols.websockets.auto",
    "uvicorn.protocols.websockets.websockets_impl",
    "uvicorn.lifespan",
    "uvicorn.lifespan.on",
    "websockets.legacy",
    "websockets.legacy.server",
    "websockets.server",
]

a = Analysis(
    [str(ROOT / "pc" / "run_host.py")],
    pathex=[str(ROOT / "pc")],
    binaries=[],
    datas=[
        (str(ASSETS / "winbar.ico"), "winbar/assets"),
        (str(ASSETS / "winbar-tray.ico"), "winbar/assets"),
        (str(ASSETS / "winbar-256.png"), "winbar/assets"),
        (str(ASSETS / "winbar-64.png"), "winbar/assets"),
    ],
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    # Nothing in the host imports these; keep test/dev packages out of the exe.
    excludes=["pytest", "_pytest", "numpy", "matplotlib", "pandas", "IPython"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="WinBAR",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,  # windowed: no console window; output goes to ~/.winbar/host.log
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ASSETS / "winbar.ico"),
    version=str(ROOT / "packaging" / "version_info.txt"),
)
