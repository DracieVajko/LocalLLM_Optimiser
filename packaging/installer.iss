; The Windows installer: one file, for the current user, without administrator
; rights. packaging/pack.sh builds it from the same folder as the ZIP:
;
;   ISCC /DVersion=1.12.0 packaging\installer.iss
;
; The program updates itself in {app}, so the uninstaller also removes what an
; update has added. Results and settings in %LOCALAPPDATA%\LLMOptimiser stay.

#ifndef Version
  #error Version is missing
#endif

[Setup]
AppId={{6E0B5C1B-4F0C-4E57-9D0A-3B8C2A7E51F4}
AppName=LLMOptimiser
AppVersion={#Version}
AppVerName=LLMOptimiser
AppPublisher=LLMOptimiser project
AppPublisherURL=https://github.com/DracieVajko/LocalLLM_Optimiser
VersionInfoVersion={#Version}
DefaultDirName={localappdata}\Programs\LLMOptimiser
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\LICENSE
SetupIconFile=..\assets\llmoptimiser.ico
UninstallDisplayIcon={app}\LLMOptimiser.exe
OutputDir=..\dist\release
OutputBaseFilename=llmoptimiser-windows-x86_64-setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "sk"; MessagesFile: "compiler:Languages\Slovak.isl"
Name: "cs"; MessagesFile: "compiler:Languages\Czech.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"
Name: "pl"; MessagesFile: "compiler:Languages\Polish.isl"
Name: "hu"; MessagesFile: "compiler:Languages\Hungarian.isl"
Name: "uk"; MessagesFile: "compiler:Languages\Ukrainian.isl"
Name: "es"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "fr"; MessagesFile: "compiler:Languages\French.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\engine"

[Files]
Source: "..\dist\release\LLMOptimiser\*"; DestDir: "{app}"; Excludes: "Add to Start menu.cmd"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\LLMOptimiser"; Filename: "{app}\LLMOptimiser.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\LLMOptimiser"; Filename: "{app}\LLMOptimiser.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\LLMOptimiser.exe"; Description: "{cm:LaunchProgram,LLMOptimiser}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}\engine"
Type: filesandordirs; Name: "{app}\engine.old"
Type: files; Name: "{app}\*.old"
Type: files; Name: "{app}\Add to Start menu.cmd"

[Code]
{ A running program cannot be opened for writing. }
function IsRunning(const Path: String): Boolean;
var
  Stream: TFileStream;
begin
  Result := False;
  if FileExists(Path) then
    try
      Stream := TFileStream.Create(Path, fmOpenReadWrite or fmShareDenyNone);
      Stream.Free;
    except
      Result := True;
    end;
end;

function InitializeUninstall(): Boolean;
begin
  Result := True;
  while Result and (IsRunning(ExpandConstant('{app}\LLMOptimiser.exe'))
    or IsRunning(ExpandConstant('{app}\engine\llmoptimiser-engine.exe'))) do
    Result := SuppressibleMsgBox(FmtMessage(SetupMessage(msgUninstallAppRunningError), ['LLMOptimiser']),
      mbError, MB_OKCANCEL, IDCANCEL) = IDOK;
end;
