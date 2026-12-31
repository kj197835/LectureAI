"""여러 URL 연속 수집 실행기 (F04 + F06 + F10 + F11).

항목마다 수집 방식(auto / download / record):
  auto     : 공개 영상 확인(yt-dlp, 쿠키 없음) → 받을 수 있으면 다운로드.
             로그인·회원 전용 등 인증이 필요하거나 직접 받을 영상이 없으면 → 녹화로 전환.
  download : 다운로드만
  record   : 녹화만
OBS·Chrome 은 녹화가 실제로 필요한 항목에서만 시작한다 (다운로드만 하는 목록은 OBS 없이 동작).

녹화 흐름:
  저장 공간 확인 → 페이지 열기(로그인/접근 오류 감지) → <video> 탐색(DRM 이면 건너뜀)
  → OBS 녹화 시작 → 재생 → 종료 감지 → OBS 녹화 종료 → 파일 이동·검증·체크섬·중복 확인 → DB/JSON 기록

대기열 제어:
  - 일시정지: 현재 항목을 끝까지 녹화한 뒤 멈춘다 (요구사항서 4장: 일시정지는 대기열 기준).
  - 건너뛰기: 현재 항목의 녹화를 즉시 종료하고 다음 항목으로.
  - 중지: 현재 항목을 취소하고 실행 종료 (남은 항목은 대기 상태로 보존 → 나중에 이어서 실행).
  - 로그인 필요·저장 공간 부족: 자동으로 일시정지하고 사용자에게 알림 → 해결 후 재개.

UI 와 분리되어 있으며, run() 은 작업 스레드에서 호출한다.
"""

from __future__ import annotations

import json
import logging
import secrets
import shutil
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable

from lecture_manager.acquisition.obs_capture import (
    WINDOW_SOURCE, ObsCaptureLost, ObsNotInstalledError, ObsStateUnknown, ObsUnavailableError, Recorder,
)
from lecture_manager.acquisition.public_download import (
    DownloadCancelledByUser, Downloader, DownloadProbeError, YtDlpDownloader,
)
from lecture_manager.browser.chrome_session import BrowserController, PageAccessError, VideoState
from lecture_manager.config import AppSettings
from lecture_manager.domain.models import AcquireMethod, BatchOptions, EndDetection, Job, JobStatus, Lecture, RecordMode, RUNNABLE_STATUSES
from lecture_manager.platform_utils import IS_MAC, keep_awake
from lecture_manager.media.probe import MediaInfo, MediaValidationError, is_silent, probe_media, sha256_file
from lecture_manager.storage.db import Database
from lecture_manager.storage.paths import (
    file_in_use, free_space_mb, hide_folder, lecture_file, metadata_path, move_into_place, project_dir, write_json,
)

log = logging.getLogger(__name__)

# 녹화 중 OBS 화면·소리 캡처가 멈췄는지 확인하는 간격(초). 멈추면 검은 화면·무음이 녹화되므로 강의를 다시 녹화한다.
CAPTURE_CHECK_SECONDS = 10.0
# 창 녹화는 창을 최소화하는 순간 화면이 멈추므로 자주 확인한다 (한 번에 몇 ms).
WINDOW_CHECK_SECONDS = 1.0


class _Skip(Exception):
    """현재 항목을 '건너뜀' 처리 (재시도 없음)."""


class _Fatal(Exception):
    """현재 항목 실패 (재시도 없음)."""


class _Retryable(Exception):
    """일시적 오류 (max_attempts 까지 재시도)."""


class _NeedsUser(Exception):
    """사용자 조치가 필요 → 대기열 일시정지 후 같은 항목부터 재개."""


class _UserSkip(Exception):
    pass


class _UserCancel(Exception):
    pass


@dataclass
class BatchCallbacks:
    on_job_update: Callable[[Job], None] = lambda job: None
    on_log: Callable[[str], None] = lambda msg: None
    on_attention: Callable[[str], None] = lambda msg: None   # 사용자 조치 필요 (로그인 등)
    on_state: Callable[[str], None] = lambda state: None     # running / paused / stopped
    on_obs_missing: Callable[[str], None] = lambda msg: None  # OBS 미설치 → 설치 안내 (한 번만)


@dataclass
class RecordingResult:
    end_reason: str
    started_at: str
    ended_at: str
    raw_path: Path


def _connect_only(recorder_factory, log_fn, cancelled):
    recorder = recorder_factory()
    log_fn(recorder.connect())
    return recorder


