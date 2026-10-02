@echo off
REM monomewb daemon launcher (foreground, Ctrl+C to exit and clear grid)

set "VENV_PY=C:\Users\houch\.workbuddy\binaries\python\envs\monomewb\Scripts\python.exe"

if not exist "%VENV_PY%" (
    echo [ERROR] venv python not found: %VENV_PY%
    echo Make sure the venv exists per project docs.
    pause
    exit /b 1
)

echo Starting monomewb daemon (foreground, Ctrl+C to exit)...
"%VENV_PY%" -u -m monomewb.daemon

pause
