"""공개 URL 자동 다운로드 → (불가 시) 녹화 전환 테스트."""

import json
from pathlib import Path

import pytest

from lecture_manager.acquisition.obs_capture import ObsUnavailableError
from lecture_manager.acquisition.public_download import DownloadProbeError, RemoteMediaInfo, classify_error
from lecture_manager.domain.models import AcquireMethod, BatchOptions, JobStatus

from test_batch_recording import FAST, FakeBrowser, FakeDownloader, FakeRecorder, env, run, statuses  # noqa: F401

YT = "https://www.youtube.com/watch?v=abc"
MEMBERS = "https://example.com/members/1"


def public(title="Public lecture", license=None):
    return RemoteMediaInfo(title=title, duration=60, webpage_url=YT, extractor="Youtube", license=license)


class NoObs(FakeRecorder):
    def connect(self):
        raise ObsUnavailableError("OBS 미실행")


def test_public_url_downloads_without_obs(env):
    settings, db, *_ = env
    db.set_site_policy("youtube.com", download=True, note="자체 채널 영상")
    dl = FakeDownloader({YT: public("My Lecture")})
    runner, batch_id, _ = run(env, [YT], FakeBrowser(), allow=False, downloader=dl, recorder=NoObs(env[3]))
    runner.run()
    [job] = db.batch_jobs(batch_id)
    assert job.status == JobStatus.COMPLETED
    lec = db.get_lecture(job.lecture_id)
    assert lec.title == "My Lecture" and lec.expected_duration == 60
    [asset] = db.assets_for_lecture(lec.id)
    assert asset.source_type == "public_download" and asset.path.endswith(".mp4")
    meta = json.loads((Path(asset.path).parent.parent / "metadata" / "lecture.json").read_text(encoding="utf-8"))
    assert meta["download"]["permission"] == "site_policy"
    assert not (settings.settings_dir / "tmp" / f"job_{job.id}").exists()


def test_creative_commons_downloads_without_site_policy(env):
    dl = FakeDownloader({YT: public(license="Creative Commons Attribution license (reuse allowed)")})
    runner, batch_id, _ = run(env, [YT], FakeBrowser(), allow=False, downloader=dl)
    runner.run()
    assert statuses(env[1], batch_id) == [JobStatus.COMPLETED]
    assert dl.downloaded == [YT]


def test_auth_required_falls_back_to_recording(env):
    dl = FakeDownloader({MEMBERS: DownloadProbeError(DownloadProbeError.AUTH_REQUIRED, "Sign in to confirm")})
    runner, batch_id, recorder = run(env, [MEMBERS], FakeBrowser(), downloader=dl)
    runner.run()
    [job] = env[1].batch_jobs(batch_id)
    assert job.status == JobStatus.COMPLETED and recorder.starts == 1
    assert env[1].assets_for_lecture(job.lecture_id)[0].source_type == "obs_recording"


def test_download_not_confirmed_uses_recording_if_allowed(env):
    url = "https://example.com/public/1"
    dl = FakeDownloader({url: public()})
    runner, batch_id, recorder = run(env, [url], FakeBrowser(), downloader=dl)
    runner.run()
    assert statuses(env[1], batch_id) == [JobStatus.COMPLETED]
    assert dl.downloaded == [] and recorder.starts == 1


def test_nothing_confirmed_is_skipped(env):
    dl = FakeDownloader({YT: public()})
    runner, batch_id, recorder = run(env, [YT], FakeBrowser(), allow=False, downloader=dl)
    runner.run()
    assert statuses(env[1], batch_id) == [JobStatus.SKIPPED]
    assert dl.downloaded == [] and recorder.starts == 0


def test_download_only_mode_does_not_record(env):
    dl = FakeDownloader({MEMBERS: DownloadProbeError(DownloadProbeError.AUTH_REQUIRED, "login required")})
    opts = BatchOptions(**{**FAST.__dict__, "method": AcquireMethod.DOWNLOAD})
    runner, batch_id, recorder = run(env, [MEMBERS], FakeBrowser(), options=opts, downloader=dl)
    runner.run()
    assert statuses(env[1], batch_id) == [JobStatus.FAILED] and recorder.starts == 0


def test_obs_missing_fails_record_items_but_downloads_continue(env):
    db = env[1]
    db.set_site_policy("youtube.com", download=True)
    dl = FakeDownloader({YT: public()})
    runner, batch_id, _ = run(env, [MEMBERS, YT], FakeBrowser(), downloader=dl, recorder=NoObs(env[3]))
    runner.run()
    assert statuses(db, batch_id) == [JobStatus.FAILED, JobStatus.COMPLETED]


def test_drm_probe_is_skipped(env):
    dl = FakeDownloader({YT: DownloadProbeError(DownloadProbeError.DRM, "This video is DRM protected")})
    runner, batch_id, recorder = run(env, [YT], FakeBrowser(), downloader=dl)
    runner.run()
    assert statuses(env[1], batch_id) == [JobStatus.SKIPPED] and recorder.starts == 0


def test_policy_columns_are_independent(env):
    db = env[1]
    db.set_site_policy("youtube.com", download=True)
    assert db.is_download_allowed("https://youtu.be/abc")  # 단축 주소도 youtube.com 정책
    assert not db.is_recording_allowed(YT)
    db.set_site_policy("youtube.com", record=True)
    assert db.is_download_allowed(YT) and db.is_recording_allowed(YT)


@pytest.mark.parametrize("msg,kind", [
    ("Sign in to confirm you're not a bot", DownloadProbeError.AUTH_REQUIRED),
    ("Join this channel to get access to members-only content", DownloadProbeError.AUTH_REQUIRED),
    ("HTTP Error 403: Forbidden", DownloadProbeError.AUTH_REQUIRED),
    ("Unsupported URL: https://x.com", DownloadProbeError.UNSUPPORTED),
    ("This video is DRM protected", DownloadProbeError.DRM),
    ("Video unavailable", DownloadProbeError.UNAVAILABLE),
    ("timed out", DownloadProbeError.NETWORK),
])
def test_classify_error(msg, kind):
    assert classify_error(msg) == kind
