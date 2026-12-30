import json
import threading
from pathlib import Path

import pytest

from lecture_manager.acquisition.public_download import DownloadProbeError
from lecture_manager.browser.chrome_session import PageAccessError, VideoState
from lecture_manager.config import AppSettings
from lecture_manager.domain.models import BatchOptions, EndDetection, JobStatus
from lecture_manager.media.probe import MediaInfo
from lecture_manager.queue.batch_recording import BatchCallbacks, BatchRecordingRunner
from lecture_manager.queue.url_list import parse_url_list
from lecture_manager.storage.db import Database


FAST = BatchOptions(gap_seconds=0, pre_roll_seconds=0, post_roll_seconds=0, max_attempts=2,
                    video_wait_seconds=0, stall_timeout_seconds=5, poll_interval_seconds=0.001,
                    file_settle_seconds=0.01, end_margin_seconds=5)


class FakeRecorder:
    def __init__(self, out_dir: Path):
        self.out_dir, self.n, self.active, self.starts = out_dir, 0, False, 0

    def connect(self):
        return "fake obs"

    def restore_sound(self):
        pass

    def start_recording(self):
        assert not self.active
        self.active, self.starts = True, self.starts + 1

    def stop_recording(self):
        self.active = False
        self.n += 1
        p = self.out_dir / f"rec_{self.n}.mkv"
        p.write_bytes(f"video-{self.n}".encode())
        return p

    def is_recording(self):
        return self.active

    def disconnect(self):
        pass


class FakeBrowser:
    """URL 별 동작을 지정할 수 있는 가짜 브라우저. 재생 위치는 조회할 때마다 1초씩 진행."""

    def __init__(self, behaviors=None, duration=5.0):
        self.behaviors = behaviors or {}
        self.duration = duration
        self.url = None
        self.pos = 0.0
        self.opened = []
        self.on_state = None

    def start(self): pass
    def close(self): pass

    def open(self, url):
        self.opened.append(url)
        self.url = url
        b = self.behaviors.get(url)
        if callable(b):
            b = b()
        if isinstance(b, PageAccessError):
            raise b
        self.pos = 0.0
        return f"Title of {url.rsplit('/', 1)[-1]}"

    def find_video(self, timeout):
        b = self.behaviors.get(self.url)
        if b == "no_video":
            return None
        if b == "drm":
            return VideoState(self.duration, 0, True, False, 4, drm=True)
        return VideoState(self.duration, 0, True, False, 4)

    def play(self, fullscreen):
        pass

    def video_state(self):
        if self.on_state:
            self.on_state(self)
        self.pos = min(self.duration, self.pos + 1)
        return VideoState(self.duration, self.pos, False, self.pos >= self.duration, 4)

    def stop_video(self):
        pass


@pytest.fixture
def env(tmp_path):
    settings = AppSettings(root_path=tmp_path / "root", min_free_space_mb=0, estimated_mb_per_minute=0)
    db = Database(":memory:")
    project = db.ensure_project("DJ Course", str(settings.root_path))
    obs_out = tmp_path / "obs"
    obs_out.mkdir()
    return settings, db, project, obs_out


def make_batch(db, project, urls, options=FAST):
    batch_id = db.create_batch(project.id, "batch", options)
    db.add_batch_items(batch_id, parse_url_list("\n".join(urls)).items)
    return batch_id


class FakeDownloader:
    """URL 별로 probe 결과를 지정. 기본값은 '직접 받을 영상 없음'(→ 녹화로 전환)."""

    def __init__(self, behaviors=None):
        self.behaviors = behaviors or {}
        self.downloaded = []

    def probe(self, url):
        b = self.behaviors.get(url, DownloadProbeError(DownloadProbeError.UNSUPPORTED, "Unsupported URL"))
        if isinstance(b, Exception):
            raise b
        return b

    def download(self, url, out_dir, on_progress, should_stop, audio_only=False):
        out_dir.mkdir(parents=True, exist_ok=True)
        on_progress(0.5)
        p = out_dir / ("download.mp3" if audio_only else "download.mp4")
        p.write_bytes(f"dl-{url}".encode())
        self.downloaded.append(url)
        return p


def run(env, urls, browser, options=FAST, callbacks=None, downloader=None, recorder=None):
    settings, db, project, obs_out = env
    batch_id = make_batch(db, project, urls, options)
    recorder = recorder or FakeRecorder(obs_out)
    downloader = downloader or FakeDownloader()
    runner = BatchRecordingRunner(db, settings, batch_id, lambda: recorder, lambda: browser,
                                  callbacks, probe=lambda p: MediaInfo(p.stat().st_size, 5.0, "matroska", True),
                                  downloader_factory=lambda: downloader)
    return runner, batch_id, recorder


def statuses(db, batch_id):
    return [j.status for j in db.batch_jobs(batch_id)]


