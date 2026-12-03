@echo off
setlocal
title Plotline Rust
set "PYTHONUTF8=1"
set "ROOT=%~dp0"
if not exist "%ROOT%.venv\Scripts\python.exe" (
    echo Plotline Rust requires the repository's Python environment in .venv.
    pause
    exit /b 1
)
"%ROOT%.venv\Scripts\python.exe" "%ROOT%scripts\launch_rust_edition.py" %*
if errorlevel 1 (
    if "%~1"=="" pause
    exit /b 1
)
exit /b 0
