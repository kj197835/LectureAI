"""사용자 동선과 예외 회귀 검사. 실제 사용자 설정과 저장 위치는 사용하지 않는다."""
import json
from pathlib import Path
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from lecture_manager.acquisition.public_download import YtDlpDownloader
from lecture_manager.domain.models import EndDetection, JobStatus
from lecture_manager.media.probe import MediaValidationError
from lecture_manager.queue.url_list import parse_duration, parse_url_list
from lecture_manager.storage.paths import move_into_place
from test_batch_recording import FAST, FakeBrowser, env, run, statuses
from test_project_storage_ui import win, collect_one
from test_public_download import YT
from test_restart_ui import SlowFirstDownloader, public, window, wait_until, YT2


@pytest.mark.parametrize("value", ["0", "1:60", "1:60:00", "00:00", "9" * 500, "0.001"])
def test_invalid_time(value):
    with pytest.raises(ValueError):
        parse_duration(value)


@pytest.mark.parametrize("bad", ["https://[", "http://:80", "https://a:b", "https://a b", "https://a:99999"])
def test_bad_url_does_not_break_batch(bad):
    parsed = parse_url_list(f"{bad}\n{YT}")
    assert parsed.invalid_lines == [1]
    assert [i.url for i in parsed.items] == [YT]


def test_correct_only_invalid_lines(win):
    app, ctx, w, ui, mp = win
    assert not w.submit_urls.isEnabled()
    w.urls.setPlainText(f"{YT}\n{YT}\nhttps://[\n{YT2} | B | 1:90")
    w.submit_urls.click()
    assert len(w._jobs()) == 1
    assert w.urls.toPlainText() == f"https://[\n{YT2} | B | 1:90"
    w.urls.setPlainText(f"{YT2} | B | 1:09")
    w.submit_urls.click()
    assert len(w._jobs()) == 2
    assert not w.urls.toPlainText()


def test_file_and_keyboard_submit(win, tmp_path):
    app, ctx, w, ui, mp = win
    from PySide6.QtTest import QTest
    p = tmp_path / "목록.tsv"
    p.write_text(f"{YT}\tA\t15", encoding="utf-8-sig")
    mp.setattr(ui.QFileDialog, "getOpenFileName", lambda *a: (str(p), ""))
    w.input_dialog.show()
    w._load_file()
    w.urls.setFocus()
    app.processEvents()
    QTest.keyClick(w.urls, ui.Qt.Key_Return, ui.Qt.ControlModifier)
    app.processEvents()
    assert len(w._jobs()) == 1 and not w.input_dialog.isVisible()


def test_new_project_search_and_draft(win):
    app, ctx, w, ui, mp = win
    w._add_urls(YT)
    old = w.batch_id
    w.urls.setPlainText("미완성")
    for result in (("", False), ("새 프로젝트", True), ("두 번째", True)):
        mp.setattr(ui.QInputDialog, "getText", lambda *a: result)
        w.new_button.click()
        if result[0] != "두 번째":
            assert w.batch_id == old
    assert not w.urls.toPlainText() and not w._jobs()
    w.tabs[2].click()
    w.history.selectRow(1)
    w._refresh()
    assert w.history.currentRow() == 1
    w.filters[w.history].setText("없음")
    assert not w.open_button.isEnabled()
    w.filters[w.history].setText("새 프로젝트")
    w.open_button.click()
    assert w.batch_id == old and w.urls.toPlainText() == "미완성"


def test_empty_library_filter_and_open(win):
    app, ctx, w, ui, mp = win
    w.tabs[1].click()
    assert not w.asset_open.isEnabled() and not w.asset_folder.isEnabled()
    w.tabs[0].click()
    w._add_urls(YT)
    collect_one(app, w)
    w.tabs[1].click()
    w.filters[w.library].setText("unmatched")
    assert not w.asset_open.isEnabled()
    w.filters[w.library].setText("강의 a")
    assert w.asset_open.isEnabled()
    opened = []
    mp.setattr(ui.QDesktopServices, "openUrl", lambda url: opened.append(url.toLocalFile()) or True)
    w.asset_open.click()
    assert len(opened) == 1 and opened[0].endswith(".mp4")


def test_selection_and_numbering(win):
    app, ctx, w, ui, mp = win
    w._add_urls(f"{YT}\n{YT2}\nhttps://example.com/3")
    w.table.selectRow(0)
    assert not w.edit.menu().actions()[1].isEnabled()
    w._remove()
    assert [j.position for j in w._jobs()] == [0, 1]
    assert w.current.text().startswith("01")
    assert not w.delete_button.isEnabled()
    w.table.selectAll()
    assert not w.edit.menu().actions()[2].isEnabled()
    w._reload()
    assert len(w._selected_job_ids()) == 2


