@echo off
REM ============================================================
REM  start_workbuddy_normal.bat
REM  Launch WorkBuddy the normal way (no CDP debug port).
REM  Use this to switch back after using start_workbuddy_cdp.bat.
REM ============================================================

setlocal

set "WB_EXE=C:\Users\houch\AppData\Local\Programs\WorkBuddy\WorkBuddy.exe"

if not exist "%WB_EXE%" (
    echo [ERROR] WorkBuddy.exe not found: %WB_EXE%
    pause
    exit /b 1
)

echo Closing existing WorkBuddy processes...
taskkill /F /IM WorkBuddy.exe >nul 2>&1
timeout /t 2 /nobreak >nul

echo Starting WorkBuddy normally (no CDP port)...
start "" "%WB_EXE%"

echo.
echo Done. WorkBuddy is starting normally.
pause
exit /b 0
