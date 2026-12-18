"""강의 경계에서 재생, OBS 세션, 결과 파일이 일대일로 연결되는지 검증."""
import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from lecture_manager.acquisition.obs_capture import ObsStateUnknown, ObsUnavailableError, ObsWebsocketRecorder
from lecture_manager.browser.chrome_session import VideoState
from lecture_manager.domain.models import JobStatus
from test_batch_recording import FAST, FakeBrowser, FakeRecorder, env, run, statuses

URLS = [f"https://example.com/{n}" for n in (1, 2, 3)]


def test_one_session_and_file_per_lecture(env):
    events = []
    class Recorder(FakeRecorder):
        def start_recording(self):
            events.append("start")
            super().start_recording()

        def stop_recording(self):
            events.append("stop")
            return super().stop_recording()

    class Browser(FakeBrowser):
        def open(self, url):
            assert not rec.active
            events.append(url)
            return super().open(url)

        def prepare_video(self, fullscreen):
            events.append("prepare")

        def play(self, fullscreen):
            assert rec.active
            events.append("play")

        def stop_video(self):
            events.append("pause")

    rec = Recorder(env[3])
    runner, bid, _ = run(env, URLS, Browser(), recorder=rec)
    runner.run()
    assert events == [event for url in URLS for event in (url, "prepare", "start", "play", "pause", "stop")]
    assert rec.n == rec.starts == 3 and not rec.active
    report = next((env[0].settings_dir / "reports").glob("batch_*.json"))
    items = json.loads(report.read_text(encoding="utf-8"))["items"]
    assert len(items) == 3
    for n, job in enumerate(env[1].batch_jobs(bid), 1):
        [asset] = env[1].assets_for_lecture(job.lecture_id)
        file = Path(asset.path)
        assert file.read_bytes() == f"video-{n}".encode()
        meta = json.loads((file.parent / ".lectureai" / f"{file.stem}.json").read_text(encoding="utf-8"))
        assert meta["job"]["job_id"] == job.id
        assert meta["recording"]["started_at"] <= meta["recording"]["ended_at"]
        [event] = items[n - 1]["recordings"]
        assert event["started_at"] == meta["recording"]["started_at"]
        assert event["stop_confirmed"] and event["ended_at"] == meta["recording"]["ended_at"]
        if n > 1:
            assert items[n - 2]["recordings"][0]["ended_at"] <= event["started_at"]


def test_estimate_and_last_half_second_are_not_end(env):
    b = FakeBrowser()
    b.video_state = MagicMock(side_effect=[
        VideoState(None, 1, False, False),
        VideoState(2, 1.6, False, False),
        VideoState(2, 2, True, True),
    ])
    runner, bid, rec = run(env, [URLS[0] + " | A | 0:01"], b)
    runner.run()
    assert statuses(env[1], bid) == [JobStatus.COMPLETED] and b.video_state.call_count == 3


@pytest.mark.parametrize("action", ["cancel", "skip_current"])
def test_interrupt_pre_roll(env, action):
    b = FakeBrowser()
    b.play = MagicMock()
    runner, bid, rec = run(env, URLS[:1], b, replace(FAST, pre_roll_seconds=1))
    runner.cb.on_job_update = lambda j: getattr(runner, action)() if j.message == "녹화 중" else None
    runner.run()
    b.play.assert_not_called()
    assert rec.starts == rec.n == 1 and not rec.active and not env[1].library()


def test_stop_ack_lost_blocks_next_page(env):
    b = FakeBrowser()
    runner, bid, rec = run(env, URLS, b)
    rec.stop_recording = MagicMock(side_effect=TimeoutError())
    messages = []
    runner.cb.on_attention = messages.append
    runner.run()
    assert statuses(env[1], bid) == [JobStatus.FAILED, JobStatus.PENDING, JobStatus.PENDING]
    assert rec.stop_recording.call_count == 1 and b.opened == URLS[:1]
    assert messages and not env[1].library()


def test_obs_disappears_during_playback(env):
    runner, bid, rec = run(env, URLS[:1], FakeBrowser())
    rec.is_recording = MagicMock(side_effect=[True, True, False])
    runner.run()
    assert statuses(env[1], bid) == [JobStatus.FAILED] and not env[1].library()
    assert rec.n == 0


