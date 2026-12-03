@echo off
setlocal
title Plotline A-B comparison
set "PYTHONUTF8=1"
pushd "%~dp0.." || exit /b 1
if not exist ".venv\Scripts\python.exe" goto :missing
if not exist "rust-agent\target\release\plotline-engine.exe" (
    ".venv\Scripts\python.exe" -c "from scripts.launch_rust_edition import rust_engine; rust_engine()" || goto :failed
)
".venv\Scripts\python.exe" rust-agent\compare.py --workload loop --pairs 12 || goto :failed
echo.
".venv\Scripts\python.exe" rust-agent\compare.py --workload edit --pairs 12 || goto :failed
popd
pause
exit /b 0

:missing
echo This repository needs its Python environment in .venv.
:failed
popd
pause
exit /b 1
