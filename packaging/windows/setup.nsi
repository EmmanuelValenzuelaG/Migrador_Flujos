; Instalador por usuario del Migrador de Flujos (no requiere administrador).
Unicode true
!include "MUI2.nsh"
!include "Sections.nsh"
!include "LogicLib.nsh"
!ifndef VERSION
  !define VERSION "6.1.0"
!endif
!ifndef PAYLOAD
  !define PAYLOAD "..\..\build\windows\payload"
!endif
!ifndef OUTFILE
  !define OUTFILE "..\..\dist\MigradorDeFlujos-Setup-${VERSION}.exe"
!endif
!define APP "Migrador de Flujos"
!define UNINSTKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\MigradorDeFlujos"

Name "${APP} ${VERSION}"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\Programs\${APP}"
RequestExecutionLevel user
SetCompressor /SOLID lzma
ManifestDPIAware true
VIProductVersion "${VERSION}.0"
VIAddVersionKey "ProductName" "${APP}"
VIAddVersionKey "FileDescription" "Instalador de ${APP}"
VIAddVersionKey "CompanyName" "PF Alimentos - BI"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "ProductVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "PF Alimentos"

Var ImportDir

!define MUI_ICON "..\migrador.ico"
!define MUI_UNICON "..\migrador.ico"
!define MUI_ABORTWARNING
!define MUI_WELCOMEPAGE_TEXT "Se instalará ${APP} ${VERSION} sólo para tu usuario.$\r$\n$\r$\nNo necesita permisos de administrador ni conexión a internet.$\r$\n$\r$\nSi el Migrador está abierto, ciérralo antes de continuar."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS

!define MUI_PAGE_HEADER_TEXT "Configuración de la versión 5.1.1"
!define MUI_PAGE_HEADER_SUBTEXT "Elige la carpeta donde está instalado el Migrador 5.1.1 (la que contiene el archivo .env)."
!define MUI_DIRECTORYPAGE_TEXT_TOP "Se copiarán el .env y la carpeta data (respaldos y preferencias). Los PATs y la clave Oracle se guardarán en el Administrador de credenciales de Windows. Tu carpeta 5.1.1 no se modifica."
!define MUI_DIRECTORYPAGE_TEXT_DESTINATION "Carpeta del Migrador 5.1.1"
!define MUI_DIRECTORYPAGE_VARIABLE $ImportDir
!define MUI_PAGE_CUSTOMFUNCTION_PRE SkipImportPage
!define MUI_PAGE_CUSTOMFUNCTION_LEAVE CheckImportDir
!insertmacro MUI_PAGE_DIRECTORY

!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN
!define MUI_FINISHPAGE_RUN_TEXT "Abrir ${APP}"
!define MUI_FINISHPAGE_RUN_FUNCTION RunApp
!insertmacro MUI_PAGE_FINISH

!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "Spanish"

Section "Programa" SecApp
  SectionIn RO
  SetOutPath "$INSTDIR"
  ; Reemplaza la versión anterior del programa (los datos viven en %APPDATA% y no se tocan).
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\app"
  File /r "${PAYLOAD}\*"
  Delete "$INSTDIR\Desinstalar.cmd"
  WriteUninstaller "$INSTDIR\Desinstalar.exe"

  SetShellVarContext current
  CreateShortCut "$SMPROGRAMS\${APP}.lnk" "$INSTDIR\${APP}.exe" "" "$INSTDIR\${APP}.exe" 0
  CreateShortCut "$DESKTOP\${APP}.lnk" "$INSTDIR\${APP}.exe" "" "$INSTDIR\${APP}.exe" 0

  WriteRegStr HKCU "${UNINSTKEY}" "DisplayName" "${APP}"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${UNINSTKEY}" "Publisher" "PF Alimentos - BI"
  WriteRegStr HKCU "${UNINSTKEY}" "DisplayIcon" "$INSTDIR\${APP}.exe"
  WriteRegStr HKCU "${UNINSTKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNINSTKEY}" "UninstallString" '"$INSTDIR\Desinstalar.exe"'
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNINSTKEY}" "NoRepair" 1
SectionEnd

Section /o "Importar configuración de la versión 5.1.1" SecImport
SectionEnd

LangString DESC_App ${LANG_SPANISH} "El Migrador de Flujos con su propio Python. Crea accesos directos en Inicio y en el escritorio."
LangString DESC_Import ${LANG_SPANISH} "Copia la configuración, los respaldos y las preferencias de tu instalación 5.1.1. Si ya habías abierto esta versión, completa solo lo que falte (no reemplaza nada). Deja marcada «Abrir» al final para que se aplique."
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SecApp} $(DESC_App)
  !insertmacro MUI_DESCRIPTION_TEXT ${SecImport} $(DESC_Import)
!insertmacro MUI_FUNCTION_DESCRIPTION_END

Function .onInit
  StrCpy $ImportDir "$DOCUMENTS\Migrador_Flujos_v5.1.1"
FunctionEnd

Function SkipImportPage
  ${IfNot} ${SectionIsSelected} ${SecImport}
    Abort
  ${EndIf}
FunctionEnd

Function CheckImportDir
  IfFileExists "$ImportDir\.env" +3 0
    MessageBox MB_ICONEXCLAMATION "No se encontró un archivo .env en$\r$\n$ImportDir$\r$\n$\r$\nElige la carpeta del Migrador 5.1.1."
    Abort
FunctionEnd

Function RunApp
  SetOutPath "$INSTDIR\app"
  ${If} ${SectionIsSelected} ${SecImport}
    Exec '"$INSTDIR\${APP}.exe" --importar "$ImportDir"'
  ${Else}
    Exec '"$INSTDIR\${APP}.exe"'
  ${EndIf}
FunctionEnd

Section "Uninstall"
  SetShellVarContext current
  Delete "$SMPROGRAMS\${APP}.lnk"
  Delete "$DESKTOP\${APP}.lnk"
  RMDir /r "$INSTDIR\python"
  RMDir /r "$INSTDIR\app"
  Delete "$INSTDIR\${APP}.exe"
  Delete "$INSTDIR\migrador.ico"
  Delete "$INSTDIR\VERSION.txt"
  Delete "$INSTDIR\Desinstalar.exe"
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "${UNINSTKEY}"
  MessageBox MB_ICONINFORMATION "${APP} fue desinstalado.$\r$\n$\r$\nTu configuración, respaldos y logs siguen en %APPDATA%\${APP} y tus credenciales en el Administrador de credenciales de Windows."
SectionEnd
