; TankPilot Inno Setup 6 Installer Script
; Notes:
; 1. Uses PrivilegesRequired=lowest (per-user installation under %LOCALAPPDATA%\Programs\TankPilot).
; 2. Preserves %APPDATA%\TankPilot and %LOCALAPPDATA%\TankPilot across upgrades and uninstalls.
; 3. Unsigned builds may trigger Windows Defender SmartScreen ("Windows protected your PC");
;    click "More info" -> "Run anyway" only after verifying SHA256SUMS.txt.

#define MyAppName "TankPilot"
#define MyAppDisplayName "TankPilot 巅峰坦克助手"
#define MyAppVersion "0.1.0-alpha.1"
#define MyAppPublisher "TankPilot"
#define MyAppExeName "TankPilot.exe"
#define MyCaptureExeName "TankPilotCapture.exe"

[Setup]
AppId={{8E9A7C2D-4B5F-4A1E-9C6D-7F3E2A1B4C5D}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppDisplayName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DisableDirPage=no
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\release
OutputBaseFilename=TankPilot-v{#MyAppVersion}-setup-win64
SetupIconFile=..\assets\icons\tankpilot.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
InfoBeforeFile=..\release\README_RELEASE.md

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建 TankPilot 桌面快捷方式 (Create Desktop Shortcut)"; GroupDescription: "附加任务 (Additional tasks):"; Flags: unchecked
Name: "captureicon"; Description: "创建 TankPilot Capture 独立采集工具桌面快捷方式"; GroupDescription: "附加任务 (Additional tasks):"; Flags: unchecked

[Files]
; PyInstaller --onedir main application (includes TankPilotUpdateHelper.exe & assets)
Source: "..\dist\TankPilot\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Standalone TankPilot Capture tool (--onedir)
Source: "..\dist\TankPilotCapture\*"; DestDir: "{app}\TankPilotCapture"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\TankPilot"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{group}\TankPilot Capture"; Filename: "{app}\TankPilotCapture\{#MyCaptureExeName}"; IconFilename: "{app}\TankPilotCapture\{#MyCaptureExeName}"
Name: "{group}\卸载 TankPilot"; Filename: "{uninstallexe}"
Name: "{autodesktop}\TankPilot"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{autodesktop}\TankPilot Capture"; Filename: "{app}\TankPilotCapture\{#MyCaptureExeName}"; Tasks: captureicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "启动 {#MyAppName} (冷启动将强制展示用户协议)"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Never delete %APPDATA%\TankPilot or %LOCALAPPDATA%\TankPilot so user settings,
; presets, SQLite stats, and device identity remain preserved across upgrades.
Type: filesandordirs; Name: "{app}\__pycache__"
