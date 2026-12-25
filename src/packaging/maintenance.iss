const
  UninstallKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\SuperExpertDoctor.RemoteAnything_is1';
var
  Existing, Location, Uninstaller: String;
  Options: TInputOptionWizardPage;
  IsNewer, HasInstall, Leaving: Boolean;

function Localize(Zh, En: String): String;
begin
  if (GetUILanguage and $3FF) = 4 then Result := Zh else Result := En;
end;

function InitializeSetup(): Boolean;
var
  OldVersion, NewVersion: Int64;
begin
  Result := True;
  HasInstall := RegQueryStringValue(HKCU, UninstallKey, 'InstallLocation', Location) and (Location <> '');
  if not HasInstall then exit;
  RegQueryStringValue(HKCU, UninstallKey, 'DisplayVersion', Existing);
  RegQueryStringValue(HKCU, UninstallKey, 'UninstallString', Uninstaller);
  Uninstaller := RemoveQuotes(Uninstaller);
  if (CompareText(ExtractFilePath(Uninstaller), AddBackslash(Location)) <> 0) or
     (CompareText(Copy(ExtractFileName(Uninstaller), 1, 5), 'unins') <> 0) or
     (CompareText(ExtractFileExt(Uninstaller), '.exe') <> 0) then Uninstaller := '';
  if StrToVersion(Existing, OldVersion) and StrToVersion('{#AppVersion}', NewVersion) then
    IsNewer := ComparePackedVersion(OldVersion, NewVersion) > 0;
  if IsNewer and WizardSilent then Result := False;
end;

procedure InitializeWizard();
var
  Action: String;
