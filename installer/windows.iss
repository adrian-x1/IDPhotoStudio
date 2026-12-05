; Inno Setup script for IDPhotoStudio.
; Version is injected by CI: ISCC.exe /DAppVersion=1.0.0 installer\windows.iss
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

#define AppName "ID Photo Studio"
#define AppFolder "IDPhotoStudio"
#define AppExeName "idphoto.exe"

[Setup]
AppId={{8F3A6C21-4E7B-4D59-9A2C-6B1E5D0F7A34}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=adrian-x1
DefaultDirName={autopf}\{#AppFolder}
DefaultGroupName={#AppFolder}
DisableWelcomePage=yes
; Keep upgrades in the registered install directory.
DisableDirPage=auto
DisableProgramGroupPage=yes
DisableReadyPage=yes
OutputDir=..\dist
OutputBaseFilename={#AppFolder}-{#AppVersion}-Windows-x64-Setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern windows11
WizardBackColor=white
WizardSmallImageFile=branding\icon.png
WizardSmallImageBackColor=none
WizardImageFile=branding\panel.png
; Per-machine install needs elevation; the bundle is far too large for {userpf}.
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\{#AppExeName}
; The icon is optional so the installer still compiles before one is added.
#if FileExists(AddBackslash(SourcePath) + "..\assets\icon.ico")
SetupIconFile=..\assets\icon.ico
#endif

[Languages]
Name: "zhcn"; MessagesFile: "languages\ChineseSimplified.isl"

[Messages]
SetupWindowTitle={#AppName} 安装程序
WizardSelectDir=安装设置
SelectDirDesc=选择安装位置和快捷方式。
SelectDirLabel3=安装位置
DiskSpaceMBLabel=所需磁盘空间：[mb] MB
DiskSpaceGBLabel=所需磁盘空间：[gb] GB
WizardSelectTasks=快捷方式
SelectTasksDesc=选择是否在桌面创建快捷方式。
SelectTasksLabel2=开始菜单会自动添加 ID Photo Studio。
WizardInstalling=正在安装
InstallingLabel=请稍候，安装完成后即可使用 ID Photo Studio。
StatusExtractFiles=正在复制程序文件…
FinishedHeadingLabel=安装完成
FinishedLabel=你可以立即打开 [name]，也可以稍后从开始菜单启动。
FinishedLabelNoIcons=已安装 [name]。你可以勾选下方选项立即打开。

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked

[Files]
Source: "..\dist\idphoto\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "languages\ChineseSimplified.LICENSE.txt"; DestDir: "{app}\_internal\licenses"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppFolder}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\Uninstall {#AppFolder}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppFolder}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "打开 {#AppName}"; Flags: nowait postinstall skipifsilent

[Code]
var
  DesktopShortcutCheck: TNewCheckBox;

procedure InitializeWizard;
begin
  with WizardForm do
  begin
    ClientHeight := ClientHeight - ScaleY(72);
    PageNameLabel.Left := PageDescriptionLabel.Left;
    PageNameLabel.Font.Size := PageNameLabel.Font.Size + 3;
    PageNameLabel.Height := ScaleY(24);
    PageDescriptionLabel.Top := PageNameLabel.Top + PageNameLabel.Height + ScaleY(1);
    SelectDirBitmapImage.Hide;
    SelectDirBrowseLabel.Hide;
    SelectDirLabel.SetBounds(DirEdit.Left, ScaleY(10), DirEdit.Width, ScaleY(22));
    SelectDirLabel.Font.Style := [fsBold];
    SelectDirLabel.FocusControl := DirEdit;
    DirEdit.Top := SelectDirLabel.Top + SelectDirLabel.Height + ScaleY(6);
    DirBrowseButton.Top := DirEdit.Top + (DirEdit.Height - DirBrowseButton.Height) div 2;
    DiskSpaceLabel.Top := DirEdit.Top + DirEdit.Height + ScaleY(12);
    DiskSpaceLabel.Anchors := [akLeft, akTop, akRight];

    DesktopShortcutCheck := TNewCheckBox.Create(WizardForm);
    DesktopShortcutCheck.Parent := SelectDirPage;
    DesktopShortcutCheck.Caption := ExpandConstant('{cm:CreateDesktopIcon}');
    DesktopShortcutCheck.SetBounds(DirEdit.Left, DiskSpaceLabel.Top +
      DiskSpaceLabel.Height + ScaleY(20), SelectDirPage.Width, ScaleY(26));
    DesktopShortcutCheck.TabOrder := DirBrowseButton.TabOrder + 1;
    FilenameLabel.Hide;
  end;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpSelectDir then
    DesktopShortcutCheck.Checked := WizardIsTaskSelected('desktopicon');
  if (CurPageID = wpSelectDir) or (CurPageID = wpSelectTasks) then
    WizardForm.NextButton.Caption := SetupMessage(msgButtonInstall);
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  { Upgrades use Inno Setup's task page because the directory is already set. }
  Result := (PageID = wpSelectTasks) and (WizardForm.CurPageID = wpSelectDir);
  { Inno populates its task list immediately before checking this page. }
  if Result and not WizardSilent and DesktopShortcutCheck.Checked then
    WizardSelectTasks('desktopicon');
end;
