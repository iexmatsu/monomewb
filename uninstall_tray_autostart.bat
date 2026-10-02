@echo off
REM Remove the monomewb tray autostart task.
set "TASK_NAME=monomewb-tray"
echo Removing autostart task "%TASK_NAME%"...
schtasks /Delete /TN "%TASK_NAME%" /F
echo Done.
pause
