"""연속 수집 화면 (PySide6) – 공개 URL 은 자동 다운로드, 인증이 필요한 URL 은 녹화.

URL 여러 개 붙여넣기/파일 불러오기 → 목록 편집(순서·삭제·재시도) → 시작/일시정지/재개/건너뛰기/중지.
수집 실행은 별도 스레드에서 돌고, 상태는 Qt 시그널로 UI 에 전달되어 화면이 멈추지 않는다.
"""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QMainWindow,
    QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, QSplitter, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from lecture_manager.acquisition.obs_capture import ObsUnavailableError
from lecture_manager.app_context import AppContext
from lecture_manager.domain.models import AcquireMethod, BatchOptions, EndDetection, Job, JobStatus
from lecture_manager.queue.batch_recording import BatchCallbacks, BatchRecordingRunner
from lecture_manager.queue.url_list import parse_duration, parse_url_list
from lecture_manager.storage.db import domain_of

STATUS_KO = {
    JobStatus.PENDING: "대기", JobStatus.RUNNING: "진행 중", JobStatus.PAUSED: "일시정지",
    JobStatus.COMPLETED: "완료", JobStatus.FAILED: "실패", JobStatus.CANCELLED: "취소",
    JobStatus.INTERRUPTED: "중단됨", JobStatus.SKIPPED: "건너뜀",
}
COLS = ["#", "URL", "제목", "예상 길이", "방식", "상태", "진행률", "시도", "메시지"]
METHOD_KO = {"auto": "자동", "download": "다운로드", "record": "녹화", "obs_batch": "녹화"}


class _Bridge(QObject):
    job_updated = Signal(object)
    log = Signal(str)
    attention = Signal(str)
    state = Signal(str)


class PolicyDialog(QDialog):
    """사이트별 다운로드·녹화 허용 확인. 사용자가 근거를 남기고 직접 확인해야 해당 방식이 활성화된다."""

    def __init__(self, ctx: AppContext, domains: list[str], parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("사이트 허용 관리")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(
            "다운로드: 플랫폼 약관이 허용하거나 본인/권리자 허락을 받은 공개 영상만 받습니다 "
            "(Creative Commons 영상은 자동 허용).\n"
            "녹화: 플랫폼 약관 또는 권리자가 화면 녹화를 허용한 사이트만 녹화합니다.\n"
            "허용 근거를 기록하세요. DRM·로그인·다운로드 제한은 우회하지 않습니다."))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["도메인", "다운로드", "녹화", "확인 시각", "근거"])
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        self.domain = QComboBox(); self.domain.setEditable(True); self.domain.addItems(domains)
        self.note = QLineEdit(); self.note.setPlaceholderText("허용 근거 (약관 조항, 허가 메일, 본인 채널 등)")
        row.addWidget(self.domain); row.addWidget(self.note, 1)
        for text, kw in (("다운로드 허용", {"download": True}), ("다운로드 불가", {"download": False}),
                         ("녹화 허용", {"record": True}), ("녹화 불가", {"record": False})):
            b = QPushButton(text); b.clicked.connect(lambda _=False, kw=kw: self._set(**kw)); row.addWidget(b)
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Close); bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.resize(900, 380)
        self._reload()

    def _reload(self):
        rows = self.ctx.db.recording_policies()
        self.table.setRowCount(len(rows))
        label = {None: "미확인", 0: "불가", 1: "허용"}
        for i, r in enumerate(rows):
            values = [r["domain"], label[r["download_allowed"]], label[r["allowed"]], r["confirmed_at"], r["note"]]
            for c, v in enumerate(values):
                self.table.setItem(i, c, QTableWidgetItem(v))

    def _set(self, record: bool | None = None, download: bool | None = None):
        d = self.domain.currentText().strip().lower()
        if not d:
            return
        allowing = bool(record or download)
        if allowing and not self.note.text().strip():
            QMessageBox.warning(self, "근거 필요", "허용 근거를 입력하세요.")
            return
        what = "영상 다운로드" if download else "화면 녹화"
        if allowing and QMessageBox.question(
                self, "허용 확인", f"{d} 의 약관 또는 권리자가 {what}를 허용했음을 확인했습니까?") != QMessageBox.Yes:
            return
        self.ctx.db.set_site_policy(d, record=record, download=download, note=self.note.text().strip() or None)
        self._reload()


