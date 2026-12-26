"""미완료 항목 취소·다시 시작 (수집실 화면)."""

import logging
import threading
import time
from functools import partial
from pathlib import Path

import pytest

from lecture_manager.acquisition.public_download import DownloadCancelledByUser
from lecture_manager.domain.models import JobStatus
from lecture_manager.storage.paths import metadata_path
from test_public_download import FakeDownloader, YT, public

YT2 = "https://www.youtube.com/watch?v=def"


class SlowFirstDownloader(FakeDownloader):
    """처음 받는 YT 는 중지될 때까지 멈춰 있다가 취소된다 (멈춘 강의 흉내). 두 번째부터는 바로 받는다."""

    def __init__(self, behaviors):
        super().__init__(behaviors)
        self.blocked = threading.Event()
        self.calls = 0

    def download(self, url, out_dir, on_progress, should_stop):
        self.calls += 1
        if url == YT and self.calls == 1:
            self.blocked.set()
            while not should_stop():
                time.sleep(0.02)
            raise DownloadCancelledByUser()
        return super().download(url, out_dir, on_progress, should_stop)


@pytest.fixture
def window(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from lecture_manager.app_context import AppContext
    from lecture_manager.config import AppSettings
    from lecture_manager.media.probe import MediaInfo
    from lecture_manager.ui import batch_recording_window as ui

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.Ok))
    ctx = AppContext(AppSettings(root_path=tmp_path, min_free_space_mb=0))
    state = {}

    def make(downloader):
        monkeypatch.setattr(ui, "BatchRecordingRunner", partial(
            ui.BatchRecordingRunner, downloader_factory=lambda: downloader,
            probe=lambda p: MediaInfo(p.stat().st_size, 60, "mp4", True)))
        w = ui.BatchRecordingWindow(ctx)
        state["w"] = w
        w.gap.setValue(0)  # 항목 간 대기 없음
        w._add_urls(f"{YT}\n{YT2}")
        return w

    yield app, ctx, make
    if "w" in state:
        state["w"].close()
    ctx.db.close()
    logger = logging.getLogger()
    for h in list(logger.handlers):
        if getattr(h, "baseFilename", "").startswith(str(tmp_path)):
            h.close()
            logger.removeHandler(h)