def test_records_all_urls_in_order(env):
    settings, db, *_ = env
    urls = [f"https://example.com/lec/{i}" for i in range(1, 4)]
    browser = FakeBrowser()
    runner, batch_id, recorder = run(env, urls, browser)
    summary = runner.run()
    assert summary["completed"] == 3
    assert browser.opened == urls
    assert recorder.starts == 3 and not recorder.active
    folders = set()
    for n, job in enumerate(db.batch_jobs(batch_id), 1):
        lec = db.get_lecture(job.lecture_id)
        assert lec.title.startswith("Title of")  # 제목 미입력 시 페이지 제목 사용
        [asset] = db.assets_for_lecture(lec.id)
        path = Path(asset.path)
        # 강의마다 폴더를 만들지 않고 프로젝트 폴더 바로 아래 '번호_제목' 파일로 저장
        assert path.exists() and path.name.startswith(f"{n:03d}_Title of")
        folders.add(path.parent)
        assert [p.name for p in path.parent.iterdir() if p.is_dir()] == [".lectureai"]
        meta = json.loads((path.parent / ".lectureai" / f"{path.stem}.json").read_text(encoding="utf-8"))
        assert meta["asset"]["sha256"] == asset.sha256
        assert meta["recording"]["end_reason"] == "video_ended"
    assert len(folders) == 1
    assert list((settings.settings_dir / "reports").glob("batch_*.json"))


def test_any_site_is_recorded_without_confirmation(env):
    browser = FakeBrowser()
    runner, batch_id, recorder = run(env, ["https://unknown-site.example.org/a"], browser)
    runner.run()
    assert statuses(env[1], batch_id) == [JobStatus.COMPLETED]
    assert recorder.starts == 1


def test_access_denied_fails_and_continues(env):
    browser = FakeBrowser({"https://example.com/a": PageAccessError(PageAccessError.ACCESS_DENIED, "403")})
    runner, batch_id, _ = run(env, ["https://example.com/a", "https://example.com/b"], browser)
    runner.run()
    assert statuses(env[1], batch_id) == [JobStatus.FAILED, JobStatus.COMPLETED]


def test_drm_video_is_skipped(env):
    browser = FakeBrowser({"https://example.com/a": "drm"})
    runner, batch_id, recorder = run(env, ["https://example.com/a"], browser)
    runner.run()
    assert statuses(env[1], batch_id) == [JobStatus.SKIPPED]
    assert recorder.starts == 0


def test_login_required_pauses_then_resumes(env):
    state = {"logged_in": False}

    def page():
        return None if state["logged_in"] else PageAccessError(PageAccessError.LOGIN_REQUIRED, "로그인 필요")

    browser = FakeBrowser({"https://example.com/a": page})
    attention = threading.Event()
    runner, batch_id, _ = run(env, ["https://example.com/a", "https://example.com/b"], browser,
                              callbacks=BatchCallbacks(on_attention=lambda m: attention.set()))
    t = threading.Thread(target=runner.run)
    t.start()
    assert attention.wait(5)
    assert runner.paused
    assert statuses(env[1], batch_id)[0] == JobStatus.PENDING
    state["logged_in"] = True  # 사용자가 직접 로그인
    runner.resume()
    t.join(5)
    assert not t.is_alive()
    jobs = env[1].batch_jobs(batch_id)
    assert [j.status for j in jobs] == [JobStatus.COMPLETED, JobStatus.COMPLETED]
    assert jobs[0].attempts == 1  # 로그인 대기는 시도 횟수에 포함하지 않음


def test_missing_video_retries_then_fails(env):
    browser = FakeBrowser({"https://example.com/a": "no_video"})
    opts = BatchOptions(**{**FAST.__dict__, "end_detection": EndDetection.VIDEO})
    runner, batch_id, _ = run(env, ["https://example.com/a"], browser, options=opts)
    runner._sleep = lambda s: None  # 재시도 대기 생략
    runner.run()
    [job] = env[1].batch_jobs(batch_id)
    assert job.status == JobStatus.FAILED and job.attempts == 2


def test_auto_mode_falls_back_to_expected_duration(env):
    browser = FakeBrowser({"https://example.com/a": "no_video"})
    runner, batch_id, _ = run(env, ["https://example.com/a | 1강 | 0:01"], browser)
    runner.run()
    [job] = env[1].batch_jobs(batch_id)
    assert job.status == JobStatus.COMPLETED


def test_skip_current_moves_to_next(env):
    browser = FakeBrowser(duration=10_000)
    runner, batch_id, recorder = run(env, ["https://example.com/a", "https://example.com/b"], browser)

    def on_state(b):
        if b.url.endswith("/a") and b.pos == 3:
            runner.skip_current()
        if b.url.endswith("/b"):
            b.duration = 5

    browser.on_state = on_state
    runner.run()
    assert statuses(env[1], batch_id) == [JobStatus.SKIPPED, JobStatus.COMPLETED]
    assert not recorder.active


