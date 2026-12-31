@echo off
setlocal
cd /d "%~dp0"

if not exist .venv\Scripts\python.exe (
  echo Virtual environment not found. Run setup.bat first.
  exit /b 1
)
if not exist .env copy /Y .env.example .env >nul
if not exist data mkdir data
if not exist secrets mkdir secrets

.venv\Scripts\python.exe -m streamlit run app.py --server.address 127.0.0.1
endlocal

