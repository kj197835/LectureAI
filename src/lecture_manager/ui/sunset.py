"""수집실 공통 스타일과 반응형 배너."""
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPalette, QPixmap
from PySide6.QtWidgets import QPushButton, QWidget


def application_icon() -> QIcon:
    ext = {"win32": "ico", "darwin": "icns"}.get(sys.platform, "png")
    icon = QIcon(str(Path(__file__).with_name(f"lectureai.{ext}")))
    if icon.pixmap(32, 32).isNull():
        return QIcon(str(Path(__file__).with_name("lectureai.png")))
    return icon


class SunsetBanner(QWidget):
    def __init__(self):
        super().__init__()
        self.art = QPixmap(str(Path(__file__).with_name("sunset.png")))
        self.setFixedHeight(248)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#ffe1c9"))
        if self.art.isNull():
            return
        width = self.width()
        scale = max((width - 300) / self.art.width(), self.height() / self.art.height())
        w, h = round(self.art.width() * scale), round(self.art.height() * scale)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawPixmap(width - w, (self.height() - h) // 2, w, h, self.art)
        gradient = QLinearGradient(330, 0, max(525, width * .51), 0)
        gradient.setColorAt(0, QColor("#fff4e6"))
        gradient.setColorAt(.42, QColor(255, 244, 230, 235))
        gradient.setColorAt(1, QColor(255, 244, 230, 0))
        painter.fillRect(self.rect(), gradient)


def button(label, action, name=""):
    b = QPushButton(label)
    b.setObjectName(name)
    b.setCursor(Qt.PointingHandCursor)
    b.clicked.connect(action)
    return b


def apply_theme(app) -> None:
    """앱 전체를 밝은 색으로 고정한다.

    디자인이 밝은 색 하나뿐이라, 시스템이 다크 모드면 STYLE 이 정하지 않은 부분(드롭다운 목록, 체크 표시,
    제목 표시줄, 폴더 선택 창 등)만 어두워져 글자가 보이지 않는다.
    """
    hints = app.styleHints()
    if hasattr(hints, "setColorScheme"):  # Qt 6.8 이상
        hints.setColorScheme(Qt.ColorScheme.Light)
    palette = app.palette()
    for role, color in ((QPalette.Window, "#fff9f1"), (QPalette.WindowText, "#282345"),
                        (QPalette.Base, "#fffefa"), (QPalette.AlternateBase, "#fff5ea"), (QPalette.Text, "#282345"),
                        (QPalette.Button, "#fffaf4"), (QPalette.ButtonText, "#282345"),
                        (QPalette.ToolTipBase, "#282345"), (QPalette.ToolTipText, "#fff9f1"),
                        (QPalette.PlaceholderText, "#7d6e76"),
                        (QPalette.Highlight, "#aa4937"), (QPalette.HighlightedText, "#ffffff")):
        palette.setColor(role, QColor(color))
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        palette.setColor(QPalette.Disabled, role, QColor("#857373"))
    app.setPalette(palette)


def _image(name: str) -> str:
    return f'url("{Path(__file__).with_name(name).as_posix()}")'


# 목록의 '상태' 글자색과 행 배경색
STATUS_COLORS = {"running": "#b03a22", "completed": "#247450", "failed": "#bd3030"}
STATUS_DEFAULT = "#695e72"
ROW_BG, ROW_RUNNING_BG = "#fff9f1", "#ffdfc8"

# 색을 바꿀 때: 글자와 배경은 4.5:1, 입력칸 테두리·아이콘은 3:1 이상 (WCAG AA, tests/test_contrast.py 가 확인).
# 글자색만 정하고 배경색을 빼면 배경이 시스템 색(다크 모드)이 되므로 항상 함께 정한다.
STYLE = """
QWidget { color:#282345; font-size:14px; }
QMainWindow, QDialog, QMenu { background:#fff9f1; }
QToolTip { background:#282345; color:#fff9f1; border:1px solid #282345; padding:4px 6px; }
QLabel#brand { font-size:23px; font-weight:800; }
QLabel#version { color:#7d6e76; font-size:11px; padding-bottom:5px; }
QLabel#title { font-size:30px; font-weight:800; }
QLabel#current { font-size:17px; font-weight:700; }
QLabel#muted { color:#746579; }
QLabel#state { color:#b73c30; font-weight:bold; }
QPushButton { background:#fffaf4; border:1px solid #dfc9bd; border-radius:8px;
              padding:7px 14px; font-weight:600; }
QPushButton#nav { background:transparent; border:1px solid transparent; padding:9px 21px; }
QPushButton#link { background:transparent; border:none; color:#973629; padding:2px 7px; }
QPushButton#link:hover, QPushButton#link:focus { background:#ffdbc7; }
QPushButton#link:disabled { color:#85706a; }
QPushButton:hover, QPushButton#nav:hover { background:#ffebdc; border-color:#ee9376; }
QPushButton#primary, QPushButton#nav:checked { background:#c94331; color:white; border-color:#b93a2a; }
QPushButton#primary:hover { background:#ad3728; }
QPushButton#outline { color:#b73c30; border-color:#d9604a; }
QPushButton:disabled, QPushButton#primary:disabled, QPushButton#outline:disabled {
 background:#f3e9e1; color:#857373; border-color:#eadbd3; }
QPushButton:focus { border-color:#934530; }
QPushButton#primary:focus, QPushButton#nav:focus, QPushButton#outline:focus { border-color:#282345; }
QPushButton::menu-indicator { image:%(down)s; width:10px; height:10px; right:6px;
 subcontrol-origin:padding; subcontrol-position:center right; }
QPushButton#menu { padding-right:24px; }
QProgressBar { background:#edd9ce; border:none; border-radius:5px; }
QProgressBar::chunk { background:#c94331; border-radius:5px; }
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
 background:#fffefa; border:1px solid #a08478; border-radius:6px; padding:6px; selection-background-color:#aa4937; selection-color:white; }
QLineEdit, QPlainTextEdit { placeholder-text-color:#7d6e76; }
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color:#b73c30; }
QComboBox { combobox-popup:0; padding-right:26px; }
QComboBox::drop-down { subcontrol-origin:border; subcontrol-position:center right; width:26px; border:none; }
QComboBox::down-arrow { image:%(down)s; width:12px; height:12px; }
QComboBox QAbstractItemView { background:#fffefa; color:#282345; border:1px solid #a08478; outline:0;
 selection-background-color:#ffdeca; selection-color:#282345; }
QComboBox QAbstractItemView::item { min-height:30px; padding:0 8px; color:#282345; }
QComboBox QAbstractItemView::item:selected, QComboBox QAbstractItemView::item:hover { background:#ffdeca; color:#282345; }
QSpinBox, QDoubleSpinBox { padding-right:24px; }
QSpinBox::up-button, QDoubleSpinBox::up-button { subcontrol-origin:border; subcontrol-position:top right;
 width:22px; border:none; margin:2px 2px 0 0; border-radius:4px; }
QSpinBox::down-button, QDoubleSpinBox::down-button { subcontrol-origin:border; subcontrol-position:bottom right;
 width:22px; border:none; margin:0 2px 2px 0; border-radius:4px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover,
QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover { background:#ffebdc; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image:%(up)s; width:10px; height:10px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image:%(down)s; width:10px; height:10px; }
QCheckBox { spacing:8px; }
QCheckBox::indicator, QGroupBox::indicator { width:16px; height:16px; background:#fffefa;
 border:1px solid #a08478; border-radius:4px; }
QCheckBox::indicator:hover, QGroupBox::indicator:hover, QCheckBox::indicator:focus { border-color:#b73c30; }
QCheckBox::indicator:checked, QGroupBox::indicator:checked { background:#c94331; border-color:#b93a2a; image:%(check)s; }
QCheckBox:disabled { color:#85706a; }
QCheckBox::indicator:checked:disabled { background:#a08478; border-color:#a08478; }
QRadioButton { spacing:8px; font-weight:600; }
QRadioButton:disabled { color:#85706a; }
QRadioButton::indicator { width:14px; height:14px; background:#fffefa; border:1px solid #a08478; border-radius:8px; }
QRadioButton::indicator:hover, QRadioButton::indicator:focus { border-color:#b73c30; }
QRadioButton::indicator:checked { width:6px; height:6px; border:5px solid #c94331; }
QRadioButton::indicator:checked:disabled { border-color:#a08478; }
QGroupBox { background:#fff5ea; border:1px solid #ecd8cb; border-radius:8px; margin-top:26px; padding:8px 6px 6px 6px; }
QGroupBox::title { subcontrol-origin:margin; subcontrol-position:top left; padding:2px 4px; }
QTableWidget { background:#fff9f1; border:0; outline:0; selection-background-color:#ffc9a8; selection-color:#272343; }
QTableWidget::item { padding:5px; }
QHeaderView::section { background:#f9ebde; padding:7px; font-weight:bold; border:none; }
QMenu { border:1px solid #dfc9bd; }
QMenu::item { padding:8px 22px; }
QMenu::item:selected { background:#ffdeca; }
QMenu::item:disabled { color:#8f7f88; background:transparent; }
""" % {"down": _image("arrow_down.png"), "up": _image("arrow_up.png"), "check": _image("check.png")}
