@echo off
REM Remove the monomewb daemon autostart task.

set "TASK_NAME=monomewb-daemon"

echo Removing autostart task "%TASK_NAME%"...
schtasks /Delete /TN "%TASK_NAME%" /F 2>nul

if %errorlevel%==0 (
    echo Done. Autostart removed.
) else (
    echo Task "%TASK_NAME%" was not found (nothing to remove).
)

pause
