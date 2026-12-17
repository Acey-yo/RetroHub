; RetroHub für Windows – Inno-Setup-Skript
; Gebaut von server/windows/build.ps1 (GitHub Actions):
;   ISCC.exe /DAppVersion=0.7.0 /DBuild=<Ordner mit python, server, web, tools, VERSION> retrohub.iss
;
; Befehlszeile (z. B. für Tests): RetroHub-Setup.exe /VERYSILENT /ROOT=D:\RetroHub /CORES=mesen,snes9x
;   /SKIPDOWNLOADS (nichts nachladen)   /SKIPDRIVERS (ohne ViGEmBus und Sunshine)
;   /TYPE=full|server|player   /TASKS=share

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Build
  #define Build "..\..\build\windows"
#endif

[Setup]
AppId={{6F3B2C1E-8D4A-4E7B-9C21-5A7E0D3B4F12}
AppName=RetroHub
AppVersion={#AppVersion}
AppVerName=RetroHub {#AppVersion}
AppPublisher=RetroHub
AppPublisherURL=https://github.com/Acey-yo/RetroHub
AppSupportURL=https://github.com/Acey-yo/RetroHub/issues
DefaultDirName={autopf}\RetroHub
DefaultGroupName=RetroHub
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputBaseFilename=RetroHub-Setup
SetupIconFile=retrohub.ico
UninstallDisplayIcon={app}\server\windows\retrohub.ico
UninstallDisplayName=RetroHub
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
CloseApplications=no
SetupLogging=yes

[Languages]
Name: "de"; MessagesFile: "compiler:Languages\German.isl"

[CustomMessages]
de.RootTitle=Spieleordner
de.RootDesc=Wo sollen Spiele, BIOS-Dateien und Spielstände liegen?
de.RootText=RetroHub legt darin die Ordner roms (mit einem Unterordner je Konsole), bios und saves an. Vorhandene Dateien bleiben erhalten.
de.ShareTask=Spieleordner im Netzwerk freigeben (zum Kopieren von anderen Rechnern)
de.DesktopTask=Verknüpfung auf dem Desktop
de.SetupStatus=RetroHub wird eingerichtet: Treiber, Sunshine, RetroArch und Emulatoren werden geladen (das kann einige Minuten dauern) …
de.StartNow=RetroHub jetzt starten
de.PlayNow=RetroHub spielen
de.TypeFull=Server und Spielen auf diesem PC
de.TypeServer=Nur Server (Spiele bereitstellen und zum Fire TV streamen)
de.TypePlayer=Nur Spielen (RetroHub läuft schon auf einem anderen Rechner)
de.TypeCustom=Benutzerdefiniert
de.CompServer=RetroHub-Server: Spiele bereitstellen, zum Fire TV streamen, ESP32-Empfänger
de.CompPlayer=RetroHub spielen: Spiele an diesem PC spielen, auch von einem anderen RetroHub-Server

[Types]
Name: "full"; Description: "{cm:TypeFull}"
Name: "server"; Description: "{cm:TypeServer}"
Name: "player"; Description: "{cm:TypePlayer}"
Name: "custom"; Description: "{cm:TypeCustom}"; Flags: iscustom

[Components]
Name: "server"; Description: "{cm:CompServer}"; Types: full server
Name: "player"; Description: "{cm:CompPlayer}"; Types: full player

[Tasks]
Name: "share"; Description: "{cm:ShareTask}"; Flags: unchecked; Components: server
Name: "desktopicon"; Description: "{cm:DesktopTask}"; Flags: unchecked

[InstallDelete]
; alten Programmstand vollständig ersetzen (keine Reste alter Dateien)
Type: filesandordirs; Name: "{app}\server"
Type: filesandordirs; Name: "{app}\web"
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "{#Build}\python\*"; DestDir: "{app}\python"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#Build}\server\*"; DestDir: "{app}\server"; Flags: recursesubdirs createallsubdirs ignoreversion; Excludes: "__pycache__,*.pyc"
Source: "{#Build}\web\*"; DestDir: "{app}\web"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#Build}\tools\*"; DestDir: "{app}\tools"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "{#Build}\VERSION"; DestDir: "{app}"; Flags: ignoreversion
Source: "THIRD-PARTY.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\RetroHub spielen"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\server\windows\player.py"""; WorkingDir: "{app}\server"; IconFilename: "{app}\server\windows\retrohub.ico"; Comment: "Spiele im Vollbild auswählen und spielen"; Components: player
Name: "{group}\RetroHub-Einstellungen"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\server\windows\retrohub_launcher.py"" --open"; WorkingDir: "{app}\server"; IconFilename: "{app}\server\windows\retrohub.ico"; Comment: "RetroHub-Server starten und die Einstellungen öffnen"; Components: server
Name: "{group}\Spieleordner"; Filename: "{code:GetRoot}"; Components: server
Name: "{group}\RetroHub aktualisieren"; Filename: "{app}\python\python.exe"; Parameters: """{app}\server\windows\update_retrohub.py"""; WorkingDir: "{app}\server"; IconFilename: "{app}\server\windows\retrohub.ico"
Name: "{group}\RetroHub-Passwort zurücksetzen"; Filename: "{app}\python\python.exe"; Parameters: """{app}\server\windows\reset_password.py"""; WorkingDir: "{app}\server"; Components: server
Name: "{group}\RetroHub deinstallieren"; Filename: "{uninstallexe}"
; Server beim Anmelden im Hintergrund starten (Symbol im Infobereich)
Name: "{commonstartup}\RetroHub"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\server\windows\retrohub_launcher.py"""; WorkingDir: "{app}\server"; IconFilename: "{app}\server\windows\retrohub.ico"; Components: server
Name: "{autodesktop}\RetroHub spielen"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\server\windows\player.py"""; WorkingDir: "{app}\server"; IconFilename: "{app}\server\windows\retrohub.ico"; Tasks: desktopicon; Components: player
Name: "{autodesktop}\RetroHub-Einstellungen"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\server\windows\retrohub_launcher.py"" --open"; WorkingDir: "{app}\server"; IconFilename: "{app}\server\windows\retrohub.ico"; Tasks: desktopicon; Components: server and not player

[Run]
Filename: "{app}\python\python.exe"; Parameters: """{app}\server\windows\setup_windows.py"" --root ""{code:GetRoot}"" --components ""{code:GetComponents}"" --share ""{code:GetShare}"" {code:ExtraArgs}"; WorkingDir: "{app}\server"; StatusMsg: "{cm:SetupStatus}"; Flags: waituntilterminated
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\server\windows\retrohub_launcher.py"" --open"; WorkingDir: "{app}\server"; Description: "{cm:StartNow}"; Flags: postinstall nowait runasoriginaluser skipifsilent; Components: server
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\server\windows\player.py"""; WorkingDir: "{app}\server"; Description: "{cm:PlayNow}"; Flags: postinstall nowait runasoriginaluser skipifsilent unchecked; Components: player

[UninstallRun]
Filename: "{app}\python\python.exe"; Parameters: """{app}\server\windows\setup_windows.py"" --uninstall"; WorkingDir: "{app}\server"; Flags: runhidden waituntilterminated; RunOnceId: "RetroHubCleanup"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\server"
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\platform-tools"
Type: filesandordirs; Name: "{app}\moonlight"
Type: files; Name: "{app}\retrohub.json"

[Code]
var
  RootPage: TInputDirWizardPage;

function DefaultRoot(): String;
begin
  Result := ExpandConstant('{param:ROOT|}');
  if Result = '' then
    Result := GetPreviousData('Root', 'C:\RetroHub');
end;

procedure InitializeWizard();
begin
  RootPage := CreateInputDirPage(wpSelectDir, CustomMessage('RootTitle'), CustomMessage('RootDesc'),
    CustomMessage('RootText'), False, '');
  RootPage.Add('');
  RootPage.Values[0] := DefaultRoot();
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'Root', RootPage.Values[0]);
end;

function GetRoot(Param: String): String;
begin
  if Assigned(RootPage) then
    Result := RootPage.Values[0]
  else
    Result := DefaultRoot();
end;

function GetComponents(Param: String): String;
begin
  Result := '';
  if WizardIsComponentSelected('server') then
    Result := 'server';
  if WizardIsComponentSelected('player') then
  begin
    if Result <> '' then
      Result := Result + ',';
    Result := Result + 'player';
  end;
end;

{ Den Spieleordner fragt nur der Server ab }
function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := Assigned(RootPage) and (PageID = RootPage.ID) and not WizardIsComponentSelected('server');
end;

function GetShare(Param: String): String;
begin
  if WizardIsTaskSelected('share') then
    Result := 'RetroHub'
  else
    Result := '';
end;

function ExtraArgs(Param: String): String;
var
  Cores: String;
begin
  Result := '';
  Cores := ExpandConstant('{param:CORES|}');
  if Cores <> '' then
    Result := Result + ' --cores "' + Cores + '"';
  if ExpandConstant('{param:SKIPDOWNLOADS|0}') <> '0' then
    Result := Result + ' --skip-downloads';
  if ExpandConstant('{param:SKIPDRIVERS|0}') <> '0' then
    Result := Result + ' --skip-drivers';
end;

{ Laufendes RetroHub (Server, Input-Daemon, Player, Moonlight) vor dem Ersetzen der Dateien beenden }
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  PidFile, AppDir: String;
  Pid: AnsiString;
  Code: Integer;
begin
  Result := '';
  PidFile := AddBackslash(GetRoot('')) + 'data\run\launcher.pid';
  if LoadStringFromFile(PidFile, Pid) then
  begin
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/PID ' + Trim(String(Pid)) + ' /T /F', '', SW_HIDE,
      ewWaitUntilTerminated, Code);
    DeleteFile(PidFile);
  end;
  AppDir := ExpandConstant('{app}');
  if DirExists(AppDir) then
  begin
    Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
      '-NoProfile -NonInteractive -Command "Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like ''' +
      AppDir + '\*'' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"',
      '', SW_HIDE, ewWaitUntilTerminated, Code);
    Sleep(1000);
  end;
end;
