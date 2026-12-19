"""수집실 공통 스타일과 반응형 배너."""
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPixmap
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


STYLE = """
QWidget { color:#282345; font-size:14px; }
QMainWindow, QDialog, QMenu { background:#fff9f1; }
QLabel#brand { font-size:23px; font-weight:800; }
QLabel#version { color:#a8979c; font-size:11px; padding-bottom:5px; }
QLabel#title { font-size:30px; font-weight:800; }
QLabel#current { font-size:17px; font-weight:700; }
QLabel#muted { color:#746579; }
QLabel#state { color:#b73c30; font-weight:bold; }
QPushButton { background:#fffaf4; border:1px solid #dfc9bd; border-radius:8px;
              padding:7px 14px; font-weight:600; }
QPushButton#nav { background:transparent; border:1px solid transparent; padding:9px 21px; }
QPushButton#link { background:transparent; border:none; color:#973629; padding:2px 7px; }
QPushButton#link:hover, QPushButton#link:focus { background:#ffdbc7; }
QPushButton#link:disabled { color:#968078; }
QPushButton:hover, QPushButton#nav:hover { background:#ffebdc; border-color:#ee9376; }
QPushButton#primary, QPushButton#nav:checked { background:#e65b47; color:white; border-color:#d95442; }
QPushButton#primary:hover { background:#cf4739; }
QPushButton#outline { color:#c84332; border-color:#eb725a; }
QPushButton:disabled, QPushButton#primary:disabled { background:#f3e9e1; color:#958383; border-color:#eadbd3; }
QPushButton:focus { border-color:#934530; }
QProgressBar { background:#edd9ce; border:none; border-radius:5px; }
QProgressBar::chunk { background:#f26b54; border-radius:5px; }
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDoubleSpinBox {
 background:#fffefa; border:1px solid #dfc9bd; border-radius:6px; padding:6px; selection-background-color:#aa4937; selection-color:white; }
QTableWidget { background:#fff9f1; border:0; outline:0; selection-background-color:#ffdeca; selection-color:#272343; }
QTableWidget::item { padding:5px; }
QHeaderView::section { background:#f9ebde; padding:7px; font-weight:bold; border:none; }
QMenu::item { padding:8px 22px; }
QMenu::item:selected { background:#ffdeca; }
"""
