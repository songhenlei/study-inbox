@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
if not defined STUDY_INBOX_PORT set "STUDY_INBOX_PORT=8789"
rem Never stop an arbitrary listener. The managed worker exits on gateway pipe EOF.
powershell.exe -NoProfile -Command ^
  "$port = [uint16]$env:STUDY_INBOX_PORT; $root=(Get-Location).Path + '\';" ^
  "$c=Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalAddress -in '127.0.0.1','0.0.0.0' } | Select-Object -First 1;" ^
  "if(!$c){ Write-Host 'Study Inbox is not running'; exit 0 };" ^
  "$p=Get-Process -Id $c.OwningProcess -ErrorAction Stop;" ^
  "$gateway=$p.ProcessName -eq 'study-inbox-gateway' -and $p.Path.StartsWith($root,[StringComparison]::OrdinalIgnoreCase);" ^
  "$python=$false; if($p.ProcessName -in 'python','pythonw'){ $cmd=(Get-CimInstance Win32_Process -Filter ('ProcessId='+$p.Id)).CommandLine; $python=$cmd -match ' -m (server\.launch|rust-core\.launcher)( |$)' -and $cmd -notmatch ' --worker( |$)' };" ^
  "if(!$gateway -and !$python){ Write-Host 'Unrecognized listener. Nothing stopped.'; exit 1 };" ^
  "Stop-Process -InputObject $p -Force -ErrorAction Stop; Write-Host 'Study Inbox stopped'"
exit /b %errorlevel%
