"""발행: GitHub 릴리즈에 macOS·Windows 설치 파일을 올린다 (맥에서 실행).

    .venv/bin/python scripts/release.py

1. main 이 깨끗하고 GitHub(origin/main)과 같은지 확인한다 (커밋·푸쉬는 먼저 해 둔다).
2. 맥 앱을 빌드해 설치 파일(.pkg, /Applications 에 설치)을 만든다.
3. 기존 릴리즈를 모두 지우고(예전 버전의 git 태그는 남김) 현재 버전 태그(v<버전>)로 릴리즈를 새로 만든다.
   같은 버전으로 다시 발행하면 그 태그를 현재 커밋으로 옮긴다.
4. GitHub Actions(release-windows)로 Windows 설치 파일을 빌드해 같은 릴리즈에 올린다.
5. 릴리즈에 맥·Windows 설치 파일이 각각 1개씩만 있는지 확인한다.

버전은 src/lecture_manager/__init__.py 의 __version__ 이고, 사용자가 요청할 때만 올린다.
"""

from __future__ import annotations

import argparse
import json
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_exe import APP_NAME, PRODUCT, ROOT, app_version  # noqa: E402

BUNDLE_ID = "com.lecturemanager.app"

WORKFLOW = "release-windows.yml"


def find_gh() -> str:
    gh = shutil.which("gh") or str(Path.home() / ".local" / "bin" / "gh")
    if not Path(gh).exists():
        sys.exit("GitHub CLI(gh)가 필요합니다: https://cli.github.com")
    return gh


def run(*cmd: str, capture: bool = False, check: bool = True) -> str:
    print("$", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=capture, check=False)
    if check and r.returncode != 0:
        sys.exit(f"실패 ({r.returncode}): {' '.join(cmd)}\n{(r.stderr or '').strip()}")
    return (r.stdout or "").strip() if capture else ""


def check_git() -> str:
    if run("git", "status", "--porcelain", capture=True):
        sys.exit("커밋하지 않은 변경이 있습니다. 먼저 커밋하고 푸쉬하세요.")
    if run("git", "branch", "--show-current", capture=True) != "main":
        sys.exit("main 브랜치에서 실행하세요.")
    run("git", "fetch", "-q", "origin", "main")
    head, remote = run("git", "rev-parse", "HEAD", capture=True), run("git", "rev-parse", "origin/main", capture=True)
    if head != remote:
        sys.exit("main 이 GitHub(origin/main)과 다릅니다. 먼저 pull/push 하세요.")
    return head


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


NOTES = """## {product} {version}

| 설치 파일 | 대상 |
|---|---|
| `{mac}` | macOS 13 이상, Apple Silicon(M1 이상) |
| `{win}` | Windows 10/11 (64비트) |

**macOS**: pkg 를 열어 안내대로 설치하면 Applications 폴더에 `{app}` 이 설치됩니다. Apple 공증을 받지 않은 설치 파일이라
열 때 막히면 시스템 설정 → 개인정보 보호 및 보안 → **그래도 열기**를 누릅니다 (설치된 앱을 처음 열 때도 같음).

**Windows**: 설치 파일을 실행합니다(관리자 권한 불필요). SmartScreen 경고가 나오면 **추가 정보 → 실행**을 누릅니다.

녹화 기능에는 Google Chrome 과 OBS Studio 가 필요합니다. 공개 영상 다운로드는 둘 없이도 됩니다.
"""


def publish(gh: str, version: str, head: str, mac_file: Path) -> str:
    tag = f"v{version}"
    releases = json.loads(run(gh, "release", "list", "--limit", "100", "--json", "tagName", capture=True) or "[]")
    for rel in releases:
        old = rel["tagName"]
        # 이전 버전 릴리즈와 그 파일은 지우고 git 태그는 남긴다. 같은 버전이면 태그도 지워 현재 커밋으로 다시 만든다.
        run(gh, "release", "delete", old, "--yes", *(["--cleanup-tag"] if old == tag else []))
    if run("git", "ls-remote", "--tags", "origin", f"refs/tags/{tag}", capture=True):
        run("git", "push", "-q", "origin", f":refs/tags/{tag}")  # 릴리즈 없이 남아 있던 같은 태그
    run("git", "tag", "-d", tag, check=False, capture=True)
    notes = NOTES.format(product=PRODUCT, version=version, app=APP_NAME, mac=mac_file.name,
                         win=f"{PRODUCT}-{version}-Windows-Setup.exe")
    run(gh, "release", "create", tag, str(mac_file), "--target", head, "--title", f"{PRODUCT} {version}", "--notes", notes)
    return tag


def build_windows(gh: str, tag: str) -> None:
    before = {r["databaseId"] for r in json.loads(run(
        gh, "run", "list", "--workflow", WORKFLOW, "--limit", "20", "--json", "databaseId", capture=True) or "[]")}
    run(gh, "workflow", "run", WORKFLOW, "--ref", "main", "-f", f"tag={tag}")
    run_id = None
    for _ in range(60):  # 실행이 목록에 나타날 때까지
        time.sleep(3)
        runs = json.loads(run(gh, "run", "list", "--workflow", WORKFLOW, "--limit", "20",
                              "--json", "databaseId", capture=True) or "[]")
        new = [r["databaseId"] for r in runs if r["databaseId"] not in before]
        if new:
            run_id = str(max(new))
            break
    if run_id is None:
        sys.exit("Windows 빌드 워크플로 실행을 찾지 못했습니다. GitHub Actions 탭을 확인하세요.")
    print(f"Windows 빌드 진행 중 (보통 10분 안팎): run {run_id}", flush=True)
    run(gh, "run", "watch", run_id, "--exit-status", "--interval", "30")


def verify(gh: str, tag: str) -> str:
    info = json.loads(run(gh, "release", "view", tag, "--json", "assets,url", capture=True))
    names = [a["name"] for a in info["assets"]]
    mac = [n for n in names if "macOS" in n]
    win = [n for n in names if "Windows" in n]
    if len(mac) != 1 or len(win) != 1 or len(names) != 2:
        sys.exit(f"릴리즈 파일이 예상과 다릅니다: {names}")
    others = json.loads(run(gh, "release", "list", "--limit", "100", "--json", "tagName", capture=True) or "[]")
    if [r["tagName"] for r in others] != [tag]:
        sys.exit(f"다른 릴리즈가 남아 있습니다: {others}")
    print(f"\n발행 완료: {info['url']}\n  - {mac[0]}\n  - {win[0]}")
    return info["url"]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--skip-windows", action="store_true", help="Windows 설치 파일 빌드를 건너뜀 (확인용)")
    args = ap.parse_args()
    if sys.platform != "darwin":
        sys.exit("맥에서 실행하세요 (Windows 설치 파일은 GitHub Actions 가 만듭니다).")
    gh = find_gh()
    version = app_version()
    head = check_git()
    pkg = build_pkg(version)
    tag = publish(gh, version, head, pkg)
    if args.skip_windows:
        print(f"Windows 빌드를 건너뛰었습니다: {tag}")
        return 0
    build_windows(gh, tag)
    verify(gh, tag)
    return 0


if __name__ == "__main__":
    sys.exit(main())
