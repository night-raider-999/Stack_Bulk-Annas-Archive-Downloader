#define AppName "Stacks"
#ifndef AppVersion
  #define AppVersion "1.9.1"
#endif
#define AppPublisher "Stacks contributors"
#define AppExeName "Stacks.exe"

[Setup]
AppId={{93B5D2CB-9B76-4B2A-B1A7-F39227416B83}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\Stacks
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Stacks-Setup-{#AppVersion}-Windows-x64
SetupIconFile=stacks.ico
UninstallDisplayIcon={app}\{#AppExeName}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
ChangesEnvironment=no
VersionInfoVersion={#AppVersion}
VersionInfoProductName={#AppName}
SetupMutex=Local\StacksSetup

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"; Flags: unchecked

[Files]
Source: "..\dist\Stacks\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\.build-helpers\webview2\MicrosoftEdgeWebview2Setup.exe"; Flags: dontcopy

[Icons]
Name: "{autoprograms}\Stacks"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\Stacks"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Open Stacks"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\{#AppExeName}"; Parameters: "--stop"; Flags: runhidden waituntilterminated skipifdoesntexist; RunOnceId: "StopStacks"

[Code]
var
  RemoveServicesOnUninstall: Boolean;
  RemoveServicesCheck: TNewCheckBox;
  ServicesWerePreserved: Boolean;

function ServicesPath(): String;
begin
  Result := ExpandConstant('{localappdata}\Stacks\services');
end;

function PreservedServicesPath(): String;
begin
  { Keep this outside the Stacks data tree. Older uninstall logs may still
    contain a services-only deletion entry from a previous app version. }
  Result := ExpandConstant('{localappdata}\Stacks-managed-services-preserved');
end;

procedure RecoverPreservedServices();
begin
  if DirExists(PreservedServicesPath()) then
  begin
    if not DirExists(ServicesPath()) then
    begin
      ForceDirectories(ExpandConstant('{localappdata}\Stacks'));
      RenameFile(PreservedServicesPath(), ServicesPath());
    end
    else
      DelTree(PreservedServicesPath(), True, True, True);
  end;
end;

function InitializeSetup(): Boolean;
begin
  RecoverPreservedServices();
  Result := True;
end;

function WebView2Installed(): Boolean;
var
  Version: String;
begin
  Result :=
    (RegQueryStringValue(HKLM32,
      'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and (Version <> '')) or
    (RegQueryStringValue(HKCU32,
      'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and (Version <> ''));
end;

function HasCommandLineParameter(const Value: String): Boolean;
var
  Index: Integer;
begin
  Result := False;
  for Index := 1 to ParamCount do
    if CompareText(ParamStr(Index), Value) = 0 then
    begin
      Result := True;
      Exit;
    end;
end;

function InitializeUninstall(): Boolean;
var
  OptionsForm: TSetupForm;
  Heading, CopyText: TNewStaticText;
  ContinueButton, CancelButton: TNewButton;
begin
  Result := True;
  ServicesWerePreserved := False;
  RemoveServicesOnUninstall := HasCommandLineParameter('/REMOVESERVICES');
  if UninstallSilent then
    Exit;

  OptionsForm := CreateCustomForm(ScaleX(480), ScaleY(215), False, True);
  try
    OptionsForm.Caption := 'Uninstall Stacks';

    Heading := TNewStaticText.Create(OptionsForm);
    Heading.Parent := OptionsForm;
    Heading.Left := ScaleX(24);
    Heading.Top := ScaleY(22);
    Heading.Width := ScaleX(432);
    Heading.AutoSize := False;
    Heading.Font.Style := [fsBold];
    Heading.Font.Size := 12;
    Heading.Caption := 'Choose what Stacks should remove';

    CopyText := TNewStaticText.Create(OptionsForm);
    CopyText.Parent := OptionsForm;
    CopyText.Left := ScaleX(24);
    CopyText.Top := ScaleY(55);
    CopyText.Width := ScaleX(432);
    CopyText.Height := ScaleY(38);
    CopyText.AutoSize := False;
    CopyText.WordWrap := True;
    CopyText.Caption := 'Your settings, history, and downloads are kept. Managed helpers can also be kept for a later reinstall.';

    RemoveServicesCheck := TNewCheckBox.Create(OptionsForm);
    RemoveServicesCheck.Parent := OptionsForm;
    RemoveServicesCheck.Left := ScaleX(24);
    RemoveServicesCheck.Top := ScaleY(105);
    RemoveServicesCheck.Width := ScaleX(432);
    RemoveServicesCheck.Height := ScaleY(34);
    RemoveServicesCheck.Caption := 'Also remove managed download helpers';
    RemoveServicesCheck.Checked := RemoveServicesOnUninstall;

    ContinueButton := TNewButton.Create(OptionsForm);
    ContinueButton.Parent := OptionsForm;
    ContinueButton.Width := ScaleX(112);
    ContinueButton.Height := ScaleY(30);
    ContinueButton.Left := OptionsForm.ClientWidth - ContinueButton.Width - ScaleX(24);
    ContinueButton.Top := OptionsForm.ClientHeight - ContinueButton.Height - ScaleY(20);
    ContinueButton.Caption := 'Continue';
    ContinueButton.Default := True;
    ContinueButton.ModalResult := mrOk;

    CancelButton := TNewButton.Create(OptionsForm);
    CancelButton.Parent := OptionsForm;
    CancelButton.Width := ScaleX(90);
    CancelButton.Height := ScaleY(30);
    CancelButton.Left := ContinueButton.Left - CancelButton.Width - ScaleX(8);
    CancelButton.Top := ContinueButton.Top;
    CancelButton.Caption := 'Cancel';
    CancelButton.Cancel := True;
    CancelButton.ModalResult := mrCancel;

    Result := OptionsForm.ShowModal = mrOk;
    if Result then
      RemoveServicesOnUninstall := RemoveServicesCheck.Checked;
  finally
    OptionsForm.Free;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then
  begin
    if not WebView2Installed() then
    begin
      ExtractTemporaryFile('MicrosoftEdgeWebview2Setup.exe');
      if not Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebview2Setup.exe'), '/silent /install', '', SW_HIDE,
        ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then
        RaiseException('Stacks could not install the current Microsoft WebView2 Runtime. Check your internet connection and run setup again.');
    end;
    if not Exec(ExpandConstant('{app}\{#AppExeName}'), '--update-services', '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode) or (ResultCode <> 0) then
      RaiseException('Stacks could not install the latest managed download helpers. Check your internet connection and run setup again.');
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  Result := '';
  { Ask the current version to shut down gracefully before Setup invokes its
    own Restart Manager file-lock check. Older builds return immediately after
    signalling, so give their workers time to leave, then use a narrowly scoped
    fallback for a stuck network worker. }
  if FileExists(ExpandConstant('{app}\{#AppExeName}')) then
  begin
    Exec(ExpandConstant('{app}\{#AppExeName}'), '--stop', '', SW_HIDE,
      ewWaitUntilTerminated, ResultCode);
    Sleep(8000);
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/IM "{#AppExeName}" /T /F', '',
      SW_HIDE, ewWaitUntilTerminated, ResultCode);
    Sleep(500);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ResultCode: Integer;
begin
  if CurUninstallStep = usUninstall then
  begin
    if RemoveServicesOnUninstall then
    begin
      if FileExists(ExpandConstant('{app}\{#AppExeName}')) then
        Exec(ExpandConstant('{app}\{#AppExeName}'), '--remove-managed-services', '', SW_SHOW,
          ewWaitUntilTerminated, ResultCode);
      DelTree(PreservedServicesPath(), True, True, True);
    end
    else if DirExists(ServicesPath()) then
    begin
      { Move helpers out of reach before Inno processes its uninstall log.
        This also protects upgrades from legacy uninstall entries. }
      if DirExists(PreservedServicesPath()) then
        DelTree(PreservedServicesPath(), True, True, True);
      ServicesWerePreserved := RenameFile(ServicesPath(), PreservedServicesPath());
    end;
  end;

  if CurUninstallStep = usPostUninstall then
  begin
    if RemoveServicesOnUninstall then
    begin
      DelTree(ServicesPath(), True, True, True);
      DelTree(PreservedServicesPath(), True, True, True);
    end
    else if ServicesWerePreserved then
    begin
      ForceDirectories(ExpandConstant('{localappdata}\Stacks'));
      RenameFile(PreservedServicesPath(), ServicesPath());
    end;
  end;
end;
