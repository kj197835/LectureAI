"""OS 공통 동작과 UI 기본 동작 (Windows / macOS CI 양쪽에서 실행)."""

import logging
import os
import sys
from pathlib import Path

import pytest

from lecture_manager import platform_utils
from lecture_manager.config import AppSettings
from lecture_manager.storage.paths import safe_filename


def test_default_root_is_absolute_and_os_appropriate():
    root = platform_utils.default_root()
    assert root.is_absolute() and root.name == "AI_Lecture_Manager"
    if sys.platform == "darwin":
        assert root.parent in (Path.home() / "Desktop", Path.home())
    elif sys.platform != "win32":
        assert root.parent == Path.home()


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS 기본 위치")
def test_macos_default_root_is_on_desktop(tmp_path):
    root = platform_utils.default_root(tmp_path)
    assert root == tmp_path / "Desktop" / "AI_Lecture_Manager"
    settings = AppSettings.load(root)
    assert settings.settings_dir == root / "settings" and settings.projects_dir == root / "projects"


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS 기본 위치")
def test_macos_keeps_existing_home_folder_data(tmp_path):
    (tmp_path / "AI_Lecture_Manager" / "settings").mkdir(parents=True)
    assert platform_utils.default_root(tmp_path) == tmp_path / "AI_Lecture_Manager"


def test_settings_roundtrip(tmp_path):
    s = AppSettings(root_path=tmp_path, obs_scene="Lecture")
    s.save()
    loaded = AppSettings.load(tmp_path)
    assert loaded.root_path == tmp_path and loaded.obs_scene == "Lecture"
    assert "password" not in (tmp_path / "settings" / "settings.json").read_text(encoding="utf-8").lower()


def test_korean_names_are_nfc_on_every_os():
    nfd = "간검"  # macOS 가 돌려줄 수 있는 '간검' (NFD)
    assert safe_filename(nfd) == "간검"


def test_keep_awake_never_raises():
    with platform_utils.keep_awake():
        pass


def test_find_executable_missing():
    assert platform_utils.find_executable("definitely-not-a-real-tool-xyz") is None


def test_ui_smoke(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM", "offscreen"))
    from PySide6.QtWidgets import QApplication, QMessageBox

    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: None))
    from lecture_manager.app_context import AppContext
    from lecture_manager.ui.batch_recording_window import BatchRecordingWindow

    app = QApplication.instance() or QApplication([])
    ctx = AppContext(AppSettings(root_path=tmp_path))
    w = BatchRecordingWindow(ctx)
    w._add_urls("https://www.youtube.com/watch?v=a | 1강\nhttps://example.com/b\nnot-a-url")
    assert w.table.rowCount() == 2
    assert w.table.item(0, 4).text() == "자동"
    w.table.selectRow(1)
    w._move(-1)
    assert w.table.item(0, 1).text() == "https://example.com/b"
    from PySide6.QtCore import QTimer
    from lecture_manager.ui.sunset import SunsetBanner

    assert not w.findChild(SunsetBanner).art.isNull()
    from PySide6.QtWidgets import QLabel
    assert not w.windowIcon().pixmap(32, 32).isNull()
    assert not w.findChild(QLabel, "appIcon").pixmap().isNull()
    from lecture_manager import __version__
    assert w.findChild(QLabel, "version").text() == f"v{__version__}"  # 작은 버전 표시
    assert w.edit.isEnabled() and w.delete_button.isEnabled()
    first = w.batch_id
    QTimer.singleShot(0, w.input_dialog.reject)
    w.add_button.click()  # 취소해도 목록은 그대로
    assert w.batch_id == first and w.table.rowCount() == 2
    w.tabs[2].click()
    assert w.history.rowCount() == 1
    w.open_button.click()
    assert w.pages.currentIndex() == 0
    assert w.table.rowCount() == 2
    w.close()
    ctx.db.close()
    root_logger = logging.getLogger()
    for h in list(root_logger.handlers):  # Windows 에서 tmp 폴더 삭제가 가능하도록 로그 파일 닫기
        if getattr(h, "baseFilename", "").startswith(str(tmp_path)):
            h.close()
            root_logger.removeHandler(h)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows 전용")
def test_child_processes_do_not_inherit_exe_dll_dir(tmp_path, monkeypatch):
    import ctypes

    k32 = ctypes.windll.kernel32
    buf = ctypes.create_unicode_buffer(32768)

    def current():
        return buf.value if k32.GetDllDirectoryW(len(buf), buf) else ""

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    k32.SetDllDirectoryW(str(tmp_path))  # exe 의 _internal 흉내
    try:
        with platform_utils.clean_dll_search_for_children():
            assert current() == ""
        assert current() == str(tmp_path)
    finally:
        k32.SetDllDirectoryW(None)