class BatchRecordingWindow(QMainWindow):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.batch_id: int | None = ctx.db.latest_batch_id()
        self.runner: BatchRecordingRunner | None = None
        self.thread: threading.Thread | None = None
        self.bridge = _Bridge()
        self.bridge.job_updated.connect(self._on_job)
        self.bridge.log.connect(self._append_log)
        self.bridge.attention.connect(self._on_attention)
        self.bridge.state.connect(self._on_state)
        self.setWindowTitle("AI Lecture Manager – 연속 수집")
        self.resize(1200, 780)
        self._build()
        self._reload()
        self._on_state("stopped")

    # ---- layout -----------------------------------------------------
    def _build(self):
        central = QWidget(); root = QVBoxLayout(central)

        top = QHBoxLayout()
        self.project = QLineEdit("Default"); self.project.setPlaceholderText("프로젝트")
        self.course = QLineEdit(); self.course.setPlaceholderText("과정명 (폴더명, 비우면 프로젝트명)")
        new_batch = QPushButton("새 목록"); new_batch.clicked.connect(self._new_batch)
        policy = QPushButton("사이트 허용 관리"); policy.clicked.connect(self._policy)
        obs = QPushButton("OBS 연결 테스트"); obs.clicked.connect(self._obs_test)
        for w in (QLabel("프로젝트"), self.project, QLabel("과정"), self.course, new_batch, policy, obs):
            top.addWidget(w)
        root.addLayout(top)

        split = QSplitter(Qt.Vertical)
        # 입력
        inp = QGroupBox("URL 추가 – 한 줄에 하나 (선택: URL | 제목 | 예상 길이(분 또는 mm:ss))")
        il = QVBoxLayout(inp)
        self.urls = QPlainTextEdit()
        self.urls.setPlaceholderText("https://training.example.com/lecture/1\n"
                                     "https://training.example.com/lecture/2 | 2강 비트매칭 | 20:30")
        il.addWidget(self.urls)
        ib = QHBoxLayout()
        add = QPushButton("목록에 추가"); add.clicked.connect(self._add_urls)
        load = QPushButton("텍스트 파일 불러오기…"); load.clicked.connect(self._load_file)
        ib.addWidget(add); ib.addWidget(load); ib.addStretch()
        il.addLayout(ib)
        split.addWidget(inp)

        # 대기열
        qbox = QGroupBox("수집 대기열"); ql = QVBoxLayout(qbox)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        h = self.table.horizontalHeader()
        h.setSectionResizeMode(1, QHeaderView.Stretch); h.setSectionResizeMode(8, QHeaderView.Stretch)
        ql.addWidget(self.table)
        eb = QHBoxLayout()
        for text, fn in (("▲ 위로", lambda: self._move(-1)), ("▼ 아래로", lambda: self._move(1)),
                         ("삭제", self._remove), ("다시 대기로", self._retry), ("예상 길이 설정", self._set_duration)):
            b = QPushButton(text); b.clicked.connect(fn); eb.addWidget(b)
        eb.addStretch()
        ql.addLayout(eb)
        split.addWidget(qbox)

        # 로그
        self.log_view = QPlainTextEdit(); self.log_view.setReadOnly(True)
        split.addWidget(self.log_view)
        split.setSizes([150, 420, 160])
        root.addWidget(split, 1)

        # 옵션 + 제어
        opt = QGroupBox("수집 옵션"); of = QHBoxLayout(opt)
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
        for label, w in form:
            of.addWidget(QLabel(label)); of.addWidget(w)
        of.addWidget(self.fullscreen)
        root.addWidget(opt)

        ctrl = QHBoxLayout()
        self.btn_start = QPushButton("▶ 연속 수집 시작"); self.btn_start.clicked.connect(self._start)
        self.btn_pause = QPushButton("⏸ 일시정지 (현재 항목 후)"); self.btn_pause.clicked.connect(self._pause)
        self.btn_resume = QPushButton("⏯ 재개"); self.btn_resume.clicked.connect(self._resume)
        self.btn_skip = QPushButton("⏭ 현재 항목 건너뛰기"); self.btn_skip.clicked.connect(self._skip)
        self.btn_stop = QPushButton("⏹ 중지 (남은 항목 보존)"); self.btn_stop.clicked.connect(self._stop)
        self.overall = QProgressBar()
        self.state_label = QLabel()
        for w in (self.btn_start, self.btn_pause, self.btn_resume, self.btn_skip, self.btn_stop):
            ctrl.addWidget(w)
        ctrl.addWidget(self.overall, 1); ctrl.addWidget(self.state_label)
        root.addLayout(ctrl)
        self.setCentralWidget(central)

    # ---- data -------------------------------------------------------
    def _options(self) -> BatchOptions:
        return BatchOptions(gap_seconds=self.gap.value(), pre_roll_seconds=self.pre.value(),
                            post_roll_seconds=self.post.value(), max_attempts=self.attempts.value(),
                            end_detection=EndDetection(self.end.currentData()),
                            method=AcquireMethod(self.method.currentData()),
                            fullscreen=self.fullscreen.isChecked())

    def _ensure_batch(self) -> int:
        if self.batch_id is None:
            project = self.ctx.db.ensure_project(self.project.text().strip() or "Default",
                                                 str(self.ctx.settings.root_path))
            self.batch_id = self.ctx.db.create_batch(project.id, "연속 수집", self._options())
        return self.batch_id

    def _jobs(self) -> list[Job]:
        return self.ctx.db.batch_jobs(self.batch_id) if self.batch_id else []

    def _reload(self):
        jobs = self._jobs()
        self.table.setRowCount(len(jobs))
        for row, job in enumerate(jobs):
            lec = self.ctx.db.get_lecture(job.lecture_id)
            dur = f"{lec.expected_duration // 60}:{lec.expected_duration % 60:02d}" if lec.expected_duration else ""
            values = [str(row + 1), lec.url, lec.title, dur]
            for c, v in enumerate(values):
                item = QTableWidgetItem(v)
                if c == 0:
                    item.setData(Qt.UserRole, job.id)
                self.table.setItem(row, c, item)
            self._fill_status(row, job)
        self._update_overall()

    def _fill_status(self, row: int, job: Job):
        lec = self.ctx.db.get_lecture(job.lecture_id)
        self.table.setItem(row, 2, QTableWidgetItem(lec.title))
        self.table.setItem(row, 4, QTableWidgetItem(METHOD_KO.get(job.adapter, job.adapter)))
        self.table.setItem(row, 5, QTableWidgetItem(STATUS_KO[job.status]))
        self.table.setItem(row, 6, QTableWidgetItem(f"{job.progress * 100:.0f}%"))
        self.table.setItem(row, 7, QTableWidgetItem(str(job.attempts)))
        self.table.setItem(row, 8, QTableWidgetItem(job.message or job.error or ""))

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
        done = sum(j.status in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.SKIPPED) for j in jobs)
        self.overall.setMaximum(max(1, len(jobs))); self.overall.setValue(done)
        self.overall.setFormat(f"{done}/{len(jobs)} 처리")

    # ---- actions ----------------------------------------------------
    def _new_batch(self):
        if self._running():
            return
        self.batch_id = None
        self._reload()

    def _add_urls(self, text: str | None = None):
        text = text if isinstance(text, str) else self.urls.toPlainText()
        existing = {self.ctx.db.get_lecture(j.lecture_id).url for j in self._jobs()}
        res = parse_url_list(text, existing)
        if res.items:
            self.ctx.db.add_batch_items(self._ensure_batch(), res.items, course=self.course.text().strip())
            self.urls.clear()
        notes = res.errors + [f"중복 제외: {d}" for d in res.duplicates]
        unconfirmed = sorted({domain_of(i.url) for i in res.items if not self._any_allowed(i.url)})
        if unconfirmed:
            notes.append("다운로드·녹화 허용 미확인 사이트: " + ", ".join(unconfirmed)
                         + "\n(Creative Commons 공개 영상은 자동 다운로드, 그 외는 건너뜀 → '사이트 허용 관리')")
        self._append_log(f"{len(res.items)}개 추가")
        if notes:
            QMessageBox.information(self, "URL 추가 결과", "\n".join(notes))
        self._reload()

    def _load_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "URL 목록", "", "Text (*.txt *.csv *.tsv);;All (*)")
        if path:
            with open(path, encoding="utf-8-sig") as f:
                self._add_urls(f.read())

    def _move(self, delta: int):
        ids = self._selected_job_ids()
        if len(ids) == 1:
            self.ctx.db.move_job(ids[0], delta)
            self._reload()
            row = self._row_of(ids[0])
            if row is not None:
                self.table.selectRow(row)

    def _remove(self):
        for jid in self._selected_job_ids():
            if self.runner and self.runner.current_job_id == jid:
                continue
            self.ctx.db.remove_job(jid)
        self._reload()

    def _retry(self):
        for jid in self._selected_job_ids():
            if self.ctx.db.get_job(jid).status != JobStatus.RUNNING:
                self.ctx.db.reset_job(jid)
        self._reload()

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

    def _any_allowed(self, url: str) -> bool:
        return self.ctx.db.is_recording_allowed(url) or self.ctx.db.is_download_allowed(url)

    def _policy(self):
        domains = sorted({domain_of(self.ctx.db.get_lecture(j.lecture_id).url) for j in self._jobs()})
        PolicyDialog(self.ctx, domains, self).exec()

    def _obs_test(self):
        rec = self.ctx.make_recorder()
        try:
            QMessageBox.information(self, "OBS", rec.connect())
        except ObsUnavailableError as e:
            QMessageBox.warning(self, "OBS", str(e))
        finally:
            rec.disconnect()

    # ---- run control ------------------------------------------------
    def _running(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def _start(self):
        if self._running() or not self._jobs():
            return
        jobs = self._jobs()
        blocked = [j for j in jobs if j.status in (JobStatus.PENDING, JobStatus.INTERRUPTED)
                   and not self._any_allowed(self.ctx.db.get_lecture(j.lecture_id).url)]
        if blocked and QMessageBox.question(
                self, "허용 미확인", f"{len(blocked)}개 항목은 다운로드·녹화 허용이 확인되지 않았습니다.\n"
                         "(Creative Commons 영상만 다운로드되고 나머지는 건너뜁니다) 계속할까요?"
        ) != QMessageBox.Yes:
            return
        opts = self._options()
        self.ctx.db.save_batch_options(self.batch_id, opts)
        for j in jobs:
            if j.status in (JobStatus.PENDING, JobStatus.INTERRUPTED):
                self.ctx.db.set_job_adapter(j.id, opts.method.value)
        self._reload()
        b = self.bridge
        cb = BatchCallbacks(on_job_update=b.job_updated.emit, on_log=b.log.emit,
                            on_attention=b.attention.emit, on_state=b.state.emit)
        self.runner = BatchRecordingRunner(self.ctx.db, self.ctx.settings, self.batch_id,
                                           self.ctx.make_recorder, self.ctx.make_browser, cb)
        self.thread = threading.Thread(target=self.runner.run, name="batch-recording", daemon=True)
        self.thread.start()

    def _pause(self):
        if self.runner:
            self.runner.request_pause(); self._on_state("pausing")

    def _resume(self):
        if self.runner and self._running():
            self.runner.resume()

    def _skip(self):
        if self.runner:
            self.runner.skip_current()

    def _stop(self):
        if self.runner and QMessageBox.question(self, "중지", "현재 녹화를 취소하고 중지할까요? 남은 항목은 보존됩니다.") \
                == QMessageBox.Yes:
            self.runner.cancel()

    # ---- signals ----------------------------------------------------
    def _on_job(self, job: Job):
        row = self._row_of(job.id)
        if row is None:
            self._reload(); return
        self._fill_status(row, job)
        self._update_overall()

    def _append_log(self, msg: str):
        self.log_view.appendPlainText(msg)

    def _on_attention(self, msg: str):
        self.raise_(); self.activateWindow()
        QMessageBox.warning(self, "확인 필요", msg)

    def _on_state(self, state: str):
        running = state in ("running", "paused", "pausing")
        self.btn_start.setEnabled(not running)
        self.btn_pause.setEnabled(state == "running")
        self.btn_resume.setEnabled(state in ("paused", "pausing"))
        self.btn_skip.setEnabled(state == "running")
        self.btn_stop.setEnabled(running)
        self.state_label.setText({"running": "실행 중", "paused": "일시정지", "pausing": "일시정지 대기",
                                  "stopped": "정지"}.get(state, state))
        if state == "stopped":
            self._reload()

    def closeEvent(self, event):
        if self._running():
            if QMessageBox.question(self, "종료", "녹화가 진행 중입니다. 중지하고 종료할까요?") != QMessageBox.Yes:
                event.ignore(); return
            self.runner.cancel()
            self.thread.join(15)
        event.accept()
