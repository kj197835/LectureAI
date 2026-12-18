"""실행파일 빌드 (Windows: .exe / macOS: .app).

사용법 (가상환경에서):
    pip install -e ".[all,build]"
    python scripts/build_exe.py            # 폴더형(dist/LectureManager/) — 실행이 빠름
    python scripts/build_exe.py --onefile  # 단일 파일 — 배포가 간편, 첫 실행이 느림

Chrome은 시스템에 설치된 것을 쓰므로(channel="chrome") Playwright 브라우저는 포함하지 않는다.
OBS, FFmpeg도 포함하지 않는다(선택 설치 도구).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_NAME = "LectureManager"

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
    if sys.platform == "darwin":
        opts += ["--osx-bundle-identifier", "com.lecturemanager.app"]
    if sys.platform in ("win32", "darwin"):
        icon = "lectureai.icns" if sys.platform == "darwin" else "lectureai.ico"
        opts += ["--icon", str(ROOT / "src" / "lecture_manager" / "ui" / icon)]

    PyInstaller.__main__.run(opts)

    if sys.platform == "darwin":
        out = ROOT / "dist" / f"{APP_NAME}.app"
    elif args.onefile:
        out = ROOT / "dist" / f"{APP_NAME}.exe"
    else:
        out = ROOT / "dist" / APP_NAME / f"{APP_NAME}.exe"
    print(f"\n빌드 완료: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
