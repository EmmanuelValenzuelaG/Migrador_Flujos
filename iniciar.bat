@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Primero ejecuta: py -3.14 -m venv .venv
  echo Luego: .venv\Scripts\python.exe -m pip install -r requirements.lock
  pause
  exit /b 1
)
.venv\Scripts\python.exe scripts\preflight.py --config
if errorlevel 1 (
  echo Corrige la configuracion indicada antes de iniciar.
  pause
  exit /b 1
)
.venv\Scripts\python.exe flow_app.py
pause
