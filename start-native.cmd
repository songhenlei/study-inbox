@echo off
title CourseSail - Rust Preview
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
rem Only use a freshly built native candidate, never the old bundled hybrid EXE.
set "GATEWAY=%~dp0rust-core\target\release\study-inbox-gateway.exe"
if not exist "%GATEWAY%" (
    echo Build first: cargo build --release --locked --manifest-path rust-core\Cargo.toml
    exit /b 1
)
if /i "%~1"=="demo" goto demo
if not "%~1"=="" (
    echo Usage: start-native.cmd [demo]
    exit /b 2
)
"%GATEWAY%" --native --open-browser
exit /b %errorlevel%

:demo
"%GATEWAY%" --demo --open-browser
exit /b %errorlevel%
