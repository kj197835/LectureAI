"""도메인 모델 (요구사항서 7장 기반 + 연속 녹화용 확장)."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"
    SKIPPED = "skipped"  # 추가: 정책 미확인·DRM·사용자 건너뛰기 등 '실행하지 않음'


TERMINAL_STATUSES = {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.SKIPPED}
RUNNABLE_STATUSES = {JobStatus.PENDING, JobStatus.INTERRUPTED, JobStatus.PAUSED}


class EndDetection(StrEnum):
    AUTO = "auto"          # <video> 종료 감지, 실패 시 예상 길이로 대체
    VIDEO = "video"        # <video> 종료 감지만 사용
    DURATION = "duration"  # 예상 길이 + 여유 시간 후 종료


class AcquireMethod(StrEnum):
    AUTO = "auto"          # 공개 영상이면 다운로드, 인증 필요/다운로드 불가면 녹화로 전환
    DOWNLOAD = "download"  # 다운로드만
    RECORD = "record"      # 녹화만
    AUDIO = "audio"        # 소리만 MP3 로 다운로드 (녹화로 전환하지 않음)


class RecordMode(StrEnum):
    """녹화 방식 (F14)."""

    SCREEN = "screen"      # 현재 방식: 모니터 전체 녹화
    WINDOW = "window"      # C안: 녹화용 Chrome 창의 영상 영역만 녹화
    BROWSER = "browser"    # B안: 전용 브라우저(Chromium) 창의 영상 영역만 녹화


@dataclass
class Project:
    id: int
    name: str
    root_path: str
    created_at: str
    media_folder: str | None = None  # 이 프로젝트만 따로 저장할 폴더 (None 이면 <저장 폴더>/<프로젝트 이름>)


@dataclass
class Lecture:
    id: int
    project_id: int
    title: str
    url: str
    course: str = ""
    instructor: str = ""
    language: str = ""
    expected_duration: int | None = None  # 초


@dataclass
class MediaAsset:
    id: int
    lecture_id: int
    path: str
    source_type: str
    size: int
    duration: float | None
    format: str | None
    sha256: str
    created_at: str


@dataclass
class Job:
    id: int
    lecture_id: int
    adapter: str
    status: JobStatus
    progress: float = 0.0
    attempts: int = 0
    error: str | None = None
    updated_at: str = ""
    batch_id: int | None = None
    position: int = 0
    message: str | None = None


@dataclass
class BatchOptions:
    """연속 녹화 옵션. 시간 단위는 초."""

    gap_seconds: float = 5.0            # 항목 사이 대기
    pre_roll_seconds: float = 2.0       # 녹화 시작 → 재생 시작 사이
    post_roll_seconds: float = 3.0      # 재생 종료 → 녹화 종료 사이
    max_attempts: int = 2               # 일시적 오류 재시도 포함 최대 시도 횟수
    method: AcquireMethod = AcquireMethod.AUTO
    end_detection: EndDetection = EndDetection.AUTO
    end_margin_seconds: float = 60.0    # 길이 기반 최대 대기 여유
    video_wait_seconds: float = 30.0    # 페이지에서 <video>를 찾는 최대 시간
    stall_timeout_seconds: float = 120.0  # 재생 위치가 멈춘 채 지속되면 실패 처리
    end_hold_seconds: float = 3.0  # 끝 1.5초 안에서 이만큼 멈춰 있으면 종료로 본다 (ended 를 안 보내는 플레이어)
    poll_interval_seconds: float = 1.0
    fullscreen: bool = True             # 재생 시 영상 전체화면 시도
    file_settle_seconds: float = 2.0    # OBS 파일 쓰기 완료 대기
    max_height: int = 1080              # 다운로드 최대 해상도
    record_mode: RecordMode = RecordMode.SCREEN  # 값이 없는 기존 목록은 현재 방식

    def to_dict(self) -> dict:
        return {k: (str(v) if isinstance(v, StrEnum) else v) for k, v in self.__dict__.items()}

    @classmethod
    def from_dict(cls, data: dict | None) -> "BatchOptions":
        opts = cls()
        for key, value in (data or {}).items():
            if hasattr(opts, key):
                if key == "end_detection":
                    value = EndDetection(value)
                elif key == "method":
                    value = AcquireMethod(value)
                elif key == "record_mode":
                    value = RecordMode(value)
                setattr(opts, key, value)
        return opts


@dataclass
class LectureInput:
    """URL 목록 한 줄에서 해석한 강의 정보."""

    url: str
    title: str = ""
    expected_duration: int | None = None
    line_no: int = 0
    extra: dict = field(default_factory=dict)
