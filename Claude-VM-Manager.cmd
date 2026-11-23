@echo off
title Claude Singapore VM - Setup
if /i "%~1"=="reauth" (
    call "%~dp0Bootstrap.cmd" manager reauth
) else (
    call "%~dp0Bootstrap.cmd" manager
)
exit /b %errorlevel%
