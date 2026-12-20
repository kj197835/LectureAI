; Windows 설치 파일 (Inno Setup 6).
;   python scripts/build_exe.py                                   -> dist\LectureManager\
;   ISCC /DAppVersion=1.0 packaging\windows\LectureAI.iss          -> dist\installer\LectureAI-1.0-Windows-Setup.exe
; (GitHub Actions 의 release-windows 워크플로 또는 Windows 에서 python scripts/build_installer.py)
;
; 관리자 권한 없이 사용자 폴더(%LOCALAPPDATA%\Programs\LectureAI)에 설치한다.
; 실행하면 상황에 맞게 동작한다:
;   - 설치되어 있지 않음  -> 설치
;   - 이전 버전이 있음    -> 업데이트 (설치 폴더·바로가기 선택은 그대로 이어 씀) 또는 제거
;   - 같은 버전이 있음    -> 다시 설치(복구) 또는 제거
;   - 더 새 버전이 있음   -> 이 버전으로 바꾸기 또는 제거
; 실행 중인 LectureAI 는 설치 전에 닫는다(묻고 닫음). 제거할 때 영상은 지우지 않고,
; 설정·작업 기록·Chrome 로그인 정보는 지울지 묻는다(기본: 남김).

#ifndef AppVersion
  #define AppVersion "0.0"
#endif
#define AppName "LectureAI"
#define AppExe "LectureManager.exe"
#define AppURL "https://github.com/kj197835/LectureAI"

