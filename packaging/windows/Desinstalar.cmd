@echo off
setlocal
title Desinstalar Migrador de Flujos
set "DEST=%LOCALAPPDATA%\Programs\Migrador de Flujos"
set "COPY=%TEMP%\MigradorDeFlujos-Desinstalar.cmd"

rem Se ejecuta desde %TEMP% para poder borrar la carpeta de instalacion.
if not "%~1"=="--desde-temp" (
  copy /y "%~f0" "%COPY%" >nul
  start "" cmd /c ""%COPY%" --desde-temp"
  exit /b
)

echo Se desinstalara Migrador de Flujos de %DEST%
echo Cierra el Migrador si esta abierto.
pause

powershell -NoProfile -ExecutionPolicy Bypass -Command "foreach ($p in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))) { Remove-Item -LiteralPath (Join-Path $p 'Migrador de Flujos.lnk') -ErrorAction SilentlyContinue }"
rmdir /s /q "%DEST%"
reg delete "HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\MigradorDeFlujos" /f >nul 2>&1

echo.
echo Migrador de Flujos fue desinstalado.
echo Tus datos (configuracion, respaldos y logs) siguen en %APPDATA%\Migrador de Flujos
echo y tus credenciales en el Administrador de credenciales de Windows. Borralos a mano si ya no los necesitas.
pause
