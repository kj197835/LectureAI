"""GitHub 릴리즈 발행 공통 규칙 (Windows: build_installer.py --upload, macOS: release.py).

- 발행한 OS 의 설치 파일만 올린다. Windows 에서 발행하면 Windows 파일, 맥에서 발행하면 맥 파일.
- 릴리즈는 버전마다 하나(v<버전>). 이번 버전 릴리즈에 이 OS 파일을 올리고(같은 이름이면 바꿈),
  다른 릴리즈에 있는 같은 OS 의 예전 파일은 지운다. 그래서 전체 릴리즈에 Windows 최신 1개, 맥 최신 1개만 남는다.
- 설치 파일이 하나도 남지 않은 릴리즈는 지운다 (git 태그는 남긴다).
- 릴리즈 태그 v<버전> 은 이번에 발행한 커밋으로 옮긴다. 각 파일을 만든 커밋은 릴리즈 설명에 적는다.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PLATFORMS = {"Windows": "Windows 10/11 (64비트)", "macOS": "macOS 13 이상, Apple Silicon(M1 이상)"}
INSTALL_HELP = {
    "Windows": ("설치 파일을 실행합니다(관리자 권한 불필요). SmartScreen 경고가 나오면 **추가 정보 → 실행**을 누릅니다. "
                "이미 설치되어 있으면 같은 설치 파일로 업데이트·다시 설치·제거를 고를 수 있고, 제거해도 영상은 지워지지 않습니다."),
    "macOS": ("pkg 를 열어 안내대로 설치하면 Applications 폴더에 앱이 설치됩니다. Apple 공증을 받지 않은 설치 파일이라 열 때 막히면 "
              "시스템 설정 → 개인정보 보호 및 보안 → **그래도 열기**를 누릅니다 (설치된 앱을 처음 열 때도 같음)."),
}
_MARK = re.compile(r"<!-- built (\w+) ([0-9a-f]{7,40}) (\S+) -->")


def find_gh() -> str:
    gh = shutil.which("gh") or str(Path.home() / ".local" / "bin" / "gh")
    if not Path(gh).exists():
        sys.exit("GitHub CLI(gh)가 필요합니다: https://cli.github.com")
    return gh


def run(*cmd: str, capture: bool = False, check: bool = True) -> str:
    print("$", " ".join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=capture, check=False, encoding="utf-8")
    if check and r.returncode != 0:
        sys.exit(f"실패 ({r.returncode}): {' '.join(cmd)}\n{(r.stderr or '').strip()}")
    return (r.stdout or "").strip() if capture else ""


def check_git() -> str:
    """main 이 깨끗하고 GitHub(origin/main)과 같은지 확인하고 HEAD 커밋을 돌려준다."""
    if run("git", "status", "--porcelain", capture=True):
        sys.exit("커밋하지 않은 변경이 있습니다. 먼저 커밋하고 푸쉬하세요.")
    if run("git", "branch", "--show-current", capture=True) != "main":
        sys.exit("main 브랜치에서 실행하세요.")
    run("git", "fetch", "-q", "origin", "main")
    head, remote = run("git", "rev-parse", "HEAD", capture=True), run("git", "rev-parse", "origin/main", capture=True)
    if head != remote:
        sys.exit("main 이 GitHub(origin/main)과 다릅니다. 먼저 pull/push 하세요.")
    return head


def platform_of(name: str) -> str | None:
    return next((p for p in PLATFORMS if p in name), None)


def _releases(gh: str) -> list[dict]:
    tags = [r["tagName"] for r in json.loads(run(gh, "release", "list", "--limit", "100", "--json", "tagName",
                                                 capture=True) or "[]")]
    return [json.loads(run(gh, "release", "view", t, "--json", "tagName,assets,body,url", capture=True)) for t in tags]


def _notes(product: str, version: str, files: dict[str, tuple[str, str]]) -> str:
    """files: {OS: (파일 이름, 만든 커밋)}"""
    rows = "\n".join(f"| `{name}` | {PLATFORMS[p]} |" for p, (name, _) in sorted(files.items()))
    help_ = "\n\n".join(f"**{p}**: {INSTALL_HELP[p]}" for p in sorted(files))
    marks = "\n".join(f"<!-- built {p} {sha} {name} -->" for p, (name, sha) in sorted(files.items()))
    return (f"## {product} {version}\n\n| 설치 파일 | 대상 |\n|---|---|\n{rows}\n\n{help_}\n\n"
            "녹화 기능에는 Google Chrome 과 OBS Studio 가 필요합니다. 공개 영상 다운로드는 둘 없이도 됩니다.\n\n"
            "Windows·맥 설치 파일은 각 OS 에서 따로 발행하므로 버전이 다를 수 있습니다. 각 OS 의 최신 파일만 남깁니다.\n"
            f"{marks}\n")


def publish_installer(platform: str, file: Path, product: str, version: str, head: str) -> str:
    """이 OS 의 설치 파일을 릴리즈 v<version> 에 올리고, 다른 릴리즈의 같은 OS 파일·빈 릴리즈를 정리한다."""
    assert platform in PLATFORMS and platform in file.name, (platform, file.name)
    gh = find_gh()
    tag = f"v{version}"
    releases = _releases(gh)
    current = next((r for r in releases if r["tagName"] == tag), None)

    # 이번 버전 릴리즈: 다른 OS 파일(과 그 커밋 기록)은 유지하고 이 OS 파일만 바꾼다
    files: dict[str, tuple[str, str]] = {}
    if current:
        built = {m.group(1): (m.group(3), m.group(2)) for m in _MARK.finditer(current.get("body") or "")}
        # 기록이 없던 예전 릴리즈: 지금 태그가 가리키는 커밋에서 만든 것으로 본다 (태그를 옮기기 전에 읽음)
        run("git", "fetch", "-q", "-f", "origin", f"refs/tags/{tag}:refs/tags/{tag}", check=False)
        tagged = run("git", "rev-list", "-n", "1", tag, capture=True, check=False)[:12] or "unknown"
        for a in current["assets"]:
            p = platform_of(a["name"])
            if p and p != platform:
                files[p] = (a["name"], built.get(p, ("", tagged))[1])
    files[platform] = (file.name, head[:12])
    notes = _notes(product, version, files)

    # 태그를 이번 커밋으로 (릴리즈는 태그 이름으로 연결되어 있어 그대로 유지된다)
    run("git", "tag", "-f", tag, head, capture=True)
    run("git", "push", "-q", "-f", "origin", f"refs/tags/{tag}")
    if current:
        for a in current["assets"]:
            if platform_of(a["name"]) == platform and a["name"] != file.name:
                run(gh, "release", "delete-asset", tag, a["name"], "--yes")
        run(gh, "release", "upload", tag, str(file), "--clobber")
        run(gh, "release", "edit", tag, "--title", f"{product} {version}", "--notes", notes, "--latest")
    else:
        run(gh, "release", "create", tag, str(file), "--target", head, "--title", f"{product} {version}",
            "--notes", notes, "--latest")

    # 다른 릴리즈: 같은 OS 의 예전 파일 삭제, 설치 파일이 없어진 릴리즈 삭제 (태그는 남김)
    for r in releases:
        if r["tagName"] == tag:
            continue
        left = []
        for a in r["assets"]:
            if platform_of(a["name"]) == platform:
                run(gh, "release", "delete-asset", r["tagName"], a["name"], "--yes")
            elif platform_of(a["name"]):
                left.append(a["name"])
        if not left:
            run(gh, "release", "delete", r["tagName"], "--yes")
    return verify(gh, platform, file.name)


def verify(gh: str, platform: str, name: str) -> str:
    """전체 릴리즈에 OS 마다 설치 파일이 최대 1개이고, 이번 파일이 올라가 있는지 확인한다."""
    releases = _releases(gh)
    found: dict[str, list[str]] = {p: [] for p in PLATFORMS}
    url = ""
    for r in releases:
        for a in r["assets"]:
            p = platform_of(a["name"])
            if p:
                found[p].append(f"{r['tagName']}/{a['name']}")
                if a["name"] == name:
                    url = r["url"]
    if any(len(v) > 1 for v in found.values()) or not url:
        sys.exit(f"릴리즈 정리 결과가 예상과 다릅니다: {found}")
    print(f"\n발행 완료 ({platform}): {url}")
    for p, v in found.items():
        print(f"  - {p}: {v[0] if v else '(없음)'}")
    return url
