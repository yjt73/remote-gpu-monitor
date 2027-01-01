[Setup]
AppId=GPU-Monitor
AppName=GPU Monitor
AppVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\GPU-Monitor
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
DisableProgramGroupPage=yes
AppMutex=GPU-Monitor-Running
SetupIconFile=..\monitor\gpu-monitor.ico
UninstallDisplayIcon={app}\bin\GPU-Monitor.exe
OutputDir=..\dist\local
OutputBaseFilename=GPU-Monitor-Setup-x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
#ifdef SigningThumbprint
SignTool=release
SignedUninstaller=yes
SignedUninstallerDir=..\build\installer-work\{#SigningThumbprint}
#endif

[Files]
Source: "..\dist\local\GPU-Monitor\GPU-Monitor.exe"; DestDir: "{app}\bin"; Flags: ignoreversion
Source: "..\dist\local\GPU-Monitor\_internal\*"; DestDir: "{app}\bin\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\GPU Monitor"; Filename: "{app}\bin\GPU-Monitor.exe"
Name: "{userdesktop}\GPU Monitor"; Filename: "{app}\bin\GPU-Monitor.exe"; WorkingDir: "{app}\bin"

[Messages]
ConfirmUninstall=确定卸载 %1 并删除当前 Windows 用户保存的所有 GPU Monitor 连接和 SSH 密码吗？这也会清除便携版使用的连接。

[Code]
procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  ExitCode: Integer;
begin
  if Step = usUninstall then
  begin
    if not Exec(ExpandConstant('{app}\bin\GPU-Monitor.exe'), '--uninstall-cleanup',
      '', SW_HIDE, ewWaitUntilTerminated, ExitCode) or (ExitCode <> 0) then
      RaiseException('无法确认连接配置和密码已清除，卸载已停止。请检查 Windows 凭据管理器后重试。');
  end;
end;
