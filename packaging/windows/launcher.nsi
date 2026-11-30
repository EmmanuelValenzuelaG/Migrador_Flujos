; "Migrador de Flujos.exe": lanzador sin consola del Python embebido.
; Reenvía los argumentos (por ejemplo --importar "C:\ruta\5.1.1").
Unicode true
!include "FileFunc.nsh"
!ifndef OUTFILE
  !define OUTFILE "Migrador de Flujos.exe"
!endif
!ifndef VERSION
  !define VERSION "6.1.1"
!endif
Name "Migrador de Flujos"
OutFile "${OUTFILE}"
!ifndef ICON
  !define ICON "..\migrador.ico"
!endif
Icon "${ICON}"
RequestExecutionLevel user
SilentInstall silent
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "Migrador de Flujos"
VIAddVersionKey "FileDescription" "Migrador de Flujos Tableau"
VIAddVersionKey "CompanyName" "PF Alimentos - BI"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "PF Alimentos"

Section
  IfFileExists "$EXEDIR\python\pythonw.exe" +3 0
    MessageBox MB_ICONSTOP "No se encontró el entorno de la aplicación en $EXEDIR\python.$\r$\nReinstala el Migrador de Flujos."
    Quit
  ${GetParameters} $0
  SetOutPath "$EXEDIR\app"
  Exec '"$EXEDIR\python\pythonw.exe" -m migrador $0'
SectionEnd
