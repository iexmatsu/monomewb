@echo off
REM monomewb daemon launcher (background, silent, logs to daemon.log)

set "VENV_PY=C:\Users\houch\.workbuddy\binaries\python\envs\monomewb\Scripts\python.exe"
set "LOG=C:\Users\houch\WorkBuddy\WorkbuddyKeyboard\daemon.log"

if not exist "%VENV_PY%" (
    echo [ERROR] venv python not found: %VENV_PY%
    pause
    exit /b 1
)

echo Stopping ALL existing monomewb processes...
powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*monomewb*' } | ForEach-Object { Write-Host ('  killing PID ' + $_.ProcessId); Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"

REM small delay to let serialosc ports release before relaunch
timeout /t 1 /nobreak >nul

echo Starting monomewb daemon in background (log: %LOG%)...
REM daemon writes its own log file (daemon.py _install_file_logging), so no
REM stdout redirect here (redirecting would double-write the log).
start "" /B "%VENV_PY%" -u -m monomewb.daemon

echo Started. Run stop_daemon.bat to stop.
timeout /t 2 >nul
