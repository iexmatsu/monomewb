@echo off
REM Install monomewb daemon as a Windows logon autostart task.
REM Runs silently (pythonw.exe, no console) on user logon.
REM Output is redirected to daemon.log.

set "VENV_PYW=C:\Users\houch\.workbuddy\binaries\python\envs\monomewb\Scripts\pythonw.exe"
set "LOG=C:\Users\houch\WorkBuddy\WorkbuddyKeyboard\daemon.log"
set "TASK_NAME=monomewb-daemon"

if not exist "%VENV_PYW%" (
    echo [ERROR] pythonw.exe not found: %VENV_PYW%
    pause
    exit /b 1
)

echo Removing any existing task "%TASK_NAME%"...
schtasks /Delete /TN "%TASK_NAME%" /F 2>nul

echo Creating autostart task "%TASK_NAME%" (runs on logon)...
schtasks /Create /TN "%TASK_NAME%" /SC ONLOGON /RL LIMITED /F ^
  /TR "\"%VENV_PYW%\" -u -m monomewb.daemon >> \"%LOG%\" 2>&1"

echo.
echo Done. The daemon will auto-start silently on next logon.
echo Logs go to: %LOG%
echo.
echo To start it NOW without logging out, run start_daemon_hidden.bat.
echo To remove autostart, run uninstall_autostart.bat.
pause
