@echo off
setlocal
where.exe pythonw.exe >nul 2>&1
if not errorlevel 1 (
    start "" pythonw.exe "%~dp0launch_taiwan.pyw"
    exit /b
)
python "%~dp0private_browser.py" launch --start-vm
if errorlevel 1 pause
