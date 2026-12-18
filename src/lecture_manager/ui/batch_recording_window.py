"""연속 수집 화면 (PySide6) – 공개 URL 은 자동 다운로드, 인증이 필요한 URL 은 녹화.

URL 여러 개 붙여넣기/파일 불러오기 → 목록 편집(순서·삭제·재시도) → 시작/일시정지/재개/건너뛰기/중지.
수집 실행은 별도 스레드에서 돌고, 상태는 Qt 시그널로 UI 에 전달되어 화면이 멈추지 않는다.
"""

from __future__ import annotations

import threading

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QObject, QSize, Qt, Signal, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog,QDoubleSpinBox, QFileDialog,
    QFormLayout, QGroupBox, QMenu, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, QStackedWidget, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from lecture_manager.acquisition.obs_setup import LOCAL_HOSTS, find_obs, is_obs_running
from lecture_manager.app_context import AppContext
from lecture_manager.browser.chrome_session import SharedChrome
from lecture_manager.domain.models import RUNNABLE_STATUSES, TERMINAL_STATUSES, AcquireMethod, BatchOptions, EndDetection, Job, JobStatus
from lecture_manager.queue.batch_recording import BatchCallbacks, BatchRecordingRunner
from lecture_manager.queue.url_list import parse_duration, parse_url_list
from lecture_manager.storage.db import domain_of
from lecture_manager.storage.paths import project_dir

from lecture_manager.ui.obs_setup_dialog import ObsSetupDialog
from lecture_manager.ui.sunset import STYLE, SunsetBanner, application_icon, button

STATUS_KO = {
    JobStatus.PENDING: "대기", JobStatus.RUNNING: "진행 중", JobStatus.PAUSED: "일시정지",
    JobStatus.COMPLETED: "완료", JobStatus.FAILED: "실패", JobStatus.CANCELLED: "취소",
    JobStatus.INTERRUPTED: "중단됨", JobStatus.SKIPPED: "건너뜀",
}
COLS = ["#", "URL", "제목", "예상 길이", "방식", "상태", "진행률", "시도", "메시지"]
# 다시 시작 대상: 완료되지 않았고 대기 중도 아닌 항목
INCOMPLETE_STATUSES = {JobStatus.FAILED, JobStatus.CANCELLED, JobStatus.SKIPPED, JobStatus.INTERRUPTED,
                       JobStatus.PAUSED}
METHOD_KO = {"auto": "자동", "download": "다운로드", "record": "녹화", "obs_batch": "녹화"}


class _Bridge(QObject):
    job_updated = Signal(object)
    log = Signal(str)
    attention = Signal(str)
    state = Signal(str)
    obs_missing = Signal(str)
    chrome_result = Signal(str)  # 로그인 창 열기 결과 (빈 문자열 = 성공)


class ClickableLabel(QLabel):
    def __init__(self, on_click, **kw):
        super().__init__(**kw)
        self._on_click = on_click

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._on_click()
        super().mouseReleaseEvent(event)