def wait_until(app, cond, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_restart_incomplete_when_stopped(window):
    app, ctx, make = window
    w = make(FakeDownloader({YT: public("A"), YT2: public("B")}))
    a, b = w._jobs()
    ctx.db.update_job(a.id, status=JobStatus.FAILED, error="네트워크 오류", attempts=2)
    ctx.db.update_job(b.id, status=JobStatus.COMPLETED)
    w._reload()
    assert not w.btn_restart.isHidden() and w.btn_restart.text().endswith("미완료 다시 시작")
    w.btn_restart.click()
    assert wait_until(app, lambda: not w._running() and w.state == "stopped")
    a, b = w._jobs()
    assert a.status == JobStatus.COMPLETED and a.attempts == 1
    assert b.status == JobStatus.COMPLETED
    assert w.btn_restart.isHidden()  # 미완료가 없으면 숨김


def test_cancel_and_restart_while_running(window):
    app, ctx, make = window
    dl = SlowFirstDownloader({YT: public("A"), YT2: public("B")})
    w = make(dl)
    w.btn_start.click()
    assert dl.blocked.wait(5)  # 첫 강의가 멈춰 있음
    app.processEvents()
    assert w.btn_restart.text().endswith("취소 후 다시 시작")
    w.btn_restart.click()
    ok = wait_until(app, lambda: [j.status for j in w._jobs()] == [JobStatus.COMPLETED] * 2
                    and not w._running() and w.state == "stopped")
    assert ok, ([(j.status, j.message) for j in w._jobs()], w.state, w._running(), w.log_view.toPlainText())
    assert dl.downloaded == [YT, YT2]


def test_requeue_running_item_from_menu(window):
    app, ctx, make = window
    dl = SlowFirstDownloader({YT: public("A"), YT2: public("B")})
    w = make(dl)
    w.btn_start.click()
    assert dl.blocked.wait(5)
    app.processEvents()
    w.table.selectRow(0)
    w._retry()  # 선택 항목 → '취소하고 다시 대기'
    assert wait_until(app, lambda: [j.status for j in w._jobs()] == [JobStatus.COMPLETED] * 2
                      and not w._running())
    assert sorted(dl.downloaded) == sorted([YT, YT2])


def test_delete_any_item_and_readd(window):
    app, ctx, make = window
    w = make(FakeDownloader({YT: public("A"), YT2: public("B")}))
    a, b = w._jobs()
    ctx.db.update_job(a.id, status=JobStatus.COMPLETED)  # 이미 받은 항목도 지울 수 있다
    w._reload()
    w.table.selectRow(0)
    assert w.delete_button.isEnabled()
    w.delete_button.click()
    assert [j.id for j in w._jobs()] == [b.id]
    w._add_urls(YT)  # 지운 URL 은 다시 추가 가능 (중복 아님)
    assert len(w._jobs()) == 2


def test_delete_running_item_cancels_it(window):
    app, ctx, make = window
    dl = SlowFirstDownloader({YT: public("A"), YT2: public("B")})
    w = make(dl)
    w.btn_start.click()
    assert dl.blocked.wait(5)
    app.processEvents()
    w.table.selectRow(0)
    w._remove()
    assert wait_until(app, lambda: not w._running() and len(w._jobs()) == 1
                      and w._jobs()[0].status == JobStatus.COMPLETED)
    assert dl.downloaded == [YT2]


def again_action(w):
    return next(a for a in w.edit.menu().actions() if a.text() == "다시 받기")


def done(w):
    return all(j.status == JobStatus.COMPLETED for j in w._jobs()) and not w._running() and w.state == "stopped"


def test_collect_finished_item_again_keeps_old_file(window):
    app, ctx, make = window
    dl = FakeDownloader({YT: public("A"), YT2: public("B")})
    w = make(dl)
    w.table.selectRow(0)
    assert not again_action(w).isEnabled()  # 아직 받지 않은 항목
    w.btn_start.click()
    assert wait_until(app, lambda: done(w))
    assert not w.btn_start.isEnabled()
    w.table.selectRow(0)
    assert again_action(w).isEnabled()
    [old] = ctx.db.assets_for_lecture(w._jobs()[0].lecture_id)
    before = Path(old.path).stat().st_mtime_ns
    again_action(w).trigger()
    assert w._jobs()[0].status != JobStatus.COMPLETED or len(dl.downloaded) == 3
    assert wait_until(app, lambda: len(dl.downloaded) == 3 and done(w))
    assert dl.downloaded == [YT, YT2, YT]  # 고른 항목만 다시 받는다
    paths = [Path(a.path) for a in ctx.db.assets_for_lecture(w._jobs()[0].lecture_id)]
    assert [p.name for p in paths] == ["001_A.mp4", "001_A_2.mp4"] and all(p.is_file() for p in paths)
    assert paths[0].stat().st_mtime_ns == before
    assert all(metadata_path(p).is_file() for p in paths)


def test_collect_again_can_be_declined(window, monkeypatch):
    app, ctx, make = window
    from PySide6.QtWidgets import QMessageBox
    dl = FakeDownloader({YT: public("A"), YT2: public("B")})
    w = make(dl)
    ctx.db.update_job(w._jobs()[0].id, status=JobStatus.COMPLETED)
    w._reload()
    w.table.selectRow(0)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: asked.append(a[2]) or QMessageBox.No))
    again_action(w).trigger()
    assert "대기 중인 다른 1개" in asked[0]  # 함께 시작되는 항목을 미리 알려 준다
    assert w._jobs()[0].status == JobStatus.COMPLETED and not w._running() and not dl.downloaded


def test_collect_again_while_running_joins_queue(window):
    app, ctx, make = window
    dl = SlowFirstDownloader({YT: public("A"), YT2: public("B")})
    w = make(dl)
    ctx.db.update_job(w._jobs()[1].id, status=JobStatus.COMPLETED)
    w._reload()
    w.btn_start.click()
    assert dl.blocked.wait(5)
    app.processEvents()
    thread = w.thread
    w.table.selectAll()
    again_action(w).trigger()
    assert [j.status for j in w._jobs()] == [JobStatus.RUNNING, JobStatus.PENDING]  # 진행 중인 항목은 건드리지 않는다
    assert w.thread is thread
    w.btn_skip.click()
    assert wait_until(app, lambda: not w._running())
    assert dl.downloaded == [YT2]


def test_duplicate_url_explains_how_to_collect_again(window, monkeypatch):
    app, ctx, make = window
    from PySide6.QtWidgets import QMessageBox
    w = make(FakeDownloader({YT: public("A"), YT2: public("B")}))
    shown = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: shown.append(a[2])))
    w._add_urls(YT)
    assert len(w._jobs()) == 2 and "다시 받기" in shown[0]


def test_right_click_opens_item_menu(window):
    app, ctx, make = window
    w = make(FakeDownloader({YT: public("A"), YT2: public("B")}))
    w.show()
    w.table.selectRow(0)
    app.processEvents()
    pos = w.table.visualItemRect(w.table.item(0, 2)).center()
    w.table.customContextMenuRequested.emit(pos)
    assert w.edit.menu().isVisible()
    w.edit.menu().close()
