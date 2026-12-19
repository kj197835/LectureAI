; Windows 설치 파일 (Inno Setup 6). GitHub Actions 의 release-windows 워크플로가 만든다.
;   python scripts/build_exe.py            -> dist\LectureManager\
;   ISCC /DAppVersion=1.0 packaging\windows\LectureAI.iss -> dist\installer\LectureAI-1.0-Windows-Setup.exe
; 관리자 권한 없이 사용자 폴더(%LOCALAPPDATA%\Programs\LectureAI)에 설치한다.
; 영상·설정 폴더(D:\AI_Lecture_Manager 등)는 설치 폴더와 별개라 제거해도 지워지지 않는다.

#ifndef AppVersion
  #define AppVersion "0.0"
#endif
#define AppName "LectureAI"
#define AppExe "LectureManager.exe"

[Setup]
; AppId 는 바꾸지 않는다 (같은 값이어야 새 버전이 기존 설치를 덮어쓴다)
AppId={{75621A3A-7760-4F23-9757-25B78F584979}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
VersionInfoVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\..\dist\installer
OutputBaseFilename={#AppName}-{#AppVersion}-Windows-Setup
SetupIconFile=..\..\src\lecture_manager\ui\lectureai.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes

[Languages]
#if FileExists(CompilerPath + "Languages\Korean.isl")
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"
#endif
Name: "english"; MessagesFile: "compiler:Default.isl"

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
