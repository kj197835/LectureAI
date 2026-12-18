"""OBS 연결 도우미: 설치 확인 → 실행 → 원격 제어(WebSocket) → 연결 → 장면 확인을 단계별로 안내한다."""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QSpinBox, QVBoxLayout, QWidget,
)

from lecture_manager.acquisition import obs_setup as S
from lecture_manager.acquisition.obs_capture import RECORDING_SCENE, ObsUnavailableError
from lecture_manager.app_context import AppContext
from lecture_manager.config import set_obs_password
from lecture_manager.platform_utils import IS_MAC, IS_WINDOWS, credential_store_name
from lecture_manager.ui.sunset import button

ICON = {True: '<span style="color:#2e8b57">✔</span>', False: '<span style="color:#c84332">✘</span>',
        None: '<span style="color:#b9a9a0">–</span>'}


class _Signals(QObject):
    done = Signal(object)


class ObsSetupDialog(QDialog):
    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("OBS 연결 도우미")
        self.setMinimumWidth(640)
        self._busy = False
        self._poll_left = 0
        self.signals = _Signals()
        self.signals.done.connect(self._show)

        lay = QVBoxLayout(self)
        lay.setSpacing(12)
        lay.addWidget(QLabel("로그인이 필요한 강의는 OBS Studio로 화면을 녹화합니다. "
                             "아래 단계를 차례로 확인합니다.", wordWrap=True))

        self.checks = {}
        box = QGroupBox("상태")
        grid = QFormLayout(box)
        for key, label in (("installed", "OBS 설치"), ("running", "OBS 실행"),
                           ("ws", "원격 제어(WebSocket) 켜짐"), ("connected", "연결"), ("scene", "녹화 장면")):
            value = QLabel(); value.setTextFormat(Qt.RichText); value.setWordWrap(True)
            grid.addRow(label, value)
            self.checks[key] = value
        lay.addWidget(box)

        self.guide = QLabel(objectName="current")
        self.guide.setWordWrap(True)
        self.guide.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.guide.setStyleSheet("QLabel{background:#fff1e4;border:1px solid #f0cdb8;border-radius:8px;"
                                 "padding:12px;font-size:14px;font-weight:600;}")
        lay.addWidget(self.guide)

        actions = QHBoxLayout()
        self.b_download = button("OBS 다운로드", self._download, "primary")
        self.b_copy = button("설치 명령 복사", self._copy_cmd)
        self.b_locate = button("OBS 위치 지정…", self._locate)
        self.b_launch = button("OBS 실행", self._launch, "primary")
        self.b_enable = button("WebSocket 자동 켜기", self._enable, "primary")
        self.b_scene = button("장면 자동 구성", self._setup_scene, "primary")
        self.b_recheck = button("다시 확인", self.refresh)
        for b in (self.b_download, self.b_copy, self.b_locate, self.b_launch, self.b_enable, self.b_scene):
            actions.addWidget(b)
        actions.addStretch()
        actions.addWidget(self.b_recheck)
        lay.addLayout(actions)

        # 직접 입력 (다른 PC의 OBS, 또는 자동 감지가 안 될 때)
        self.manual = QGroupBox("직접 입력 (다른 PC의 OBS이거나 자동 감지가 안 될 때)")
        self.manual.setCheckable(True)
        s = ctx.settings
        self.manual.setChecked(not s.obs_auto_detect)
        self.manual_body = QWidget()
        QVBoxLayout(self.manual).addWidget(self.manual_body)
        form = QFormLayout(self.manual_body)
        form.setContentsMargins(0, 0, 0, 0)
        self.host = QLineEdit(s.obs_host)
        self.port = QSpinBox(); self.port.setRange(1, 65535); self.port.setValue(int(s.obs_port))
        self.password = QLineEdit(); self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText(f"비워 두면 기존 값 유지 · {credential_store_name()}에 저장")
        self.scene = QLineEdit(s.obs_scene or ""); self.scene.setPlaceholderText("비우면 OBS의 현재 장면")
        form.addRow("주소", self.host)
        form.addRow("포트", self.port)
        form.addRow("비밀번호", self.password)
        form.addRow("녹화 장면", self.scene)
        form.addRow(button("저장 후 연결 확인", self._save_manual, "primary"))
        lay.addWidget(self.manual)

        self.auto_note = QLabel("자동 감지 중: 이 PC의 OBS 설정에서 포트·비밀번호를 읽어 연결합니다.", objectName="muted")
        lay.addWidget(self.auto_note)
        self.manual.toggled.connect(self._toggle_manual)
        self._toggle_manual(self.manual.isChecked())

        bottom = QHBoxLayout(); bottom.addStretch()
        bottom.addWidget(button("닫기", self.accept))
        lay.addLayout(bottom)

        self.timer = QTimer(self)
        self.timer.setInterval(2000)
        self.timer.timeout.connect(self._poll)
        QTimer.singleShot(0, self.refresh)

    # ---- 진단 ------------------------------------------------------------
    def refresh(self):
        if self._busy:
            return
        self._busy = True
        self.b_recheck.setEnabled(False)
        self.guide.setText("확인 중…")
        s = self.ctx.settings
        threading.Thread(target=lambda: self.signals.done.emit(
            S.diagnose(s.obs_host, self.ctx.make_recorder, s.obs_path)), daemon=True).start()

    def _show(self, d: S.ObsDiagnosis):
        self._busy = False
        self.b_recheck.setEnabled(True)
        self.last = d
        if d.local:
            where = f"<br><span style='color:#746579'>{d.exe_path}</span>" if d.exe_path else ""
            self.checks["installed"].setText(ICON[d.installed] + where)
            self.checks["running"].setText(ICON[d.running])
            if d.ws is None:
                self.checks["ws"].setText(ICON[None] + " 설정 파일 없음 (OBS를 한 번 실행하면 생깁니다)")
            else:
                auth = "비밀번호 사용" if d.ws.auth_required else "비밀번호 없음"
                self.checks["ws"].setText(f"{ICON[d.ws.enabled]} 포트 {d.ws.port} · {auth} (자동으로 읽음)")
        else:
            for k in ("installed", "running", "ws"):
                self.checks[k].setText(ICON[None] + " 다른 PC")
        self.checks["connected"].setText(ICON[d.connected] + (f" {d.version}" if d.connected else ""))
        if d.connected and d.scene:
            self.checks["scene"].setText(f"{ICON[bool(d.scene_sources)]} '{d.scene}' · 소스 {d.scene_sources}개")
        else:
            self.checks["scene"].setText(ICON[None])
        self.guide.setText(S.describe(d))

        step = d.next_step
        self.b_download.setVisible(step == S.STEP_INSTALL)
        self.b_copy.setVisible(step == S.STEP_INSTALL and S.install_command() is not None)
        self.b_locate.setVisible(step == S.STEP_INSTALL)
        self.b_launch.setVisible(step in (S.STEP_LAUNCH, S.STEP_ENABLE) and d.exe_path is not None and not d.running)
        self.b_enable.setVisible(step == S.STEP_ENABLE and not d.running)
        self.b_scene.setVisible(step == S.STEP_SCENE)
        if self._poll_left and step not in (S.STEP_LAUNCH, S.STEP_CONNECT):
            self._poll_left = 0
            self.timer.stop()

    def _poll(self):
        """OBS 실행 직후에는 준비될 때까지 몇 번 자동으로 다시 확인한다."""
        self._poll_left -= 1
        if self._poll_left <= 0:
            self.timer.stop()
        self.refresh()

    # ---- 동작 ------------------------------------------------------------
    def _download(self):
        QDesktopServices.openUrl(QUrl(S.DOWNLOAD_URL))

    def _copy_cmd(self):
        QGuiApplication.clipboard().setText(S.install_command() or "")
        where = "PowerShell" if IS_WINDOWS else "터미널"
        QMessageBox.information(self, "복사됨", f"{where}에 붙여넣어 실행하세요:\n{S.install_command()}\n\n"
                                "설치가 끝나면 OBS를 한 번 실행한 뒤 '다시 확인'을 누르세요.")

    def _locate(self):
        if IS_MAC:
            path, _ = QFileDialog.getOpenFileName(self, "OBS 앱 선택", "/Applications", "앱 (*.app)")
        elif IS_WINDOWS:
            path, _ = QFileDialog.getOpenFileName(self, "obs64.exe 선택", "C:/", "OBS (obs64.exe)")
        else:
            path, _ = QFileDialog.getOpenFileName(self, "OBS 실행 파일 선택")
        if path:
            self.ctx.settings.obs_path = path
            self.ctx.settings.save()
            self.refresh()

    def _launch(self):
        d = getattr(self, "last", None)
        if not d or not d.exe_path:
            return
        try:
            S.launch_obs(d.exe_path)
        except OSError as e:
            QMessageBox.warning(self, "OBS 실행 실패", str(e)); return
        self.guide.setText("OBS를 실행하는 중… 준비되면 자동으로 연결을 확인합니다.")
        self._poll_left = 10
        self.timer.start()

    def _enable(self):
        try:
            S.enable_websocket()
        except (RuntimeError, OSError, ValueError) as e:
            QMessageBox.warning(self, "WebSocket 켜기", str(e)); return
        self.refresh()
        if getattr(self, "last", None) and self.last.exe_path:
            if QMessageBox.question(self, "WebSocket 켜짐", "켜 두었습니다. 지금 OBS를 실행할까요?") == QMessageBox.Yes:
                self._launch()

    def _setup_scene(self):
        rec = self.ctx.make_recorder()
        try:
            rec.connect()
            done = rec.setup_recording_scene()
        except ObsUnavailableError as e:
            QMessageBox.warning(self, "장면 자동 구성", str(e)); return
        except Exception as e:  # OBS 요청 실패
            QMessageBox.warning(self, "장면 자동 구성", f"OBS가 요청을 거부했습니다: {e}"); return
        finally:
            rec.disconnect()
        # 녹화 시작 때마다 이 장면으로 전환되도록 기억
        self.ctx.settings.obs_scene = RECORDING_SCENE
        self.ctx.settings.save()
        self.scene.setText(RECORDING_SCENE)
        QMessageBox.information(self, "장면 자동 구성", "완료했습니다.\n· " + "\n· ".join(done) +
                                "\n\n기존 장면은 그대로 두었습니다. 녹화를 시작할 때마다 이 장면으로 전환합니다.")
        self.refresh()

    def _toggle_manual(self, on: bool):
        self.auto_note.setVisible(not on)
        self.manual_body.setVisible(on)
        self.adjustSize()
        if not on and not self.ctx.settings.obs_auto_detect:
            s = self.ctx.settings
            s.obs_auto_detect = True
            s.obs_host = "localhost"
            s.save()
            self.refresh()

    def _save_manual(self):
        s = self.ctx.settings
        s.obs_auto_detect = False
        s.obs_host = self.host.text().strip() or "localhost"
        s.obs_port = self.port.value()
        s.obs_scene = self.scene.text().strip() or None
        if self.password.text():
            try:
                set_obs_password(self.password.text())
            except Exception as e:
                QMessageBox.warning(self, "비밀번호 저장 실패",
                                    f"{credential_store_name()}에 저장하지 못했습니다: {type(e).__name__}")
                return
            self.password.clear()
        s.save()
        self.refresh()
