"""소리만 MP3 로 받기: 녹화로 전환하지 않고, 항목별로 고를 수 있다."""

import http.server
import shutil
import subprocess
import threading
from functools import partial
from pathlib import Path

import pytest

from lecture_manager.acquisition import public_download
from lecture_manager.acquisition.public_download import DownloadProbeError, YtDlpDownloader
from lecture_manager.domain.models import AcquireMethod, BatchOptions, JobStatus
from lecture_manager.media.probe import MediaValidationError, probe_media
from lecture_manager.storage.paths import metadata_path

from test_batch_recording import FakeBrowser, FakeDownloader, env, run  # noqa: F401
from test_project_storage_ui import win  # noqa: F401
from test_public_download import YT, public

AUDIO = BatchOptions(gap_seconds=0, max_attempts=1, method=AcquireMethod.AUDIO)
needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="FFmpeg 필요")


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *map(str, args)], check=True, timeout=60)


def test_audio_job_saves_mp3(env):
    runner, batch_id, recorder = run(env, [YT], FakeBrowser(), AUDIO, downloader=FakeDownloader({YT: public("Song")}))
    runner.run()
    [job] = env[1].batch_jobs(batch_id)
    assert job.status == JobStatus.COMPLETED and recorder.starts == 0
    [asset] = env[1].assets_for_lecture(job.lecture_id)
    assert Path(asset.path).name == "001_Song.mp3" and metadata_path(Path(asset.path)).exists()


@pytest.mark.parametrize("kind", [DownloadProbeError.AUTH_REQUIRED, DownloadProbeError.UNSUPPORTED])
def test_audio_job_never_records(env, kind):
    dl = FakeDownloader({YT: DownloadProbeError(kind, "no")})
    runner, batch_id, recorder = run(env, [YT], FakeBrowser(), AUDIO, downloader=dl)
    runner.run()
    assert env[1].batch_jobs(batch_id)[0].status == JobStatus.FAILED and recorder.starts == 0


def test_missing_ffmpeg_is_explained(tmp_path, monkeypatch):
    monkeypatch.setattr(public_download, "find_executable", lambda name: None)
    with pytest.raises(DownloadProbeError, match="FFmpeg") as e:
        YtDlpDownloader().download(YT, tmp_path, lambda v: None, lambda: False, audio_only=True)
    assert e.value.kind == DownloadProbeError.TOOL_MISSING


def test_mp3_and_video_metadata_do_not_collide(tmp_path):
    assert metadata_path(tmp_path / "001_A.mp4") != metadata_path(tmp_path / "001_A.mp3")


@needs_ffmpeg
@pytest.mark.parametrize("name", ["talk.mp4", "talk.mp3"])
def test_real_file_url_becomes_mp3(tmp_path, name):
    src = tmp_path / "www"
    src.mkdir()
    video = ["-f", "lavfi", "-i", "color=size=64x64:duration=2"] if name.endswith(".mp4") else []
    ffmpeg("-f", "lavfi", "-i", "sine=duration=2", *video, src / name)
    handler = partial(http.server.SimpleHTTPRequestHandler, directory=str(src))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url, dl = f"http://127.0.0.1:{server.server_port}/{name}", YtDlpDownloader()
        assert dl.probe(url).title
        out = dl.download(url, tmp_path / "out", lambda v: None, lambda: False, audio_only=True)
    finally:
        server.shutdown()
        server.server_close()
    assert out.suffix == ".mp3" and [p.name for p in out.parent.iterdir()] == [out.name]
    info = probe_media(out)
    assert info.format == "mp3" and 1.8 < info.duration < 2.3


@needs_ffmpeg
def test_video_file_without_picture_is_still_rejected(tmp_path):
    f = tmp_path / "a.mp4"
    ffmpeg("-f", "lavfi", "-i", "sine=duration=1", f)
    with pytest.raises(MediaValidationError):
        probe_media(f)


def test_choose_mp3_per_item(win):
    app, ctx, w, ui, mp = win
    w.audio_only.setChecked(True)
    w._add_urls(YT)
    w.audio_only.setChecked(False)
    w._add_urls("https://example.com/2")
    assert [j.adapter for j in w._jobs()] == ["audio", "auto"]
    assert w.table.item(0, 4).text() == "MP3"
    w.table.selectRow(1)
    w._set_audio(True)
    w.table.selectRow(0)
    w._set_audio(False)
    assert [j.adapter for j in w._jobs()] == ["auto", "audio"]


def test_start_keeps_mp3_choice_and_skips_obs_check(win):
    app, ctx, w, ui, mp = win
    w.method.setCurrentIndex(w.method.findData("record"))
    w.audio_only.setChecked(True)
    w._add_urls(YT)
    mp.setattr(w, "_obs_ready_or_skip", lambda: pytest.fail("MP3 만 받는데 OBS 를 확인함"))
    w._start()
    w.thread.join(20)
    app.processEvents()
    [job] = w._jobs()
    assert job.adapter == "audio" and job.status == JobStatus.COMPLETED
    w.table.selectRow(0)
    w._set_audio(False)  # 이미 받은 항목 → 영상으로 한 번 더
    [job] = w._jobs()
    assert (job.adapter, job.status) == ("record", JobStatus.PENDING)


def test_settings_method_applies_to_items_only_when_changed(win):
    app, ctx, w, ui, mp = win

    def choose(change):
        mp.setattr(w.settings_dialog, "exec", lambda: change() or 1)
        w._settings()
        return w._jobs()[0].adapter

    w.audio_only.setChecked(True)
    w._add_urls(YT)
    assert choose(lambda: w.gap.setValue(9)) == "audio"
    assert choose(lambda: w.method.setCurrentIndex(w.method.findData("download"))) == "download"
    assert choose(lambda: w.method.setCurrentIndex(w.method.findData("audio"))) == "audio"
    assert w.audio_only.isChecked()
