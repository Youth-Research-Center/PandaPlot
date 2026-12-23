; Inno Setup script for the PandaPlot setup wizard (Inno Setup 6.3 or newer).
; Compile it through scripts/build_windows_packages.py, which passes these defines:
;   AppVersion      version shown to the user, e.g. 1.2.0-rc1
;   NumericVersion  four-part version for the file properties, e.g. 1.2.0.0
;   SourceDir       folder that holds PandaPlot.exe and its libraries
;   OutputDir       folder the setup program is written to

#ifndef AppVersion
  #error Compile this script with scripts/build_windows_packages.py
#endif

#define AppName "PandaPlot"
#define AppExe "PandaPlot.exe"
#define ProgId "PandaPlot.Project"
#define RepoRoot AddBackslash(SourcePath) + "..\.."
#define RepoUrl "https://github.com/Youth-Research-Center/PandaPlot"

[Setup]
; Identifies the program to Windows. Never change it: upgrades and uninstall find the old version through it.
AppId={{6E0C6A3B-5B0F-4E57-9C39-0B6E5D3B7A41}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Youth Research Center
AppPublisherURL={#RepoUrl}
AppSupportURL={#RepoUrl}/issues
AppUpdatesURL={#RepoUrl}/releases
VersionInfoVersion={#NumericVersion}
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
SetupIconFile={#RepoRoot}\pandaplot\gui\resources\icons\app_icon.ico
LicenseFile={#RepoRoot}\LICENSE
WizardStyle=modern
DisableWelcomePage=no
; The first question is "only for me" (no administrator rights, %LocalAppData%\Programs) or "all users" (Program Files).
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Windows 10 1809, the oldest version Qt 6 supports.
MinVersion=10.0.17763
ChangesAssociations=yes
Compression=lzma2/max
SolidCompression=yes
OutputDir={#OutputDir}
OutputBaseFilename={#AppName}-{#AppVersion}-Setup

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "fileassoc"; Description: "Open .pplot project files with {#AppName}"; GroupDescription: "File types:"

[InstallDelete]
; The app lists every project it finds in "examples", so an example removed in a newer version must not stay behind.
Type: filesandordirs; Name: "{app}\examples"; Check: IsUpgrade

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#RepoRoot}\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "{#RepoRoot}\THIRD_PARTY_NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Registry]
Root: HKA; Subkey: "Software\Classes\.pplot"; ValueType: string; ValueName: ""; ValueData: "{#ProgId}"; Flags: uninsdeletevalue uninsdeletekeyifempty; Tasks: fileassoc
Root: HKA; Subkey: "Software\Classes\.pplot\OpenWithProgids"; ValueType: string; ValueName: "{#ProgId}"; ValueData: ""; Flags: uninsdeletevalue uninsdeletekeyifempty; Tasks: fileassoc
Root: HKA; Subkey: "Software\Classes\{#ProgId}"; ValueType: string; ValueName: ""; ValueData: "PandaPlot project"; Flags: uninsdeletekey; Tasks: fileassoc
Root: HKA; Subkey: "Software\Classes\{#ProgId}\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\{#AppExe},0"; Tasks: fileassoc
Root: HKA; Subkey: "Software\Classes\{#ProgId}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""; Tasks: fileassoc

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[Code]
// Only clean up inside a folder that already holds PandaPlot: the user may pick any folder, including one with other files.
function IsUpgrade: Boolean;
begin
  Result := FileExists(ExpandConstant('{app}\{#AppExe}'));
end;
