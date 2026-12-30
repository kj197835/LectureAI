"""실행파일 빌드 (Windows: .exe / macOS: .app).

사용법 (가상환경에서):
    pip install -e ".[all,build]"
    python scripts/build_exe.py            # 폴더형(dist/LectureManager/) — 실행이 빠름
    python scripts/build_exe.py --onefile  # 단일 파일 — 배포가 간편, 첫 실행이 느림

Chrome은 시스템에 설치된 것을 쓰므로(channel="chrome") Playwright 브라우저는 포함하지 않는다.
'전용 브라우저로 녹화'용 Chromium 은 사용자가 고를 때 앱이 내려받는다(browser/chromium.py).
OBS, FFmpeg도 포함하지 않는다(선택 설치 도구).
"""

from __future__ import annotations

import argparse
import plistlib
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "LectureManager"
PRODUCT = "LectureAI"


def app_version() -> str:
    """src/lecture_manager/__init__.py 의 __version__ (패키지를 import 하지 않고 읽는다)."""
    text = (ROOT / "src" / "lecture_manager" / "__init__.py").read_text(encoding="utf-8")
    return re.search(r'^__version__ = "([^"]+)"', text, re.M).group(1)


def windows_version_file(version: str, path: Path) -> Path:
    """exe 속성 창의 '파일 버전·제품 버전'. PyInstaller --version-file 형식."""
    nums = [int(n) for n in re.findall(r"\d+", version)][:4]
    nums += [0] * (4 - len(nums))
    t = tuple(nums)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"""VSVersionInfo(
  ffi=FixedFileInfo(filevers={t}, prodvers={t}, mask=0x3f, flags=0x0, OS=0x40004,
                    fileType=0x1, subtype=0x0, date=(0, 0)),
  kids=[
    StringFileInfo([StringTable('041204b0', [
      StringStruct('CompanyName', '{PRODUCT}'),
      StringStruct('FileDescription', '{PRODUCT} - 강의 영상 수집'),
      StringStruct('FileVersion', '{version}'),
      StringStruct('InternalName', '{APP_NAME}'),
      StringStruct('OriginalFilename', '{APP_NAME}.exe'),
      StringStruct('ProductName', '{PRODUCT}'),
      StringStruct('ProductVersion', '{version}')])]),
    VarFileInfo([VarStruct('Translation', [0x0412, 1200])])
  ]
)
""", encoding="utf-8")
    return path


def stamp_mac_version(app: Path, version: str) -> None:
    """.app 의 Info.plist 에 버전을 넣고(Finder '정보 가져오기'에 보임) 다시 서명한다."""
    plist = app / "Contents" / "Info.plist"
    info = plistlib.loads(plist.read_bytes())
    info.update(CFBundleShortVersionString=version, CFBundleVersion=version, CFBundleDisplayName=PRODUCT)
    plist.write_bytes(plistlib.dumps(info))
    subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)

# 쓰지 않는 Qt 모듈은 빼서 용량을 줄인다.
QT_EXCLUDES = [
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtWebChannel", "PySide6.QtQuick", "PySide6.QtQml", "PySide6.QtQuickWidgets",
    "PySide6.Qt3DCore", "PySide6.Qt3DRender", "PySide6.QtCharts", "PySide6.QtDataVisualization",
    "PySide6.QtMultimedia", "PySide6.QtMultimediaWidgets", "PySide6.QtPdf", "PySide6.QtPdfWidgets",
    "PySide6.QtBluetooth", "PySide6.QtPositioning", "PySide6.QtSensors", "PySide6.QtSerialPort",
    "PySide6.QtTest", "PySide6.QtDesigner", "PySide6.QtHelp", "PySide6.QtSql", "PySide6.QtSvg",
    "tkinter",
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--onefile", action="store_true", help="단일 실행파일로 빌드")
    ap.add_argument("--console", action="store_true", help="디버깅용 콘솔 창 표시")
    args = ap.parse_args()

    import PyInstaller.__main__

    opts = [
        str(ROOT / "scripts" / "launcher.py"),
        "--name", APP_NAME,
        "--noconfirm",
        "--clean",
        "--paths", str(ROOT / "src"),
        "--distpath", str(ROOT / "dist"),
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        # 지연 import 되는 모듈들
        "--collect-submodules", "lecture_manager",
        "--collect-data", "lecture_manager",  # ui/sunset.png 등 리소스
        "--collect-submodules", "yt_dlp",
        "--collect-submodules", "keyring",
        "--hidden-import", "obsws_python",
        # Playwright 드라이버(node + 패키지)
        "--collect-all", "playwright",
        "--onefile" if args.onefile else "--onedir",
        "--console" if args.console else "--windowed",
    ]
    for mod in QT_EXCLUDES:
        opts += ["--exclude-module", mod]
    version = app_version()
    if sys.platform == "darwin":
        opts += ["--osx-bundle-identifier", "com.lecturemanager.app"]
    if sys.platform == "win32":
        opts += ["--version-file", str(windows_version_file(version, ROOT / "build" / "version_info.txt"))]
    if sys.platform in ("win32", "darwin"):
        icon = "lectureai.icns" if sys.platform == "darwin" else "lectureai.ico"
        opts += ["--icon", str(ROOT / "src" / "lecture_manager" / "ui" / icon)]

    PyInstaller.__main__.run(opts)

    if sys.platform == "darwin":
        out = ROOT / "dist" / f"{APP_NAME}.app"
        stamp_mac_version(out, version)
    elif args.onefile:
        out = ROOT / "dist" / f"{APP_NAME}.exe"
    else:
        out = ROOT / "dist" / APP_NAME / f"{APP_NAME}.exe"
    print(f"\n빌드 완료 (버전 {version}): {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
