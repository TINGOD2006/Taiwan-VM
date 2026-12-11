@echo off
setlocal
set "PYTHONUTF8=1"
python -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1
if errorlevel 1 (
    echo Install Python 3.11 or newer with Tk and add it to PATH.
    pause
    exit /b 1
)
set "SETUP_ARGS="
if /i "%~1"=="reauth" set "SETUP_ARGS=--reauth"
python "%~dp0setup_windows.py" --tun %SETUP_ARGS%
if errorlevel 1 (
    pause
    exit /b 1
)
pause
