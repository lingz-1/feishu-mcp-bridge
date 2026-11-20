; Feishu MCP per-user installer. OAuth/.env are stored in LOCALAPPDATA,
; outside {app}, and intentionally survive upgrades/uninstall.
#define MyAppName "Feishu MCP"
#define MyAppVersion "0.3.0"
#define MyAppExeName "FeishuMCP.exe"

[Setup]
AppId={{0F885C6C-22E0-4C99-9775-D981B1E3A120}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=Feishu MCP Bridge community project
DefaultDirName={localappdata}\Programs\FeishuMCP
DefaultGroupName=Feishu MCP
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir={#SourcePath}..\dist_install
OutputBaseFilename=FeishuMCP-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
UninstallDisplayIcon={app}\{#MyAppExeName}
SetupIconFile={#SourcePath}..\build\FeishuMCP.ico
UsePreviousAppDir=yes
CloseApplications=no
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面图标"; Flags: checkedonce

[Dirs]
; Create writable user-config directory before launching from Start Menu.
; Keep it (with .env and encrypted OAuth files) across uninstall/reinstall.
Name: "{localappdata}\FeishuMCP"; Flags: uninsneveruninstall

[Files]
Source: "{#SourcePath}..\dist\FeishuMCP\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Feishu MCP"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{localappdata}\FeishuMCP"
Name: "{autodesktop}\Feishu MCP"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{localappdata}\FeishuMCP"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "运行飞书 MCP（首次启动会提示配置）"; Flags: nowait postinstall skipifsilent
