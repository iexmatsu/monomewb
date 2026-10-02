@echo off
REM Stop all monomewb processes (daemon and mcp_server), matching both python.exe and pythonw.exe

echo Stopping monomewb processes...

powershell -NoProfile -Command "Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" | Where-Object { $_.CommandLine -like '*monomewb*' } | ForEach-Object { Write-Host ('Killing PID ' + $_.ProcessId + ' (' + $_.Name + ')'); Stop-Process -Id $_.ProcessId -Force }"

echo Done.
timeout /t 2 >nul
