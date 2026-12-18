"""안전 파일명과 강의 폴더 구조 (요구사항서 5장).

Windows 규칙(금지 문자·예약어)을 모든 OS 에 똑같이 적용하고 한글은 NFC 로 정규화한다.
→ macOS 에서 만든 폴더를 Windows 로 옮겨도(또는 반대로) 이름이 깨지거나 달라지지 않는다.
"""

from __future__ import annotations

import re
import shutil
import unicodedata
from pathlib import Path

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def safe_filename(name: str, max_len: int = 80, fallback: str = "untitled") -> str:
    name = _INVALID.sub("_", unicodedata.normalize("NFC", name or ""))
    name = re.sub(r"\s+", " ", name).strip().rstrip(". ")
    if not name:
        name = fallback
    if name.split(".")[0].upper() in _RESERVED:
        name = f"_{name}"
    if len(name) > max_len:
        name = name[:max_len].rstrip(". ")
    return name


def lecture_dir(projects_dir: Path, course: str, lecture_id: int, title: str) -> Path:
    return Path(projects_dir) / safe_filename(course, fallback="course") / f"{lecture_id}_{safe_filename(title, 60)}"


def project_dir(projects_dir: Path, name: str, media_folder: str | None = None) -> Path:
    """프로젝트 영상 폴더: 직접 지정한 폴더가 있으면 그곳, 없으면 <저장 폴더>/<프로젝트 이름>."""
    return Path(media_folder) if media_folder else Path(projects_dir) / safe_filename(name, fallback="course")


def ensure_lecture_dirs(base: Path) -> dict[str, Path]:
    dirs = {name: base / name for name in ("source", "metadata", "logs")}
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    return dirs


def non_overwriting_path(target: Path) -> Path:
    """무인 연속 작업에서는 덮어쓰기 확인을 받을 수 없으므로, 기존 파일이 있으면 _2, _3… 을 붙인다."""
    if not target.exists():
        return target
    i = 2
    while True:
        candidate = target.with_name(f"{target.stem}_{i}{target.suffix}")
        if not candidate.exists():
            return candidate
        i += 1


def move_into_place(src: Path, dest: Path) -> Path:
    """임시 위치(OBS 출력 폴더)의 파일을 최종 경로로 옮긴다. 같은 드라이브면 rename, 아니면 복사 후 삭제."""
    dest = non_overwriting_path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    shutil.move(str(src), str(tmp))
    tmp.replace(dest)
    return dest


def free_space_mb(path: Path) -> float:
    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    return shutil.disk_usage(p).free / (1024 * 1024)
