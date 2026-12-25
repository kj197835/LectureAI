"""공개 URL 자동 다운로드 어댑터 (F04) – yt-dlp 사용.

원칙 (요구사항서 3장):
- 로그인 없이 공개적으로 재생 가능한 영상만 받는다. 쿠키/계정 정보를 넘기지 않는다.
- DRM 이 걸린 포맷은 받지 않는다 (allow_unplayable_formats 사용 안 함).
- 로그인·회원 전용·비공개 등 인증이 필요하면 AUTH_REQUIRED 로 알려서 호출 측이 '녹화'로 전환하게 한다.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Protocol

from lecture_manager.platform_utils import find_executable

log = logging.getLogger(__name__)


class DownloadProbeError(Exception):
    AUTH_REQUIRED = "auth_required"   # 로그인/회원/비공개 → 녹화로 전환 가능
    UNSUPPORTED = "unsupported"       # 직접 받을 수 있는 영상이 없음 → 녹화로 전환 가능
    DRM = "drm"                       # DRM → 다운로드·녹화 모두 하지 않음
    UNAVAILABLE = "unavailable"       # 삭제됨/지역 제한/라이브 등
    NETWORK = "network"               # 일시적 → 재시도
    TOOL_MISSING = "tool_missing"     # FFmpeg 등 필요한 프로그램이 없음 → 설치 안내

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


class DownloadCancelledByUser(Exception):
    pass


@dataclass
class RemoteMediaInfo:
    title: str
    duration: float | None
    webpage_url: str
    extractor: str
    uploader: str | None = None
    license: str | None = None
    filesize_approx: int | None = None
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def is_creative_commons(self) -> bool:
        lic = (self.license or "").lower()
        return "creative commons" in lic or lic.startswith("cc")

    def summary(self) -> dict:
        return {"title": self.title, "duration": self.duration, "webpage_url": self.webpage_url,
                "extractor": self.extractor, "uploader": self.uploader, "license": self.license}


class Downloader(Protocol):
    def probe(self, url: str) -> RemoteMediaInfo: ...
    def download(self, url: str, out_dir: Path, on_progress: Callable[[float], None],
                 should_stop: Callable[[], bool], audio_only: bool = False) -> Path:
        """audio_only 면 소리만 받아 MP3 로 저장한다."""
        ...


_AUTH_HINTS = ("sign in", "log in", "login", "members-only", "members only", "join this channel",
               "private video", "requires authentication", "account", "cookies", "subscriber",
               "premium", "purchase", "rental", "paywall", "confirm your age", "age-restricted",
               "http error 401", "http error 403", "unauthorized", "forbidden")
_DRM_HINTS = ("drm", "widevine", "playready", "fairplay")
_UNSUPPORTED_HINTS = ("unsupported url", "no video formats", "no media found", "unable to extract")
_UNAVAILABLE_HINTS = ("video unavailable", "has been removed", "not available in your country",
                      "geo restrict", "this live event", "is live", "premieres in")


def classify_error(message: str) -> str:
    m = message.lower()
    if any(h in m for h in _DRM_HINTS):
        return DownloadProbeError.DRM
    if any(h in m for h in _AUTH_HINTS):
        return DownloadProbeError.AUTH_REQUIRED
    if any(h in m for h in _UNSUPPORTED_HINTS):
        return DownloadProbeError.UNSUPPORTED
    if any(h in m for h in _UNAVAILABLE_HINTS):
        return DownloadProbeError.UNAVAILABLE
    return DownloadProbeError.NETWORK


class _QuietLogger:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): log.debug("yt-dlp: %s", msg)
    def error(self, msg): log.debug("yt-dlp: %s", msg)


MP3_BITRATE = "192"  # kbps


class YtDlpDownloader:
    def __init__(self, max_height: int = 1080):
        self.max_height = max_height

    def _base_opts(self) -> dict:
        opts = {
            "quiet": True, "no_warnings": True, "noprogress": True, "logger": _QuietLogger(),
            "noplaylist": True,
            "socket_timeout": 30,
            "retries": 3,
            # 쿠키·계정 옵션(cookiefile, cookiesfrombrowser, username …)은 의도적으로 넣지 않는다.
        }
        ffmpeg = find_executable("ffmpeg")
        if ffmpeg:
            opts["ffmpeg_location"] = ffmpeg
        return opts

    def _import(self):
        try:
            import yt_dlp  # type: ignore
        except ImportError as e:
            raise DownloadProbeError(DownloadProbeError.UNSUPPORTED,
                                     "yt-dlp 패키지가 설치되어 있지 않습니다 (pip install yt-dlp)") from e
        return yt_dlp

    def probe(self, url: str) -> RemoteMediaInfo:
        yt_dlp = self._import()
        try:
            with yt_dlp.YoutubeDL({**self._base_opts(), "skip_download": True}) as ydl:
                info = ydl.extract_info(url, download=False)
        except yt_dlp.utils.DownloadError as e:
            msg = str(e).replace("ERROR: ", "")
            raise DownloadProbeError(classify_error(msg), msg[:300]) from None
        if info is None:
            raise DownloadProbeError(DownloadProbeError.UNSUPPORTED, "영상 정보를 찾을 수 없습니다")
        if info.get("_type") == "playlist":
            raise DownloadProbeError(DownloadProbeError.UNAVAILABLE,
                                     "재생목록 URL 입니다 – 개별 영상 URL 을 넣어 주세요")
        if info.get("is_live") or info.get("live_status") in ("is_live", "is_upcoming"):
            raise DownloadProbeError(DownloadProbeError.UNAVAILABLE, "라이브/예정 방송은 다운로드하지 않습니다")
        video_formats = [f for f in info.get("formats") or [] if f.get("vcodec") not in (None, "none")]
        if info.get("_has_drm") or (video_formats and all(f.get("has_drm") for f in video_formats)):
            # yt-dlp 는 DRM 포맷을 기본으로 제외한다. 받을 수 있는 포맷이 DRM 뿐이면 중단.
            raise DownloadProbeError(DownloadProbeError.DRM, "DRM 보호 영상입니다")
        return RemoteMediaInfo(
            title=info.get("title") or "", duration=info.get("duration"),
            webpage_url=info.get("webpage_url") or url, extractor=info.get("extractor_key") or "",
            uploader=info.get("uploader"), license=info.get("license"),
            filesize_approx=info.get("filesize") or info.get("filesize_approx"), raw=info,
        )

    def download(self, url: str, out_dir: Path, on_progress: Callable[[float], None],
                 should_stop: Callable[[], bool], audio_only: bool = False) -> Path:
        yt_dlp = self._import()
        if audio_only and not (find_executable("ffmpeg") and find_executable("ffprobe")):
            raise DownloadProbeError(DownloadProbeError.TOOL_MISSING,
                                     "MP3 로 저장하려면 FFmpeg 가 필요합니다. FFmpeg 를 설치한 뒤 다시 시도하세요.")
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)
        h = self.max_height
        has_ffmpeg = find_executable("ffmpeg") is not None
        # ffmpeg 가 있으면 영상+음성을 따로 받아 합치고(고화질), 없으면 하나로 된 파일 중 최상
        fmt = (f"bv*[height<={h}]+ba/b[height<={h}]/b" if has_ffmpeg
               else f"b[height<={h}][acodec!=none][vcodec!=none]/b")
        final: dict = {}
        stopped = threading.Event()

        def hook(d: dict) -> None:
            if should_stop():
                stopped.set()
                raise yt_dlp.utils.DownloadCancelled("사용자 취소")
            if d.get("status") == "downloading":
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                if total:
                    on_progress(min(0.99, d.get("downloaded_bytes", 0) / total))
            elif d.get("status") == "finished":
                final["path"] = d.get("filename")

        def post_hook(d: dict) -> None:
            if d.get("status") == "finished" and d.get("info_dict", {}).get("filepath"):
                final["path"] = d["info_dict"]["filepath"]

        opts = {**self._base_opts(), "format": fmt, "outtmpl": str(out_dir / "download.%(ext)s"),
                # 같은 해상도면 H.264 + AAC 를 고른다. 기본 선택은 AV1/VP9 + Opus 가 되기 쉬운데, MP4 에 담아도
                # Windows 기본 플레이어(AV1 확장 미설치)·QuickTime 등에서 재생되지 않거나 화면이 안 나올 수 있다.
                "format_sort": [f"res:{h}", "vcodec:h264", "acodec:aac"],
                "progress_hooks": [hook], "postprocessor_hooks": [post_hook],
                "merge_output_format": "mp4" if has_ffmpeg else None, "overwrites": True}
        if audio_only:
            # 소리만 있는 포맷을 받고, 없으면(소리·영상이 한 파일) 받은 파일에서 소리만 꺼낸다. 원본이 MP3 면 그대로 둔다.
            opts.update(format="ba/b", merge_output_format=None, format_sort=None, postprocessors=[
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": MP3_BITRATE},
                {"key": "FFmpegMetadata"}])
        try:
            with yt_dlp.YoutubeDL({k: v for k, v in opts.items() if v is not None}) as ydl:
                info = ydl.extract_info(url, download=True)
                path = final.get("path") or (info and info.get("requested_downloads", [{}])[0].get("filepath"))
        except (yt_dlp.utils.DownloadCancelled, yt_dlp.utils.DownloadError) as e:
            if stopped.is_set():
                raise DownloadCancelledByUser() from None
            msg = str(e).replace("ERROR: ", "")
            raise DownloadProbeError(classify_error(msg), msg[:300]) from None
        if not path or not Path(path).exists():
            candidates = sorted(out_dir.glob("download.*"), key=lambda p: p.stat().st_size, reverse=True)
            candidates = [c for c in candidates if not c.name.endswith((".part", ".ytdl"))]
            if not candidates:
                raise DownloadProbeError(DownloadProbeError.NETWORK, "다운로드된 파일을 찾을 수 없습니다")
            path = candidates[0]
        on_progress(1.0)
        return Path(path)
