@echo off
setlocal
cd /d "%~dp0"
title WinBAR host

set "PY="
python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
if not errorlevel 1 set "PY=python"
if not defined PY (
  py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul
  if not errorlevel 1 set "PY=py -3"
)
if not defined PY (
  echo Python 3.10 or newer was not found.
  echo Install it from https://www.python.org/downloads/ and run this file again.
  pause
  exit /b 1
)

%PY% -c "import fastapi, uvicorn, PIL" >nul 2>nul
if errorlevel 1 (
  echo Installing Python packages ^(fastapi, uvicorn, pillow^)...
  %PY% -m pip install -r "pc\requirements.txt"
  if errorlevel 1 (
    echo.
    echo Could not install the Python packages. Run this manually:
    echo     %PY% -m pip install -r pc\requirements.txt
    pause
    exit /b 1
  )
)

%PY% "pc\run_host.py"
if errorlevel 1 (
  echo.
  echo WinBAR exited with an error.
  pause
)
endlocal
