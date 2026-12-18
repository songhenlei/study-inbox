# Two packages:
#   (default) offline Rust preview. Run on the target architecture. Python is not used.
#   -Distribution  Windows source package for install.cmd / desktop app / start.cmd demo.
#                  Copies git-tracked files only (no cargo build). Does not read local
#                  databases or credentials. Refuses private filenames if they are tracked.
param(
    [string] $Destination = "",
    [switch] $Distribution
)
$ErrorActionPreference = "Stop"
$root = $PSScriptRoot

function Export-StudyInboxDistribution {
    param([string] $DestinationPath)
    if (-not $DestinationPath) { throw "Choose a .zip destination." }
    $resolved = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($DestinationPath)
    if ([IO.Path]::GetExtension($resolved) -ne '.zip') { throw "Choose a .zip destination." }
    if (Test-Path -LiteralPath $resolved) { throw "Destination already exists: $resolved" }
    $destDir = Split-Path -Parent $resolved
    if (-not (Test-Path -LiteralPath $destDir)) { New-Item -ItemType Directory -Path $destDir | Out-Null }

    $stage = Join-Path ([IO.Path]::GetTempPath()) ('study-inbox-dist-' + [Guid]::NewGuid().ToString('N'))
    $bundle = Join-Path $stage 'study-inbox'
    New-Item -ItemType Directory -Path $bundle | Out-Null
    try {
        $git = (Get-Command git -ErrorAction Stop).Source
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = $git
        $psi.Arguments = "-C `"$root`" -c core.quotepath=false ls-files -z"
        $psi.UseShellExecute = $false
        $psi.RedirectStandardOutput = $true
        $psi.StandardOutputEncoding = New-Object System.Text.UTF8Encoding $false
        $psi.RedirectStandardError = $true
        $psi.StandardErrorEncoding = New-Object System.Text.UTF8Encoding $false
        $psi.CreateNoWindow = $true
        $proc = [System.Diagnostics.Process]::Start($psi)
        $raw = $proc.StandardOutput.ReadToEnd()
        $gitErr = $proc.StandardError.ReadToEnd()
        $proc.WaitForExit()
        if ($proc.ExitCode -ne 0) { throw "git ls-files failed ($($proc.ExitCode)): $gitErr" }
        $files = @($raw -split "`0" | Where-Object { $_ -ne '' })
        if ($files.Count -lt 10) { throw "git ls-files returned too few files ($($files.Count))." }

        $deny = '(?i)(^|[\\/])(\.cache|\.venv|\.git)([\\/]|$)|tasks\.sqlite3|study-inbox-(chaoxing|yiban)\.json|(^|[\\/])[^\\/]*\.apk$|__pycache__|\.pyc$'
        foreach ($rel in $files) {
            $relWin = ($rel -replace '/', '\')
            if ($relWin -match $deny) { throw "Refusing to pack private or generated file: $rel" }
            $src = Join-Path $root $relWin
            if (-not (Test-Path -LiteralPath $src -PathType Leaf)) { throw "Tracked file missing: $rel" }
            $dst = Join-Path $bundle $relWin
            $parent = Split-Path -Parent $dst
            if (-not (Test-Path -LiteralPath $parent)) {
                New-Item -ItemType Directory -Path $parent -Force | Out-Null
            }
            Copy-Item -LiteralPath $src -Destination $dst
        }

        $note = @"
课帆 CourseSail · Windows 安装说明
日期：2026-12-18

准备：Windows、Python 3.10 或更高版本（安装时勾选 Add Python to PATH）、Microsoft Edge。
无需另装 Git、Node.js 或 Playwright 浏览器。请先把整个压缩包解压到自己能写入的文件夹。首次安装需要联网。

1. 双击 install.cmd，等到窗口提示 Installation complete。
   脚本会在本目录创建 .venv 并安装 server\requirements.txt。
   同时在桌面创建快捷方式「课帆 CourseSail」（wscript → start-app.vbs → 隐藏 cmd → rust-core\bin\study-inbox-app.exe）。
2. 双击桌面图标「课帆 CourseSail」打开应用窗口。不要用管理员身份的终端直接运行 exe。
3. 演示（不连接平台）：在本目录运行 start.cmd demo，浏览器打开 http://127.0.0.1:8791/web/ ，页头应为「演示数据 · 不连接平台」。演示窗口用 Ctrl+C 结束。
4. 退出日常服务：运行 stop.cmd。它只结束本目录在 8789 上的课帆服务，不会结束 8791 演示。

数据在本机：登录状态在 .cache\，事项在 server\tasks.sqlite3。这些文件不在本压缩包里。
更完整的说明见 README.md 与 docs\交付说明.md。
"@
        $utf8bom = New-Object System.Text.UTF8Encoding $true
        [IO.File]::WriteAllText((Join-Path $bundle 'INSTALL.txt'), ($note -replace "(?<!`r)`n", "`r`n"), $utf8bom)

        $omitLog = New-Object System.Collections.Generic.List[string]
        foreach ($item in @(Get-ChildItem -LiteralPath $bundle -Recurse -File)) {
            if ($item.Extension -match '(?i)^\.(exe|dll|jar|png|jpg|gif|woff)$') { continue }
            $ascii = [Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($item.FullName))
            $profileNeedle = 'C:\Users' + '\'
            if ($ascii.Contains($profileNeedle)) {
                $relOmit = $item.FullName.Substring($bundle.Length).TrimStart('\')
                $omitLog.Add($relOmit)
                Remove-Item -LiteralPath $item.FullName -Force
            }
        }
        if ($omitLog.Count -gt 0) {
            # A doc that only *mentions* the string (e.g. a test-count note) is not a leak,
            # but silently dropping it breaks links. Fail instead of shipping a hole.
            throw ("Refusing to pack files that contain a user-profile path (scrub them first): {0}" -f ($omitLog -join ', '))
        }

        $packed = Get-ChildItem -LiteralPath $bundle -Recurse -File
        foreach ($item in $packed) {
            $name = $item.FullName.Substring($bundle.Length).TrimStart('\')
            if ($name -match $deny) { throw "Staged tree contains a forbidden file: $name" }
        }

        Add-Type -AssemblyName System.IO.Compression.FileSystem
        [IO.Compression.ZipFile]::CreateFromDirectory(
            $bundle,
            $resolved,
            [IO.Compression.CompressionLevel]::Optimal,
            $true)
    } finally {
        if (Test-Path -LiteralPath $stage) { Remove-Item -LiteralPath $stage -Recurse -Force }
    }

    $zipItem = Get-Item -LiteralPath $resolved
    $hash = Get-FileHash -LiteralPath $resolved -Algorithm SHA256
    $zip = [IO.Compression.ZipFile]::OpenRead($resolved)
    try {
        $entries = @($zip.Entries | ForEach-Object { $_.FullName })
    } finally {
        $zip.Dispose()
    }
    $manifest = Join-Path $destDir ($zipItem.BaseName + '.manifest.txt')
    [IO.File]::WriteAllLines($manifest, $entries, (New-Object System.Text.UTF8Encoding $true))
    Write-Host ("Created {0}" -f $resolved)
    Write-Host ("Bytes {0}" -f $zipItem.Length)
    Write-Host ("SHA256 {0}" -f $hash.Hash)
    Write-Host ("Entries {0}" -f $entries.Count)
    Write-Host ("Manifest {0}" -f $manifest)
}

if ($Distribution) {
    Export-StudyInboxDistribution -DestinationPath $Destination
    return
}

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
    Copy-Item -LiteralPath (Join-Path $root 'web\icons') -Destination $web -Recurse
    foreach ($asset in @('index.html','app.js','style.css','mock.json','timetable.js','timetable.css','manifest.webmanifest')) {
        Copy-Item -LiteralPath (Join-Path $root "web\$asset") -Destination $web
    }
    @'
@echo off
title CourseSail - Rust Preview
setlocal
cd /d "%~dp0" || exit /b 1
"%~dp0study-inbox-gateway.exe" --native --open-browser
'@ | Set-Content -LiteralPath (Join-Path $bundle 'Start.cmd') -Encoding ascii
    @'
@echo off
title CourseSail - Rust Preview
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
if (-not $listener) { Write-Host "No local CourseSail listener on port $port"; return }
$process = Get-Process -Id $listener.OwningProcess
if ($process.Path -ne $exe) { throw 'This listener belongs to a different installation. Nothing stopped.' }
Stop-Process -InputObject $process
'@ | Set-Content -LiteralPath (Join-Path $bundle 'Stop.ps1') -Encoding ascii
    @'
CourseSail - Rust Preview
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