class BatchRecordingRunner:
    def __init__(self, db: Database, settings: AppSettings, batch_id: int,
                 recorder_factory: Callable[[], Recorder],
                 browser_factory: Callable[[], BrowserController],
                 callbacks: BatchCallbacks | None = None,
                 probe: Callable[[Path], MediaInfo] = probe_media,
                 downloader_factory: Callable[[], Downloader] | None = None,
                 obs_connector: Callable[..., Recorder] | None = None):
        """obs_connector(recorder_factory, log_fn, cancelled) → 연결된 녹화기.
        생략하면 연결만 시도한다 (AppContext.connect_obs 는 꺼져 있는 OBS 를 직접 실행한다)."""
        self.db, self.settings, self.batch_id = db, settings, batch_id
        self.recorder_factory, self.browser_factory = recorder_factory, browser_factory
        self.cb = callbacks or BatchCallbacks()
        self.probe = probe
        self.options: BatchOptions = db.batch_options(batch_id)
        self.downloader: Downloader = (downloader_factory or (lambda: YtDlpDownloader(self.options.max_height)))()
        self.recorder: Recorder | None = None
        self.obs_connector = obs_connector or _connect_only
        self._obs_missing: str | None = None
        self.browser: BrowserController | None = None
        self.current_job_id: int | None = None
        self._pause_requested = threading.Event()
        self._skip = threading.Event()
        self._requeue_job_id: int | None = None
        self._last_progress = None
        self._cancel = threading.Event()
        self._wake = threading.Event()
        self._recording = False
        self._recording_events: dict[int, list[dict]] = {}
        self._next_status_check = 0.0
        self._next_capture_check = 0.0

    # ---- controls (다른 스레드에서 호출) ----------------------------
    def request_pause(self) -> None:
        self._pause_requested.set()
        self._log("일시정지 요청: 현재 항목이 끝나면 멈춥니다")

    def resume(self) -> None:
        self._pause_requested.clear()
        self._wake.set()

    def skip_current(self, *, requeue=False) -> None:
        self._requeue_job_id = self.current_job_id if requeue else None
        self._skip.set()
        self._wake.set()

    def cancel(self) -> None:
        self._cancel.set()
        self._wake.set()

    @property
    def paused(self) -> bool:
        return self._pause_requested.is_set()

    # ---- helpers ----------------------------------------------------
    def _log(self, msg: str) -> None:
        log.info(msg)
        self.cb.on_log(msg)

    def _update(self, job_id: int, **kw) -> None:
        self.db.update_job(job_id, **kw)
        self.cb.on_job_update(self.db.get_job(job_id))

    def _sleep(self, seconds: float) -> None:
        """건너뛰기/중지에 즉시 반응하는 대기."""
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            self._check_interrupt()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            self._wake.wait(min(remaining, 0.5))
            self._wake.clear()

    def _check_interrupt(self) -> None:
        if self._cancel.is_set():
            raise _UserCancel()
        if self._skip.is_set():
            self._skip.clear()
            raise _UserSkip()

    def _wait_while_paused(self) -> None:
        if not self._pause_requested.is_set():
            return
        self.cb.on_state("paused")
        self._log("대기열 일시정지됨 – '재개'를 누르면 계속합니다")
        while self._pause_requested.is_set() and not self._cancel.is_set():
            if self._next_job() is None:
                return
            self._wake.wait(0.5)
            self._wake.clear()
        self._skip.clear()  # 일시정지 중 눌린 건너뛰기는 무시
        if not self._cancel.is_set():
            self.cb.on_state("running")
            self._log("대기열 재개")

    def _next_job(self) -> Job | None:
        for job in self.db.batch_jobs(self.batch_id):  # 매번 다시 조회 → 실행 중 추가/순서 변경 반영
            if job.status in RUNNABLE_STATUSES:
                return job
        return None

    # ---- main loop --------------------------------------------------
    def run(self) -> dict:
        with keep_awake():
            return self._run()

    def _run(self) -> dict:
        self._recording_events.clear()
        self.cb.on_state("running")
        summary = {s.value: 0 for s in JobStatus}
        try:
            while not self._cancel.is_set():
                self._wait_while_paused()
                if self._cancel.is_set():
                    break
                job = self._next_job()
                if job is None:
                    break
                self._run_job_with_retry(job)
                self.current_job_id = None
                self._skip.clear()
                self._requeue_job_id = None
                if self._cancel.is_set():
                    break
                if self._next_job() is None:
                    break
                if not self._pause_requested.is_set():
                    try:
                        self._sleep(self.options.gap_seconds)
                    except _UserSkip:
                        pass
                    except _UserCancel:
                        break
        except Exception as e:
            log.exception("연속 수집 실행 오류")
            self._log(f"연속 수집 실행 오류: {type(e).__name__}: {e}")
            self.cb.on_attention(f"연속 수집을 계속할 수 없습니다: {e}")
        finally:
            self._safe_stop_recording()
            for close in (self.browser.close if self.browser else None,
                          self.recorder.disconnect if self.recorder else None):
                if close:
                    try:
                        close()
                    except Exception as e:
                        self._log(f"연결 정리 오류: {type(e).__name__}")
            self.current_job_id = None
            self.cb.on_state("stopped")
        for job in self.db.batch_jobs(self.batch_id):
            summary[job.status.value] += 1
        self._log("연속 수집 종료: " + ", ".join(f"{k} {v}" for k, v in summary.items() if v))
        self._write_report(summary)
        return summary

    def _finish_skip(self, job: Job):
        # UI 신호가 처리되기 전에 다음 작업을 찾더라도 재대기 요청을 잃지 않는다.
        if self._requeue_job_id == job.id:
            self.db.reset_job(job.id)
            self.cb.on_job_update(self.db.get_job(job.id))
        else:
            self._update(job.id, status=JobStatus.SKIPPED, message="사용자가 건너뜀")

    def _run_job_with_retry(self, job: Job) -> None:
        self.current_job_id = job.id
        attempts = job.attempts
        if job.status == JobStatus.INTERRUPTED:
            self._log(f"[{job.position + 1}] 중단되었던 항목을 다시 녹화합니다")
        while True:
            attempts += 1
            self._last_progress = None
            self._update(job.id, status=JobStatus.RUNNING, attempts=attempts, progress=0.0, error=None,
                         message=f"시도 {attempts}/{self.options.max_attempts}")
            try:
                asset_path = self._process(self.db.get_job(job.id))
                self._update(job.id, status=JobStatus.COMPLETED, progress=1.0, message=f"완료: {asset_path.name}")
                return
            except _NeedsUser as e:
                self._update(job.id, status=JobStatus.PENDING, attempts=attempts - 1, message=str(e))
                self._pause_requested.set()
                self.cb.on_attention(str(e))
                self._log(f"사용자 조치 필요: {e}")
                return
            except _UserSkip:
                self._finish_skip(job)
                return
            except _UserCancel:
                self._update(job.id, status=JobStatus.CANCELLED, message="사용자가 중지함")
                return
            except _Skip as e:
                self._update(job.id, status=JobStatus.SKIPPED, error=str(e), message=str(e))
                return
            except _Fatal as e:
                self._update(job.id, status=JobStatus.FAILED, error=str(e), message=str(e))
                return
            except ObsStateUnknown as e:
                self.cancel()
                self._update(job.id, status=JobStatus.FAILED, error=str(e), message=str(e))
                self.cb.on_attention(f"{e}\n다음 강의를 열지 않고 대기열을 중지했습니다.")
                return
            except ObsUnavailableError as e:  # OBS 미설치/미실행: 재시도 없이 다음 항목(다운로드 등) 계속
                self._update(job.id, status=JobStatus.FAILED, error=str(e), message=f"녹화 불가: {e}")
                return
            except Exception as e:
                self._safe_stop_recording()
                if not isinstance(e, (_Retryable, MediaValidationError)):
                    log.exception("예상치 못한 오류")
                msg = str(e) if isinstance(e, _Retryable) else f"{type(e).__name__}: {e}"
                if attempts >= self.options.max_attempts:
                    self._update(job.id, status=JobStatus.FAILED, error=msg, message=f"실패: {msg}")
                    return
                self._log(f"[{job.position + 1}] 재시도 예정: {msg}")
                self._update(job.id, message=f"3초 뒤 재시도 · {msg}")
                try:
                    self._sleep(3)
                except _UserSkip:
                    self._finish_skip(job)
                    return
                except _UserCancel:
                    self._update(job.id, status=JobStatus.CANCELLED, message="사용자가 중지함")
                    return
            finally:
                self._safe_stop_recording()

    # ---- one item ---------------------------------------------------
    def _process(self, job: Job) -> Path:
        lecture = self.db.get_lecture(job.lecture_id)
        try:
            method = AcquireMethod(job.adapter)
        except ValueError:  # v0.1 의 'obs_batch'
            method = AcquireMethod.RECORD
        if method != AcquireMethod.RECORD:
            result = self._try_download(job, lecture, method)
            if result is not None:
                return result
        return self._process_record(job, self.db.get_lecture(lecture.id))

    # ---- download ---------------------------------------------------
    def _try_download(self, job: Job, lecture: Lecture, method: AcquireMethod) -> Path | None:
        """다운로드 성공 시 최종 경로, 녹화로 전환해야 하면 None."""
        tag = f"[{job.position + 1}] {lecture.title or lecture.url}"
        audio = method == AcquireMethod.AUDIO
        only = audio or method == AcquireMethod.DOWNLOAD
        self._update(job.id, message="공개 영상 확인 중")
        try:
            info = self.downloader.probe(lecture.url)
        except DownloadProbeError as e:
            if e.kind == DownloadProbeError.DRM:
                raise _Skip("DRM 보호 영상입니다 – 다운로드·녹화하지 않습니다") from None
            if e.kind == DownloadProbeError.UNAVAILABLE:
                raise _Fatal(f"영상을 받을 수 없습니다: {e}") from None
            if e.kind in (DownloadProbeError.AUTH_REQUIRED, DownloadProbeError.UNSUPPORTED) and not only:
                why = "인증 필요" if e.kind == DownloadProbeError.AUTH_REQUIRED else "직접 받을 수 있는 영상 없음"
                self._log(f"{tag}: 자동 다운로드 불가({why}) → 녹화로 전환")
                return None
            if e.kind == DownloadProbeError.NETWORK:
                raise _Retryable(f"영상 정보 확인 실패: {e}") from None
            raise _Fatal(f"다운로드 불가: {e}") from None
        self._check_interrupt()

        if not lecture.title and info.title:
            self.db.update_lecture_title(lecture.id, info.title.strip()[:200])
        if not lecture.expected_duration and info.duration:
            self.db.update_lecture_duration(lecture.id, int(info.duration))
        lecture = self.db.get_lecture(lecture.id)
        tag = f"[{job.position + 1}] {lecture.title}"
        self._check_disk(lecture, info.filesize_approx)

        tmp = self.settings.settings_dir / "tmp" / f"job_{job.id}"
        shutil.rmtree(tmp, ignore_errors=True)
        self._log(f"{tag}: {'오디오(MP3) ' if audio else ''}다운로드 시작 ({info.extractor})")
        self._update(job.id, message="다운로드 중")
        try:
            path = self.downloader.download(
                lecture.url, tmp, on_progress=lambda v: self._progress(job, v),
                should_stop=lambda: self._skip.is_set() or self._cancel.is_set(),
                **({"audio_only": True} if audio else {}))
        except DownloadCancelledByUser:
            shutil.rmtree(tmp, ignore_errors=True)
            self._check_interrupt()
            raise _UserCancel() from None
        except DownloadProbeError as e:
            shutil.rmtree(tmp, ignore_errors=True)
            if e.kind == DownloadProbeError.AUTH_REQUIRED and not only:
                self._log(f"{tag}: 다운로드 중 인증 필요 → 녹화로 전환")
                return None
            if e.kind == DownloadProbeError.DRM:
                raise _Skip("DRM 보호 영상입니다") from None
            if e.kind == DownloadProbeError.TOOL_MISSING:
                raise _Fatal(str(e)) from None
            raise _Retryable(f"다운로드 실패: {e}") from None
        self._log(f"{tag}: 다운로드 완료")
        self._update(job.id, message="파일 검증 중")
        try:
            return self._finalize(job, lecture, path, "public_download",
                                  {"download": info.summary()})
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    # ---- record -----------------------------------------------------
    def _ensure_recording_tools(self) -> None:
        if self.recorder is None:
            if self._obs_missing:  # 이미 미설치로 확인됨 → 같은 안내를 반복하지 않고 바로 실패
                raise ObsNotInstalledError(self._obs_missing)
            try:  # 실패 시 ObsUnavailableError
                self.recorder = self.obs_connector(self.recorder_factory, self._log, self._cancel.is_set)
                self.recorder.restore_sound()
            except ObsNotInstalledError as e:
                self._obs_missing = str(e)
                self.cb.on_obs_missing(str(e))
                raise
        if self.browser is None:
            browser = self.browser_factory()
            try:
                browser.start()
            except RuntimeError as e:  # 예: 로그인용 Chrome 창이 같은 프로필을 쓰고 있음 → 사용자 조치 후 재개
                raise _NeedsUser(str(e)) from None
            self.browser = browser

    def _process_record(self, job: Job, lecture: Lecture) -> Path:
        tag = f"[{job.position + 1}] {lecture.title or lecture.url}"
        opts = self.options

        if opts.end_detection == EndDetection.DURATION and not lecture.expected_duration:
            raise _Fatal("선택 항목에서 예상 길이를 설정한 뒤 다시 시작하세요.")
        self._check_disk(lecture)
        self._update(job.id, message=f"OBS와 {self._browser_name} 준비 중")
        self._ensure_recording_tools()

        self._log(f"{tag}: 페이지 여는 중")
        try:
            page_title = self.browser.open(lecture.url)
        except PageAccessError as e:
            if e.kind == PageAccessError.LOGIN_REQUIRED:
                raise _NeedsUser(str(e)) from None
            if e.kind in (PageAccessError.ACCESS_DENIED, PageAccessError.NOT_FOUND):
                raise _Fatal(f"{e} – 우회하지 않습니다") from None
            raise _Retryable(str(e)) from None
        if not lecture.title and page_title:
            self.db.update_lecture_title(lecture.id, page_title.strip()[:200])
            lecture = self.db.get_lecture(lecture.id)
            tag = f"[{job.position + 1}] {lecture.title}"
        self._check_interrupt()

        mode = opts.end_detection
        self._update(job.id, message="재생할 영상 확인 중")
        video = self.browser.find_video(opts.video_wait_seconds)
        self._check_interrupt()
        if video and video.drm:
            raise _Skip("DRM 보호 영상입니다 – 녹화하지 않습니다")
        if video is None and mode != EndDetection.DURATION:
            if mode == EndDetection.AUTO and lecture.expected_duration:
                self._log(f"{tag}: 영상 요소를 찾지 못해 예상 길이({lecture.expected_duration}s) 기준으로 녹화합니다")
                mode = EndDetection.DURATION
            else:
                raise _Retryable("페이지에서 재생 가능한 영상을 찾지 못했습니다")

        rec = self._record(job, lecture, video, mode, tag)
        self._update(job.id, message="OBS 파일 저장 완료 대기 중")
        self._wait_file_settled(rec.raw_path)
        self._update(job.id, message="파일 검증 중")
        return self._finalize(job, lecture, rec.raw_path, "obs_recording", {"recording": {
            "started_at": rec.started_at, "ended_at": rec.ended_at, "end_reason": rec.end_reason}})

    def _project_folder(self, lecture: Lecture) -> Path:
        project = self.db.get_project(lecture.project_id)
        return project_dir(self.settings.projects_dir, lecture.course or project.name, project.media_folder)

    def _destination(self, job: Job, lecture: Lecture, suffix: str) -> Path:
        """녹화본은 프로젝트 폴더 바로 아래 파일로: 001_제목.mp4, 002_제목.mp4 … (목록 순서)"""
        try:
            return lecture_file(self._project_folder(lecture), job.position + 1,
                                lecture.title or f"lecture_{lecture.id}", suffix)
        except ValueError as e:
            raise _Fatal(str(e)) from e

    def _check_disk(self, lecture: Lecture, known_bytes: int | None = None) -> None:
        if known_bytes:
            need_media = known_bytes / (1024 * 1024)
        else:
            need_media = (lecture.expected_duration or 3600) / 60 * self.settings.estimated_mb_per_minute
        need = need_media + self.settings.min_free_space_mb
        free = free_space_mb(self._project_folder(lecture))
        if free < need:
            raise _NeedsUser(f"저장 공간 부족: 여유 {free:,.0f} MB, 필요 약 {need:,.0f} MB. 공간 확보 후 '재개'를 누르세요.")

    def _record(self, job: Job, lecture: Lecture, video: VideoState | None, mode: EndDetection,
                tag: str) -> RecordingResult:
        opts = self.options
        prepare = getattr(self.browser, "prepare_video", None)
        try:
            if self._window_mode:
                self._prepare_window(tag)
            elif prepare:
                prepare(opts.fullscreen)
            self._check_interrupt()
            self._update(job.id, message="OBS 녹화 시작 확인 중")
            if not self._window_mode:
                self._ensure_capture(tag)
            self.recorder.start_recording()
        except Exception:
            self._stop_playback()
            if self._window_mode:
                self.recorder.release_window()
            raise
        self._recording = True
        started = datetime.now()
        attempt = {"attempt": job.attempts, "started_at": started.isoformat(timespec="milliseconds"),
                   "stop_confirmed": False}
        self._recording_events.setdefault(job.id, []).append(attempt)
        self._next_status_check = 0.0
        self._next_capture_check = time.monotonic() + (0 if self._window_mode else CAPTURE_CHECK_SECONDS)
        try:
            end_reason = self._play_and_wait(job, lecture, video, mode, tag)
            self._update(job.id, message="OBS 녹화 종료 확인 중")
            raw = self._stop_once()
            attempt.update(stop_confirmed=True, end_reason=end_reason,
                           ended_at=datetime.now().isoformat(timespec="milliseconds"))
        finally:
            if self._recording:
                partial = self._abort_recording()
                attempt.update(stop_confirmed=True, end_reason="interrupted", partial_path=str(partial),
                               ended_at=datetime.now().isoformat(timespec="milliseconds"))
            elif hasattr(self.browser, "hold_frame"):
                self._stop_playback()
        self._log(f"{tag}: 녹화 종료 ({end_reason})")
        return RecordingResult(end_reason, attempt["started_at"], attempt["ended_at"], raw)

    @property
    def _window_mode(self) -> bool:
        return self.options.record_mode in (RecordMode.WINDOW, RecordMode.BROWSER)

    @property
    def _browser_name(self) -> str:
        return "전용 브라우저" if self.options.record_mode == RecordMode.BROWSER else "Chrome"

    def _prepare_window(self, tag: str) -> None:
        """강의 창만 녹화할 준비. 창을 잡지 못하면 다른 화면으로 대신하지 않고 대기열을 멈춘다."""
        title = f"LectureAI-{secrets.token_hex(4)}"  # 사용자의 다른 Chrome 창과 헷갈리지 않는 고유한 제목
        view = self.browser.prepare_window(title, *self.recorder.canvas_size())
        try:
            self.recorder.select_window(title, view)
        except ObsCaptureLost as e:
            raise _NeedsUser(str(e)) from None
        finally:
            self.browser.release_title()
        if not self.recorder.window_audio_isolated:
            self._log(f"{tag}: 이 컴퓨터에서는 소리를 분리할 수 없어 다른 앱의 소리도 함께 녹음됩니다")

    def _ensure_capture(self, tag: str) -> None:
        """녹화 직전에 OBS 화면·소리 캡처가 살아 있는지 확인한다. 살리지 못하면 대기열을 멈추고 사용자에게 알린다
        (그대로 진행하면 남은 강의가 모두 검은 화면·무음으로 녹화된다)."""
        ensure = getattr(self.recorder, "ensure_capture", None)
        if ensure is None:
            return
        try:
            notes = ensure()
        except ObsCaptureLost as e:
            raise _NeedsUser(str(e)) from None
        except ObsUnavailableError:
            raise
        except Exception as e:  # 확인 자체가 안 되면 녹화는 그대로 진행
            log.warning("OBS 캡처 상태 확인 실패: %s", type(e).__name__)
            return
        for note in notes:
            self._log(f"{tag}: {note}")

    def _check_capture(self, force=False) -> None:
        now = time.monotonic()
        watch = getattr(self.recorder, "capture_problems", None)
        if watch is None or (now < self._next_capture_check and not (force and self._window_mode)):
            return
        self._next_capture_check = now + (WINDOW_CHECK_SECONDS if self._window_mode else CAPTURE_CHECK_SECONDS)
        try:
            dead = watch()
            if IS_MAC and self._window_mode and not dead and self.browser.window_minimized():
                dead = [WINDOW_SOURCE]  # macOS 의 OBS 는 최소화된 창을 알려 주지 않는다
        except Exception as e:
            log.warning("OBS 캡처 상태 확인 실패: %s", type(e).__name__)
            return
        if WINDOW_SOURCE in dead:
            hidden = "최소화·숨김 상태가 되거나" if IS_MAC else "최소화되거나"
            raise _NeedsUser(f"녹화 중 {self._browser_name} 창이 {hidden} 닫혀 녹화를 멈췄습니다. 창을 최소화하지 말고 "
                             "'재개'를 누르면 이 강의를 처음부터 다시 녹화합니다. (다른 창으로 가리는 것은 괜찮습니다)")
        if dead:
            raise _Retryable(f"녹화 중 OBS '{', '.join(dead)}' 캡처가 끊겼습니다 (원격 연결 변경 등). 처음부터 다시 녹화합니다")

    def _verify_active(self, force=False):
        now = time.monotonic()
        if not force and now < self._next_status_check:
            return
        self._next_status_check = now + 1
        check = getattr(self.recorder, "check_recording", self.recorder.is_recording)
        try:
            active = check()
        except ObsUnavailableError:
            raise
        except Exception as e:
            raise ObsUnavailableError("OBS 상태 조회 실패. 연결을 확인하세요.") from e
        if not active:
            self._recording = False
            if not hasattr(self.browser, "hold_frame"):
                self._stop_playback()
            raise ObsUnavailableError("OBS 녹화가 강의 도중 종료됐습니다. 출력 폴더와 저장 공간을 확인하세요.")
        self._check_capture(force)

    def _stop_once(self) -> Path:
        # 종료 응답이 유실돼도 같은 요청을 다시 보내 다른 녹화를 끄지 않는다.
        self._recording = False
        try:
            path = self.recorder.stop_recording()
            if self.recorder.is_recording():
                raise ObsStateUnknown("OBS가 여전히 녹화 중입니다. 직접 상태를 확인하세요.")
            return Path(path)
        except ObsUnavailableError:
            raise
        except Exception as e:
            raise ObsStateUnknown("OBS 종료 응답을 확인할 수 없습니다. OBS 상태를 확인하세요.") from e

    def _play_and_wait(self, job, lecture, video, mode, tag):
        opts = self.options
        fullscreen = opts.fullscreen and not self._window_mode
        self._verify_active(force=True)
        self._update(job.id, message="녹화 중")
        self._log(f"{tag}: 녹화 시작")
        self._sleep(opts.pre_roll_seconds)
        self._verify_active(force=True)

        if mode == EndDetection.DURATION:
            try:
                self.browser.play(fullscreen)
            except Exception:
                self._log(f"{tag}: 자동 재생 실패 – 브라우저에서 직접 재생해 주세요")
                self._update(job.id, message=f"녹화 중 · {self._browser_name}에서 직접 재생하세요")
            end_reason = self._wait_duration(job, float(lecture.expected_duration))
        else:
            self.browser.play(fullscreen)
            end_reason = self._wait_video_end(job, lecture, video)

        hold = getattr(self.browser, "hold_frame", self.browser.stop_video)
        hold()
        self._sleep(opts.post_roll_seconds)
        self._verify_active(force=True)
        return end_reason

    def _wait_duration(self, job: Job, total: float) -> str:
        start = time.monotonic()
        while True:
            self._verify_active()
            st = self.browser.video_state()
            if st and st.drm:
                raise _Skip("재생 중 DRM 보호가 감지되어 녹화를 중단했습니다.")
            elapsed = time.monotonic() - start
            if elapsed >= total:
                return "expected_duration"
            self._progress(job, elapsed / total)
            self._sleep(min(self.options.poll_interval_seconds, total - elapsed))

    def _wait_video_end(self, job: Job, lecture: Lecture, video: VideoState) -> str:
        opts = self.options
        start = time.monotonic()
        last_pos, last_move = -1.0, time.monotonic()
        last_play_attempt = 0.0
        while True:
            self._sleep(min(opts.poll_interval_seconds, 0.25))
            self._verify_active()
            st = self.browser.video_state()
            now = time.monotonic()
            duration = (st.duration if st and st.duration else None) or video.duration or lecture.expected_duration
            limit = (duration or 4 * 3600) + opts.end_margin_seconds
            if now - start > limit:
                raise _Fatal("제한 시간까지 재생 종료를 확인하지 못했습니다. 예상 길이와 재생 상태를 확인하세요.")
            if st is None:
                if now - last_move > opts.stall_timeout_seconds:
                    raise _Retryable("영상 요소가 사라졌습니다 (페이지 이동 또는 플레이어 오류)")
                continue
            if st.drm:
                raise _Skip("재생 중 DRM 보호가 감지되었습니다 – 녹화하지 않습니다")
            if st.ended:
                return "video_ended"
            if duration:
                self._progress(job, st.current_time / duration)
            if st.current_time > last_pos + 0.1:
                last_pos, last_move = st.current_time, now
                continue
            # 일부 플레이어는 마지막 프레임에서 멈추기만 하고 ended 를 보내지 않는다.
            # 플레이어가 알려 준 실제 길이(사용자 예상 길이 말고)의 끝 1.5초 안에서 멈춰 있으면 종료로 본다.
            real = (st.duration or video.duration) if video else st.duration
            if real and st.current_time >= real - 1.5 and now - last_move >= opts.end_hold_seconds:
                return "video_ended"
            if st.paused and now - last_play_attempt > 10:  # 플레이어가 멈췄으면 한 번씩 재생 재시도
                last_play_attempt = now
                try:
                    self.browser.play(False)
                except Exception:
                    pass
            if now - last_move > opts.stall_timeout_seconds:
                raise _Retryable(f"재생이 {opts.stall_timeout_seconds:.0f}초 동안 진행되지 않았습니다")

    def _progress(self, job: Job, value: float) -> None:
        value = max(0.0, min(0.99, value))
        # 다운로드 콜백은 블록마다 오므로 화면에 보이는 백분율이 바뀔 때만 저장한다.
        percent = round(value * 100)
        if percent == self._last_progress:
            return
        self._last_progress = percent
        self.db.update_job(job.id, progress=value)
        self.cb.on_job_update(self.db.get_job(job.id))

    def _finalize(self, job: Job, lecture: Lecture, raw: Path, source_type: str, extra: dict) -> Path:
        base = self._destination(job, lecture, raw.suffix.lower() or ".mkv")
        self._check_interrupt()
        info = self.probe(raw)
        digest = sha256_file(raw)
        self._check_interrupt()
        try:
            base.parent.mkdir(parents=True, exist_ok=True)
            final = move_into_place(raw, base)
        except OSError as e:
            hint = f" OBS 원본 위치를 확인하세요. {raw}" if source_type == "obs_recording" else ""
            raise _Fatal(f"저장 폴더와 쓰기 권한을 확인하세요. {base.parent} ({e}){hint}") from e
        dupes = [a for a in self.db.find_assets_by_sha(digest)]
        asset = self.db.add_media_asset(lecture.id, str(final), source_type, info.size, info.duration,
                                        info.format, digest)
        warnings = []
        if dupes:
            warnings.append(f"동일한 체크섬의 파일이 이미 있습니다: {dupes[0].path}")
        if not info.probed:
            warnings.append("ffprobe 미설치로 길이/형식 검증을 건너뜀")
        if info.duration and lecture.expected_duration and info.duration < lecture.expected_duration * 0.8:
            warnings.append(f"영상 길이({info.duration:.0f}s)가 예상 길이({lecture.expected_duration}s)보다 짧습니다")
        if source_type == "obs_recording" and is_silent(final):
            warnings.append("녹화 파일의 앞부분에 소리가 없습니다. 강의 음소거와 OBS 소리 설정을 확인하세요")
        meta = {
            "lecture": asdict(lecture),
            "asset": asdict(asset),
            "job": {"batch_id": self.batch_id, "job_id": job.id, "source_type": source_type,
                    "options": self.options.to_dict()},
            **extra,
            "warnings": warnings,
        }
        try:
            meta_file = metadata_path(final)
            meta_file.parent.mkdir(parents=True, exist_ok=True)
            hide_folder(meta_file.parent)
            write_json(meta_file, meta)
        except OSError as e:
            raise _Fatal(f"영상은 보관함에 저장했지만 강의 정보 저장에 실패했습니다. {final} ({e})") from e
        for w in warnings:
            self._log(f"[{job.position + 1}] 경고: {w}")
        return final

    def _wait_file_settled(self, path: Path) -> None:
        """OBS 가 파일 쓰기를 끝낼 때까지(크기 변화 없음 + 파일을 닫음) 기다린다.

        OBS 는 녹화 종료 후에도 MP4 마무리(색인 기록) 동안 파일을 열어 두므로 크기만 보면 너무 일찍 옮기게 된다.
        """
        deadline = time.monotonic() + 120
        last = -1
        while time.monotonic() < deadline:
            if path.exists():
                size = path.stat().st_size
                if size == last and size > 0 and not file_in_use(path):
                    return
                last = size
            self._sleep(max(0.05, self.options.file_settle_seconds / 2))
        if not path.exists():
            raise _Fatal(f"OBS 녹화 파일을 찾을 수 없습니다. 출력 폴더를 확인하세요. {path}")
        raise _Fatal(f"OBS가 파일 저장을 마치지 못했습니다. 출력 폴더에서 확인하세요. {path}")

    def _stop_playback(self) -> None:
        if self.browser:
            try:
                self.browser.stop_video()
            except Exception as e:
                self._log(f"브라우저 재생 중단 오류: {type(e).__name__}")

    def _abort_recording(self) -> Path:
        self._stop_playback()
        path = self._stop_once()
        self._log(f"녹화를 중단했습니다. 부분 녹화 파일(등록되지 않음): {path}")
        return path

    def _safe_stop_recording(self) -> None:
        if self._recording:
            try:
                self._abort_recording()
            except Exception as e:
                self.cancel()
                self.cb.on_attention(f"OBS 녹화 중단 확인 필요: {e}")

    def _write_report(self, summary: dict) -> None:
        try:
            out = self.settings.settings_dir / "reports"
            out.mkdir(parents=True, exist_ok=True)
            rows = []
            for job in self.db.batch_jobs(self.batch_id):
                lec = self.db.get_lecture(job.lecture_id)
                rows.append({"position": job.position + 1, "url": lec.url, "title": lec.title,
                             "status": job.status.value, "attempts": job.attempts, "message": job.message,
                             "error": job.error,
                             "recordings": self._recording_events.get(job.id, []),
                             "files": [a.path for a in self.db.assets_for_lecture(lec.id)]})
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
            path = out / f"batch_{self.batch_id}_{stamp}.json"
            path.write_text(json.dumps({"batch_id": self.batch_id, "summary": summary, "items": rows},
                                       ensure_ascii=False, indent=2), encoding="utf-8")
            self._log(f"결과 보고서: {path}")
        except Exception as e:
            self._log(f"보고서 작성 실패: {e}")
