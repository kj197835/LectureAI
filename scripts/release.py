"""발행 (맥): GitHub 릴리즈에 macOS 설치 파일(.pkg)을 올린다.

    python3 scripts/release.py

1. main 이 깨끗하고 GitHub(origin/main)과 같은지 확인한다 (커밋·푸쉬는 먼저 해 둔다).
2. 맥 앱을 빌드해 설치 파일(.pkg, /Applications 에 설치)을 만든다.
3. 릴리즈 v<버전> 에 맥 파일만 올리고, 다른 릴리즈의 예전 맥 파일은 지운다 (Windows 파일은 그대로).
   Windows 설치 파일은 Windows 에서 python scripts/build_installer.py --upload 로 따로 발행한다.
   규칙: scripts/publish_common.py (OS 마다 최신 1개만 유지, 빈 릴리즈 삭제, git 태그는 남김).

버전은 src/lecture_manager/__init__.py 의 __version__ 이고, 발행 요청마다 0.01 올린다 (CLAUDE.md '버전').
"""

from __future__ import annotations

import argparse
import plistlib
import re
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_exe import APP_NAME, PRODUCT, ROOT, app_version  # noqa: E402
from publish_common import check_git, publish_installer, run  # noqa: E402

BUNDLE_ID = "com.lecturemanager.app"

def build_pkg(version: str) -> Path:
    """앱을 /Applications 에 설치하는 macOS 설치 패키지(.pkg)를 만든다."""
    run(sys.executable, str(ROOT / "scripts" / "build_exe.py"))
    app = ROOT / "dist" / f"{APP_NAME}.app"
    out_dir = ROOT / "dist" / "installer"
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob(f"{PRODUCT}-*-macOS-*"):
        old.unlink()  # 예전 설치 파일
    pkg = out_dir / f"{PRODUCT}-{version}-macOS-arm64.pkg"
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        root = tmp / "root"
        root.mkdir()
        run("ditto", str(app), str(root / f"{APP_NAME}.app"))  # 서명·확장 속성 그대로 복사
        # 같은 번들 ID 의 앱이 다른 곳(예: 개발 폴더)에 있으면 Installer 가 거기에 덮어쓰지 않도록 위치 고정
        comp = tmp / "component.plist"
        run("pkgbuild", "--analyze", "--root", str(root), str(comp))
        bundles = plistlib.loads(comp.read_bytes())
        for b in bundles:
            b.update(BundleIsRelocatable=False, BundleIsVersionChecked=False, BundleOverwriteAction="upgrade")
        comp.write_bytes(plistlib.dumps(bundles))
        component = tmp / "component.pkg"
        run("pkgbuild", "--root", str(root), "--component-plist", str(comp), "--install-location", "/Applications",
            "--identifier", BUNDLE_ID, "--version", version, str(component))
        dist = tmp / "distribution.xml"
        run("productbuild", "--synthesize", "--package", str(component), str(dist))
        xml = dist.read_text(encoding="utf-8")
        extra = (f"    <title>{PRODUCT} {version}</title>\n"
                 '    <options customize="never" require-scripts="false" hostArchitectures="arm64"/>\n'
                 '    <allowed-os-versions><os-version min="13.0"/></allowed-os-versions>\n'
                 '    <domains enable_anywhere="false" enable_currentUserHome="false" enable_localSystem="true"/>\n')
        xml = re.sub(r"[ \t]*<options\b[^>]*/>\n", "", xml)  # 자동 생성된 옵션(Intel 포함)은 아래 것으로 대체
        xml = xml.replace('<installer-gui-script minSpecVersion="1">\n',
                          '<installer-gui-script minSpecVersion="1">\n' + extra, 1)
        dist.write_text(xml, encoding="utf-8")
        run("productbuild", "--distribution", str(dist), "--package-path", str(tmp), str(pkg))
    return pkg


def main() -> int:
    argparse.ArgumentParser(description=__doc__.splitlines()[0]).parse_args()
    if sys.platform != "darwin":
        sys.exit("맥에서 실행하세요. Windows 설치 파일은 Windows 에서 python scripts/build_installer.py --upload 로 발행합니다.")
    version = app_version()
    head = check_git()
    pkg = build_pkg(version)
    publish_installer("macOS", pkg, PRODUCT, version, head)
    return 0


if __name__ == "__main__":
    sys.exit(main())
