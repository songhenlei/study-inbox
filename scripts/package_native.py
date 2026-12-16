"""Package a prebuilt native Study Inbox preview. No runtime Python in the archive."""
from __future__ import annotations

import argparse
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import struct
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
WEB = ("index.html", "app.js", "style.css", "mock.json", "timetable.js", "timetable.css")
PACKAGE = "Study-Inbox-Rust"

README = """Study Inbox Rust 本地预览

这是独立 Rust 模式，不需要安装 Python 或 Rust。请先完整解压到可写目录。
Windows x64：双击 Demo.cmd 试合成演示，或双击 Start.cmd 正常运行。
普通入口为 http://127.0.0.1:8789/web/，演示入口为 http://127.0.0.1:8791/web/。
Windows 停止普通实例用 Stop.cmd，停止演示在命令行运行 Stop.cmd demo。
Linux x64：用 ./start.sh demo 或 ./start.sh，然后打开上面的对应页面；Ctrl+C 停止。

演示不连接学习平台，也不会写进普通数据库。五平台登录和同步需原兼容版。
请先确认界面显示「演示数据 · 不连接平台」，再对外演示。
不要和同端口的旧版同时启动。升级前先备份本地 server/tasks.sqlite3。
包内没有已有数据库、登录状态或个人学业数据。
"""

def launcher(flag: str) -> bytes:
    return (f'@echo off\r\nsetlocal DisableDelayedExpansion\r\ncd /d "%~dp0" || exit /b 1\r\n'
            f'"%~dp0study-inbox-gateway.exe" {flag} --open-browser\r\n'
            'if errorlevel 1 (\r\n'
            '  echo Could not start. Stop any other Study Inbox or check the local port.\r\n'
            '  pause\r\n  exit /b 1\r\n)\r\n').encode("ascii")


def stop_script() -> bytes:
    return (
        '@echo off\r\nsetlocal DisableDelayedExpansion\r\n'
        'set "STUDY_INBOX_PACK_EXE=%~dp0study-inbox-gateway.exe"\r\n'
        'set "STUDY_INBOX_PACK_PORT=8789"\r\n'
        'if defined STUDY_INBOX_PORT set "STUDY_INBOX_PACK_PORT=%STUDY_INBOX_PORT%"\r\n'
        'if /i "%~1"=="demo" set "STUDY_INBOX_PACK_PORT=8791"\r\n'
        'powershell.exe -NoProfile -Command "'
        '$ErrorActionPreference=\'Stop\'; '
        '$p0=[uint16]$env:STUDY_INBOX_PACK_PORT; '
        '$l=Get-NetTCPConnection -LocalAddress 127.0.0.1 -LocalPort $p0 -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; '
        'if(!$l){Write-Host \'No Study Inbox listener\';exit 0}; '
        '$p=Get-Process -Id $l.OwningProcess; '
        'if($p.Path -ne $env:STUDY_INBOX_PACK_EXE){throw \'Different process; not stopped\'}; '
        'Stop-Process -InputObject $p"\r\n'
        'exit /b %errorlevel%\r\n'
    ).encode("ascii")


LINUX = b"""#!/bin/sh
set -eu
cd -- "$(dirname -- "$0")"
case "${1-}" in
  demo) shift; flag="--demo"; url="http://127.0.0.1:8791/web/" ;;
  '') flag="--native"; url="http://127.0.0.1:${STUDY_INBOX_PORT:-8789}/web/" ;;
  *) echo 'Usage: ./start.sh [demo]' >&2; exit 2 ;;
esac
printf 'Open %s\n' "$url"
exec ./study-inbox-gateway "$flag" "$@"
"""

def check_binary(data: bytes, target: str) -> None:
    if not 4096 <= len(data) <= 64 * 1024 * 1024:
        raise ValueError("unexpected executable size")
    if target == "windows-x64":
        if data[:2] != b"MZ":
            raise ValueError("expected a Windows PE file")
        pe, = struct.unpack_from("<I", data, 0x3C)
        if pe < 64 or pe + 94 > len(data):
            raise ValueError("invalid PE headers")
        if data[pe:pe+6] != b"PE\x00\x00\x64\x86" or data[pe+24:pe+26] != b"\x0b\x02":
            raise ValueError("expected an x86-64 PE32+ executable")
        flags, = struct.unpack_from("<H", data, pe + 22)
        if not flags & 2 or flags & 0x2000:
            raise ValueError("expected an executable, not a DLL")
    elif data[:6] != b"\x7fELF\x02\x01" or data[18:20] != b"\x3e\x00":
        raise ValueError("expected an x86-64 Linux ELF executable")


def package(binary: Path, target: str, output: Path, revision: str) -> None:
    if output.suffix.lower() != ".zip" or not re.fullmatch("[0-9a-f]{40}", revision):
        raise ValueError("specify .zip output and the full source commit SHA")
    data = binary.read_bytes()
    check_binary(data, target)
    executable = "study-inbox-gateway.exe" if target == "windows-x64" else "study-inbox-gateway"
    files = {executable: data, **{f"web/{name}": (ROOT / "web" / name).read_bytes() for name in WEB}}
    if target == "windows-x64":
        files.update({"Start.cmd": launcher("--native"), "Demo.cmd": launcher("--demo"), "Stop.cmd": stop_script()})
    else:
        files["start.sh"] = LINUX
    files["README.txt"] = README.encode("utf-8")
    hashes = {name: hashlib.sha256(value).hexdigest() for name, value in files.items()}
    files["build.json"] = (json.dumps({"target": target, "source_commit": revision, "sha256": hashes},
                                     ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    raw_zip = BytesIO()
    with ZipFile(raw_zip, "w") as archive:
        for name, value in sorted(files.items()):
            info = ZipInfo(f"{PACKAGE}/{name}", (2026, 12, 17, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (0o100755 if name in {executable, "start.sh"} else 0o100644) << 16
            archive.writestr(info, value, compress_type=ZIP_DEFLATED, compresslevel=6)
    # Do not replace an existing release artifact.
    with output.open("xb") as stream:
        stream.write(raw_zip.getbuffer())
        stream.flush()
        os.fsync(stream.fileno())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--target", choices=["windows-x64", "linux-x64"], required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    package(args.binary, args.target, args.output, args.revision)


if __name__ == "__main__":
    main()
