"""안전 파일명과 강의 폴더 구조 (요구사항서 5장).

Windows 규칙(금지 문자·예약어)을 모든 OS 에 똑같이 적용하고 한글은 NFC 로 정규화한다.
→ macOS 에서 만든 폴더를 Windows 로 옮겨도(또는 반대로) 이름이 깨지거나 달라지지 않는다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import time
import unicodedata
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable

from lecture_manager.platform_utils import IS_WINDOWS

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def write_json(path: Path, data: dict) -> None:
    """저장 도중 실패해도 기존 설정과 강의 정보를 유지한다."""
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        staged = Path(temp.name)
    try:
        staged.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        staged.replace(path)
    finally:
        staged.unlink(missing_ok=True)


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
    return lecture_folder(project_dir(projects_dir, course), lecture_id, title)


def lecture_folder(parent: Path, lecture_id: int, title: str) -> Path:
    """Windows에서 긴 루트 아래에도 결과·임시 파일이 들어가도록 폴더명만 줄인다."""
    name = safe_filename(title, 60)
    if IS_WINDOWS:
        prefix = str(parent.absolute() / f"{lecture_id}_")
        # UTF-16 코드 단위 기준으로 하위 폴더와 파일명에 35자를 남긴다.
        budget = 224 - len(prefix.encode("utf-16-le")) // 2
        if budget < 1:
            raise ValueError("저장 경로가 너무 깁니다. 저장 폴더에서 더 짧은 경로를 지정하세요.")
        name = name.encode("utf-16-le")[:2 * budget].decode("utf-16-le", errors="ignore").rstrip(". ") or "_"
    return parent / f"{lecture_id}_{name}"


METADATA_DIR = ".lectureai"  # 영상 옆에 두는 강의 정보(JSON) 폴더 – 숨김 처리


def lecture_file(parent: Path, number: int, title: str, suffix: str) -> Path:
    """녹화본 파일: <프로젝트 폴더>/<번호 3자리>_<제목><확장자>. 폴더를 따로 만들지 않아 한눈에 찾을 수 있다."""
    return parent / (lecture_folder(parent, f"{number:03d}", title).name + suffix)


def metadata_path(video: Path) -> Path:
    """영상의 강의 정보 파일. 이전 구조(<강의 폴더>/source/영상, <강의 폴더>/metadata/lecture.json)도 찾는다."""
    video = Path(video)
    old = video.parent.parent / "metadata" / "lecture.json"
    if video.parent.name == "source" and old.exists():
        return old
    # 같은 강의를 영상과 MP3 로 모두 받아도 서로의 정보 파일을 덮어쓰지 않게 한다.
    name = video.name if video.suffix.lower() == ".mp3" else video.stem
    return video.parent / METADATA_DIR / f"{name}.json"


def hide_folder(path: Path) -> None:
    """Windows 탐색기에서 보이지 않게 (macOS/Linux 는 이름이 . 으로 시작하면 이미 숨김)."""
    if IS_WINDOWS:
        try:
            import ctypes

            attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
            if attrs != -1:
                ctypes.windll.kernel32.SetFileAttributesW(str(path), attrs | 0x2)  # FILE_ATTRIBUTE_HIDDEN
        except Exception:
            pass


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


def file_in_use(path: Path) -> bool:
    """Windows 에서 다른 프로그램(예: 녹화를 마무리하는 OBS)이 파일을 아직 열고 있으면 True.

    이름을 잠깐 바꿔 보고 곧바로 되돌린다 (열려 있는 파일은 이름을 바꿀 수 없음).
    macOS/Linux 는 열린 파일도 옮길 수 있으므로 항상 False.
    """
    if not IS_WINDOWS or not Path(path).exists():
        return False
    probe = Path(path).with_name(Path(path).name + ".inuse-check")
    try:
        os.rename(path, probe)
    except PermissionError:
        return True
    except OSError:
        return False
    os.rename(probe, path)
    return False


def move_into_place(src: Path, dest: Path, wait_seconds: float = 120,
                    sleep: Callable[[float], None] = time.sleep) -> Path:
    """임시 위치(OBS 출력 폴더)의 파일을 최종 경로로 옮긴다. 같은 드라이브면 rename, 아니면 복사 후 삭제.

    원본이 아직 다른 프로그램에 열려 있으면(WinError 32) 반쯤 복사된 파일을 지우고 잠시 뒤 다시 시도한다.
    """
    dest = non_overwriting_path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = non_overwriting_path(dest.with_name(dest.name + ".part"))
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            shutil.move(str(src), str(tmp))
            break
        except PermissionError:
            if Path(src).exists():  # 원본이 남아 있으면 복사본은 불완전할 수 있으므로 버리고 다시
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
            elif tmp.exists():  # 원본은 이미 옮겨졌다
                break
            if time.monotonic() >= deadline:
                raise
            sleep(2)
    tmp.replace(dest)
    return dest


def free_space_mb(path: Path) -> float:
    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    return shutil.disk_usage(p).free / (1024 * 1024)