def test_folder_probe_preserves_existing_file(win, tmp_path):
    app, ctx, w, ui, mp = win
    marker = tmp_path / ".lecture_manager_write_test"
    marker.write_bytes(b"keep")
    mp.setattr(ui.QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path))
    dlg = ui.StorageDialog(w)
    assert dlg._pick("폴더", tmp_path) == tmp_path
    assert marker.read_bytes() == b"keep"


def test_duration_missing_before_obs(win):
    app, ctx, w, ui, mp = win
    w._add_urls(YT)
    w.method.setCurrentIndex(w.method.findData("record"))
    w.end.setCurrentIndex(w.end.findData("duration"))
    mp.setattr(w, "_obs_ready_or_skip", lambda: pytest.fail("OBS should not start"))
    w._start()
    assert not w._running() and w.table.currentRow() == 0


def test_duration_protection_and_no_obs(env):
    opts = replace(FAST, end_detection=EndDetection.DURATION)
    runner, bid, rec = run(env, [YT + " | A | 1"], FakeBrowser({YT: "drm"}), opts)
    runner.run()
    assert statuses(env[1], bid) == [JobStatus.SKIPPED] and not rec.starts


def test_playlist_not_recorded(env):
    dl = YtDlpDownloader()
    ydl = MagicMock()
    ydl.return_value.__enter__.return_value.extract_info.return_value = {"_type": "playlist"}
    dl._import = lambda: SimpleNamespace(YoutubeDL=ydl)
    runner, bid, rec = run(env, [YT], FakeBrowser(), downloader=dl)
    runner.run()
    assert statuses(env[1], bid) == [JobStatus.FAILED] and not rec.starts


def test_stop_obs_even_if_browser_fails(env):
    browser = FakeBrowser()
    browser.stop_video = MagicMock(side_effect=RuntimeError("closed"))
    runner, bid, rec = run(env, [YT], browser, replace(FAST, max_attempts=1))
    runner.run()
    assert not rec.active and rec.n == 1


def test_timeout_not_completed(env):
    runner, bid, rec = run(env, [YT], FakeBrowser(), replace(FAST, end_margin_seconds=-10))
    runner.run()
    assert statuses(env[1], bid) == [JobStatus.FAILED] and not rec.active
    assert not env[1].library()


def test_corrupt_not_promoted(env):
    runner, bid, rec = run(env, [YT], FakeBrowser(), replace(FAST, max_attempts=1))
    runner.probe = MagicMock(side_effect=MediaValidationError("broken"))
    runner.run()
    assert not env[1].library() and statuses(env[1], bid) == [JobStatus.FAILED]
    assert not [p for p in env[0].projects_dir.rglob("*") if p.is_file()]
    assert list(env[3].glob("*.mkv"))


def test_disk_pause_and_resume(env, monkeypatch):
    from lecture_manager.queue import batch_recording as batch
    env[0].min_free_space_mb = 10
    runner, bid, rec = run(env, [YT], FakeBrowser())
    space = iter([0, 10000])
    monkeypatch.setattr(batch, "free_space_mb", lambda p: next(space))
    messages = []
    runner.cb.on_attention = lambda msg: (messages.append(msg), runner.resume())
    runner.run()
    assert "저장 공간" in messages[0] and rec.starts == 1
    assert env[1].batch_jobs(bid)[0].attempts == 1


def test_pause_cancel_and_close(window):
    app, ctx, make = window
    dl = SlowFirstDownloader({YT: public(), YT2: public()})
    w = make(dl)
    w.show()
    w.btn_start.click()
    assert dl.blocked.wait(5)
    app.processEvents()
    w.btn_pause.click()
    assert "예약 취소" in w.btn_resume.text()
    w.btn_resume.click()
    assert w.state == "running"
    w.close()
    assert wait_until(app, lambda: not w.isVisible() and not w._running())
    assert w._jobs()[1].status == JobStatus.PENDING


def test_last_item_pause_finishes(env):
    runner, bid, rec = run(env, [YT], FakeBrowser())
    events = []
    def on_state(state):
        events.append(state)
        if state == "paused":
            runner.resume()
    runner.cb.on_state = on_state
    runner.cb.on_job_update = lambda j: runner.request_pause() if j.status == JobStatus.RUNNING else None
    runner.run()
    assert events == ["running", "stopped"]


def test_last_item_requeue(window):
    app, ctx, make = window
    dl = SlowFirstDownloader({YT: public()})
    w = make(dl)
    w.table.selectRow(1)
    w._remove()
    w.btn_start.click()
    assert dl.blocked.wait(5)
    w.table.selectRow(0)
    w._retry()
    assert wait_until(app, lambda: not w._running() and w.state == "stopped")
    assert w._jobs()[0].status == JobStatus.COMPLETED


