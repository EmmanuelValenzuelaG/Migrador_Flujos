@echo off
setlocal
chcp 65001 >nul
echo ACTUALIZACION PF - TEMAS CLARO Y OSCURO POR USUARIO
echo Cierra la aplicacion antes de continuar.
echo Se conservaran tus conexiones, credenciales y correccion de certificados.
echo.
set "PF_TARGET=%~1"
if not defined PF_TARGET set /p "PF_TARGET=Pega la carpeta que contiene flow_app.py y presiona Enter: "
set "PF_TARGET=%PF_TARGET:"=%"
if not exist "%PF_TARGET%\flow_app.py" (
  echo No se encontro flow_app.py en esa carpeta.
  pause
  exit /b 1
)
if not exist "%PF_TARGET%\.venv\Scripts\python.exe" (
  echo No se encontro el Python de tu entorno .venv.
  pause
  exit /b 1
)
"%PF_TARGET%\.venv\Scripts\python.exe" "%~dp0instalar_interfaz.py" "%PF_TARGET%"
if errorlevel 1 (
  pause
  exit /b 1
)
pause
