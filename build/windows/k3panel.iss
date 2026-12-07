; Inno Setup script for the k3panel Windows installer.
; Compiled by the CI workflow (.github/workflows/build.yml) after PyInstaller
; produces dist\k3panel.exe. Paths are relative to the repo root (SourceDir).

#define MyAppName "k3panel"
; Version may be overridden from the build: ISCC /DMyAppVersion=1.2.3 ...
#ifndef MyAppVersion
  #define MyAppVersion "0.2.0"
#endif
#define MyAppPublisher "NK8O"
#define MyAppExeName "k3panel.exe"

[Setup]
AppId={{B1F6B3C2-7A3E-4C2E-9E1A-0C3A1D2E4F50}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
SourceDir=..\..
OutputDir=installer
OutputBaseFilename=k3panel-setup
Compression=lzma2
SolidCompression=yes
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern
SetupIconFile=assets\k3panel.ico

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
