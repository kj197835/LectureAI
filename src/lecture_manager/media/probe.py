"""FFprobe 메타데이터 검증과 SHA-256 (F08)."""

from __future__ import annotations

import hashlib
import json
import logging
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from lecture_manager.platform_utils import find_executable, no_window_flags

log = logging.getLogger(__name__)


class MediaValidationError(Exception):
    pass


@dataclass
class MediaInfo:
    size: int
    duration: float | None
    format: str | None
    probed: bool  # ffprobe 로 실제 검증했는지 여부


def sha256_file(path: Path, chunk: int = 4 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
    return h.hexdigest()


def is_silent(path: Path, seconds: int = 300) -> bool | None:
    """앞부분(seconds 초)에 소리가 전혀 없으면 True. FFmpeg 가 없거나 확인할 수 없으면 None."""
    ffmpeg = find_executable("ffmpeg")
    if not ffmpeg:
        return None
    try:
        proc = subprocess.run(
            [ffmpeg, "-nostdin", "-hide_banner", "-t", str(seconds), "-i", str(path), "-map", "0:a:0",
             "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120,
            creationflags=no_window_flags())
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"max_volume: (-?[\d.]+|-inf) dB", proc.stderr)
    return float(match[1]) < -80 if match else None


def probe_media(path: Path) -> MediaInfo:
    path = Path(path)
    size = path.stat().st_size
    if size == 0:
        raise MediaValidationError(f"빈 파일: {path}")
    ffprobe = find_executable("ffprobe")
    if not ffprobe:
        log.warning("ffprobe를 찾을 수 없어 길이/형식 검증을 건너뜁니다: %s", path.name)
        return MediaInfo(size=size, duration=None, format=path.suffix.lstrip(".") or None, probed=False)
    proc = subprocess.run(
        [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=no_window_flags(),
    )
    if proc.returncode != 0:
        raise MediaValidationError(f"손상되었거나 읽을 수 없는 영상: {proc.stderr.strip()[:300]}")
    data = json.loads(proc.stdout or "{}")
    fmt = data.get("format", {})
    kinds = {s.get("codec_type") for s in data.get("streams", [])}
    if path.suffix.lower() == ".mp3":
        if "audio" not in kinds:
            raise MediaValidationError("오디오 스트림이 없습니다")
    elif "video" not in kinds:
        raise MediaValidationError("비디오 스트림이 없습니다")
    duration = float(fmt["duration"]) if fmt.get("duration") else None
    return MediaInfo(size=size, duration=duration, format=fmt.get("format_name"), probed=True)
