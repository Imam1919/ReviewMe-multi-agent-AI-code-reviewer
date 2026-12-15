@echo off
REM Stops the windows opened by start-reviewbot.bat (and the processes inside them).
taskkill /FI "WINDOWTITLE eq reviewbot server*" /T /F >nul 2>&1
taskkill /FI "WINDOWTITLE eq reviewbot webhooks*" /T /F >nul 2>&1
echo reviewbot stopped.
timeout /t 2 /nobreak >nul
