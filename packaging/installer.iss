; Instalador de Windows para el Migrador de Flujos (Inno Setup 6).
; Se compila en GitHub Actions: iscc /DAppVersion=6.1.5 packaging\installer.iss
#ifndef AppVersion
  #define AppVersion "6.1.5"
#endif
#define AppName "Migrador de Flujos"
#define AppExe "Migrador de Flujos.exe"

[Setup]
AppId={{6F1D4B2E-9C3A-4E57-8B21-5A0C7D9E3F41}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=PF Alimentos - BI
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Instalación por usuario: no requiere administrador.
PrivilegesRequired=lowest
OutputDir=..\dist\installer
OutputBaseFilename=MigradorDeFlujos-Setup-{#AppVersion}
SetupIconFile=migrador.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
CloseApplications=yes

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"

[Tasks]
Name: "desktopicon"; Description: "Crear un acceso directo en el escritorio"; GroupDescription: "Accesos directos:"

[Files]
Source: "..\dist\{#AppExe}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\Desinstalar {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Abrir {#AppName}"; Flags: nowait postinstall skipifsilent

; La configuración, los respaldos y los logs viven en %APPDATA%\Migrador de Flujos
; y NO se borran al desinstalar. Las credenciales quedan en el Administrador de credenciales.
