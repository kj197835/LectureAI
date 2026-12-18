# AI Lecture Manager (MVP) – 다중 URL 연속 수집

여러 강의 URL을 넣으면 순서대로 처리합니다.

- **공개 URL (YouTube 등)** → 주소만 넣으면 자동 다운로드 (yt-dlp, 로그인 정보 사용 안 함)
- **로그인이 필요한 URL** → 자동 다운로드가 안 되면 Chrome + OBS로 **녹화**로 자동 전환

요구사항: [AI_Lecture_Manager_Requirements_v2.md](AI_Lecture_Manager_Requirements_v2.md) (F13, 4.1장)

지원 OS: **Windows 10/11, macOS 13+** (개발·실행 모두)

## 1. 설치

| | Windows | macOS |
|---|---|---|
| Python 3.11+ | `winget install Python.Python.3.13` | `brew install python@3.13` |
| 프로젝트 설정 | `powershell -ExecutionPolicy Bypass -File scripts\setup.ps1` | `bash scripts/setup.sh` |
| FFmpeg (권장) | `winget install Gyan.FFmpeg` | `brew install ffmpeg` |
| Chrome (녹화용) | `winget install Google.Chrome` | `brew install --cask google-chrome` |
| OBS (녹화용, 선택) | `winget install OBSProject.OBSStudio` | `brew install --cask obs` |

- FFmpeg가 있으면 고화질(영상+음성 병합) 다운로드와 길이·형식 검증을 합니다. 없으면 단일 파일 최고 화질로 받고 검증은 건너뜁니다.
- OBS는 녹화가 필요한 항목에만 씁니다. 없어도 다운로드는 동작합니다.
- OBS 설정: 도구 → WebSocket 서버 설정에서 서버 활성화(포트 4455). 장면은 Chrome 창 캡처 + 데스크톱 오디오로 구성합니다.
- **macOS**: 시스템 설정 → 개인정보 보호 및 보안 → **화면 기록**에서 OBS를 허용해야 합니다. 데스크톱 오디오 캡처는 OBS 30+의 macOS 오디오 캡처(또는 가상 오디오 장치)를 사용합니다.
- OBS 비밀번호는 환경변수 `OBS_WEBSOCKET_PASSWORD` 또는 OS 자격 증명 저장소(Windows 자격 증명 관리자 / macOS 키체인)에 둡니다. 설정 파일에는 저장하지 않습니다.

## 2. 실행

```powershell
# Windows
.venv\Scripts\python -m lecture_manager
```
```bash
# macOS
.venv/bin/python -m lecture_manager
```

1. **사이트 허용 관리**에서 도메인별로 *다운로드 허용* / *녹화 허용*을 근거와 함께 기록합니다.
   - Creative Commons 라이선스 영상(YouTube 등)은 확인 없이 자동 다운로드됩니다.
   - 허용 기록이 없는 사이트의 항목은 건너뜁니다(요구사항서 3장: 미확인 방식은 비활성).
2. URL 여러 개를 붙여넣고 **목록에 추가** (`URL | 제목 | 예상 길이` 형식 가능).
3. 수집 방식을 고르고 **연속 수집 시작**:
   - **자동**: 공개 영상이면 다운로드, 로그인·회원 전용이거나 직접 받을 영상이 없으면 녹화
   - **다운로드만** / **녹화만**
4. 녹화 항목은 처음 열리는 Chrome 창에서 직접 로그인 → 앱에서 **재개**.

CLI (두 OS 공통, `python`은 `.venv`의 파이썬):
```bash
python -m lecture_manager.batch_cli policy allow-download youtube.com --note "본인 채널"
python -m lecture_manager.batch_cli policy allow training.example.com --note "권리자 허가"
python -m lecture_manager.batch_cli run urls.txt --project "DJ" --dry-run
python -m lecture_manager.batch_cli run urls.txt --project "DJ" --method auto
python -m lecture_manager.batch_cli resume
```

데이터 위치 (환경변수 `LECTURE_MANAGER_ROOT`로 변경):
- Windows: `D:\AI_Lecture_Manager` (D: 드라이브가 없으면 `%USERPROFILE%\AI_Lecture_Manager`)
- macOS: `~/AI_Lecture_Manager`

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

```bash
python -m pytest -q          # 전체 테스트 (UI 스모크 포함, 화면 없이 실행하려면 QT_QPA_PLATFORM=offscreen)
```
- 줄바꿈은 `.gitattributes`로 LF 통일(PowerShell 스크립트만 CRLF). 에디터는 `.editorconfig`를 따릅니다.
- OS별 차이는 [platform_utils.py](src/lecture_manager/platform_utils.py)에 모아 두었습니다 (기본 경로, 실행 파일 탐색, 절전 방지, 자격 증명 저장소).
- GitHub Actions가 Windows·macOS × Python 3.11·3.13에서 테스트합니다 ([tests.yml](.github/workflows/tests.yml)).
- VS Code: `.vscode/launch.json`에 UI·CLI·테스트 실행 구성이 있습니다.
