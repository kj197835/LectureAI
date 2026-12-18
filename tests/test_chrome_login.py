"""녹화용 Chrome 프로필 로그인 흐름."""

import os
import threading
from pathlib import Path

import pytest

from lecture_manager.browser import chrome_session as C
from lecture_manager.domain.models import JobStatus
from lecture_manager.queue.batch_recording import BatchCallbacks
from test_batch_recording import FakeBrowser, env, run, statuses  # noqa: F401 (env 픽스처)


def test_browser_start_failure_pauses_instead_of_failing(env):
    """로그인용 Chrome 창이 프로필을 잡고 있으면 실패 대신 일시정지 → 창을 닫고 재개."""

    class LockedBrowser(FakeBrowser):
        locked = True

        def start(self):
            if LockedBrowser.locked:
                raise RuntimeError("녹화용 Chrome을 시작하지 못했습니다.")

    messages = []
    attention = threading.Event()
    runner, batch_id, _ = run(env, ["https://example.com/a"], LockedBrowser(),
                              callbacks=BatchCallbacks(on_attention=lambda m: (messages.append(m), attention.set())))
    t = threading.Thread(target=runner.run)
    t.start()
    assert attention.wait(5)
    assert statuses(env[1], batch_id) == [JobStatus.PENDING] and "Chrome" in messages[0]
    LockedBrowser.locked = False  # 사용자가 로그인 창을 닫음
    runner.resume()
    t.join(5)
    assert statuses(env[1], batch_id) == [JobStatus.COMPLETED]


def test_open_login_window_uses_app_profile(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(C, "find_chrome", lambda channel="chrome": Path("chrome.exe"))
    monkeypatch.setattr("subprocess.Popen", lambda args, **kw: calls.append(args) or "proc")
    profile = tmp_path / "chrome_profile"
    assert C.open_login_window(profile, ["https://example.com/a"]) == "proc"
    args = calls[0]
    assert f"--user-data-dir={profile}" in args and args[-1] == "https://example.com/a"
    assert profile.is_dir()


def test_open_login_window_without_chrome(tmp_path, monkeypatch):
    monkeypatch.setattr(C, "find_chrome", lambda channel="chrome": None)
    with pytest.raises(RuntimeError):
        C.open_login_window(tmp_path, [])


@pytest.mark.skipif(not os.environ.get("RUN_BROWSER_TESTS"), reason="실제 Chrome 필요 (RUN_BROWSER_TESTS=1)")
def test_login_form_page_is_not_recorded(tmp_path):
    page = tmp_path / "login.html"
    page.write_text('<form><input name="id"><input type="password" name="pw"></form>', encoding="utf-8")
    browser = C.PlaywrightChromeController(tmp_path / "profile")
    browser.start()
    try:
        with pytest.raises(C.PageAccessError) as e:
            browser.open(page.as_uri())
        assert e.value.kind == C.PageAccessError.LOGIN_REQUIRED
    finally:
        browser.close()


@pytest.mark.skipif(not os.environ.get("RUN_BROWSER_TESTS"), reason="실제 Chrome 필요 (RUN_BROWSER_TESTS=1)")
def test_recording_chrome_keeps_sandbox(tmp_path):
    """Playwright 기본값(--no-sandbox)을 쓰지 않는다 → Chrome 경고줄 없음, 보안 격리 유지."""
    browser = C.PlaywrightChromeController(tmp_path / "profile")
    browser.start()
    try:
        browser._page.goto("chrome://version")
        flags = browser._page.locator("#command_line").inner_text().split()
        assert "--no-sandbox" not in flags
    finally:
        browser.close()
