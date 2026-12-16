@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "TMP=%~dp0.cache\tmp"
set "TEMP=%TMP%"
if not exist "%TMP%\" mkdir "%TMP%" 2>nul

if not exist "%VENV_PY%" goto install
rem Check presence without loading the PDF engine on every launch.
"%VENV_PY%" -c "import sys; from importlib.util import find_spec; sys.exit(sys.version_info < (3, 10) or any(find_spec(mod) is None for mod in 'fastapi uvicorn requests playwright.sync_api pymupdf httpx pytest'.split()))" >nul 2>&1 && goto launch

:install
call install.cmd -y || goto failed

:launch
"%VENV_PY%" -c "import os, tempfile; tempfile.TemporaryFile(dir=os.environ['TEMP']).close()" >nul 2>&1
if errorlevel 1 (
    echo ERROR: Cannot write to .cache\tmp. Extract the project to a writable folder.
    goto failed
)

set "DEMO_ARG="
set "LAN_ARG="
if /i "%~1"=="demo" set "DEMO_ARG=--demo"
if /i "%~1"=="lan" (
    set "STUDY_INBOX_LAN=1"
    set "LAN_ARG=--lan"
    echo [Study Inbox] LAN mode enabled: same-Wi-Fi devices can view your local tasks/timetable/grades.
    echo [Study Inbox] Close this window or press Ctrl+C when finished. If Windows Firewall prompts, allow Private networks.
)
"%VENV_PY%" -m server.launch --open-browser %DEMO_ARG% %LAN_ARG%
if errorlevel 1 goto failed
exit /b 0

:failed
if not "%~1"=="" exit /b 1
setlocal EnableDelayedExpansion
set "launch=!cmdcmdline:"=#!"
if not "!launch: /c ##=!"=="!launch!" if "!launch:~-3!"=="# #" (
    "%SystemRoot%\System32\timeout.exe" /t 0 >nul 2>&1 && (
        echo Press any key to close this window.
        pause >nul
    )
)
exit /b 1
