"""Windows 설치 파일 만들기 (Windows 에서 실행):

    python scripts/build_installer.py              # exe 빌드 + 설치 파일 -> dist/installer/LectureAI-<버전>-Windows-Setup.exe
    python scripts/build_installer.py --no-build   # 이미 만든 dist/LectureManager 로 설치 파일만
    python scripts/build_installer.py --upload     # 발행: GitHub 릴리즈 v<버전> 에 Windows 설치 파일을 올림

필요: Inno Setup 6 (winget install JRSoftware.InnoSetup). 설치 파일의 동작은 packaging/windows/LectureAI.iss 참고.
--upload 는 main 을 커밋·푸쉬한 뒤에 쓴다. Windows 파일만 올리고 맥 파일은 건드리지 않으며, 전체 릴리즈에
Windows 최신 1개만 남긴다 (규칙: scripts/publish_common.py).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_exe import APP_NAME, PRODUCT, ROOT, app_version  # noqa: E402
from publish_common import check_git, publish_installer  # noqa: E402

ISS = ROOT / "packaging" / "windows" / "LectureAI.iss"


def find_iscc() -> Path:
    candidates = [shutil.which("ISCC")]
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            candidates.append(str(Path(base) / ("Programs" if base == os.environ.get("LOCALAPPDATA") else "")
                                  / "Inno Setup 6" / "ISCC.exe"))
    for c in candidates:
        if c and Path(c).exists():
            return Path(c)
    sys.exit("Inno Setup 6 이 필요합니다:  winget install JRSoftware.InnoSetup")


def build(no_build: bool) -> Path:
    version = app_version()
    if not no_build:
        subprocess.run([sys.executable, str(ROOT / "scripts" / "build_exe.py")], check=True)
    exe = ROOT / "dist" / APP_NAME / f"{APP_NAME}.exe"
    if not exe.exists():
        sys.exit(f"{exe} 가 없습니다. --no-build 없이 실행하세요.")
    out_dir = ROOT / "dist" / "installer"
    for old in out_dir.glob(f"{PRODUCT}-*-Windows-Setup.exe"):
        old.unlink()  # 예전 버전 설치 파일
    subprocess.run([str(find_iscc()), "/Q", f"/DAppVersion={version}", str(ISS)], check=True)
    setup = out_dir / f"{PRODUCT}-{version}-Windows-Setup.exe"
    print(f"\n설치 파일 (버전 {version}): {setup}  ({setup.stat().st_size / 1e6:.0f} MB)")
    return setup


def main() -> int:
    if sys.platform != "win32":
        sys.exit("Windows 에서 실행하세요.")
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--no-build", action="store_true", help="exe 를 다시 빌드하지 않음")
    ap.add_argument("--upload", action="store_true", help="GitHub 릴리즈에 Windows 설치 파일 발행")
    args = ap.parse_args()
    head = check_git() if args.upload else None  # 발행은 GitHub 에 올린 커밋으로만
    setup = build(args.no_build)
    if args.upload:
        publish_installer("Windows", setup, PRODUCT, app_version(), head)
    return 0


if __name__ == "__main__":
    sys.exit(main())