def test_cancel_keeps_remaining_items_pending(env):
    browser = FakeBrowser(duration=10_000)
    runner, batch_id, recorder = run(env, ["https://example.com/a", "https://example.com/b"], browser)
    browser.on_state = lambda b: b.pos == 2 and runner.cancel()
    runner.run()
    assert statuses(env[1], batch_id) == [JobStatus.CANCELLED, JobStatus.PENDING]
    assert not recorder.active


def test_interrupted_job_is_recovered(env):
    settings, db, project, _ = env
    batch_id = make_batch(db, project, ["https://example.com/a"])
    [job] = db.batch_jobs(batch_id)
    db.update_job(job.id, status=JobStatus.RUNNING)  # 앱이 녹화 중 종료된 상황
    assert db.mark_interrupted_jobs() == 1
    assert db.get_job(job.id).status == JobStatus.INTERRUPTED
    runner = BatchRecordingRunner(db, settings, batch_id, lambda: FakeRecorder(env[3]), lambda: FakeBrowser(),
                                  probe=lambda p: MediaInfo(1, 5.0, "mkv", True),
                                  downloader_factory=FakeDownloader)
    runner.run()
    assert db.get_job(job.id).status == JobStatus.COMPLETED


# ---- OBS 화면·소리 캡처가 멈춘 경우 (원격 화면 공유를 끊은 Mac 등) -----------------------
class CaptureRecorder(FakeRecorder):
    """ensure_capture / capture_problems 를 흉내 내는 녹화기."""

    def __init__(self, out_dir, ensure=None, problems=None):
        super().__init__(out_dir)
        self.ensure, self.problems = ensure or [], list(problems or [])
        self.ensure_calls = 0

    def ensure_capture(self):
        self.ensure_calls += 1
        result = self.ensure.pop(0) if self.ensure else []
        if isinstance(result, Exception):
            raise result
        return result

    def capture_problems(self):
        return self.problems.pop(0) if self.problems else []


def test_dead_capture_pauses_queue_before_recording_black_video(env):
    from lecture_manager.acquisition.obs_capture import ObsCaptureLost

    settings, db, project, obs_out = env
    recorder = CaptureRecorder(obs_out, ensure=[ObsCaptureLost("OBS의 'LectureAI 화면' 캡처가 멈춰 있어 녹화하지 않았습니다")])
    messages = []
    attention = threading.Event()
    runner, batch_id, _ = run(env, ["https://example.com/a", "https://example.com/b"], FakeBrowser(),
                              callbacks=BatchCallbacks(on_attention=lambda m: (messages.append(m), attention.set())),
                              recorder=recorder)
    t = threading.Thread(target=runner.run)
    t.start()
    assert attention.wait(5)
    assert runner.paused and recorder.starts == 0  # 검은 화면을 녹화하지 않음
    assert "캡처가 멈춰" in messages[0]
    assert statuses(db, batch_id) == [JobStatus.PENDING, JobStatus.PENDING]
    runner.resume()  # 사용자가 OBS 를 다시 켠 뒤 재개
    t.join(5)
    assert not t.is_alive()
    assert statuses(db, batch_id) == [JobStatus.COMPLETED, JobStatus.COMPLETED]


def test_recovered_capture_is_logged_and_recording_goes_on(env):
    settings, db, project, obs_out = env
    recorder = CaptureRecorder(obs_out, ensure=[["OBS 'LectureAI 화면' 캡처가 멈춰 있어 다시 연결했습니다"]])
    logs = []
    runner, batch_id, _ = run(env, ["https://example.com/a"], FakeBrowser(), recorder=recorder,
                              callbacks=BatchCallbacks(on_log=logs.append))
    runner.run()
    assert statuses(db, batch_id) == [JobStatus.COMPLETED]
    assert any("다시 연결했습니다" in m for m in logs)


def test_capture_lost_mid_recording_rerecords_lecture(env, monkeypatch):
    from lecture_manager.queue import batch_recording as B

    monkeypatch.setattr(B, "CAPTURE_CHECK_SECONDS", 0.0)
    settings, db, project, obs_out = env
    recorder = CaptureRecorder(obs_out, problems=[[], ["LectureAI 화면"]])  # 첫 녹화 도중 화면이 끊김
    logs = []
    runner, batch_id, _ = run(env, ["https://example.com/a"], FakeBrowser(), recorder=recorder,
                              callbacks=BatchCallbacks(on_log=logs.append))
    runner._sleep = lambda s: None
    runner.run()
    [job] = db.batch_jobs(batch_id)
    assert job.status == JobStatus.COMPLETED and job.attempts == 2
    assert recorder.starts == 2 and recorder.ensure_calls == 2 and not recorder.active
    assert any("캡처가 끊겼습니다" in m for m in logs)
