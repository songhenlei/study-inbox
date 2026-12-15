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

set "API_PORT=8788"
set "WEB_PORT=8789"
if /i "%~1"=="demo" (
    set "API_PORT=8790"
    set "WEB_PORT=8790"
)
set "HEALTH=http://127.0.0.1:%API_PORT%/api/health"
set "WEB=http://127.0.0.1:%WEB_PORT%/web/"

rem Do not open a different app or a previous copy on an occupied port.
for %%P in (%API_PORT% %WEB_PORT%) do (
    "%VENV_PY%" -c "import socket; socket.socket().bind(('127.0.0.1', %%P))" >nul 2>&1 || (
        echo ERROR: Port %%P is unavailable. Close the old server and try again.
        goto failed
    )
)

if /i "%~1"=="demo" (
    start "Study Inbox demo" /min "%VENV_PY%" -m server.demo
) else (
    start "Study Inbox API" /min "%VENV_PY%" -m uvicorn server.app:app --host 127.0.0.1 --port %API_PORT% --no-proxy-headers
    rem Mount only web/ so the database and login files stay private.
    start "Study Inbox Web" /min "%VENV_PY%" -c "import uvicorn; from starlette.applications import Starlette; from starlette.staticfiles import StaticFiles; app = Starlette(); app.mount('/web', StaticFiles(directory='web', html=True)); uvicorn.run(app, host='127.0.0.1', port=%WEB_PORT%, proxy_headers=False)"
)

echo Waiting for Study Inbox...
for /l %%I in (1,1,30) do (
    "%VENV_PY%" -c "import time, urllib.request as r; time.sleep(0.4); get = r.build_opener(r.ProxyHandler({})).open; get('%HEALTH%', timeout=1).close(); get('%WEB%', timeout=1).close()" >nul 2>&1 && goto ready
)
echo ERROR: Startup timed out. Check the Study Inbox server windows for errors.
goto failed

:ready
echo API  %HEALTH%
echo WEB  %WEB%
start "" "%WEB%"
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
