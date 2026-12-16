@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "GATEWAY=%~dp0rust-core\bin\study-inbox-gateway.exe"
if not exist "%GATEWAY%" set "GATEWAY=%~dp0rust-core\target\release\study-inbox-gateway.exe"
set "BROWSER_ARG=--open-browser"
if "%STUDY_INBOX_NO_BROWSER%"=="1" set "BROWSER_ARG="
if not defined STUDY_INBOX_TMP set "STUDY_INBOX_TMP=%~dp0.cache\tmp"
set "TMP=%STUDY_INBOX_TMP%"
set "TEMP=%TMP%"
if not exist "%TMP%\" mkdir "%TMP%" 2>nul
rem Launch the installed venv directly, without a second Python redirector process.
set "PY_HOME="
if exist ".venv\pyvenv.cfg" for /f "usebackq tokens=1,2,*" %%A in (".venv\pyvenv.cfg") do if /i "%%A"=="home" set "PY_HOME=%%C"

rem Normal Windows startup must not wait for a Python interpreter or an HTTP probe.
if /i "%~1"=="lan" goto python
if /i "%~1"=="demo" goto python
if "%STUDY_INBOX_LAN%"=="1" goto python
if not exist "%GATEWAY%" goto python
if not exist "%VENV_PY%" goto setup_gateway
for %%D in (fastapi uvicorn requests playwright pymupdf httpx) do if not exist "%~dp0.venv\Lib\site-packages\%%D\" goto setup_gateway
goto gateway

:setup_gateway
call install.cmd -y
if errorlevel 1 echo WARNING: Python setup failed. Only local reads are available.

:gateway
rem Run the pipe in a hidden shell so double-clicking start.cmd leaves no console.
if /i "%~1"=="hidden" goto paired
if not exist "%~dp0start-hidden.vbs" goto direct
"%SystemRoot%\System32\wscript.exe" //B //Nologo "%~dp0start-hidden.vbs"
if not errorlevel 1 exit /b 0
goto direct

:paired
rem Warm start: an instance is already serving -> open the UI and exit (avoids locked log files).
"%SystemRoot%\System32\curl.exe" -s --noproxy "*" --max-time 1 "http://127.0.0.1:8789/api/health" 2>nul | findstr /c:"ok" >nul
if not errorlevel 1 (
    "%SystemRoot%\explorer.exe" "http://127.0.0.1:8789/web/"
    exit /b 0
)
if not exist "%~dp0rust-core\launcher.py" goto direct
if not exist "%VENV_PY%" goto direct
if not defined PY_HOME goto direct
if not exist "%PY_HOME%\pythonw.exe" goto direct
if not exist "%TMP%\" goto direct
set "__PYVENV_LAUNCHER__=%~dp0.venv\Scripts\pythonw.exe"
set "PYTHONIOENCODING=utf-8"
rem Rust gives Python a port only after winning the bind. Pipe EOF stops the worker.
"%GATEWAY%" --worker-pipe %BROWSER_ARG% 2>>"%TMP%\gateway.log" | "%PY_HOME%\pythonw.exe" -u -m rust-core.launcher --worker-pipe >>"%TMP%\worker.log" 2>&1
exit /b %errorlevel%

:direct
rem Running the EXE alone also supports hidden, supervised worker startup.
start "" /b "%GATEWAY%" %BROWSER_ARG%
if not errorlevel 1 exit /b 0
echo WARNING: Could not start the Rust gateway. Trying Python.

:python
if not exist "%VENV_PY%" goto install
if defined PY_HOME if exist "%PY_HOME%\python.exe" (
    set "__PYVENV_LAUNCHER__=%VENV_PY%"
    set "VENV_PY=%PY_HOME%\python.exe"
)
rem Single preflight check: Python version + required packages + writable .cache\tmp (avoids 2nd Python spawn).
"%VENV_PY%" -c "import os, sys, tempfile; from importlib.util import find_spec; mods='fastapi uvicorn requests playwright.sync_api pymupdf httpx pytest'.split(); sys.exit(1 if (sys.version_info < (3, 10) or any(find_spec(m) is None for m in mods)) else 0); tempfile.TemporaryFile(dir=os.environ['TEMP']).close()" >nul 2>&1
if errorlevel 1 goto install

:launch
rem Verify .cache\tmp is writable without spawning an extra Python interpreter.
(type nul > "%TMP%\.write_check") 2>nul && del /q "%TMP%\.write_check" 2>nul
if errorlevel 1 (
    echo ERROR: Cannot write to .cache\tmp. Extract the project to a writable folder.
    goto failed
)
goto run

:install
call install.cmd -y || goto failed
goto launch

:run

set "DEMO_ARG="
set "LAN_ARG="
if /i "%~1"=="demo" set "DEMO_ARG=--demo"
if /i "%~1"=="lan" (
    set "STUDY_INBOX_LAN=1"
    set "LAN_ARG=--lan"
    echo [Study Inbox] LAN mode enabled: same-Wi-Fi devices can view your local tasks/timetable/grades.
    echo [Study Inbox] Close this window or press Ctrl+C when finished. If Windows Firewall prompts, allow Private networks.
)
if exist "%~dp0rust-core\launcher.py" (
    "%VENV_PY%" -m rust-core.launcher %BROWSER_ARG% %DEMO_ARG% %LAN_ARG%
) else (
    "%VENV_PY%" -m server.launch %BROWSER_ARG% %DEMO_ARG% %LAN_ARG%
)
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
