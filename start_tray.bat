@echo off
REM monomewb tray launcher: a Windows system-tray app that manages the daemon.
REM Replaces manual start_daemon.bat / start_daemon_hidden.bat / stop_daemon.bat.
REM Runs with pythonw.exe (no console window) and goes straight to the tray.

REM Portable: venv lives in the project (.venv, created by "uv sync --extra dev").
set "VENV_PYW=%~dp0.venv\Scripts\pythonw.exe"

if not exist "%VENV_PYW%" (
    echo [ERROR] pythonw.exe not found: %VENV_PYW%
    echo Run first:  uv sync --extra dev
    pause
    exit /b 1
)

echo Stopping ALL existing monomewb processes (avoid double daemon)...
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*monomewb*' } | ForEach-Object { Write-Host ('  killing PID ' + $_.ProcessId); Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"

REM small delay to let serialosc ports release before relaunch
timeout /t 1 /nobreak >nul

echo Starting monomewb tray icon (no window)...
start "" "%VENV_PYW%" -m monomewb.tray

echo.
echo Started. Look for the monomewb icon in the system tray (bottom-right corner).
echo Right-click it for: Start Daemon / Stop Daemon / Quit.
echo Icon is GREEN when the daemon is running, GRAY when stopped.
timeout /t 3 >nul
