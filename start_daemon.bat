@echo off
REM monomewb daemon launcher (foreground, Ctrl+C to exit and clear grid)

REM Portable: venv lives in the project (.venv, created by "uv sync --extra dev").
set "VENV_PY=%~dp0.venv\Scripts\python.exe"

if not exist "%VENV_PY%" (
    echo [ERROR] venv python not found: %VENV_PY%
    echo Run first:  uv sync --extra dev
    pause
    exit /b 1
)

echo Starting monomewb daemon (foreground, Ctrl+C to exit)...
"%VENV_PY%" -u -m monomewb.daemon

pause
