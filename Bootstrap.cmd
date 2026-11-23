@echo off
setlocal
if not defined CLAUDE_VM_CLIENT_DATA set "CLAUDE_VM_CLIENT_DATA=%LOCALAPPDATA%\ClaudeSingaporeVM"
set "PYTHONDONTWRITEBYTECODE=1"
if /i not "%PROCESSOR_ARCHITECTURE%"=="AMD64" (
    echo This package needs Windows x64.
    goto failed
)
if not exist "%SystemRoot%\System32\OpenSSH\ssh.exe" (
    echo Enable the Windows OpenSSH Client optional feature and then run this again.
    goto failed
)
if not exist "%CLAUDE_VM_CLIENT_DATA%" mkdir "%CLAUDE_VM_CLIENT_DATA%"
if not exist "%CLAUDE_VM_CLIENT_DATA%" goto failed

set "PYTHON_EXE="
call :tryPython "%CLAUDE_VM_CLIENT_DATA%\python\python.exe"
for /f "delims=" %%P in ('where python.exe 2^>nul') do call :tryPython "%%P"
if defined PYTHON_EXE goto launch

echo Preparing the Windows Python runtime from python.org...
set "CLAUDE_PY_INSTALLER=%CLAUDE_VM_CLIENT_DATA%\python-3.14.10-amd64.exe"
curl.exe --fail --location --silent --show-error --retry 2 --max-time 120 --output "%CLAUDE_PY_INSTALLER%" "https://www.python.org/ftp/python/3.14.10/python-3.14.10-amd64.exe"
if errorlevel 1 goto failed
powershell.exe -NoProfile -Command "if ((Get-FileHash -Algorithm SHA256 -LiteralPath $env:CLAUDE_PY_INSTALLER).Hash -ne '92480239264744fe0386a1bd8275786fefa126e3129e56a68e22b52c73329965') { Write-Error 'Python installer SHA256 mismatch.'; exit 9 }"
if errorlevel 1 goto failed
start "" /wait "%CLAUDE_PY_INSTALLER%" /quiet /norestart InstallAllUsers=0 Include_launcher=0 Include_test=0 Include_pip=0 Include_doc=0 Include_tcltk=1 PrependPath=0 TargetDir="%CLAUDE_VM_CLIENT_DATA%\python"
if errorlevel 1 goto failed
call :tryPython "%CLAUDE_VM_CLIENT_DATA%\python\python.exe"
if not defined PYTHON_EXE goto failed

:launch
set "REAUTH="
if /i "%~2"=="reauth" set "REAUTH=--reauth"
"%PYTHON_EXE%" -u "%~dp0bootstrap.py" "%~1" %REAUTH%
if errorlevel 1 goto failed
exit /b 0

:tryPython
if defined PYTHON_EXE exit /b 0
if not exist "%~1" exit /b 0
echo "%~1" | findstr /i /l "WindowsApps" >nul
if not errorlevel 1 exit /b 0
"%~1" -I -c "import sys, tkinter; sys.exit(not (sys.version_info >= (3, 13)))" >nul 2>&1
if errorlevel 1 exit /b 0
if not exist "%~dp1pythonw.exe" exit /b 0
set "PYTHON_EXE=%~1"
exit /b 0

:failed
echo Setup did not complete. Review the message above.
pause
exit /b 1
