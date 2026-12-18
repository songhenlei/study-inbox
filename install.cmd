@echo off
title CourseSail - Setup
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

rem Desktop icon used by the README. Target is wscript, not the unsigned exe.
set "SI_ROOT=%~dp0"
if "%SI_ROOT:~-1%"=="\" set "SI_ROOT=%SI_ROOT:~0,-1%"
if exist "%~dp0start-app.vbs" if exist "%~dp0rust-core\bin\study-inbox-app.exe" (
    echo Creating CourseSail desktop shortcut...
    rem Build the Chinese name from Unicode code points so this batch file works on any code page.
    powershell.exe -NoProfile -ExecutionPolicy Bypass -Command ^
      "$ErrorActionPreference='Stop'; $root=$env:SI_ROOT.TrimEnd('\'); if (-not $root) { exit 1 };" ^
      "$desk=[Environment]::GetFolderPath('Desktop'); if (-not $desk) { exit 1 };" ^
      "$name=([string][char]0x8BFE + [char]0x5E06 + ' CourseSail'); $lnk=Join-Path $desk ($name + '.lnk');" ^
      "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($lnk);" ^
      "$s.TargetPath=Join-Path $env:SystemRoot 'System32\wscript.exe'; $vbs=Join-Path $root 'start-app.vbs';" ^
      "$q=[char]34; $s.Arguments=('//B //Nologo ' + $q + $vbs + $q); $s.WorkingDirectory=$root;" ^
      "$s.WindowStyle=1; $s.Description=$name; $iconDir=Join-Path $env:LOCALAPPDATA 'CourseSail'; New-Item -ItemType Directory -Force -Path $iconDir | Out-Null; $icon=Join-Path $iconDir 'coursesail.ico'; Copy-Item (Join-Path $root 'web\icons\coursesail.ico') $icon -Force;" ^
      "$s.IconLocation=($icon + ',0'); $s.Save(); Write-Host ('Desktop shortcut: ' + $lnk)"
    if errorlevel 1 echo WARNING: Desktop shortcut was not created. You can still run start.cmd.
) else (
    echo WARNING: Desktop app files are missing. Shortcut was not created. Run start.cmd instead.
)
echo Installation complete. Run start.cmd next, or open the CourseSail desktop icon.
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
