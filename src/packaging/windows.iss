[Setup]
AppId=SuperExpertDoctor.RemoteAnything
AppName=RemoteAnything
AppVersion={#AppVersion}
AppPublisher=SuperExpertDoctor
AppPublisherURL=https://github.com/SuperExpertDoctor/RemoteAnything
DefaultDirName={localappdata}\Programs\RemoteAnything
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64
ArchitecturesInstallIn64BitMode=x64
SetupIconFile=..\app.ico
UninstallDisplayIcon={app}\RemoteAnything.exe
OutputDir={#PackageDir}
OutputBaseFilename=RemoteAnything-Setup-x64
Compression=lzma2/fast
SolidCompression=yes
WizardStyle=modern
DisableWelcomePage=no
CloseApplications=yes
UsePreviousAppDir=yes
AppMutex=Local\SuperExpertDoctor.RemoteAnything.Installed
RestartApplications=no

[Tasks]
Name: "desktop"; Description: "Create a desktop shortcut"; Flags: unchecked
Name: "autorun"; Description: "Start in the notification area when I sign in"; Flags: unchecked

[Files]
Source: "{#PackageDir}\fast\RemoteAnything.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#PackageDir}\fast\_runtime\*"; DestDir: "{app}\_runtime"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "installed.flag"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\RemoteAnything"; Filename: "{app}\RemoteAnything.exe"
Name: "{userdesktop}\RemoteAnything"; Filename: "{app}\RemoteAnything.exe"; Tasks: desktop

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "RemoteAnything"; ValueData: """{app}\RemoteAnything.exe"" --tray"; Tasks: autorun; Check: FreshInstall

[Run]
Filename: "{app}\RemoteAnything.exe"; Description: "Launch RemoteAnything"; Flags: nowait postinstall skipifsilent

[Code]
#include "maintenance.iss"
