@echo off
setlocal
title Claude Code - Taiwan VM
python "%~dp0private_browser.py" remote
if errorlevel 1 pause
