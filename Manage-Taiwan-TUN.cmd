@echo off
setlocal
where.exe pythonw.exe >nul 2>&1
if errorlevel 1 (
    python "%~dp0TaiwanTunPanel.pyw"
) else (
    start "" pythonw.exe "%~dp0TaiwanTunPanel.pyw"
)
