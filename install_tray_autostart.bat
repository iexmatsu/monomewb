@echo off
REM Install the monomewb TRAY app as a Windows logon autostart task.
REM The tray app runs silently (pythonw.exe, no console) on user logon,
REM sits in the system tray, and auto-starts the daemon (icon turns green).

REM Portable: venv lives in the project (.venv, created by "uv sync --extra dev").
set "VENV_PYW=%~dp0.venv\Scripts\pythonw.exe"
set "TASK_NAME=monomewb-tray"

if not exist "%VENV_PYW%" (
    echo [ERROR] pythonw.exe not found: %VENV_PYW%
    echo Run first:  uv sync --extra dev
    pause
    exit /b 1
)

echo Removing any existing task "%TASK_NAME%" (and legacy monomewb-daemon)...
schtasks /Delete /TN "%TASK_NAME%" /F 2>nul
schtasks /Delete /TN "monomewb-daemon" /F 2>nul

echo Creating autostart task "%TASK_NAME%" (runs on logon)...
schtasks /Create /TN "%TASK_NAME%" /SC ONLOGON /RL LIMITED /F ^
  /TR "\"%VENV_PYW%\" -m monomewb.tray"

echo.
echo Done. The monomewb tray icon will auto-start on next logon,
echo and it auto-starts the daemon (icon turns green).
echo.
echo To start it NOW without logging out, run start_tray.bat.
echo To remove autostart, run uninstall_tray_autostart.bat.
pause
