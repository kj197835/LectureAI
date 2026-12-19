"""녹화 전 전체화면: 영상 전체화면이 막힌 페이지(iframe 권한 정책)에서도 탭·주소창이 녹화되지 않게."""

import os
from pathlib import Path

import pytest

from lecture_manager.browser import chrome_session as C

pytestmark = pytest.mark.skipif(not os.environ.get("RUN_BROWSER_TESTS"), reason="실제 Chrome 필요 (RUN_BROWSER_TESTS=1)")

VIDEO = "<video style='width:320px;height:180px'></video>"


def window_state(ctl):
    cdp = ctl._ctx.new_cdp_session(ctl._page)
    try:
        wid = cdp.send("Browser.getWindowForTarget")["windowId"]
        return cdp.send("Browser.getWindowBounds", {"windowId": wid})["bounds"]["windowState"]
    finally:
        cdp.detach()


def open_page(tmp_path, body, frame_name=None):
    page = tmp_path / "p.html"
    page.write_text(f"<html><body style='margin:40px'><p>탭과 주소창</p>{body}</body></html>", encoding="utf-8")
    ctl = C.PlaywrightChromeController(tmp_path / "profile")
    ctl.start()
    ctl._page.goto(page.as_uri())
    frame = ctl._page.frame(name=frame_name) if frame_name else ctl._page.main_frame
    frame.evaluate("() => { window.__lmVideo = document.querySelector('video') }")
    ctl._frame = frame
    return ctl


def test_blocked_fullscreen_falls_back_to_window_fullscreen(tmp_path):
    # srcdoc iframe 에 allow="fullscreen" → Chrome 이 'Disallowed by permissions policy' 로 거부
    ctl = open_page(tmp_path, f"<iframe name=player allow='fullscreen' srcdoc=\"{VIDEO}\"></iframe>", "player")
    try:
        ctl.prepare_video(True)
        assert window_state(ctl) == "fullscreen"
        vw, vh = ctl._page.evaluate("() => [innerWidth, innerHeight]")
        frame_box = ctl._page.locator("iframe").bounding_box()
        assert frame_box["x"] == 0 and frame_box["y"] == 0
        assert abs(frame_box["width"] - vw) <= 1 and abs(frame_box["height"] - vh) <= 1
        video_box = ctl._frame.locator("video").bounding_box()
        assert abs(video_box["width"] - vw) <= 1 and abs(video_box["height"] - vh) <= 1

        ctl.stop_video()  # 녹화가 끝나면 원래대로
        assert window_state(ctl) != "fullscreen"
        assert ctl._page.locator("iframe").bounding_box()["x"] > 0
        assert ctl._page.evaluate("() => document.querySelectorAll('[data-lm-style]').length") == 0
    finally:
        ctl.close()


def test_allowed_fullscreen_uses_real_fullscreen(tmp_path):
    ctl = open_page(tmp_path, VIDEO)
    try:
        ctl.prepare_video(True)
        assert ctl._page.evaluate("() => document.fullscreenElement?.tagName") == "VIDEO"
        # 창 안에만 커지면(탭 안 전체화면) 메뉴 막대·Dock·탭·주소창이 녹화된다 → 영상이 화면 전체를 덮어야 한다
        assert window_state(ctl) == "fullscreen"
        w, h, sw, sh = ctl._page.evaluate("() => [innerWidth, innerHeight, screen.width, screen.height]")
        assert (w, h) == (sw, sh)
        assert ctl._page.evaluate("() => document.querySelectorAll('[data-lm-style]').length") == 0  # 영상 확대(CSS)는 안 씀
        ctl.stop_video()
        assert ctl._page.evaluate("() => document.fullscreenElement") is None
        assert window_state(ctl) != "fullscreen"
    finally:
        ctl.close()


@pytest.mark.skipif(os.name != "nt" or os.environ.get("QT_QPA_PLATFORM") == "offscreen", reason="Windows 실제 화면의 창 순서 확인")
def test_recording_window_is_raised_above_other_windows(tmp_path):
    """앱 창이나 다른 창이 앞에 있어도 녹화 Chrome 이 맨 앞으로 와야 OBS 가 영상을 녹화한다."""
    import ctypes
    import time
    from ctypes import wintypes

    from PySide6.QtWidgets import QApplication, QWidget

    def foreground_exe():
        pid = wintypes.DWORD()
        ctypes.windll.user32.GetWindowThreadProcessId(ctypes.windll.user32.GetForegroundWindow(), ctypes.byref(pid))
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid.value)
        buf, n = ctypes.create_unicode_buffer(260), wintypes.DWORD(260)
        ctypes.windll.kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
        ctypes.windll.kernel32.CloseHandle(h)
        return Path(buf.value).name.lower()

    def pump(app):
        for _ in range(20):
            app.processEvents()
            time.sleep(0.05)

    app = QApplication.instance() or QApplication([])
    ctl = open_page(tmp_path, VIDEO)
    blocker = QWidget()
    try:
        blocker.resize(1200, 800)
        blocker.show(); blocker.raise_(); blocker.activateWindow()
        pump(app)
        if foreground_exe() == "chrome.exe":
            # Windows 는 사용자가 다른 창을 쓰는 중이면 백그라운드 프로그램이 창을 앞으로 가져오지 못하게 막는다
            pytest.skip("가리는 창을 앞으로 가져오지 못함 (PC 를 사용 중일 때는 이 확인을 할 수 없음)")
        ctl.prepare_video(True)
        pump(app)
        assert foreground_exe() == "chrome.exe"
        ctl.stop_video()
    finally:
        blocker.close()
        ctl.close()
