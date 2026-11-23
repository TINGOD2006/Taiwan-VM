@echo off
setlocal
where.exe pythonw.exe >nul 2>&1
if errorlevel 1 (
    python "%~dp0vm_manager.py"
) else (
    start "" pythonw.exe "%~dp0vm_manager.py"
)
