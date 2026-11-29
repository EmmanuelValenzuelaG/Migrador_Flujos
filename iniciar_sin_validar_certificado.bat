@echo off
setlocal
cd /d "%~dp0"
echo ADVERTENCIA: Este inicio omite validar el certificado HTTPS de Tableau.
echo Usar solo temporalmente en el entorno corporativo autorizado.
echo La aplicacion seguira usando HTTPS, pero no comprobara la identidad del servidor.
set "FLOW_TABLEAU_INSECURE_ONCE=1"
call iniciar.bat
endlocal
