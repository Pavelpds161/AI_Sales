@echo off
setlocal
cd /d "%~dp0"

py -3.12 -m venv .venv
if errorlevel 1 (
  echo Failed to create the Python virtual environment.
  exit /b 1
)

.venv\Scripts\python.exe -m pip install --upgrade pip
if errorlevel 1 exit /b 1
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 exit /b 1

if not exist .env copy /Y .env.example .env >nul
if not exist data mkdir data
if not exist secrets mkdir secrets

echo Setup complete. Start the app with run.bat
endlocal

