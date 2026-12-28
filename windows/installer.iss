; Inno Setup: makes LSC-DJ-Sync-Setup-<version>.exe from dist\LSC DJ Sync.
; Run it from the main folder:  ISCC /DAppVersion=3.0.0 windows\installer.iss
;
; It installs for the current user only, so Windows asks for no administrator password. The lamps, settings,
; keys and recordings are not in the program folder but in %LOCALAPPDATA%\LSC DJ Sync (see lscdj/desktop.py),
; so an update never touches them.
;
; With /UPDATE=1 the running program started it itself (Install update in the app, see lscdj/updates.py): it then waits
; until the program has ended, and starts the new version when it is done.

#ifndef AppVersion
  #error Give the version: /DAppVersion=x.y.z
#endif
#define AppName "LSC DJ Sync"

[Setup]
AppId={{DC2F9FB2-239D-41B1-BE9A-0D5A8C26D5B1}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
DisableProgramGroupPage=yes
DisableDirPage=yes
DisableReadyPage=yes
WizardStyle=modern
SetupIconFile=..\lscdj\web\icon.ico
UninstallDisplayIcon={app}\{#AppName}.exe
UninstallDisplayName={#AppName}
Compression=lzma2/ultra64
SolidCompression=yes
OutputDir=..\dist
OutputBaseFilename=LSC-DJ-Sync-Setup-{#AppVersion}
; made by the running program (MUTEX in lscdj/desktop.py): the installer then asks to close it first
AppMutex=LSC-DJ-Sync-running

[Tasks]
Name: desktopicon; Description: "Put an icon on the desktop"

[InstallDelete]
; the packages of the previous version
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\{#AppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppName}.exe"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppName}.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppName}.exe"; Description: "Start {#AppName}"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#AppName}.exe"; Flags: nowait; Check: IsUpdate

[UninstallDelete]
; what the window itself stored (web page cache)
Type: filesandordirs; Name: "{localappdata}\{#AppName}\window"
; the installer and the log of the last update
Type: filesandordirs; Name: "{localappdata}\{#AppName}\update"

[Code]
function IsUpdate: Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

{ Runs before Setup looks for AppMutex. Still there after a minute: Setup then asks to close the program. }
function InitializeSetup: Boolean;
var
  Tries: Integer;
begin
  Result := True;
  if not IsUpdate then exit;
  Tries := 0;
  while CheckForMutexes('{#SetupSetting("AppMutex")}') and (Tries < 600) do begin
    Sleep(100);
    Tries := Tries + 1;
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Folder: String;
begin
  if CurUninstallStep <> usPostUninstall then exit;
  Folder := ExpandConstant('{localappdata}\{#AppName}');
  if UninstallSilent or not FileExists(Folder + '\settings.json') then exit;
  if MsgBox('Do you also want to delete your lamps, settings and Tuya keys?' + #13#10#13#10 +
            'Choose No if you want to install {#AppName} again later. Your recordings are always kept, in' + #13#10 +
            Folder, mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
  begin
    DelTree(Folder + '\*.json', False, True, False);
    DelTree(Folder + '\*.json.before', False, True, False);
    DeleteFile(Folder + '\lsc_dj.log');
    RemoveDir(Folder);   { only when nothing is left in it }
  end;
end;
