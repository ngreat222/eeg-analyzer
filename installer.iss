; BIAWWT 安装包（Inno Setup 脚本）
; 由 build_exe.py --installer 调用：先用 PyInstaller 打包到 D:\BIAWWT\BIAWWT，再把整个文件夹做成一个安装程序。
; 手动编译：ISCC.exe /DMyAppVersion=2.1.2 installer.iss

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#ifndef DistDir
  #define DistDir "D:\BIAWWT\BIAWWT"
#endif
#ifndef OutDir
  #define OutDir "D:\BIAWWT_安装包"
#endif
#define MyAppName "BIAWWT"
#define MyAppExe "BIAWWT.exe"

[Setup]
AppId={{6E3B7C2A-5D41-4F0B-9A8E-3EE2A1F0C0DE}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppName}
VersionInfoProductName={#MyAppName}
VersionInfoDescription={#MyAppName} 安装程序
VersionInfoVersion={#MyAppVersion}
; 默认只给当前用户安装，不需要管理员权限；安装时也可以选“为所有用户安装”
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; 每次都显示“选择安装位置”这一页（默认升级时会跳过）
DisableDirPage=no
DisableWelcomePage=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutDir}
OutputBaseFilename={#MyAppName}-{#MyAppVersion}-Windows-x64
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\{#MyAppExe}
UninstallDisplayName={#MyAppName}
; Release verification reads and checks each independent file stream.
#ifdef VerifyPayloads
Compression=zip/3
SolidCompression=no
#else
Compression=lzma2/max
SolidCompression=yes
LZMANumBlockThreads=4
#endif
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "chs"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "在桌面创建快捷方式"; GroupDescription: "快捷方式："

[InstallDelete]
; 只清理安装器管理的运行库；项目、设置和安装目录根部的其他文件保留。
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\brain-runtime"

; 旧显示名称只用于识别本次覆盖安装的旧程序和指向它的快捷方式。
Type: files; Name: "{autodesktop}\脑电分析软件.lnk"; Check: IsLegacyLink('{autodesktop}\脑电分析软件.lnk', '脑电分析软件.exe')
Type: files; Name: "{autoprograms}\脑电分析软件.lnk"; Check: IsLegacyLink('{autoprograms}\脑电分析软件.lnk', '脑电分析软件.exe')
Type: files; Name: "{autoprograms}\脑电分析软件 使用说明.lnk"; Check: IsLegacyLink('{autoprograms}\脑电分析软件 使用说明.lnk', '使用说明.md')

Type: files; Name: "{app}\脑电分析软件.exe"; Check: IsLegacyInstall

[Files]
Source: "{#DistDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; IconFilename: "{app}\_internal\assets\icon.ico"
Name: "{autoprograms}\{#MyAppName} 使用说明"; Filename: "{app}\使用说明.md"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExe}"; IconFilename: "{app}\_internal\assets\icon.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExe}"; Description: "安装完成后打开{#MyAppName}"; Flags: nowait postinstall skipifsilent

[Code]
function IsLegacyInstall: Boolean;
var
  OldDirectory: String;
begin
  Result := RegQueryStringValue(HKA,
    'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6E3B7C2A-5D41-4F0B-9A8E-3EE2A1F0C0DE}_is1',
    'InstallLocation', OldDirectory) and
    (CompareText(RemoveBackslashUnlessRoot(OldDirectory), ExpandConstant('{app}')) = 0);
end;

function IsLegacyLink(const Shortcut, Target: String): Boolean;
var
  Shell, Folder, Item: Variant;
  Path, LinkTarget: String;
begin
  Result := False;
  Path := ExpandConstant(Shortcut);
  if not IsLegacyInstall or not FileExists(Path) then Exit;
  try
    Shell := CreateOleObject('Shell.Application');
    Folder := Shell.NameSpace(ExtractFileDir(Path));
    Item := Folder.ParseName(ExtractFileName(Path));
    LinkTarget := Item.ExtendedProperty('System.Link.TargetParsingPath');
    Result := CompareText(LinkTarget, AddBackslash(ExpandConstant('{app}')) + Target) = 0;
  except
    Log('Could not verify old shortcut: ' + ExpandConstant(Shortcut));
  end;
end;

procedure RegisterExtraCloseApplicationsResources;
begin
  if IsLegacyInstall then begin
#if Ver >= EncodeVer(7, 0, 0)
    RegisterExtraCloseApplicationsResource(ExpandConstant('{app}\脑电分析软件.exe'));
#else
    RegisterExtraCloseApplicationsResource(False, ExpandConstant('{app}\脑电分析软件.exe'));
#endif
  end;
end;
