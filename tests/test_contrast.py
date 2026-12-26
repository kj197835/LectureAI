"""색 대비: 시스템이 다크 모드여도 글자·체크 표시가 보이고, WCAG AA 기준(글자 4.5:1, 테두리·아이콘 3:1)을 지킨다."""
import re
from collections import Counter

import pytest

pytest.importorskip("PySide6")
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QColor, QPalette  # noqa: E402

from lecture_manager.ui import obs_setup_dialog, sunset  # noqa: E402
from test_project_storage_ui import win  # noqa: E402, F401
from test_public_download import YT  # noqa: E402

WINDOW, BANNER, GROUP, NOTE = "#fff9f1", "#fff4e6", "#fff5ea", "#fff1e4"


def contrast(a, b) -> float:
    def luminance(color):
        parts = [c / 12.92 if c <= .04045 else ((c + .055) / 1.055) ** 2.4 for c in QColor(color).getRgbF()[:3]]
        return .2126 * parts[0] + .7152 * parts[1] + .0722 * parts[2]
    x, y = sorted((luminance(a), luminance(b)), reverse=True)
    return (x + .05) / (y + .05)


def rules():
    for selectors, body in re.findall(r"([^{}]+)\{([^}]*)\}", sunset.STYLE):
        props = dict(re.findall(r"([\w-]+)\s*:\s*([^;]+);", body))
        for selector in selectors.split(","):
            yield selector.strip(), props


def test_every_text_color_is_readable():
    checked = 0
    for selector, props in rules():
        if "color" not in props:
            continue
        # 배경이 없거나 투명하면 이 글자가 놓일 수 있는 화면 배경 모두에서 확인
        own = props.get("background")
        backgrounds = [WINDOW, BANNER, GROUP, NOTE] if own in (None, "transparent") else [own]
        if selector == "QLabel#version" or selector.startswith("QMenu"):
            backgrounds = [WINDOW]
        need = 3 if ":disabled" in selector else 4.5  # 비활성은 흐리게 보여야 하지만 읽을 수는 있게
        for bg in backgrounds:
            assert contrast(props["color"], bg) >= need, f"{selector}: {props['color']} on {bg}"
            checked += 1
    assert checked > 15


@pytest.mark.parametrize("text,bg", [
    ("#b73c30", "#ffebdc"),   # outline 버튼에 마우스를 올렸을 때
    ("#973629", "#ffdbc7"),   # link 버튼에 마우스를 올렸을 때
    ("white", "#ad3728"),     # primary 버튼에 마우스를 올렸을 때
    ("#7d6e76", "#fffefa"),   # 입력칸 안내 문구
    ("#282345", "#ffdeca"),   # 메뉴·드롭다운에서 고른 항목
])
def test_hover_and_placeholder(text, bg):
    assert text in sunset.STYLE and bg in sunset.STYLE
    assert contrast(text, bg) >= 4.5


def test_list_status_colors():
    default = sunset.STATUS_DEFAULT
    for status, color in {**sunset.STATUS_COLORS, "pending": default}.items():
        assert contrast(color, sunset.ROW_RUNNING_BG if status == "running" else sunset.ROW_BG) >= 4.5


def test_borders_and_icons():
    props = dict(rules())
    for selector in ("QLineEdit", "QComboBox", "QSpinBox", "QCheckBox::indicator"):
        border = next(p["border"].split()[-1] for s, p in rules() if s == selector and "border" in p)
        assert contrast(border, WINDOW) >= 3 and contrast(border, GROUP) >= 3
    assert contrast(props["QProgressBar::chunk"]["background"], props["QProgressBar"]["background"]) >= 3
    for icon in obs_setup_dialog.ICON.values():
        assert contrast(re.search(r"#\w{6}", icon)[0], GROUP) >= 3


def test_image_files_exist():
    urls = re.findall(r'url\("([^"]+)"\)', sunset.STYLE)
    assert len(urls) >= 4
    from pathlib import Path
    assert all(Path(u).is_file() for u in urls)


@pytest.fixture
def dark():
    """시스템이 다크 모드인 것처럼 앱 기본 색을 어둡게 한다."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    before = QPalette(app.palette())
    palette = QPalette(QColor("#323232"), QColor("#1e1e1e"))
    for role in (QPalette.Text, QPalette.WindowText, QPalette.ButtonText):
        palette.setColor(role, QColor("#ffffff"))
    palette.setColor(QPalette.Base, QColor("#1e1e1e"))
    app.setPalette(palette)
    yield app
    app.setPalette(before)
    if hasattr(app.styleHints(), "unsetColorScheme"):
        app.styleHints().unsetColorScheme()


def pixels(image, rect):
    return Counter(image.pixelColor(x, y).name() for x in range(rect.left(), rect.right())
                   for y in range(rect.top(), rect.bottom()))


def test_dropdown_list_is_readable_in_dark_mode(dark, win):
    app, ctx, w, ui, mp = win
    w.settings_dialog.show()
    for combo in (w.method, w.end):
        combo.showPopup()
        app.processEvents()
        view = combo.view()
        image = view.viewport().grab().toImage()
        scale = image.devicePixelRatio()
        assert combo.count() >= 3
        for i in range(combo.count()):
            r = view.visualRect(view.model().index(i, 0))
            r.setCoords(*(int(v * scale) for v in (r.left(), r.top(), r.right(), r.bottom())))
            colors = pixels(image, r)
            background = colors.most_common(1)[0][0]
            assert contrast(background, "#282345") > 9, (combo.itemText(i), background)
            assert max(contrast(c, background) for c in colors) >= 4.5, (combo.itemText(i), background)
        combo.hidePopup()
    w.settings_dialog.hide()


def test_check_mark_is_visible_in_dark_mode(dark, win):
    app, ctx, w, ui, mp = win
    w.settings_dialog.show()

    def indicator(on):
        w.fullscreen.setChecked(on)
        app.processEvents()
        image = w.fullscreen.grab().toImage()
        size = int(18 * image.devicePixelRatio())
        rect = image.rect()
        rect.setWidth(size)
        return pixels(image, rect)

    fill = "#c94331"
    on, off = indicator(True), indicator(False)
    assert on[fill] > 50 and on["#ffffff"] > 5 and fill not in off
    w.settings_dialog.hide()


def test_disabled_menu_items_look_disabled(win):
    app, ctx, w, ui, mp = win
    menu = w.edit.menu()

    def darkest():
        image = menu.grab().toImage()
        return max(contrast(c, WINDOW) for c in pixels(image, image.rect().adjusted(6, 6, -6, -6)))

    assert darkest() < 4.5  # 고른 항목이 없어 모두 비활성
    w._add_urls(YT)
    w.table.selectRow(0)
    assert darkest() > 9


def test_apply_theme_keeps_app_light(dark):
    sunset.apply_theme(dark)
    if hasattr(dark.styleHints(), "setColorScheme") and dark.platformName() != "offscreen":
        assert dark.styleHints().colorScheme() == Qt.ColorScheme.Light
    palette = dark.palette()
    assert contrast(palette.color(QPalette.Text), palette.color(QPalette.Base)) >= 4.5
    assert contrast(palette.color(QPalette.WindowText), palette.color(QPalette.Window)) >= 4.5
    assert contrast(palette.color(QPalette.ToolTipText), palette.color(QPalette.ToolTipBase)) >= 4.5
