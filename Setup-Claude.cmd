@echo off
setlocal
set "PYTHONUTF8=1"
set "SETUP_ARGS="
if /i "%~1"=="reauth" set "SETUP_ARGS=--reauth"
python "%~dp0setup_windows.py" %SETUP_ARGS%
if errorlevel 1 (
    pause
    exit /b 1
)
pause
