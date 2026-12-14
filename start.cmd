@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo creating venv...
  python -m venv .venv
)

".venv\Scripts\python.exe" -c "import fastapi, uvicorn, playwright" 2>nul
if errorlevel 1 (
  echo installing deps...
  ".venv\Scripts\python.exe" -m pip install -q -r server\requirements.txt
)

start "Study Inbox" /min "%~dp0.venv\Scripts\python.exe" -m uvicorn server.app:app --host 127.0.0.1 --port 8788 --no-proxy-headers
timeout /t 3 >nul
start "" "http://127.0.0.1:8788/web/"
echo.
echo API  http://127.0.0.1:8788/api/health
echo WEB  http://127.0.0.1:8788/web/
