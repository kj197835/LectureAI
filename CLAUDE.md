# LectureAI 작업 규칙

## 발행 / 릴리즈
사용자가 "발행해줘", "릴리즈해줘" 등으로 요청하면 다음을 모두 한다.
1. 변경 사항을 커밋하고 main에 푸쉬한다 (먼저 원격 main을 pull 해 합친다).
2. 맥에서 `.venv/bin/python scripts/release.py`를 실행한다. 이 스크립트가
   - 맥 앱을 빌드해 설치 파일(`LectureAI-<버전>-macOS-arm64.pkg`, Applications에 설치)을 만들고,
   - GitHub 릴리즈 `v<버전>`을 만들어 올리고,
   - GitHub Actions `release-windows.yml`로 Windows 설치 파일(`LectureAI-<버전>-Windows-Setup.exe`)을 빌드해 같은 릴리즈에 올린 뒤,
   - 릴리즈에 맥·Windows 설치 파일이 각각 최신 1개만 있는지 확인한다.
3. 이전 릴리즈와 그 파일은 지운다 (예전 버전의 git 태그는 남긴다). 같은 버전으로 다시 발행하면 그 버전의 릴리즈를 새 빌드로 바꾼다.
4. 끝나면 릴리즈 주소와 올라간 두 파일 이름을 알려 준다.

## 버전
- 버전은 `src/lecture_manager/__init__.py`의 `__version__` 한 곳에만 있다 (pyproject도 이 값을 읽는다). 현재 1.0.
- 버전은 사용자가 요청할 때만 올린다. 발행한다고 버전을 올리지 않는다.
- 앱 상단 로고 옆에 작은 회색 글씨로 표시한다. 화면을 방해하지 않게 유지한다.
