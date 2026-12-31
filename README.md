# AI Lecture Manager (MVP) – 다중 URL 연속 수집

여러 강의 URL을 넣으면 순서대로 처리합니다.

- **공개 URL (YouTube 등)** → 주소만 넣으면 자동 다운로드 (yt-dlp, 로그인 정보 사용 안 함)
- **로그인이 필요한 URL** → 자동 다운로드가 안 되면 Chrome + OBS로 **녹화**로 자동 전환

요구사항: [AI_Lecture_Manager_Requirements_v2.md](AI_Lecture_Manager_Requirements_v2.md) (F13, 4.1장)

지원 OS: **Windows 10/11, macOS 13+** (개발·실행 모두)

## 1. 설치

| | Windows | macOS |
|---|---|---|
| Python 3.11+ (권장 3.14) | `winget install Python.Python.3.14` | 설치 스크립트가 자동으로 찾음. 없으면 [uv](https://docs.astral.sh/uv/)로 받음 (또는 `brew install python@3.14`) |
| 프로젝트 설정 (가상환경 없이 PC의 Python에 설치) | `powershell -ExecutionPolicy Bypass -File scripts\setup.ps1` | `bash scripts/setup.sh` |
| FFmpeg (권장) | `winget install Gyan.FFmpeg` | `brew install ffmpeg` |
| Chrome (녹화용) | `winget install Google.Chrome` | `brew install --cask google-chrome` |
| OBS (녹화용, 선택) | `winget install OBSProject.OBSStudio` | `brew install --cask obs` |

- **macOS 기본 `/usr/bin/python3`(3.9)는 쓸 수 없습니다.** `scripts/setup.sh`는 `python3.14`~`python3.11`을 차례로 찾고, 없으면 uv가 설치돼 있을 때 Python 3.14를 받습니다. 다른 파이썬을 쓰려면 `PYTHON=/경로/python3 bash scripts/setup.sh`.
- FFmpeg가 있으면 고화질(영상+음성 병합) 다운로드와 길이·형식 검증을 합니다. 없으면 단일 파일 최고 화질로 받고 검증은 건너뜁니다.
- OBS는 녹화가 필요한 항목에만 씁니다. 없어도 다운로드는 동작합니다.
- OBS 연결: 앱의 **설정 → OBS 연결 도우미**가 설치 위치, 실행 여부, WebSocket 켜짐, 연결, 녹화 장면을 차례로 확인하고 다음에 할 일을 알려 줍니다. 설치되어 있지 않으면 다운로드 링크와 설치 명령을 보여 줍니다. 같은 PC의 OBS라면 포트·비밀번호를 OBS 설정에서 자동으로 읽으므로 따로 입력할 필요가 없습니다. 장면에는 디스플레이 캡처와 데스크톱 오디오를 넣어 두세요. 도우미의 **장면 자동 구성**은 OBS 녹화 형식도 하이브리드 MP4(OBS 30.2 이상)로 맞춥니다. 형식이 바뀌면 OBS를 한 번 껐다 켜야 적용되고, 그 전에 녹화한 파일은 내용에 맞게 .mov로 저장됩니다.
- **macOS**: 시스템 설정 → 개인정보 보호 및 보안 → **화면 기록**에서 OBS를 허용해야 합니다. 데스크톱 오디오 캡처는 OBS 30+의 macOS 오디오 캡처(또는 가상 오디오 장치)를 사용합니다.
- **macOS 원격 녹화 (화면 공유 등)**: 모니터 없는 Mac은 원격 연결을 끊거나 다시 연결할 때 화면이 바뀌어 OBS의 화면·소리 캡처가 멈출 수 있습니다. 앱은 강의마다 녹화 전에 캡처가 살아 있는지 확인하고, 멈췄으면 앱이 만든 화면·소리 소스를 새로 만들어 다시 연결합니다. 녹화 도중 끊기면 그 강의를 처음부터 다시 녹화합니다. 다시 살리지 못하면 검은 화면·무음으로 녹화하지 않고 대기열을 멈추므로, OBS를 껐다 켠 뒤 **재개**를 누르세요. HDMI 더미 플러그를 꽂아 두면 원격 연결과 상관없이 화면이 유지되어 가장 안정적입니다.
- 다른 PC의 OBS에 연결할 때는 도우미의 **직접 입력**을 씁니다. 비밀번호는 OS 자격 증명 저장소(Windows 자격 증명 관리자 / macOS 키체인) 또는 환경변수 `OBS_WEBSOCKET_PASSWORD`에 두고, 설정 파일에는 저장하지 않습니다.

## 2. 실행

가상환경(.venv)은 쓰지 않습니다. 설치 스크립트가 PC에 설치된 Python에 바로 설치합니다.

```powershell
# Windows
python -m lecture_manager
```
```bash
# macOS
python3 -m lecture_manager
```

### Anime Sunset 수집실

![수집실에서 6개 강의 중 세 번째 강의를 녹화하는 예시](docs/sunset-preview.png)

1. 처음에는 바로 **URL 추가**를 눌러도 됩니다. 강의를 별도 목록으로 분리하려면 **새 프로젝트**를 선택하세요. **이름 변경**은 현재 프로젝트에 적용됩니다. **저장 폴더**에서 변경한 위치는 이후 수집하는 영상부터 적용됩니다.
2. **URL 추가**에서 여러 주소를 붙여넣거나 UTF-8 텍스트 파일을 불러온 뒤 **목록에 추가**를 누릅니다. `URL | 제목 | 예상 길이` 또는 탭 구분 형식을 지원합니다. 정상 행은 즉시 등록되고 잘못된 행만 입력창에 남습니다. Windows에서는 Ctrl+Enter, macOS에서는 Command+Return으로 등록할 수 있습니다.
3. 로그인이 필요한 사이트는 **Chrome 로그인**으로 열린 전용 Chrome에 직접 로그인하고 창을 닫지 마세요. 같은 창을 녹화에 사용합니다. 창을 닫으면 사이트에 따라 다시 로그인해야 할 수 있습니다.
4. [**설정**](docs/settings-preview.png)에서 수집 방식을 고르고 **적용** 후 **연속 수집 시작**을 누릅니다.
   - **자동 · 다운로드 우선**: 공개 영상이면 다운로드, 로그인·회원 전용이거나 직접 받을 영상이 없으면 녹화
   - **영상 다운로드만** / **녹화만**
   - **오디오만 다운로드 (MP3)**: 공개된 주소에서 소리만 받아 192kbps MP3(`001_제목.mp3`)로 저장합니다. 원본이 MP3면 다시 변환하지 않습니다. FFmpeg가 필요하고, 받을 수 없으면 녹화로 전환하지 않고 실패로 표시합니다.
   - 일부만 MP3로 받으려면 **URL 추가** 창의 **오디오만 받기 (MP3)**를 켜고 추가하거나, 목록에서 고른 뒤 **선택 항목 → 오디오만 받기 (MP3)** / **영상으로 받기**를 누릅니다. 이미 받은 항목에 쓰면 바꾼 형식으로 한 번 더 받고, 기존 파일은 남습니다.
   - **녹화 방식** (녹화할 때만 적용, 목록별로 저장)
     - **모니터 전체 녹화** (기본): 모니터 전체를 녹화합니다. 다른 창과 알림도 녹화될 수 있습니다.
     - **Chrome 창의 영상만 녹화** (Windows·macOS, 같은 컴퓨터의 OBS): 강의 창의 영상 부분만 녹화하므로 탭·주소창이 빠지고, 다른 창으로 가려도 됩니다. 창을 최소화하거나 닫으면(macOS는 ⌘H로 숨겨도) 대기열이 멈추며, **재개**를 누르면 그 강의를 처음부터 다시 녹화합니다. 소리는 Windows에서는 강의 창의 소리만, **macOS에서는 Mac 전체 소리**를 녹음하므로 macOS에서는 녹화 중 다른 앱의 소리를 꺼 두세요. Windows에서는 이를 위해 녹화하는 동안 OBS의 데스크톱 오디오와 마이크를 음소거하고 끝나면 되돌립니다. OBS에는 `LectureAI 창 녹화` 장면을 따로 만들어 쓰고, 끝나면 원래 장면으로 돌아갑니다.
     - **전용 브라우저로 녹화** (Windows·macOS, 같은 컴퓨터의 OBS): 위와 같은 방식으로 녹화하되 Chrome 대신 앱 전용 Chromium을 씁니다. Chrome이 없어도 됩니다. 처음 적용할 때 동의하면 약 320MB를 설정 폴더에 내려받습니다. 로그인은 Chrome과 따로 저장되므로 **전용 브라우저 로그인**에서 한 번 로그인하세요. 명령줄에서는 `python -m lecture_manager.batch_cli install-browser`로 설치합니다.
5. 수집 중 로그인 화면이 나오면 자동으로 일시정지합니다. 열린 Chrome 창에서 로그인한 뒤 **재개**를 누르세요.

강의를 두 번 클릭하면 URL과 시도 횟수를 확인할 수 있습니다. **삭제**(또는 Delete 키)로 어떤 항목이든 목록에서 지울 수 있습니다. 진행 중인 항목은 취소한 뒤 지우고, 이미 받은 영상은 보관함에 남습니다. **선택 항목**에서 순서 변경, 예상 길이 설정, **취소하고 다시 대기**가 가능하고, 목록에서 오른쪽 클릭해도 같은 메뉴가 나옵니다. 일시정지는 현재 항목이 끝난 뒤 적용됩니다.

**미완료 다시 시작**을 누르면 실패·취소·건너뜀·중단된 항목을 처음부터 다시 수집합니다. 수집 중에는 **취소 후 다시 시작**으로 바뀝니다. 완료된 항목은 그대로 둡니다.

완료된 항목을 다시 받으려면 목록에서 고른 뒤 **선택 항목 → 다시 받기**를 누릅니다. 바로 수집을 시작하고, 수집 중이면 이어서 받습니다. 이미 받은 파일은 지우거나 덮어쓰지 않고 새 파일을 `001_제목_2.mp4`처럼 따로 저장합니다.

**보관함**에서 프로젝트명이나 강의 제목으로 검색하고 영상 또는 폴더를 열 수 있습니다. **작업 기록**에서는 프로젝트명이나 목록 번호로 검색해 이전 목록을 열거나 이번 실행 로그를 확인할 수 있습니다. OBS 연결 도우미는 **설정**에 있습니다.

CLI (두 OS 공통, macOS에서는 `python` 대신 `python3`):
```bash
python -m lecture_manager.batch_cli run urls.txt --project "DJ" --dry-run
python -m lecture_manager.batch_cli run urls.txt --project "DJ" --method auto
python -m lecture_manager.batch_cli resume
```

데이터 위치 (환경변수 `LECTURE_MANAGER_ROOT`로 변경):
- Windows: `D:\AI_Lecture_Manager` (D: 드라이브가 없으면 `%USERPROFILE%\AI_Lecture_Manager`)
- macOS: `~/Desktop/AI_Lecture_Manager` (데스크탑). 이전 버전의 `~/AI_Lecture_Manager`에 데이터가 있으면 그곳을 계속 씁니다.
  - 처음 실행할 때 macOS가 데스크탑 폴더 접근 허용을 물으면 **허용**을 누르세요.
  - iCloud의 '데스크탑 및 문서 폴더' 동기화를 켜 두었다면 영상과 DB도 iCloud에 올라갑니다. 원하지 않으면 `LECTURE_MANAGER_ROOT`로 다른 위치를 지정하세요.

### 실행파일 만들기
```
pip install -e ".[all,build]"
python scripts/build_exe.py            # 폴더형 → dist/LectureManager/LectureManager.exe (macOS: dist/LectureManager.app)
python scripts/build_exe.py --onefile  # 단일 파일 (첫 실행이 느림)
python scripts/build_exe.py --console  # 오류 확인용 콘솔 창 표시
```
Chrome, OBS, FFmpeg는 포함되지 않으므로 실행하는 PC에 따로 설치되어 있어야 합니다. macOS 빌드는 Mac에서 해야 합니다.

## 3. 처리하지 않는 것 (의도된 동작)
- DRM 보호 영상: 다운로드·녹화 모두 하지 않고 건너뜁니다.
- 로그인 정보·쿠키를 다운로더에 넘기지 않습니다. 인증이 필요한 영상은 사용자가 직접 로그인한 Chrome 화면을 녹화하는 방식으로만 수집합니다.
- 재생목록 URL은 받지 않습니다(개별 영상 URL을 넣어 주세요). 라이브/예정 방송도 받지 않습니다.

## 4. 개발

[사용성 및 오류 검증 체크리스트](docs/usability-checklist.md)

[강의별 녹화 시작·종료 검증 결과](docs/recording-verification.md)

수집 종료 후 데이터 폴더의 `settings/reports`에서 배치별 JSON 보고서를 확인할 수 있습니다. 각 항목의 `recordings`에는 이번 실행에서 시작이 확인된 녹화 시도별 시각과 종료 확인 결과가 기록됩니다. 건너뛰거나 중지한 부분 녹화 파일은 보관함에 등록하지 않으며 경로는 `partial_path`에서 확인할 수 있습니다. OBS 상태가 불확실해 대기열이 중지되면 OBS에서 녹화 여부를 확인한 뒤 미완료 항목을 다시 시작하세요.

```bash
python -m pytest -q          # 전체 테스트 (UI 스모크 포함, 화면 없이 실행하려면 QT_QPA_PLATFORM=offscreen)
```
- 줄바꿈은 `.gitattributes`로 LF 통일(PowerShell 스크립트만 CRLF). 에디터는 `.editorconfig`를 따릅니다.
- OS별 차이는 [platform_utils.py](src/lecture_manager/platform_utils.py)에 모아 두었습니다 (기본 경로, 실행 파일 탐색, 절전 방지, 자격 증명 저장소).
- GitHub Actions가 Windows·macOS × Python 3.11·3.13·3.14에서 테스트합니다 ([tests.yml](.github/workflows/tests.yml)).
- VS Code: `.vscode/launch.json`에 UI·CLI·테스트 실행 구성이 있습니다.

## 5. 버전과 발행

- 현재 버전은 [`src/lecture_manager/__init__.py`](src/lecture_manager/__init__.py)의 `__version__`입니다. 앱 상단 로고 옆에 작게 표시되고, pyproject·실행파일·설치 파일 이름이 모두 이 값을 씁니다. 발행할 때마다 0.01씩 올립니다(1.0 → 1.01 → 1.02).
- 발행은 각 OS에서 그 OS의 설치 파일만 GitHub 릴리즈 `v<버전>`에 올립니다 (main을 커밋·푸쉬한 뒤). 릴리즈 전체에 Windows·맥 설치 파일이 각각 최신 1개만 남고, 설치 파일이 없어진 이전 릴리즈는 지웁니다(git 태그는 남김).
  - Windows: `python scripts/build_installer.py --upload` → `LectureAI-<버전>-Windows-Setup.exe` ([Inno Setup 6](https://jrsoftware.org/isinfo.php) 필요: `winget install JRSoftware.InnoSetup`, 스크립트: [packaging/windows](packaging/windows/LectureAI.iss)). `--upload` 없이 실행하면 설치 파일만 만듭니다.
  - 맥: `python3 scripts/release.py` → `LectureAI-<버전>-macOS-arm64.pkg` (Applications에 설치)
  - Windows 설치 파일은 실행할 때 상황을 보고 동작합니다: 처음이면 **설치**, 이전 버전이 있으면 **업데이트**, 같은 버전이면 **다시 설치(복구)**, 더 새 버전이 있으면 **이 버전으로 바꾸기**, 그리고 어느 경우든 **제거**를 고를 수 있습니다. 실행 중인 LectureAI는 닫고 진행하고, 끝나면 Chrome·OBS·FFmpeg 준비 상태를 보여 줍니다. 제거할 때 영상은 지우지 않으며, 설정·작업 기록·Chrome 로그인 정보는 지울지 묻습니다(기본: 남김).