begin
  if not HasInstall then exit;
  Options := CreateInputOptionPage(wpWelcome, Localize('管理 RemoteAnything', 'Manage RemoteAnything'),
    Localize('已安装版本 ', 'Installed version ') + Existing + '     /     ' +
    Localize('安装包版本 ', 'Package version ') + '{#AppVersion}',
    Localize('更新或修复将保留本地配置。请先完成文件传输，并从系统托盘退出客户端。', 'Updates and repairs retain your data. Finish file transfers and quit the client from the system tray first.') +
    (#13#10#13#10) + Location, True, False);
  if IsNewer then Action := Localize('当前版本更新，已阻止降级', 'A newer version is installed. Downgrade blocked.')
  else if (Existing = '{#AppVersion}') or not FileExists(AddBackslash(Location)+'RemoteAnything.exe') then
    Action := Localize('修复安装', 'Repair installation')
  else Action := Localize('更新至 ', 'Update to ')+'{#AppVersion}';
  Options.Add(Action);
  Options.Add(Localize('卸载 RemoteAnything', 'Uninstall RemoteAnything'));
  Options.CheckListBox.ItemEnabled[0] := not IsNewer;
  Options.CheckListBox.ItemEnabled[1] := FileExists(Uninstaller);
  if not IsNewer then Options.SelectedValueIndex := 0;
  WizardForm.DirEdit.Text := Location;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := HasInstall and ((PageID = wpSelectDir) or (PageID = wpWelcome) or (PageID = wpSelectTasks));
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var
  Code: Integer;
begin
  Result := True;
  if not HasInstall then exit;
  if CurPageID <> Options.ID then exit;
  Result := False;
  if Options.SelectedValueIndex = 1 then begin
    if FileExists(Uninstaller) and not WizardSilent and
       (MsgBox(Localize('确认启动卸载程序？','Start the uninstaller?'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES) then begin
      if Exec(Uninstaller, '', '', SW_SHOWNORMAL, ewWaitUntilTerminated, Code) and (Code = 0) then begin
        Leaving := True;
        WizardForm.Close;
      end else MsgBox(Localize('未完成卸载。','Uninstall did not complete.'), mbError, MB_OK);
    end;
  end else if not IsNewer and (Options.SelectedValueIndex = 0) then Result := True;
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  if Leaving then begin Cancel := True; Confirm := False; end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  if HasInstall and IsNewer then Result := Localize('已阻止降级。','Downgrade blocked.');
  if HasInstall and (CompareText(RemoveBackslashUnlessRoot(Location), RemoveBackslashUnlessRoot(ExpandConstant('{app}'))) <> 0) then
    Result := Localize('更新必须使用原安装目录。', 'Use the existing installation folder to update.');
end;

function FreshInstall(): Boolean;
begin
  Result := not HasInstall;
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Root, Command, Key: String;
  Form: TSetupForm;
  List: TNewCheckListBox;
  OK, Cancel: TNewButton;
begin
  if Step <> usPostUninstall then exit;
  Key := 'Software\Microsoft\Windows\CurrentVersion\Run';
  if RegQueryStringValue(HKCU, Key, 'RemoteAnything', Command) then
    if Command = ExpandConstant('"{app}\RemoteAnything.exe" --tray') then RegDeleteValue(HKCU, Key, 'RemoteAnything');
  Root := ExpandConstant('{localappdata}\RemoteAnything');
  if UninstallSilent or not DirExists(Root) then exit;
#if Ver >= EncodeVer(6, 6, 0)
  Form := CreateCustomForm(490, 225, False, False);
#else
  Form := CreateCustomForm;
#endif
  try
    Form.Caption := Localize('选择要删除的本地数据（默认保留）','Select local data to remove (kept by default)');
#if Ver < EncodeVer(6, 6, 0)
    Form.ClientWidth := ScaleX(490);
    Form.ClientHeight := ScaleY(225);
#endif
    List := TNewCheckListBox.Create(Form);
    List.Parent := Form;
    List.SetBounds(ScaleX(18),ScaleY(15),ScaleX(454),ScaleY(147));
    List.AddCheckBox(Localize('服务器、实验与监视规则','Servers, experiments and watch rules'),'',0,False,True,False,True,nil);
    List.AddCheckBox(Localize('密码库','Saved SSH credentials'),'',0,False,True,False,True,nil);
    List.AddCheckBox(Localize('监视快照','Monitoring snapshots'),'',0,False,True,False,True,nil);
    List.AddCheckBox(Localize('应用日志','Session logs'),'',0,False,True,False,True,nil);
    List.AddCheckBox(Localize('偏好设置与主机指纹','Preferences and trusted hosts'),'',0,False,True,False,True,nil);
    List.AddCheckBox(Localize('预览缓存（可能含未同步的修改）','Preview cache including unsynced edits'),'',0,False,True,False,True,nil);
    Cancel := TNewButton.Create(Form);
    Cancel.Parent := Form;
    Cancel.SetBounds(ScaleX(180),ScaleY(175),ScaleX(138),ScaleY(32));
    Cancel.Caption := Localize('全部保留','Keep all');
    Cancel.ModalResult := mrCancel;
    Cancel.Cancel := True;
    Cancel.Default := True;
    OK := TNewButton.Create(Form);
    OK.Parent := Form;
    OK.SetBounds(ScaleX(332),ScaleY(175),ScaleX(140),ScaleY(32));
    OK.Caption := Localize('删除所选','Delete selected');
    OK.ModalResult := mrOk;
    if Form.ShowModal = mrOk then begin
      if MsgBox(Localize('永久删除所选数据？','Permanently delete selected data?'),mbConfirmation,MB_YESNO or MB_DEFBUTTON2) <> IDYES then exit;
      if List.Checked[0] then DeleteFile(Root+'\archive\profiles\servers.json');
      if List.Checked[1] then DelTree(Root+'\archive\profiles\credentials',True,True,True);
      if List.Checked[2] then DelTree(Root+'\archive\records',True,True,True);
      if List.Checked[3] then DelTree(Root+'\logs',True,True,True);
      if List.Checked[4] then begin
        DeleteFile(Root+'\archive\profiles\known_hosts');
        DeleteFile(Root+'\archive\profiles\preferences.ini');
        DeleteFile(Root+'\archive\profiles\radar.json');
        DeleteFile(Root+'\archive\profiles\log_limits.json');
        DeleteFile(Root+'\archive\profiles\theme.txt');
      end;
      if List.Checked[5] then DelTree(ExpandConstant('{localappdata}\cache\RemoteAnything\preview-v1'),True,True,True);
    end;
  finally
    Form.Free;
  end;
end;
