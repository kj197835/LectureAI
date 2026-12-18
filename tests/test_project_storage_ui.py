"""프로젝트 이름 변경 · 저장 폴더 변경 · URL 전용 입력창."""

import logging
from functools import partial
from pathlib import Path

import pytest

from lecture_manager.config import AppSettings
from lecture_manager.domain.models import JobStatus
from test_public_download import FakeDownloader, YT, public
from test_restart_ui import wait_until


@pytest.fixture
def win(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox

    from lecture_manager.app_context import AppContext
    from lecture_manager.media.probe import MediaInfo
    from lecture_manager.ui import batch_recording_window as ui

    app = QApplication.instance() or QApplication([])
    for name in ("question", "information", "warning"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: QMessageBox.Yes))
    ctx = AppContext(AppSettings(root_path=tmp_path / "root", min_free_space_mb=0))
    monkeypatch.setattr(ui, "BatchRecordingRunner", partial(
        ui.BatchRecordingRunner, downloader_factory=lambda: FakeDownloader({YT: public("강의 A")}),
        probe=lambda p: MediaInfo(p.stat().st_size, 60, "mp4", True)))
    w = ui.BatchRecordingWindow(ctx)
    w.gap.setValue(0)
    yield app, ctx, w, ui, monkeypatch
    w.close()
    ctx.db.close()
    logger = logging.getLogger()
    for h in list(logger.handlers):
        if getattr(h, "baseFilename", "").startswith(str(tmp_path)):
            h.close()
            logger.removeHandler(h)


def collect_one(app, w):
    w.btn_start.click()
    assert wait_until(app, lambda: not w._running() and w._jobs()[0].status == JobStatus.COMPLETED)


def test_url_dialog_has_only_urls(win):
    app, ctx, w, ui, _ = win
    from PySide6.QtWidgets import QLineEdit

    assert w.input_dialog.findChildren(QLineEdit) == []
    w._add_urls(YT)
    assert w._jobs() and ctx.db.get_project(ctx.db.get_batch(w.batch_id)["project_id"]).name == "새 프로젝트"


def test_rename_project_moves_folder_and_paths(win):
    app, ctx, w, ui, mp = win
    w._add_urls(YT)
    collect_one(app, w)
    [row] = ctx.db.library()
    old_file = Path(row["path"])
    assert old_file.exists() and "새 프로젝트" in old_file.parts

    mp.setattr(ui.QInputDialog, "getText", staticmethod(lambda *a, **k: ("DJ 강의", True)))
    w.heading.mouseReleaseEvent(_left_click())  # 배너의 프로젝트 이름 클릭
    assert w.project_name == "DJ 강의" and w.heading.text() == "DJ 강의"
    assert ctx.db.get_project(ctx.db.get_batch(w.batch_id)["project_id"]).name == "DJ 강의"
    [row] = ctx.db.library()
    new_file = Path(row["path"])
    assert new_file.exists() and "DJ 강의" in new_file.parts and not old_file.exists()


def test_rename_to_existing_project_is_refused(win):
    app, ctx, w, ui, mp = win
    ctx.db.ensure_project("다른 강의", str(ctx.settings.root_path))
    w._add_urls(YT)
    mp.setattr(ui.QInputDialog, "getText", staticmethod(lambda *a, **k: ("다른 강의", True)))
    w._rename_project()
    assert w.project_name == "새 프로젝트"


def test_rename_before_any_url_sets_name_for_new_list(win):
    app, ctx, w, ui, mp = win
    mp.setattr(ui.QInputDialog, "getText", staticmethod(lambda *a, **k: ("첫 프로젝트", True)))
    w._rename_project()
    w._add_urls(YT)
    assert ctx.db.get_project(ctx.db.get_batch(w.batch_id)["project_id"]).name == "첫 프로젝트"


def test_change_storage_folder(win, tmp_path):
    app, ctx, w, ui, mp = win
    target = tmp_path / "내 영상"
    target.mkdir()
    mp.setattr(ui.QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(target)))
    mp.setattr(ui.QDesktopServices, "openUrl", staticmethod(lambda url: True))
    dlg = ui.StorageDialog(w)
    dlg._change()
    assert ctx.settings.projects_dir == target
    assert AppSettings.load(ctx.settings.root_path).media_dir == target  # 저장됨
    w._add_urls(YT)
    collect_one(app, w)
    assert Path(ctx.db.library()[0]["path"]).is_relative_to(target)
    dlg._default()
    assert ctx.settings.projects_dir == ctx.settings.default_projects_dir
    dlg._open()  # 기본 폴더가 없으면 만든 뒤 연다
    assert ctx.settings.default_projects_dir.is_dir()


def _left_click():
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtGui import QMouseEvent

    return QMouseEvent(QMouseEvent.MouseButtonRelease, QPointF(5, 5), QPointF(5, 5),
                       Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)


def test_project_specific_folder(win, tmp_path):
    """프로젝트마다 저장 위치를 따로 지정: 그 폴더 바로 아래에 강의 폴더가 생긴다."""
    app, ctx, w, ui, mp = win
    target = tmp_path / "DJ 수업 보관"
    mp.setattr(ui.QDesktopServices, "openUrl", staticmethod(lambda url: True))
    mp.setattr(ui.QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(target)))
    target.mkdir()
    dlg = ui.StorageDialog(w)
    dlg._change_project()  # 목록이 생기기 전에 지정 → 첫 URL 추가 때 적용
    assert w._project_folder() == target
    w._add_urls(YT)
    project = ctx.db.get_project(ctx.db.get_batch(w.batch_id)["project_id"])
    assert Path(project.media_folder) == target
    collect_one(app, w)
    saved = Path(ctx.db.library()[0]["path"])
    assert saved.parent.parent.parent == target  # <프로젝트 폴더>/<번호_제목>/source/original_video.mp4

    # 이름을 바꿔도 직접 지정한 폴더는 그대로
    mp.setattr(ui.QInputDialog, "getText", staticmethod(lambda *a, **k: ("새 이름", True)))
    w._rename_project()
    assert saved.exists() and w._project_folder() == target

    # 기본 폴더 사용으로 되돌리기
    dlg = ui.StorageDialog(w)
    dlg._reset_project()
    assert w._project_folder() == ctx.settings.projects_dir / "새 이름"