class StorageDialog(QDialog):
    """저장 폴더 설정.

    - 기본 저장 폴더: 모든 프로젝트의 기본 위치 (<기본 저장 폴더>/<프로젝트 이름>/<강의>)
    - 이 프로젝트 폴더: 프로젝트마다 다른 위치를 지정할 수 있다 (<지정 폴더>/<강의>)
    폴더 선택 창에서 새 폴더를 만들 수 있다. 바꾼 위치는 이후 수집하는 영상부터 적용된다.
    """

    BOX = "QLabel{background:#fff1e4;border:1px solid #f0cdb8;border-radius:8px;padding:10px;}"

    def __init__(self, win: "BatchRecordingWindow"):
        super().__init__(win)
        self.win, self.settings = win, win.ctx.settings
        self.setWindowTitle("저장 폴더")
        self.setMinimumWidth(680)
        lay = QVBoxLayout(self)
        lay.setSpacing(12)

        proj = QGroupBox()
        self.proj_box = proj
        p = QVBoxLayout(proj)
        self.proj_path = self._path_label()
        self.proj_note = QLabel(objectName="muted", wordWrap=True)
        p.addWidget(self.proj_path)
        p.addWidget(self.proj_note)
        row = QHBoxLayout()
        self.b_open_project = button("폴더 열기", self._open_project, "primary")
        self.b_change_project = button("다른 위치 지정…", self._change_project)
        self.b_reset_project = button("기본 저장 폴더 사용", self._reset_project)
        for b in (self.b_open_project, self.b_change_project, self.b_reset_project):
            row.addWidget(b)
        row.addStretch()
        p.addLayout(row)
        lay.addWidget(proj)

        base = QGroupBox("기본 저장 폴더 (모든 프로젝트)")
        b = QVBoxLayout(base)
        self.path = self._path_label()
        self.note = QLabel(objectName="muted", wordWrap=True)
        b.addWidget(self.path)
        b.addWidget(self.note)
        row = QHBoxLayout()
        self.b_open = button("폴더 열기", self._open)
        self.b_change = button("다른 폴더 선택…", self._change)
        self.b_default = button("처음 위치로", self._default)
        for btn in (self.b_open, self.b_change, self.b_default):
            row.addWidget(btn)
        row.addStretch()
        b.addLayout(row)
        lay.addWidget(base)

        lay.addWidget(QLabel("폴더 선택 창에서 '새 폴더'로 폴더를 만들 수 있습니다. "
                             "바꾼 위치는 이후 수집하는 영상부터 적용되며, 이미 받은 영상은 옮기지 않습니다.",
                             objectName="muted", wordWrap=True))
        bottom = QHBoxLayout(); bottom.addStretch(); bottom.addWidget(button("닫기", self.accept))
        lay.addLayout(bottom)
        self._show()

    def _path_label(self) -> QLabel:
        label = QLabel(objectName="current")
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        label.setStyleSheet(self.BOX)
        return label

    def _show(self):
        s, w = self.settings, self.win
        running = w._running()
        custom = w._project_custom_folder()
        folder = w._project_folder()
        self.proj_box.setTitle(f"이 프로젝트 폴더  ·  {w.project_name}")
        self.proj_path.setText(str(folder))
        self.proj_note.setText(
            ("직접 지정한 위치입니다. 강의 폴더가 이 폴더 바로 아래에 만들어집니다." if custom else
             "기본 저장 폴더 아래에 프로젝트 이름으로 만들어집니다.")
            + ("" if folder.exists() else "  (아직 없는 폴더 – '폴더 열기'를 누르면 만듭니다)"))
        self.b_reset_project.setVisible(bool(custom))
        self.path.setText(str(s.projects_dir))
        self.note.setText(("처음 위치를 사용 중입니다." if not s.media_dir else f"처음 위치: {s.default_projects_dir}")
                          + ("" if s.projects_dir.exists() else "  (아직 없는 폴더)"))
        self.b_default.setVisible(bool(s.media_dir))
        for btn in (self.b_change, self.b_default, self.b_change_project, self.b_reset_project):
            btn.setEnabled(not running)
            btn.setToolTip("수집 중에는 바꿀 수 없습니다" if running else "")

    def _open_dir(self, path: Path):
        try:
            path.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "저장 폴더", f"폴더를 만들 수 없습니다: {e.strerror or e}\n{path}")
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
        self._show()

    def _pick(self, title: str, start: Path) -> Path | None:
        while not start.exists() and start.parent != start:
            start = start.parent
        path = QFileDialog.getExistingDirectory(self, title, str(start))
        if not path:
            return None
        target = Path(path)
        try:  # 쓰기 가능한지 확인
            probe = target / ".lecture_manager_write_test"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as e:
            QMessageBox.warning(self, "저장 폴더", f"이 폴더에는 저장할 수 없습니다: {e.strerror or e}")
            return None
        return target

    # ---- 이 프로젝트 -------------------------------------------------------
    def _open_project(self):
        self._open_dir(self.win._project_folder())

    def _change_project(self):
        target = self._pick(f"'{self.win.project_name}' 영상을 저장할 폴더 선택 (새 폴더를 만들 수 있습니다)",
                            self.win._project_folder())
        if target:
            self.win._set_project_folder(target)
            self._show()

    def _reset_project(self):
        self.win._set_project_folder(None)
        self._show()

    # ---- 기본 저장 폴더 -----------------------------------------------------
    def _open(self):
        self._open_dir(self.settings.projects_dir)

    def _change(self):
        target = self._pick("모든 프로젝트의 기본 저장 폴더 선택 (새 폴더를 만들 수 있습니다)", self.settings.projects_dir)
        if not target:
            return
        self.settings.media_dir = None if target == self.settings.default_projects_dir else target
        self.settings.save()
        self.win._append_log(f"기본 저장 폴더 변경: {target}")
        self._show()

    def _default(self):
        self.settings.media_dir = None
        self.settings.save()
        self.win._append_log(f"기본 저장 폴더를 처음 위치로: {self.settings.projects_dir}")
        self._show()


