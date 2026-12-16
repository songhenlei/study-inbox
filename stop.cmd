@echo off
powershell -NoProfile -Command "$c=Get-NetTCPConnection -LocalPort 8789 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; if($c){Stop-Process -Id $c.OwningProcess -Force; Write-Host 'Study Inbox stopped'}else{Write-Host 'Study Inbox is not running'}"
