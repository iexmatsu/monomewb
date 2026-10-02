@echo off
REM ============================================================
REM  start_workbuddy_cdp.bat
REM  Launch WorkBuddy with Chrome DevTools Protocol (CDP) port open,
REM  so the monome grid can switch the focused session via CDP.
REM
REM  Usage:
REM    - Close WorkBuddy first (this script kills it automatically).
REM    - Run this bat. WorkBuddy restarts with --remote-debugging-port=9222.
REM    - After startup, verify:  http://127.0.0.1:9222/json
REM  Restore normal startup (no CDP): launch WorkBuddy from your normal
REM  shortcut, or run start_workbuddy_normal.bat
REM ============================================================

setlocal

set "WB_EXE=C:\Users\houch\AppData\Local\Programs\WorkBuddy\WorkBuddy.exe"
set "CDP_PORT=9222"

if not exist "%WB_EXE%" (
    echo [ERROR] WorkBuddy.exe not found: %WB_EXE%
    pause
    exit /b 1
)

echo.
echo ============================================
echo  Starting WorkBuddy with CDP port %CDP_PORT%
echo ============================================
echo.

echo [1/3] Closing existing WorkBuddy processes...
taskkill /F /IM WorkBuddy.exe >nul 2>&1
timeout /t 2 /nobreak >nul

echo [2/3] Launching WorkBuddy with remote debugging...
start "" "%WB_EXE%" --remote-debugging-port=%CDP_PORT%

echo [3/3] Waiting for CDP endpoint to come up...
set /a TRIES=0
:waitloop
timeout /t 1 /nobreak >nul
set /a TRIES+=1
REM  Check the CDP json endpoint with PowerShell (curl alias)
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:%CDP_PORT%/json' -UseBasicParsing -TimeoutSec 2; exit 0 } catch { exit 1 }" >nul 2>&1
if %ERRORLEVEL%==0 goto ready
if %TRIES% GEQ 20 goto timeout
goto waitloop

:ready
echo.
echo ============================================
echo  CDP is UP at http://127.0.0.1:%CDP_PORT%
echo ============================================
echo.
echo  Verify targets with:
echo    http://127.0.0.1:%CDP_PORT%/json
echo.
echo  NOTE: Keep this console behavior in mind --
echo        WorkBuddy now runs with debugging open.
echo        To go back to normal (no CDP), close WorkBuddy
echo        and run  start_workbuddy_normal.bat  (or your
echo        regular shortcut).
echo.
pause
exit /b 0

:timeout
echo.
echo [WARN] CDP endpoint did not respond within %TRIES% seconds.
echo        WorkBuddy may have started without the port, or it is
echo        slow to boot. Check manually:  http://127.0.0.1:%CDP_PORT%/json
echo.
pause
exit /b 1
