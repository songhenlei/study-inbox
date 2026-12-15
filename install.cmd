@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "VENV_PY=.venv\Scripts\python.exe"
set "TMP=%~dp0.cache\tmp"
set "TEMP=%TMP%"

set "PY=python"
python -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && goto python_ok
set "PY=py -3"
py -3 -c "import sys; sys.exit(sys.version_info < (3, 10))" >nul 2>&1 && goto python_ok
echo ERROR: Install Python 3.10 or newer from https://www.python.org/downloads/windows/
echo Enable "Add Python to PATH" in the installer, then run install.cmd again.
goto failed

:python_ok
echo Python 3.10+ found.
for %%D in ("%ProgramFiles(x86)%" "%ProgramFiles%" "%LOCALAPPDATA%") do (
    if exist "%%~D\Microsoft\Edge\Application\msedge.exe" goto edge_ok
)
echo ERROR: Install Microsoft Edge from https://www.microsoft.com/edge
echo Then run install.cmd again.
goto failed

:edge_ok
echo Microsoft Edge found.
if not exist "%TMP%\" mkdir "%TMP%" 2>nul
%PY% -c "import os, tempfile; tempfile.TemporaryFile(dir=os.environ['TMP']).close()" >nul 2>&1
if errorlevel 1 (
    echo ERROR: Cannot write to .cache\tmp. Extract the project to a writable folder.
    goto failed
)

if exist "%VENV_PY%" (
    echo Reusing .venv.
) else (
    echo Creating .venv...
    %PY% -m venv .venv --without-pip >nul 2>&1
    if errorlevel 1 (
        echo ERROR: Cannot create .venv. Check Python and folder permissions.
        goto failed
    )
)
"%VENV_PY%" -c "import sys; sys.exit(sys.prefix == sys.base_prefix or sys.version_info < (3, 10))" >nul 2>&1 || goto broken_venv
"%VENV_PY%" -c "import pip" >nul 2>&1 || (
    echo Installing pip in .venv...
    "%VENV_PY%" -m ensurepip --default-pip >nul 2>&1 || (
        echo ERROR: Cannot install pip. Check Python and write access to .cache\tmp.
        goto failed
    )
)

echo Checking and installing packages from server\requirements.txt...
"%VENV_PY%" -m pip install --disable-pip-version-check --no-input -q -r "server\requirements.txt" >nul 2>&1
if errorlevel 1 (
    echo ERROR: Package installation failed. Check your connection and free disk space.
    echo For details, run .venv\Scripts\python.exe -m pip install -r server\requirements.txt
    goto failed
)
echo Installation complete. Run start.cmd next.
set "RESULT=0"
goto finish

:broken_venv
echo ERROR: Cannot use this .venv with Python 3.10+. Rename .venv and run install.cmd again.
:failed
set "RESULT=1"

:finish
if not "%~1"=="" exit /b %RESULT%
rem Match Explorer's cmd /c ""path" " and skip redirected input.
setlocal EnableDelayedExpansion
set "launch=!cmdcmdline:"=#!"
if not "!launch: /c ##=!"=="!launch!" if "!launch:~-3!"=="# #" (
    "%SystemRoot%\System32\timeout.exe" /t 0 >nul 2>&1 && (
        echo Press any key to close this window.
        pause >nul
    )
)
exit /b %RESULT%
