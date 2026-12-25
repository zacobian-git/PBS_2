; Inno Setup: iscc /DAppVersion=1.0.0 installer\setup.iss
; Installs for the current Windows user, so no administrator password is needed.
; The shop's data is in %LOCALAPPDATA%\PrakashBusinessSystem and is never touched here.

#define AppName "Prakash Business System"
#define AppExe "PrakashBusinessSystem.exe"

[Setup]
AppId={{7E0B5C2A-3D41-4E0B-9C55-1B6F0D8A2C71}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Prakash Systems
DefaultDirName={autopf}\{#AppName}
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
DisableDirPage=yes
CloseApplications=no
OutputDir=..\dist
OutputBaseFilename=PrakashSetup
SetupIconFile=..\static\images\app.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[InstallDelete]
; program files of the previous version
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\PrakashBusinessSystem\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"

[Run]
Filename: "{app}\{#AppExe}"; Description: "Open {#AppName}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#AppExe}"; Parameters: "--updated"; Flags: nowait skipifnotsilent

[Code]
const
  AppMutexName = 'PrakashBusinessSystem';

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Waited: Integer;
begin
  { An update starts this installer and then closes the app }
  Waited := 0;
  while CheckForMutexes(AppMutexName) and (Waited < 40) and (WizardSilent or (Waited = 0)) do
  begin
    Sleep(500);
    Waited := Waited + 1;
  end;
  if CheckForMutexes(AppMutexName) then
    Result := 'Prakash Business System is open. Close it and try again.'
  else
    Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  Result := not CheckForMutexes(AppMutexName);
  if not Result then
    MsgBox('Prakash Business System is open. Close it and try again.', mbError, MB_OK);
end;
