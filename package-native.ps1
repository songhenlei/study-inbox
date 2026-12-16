# Build an offline Windows preview bundle. Run from PowerShell on the target
# architecture; Python is not used. Local databases and credentials are not inputs.
param([string] $Destination = "")
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
if (-not $Destination) { $Destination = Join-Path $root 'study-inbox-native-windows.zip' }
$destination = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination)
if ([IO.Path]::GetExtension($destination) -ne '.zip') { throw "Choose a .zip destination." }
if (Test-Path -LiteralPath $destination) { throw "Destination already exists: $destination" }

$stage = Join-Path ([IO.Path]::GetTempPath()) ('study-inbox-rust-' + [Guid]::NewGuid().ToString('N'))
$tempZip = "$destination.$([Guid]::NewGuid().ToString('N')).zip"
try {
    $manifest = Join-Path $root 'rust-core\Cargo.toml'
    $target = Join-Path $stage 'build'
    & cargo build --release --locked --manifest-path $manifest --target-dir $target
    if ($LASTEXITCODE -ne 0) { throw "Cargo build failed with exit code $LASTEXITCODE" }
    $exe = Join-Path $target 'release\study-inbox-gateway.exe'
    if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Windows executable was not produced." }
    $bundle = Join-Path $stage 'Study-Inbox-Rust'
    $web = Join-Path $bundle 'web'
    New-Item -ItemType Directory -Path $web | Out-Null
    Copy-Item -LiteralPath $exe -Destination $bundle
    foreach ($asset in @('index.html','app.js','style.css','mock.json','timetable.js','timetable.css')) {
        Copy-Item -LiteralPath (Join-Path $root "web\$asset") -Destination $web
    }
    @'
@echo off
setlocal
cd /d "%~dp0" || exit /b 1
"%~dp0study-inbox-gateway.exe" --native --open-browser
'@ | Set-Content -LiteralPath (Join-Path $bundle 'Start.cmd') -Encoding ascii
    @'
@echo off
setlocal
cd /d "%~dp0" || exit /b 1
"%~dp0study-inbox-gateway.exe" --demo --open-browser
'@ | Set-Content -LiteralPath (Join-Path $bundle 'Demo.cmd') -Encoding ascii
    @'
param([switch] $Demo)
$ErrorActionPreference = 'Stop'
$port = if ($Demo) { 8791 } elseif ($env:STUDY_INBOX_PORT) { [uint16]$env:STUDY_INBOX_PORT } else { 8789 }
$exe = Join-Path $PSScriptRoot 'study-inbox-gateway.exe'
$listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue |
    Where-Object { $_.LocalAddress -eq '127.0.0.1' } | Select-Object -First 1
if (-not $listener) { Write-Host "No local Study Inbox listener on port $port"; return }
$process = Get-Process -Id $listener.OwningProcess
if ($process.Path -ne $exe) { throw 'This listener belongs to a different installation. Nothing stopped.' }
Stop-Process -InputObject $process
'@ | Set-Content -LiteralPath (Join-Path $bundle 'Stop.ps1') -Encoding ascii
    @'
Extract to a writable folder first.
Start.cmd opens the local Rust preview. Demo.cmd opens synthetic demo data only.
This build does not connect or log in to learning platforms. It uses no Python.
Before replacing the folder, back up the server subfolder containing your local data.
PowerShell: .\Stop.ps1 stops normal mode. .\Stop.ps1 -Demo stops demo mode.
'@ | Set-Content -LiteralPath (Join-Path $bundle 'README.txt') -Encoding ascii
    Compress-Archive -LiteralPath $bundle -DestinationPath $tempZip
    Move-Item -LiteralPath $tempZip -Destination $destination
    Write-Host "Created $destination"
} finally {
    if (Test-Path -LiteralPath $tempZip) { Remove-Item -LiteralPath $tempZip }
    if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse }
}
