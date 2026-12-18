"""로그인한 녹화용 Chrome 을 앱이 켜져 있는 동안 계속 쓰기 (세션 로그인 유지)."""

import http.server
import os
import threading

import pytest

from lecture_manager.browser import chrome_session as C


class FakeController:
    made = []

    def __init__(self):
        self.alive, self.closed, self.threads, self.opened = False, 0, set(), []
        FakeController.made.append(self)

    def _t(self):
        self.threads.add(threading.get_ident())

    def start(self):
        self._t(); self.alive = True

    def is_alive(self):
        self._t(); return self.alive

    def open_tabs(self, urls):
        self._t(); self.opened += urls

    def open(self, url):
        self._t(); return "제목"

    def stop_video(self):
        self._t()

    def close(self):
        self._t(); self.closed += 1; self.alive = False


@pytest.fixture
def shared():
    FakeController.made = []
    s = C.SharedChrome(FakeController)
    yield s
    s.shutdown()


def test_login_window_is_reused_for_every_run(shared):
    shared.open_for_login(["https://site/login"]).result(5)
    [ctl] = FakeController.made
    assert ctl.opened == ["https://site/login"] and shared.is_open()
    for _ in range(2):  # 두 번의 연속 수집
        h = shared.controller()
        h.start()
        assert h.open("https://site/1") == "제목"
        h.close()  # 수집이 끝나도
    assert len(FakeController.made) == 1 and ctl.closed == 0 and shared.is_open()  # 같은 창 유지
    assert len(ctl.threads) == 1 and threading.get_ident() not in ctl.threads  # 전용 스레드 하나에서만


def test_reopens_when_user_closed_window(shared):
    shared.controller().start()
    FakeController.made[0].alive = False  # 사용자가 Chrome 을 닫음
    assert not shared.is_open()
    shared.controller().start()
    assert len(FakeController.made) == 2 and shared.is_open()


def test_shutdown_closes_chrome(shared):
    shared.controller().start()
    shared.shutdown()
    assert FakeController.made[0].closed == 1


def test_start_error_reaches_caller(shared):
    class Broken(FakeController):
        def start(self):
            raise RuntimeError("녹화용 Chrome을 시작하지 못했습니다")

    s = C.SharedChrome(Broken)
    with pytest.raises(RuntimeError):
        s.controller().start()
    with pytest.raises(RuntimeError):
        s.open_for_login(["x"]).result(5)
    s.shutdown()


@pytest.mark.skipif(not os.environ.get("RUN_BROWSER_TESTS"), reason="실제 Chrome 필요 (RUN_BROWSER_TESTS=1)")
def test_session_only_login_survives_into_recording(tmp_path):
    """'로그인 상태 유지' 없이 로그인(세션 쿠키) → 같은 창으로 두 번 수집해도 로그인이 남아 있다."""

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            if self.path == "/login":
                self.send_header("Set-Cookie", "sid=1; Path=/")  # 만료일 없는 세션 쿠키
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(f"<title>{self.headers.get('Cookie') or 'none'}</title>".encode())

        def log_message(self, *a):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_port}"
    s = C.SharedChrome(lambda: C.PlaywrightChromeController(tmp_path / "profile"))
    try:
        s.open_for_login([base + "/login"]).result(60)
        for _ in range(2):
            h = s.controller()
            h.start()
            assert h.open(base + "/lecture") == "sid=1"
            h.close()
    finally:
        s.shutdown()
        srv.shutdown()
