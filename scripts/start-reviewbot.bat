@echo off
REM Starts reviewbot on this computer: the server and the smee webhook forwarder, each in its
REM own window, then opens the dashboard. Close both windows (or run stop-reviewbot.bat) to stop.
title Starting reviewbot
cd /d "%~dp0.."

if not exist ".venv\Scripts\uvicorn.exe" (
  echo The Python environment is missing. Run setup.bat in the project folder first.
  pause
  exit /b 1
)

set "SMEE_URL="
for /f "usebackq tokens=1,* delims==" %%a in (`findstr /b /c:"SMEE_URL=" .env`) do set "SMEE_URL=%%b"
if not defined SMEE_URL (
  echo Add your smee channel to the .env file, for example:
  echo SMEE_URL=https://smee.io/your-channel
  pause
  exit /b 1
)

netstat -ano | findstr /r /c:":8000 .*LISTENING" >nul
if not errorlevel 1 (
  echo Something is already using port 8000, so reviewbot is probably already running.
  echo Close the old "reviewbot server" window, or run stop-reviewbot.bat, then try again.
  pause
  exit /b 1
)

start "reviewbot server" cmd /k ".venv\Scripts\alembic upgrade head && .venv\Scripts\uvicorn reviewbot.server.api:app --reload"
start "reviewbot webhooks (smee)" cmd /k "smee -u %SMEE_URL% -t http://127.0.0.1:8000/webhooks/github"

echo Waiting for the server to start...
timeout /t 8 /nobreak >nul
start "" "http://localhost:8000"