class BatchRecordingWindow(QMainWindow):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.batch_id: int | None = ctx.db.latest_batch_id()
        self.runner: BatchRecordingRunner | None = None
        self.thread: threading.Thread | None = None
        # 녹화용 Chrome 은 앱이 켜져 있는 동안 하나를 계속 쓴다 → 로그인한 창 그대로 녹화 (세션 로그인 유지)
        self.chrome = SharedChrome(ctx.make_browser)
        self.bridge = _Bridge()
        self.bridge.job_updated.connect(self._on_job)
        self.bridge.log.connect(self._append_log)
        self.bridge.attention.connect(self._on_attention)
        self.bridge.state.connect(self._on_state)
        self.bridge.obs_missing.connect(self._on_obs_missing)
        self.bridge.chrome_result.connect(self._on_chrome_opened)
        self.setWindowTitle("LectureAI  ·  수집실")
        self.setWindowIcon(application_icon())
        self.resize(1200, 780)
        self.state = "stopped"
        self.project_name = "새 프로젝트"  # 목록이 없을 때 첫 URL 추가 시 이 이름으로 프로젝트 생성
        self.pending_project_folder: Path | None = None  # 목록이 생기기 전에 지정한 프로젝트 폴더
        self._build()
        self._on_state("stopped")

    # ---- layout -----------------------------------------------------
    def _build(self):
        self.setStyleSheet(STYLE)
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        nav = QHBoxLayout()
        nav.setContentsMargins(32, 12, 32, 12)
        logo = QLabel(objectName="appIcon")
        logo.setPixmap(self.windowIcon().pixmap(QSize(36, 36), self.devicePixelRatioF()))
        nav.addWidget(logo)
        nav.addWidget(QLabel("LectureAI", objectName="brand"))
        nav.addSpacing(34)
        self.pages = QStackedWidget()
        self.tabs = []
        for index, title in enumerate(("수집실", "보관함", "작업 기록")):
            tab = button(title, lambda _, i=index: self._navigate(i), "nav")
            tab.setCheckable(True)
            nav.addWidget(tab)
            self.tabs.append(tab)
        self.tabs[0].setChecked(True)
        nav.addStretch()
        self.settings_button = button("설정", self._settings, "nav")
        nav.addWidget(self.settings_button)
        root.addLayout(nav)
        root.addWidget(self.pages, 1)

        studio = QWidget()
        self.pages.addWidget(studio)
        layout = QVBoxLayout(studio)
        layout.setContentsMargins(0, 0, 0, 0)
        banner = SunsetBanner()
        layout.addWidget(banner)
        hero = QVBoxLayout(banner)
        hero.setContentsMargins(36, 18, 0, 18)
        hero.addWidget(QLabel("프로젝트  ✎", objectName="muted"))
        self.heading = ClickableLabel(self._rename_project, objectName="title")
        self.heading.setCursor(Qt.PointingHandCursor)
        self.current = QLabel(objectName="current")
        for label in (self.heading, self.current):
            label.setTextFormat(Qt.PlainText)
            label.setFixedWidth(398)
        hero.addWidget(self.heading)
        self.summary = QLabel()
        hero.addWidget(self.summary)
        self.overall = QProgressBar()
        self.overall.setFixedSize(340, 10)
        self.overall.setTextVisible(False)
        hero.addWidget(self.overall)
        hero.addWidget(self.current)
        self.state_label = QLabel(objectName="state")
        hero.addWidget(self.state_label)
        ctrl = QHBoxLayout()
        self.btn_start = button("▶  연속 수집 시작", self._start, "primary")
        self.btn_pause = button("현재 항목 후 일시정지", self._pause, "primary")
        self.btn_resume = button("재개", self._resume, "primary")
        self.btn_skip = button("건너뛰기", self._skip)
        self.btn_stop = button("중지", self._stop)
        self.btn_restart = button("↻  미완료 다시 시작", self._restart_incomplete)
        self._restart_after_stop = False
        self._requeue_ids: set[int] = set()
        self._delete_ids: set[int] = set()
        for b in (self.btn_start, self.btn_pause, self.btn_resume, self.btn_skip, self.btn_stop, self.btn_restart):
            ctrl.addWidget(b)
        ctrl.addStretch()
        hero.addLayout(ctrl)

        queue = QVBoxLayout()
        queue.setContentsMargins(32, 12, 32, 18)
        layout.addLayout(queue, 1)
        tools = QHBoxLayout()
        self.add_button = button("＋ URL 추가", self._show_input, "outline")
        tools.addWidget(self.add_button)
        self.folder_button = button("📁 저장 폴더", self._storage)
        self.folder_button.setToolTip("영상이 저장되는 폴더를 열거나 바꿉니다")
        tools.addWidget(self.folder_button)
        tools.addStretch()
        tools.addWidget(button("Chrome 로그인", self._chrome_login))
        self.delete_button = button("삭제", self._remove)
        self.delete_button.setToolTip("선택한 강의를 목록에서 지웁니다 (Delete 키). 받은 영상은 보관함에 남습니다.")
        tools.addWidget(self.delete_button)
        self.edit = QPushButton("선택 항목")
        menu = QMenu(self.edit)
        for label, action in (("상세 보기", self._details),
                              ("위로", lambda: self._move(-1)), ("아래로", lambda: self._move(1)),
                              ("예상 길이 설정", self._set_duration), ("취소하고 다시 대기", self._retry),
                              ):
            menu.addAction(label, action)
        self.edit.setMenu(menu)
        tools.addWidget(self.edit)
        queue.addLayout(tools)
        self.table = self._table(COLS, 2)
        self.table.hideColumn(1)
        self.table.hideColumn(7)
        self.table.cellDoubleClicked.connect(lambda *_: self._details())
        self.table.setToolTip("강의를 두 번 클릭하면 URL과 작업 내역을 확인할 수 있습니다.")
        self.table.itemSelectionChanged.connect(self._selection)
        QShortcut(QKeySequence.Delete, self.table, self._remove)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(8, QHeaderView.Stretch)
        for c, width in enumerate((50, 160, 0, 98, 100, 100, 80, 60)):
            if width:
                self.table.setColumnWidth(c, width)
        queue.addWidget(self.table, 1)
        self.empty = QLabel("URL을 추가하거나 작업 기록에서 이전 목록을 열어 주세요.", objectName="muted")
        self.empty.setAlignment(Qt.AlignCenter)
        queue.addWidget(self.empty, 1)
        self._selection()

        self.library = self._table(["프로젝트", "강의 제목", "수집 방식", "크기", "저장 시각"], 1)
        self.history = self._table(["목록", "프로젝트", "완료 / 전체", "생성 시각"], 1)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(2000)
        for table, caption, fn in ((self.library, "보관함", self._open_asset),
                                   (self.history, "작업 기록", self._open_batch)):
            page = QWidget()
            self.pages.addWidget(page)
            body = QVBoxLayout(page)
            body.setContentsMargins(36, 22, 36, 28)
            bar = QHBoxLayout()
            bar.addWidget(QLabel(caption, objectName="title"))
            bar.addStretch()
            bar.addWidget(button("새로고침", self._refresh))
            if table is self.library:
                bar.addWidget(button("폴더 열기", lambda: self._open_asset(folder=True)))
                bar.addWidget(button("영상 열기", fn, "primary"))
            else:
                self.open_button = button("목록 열기", fn, "primary")
                bar.addWidget(self.open_button)
            body.addLayout(bar)
            table.setSelectionMode(QAbstractItemView.SingleSelection)
            table.setColumnWidth(0, 165)
            table.setColumnWidth(table.columnCount() - 1, 208)
            table.cellDoubleClicked.connect(lambda row, col, action=fn: action())
            body.addWidget(table, 2)
            if table is self.history:
                body.addWidget(QLabel("이번 실행 로그", objectName="current"))
                body.addWidget(self.log_view, 1)
        self._build_input()
        self._build_settings()
        self._restore()

    @staticmethod
    def _table(columns, stretch):
        table = QTableWidget(0, len(columns))
        table.setHorizontalHeaderLabels(columns)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(44)
        table.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.Stretch)
        return table

    def _selection(self):
        selected = bool(self.table.selectedIndexes())
        self.edit.setEnabled(selected)
        self.delete_button.setEnabled(selected)

    def _details(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return
        row = rows[0].row()
        details = QMessageBox(self)
        details.setWindowTitle("강의 상세")
        details.setTextFormat(Qt.PlainText)
        details.setTextInteractionFlags(Qt.TextSelectableByMouse)
        details.setText("\n".join(f"{COLS[c]}   {self.table.item(row, c).text()}"
                                  for c in (2, 1, 3, 4, 5, 6, 7, 8)))
        details.exec()

    def _navigate(self, index):
        self.pages.setCurrentIndex(index)
        for i, tab in enumerate(self.tabs):
            tab.setChecked(i == index)
        self._refresh()

    def _refresh(self):
        index = self.pages.currentIndex()
        if not index:
            return
        library = index == 1
        table = self.library if library else self.history
        rows = self.ctx.db.library() if library else self.ctx.db.batch_history()
        table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            if library:
                values = [row["project"], row["title"] or Path(row["path"]).name,
                          "녹화" if row["source_type"] == "obs_recording" else "다운로드",
                          f"{row['size'] / 1048576:.1f} MB"]
            else:
                values = [f"#{row['id']}", row["project"], f"{row['completed']} / {row['total']}"]
            values.append(row["created_at"].replace("T", " "))
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(row.get("path", value))
                table.setItem(i, col, item)
            table.item(i, 0).setData(Qt.UserRole, row.get("path", row["id"]))
        if rows:
            table.selectRow(0)

    def _open_asset(self, checked=False, *, folder=False):
        row = self.library.currentRow()
        if row < 0:
            return
        path = Path(self.library.item(row, 0).data(Qt.UserRole))
        if folder:
            path = path.parent
        if not path.exists() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
            QMessageBox.warning(self, "파일 확인", f"열 수 없습니다.\n{path}")

    def _open_batch(self):
        row = self.history.currentRow()
        if self._running() or row < 0:
            return
        self.batch_id = self.history.item(row, 0).data(Qt.UserRole)
        self._restore()
        self._reload()
        self._navigate(0)

    def _build_input(self):
        self.input_dialog = QDialog(self)
        self.input_dialog.setWindowTitle("URL 추가")
        self.input_dialog.resize(640, 370)
        form = QFormLayout(self.input_dialog)
        self.urls = QPlainTextEdit()
        self.urls.setPlaceholderText("https://example.com/1\nhttps://example.com/2 | 비트 매칭 | 20:30")
        form.addRow(QLabel("한 줄에 하나씩 입력하세요. 제목과 예상 길이는 생략할 수 있습니다."))
        form.addRow(self.urls)
        bar = QHBoxLayout()
        bar.addWidget(button("텍스트 파일 불러오기", self._load_file))
        bar.addStretch()
        bar.addWidget(button("취소", self.input_dialog.reject))
        bar.addWidget(button("목록에 추가", self._add_urls, "primary"))
        form.addRow(bar)

    def _show_input(self):
        self.urls.setFocus()
        self.input_dialog.exec()

    def _build_settings(self):
        self.settings_dialog = QDialog(self)
        self.settings_dialog.setWindowTitle("수집 설정")
        form_layout = QFormLayout(self.settings_dialog)
        form_layout.setSpacing(14)
        self.gap = QDoubleSpinBox(); self.gap.setRange(0, 600); self.gap.setValue(5); self.gap.setSuffix(" 초")
        self.pre = QDoubleSpinBox(); self.pre.setRange(0, 30); self.pre.setValue(2); self.pre.setSuffix(" 초")
        self.post = QDoubleSpinBox(); self.post.setRange(0, 60); self.post.setValue(3); self.post.setSuffix(" 초")
        self.attempts = QSpinBox(); self.attempts.setRange(1, 5); self.attempts.setValue(2)
        self.end = QComboBox()
        self.end.addItem("자동 (영상 종료 감지 → 예상 길이)", EndDetection.AUTO.value)
        self.end.addItem("영상 종료 감지만", EndDetection.VIDEO.value)
        self.end.addItem("예상 길이만", EndDetection.DURATION.value)
        self.fullscreen = QCheckBox("전체화면 재생"); self.fullscreen.setChecked(True)
        self.method = QComboBox()
        self.method.addItem("자동 (공개 영상 다운로드 → 안 되면 녹화)", AcquireMethod.AUTO.value)
        self.method.addItem("다운로드만", AcquireMethod.DOWNLOAD.value)
        self.method.addItem("녹화만", AcquireMethod.RECORD.value)
        form = [("수집 방식", self.method), ("항목 간 대기", self.gap), ("녹화→재생", self.pre), ("재생 종료→녹화 종료", self.post),
                ("최대 시도", self.attempts), ("종료 감지", self.end)]
        for label, widget in form:
            form_layout.addRow(label, widget)
        form_layout.addRow(self.fullscreen)
        form_layout.addRow(button("OBS 연결 도우미…", self._obs_test))
        form_layout.addRow(button("적용", self.settings_dialog.accept, "primary"))

    def _restore(self):
        if self.batch_id is None:
            return
        db = self.ctx.db
        self.project_name = db.get_project(db.get_batch(self.batch_id)["project_id"]).name
        self._apply_options(db.batch_options(self.batch_id))

    def _apply_options(self, opts):
        self.gap.setValue(opts.gap_seconds)
        self.pre.setValue(opts.pre_roll_seconds)
        self.post.setValue(opts.post_roll_seconds)
        self.attempts.setValue(opts.max_attempts)
        self.end.setCurrentIndex(self.end.findData(opts.end_detection.value))
        self.method.setCurrentIndex(self.method.findData(opts.method.value))
        self.fullscreen.setChecked(opts.fullscreen)

    def _settings(self):
        previous = self._options()
        if not self.settings_dialog.exec():
            self._apply_options(previous)
            return
        if self.batch_id:
            opts = self._options()
            self.ctx.db.save_batch_options(self.batch_id, opts)
            for job in self._jobs():
                if job.status in RUNNABLE_STATUSES:
                    self.ctx.db.set_job_adapter(job.id, opts.method.value)
        self._reload()

    # ---- data -------------------------------------------------------
    def _options(self) -> BatchOptions:
        opts = self.ctx.db.batch_options(self.batch_id) if self.batch_id else BatchOptions()
        return replace(opts, gap_seconds=self.gap.value(), pre_roll_seconds=self.pre.value(),
                            post_roll_seconds=self.post.value(), max_attempts=self.attempts.value(),
                            end_detection=EndDetection(self.end.currentData()),
                            method=AcquireMethod(self.method.currentData()),
                            fullscreen=self.fullscreen.isChecked())

    def _ensure_batch(self) -> int:
        if self.batch_id is None:
            project = self.ctx.db.ensure_project(self.project_name.strip() or "Default",
                                                 str(self.ctx.settings.root_path))
            if self.pending_project_folder:
                self.ctx.db.set_project_folder(project.id, str(self.pending_project_folder))
                self.pending_project_folder = None
            self.batch_id = self.ctx.db.create_batch(project.id, "연속 수집", self._options())
        return self.batch_id

    def _jobs(self) -> list[Job]:
        return self.ctx.db.batch_jobs(self.batch_id) if self.batch_id else []

    def _reload(self):
        jobs = self._jobs()
        self.empty.setVisible(not jobs)
        self.table.setVisible(bool(jobs))
        self.table.setRowCount(len(jobs))
        for row, job in enumerate(jobs):
            lec = self.ctx.db.get_lecture(job.lecture_id)
            dur = f"{lec.expected_duration // 60}:{lec.expected_duration % 60:02d}" if lec.expected_duration else ""
            values = [f"{row + 1:02}", lec.url, lec.title, dur or "—"]
            for c, v in enumerate(values):
                item = QTableWidgetItem(v)
                if c == 0:
                    item.setData(Qt.UserRole, job.id)
                self.table.setItem(row, c, item)
            self._fill_status(row, job)
        self._update_overall()

    def _fill_status(self, row: int, job: Job):
        lec = self.ctx.db.get_lecture(job.lecture_id)
        self.table.setItem(row, 2, QTableWidgetItem(lec.title or domain_of(lec.url)))
        self.table.setItem(row, 4, QTableWidgetItem(METHOD_KO.get(job.adapter, job.adapter)))
        status = STATUS_KO[job.status]
        if job.status == JobStatus.RUNNING and job.message in ("녹화 중", "다운로드 중"):
            status = job.message
        self.table.setItem(row, 5, QTableWidgetItem("●  " + status))
        self.table.setItem(row, 6, QTableWidgetItem(f"{job.progress * 100:.0f}%"))
        self.table.setItem(row, 7, QTableWidgetItem(str(job.attempts)))
        self.table.setItem(row, 8, QTableWidgetItem(job.message or job.error or ""))

        color = {JobStatus.RUNNING: "#c4472d", JobStatus.COMPLETED: "#247450",
                 JobStatus.FAILED: "#bd3030"}.get(job.status, "#695e72")
        self.table.item(row, 5).setForeground(QColor(color))
        for col in range(len(COLS)):
            cell = self.table.item(row, col)
            cell.setToolTip(cell.text())
            cell.setBackground(QColor("#ffdfc8" if job.status == JobStatus.RUNNING else "#fff9f1"))
            if col in (0, 3, 4, 5, 6):
                cell.setTextAlignment(Qt.AlignCenter)
            font = cell.font()
            font.setBold(job.status == JobStatus.RUNNING or col == 2)
            cell.setFont(font)

    def _row_of(self, job_id: int) -> int | None:
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it and it.data(Qt.UserRole) == job_id:
                return r
        return None

    def _selected_job_ids(self) -> list[int]:
        rows = sorted({i.row() for i in self.table.selectedIndexes()})
        return [self.table.item(r, 0).data(Qt.UserRole) for r in rows]

    def _update_overall(self):
        jobs = self._jobs()
        done = sum(j.status in TERMINAL_STATUSES for j in jobs)
        completed = sum(j.status == JobStatus.COMPLETED for j in jobs)
        active = next((j for j in jobs if j.status == JobStatus.RUNNING), None)
        pending = next((j for j in jobs if j.status in RUNNABLE_STATUSES), None)
        self.btn_start.setEnabled(bool(pending) and self.state == "stopped")
        if self.state == "stopped":
            self.btn_restart.setVisible(any(j.status in INCOMPLETE_STATUSES for j in jobs))
        else:
            self.btn_restart.setVisible(True)
        self.btn_skip.setEnabled(bool(active) and self.state == "running")
        self.overall.setMaximum(max(1, len(jobs)))
        self.overall.setValue(done)
        self.summary.setText(f"전체 {len(jobs)}강   ·   처리 {done}   ·   완료 {completed}   ·   "
                             f"{METHOD_KO[self.method.currentData()]}")
        self._shorten(self.heading, self.project_name.strip() or "Default")
        current = active or pending
        if current:
            lec = self.ctx.db.get_lecture(current.lecture_id)
            self._shorten(self.current, f"{current.position + 1:02}   {lec.title or domain_of(lec.url)}")
        else:
            self.current.setText("목록 처리 종료" if jobs else "첫 강의 URL을 추가해 주세요")
        state = {"running": "수집 중", "paused": "일시정지", "pausing": "일시정지 대기",
                 "stopped": "시작 대기" if pending else "대기"}.get(self.state, self.state)
        if active:
            state += f"   ·   {active.message or '진행 중'}   {active.progress:.0%}"
        elif self.state == "paused" and pending and pending.message:
            state += "   ·   " + pending.message
        elif jobs and not pending and self.state == "stopped":
            state = "모두 완료" if completed == len(jobs) else "'미완료 다시 시작'으로 남은 항목을 다시 수집할 수 있습니다"
        self._shorten(self.state_label, state)

    @staticmethod
    def _shorten(label, text):
        label.setToolTip(text + ("\n클릭해서 프로젝트 이름 변경" if isinstance(label, ClickableLabel) else ""))
        label.setText(label.fontMetrics().elidedText(text, Qt.ElideRight, 390))

    # ---- actions ----------------------------------------------------

    def _add_urls(self, text: str | None = None):
        text = text if isinstance(text, str) else self.urls.toPlainText()
        existing = {self.ctx.db.get_lecture(j.lecture_id).url for j in self._jobs()}
        res = parse_url_list(text, existing)
        if res.items:
            self.ctx.db.add_batch_items(self._ensure_batch(), res.items)
            self.urls.clear()
            self.input_dialog.accept()
        notes = res.errors + [f"중복 제외: {d}" for d in res.duplicates]
        self._append_log(f"{len(res.items)}개 추가")
        if notes:
            QMessageBox.information(self, "URL 추가 결과", "\n".join(notes))
        self._reload()

    def _load_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "URL 목록", "", "Text (*.txt *.csv *.tsv);;All (*)")
        if path:
            try:
                self.urls.appendPlainText(Path(path).read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeError) as error:
                QMessageBox.warning(self, "파일 확인", str(error))

    def _move(self, delta: int):
        ids = self._selected_job_ids()
        if len(ids) == 1:
            self.ctx.db.move_job(ids[0], delta)
            self._reload()
            row = self._row_of(ids[0])
            if row is not None:
                self.table.selectRow(row)

    def _remove(self):
        """선택 항목을 목록에서 삭제. 진행 중인 항목은 취소한 뒤 삭제한다. 받은 영상 파일·보관함 기록은 남긴다."""
        ids = self._selected_job_ids()
        if not ids:
            return
        if QMessageBox.question(
                self, "목록에서 삭제",
                f"선택한 {len(ids)}개 항목을 목록에서 삭제할까요?\n"
                "(진행 중인 항목은 취소됩니다. 이미 받은 영상은 보관함에 그대로 남습니다)") != QMessageBox.Yes:
            return
        for jid in ids:
            if self.runner and self._running() and self.runner.current_job_id == jid:
                self._delete_ids.add(jid)  # 취소 처리되면 _on_job 에서 삭제
                self._requeue_ids.discard(jid)
                self.runner.skip_current()
            else:
                self.ctx.db.remove_job(jid)
        self._reload()

    def _retry(self):
        """선택 항목을 처음 상태로 되돌린다. 진행 중인 항목은 취소한 뒤 대기열에 다시 넣는다."""
        for jid in self._selected_job_ids():
            job = self.ctx.db.get_job(jid)
            if job.status == JobStatus.COMPLETED:
                continue
            if job.status == JobStatus.RUNNING and self.runner and self.runner.current_job_id == jid:
                self._requeue_ids.add(jid)  # 취소 처리되면 _on_job 에서 다시 대기로
                self.runner.skip_current()
                self._append_log(f"{job.position + 1:02}번 항목을 취소하고 다시 대기시킵니다")
            elif job.status != JobStatus.RUNNING:
                self.ctx.db.reset_job(jid)
        self._reload()

    def _incomplete_jobs(self) -> list[Job]:
        return [j for j in self._jobs() if j.status in INCOMPLETE_STATUSES]

    def _restart_incomplete(self):
        """미완료(실패·취소·건너뜀·중단) 항목을 처음부터 다시 수집. 수집 중이면 먼저 취소한다."""
        if self._running():
            if QMessageBox.question(
                    self, "취소 후 다시 시작",
                    "진행 중인 항목을 취소하고, 완료되지 않은 항목을 모두 처음부터 다시 시작할까요?\n"
                    "(완료된 항목은 그대로 둡니다)") != QMessageBox.Yes:
                return
            self._restart_after_stop = True
            self.btn_restart.setEnabled(False)
            self.runner.cancel()  # 'stopped' 신호가 오면 _on_state 에서 다시 시작
            return
        incomplete = self._incomplete_jobs()
        if not incomplete:
            return
        if QMessageBox.question(
                self, "미완료 다시 시작",
                f"완료되지 않은 {len(incomplete)}개 항목을 처음부터 다시 시작할까요?\n"
                "(완료된 항목은 그대로 둡니다. DRM 보호 영상은 다시 건너뜁니다)"
        ) != QMessageBox.Yes:
            return
        self._reset_and_start()

    def _reset_and_start(self):
        for job in self._incomplete_jobs():
            self.ctx.db.reset_job(job.id)
        self._append_log("미완료 항목을 다시 대기시키고 수집을 시작합니다")
        self._reload()
        self._start()

    def _set_duration(self):
        ids = self._selected_job_ids()
        if not ids:
            return
        text, ok = QInputDialog.getText(self, "예상 길이", "분 또는 mm:ss / h:mm:ss")
        if not ok:
            return
        try:
            sec = parse_duration(text)
        except ValueError as e:
            QMessageBox.warning(self, "형식 오류", str(e)); return
        for jid in ids:
            self.ctx.db.update_lecture_duration(self.ctx.db.get_job(jid).lecture_id, sec)
        self._reload()

    def _project_custom_folder(self) -> str | None:
        if self.batch_id is None:
            return str(self.pending_project_folder) if self.pending_project_folder else None
        return self.ctx.db.get_project(self.ctx.db.get_batch(self.batch_id)["project_id"]).media_folder

    def _project_folder(self, name: str | None = None) -> Path:
        return project_dir(self.ctx.settings.projects_dir, name or self.project_name, self._project_custom_folder())

    def _set_project_folder(self, folder: Path | None):
        if self.batch_id is None:
            self.pending_project_folder = folder
        else:
            project_id = self.ctx.db.get_batch(self.batch_id)["project_id"]
            self.ctx.db.set_project_folder(project_id, str(folder) if folder else None)
        self._append_log(f"'{self.project_name}' 저장 위치: {self._project_folder()}")

    def _rename_project(self):
        if self._running():
            QMessageBox.information(self, "프로젝트 이름", "수집 중에는 이름을 바꿀 수 없습니다. 중지한 뒤 다시 시도하세요.")
            return
        old = self.project_name
        new, ok = QInputDialog.getText(self, "프로젝트 이름", "새 프로젝트 이름", QLineEdit.Normal, old)
        new = new.strip() if ok else ""
        if not new or new == old:
            return
        if self.batch_id is None:  # 아직 목록이 없으면 이름만 바꿔 둔다
            self.project_name = new
            self._update_overall()
            return
        project_id = self.ctx.db.get_batch(self.batch_id)["project_id"]
        try:
            self.ctx.db.rename_project(project_id, new)
        except ValueError as e:
            QMessageBox.warning(self, "프로젝트 이름", str(e))
            return
        self.project_name = new
        # 이미 저장된 영상 폴더도 새 이름으로 옮긴다 (같은 이름 폴더가 있거나 사용 중이면 그대로 둔다)
        src, dst = self._project_folder(old), self._project_folder(new)
        note = ""
        if src.exists() and src != dst:
            if dst.exists():
                note = f"\n\n'{dst.name}' 폴더가 이미 있어 기존 영상은 '{src.name}' 폴더에 그대로 둡니다."
            else:
                try:
                    src.rename(dst)
                    self.ctx.db.move_asset_paths(str(src), str(dst))
                    note = f"\n\n저장 폴더 이름도 '{dst.name}'(으)로 바꿨습니다."
                except OSError as e:
                    note = f"\n\n폴더 이름은 바꾸지 못했습니다 (파일이 열려 있을 수 있음): {e.strerror or e}"
        self._append_log(f"프로젝트 이름 변경: {old} → {new}")
        self._update_overall()
        self._refresh()
        if note:
            QMessageBox.information(self, "프로젝트 이름", f"'{new}'(으)로 바꿨습니다.{note}")

    def _storage(self):
        StorageDialog(self).exec()

    def _obs_test(self):
        ObsSetupDialog(self.ctx, self).exec()

    def _chrome_login(self):
        """녹화용 Chrome 프로필을 열어 사용자가 직접 로그인하게 한다 (한 번 로그인하면 유지)."""
        if self._running():
            QMessageBox.information(self, "Chrome 로그인", "수집 중에는 열려 있는 녹화용 Chrome 창에서 바로 로그인하세요.")
            return
        # 녹화가 필요할 수 있는 사이트마다 첫 강의 주소를 연다 (로그인 페이지로 자연스럽게 이동)
        first_by_domain: dict[str, str] = {}
        for j in self._jobs():
            url = self.ctx.db.get_lecture(j.lecture_id).url
            first_by_domain.setdefault(domain_of(url), url)
        urls = list(first_by_domain.values())[:8]
        if QMessageBox.information(
                self, "Chrome 로그인",
                "녹화용 Chrome 창을 엽니다.\n\n"
                "평소 쓰는 Chrome은 보안 정책(Chrome 136 이상)상 프로그램이 제어할 수 없어서, "
                "녹화는 이 앱 전용 Chrome으로 합니다.\n"
                "열린 창에서 강의 사이트에 직접 로그인하세요.\n"
                "로그인한 뒤 창을 닫지 말고 그대로 두면(최소화 가능) 그 창으로 녹화합니다.\n"
                "'로그인 상태 유지'를 체크하면 창이나 앱을 닫아도 로그인이 남습니다.\n\n"
                "(이 앱은 비밀번호나 쿠키를 읽거나 저장하지 않습니다)",
                QMessageBox.Ok | QMessageBox.Cancel) != QMessageBox.Ok:
            return
        self._append_log("녹화용 Chrome 창을 여는 중…")
        future = self.chrome.open_for_login(urls)
        future.add_done_callback(lambda f: self.bridge.chrome_result.emit(
            "" if f.exception() is None else str(f.exception())))

    def _on_chrome_opened(self, error: str):
        if error:
            QMessageBox.warning(self, "Chrome 로그인", error)
            return
        self._append_log("녹화용 Chrome 창을 열었습니다. 로그인한 뒤 창을 닫지 말고 그대로 두세요.")

    # ---- run control ------------------------------------------------
    def _running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def _start(self):
        if self._running() or not self._jobs():
            return
        jobs = self._jobs()
        opts = self._options()
        if opts.method == AcquireMethod.RECORD and not self._obs_ready_or_skip():
            return
        self.ctx.db.save_batch_options(self.batch_id, opts)
        for j in jobs:
            if j.status in RUNNABLE_STATUSES:
                self.ctx.db.set_job_adapter(j.id, opts.method.value)
        self._reload()
        b = self.bridge
        cb = BatchCallbacks(on_job_update=b.job_updated.emit, on_log=b.log.emit,
                            on_attention=b.attention.emit, on_state=b.state.emit,
                            on_obs_missing=b.obs_missing.emit)
        self.runner = BatchRecordingRunner(self.ctx.db, self.ctx.settings, self.batch_id,
                                           self.ctx.make_recorder, self.chrome.controller, cb,
                                           obs_connector=self.ctx.connect_obs)
        self.thread = threading.Thread(target=self.runner.run, name="batch-recording", daemon=True)
        self._on_state("running")
        self.thread.start()

    def _pause(self):
        if self.runner:
            self.runner.request_pause(); self._on_state("pausing")

    def _resume(self):
        if self.runner and self._running():
            self.runner.resume()
            self._on_state("running")

    def _skip(self):
        if self.runner:
            self.runner.skip_current()

    def _stop(self):
        if self.runner and QMessageBox.question(self, "중지", "현재 작업을 취소하고 중지할까요? 남은 항목은 보존됩니다.") \
                == QMessageBox.Yes:
            self.runner.cancel()

    # ---- signals ----------------------------------------------------
    def _on_job(self, job: Job):
        row = self._row_of(job.id)
        if row is None:
            self._reload(); return
        if job.status == JobStatus.RUNNING and self.table.item(row, 6).text() == "0%":
            self.table.scrollToItem(self.table.item(row, 2))
        if job.id in self._delete_ids and job.status in TERMINAL_STATUSES:
            self._delete_ids.discard(job.id)
            self.ctx.db.remove_job(job.id)
            self._reload()
            return
        if job.id in self._requeue_ids and job.status in TERMINAL_STATUSES:
            self._requeue_ids.discard(job.id)
            self.ctx.db.reset_job(job.id)
            job = self.ctx.db.get_job(job.id)
        self._fill_status(row, job)
        self._update_overall()
        if job.status in TERMINAL_STATUSES:
            self._refresh()

    def _append_log(self, msg: str):
        self.log_view.appendPlainText(msg)

    def _obs_installed(self) -> bool:
        s = self.ctx.settings
        if s.obs_host.strip().lower() not in LOCAL_HOSTS:
            return True  # 다른 PC 의 OBS 는 여기서 설치 여부를 알 수 없다
        return find_obs(s.obs_path) is not None or is_obs_running()

    def _obs_ready_or_skip(self) -> bool:
        """'녹화만' 으로 시작할 때 OBS 가 없으면 먼저 설치를 안내한다. 계속 진행하면 True."""
        if self._obs_installed():
            return True
        box = QMessageBox(QMessageBox.Warning, "OBS 설치 필요",
                          "이 PC에 OBS가 설치되어 있지 않습니다.\n"
                          "강의를 녹화하려면 무료 녹화 프로그램 OBS Studio가 필요합니다.\n\n"
                          "설치 안내를 열어 설치한 뒤 다시 시작하세요.", parent=self)
        guide = box.addButton("설치 안내 열기", QMessageBox.AcceptRole)
        box.addButton("취소", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is guide:
            self._obs_test()
        return False

    def _on_obs_missing(self, msg: str):
        """녹화가 필요한 강의를 만났는데 OBS 가 없을 때 (다운로드 항목은 계속 진행)."""
        self.raise_(); self.activateWindow()
        box = QMessageBox(QMessageBox.Warning, "OBS 설치 필요",
                          "로그인이 필요한 강의는 화면을 녹화해야 하는데, 이 PC에 OBS가 설치되어 있지 않습니다.\n\n"
                          "녹화가 필요한 강의는 '실패'로 표시하고, 공개 영상 다운로드는 계속합니다.\n"
                          "OBS를 설치한 뒤 '미완료 다시 시작'을 누르면 녹화합니다.", parent=self)
        guide = box.addButton("설치 안내 열기", QMessageBox.AcceptRole)
        box.addButton("나중에", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is guide:
            self._obs_test()

    def _on_attention(self, msg: str):
        self.raise_(); self.activateWindow()
        QMessageBox.warning(self, "확인 필요", msg)

    def _on_state(self, state: str):
        running = state in ("running", "paused", "pausing")
        self.state = state
        for widget in (self.settings_button, self.open_button):
            widget.setEnabled(not running)
        self.btn_start.setVisible(not running)
        self.btn_skip.setVisible(running)
        self.btn_stop.setVisible(running)
        self.btn_pause.setVisible(state == "running")
        self.btn_resume.setVisible(state in ("paused", "pausing"))
        self.btn_pause.setEnabled(state == "running")
        self.btn_resume.setEnabled(state in ("paused", "pausing"))
        self.btn_skip.setEnabled(state == "running")
        self.btn_stop.setEnabled(running)
        self.btn_restart.setText("↻  취소 후 다시 시작" if running else "↻  미완료 다시 시작")
        self.btn_restart.setEnabled(not self._restart_after_stop)
        if state == "stopped":
            self._requeue_ids.clear()
            for jid in list(self._delete_ids):  # 취소 신호보다 먼저 멈춘 경우
                self.ctx.db.remove_job(jid)
            self._delete_ids.clear()
            self._reload()
            self._refresh()
            if self._restart_after_stop:
                self._restart_after_stop = False
                self.btn_restart.setEnabled(True)
                if self.thread is not None:
                    self.thread.join(10)  # 'stopped' 직후 스레드가 정리될 때까지
                self._reset_and_start()
        else:
            self._update_overall()

    def closeEvent(self, event):
        if self._running():
            if QMessageBox.question(self, "종료", "수집이 진행 중입니다. 중지하고 종료할까요?") != QMessageBox.Yes:
                event.ignore(); return
            self.runner.cancel()
            self.thread.join(15)
        try:
            self.chrome.shutdown()  # 녹화용 Chrome 도 함께 닫는다
        except Exception:
            pass
        event.accept()
