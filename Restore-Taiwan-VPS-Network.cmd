@echo off
setlocal
if not exist "%ProgramFiles%\TaiwanVpsGuard\state.json" (
    echo Taiwan VPS network guard is not active.
    exit /b 0
)
powershell.exe -NoProfile -Command "$script=Join-Path $env:ProgramFiles 'TaiwanVpsGuard\Restore.ps1'; $proc=Start-Process -FilePath (Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe') -ArgumentList ('-NoProfile -ExecutionPolicy Bypass -File '+[char]34+$script+[char]34+' -Restore') -Verb RunAs -PassThru; $proc.WaitForExit(); exit $proc.ExitCode"
exit /b %errorlevel%
