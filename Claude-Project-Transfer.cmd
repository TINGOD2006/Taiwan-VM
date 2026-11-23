@echo off
title Claude Singapore VM - Project Transfer
if /i "%~1"=="reauth" (
    call "%~dp0Bootstrap.cmd" transfer reauth
) else (
    call "%~dp0Bootstrap.cmd" transfer
)
exit /b %errorlevel%
