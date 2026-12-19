# LectureAI 작업 규칙

## 발행 / 릴리즈
사용자가 "발행해줘", "릴리즈해줘" 등으로 요청하면 **지금 작업 중인 OS 의 설치 파일만** GitHub 에 발행한다.
- Windows 에서 발행 → Windows 설치 파일(`LectureAI-<버전>-Windows-Setup.exe`)만 올린다.
- 맥에서 발행 → 맥 설치 파일(`LectureAI-<버전>-macOS-arm64.pkg`)만 올린다.
- GitHub 릴리즈 전체에 **Windows 최신 1개, 맥 최신 1개만** 남긴다. 다른 OS 파일은 건드리지 않는다.

순서:
1. 원격 main 을 pull 해 합치고, 검증한 뒤, 변경 사항을 커밋하고 main 에 푸쉬한다.
2. 발행 스크립트를 실행한다 (커밋·푸쉬된 상태여야 실행된다).
   - Windows: `python scripts/build_installer.py --upload` (Inno Setup 6 필요)
   - 맥: `python3 scripts/release.py`
   두 스크립트 모두 `scripts/publish_common.py` 규칙을 따른다: 릴리즈 `v<버전>` 에 이 OS 파일을 올리고(같은 버전이면 바꿈),
   다른 릴리즈의 같은 OS 예전 파일은 지우고, 설치 파일이 남지 않은 릴리즈는 지운다(git 태그는 남김).
   태그 `v<버전>` 은 발행한 커밋으로 옮기고, 각 파일을 만든 커밋은 릴리즈 설명에 기록한다.
3. GitHub Actions 는 실행하지 않는다 (푸쉬는 코드 공유·백업용). `release-windows.yml` 은 쓰지 않는다.
4. 끝나면 릴리즈 주소와, 지금 릴리즈에 남은 Windows·맥 파일 이름을 알려 준다.

## 버전
- 버전은 `src/lecture_manager/__init__.py`의 `__version__` 한 곳에만 있다 (pyproject도 이 값을 읽는다). 현재 1.0.
- 버전은 사용자가 요청할 때만 올린다. 발행한다고 버전을 올리지 않는다.
- 앱 상단 로고 옆에 작은 회색 글씨로 표시한다. 화면을 방해하지 않게 유지한다.

## Windows 설치 파일
- `packaging/windows/LectureAI.iss` (Inno Setup 6). 한 파일로 상황에 맞게 설치 / 업데이트 / 다시 설치(복구) / 이전 버전으로 바꾸기 / 제거를 한다.
- AppId 는 바꾸지 않는다. 바꾸면 기존 설치를 업데이트하지 못하고 따로 설치된다.
- 제거할 때 영상은 지우지 않는다. 설정·작업 기록·Chrome 로그인 정보는 지울지 묻고 기본은 남긴다.
- 고친 뒤에는 실제로 설치 → 업데이트 → 제거를 해 보고 발행한다 (테스트 설치는 임시 폴더에, `LECTURE_MANAGER_ROOT` 는 가짜 폴더로).