def test_failed_folder_change_rolls_back(win, tmp_path):
    app, ctx, w, ui, mp = win
    old = ctx.settings.projects_dir
    mp.setattr(ctx.settings, "save", MagicMock(side_effect=OSError("disk full")))
    assert not ui.StorageDialog(w)._save_folder(tmp_path)
    assert ctx.settings.projects_dir == old


def test_unstable_file_does_not_pass(env, monkeypatch):
    from lecture_manager.queue import batch_recording as batch
    runner, bid, rec = run(env, [YT], FakeBrowser())
    raw = env[3] / "empty.mkv"
    raw.touch()
    clock = iter([0, 1, 122])
    monkeypatch.setattr(batch, "time", SimpleNamespace(monotonic=lambda: next(clock)))
    runner._sleep = lambda _: None
    with pytest.raises(batch._Fatal, match="저장"):
        runner._wait_file_settled(raw)


def test_visible_progress_throttles_updates(env):
    runner, bid, _ = run(env, [YT], FakeBrowser())
    job = env[1].batch_jobs(bid)[0]
    updates = []
    runner.cb.on_job_update = updates.append
    for n in range(10000):
        runner._progress(job, n / 10000)
    assert len(updates) <= 100 and round(updates[-1].progress * 100) == 99


def test_project_rename_updates_json(win):
    app, ctx, w, ui, mp = win
    w._add_urls(YT)
    collect_one(app, w)
    mp.setattr(ui.QInputDialog, "getText", lambda *a: ("수업", True))
    w._rename_project()
    video = Path(ctx.db.library()[0]["path"])
    meta = video.parent / ".lectureai" / f"{video.stem}.json"
    assert video.is_file() and "수업" in video.parts
    assert json.loads(meta.read_text(encoding="utf-8"))["asset"]["path"] == str(video)


def test_previous_partial_is_preserved(tmp_path):
    prior = tmp_path / "final.mp4.part"
    prior.write_bytes(b"prior")
    raw = tmp_path / "new.mp4"
    raw.write_bytes(b"new")
    assert move_into_place(raw, tmp_path / "final.mp4").read_bytes() == b"new"
    assert prior.read_bytes() == b"prior"


def test_cli_preview_no_side_effects(tmp_path, monkeypatch):
    from lecture_manager import batch_cli
    monkeypatch.setattr(batch_cli, "AppContext", lambda: pytest.fail("dry run must not open DB"))
    path = tmp_path / "urls.txt"
    args = ["run", str(path), "--dry-run"]
    assert batch_cli.main(args) == 1
    path.write_text(YT, encoding="utf-8")
    assert batch_cli.main(args) == 0


def test_save_error_no_repeat_recording(env, monkeypatch):
    from lecture_manager.queue import batch_recording as batch
    monkeypatch.setattr(batch, "write_json", MagicMock(side_effect=OSError("disk full")))
    runner, bid, rec = run(env, [YT], FakeBrowser())
    runner.run()
    assert statuses(env[1], bid) == [JobStatus.FAILED]
    assert rec.starts == 1 and len(env[1].library()) == 1


def test_batch_insert_rollback(env):
    _, db, project, _ = env
    batch_id = db.create_batch(project.id, "일괄 등록", FAST)
    items = parse_url_list(f"{YT}\n{YT2}").items
    items[1].expected_duration = 2**70  # 두 번째 강의에서 SQLite 정수 범위 초과를 유도
    with pytest.raises(OverflowError):
        db.add_batch_items(batch_id, items)
    assert db.batch_jobs(batch_id) == []
    assert db._all("SELECT id FROM lectures") == []


def test_long_windows_folder(monkeypatch):
    from lecture_manager.storage import paths
    monkeypatch.setattr(paths, "IS_WINDOWS", True)
    parent = Path.cwd().anchor
    folder = Path(parent) / ("가" * 193)
    target = paths.lecture_folder(folder, 10, "🎬" * 50)
    assert target.name.startswith("10_🎬")
    assert len(str(target).encode("utf-16-le")) <= 448
    with pytest.raises(ValueError, match="짧은 경로"):
        paths.lecture_folder(folder / ("x" * 40), 10, "강의")


def test_move_failure_does_not_repeat_recording(env, monkeypatch):
    from lecture_manager.queue import batch_recording as batch
    monkeypatch.setattr(batch, "move_into_place", MagicMock(side_effect=PermissionError("locked")))
    runner, bid, rec = run(env, [YT], FakeBrowser())
    runner.run()
    assert statuses(env[1], bid) == [JobStatus.FAILED]
    assert rec.starts == 1 and not env[1].library()
    assert "OBS 원본" in env[1].batch_jobs(bid)[0].message
