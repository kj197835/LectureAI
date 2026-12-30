"""수집 설정 카드와 수집 방식별 활성 상태."""
from test_project_storage_ui import win
from lecture_manager.domain.models import RecordMode


def test_recording_cards(win):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    app, ctx, w, ui, mp = win
    mp.setattr(ui, "WINDOW_RECORDING_SUPPORTED", True)
    w._sync_record_modes()
    w.settings_dialog.show()
    app.processEvents()
    QTest.mouseClick(w.browser_card, Qt.LeftButton)
    assert w._record_mode() == RecordMode.BROWSER and w.login_button.text() == "전용 브라우저 로그인"
    QTest.mouseClick(w.window_card, Qt.LeftButton)
    assert w._record_mode() == RecordMode.WINDOW
    assert not w.fullscreen.isVisible() and w.window_hint.isVisible()
    for method in ("audio", "download"):
        w.method.setCurrentIndex(w.method.findData(method))
        assert not any(c.isEnabled() for c in (w.pre, w.post, w.end, w.fullscreen))
        assert w.gap.isEnabled() and w.attempts.isEnabled()
    w.method.setCurrentIndex(w.method.findData("record"))
    assert w.end.isEnabled() and w._record_mode() == RecordMode.WINDOW
    w.screen_card.radio.click()
    assert w.fullscreen.isVisible() and w.fullscreen.isChecked()
    w.settings_dialog.reject()


def test_unavailable_window_recording(win):
    app, ctx, w, ui, mp = win
    w.window_card.radio.setChecked(True)
    mp.setattr(ui, "WINDOW_RECORDING_SUPPORTED", False)
    w._sync_record_modes()
    assert not w.apply_settings.isEnabled()
    assert "Windows" in w.window_card.note.text()
    mp.setattr(ui, "WINDOW_RECORDING_SUPPORTED", True)
    mp.setattr(ctx.settings, "obs_host", "remote.example")
    w._sync_record_modes()
    assert not w.window_card.isEnabled() and "OBS" in w.window_card.note.text()
    assert not w.browser_card.isEnabled()
    w.screen_card.radio.click()
    assert w.apply_settings.isEnabled()