def test_play_error_retry_closes_before_restart(env, monkeypatch):
    b = FakeBrowser()
    b.play = MagicMock(side_effect=[RuntimeError("play"), None])
    runner, bid, rec = run(env, URLS[:1], b)
    sleep = runner._sleep
    def fast(seconds):
        if seconds == 3:
            assert not rec.active
        else:
            sleep(seconds)
    monkeypatch.setattr(runner, "_sleep", fast)
    runner.run()
    assert rec.n == rec.starts == 2 and not rec.active
    assert (env[3] / "rec_1.mkv").exists()
    assert Path(env[1].library()[0]["path"]).read_bytes() == b"video-2"
    report = next((env[0].settings_dir / "reports").glob("batch_*.json"))
    attempts = json.loads(report.read_text(encoding="utf-8"))["items"][0]["recordings"]
    assert [e["end_reason"] for e in attempts] == ["interrupted", "video_ended"]
    assert [e["attempt"] for e in attempts] == [1, 2]


def adapter(*states):
    c = MagicMock()
    c.get_record_status.side_effect = [SimpleNamespace(output_active=s, output_paused=False) for s in states]
    c.stop_record.return_value.output_path = "output.mkv"
    rec = ObsWebsocketRecorder(scene="test")
    rec._client = c
    rec.ensure_monitor_selected = MagicMock(return_value=[])
    return rec, c


def test_existing_recording_untouched():
    rec, c = adapter(True)
    with pytest.raises(ObsUnavailableError):
        rec.start_recording()
    c.set_current_program_scene.assert_not_called()
    c.stop_record.assert_not_called()
    c.start_record.assert_not_called()


def test_obs_delayed_transitions():
    rec, c = adapter(False, False, True, True, False)
    rec.start_recording()
    assert rec.stop_recording() == Path("output.mkv")
    assert c.get_record_status.call_count == 5


def test_start_ack_then_status_failure():
    rec, c = adapter()
    c.get_record_status.side_effect = [SimpleNamespace(output_active=False), TimeoutError(),
                                        SimpleNamespace(output_active=False)]
    with pytest.raises(ObsUnavailableError):
        rec.start_recording()
    c.stop_record.assert_called_once()


def test_no_start_ack_no_blind_stop():
    rec, c = adapter(False)
    c.start_record.side_effect = TimeoutError()
    with pytest.raises(ObsStateUnknown):
        rec.start_recording()
    c.stop_record.assert_not_called()


def test_obs_stays_active_after_stop(env):
    browser = FakeBrowser()
    runner, bid, rec = run(env, URLS, browser)
    rec.stop_recording = MagicMock(return_value=Path("not-finished.mkv"))
    runner.run()
    assert browser.opened == URLS[:1] and rec.stop_recording.call_count == 1
    assert statuses(env[1], bid) == [JobStatus.FAILED, JobStatus.PENDING, JobStatus.PENDING]


def test_obs_paused_is_not_active_playback():
    rec, c = adapter()
    c.get_record_status.side_effect = [SimpleNamespace(output_active=True, output_paused=True)]
    with pytest.raises(ObsUnavailableError, match="일시정지"):
        rec.check_recording()


def test_missing_output_path():
    rec, c = adapter(False)
    c.stop_record.return_value.output_path = ""
    with pytest.raises(ObsUnavailableError, match="경로"):
        rec.stop_recording()


def test_player_stopping_on_last_frame_without_ended(env):
    """마지막 프레임에서 멈추고 ended 를 보내지 않는 플레이어: 녹화를 버리고 다시 녹화하지 않는다."""
    b = FakeBrowser(duration=60)
    positions = iter([10, 30, 58.7, 59.6])
    b.video_state = lambda: VideoState(60, next(positions, 59.6), False, False)  # 59.6 에서 멈춤
    runner, bid, rec = run(env, [URLS[0]], b, options=replace(FAST, end_hold_seconds=0.05))
    runner.run()
    assert statuses(env[1], bid) == [JobStatus.COMPLETED] and rec.starts == 1


def test_playing_near_end_is_not_cut_short(env):
    """끝 근처라도 재생 위치가 계속 움직이면 종료로 보지 않는다."""
    b = FakeBrowser(duration=60)
    positions = iter([58.6, 58.9, 59.2, 59.5, 59.8])
    calls = []

    def state():
        calls.append(1)
        pos = next(positions, None)
        return VideoState(60, 60, True, True) if pos is None else VideoState(60, pos, False, False)

    b.video_state = state
    runner, bid, rec = run(env, [URLS[0]], b, options=replace(FAST, end_hold_seconds=10))
    runner.run()
    assert statuses(env[1], bid) == [JobStatus.COMPLETED] and len(calls) == 6  # ended 까지 기다림
