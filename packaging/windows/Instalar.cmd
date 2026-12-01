@echo off
setlocal
title Instalar Migrador de Flujos
set "SRC=%~dp0payload"
set "DEST=%LOCALAPPDATA%\Programs\Migrador de Flujos"

if not exist "%SRC%\python\pythonw.exe" (
  echo No se encontro la carpeta "payload".
  echo Descomprime el ZIP completo y ejecuta Instalar.cmd desde la carpeta descomprimida.
  pause
  exit /b 1
)

echo Instalando Migrador de Flujos para el usuario %USERNAME% ^(no requiere administrador^)...
echo Destino: %DEST%
echo.
echo Si el Migrador esta abierto, cierralo antes de continuar.
pause

robocopy "%SRC%" "%DEST%" /MIR /NFL /NDL /NJH /NJS /NP /R:2 /W:2 >nul
if %ERRORLEVEL% GEQ 8 (
  echo.
  echo No se pudieron copiar los archivos. Cierra el Migrador si esta abierto y vuelve a intentar.
  pause
  exit /b 1
)

rem Quita la marca "descargado de internet" para que Windows deje cargar los componentes de la ventana.
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-ChildItem -LiteralPath (Join-Path $env:LOCALAPPDATA 'Programs\Migrador de Flujos') -Recurse -File | Unblock-File -ErrorAction SilentlyContinue" >nul 2>&1

powershell -NoProfile -ExecutionPolicy Bypass -Command "$d = Join-Path $env:LOCALAPPDATA 'Programs\Migrador de Flujos'; $w = New-Object -ComObject WScript.Shell; foreach ($p in @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop'))) { $s = $w.CreateShortcut((Join-Path $p 'Migrador de Flujos.lnk')); $s.TargetPath = Join-Path $d 'python\pythonw.exe'; $s.Arguments = '-m migrador'; $s.WorkingDirectory = Join-Path $d 'app'; $s.IconLocation = (Join-Path $d 'migrador.ico'); $s.Description = 'Migrador de Flujos Tableau'; $s.Save() }"
if errorlevel 1 echo Aviso: no se pudieron crear los accesos directos. Puedes abrir "%DEST%\python\pythonw.exe -m migrador".

set /p VER=<"%DEST%\VERSION.txt"
set "KEY=HKCU\Software\Microsoft\Windows\CurrentVersion\Uninstall\MigradorDeFlujos"
reg add "%KEY%" /v DisplayName /d "Migrador de Flujos" /f >nul
reg add "%KEY%" /v DisplayVersion /d "%VER%" /f >nul
reg add "%KEY%" /v Publisher /d "PF Alimentos - BI" /f >nul
reg add "%KEY%" /v DisplayIcon /d "%DEST%\migrador.ico" /f >nul
reg add "%KEY%" /v InstallLocation /d "%DEST%" /f >nul
reg add "%KEY%" /v UninstallString /d "\"%DEST%\Desinstalar.cmd\"" /f >nul
reg add "%KEY%" /v NoModify /t REG_DWORD /d 1 /f >nul
reg add "%KEY%" /v NoRepair /t REG_DWORD /d 1 /f >nul

echo.
echo Instalacion completa (version %VER%).
echo Accesos directos creados en el menu Inicio y en el escritorio.
echo La configuracion, respaldos y logs se guardan en %APPDATA%\Migrador de Flujos
echo.
start "" /D "%DEST%\app" "%DEST%\python\pythonw.exe" -m migrador
pause
