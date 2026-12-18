"""녹화 직전 OBS: 미설치 → 설치 안내, 꺼져 있음 → 직접 실행 후 연결."""

import json
from pathlib import Path

import pytest

from lecture_manager.acquisition import obs_setup as S
from lecture_manager.acquisition.obs_capture import ObsNotInstalledError, ObsUnavailableError


class FakeRec:
    """state['up'] 이 True 가 되면 연결된다."""

    def __init__(self, state):
        self.state = state

    def connect(self):
        self.state["tries"] += 1
        if not self.state["up"]:
            raise ObsUnavailableError("연결 거부")
        return "OBS 33 / ws 5"


@pytest.fixture
def env(tmp_path, monkeypatch):
    state = {"up": False, "tries": 0, "running": False, "launched": 0}
    exe = tmp_path / "obs64.exe"
    exe.write_text("x")
    cfg_dir = tmp_path / "obs-studio"
    monkeypatch.setattr(S, "find_obs", lambda custom=None: exe if state.get("installed", True) else None)
    monkeypatch.setattr(S, "is_obs_running", lambda: state["running"])

    def launch(path):
        state["launched"] += 1
        state["running"] = True
        state["up_after"] = 2  # 두 번째 확인 때 연결됨

    monkeypatch.setattr(S, "launch_obs", launch)

    def sleep(_):
        if "up_after" in state:
            state["up_after"] -= 1
            if state["up_after"] <= 0:
                state["up"] = True

    def run(**kw):
        logs = []
        rec = S.connect_or_launch(lambda: FakeRec(state), "localhost", None, logs.append, wait_seconds=5,
                                  poll_seconds=0, sleep=sleep, config_dir=cfg_dir, **kw)
        return rec, logs

    return state, cfg_dir, run


def write_ws(cfg_dir: Path, enabled: bool):
    p = S.websocket_config_path(cfg_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"server_enabled": enabled, "server_port": 4455, "auth_required": False}))
    return p


def test_already_connected_does_not_launch(env):
    state, cfg, run = env
    state["up"] = True
    rec, logs = run()
    assert state["launched"] == 0 and logs == ["OBS 33 / ws 5"]


def test_not_installed_raises_install_error(env):
    state, cfg, run = env
    state["installed"] = False
    with pytest.raises(ObsNotInstalledError, match="설치"):
        run()


def test_not_running_launches_and_connects(env):
    state, cfg, run = env
    write_ws(cfg, True)
    rec, logs = run()
    assert state["launched"] == 1 and isinstance(rec, FakeRec)
    assert any("직접 실행" in m for m in logs)


def test_websocket_off_is_enabled_before_launch(env):
    state, cfg, run = env
    p = write_ws(cfg, False)
    run()
    assert json.loads(p.read_text())["server_enabled"] is True and state["launched"] == 1


def test_running_with_websocket_off_explains(env):
    state, cfg, run = env
    state["running"] = True
    write_ws(cfg, False)
    with pytest.raises(ObsUnavailableError, match="WebSocket"):
        run()
    assert state["launched"] == 0


def test_launch_but_never_connects_times_out(env, monkeypatch):
    state, cfg, run = env
    write_ws(cfg, True)
    monkeypatch.setattr(S, "launch_obs", lambda p: state.update(running=True))
    clock = iter(range(0, 1000, 3))
    monkeypatch.setattr(S.time, "monotonic", lambda: next(clock))
    with pytest.raises(ObsUnavailableError, match="연결되지 않았습니다"):
        run()


def test_remote_host_never_launches(env):
    state, cfg, run = env
    with pytest.raises(ObsUnavailableError):
        S.connect_or_launch(lambda: FakeRec(state), "192.168.0.5", None, wait_seconds=1, sleep=lambda s: None)
    assert state["launched"] == 0


def test_runner_prompts_install_once_and_keeps_downloading(tmp_path):
    from lecture_manager.config import AppSettings
    from lecture_manager.domain.models import AcquireMethod, BatchOptions, JobStatus
    from lecture_manager.queue.batch_recording import BatchCallbacks, BatchRecordingRunner
    from lecture_manager.queue.url_list import LectureInput
    from lecture_manager.storage.db import Database
    from lecture_manager.media.probe import MediaInfo
    from test_public_download import FakeDownloader, YT, public

    db = Database(tmp_path / "db.sqlite")
    settings = AppSettings(root_path=tmp_path, min_free_space_mb=0)
    project = db.ensure_project("p", str(tmp_path))
    batch = db.create_batch(project.id, "b", BatchOptions(method=AcquireMethod.AUTO, gap_seconds=0))
    db.add_batch_items(batch, [LectureInput("https://members.example.com/1"), LectureInput(YT),
                               LectureInput("https://members.example.com/2")])
    prompts = []

    def no_obs(factory, log_fn, cancelled):
        raise ObsNotInstalledError("OBS가 설치되어 있지 않아 녹화할 수 없습니다.")

    runner = BatchRecordingRunner(
        db, settings, batch, recorder_factory=lambda: None, browser_factory=lambda: None,
        callbacks=BatchCallbacks(on_obs_missing=prompts.append),
        downloader_factory=lambda: FakeDownloader({YT: public("공개")}),
        probe=lambda p: MediaInfo(p.stat().st_size, 60, "mp4", True), obs_connector=no_obs)
    runner.run()
    statuses = [j.status for j in db.batch_jobs(batch)]
    assert statuses == [JobStatus.FAILED, JobStatus.COMPLETED, JobStatus.FAILED]
    assert len(prompts) == 1
    db.close()
