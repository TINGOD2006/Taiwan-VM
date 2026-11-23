@echo off
setlocal
python "%~dp0private_browser.py" launch
if errorlevel 1 pause