[Setup]
; AppId 는 바꾸지 않는다 (같은 값이어야 새 버전이 기존 설치를 업데이트한다)
AppId={{75621A3A-7760-4F23-9757-25B78F584979}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} 설치
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\..\dist\installer
OutputBaseFilename={#AppName}-{#AppVersion}-Windows-Setup
SetupIconFile=..\..\src\lecture_manager\ui\lectureai.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ShowLanguageDialog=no
LanguageDetectionMethod=uilanguage
; 설치 파일을 쓰는 실행 중인 프로그램(LectureAI, 녹화용 브라우저 드라이버)을 닫고 설치한다
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
korean.ActionCaption=설치 관리
korean.ActionDesc=LectureAI 가 이미 설치되어 있습니다.
korean.ActionUpdateSub=설치된 버전: %1%n이 설치 파일: %2%n%n원하는 작업을 고르세요.
korean.ActionUpdate=업데이트 (%1 → %2) - 영상·설정·로그인 정보는 그대로 둡니다
korean.ActionRepair=다시 설치 (복구) - 프로그램 파일만 새로 덮어씁니다
korean.ActionDowngrade=이 버전(%2)으로 바꾸기 - 지금 설치된 %1 보다 이전 버전입니다
korean.ActionRemove=제거 - 컴퓨터에서 LectureAI 를 지웁니다
korean.ConfirmRemove=LectureAI 를 제거할까요?%n%n녹화·다운로드한 영상은 지우지 않습니다.
korean.Removed=LectureAI 를 제거했습니다.
korean.RemoveFailed=제거 프로그램을 실행하지 못했습니다. Windows 설정 > 앱 에서 LectureAI 를 제거하세요.
korean.ButtonUpdate=업데이트(&U)
korean.ButtonRepair=다시 설치(&R)
korean.ButtonRemove=제거(&R)
korean.ReadyUpdate=업데이트: %1 → %2
korean.ReadyRepair=다시 설치: %1
korean.ReadyLabelUpdate=업데이트를 누르면 시작합니다. 실행 중인 LectureAI 는 닫고 진행합니다.
korean.ReadyLabelRepair=다시 설치를 누르면 시작합니다. 실행 중인 LectureAI 는 닫고 진행합니다.
korean.ReadyKept=영상, 설정, 작업 기록, Chrome 로그인 정보는 그대로 유지됩니다.
korean.Prereq=녹화·다운로드 준비 상태
korean.PrereqChrome=Google Chrome
korean.PrereqObs=OBS Studio
korean.PrereqFfmpeg=FFmpeg
korean.PrereqOk=설치됨
korean.PrereqChromeMissing=없음 - 로그인이 필요한 강의 녹화에 필요합니다
korean.PrereqObsMissing=없음 - 녹화에 필요합니다 (앱에서 설치를 안내합니다)
korean.PrereqFfmpegMissing=없음 - 있으면 고화질 다운로드와 파일 검증을 합니다 (winget install Gyan.FFmpeg)
korean.PrereqNote=공개 영상 다운로드는 위 프로그램 없이도 됩니다.
korean.DeleteData=설정, 작업 기록, Chrome 로그인 정보도 지울까요?%n%n%1%n%n녹화·다운로드한 영상은 지우지 않습니다. 나중에 다시 설치해서 이어 쓰려면 '아니요'를 누르세요.
english.ActionCaption=Manage installation
english.ActionDesc=LectureAI is already installed.
english.ActionUpdateSub=Installed version: %1%nThis installer: %2%n%nChoose what to do.
english.ActionUpdate=Update (%1 → %2) - keeps videos, settings and sign-ins
english.ActionRepair=Reinstall (repair) - replaces only the program files
english.ActionDowngrade=Switch to this version (%2) - older than the installed %1
english.ActionRemove=Remove - uninstall LectureAI from this computer
english.ConfirmRemove=Remove LectureAI?%n%nRecorded and downloaded videos are not deleted.
english.Removed=LectureAI was removed.
english.RemoveFailed=Could not start the uninstaller. Remove LectureAI from Windows Settings > Apps.
english.ButtonUpdate=&Update
english.ButtonRepair=&Reinstall
english.ButtonRemove=&Remove
english.ReadyUpdate=Update: %1 → %2
english.ReadyRepair=Reinstall: %1
english.ReadyLabelUpdate=Click Update to begin. A running LectureAI will be closed first.
english.ReadyLabelRepair=Click Reinstall to begin. A running LectureAI will be closed first.
english.ReadyKept=Videos, settings, history and Chrome sign-ins are kept.
english.Prereq=Ready for recording and downloads
english.PrereqChrome=Google Chrome
english.PrereqObs=OBS Studio
english.PrereqFfmpeg=FFmpeg
english.PrereqOk=installed
english.PrereqChromeMissing=missing - needed to record lectures that require sign-in
english.PrereqObsMissing=missing - needed for recording (the app will guide you)
english.PrereqFfmpegMissing=missing - enables high quality downloads and file checks (winget install Gyan.FFmpeg)
english.PrereqNote=Public video downloads work without these.
english.DeleteData=Also delete settings, history and Chrome sign-ins?%n%n%1%n%nRecorded and downloaded videos are not deleted. Choose No to keep them for a later reinstall.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; 이전 버전의 라이브러리가 섞이지 않게 업데이트 전에 지운다
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\LectureManager\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 설치한 파일만 지우고, 설치 폴더는 비었을 때만 지운다 (사용자가 고른 폴더에 다른 파일이 있을 수 있음)
Type: filesandordirs; Name: "{app}\_internal"
Type: dirifempty; Name: "{app}"

[Code]
const
  UninstKey = 'Software\Microsoft\Windows\CurrentVersion\Uninstall\{75621A3A-7760-4F23-9757-25B78F584979}_is1';

var
  InstalledVersion: String;
  UninstallCmd: String;
  ActionPage: TInputOptionWizardPage;
  Removing: Boolean;

{ 설치 정보 ------------------------------------------------------------------ }

function ReadInstalled(): Boolean;
begin
  InstalledVersion := '';
  UninstallCmd := '';
  if not RegQueryStringValue(HKCU, UninstKey, 'DisplayVersion', InstalledVersion) then
    RegQueryStringValue(HKLM, UninstKey, 'DisplayVersion', InstalledVersion);
  if not RegQueryStringValue(HKCU, UninstKey, 'UninstallString', UninstallCmd) then
    RegQueryStringValue(HKLM, UninstKey, 'UninstallString', UninstallCmd);
  Result := UninstallCmd <> '';
end;

function NextNumber(var S: String): Integer;
var
  P: Integer;
begin
  P := Pos('.', S);
  if P = 0 then begin
    Result := StrToIntDef(S, 0);
    S := '';
  end else begin
    Result := StrToIntDef(Copy(S, 1, P - 1), 0);
    Delete(S, 1, P);
  end;
end;

{ A 가 B 보다 크면 1, 같으면 0, 작으면 -1 (1.0 = 1.0.0) }
function CompareVersions(A, B: String): Integer;
var
  X, Y, I: Integer;
begin
  Result := 0;
  for I := 1 to 4 do begin
    X := NextNumber(A);
    Y := NextNumber(B);
    if X > Y then begin Result := 1; Exit; end;
    if X < Y then begin Result := -1; Exit; end;
  end;
end;

function IsInstalled(): Boolean;
begin
  Result := UninstallCmd <> '';
end;

function VersionOrder(): Integer;   { 이 설치 파일이 설치된 버전보다 새것이면 1 }
begin
  Result := CompareVersions('{#AppVersion}', InstalledVersion);
end;

function WantsRemove(): Boolean;
begin
  Result := IsInstalled() and (ActionPage <> nil) and (ActionPage.SelectedValueIndex = 1);
end;

{ 준비 상태 확인 --------------------------------------------------------------- }

function ChromeInstalled(): Boolean;
var
  P: String;
begin
  Result := RegQueryStringValue(HKCU, 'Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe', '', P)
    or RegQueryStringValue(HKLM, 'Software\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe', '', P)
    or FileExists(ExpandConstant('{commonpf64}\Google\Chrome\Application\chrome.exe'))
    or FileExists(ExpandConstant('{commonpf32}\Google\Chrome\Application\chrome.exe'))
    or FileExists(ExpandConstant('{localappdata}\Google\Chrome\Application\chrome.exe'));
end;

function ObsInstalled(): Boolean;
var
  P: String;
begin
  Result := RegQueryStringValue(HKLM, 'Software\OBS Studio', '', P)
    or FileExists(ExpandConstant('{commonpf64}\obs-studio\bin\64bit\obs64.exe'));
end;

function FfmpegInstalled(): Boolean;
begin
  Result := FileSearch('ffmpeg.exe', GetEnv('PATH')) <> '';
end;

function StatusLine(Name: String; Ok: Boolean; Missing: String): String;
begin
  if Ok then
    Result := '  ✓ ' + Name + ': ' + CustomMessage('PrereqOk')
  else
    Result := '  • ' + Name + ': ' + Missing;
end;

function PrereqReport(): String;
begin
  Result := CustomMessage('Prereq') + #13#10
    + StatusLine(CustomMessage('PrereqChrome'), ChromeInstalled(), CustomMessage('PrereqChromeMissing')) + #13#10
    + StatusLine(CustomMessage('PrereqObs'), ObsInstalled(), CustomMessage('PrereqObsMissing')) + #13#10
    + StatusLine(CustomMessage('PrereqFfmpeg'), FfmpegInstalled(), CustomMessage('PrereqFfmpegMissing'));
  if not (ChromeInstalled() and ObsInstalled() and FfmpegInstalled()) then
    Result := Result + #13#10 + CustomMessage('PrereqNote');
end;

{ 설치 화면 ------------------------------------------------------------------ }

function InitializeSetup(): Boolean;
begin
  ReadInstalled();
  Result := True;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (ActionPage <> nil) and (CurPageID = ActionPage.ID) then begin
    WizardForm.BackButton.Visible := False;
    if VersionOrder() > 0 then
      WizardForm.NextButton.Caption := CustomMessage('ButtonUpdate')
    else
      WizardForm.NextButton.Caption := SetupMessage(msgButtonNext);
  end;
  if IsInstalled() and (CurPageID = wpReady) then begin
    if VersionOrder() > 0 then begin
      WizardForm.NextButton.Caption := CustomMessage('ButtonUpdate');
      WizardForm.ReadyLabel.Caption := CustomMessage('ReadyLabelUpdate');
    end else begin
      WizardForm.NextButton.Caption := CustomMessage('ButtonRepair');
      WizardForm.ReadyLabel.Caption := CustomMessage('ReadyLabelRepair');
    end;
  end;
  if CurPageID = wpFinished then begin
    { 완료 화면에 준비 상태를 덧붙이고, 늘어난 글 아래로 '실행' 체크박스를 옮긴다 }
    WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + #13#10#13#10 + PrereqReport();
    WizardForm.FinishedLabel.AdjustHeight();
    WizardForm.RunList.Top := WizardForm.FinishedLabel.Top + WizardForm.FinishedLabel.Height + ScaleY(12);
  end;
end;

procedure SelectedActionChanged(Sender: TObject);
begin
  if WantsRemove() then
    WizardForm.NextButton.Caption := CustomMessage('ButtonRemove')
  else
    CurPageChanged(ActionPage.ID);
end;

procedure InitializeWizard();
var
  First: String;
begin
  if not IsInstalled() then
    Exit;
  if VersionOrder() > 0 then
    First := FmtMessage(CustomMessage('ActionUpdate'), [InstalledVersion, '{#AppVersion}'])
  else if VersionOrder() = 0 then
    First := CustomMessage('ActionRepair')
  else
    First := FmtMessage(CustomMessage('ActionDowngrade'), [InstalledVersion, '{#AppVersion}']);
  ActionPage := CreateInputOptionPage(wpWelcome, CustomMessage('ActionCaption'), CustomMessage('ActionDesc'),
    FmtMessage(CustomMessage('ActionUpdateSub'), [InstalledVersion, '{#AppVersion}']), True, False);
  ActionPage.Add(First);
  ActionPage.Add(CustomMessage('ActionRemove'));
  ActionPage.SelectedValueIndex := 0;
  ActionPage.CheckListBox.OnClickCheck := @SelectedActionChanged;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := False;
  { 이미 설치되어 있으면 환영 화면 대신 바로 '설치 관리' 를 보여 주고,
    설치 폴더·바로가기 선택은 이전 설치를 그대로 이어 쓴다 }
  if IsInstalled() and ((PageID = wpWelcome) or (PageID = wpSelectDir) or (PageID = wpSelectTasks)
                        or (PageID = wpSelectProgramGroup)) then
    Result := True;
end;

{ 앱 데이터 폴더 (platform_utils.default_root 와 같은 규칙) }
function DataRoot(): String;
begin
  Result := GetEnv('LECTURE_MANAGER_ROOT');
  if Result = '' then begin
    if DirExists('D:\') then
      Result := 'D:\AI_Lecture_Manager'
    else
      Result := ExpandConstant('{%USERPROFILE}\AI_Lecture_Manager');
  end;
end;

{ 설정·작업 기록·Chrome 로그인 정보 삭제를 묻는다 (기본: 남김). 영상은 지우지 않는다 }
procedure AskDeleteData();
var
  Settings: String;
begin
  Settings := AddBackslash(DataRoot()) + 'settings';
  if not DirExists(Settings) then
    Exit;
  if MsgBox(FmtMessage(CustomMessage('DeleteData'), [Settings]), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
    DelTree(Settings, True, True, True);
end;

procedure RunUninstaller();
var
  Code, I: Integer;
begin
  WizardForm.Hide;
  { 이미 여기서 제거를 확인했으므로 제거 프로그램은 묻지 않고(/SILENT) 진행 막대만 보여 준다 }
  if not Exec(RemoveQuotes(UninstallCmd), '/SILENT /NORESTART', '', SW_SHOW, ewWaitUntilTerminated, Code) then begin
    WizardForm.Show;
    MsgBox(CustomMessage('RemoveFailed'), mbError, MB_OK);
    Exit;
  end;
  { 제거 프로그램은 임시 폴더의 복사본이 이어서 지우므로, 등록 정보가 사라질 때까지 기다린다 (최대 2분) }
  for I := 1 to 240 do begin
    if not ReadInstalled() then
      Break;
    Sleep(500);
  end;
  Removing := True;
  if ReadInstalled() then
    MsgBox(CustomMessage('RemoveFailed'), mbError, MB_OK)
  else begin
    AskDeleteData();
    MsgBox(CustomMessage('Removed'), mbInformation, MB_OK);
  end;
  { 숨긴 창에 Close 를 보내면 설치 프로그램이 끝나지 않고 남는다(설치 파일이 잠김). 다시 보이게 한 뒤 닫는다 }
  WizardForm.Show;
  WizardForm.Close;
end;

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (ActionPage <> nil) and (CurPageID = ActionPage.ID) and WantsRemove() then begin
    Result := False;
    if MsgBox(CustomMessage('ConfirmRemove'), mbConfirmation, MB_YESNO) = IDYES then
      RunUninstaller();
  end;
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  if Removing then
    Confirm := False;   { 제거를 마치고 닫을 때는 '설치를 취소할까요?' 를 묻지 않는다 }
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo,
  MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := '';
  if IsInstalled() then begin
    if VersionOrder() > 0 then
      Result := FmtMessage(CustomMessage('ReadyUpdate'), [InstalledVersion, '{#AppVersion}'])
    else
      Result := FmtMessage(CustomMessage('ReadyRepair'), ['{#AppVersion}']);
    Result := Result + NewLine + Space + CustomMessage('ReadyKept') + NewLine + NewLine;
  end;
  if MemoDirInfo <> '' then Result := Result + MemoDirInfo + NewLine + NewLine;
  if MemoTasksInfo <> '' then Result := Result + MemoTasksInfo + NewLine + NewLine;
  Result := Result + PrereqReport();
end;

{ 제거 ---------------------------------------------------------------------- }

{ Windows 설정 > 앱 에서 제거할 때. 설치 파일의 '제거' 로 실행하면 조용히(/SILENT) 돌고 설치 파일이 따로 묻는다 }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent() then
    AskDeleteData();
end;
