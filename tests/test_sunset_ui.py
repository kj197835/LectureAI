"""오프라인 수집실 → 보관함 → 작업 기록 통합 테스트."""
import logging
from functools import partial

import pytest


def test_collect_and_reopen(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from lecture_manager.app_context import AppContext
    from lecture_manager.config import AppSettings
    from lecture_manager.domain.models import JobStatus
    from lecture_manager.media.probe import MediaInfo
    from lecture_manager.ui import batch_recording_window as ui
    from test_public_download import FakeDownloader, YT, public

    app = QApplication.instance() or QApplication([])
    ctx = AppContext(AppSettings(root_path=tmp_path, min_free_space_mb=0))
    ctx.db.set_site_policy("youtube.com", download=True, note="모의 수집")
    fake = FakeDownloader({YT: public("강의 A")})
    monkeypatch.setattr(ui, "BatchRecordingRunner", partial(
        ui.BatchRecordingRunner, downloader_factory=lambda: fake,
        probe=lambda p: MediaInfo(p.stat().st_size, 60, "mp4", True)))
    w = ui.BatchRecordingWindow(ctx)
    try:
        w.show()
        w.project.setText("테스트")
        w.urls.setPlainText(YT)
        QTimer.singleShot(0, w._add_urls)
        w.add_button.click()
        w.method.setCurrentIndex(1)
        QTimer.singleShot(0, w.settings_dialog.accept)
        w.settings_button.click()
        assert w.table.item(0, 4).text() == "다운로드"
        w.btn_start.click()
        w.thread.join(5)
        app.processEvents()
        assert not w.thread.is_alive()
        assert w._jobs()[0].status == JobStatus.COMPLETED
        assert not w.btn_start.isEnabled()
        w.tabs[1].click()
        assert w.library.item(0, 1).text() == "강의 A"
        w.tabs[2].click()
        assert w.history.item(0, 2).text() == "1 / 1"
        w.method.setCurrentIndex(0)
        w.open_button.click()
        assert w.method.currentData() == "download"
        assert w.heading.text() == "테스트"
    finally:
        w.close()
        ctx.db.close()
        logger = logging.getLogger()
        for handler in list(logger.handlers):
            if getattr(handler, "baseFilename", "").startswith(str(tmp_path)):
                handler.close()
                logger.removeHandler(handler)
