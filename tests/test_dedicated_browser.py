"""F14 B안: 전용 브라우저 설치·로그인·녹화 연결. 실제 다운로드는 하지 않는다."""

import shutil
import subprocess
import sys
import time

import pytest

from lecture_manager.app_context import AppContext
from lecture_manager.browser import chromium
from lecture_manager.config import AppSettings
from lecture_manager.domain.models import RecordMode
from lecture_manager.media.probe import is_silent
from lecture_manager.platform_utils import IS_WINDOWS

from test_project_storage_ui import win  # noqa: F401

URL = "https://example.com/1"
DRIVER = "playwright._impl._driver.compute_driver_executable"


def put_browser(folder, complete=True):
    base = folder / f"chromium-{chromium._revision()}"
    exe = base / ("chrome-win64/chrome.exe" if IS_WINDOWS else "chrome-mac/Chromium.app/Contents/MacOS/Chromium")
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    if complete:
        (base / "INSTALLATION_COMPLETE").write_text("")
    return exe


# ---- 설치 ----------------------------------------------------------------
def test_half_downloaded_browser_is_not_used(tmp_path):
    assert chromium.installed_exe(tmp_path) is None
    exe = put_browser(tmp_path, complete=False)
    assert chromium.installed_exe(tmp_path) is None
    (exe.parents[1] if IS_WINDOWS else exe.parents[4]).joinpath("INSTALLATION_COMPLETE").write_text("")
    assert chromium.installed_exe(tmp_path) == exe


def fake_installer(tmp_path, monkeypatch, code):
    """node + cli.js 대신 파이썬 스크립트를 실행한다 (인자: install chromium --no-shell)."""
    script = tmp_path / "cli.py"
    script.write_text(code, encoding="utf-8")
    monkeypatch.setattr(DRIVER, lambda: (sys.executable, str(script)))


def test_install_reports_progress_and_uses_own_folder(tmp_path, monkeypatch):
    folder, seen = tmp_path / "browser", []
    fake_installer(tmp_path, monkeypatch, f"""
import os, sys, pathlib
assert sys.argv[1:] == ["install", "chromium", "--no-shell"]
assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == {str(folder)!r}
for p in (10, 50, 100, 5):
    print(f"|===| {{p}}% of 317 MiB", flush=True)
""")
    put_browser(folder)
    chromium.install(folder, seen.append)
    assert seen == [10, 50, 99, 100]


def test_install_failure_and_cancel(tmp_path, monkeypatch):
    fake_installer(tmp_path, monkeypatch, "import sys; print('getaddrinfo ENOTFOUND'); sys.exit(1)")
    with pytest.raises(RuntimeError, match="인터넷"):
        chromium.install(tmp_path / "b")
    fake_installer(tmp_path, monkeypatch, "import tempfile, time\ntempfile.mkstemp()\nprint('1% of 317 MiB', flush=True)\ntime.sleep(60)")
    seen = []
    with pytest.raises(chromium.InstallCancelled):
        chromium.install(tmp_path / "b", seen.append, cancelled=lambda: bool(seen))
    assert list((tmp_path / "b").iterdir()) == []  # 받던 파일을 남기지 않는다
    fake_installer(tmp_path, monkeypatch, "import time; time.sleep(60)")  # 출력 없이 멈춘 다운로드
    began = time.monotonic()
    with pytest.raises(chromium.InstallCancelled):
        chromium.install(tmp_path / "b", cancelled=lambda: time.monotonic() - began > 0.5)
    assert time.monotonic() - began < 20


# ---- 연결 ----------------------------------------------------------------
def test_dedicated_browser_has_its_own_profile(tmp_path):
    ctx = AppContext(AppSettings(root_path=tmp_path))
    try:
        with pytest.raises(RuntimeError, match="설치"):
            ctx.browser_factory(RecordMode.BROWSER)()
        exe = put_browser(ctx.settings.dedicated_browser_dir)
        dedicated, chrome = (ctx.browser_factory(m)() for m in (RecordMode.BROWSER, RecordMode.WINDOW))
        assert dedicated.executable == exe and dedicated.label == "전용 브라우저"
        assert dedicated.profile_dir != chrome.profile_dir
        assert chrome.executable is None and chrome.channel == "chrome"
    finally:
        ctx.db.close()


@pytest.fixture
def dedicated(win, monkeypatch):
    app, ctx, w, ui, mp = win
    mp.setattr(ui, "WINDOW_RECORDING_SUPPORTED", True)
    w._sync_record_modes()
    calls = []

    def install(folder, on_progress, cancelled):
        calls.append(folder)
        on_progress(50)
        put_browser(folder)
    mp.setattr(chromium, "install", install)
    return app, ctx, w, ui, mp, calls


def pick(w, mp, mode):
    mp.setattr(w.settings_dialog, "exec", lambda: w.record_modes[mode].setChecked(True) or 1)
    w._settings()


def test_apply_installs_once_after_consent(dedicated):
    app, ctx, w, ui, mp, calls = dedicated
    w._add_urls(URL)
    mp.setattr(ui.QMessageBox, "question", staticmethod(lambda *a, **k: ui.QMessageBox.No))
    pick(w, mp, RecordMode.BROWSER)
    assert calls == [] and "내려받" in w.browser_card.note.text()  # 동의하지 않으면 받지 않는다
    w._start()
    assert w.thread is None  # 설치하지 않고는 시작하지 않는다
    mp.setattr(ui.QMessageBox, "question", staticmethod(lambda *a, **k: ui.QMessageBox.Yes))
    pick(w, mp, RecordMode.BROWSER)
    pick(w, mp, RecordMode.BROWSER)
    assert calls == [ctx.settings.dedicated_browser_dir]
    assert "내려받" not in w.browser_card.note.text()
    assert ctx.db.batch_options(w.batch_id).record_mode == RecordMode.BROWSER


def test_login_opens_the_selected_browser(dedicated):
    app, ctx, w, ui, mp, calls = dedicated
    from concurrent.futures import Future
    opened = []

    def opener(name):
        def open_for_login(urls):
            opened.append(name)
            f = Future()
            f.set_result(None)
            return f
        return open_for_login
    mp.setattr(w.chrome, "open_for_login", opener("chrome"))
    mp.setattr(w.dedicated, "open_for_login", opener("dedicated"))
    mp.setattr(ui.QMessageBox, "information", staticmethod(lambda *a, **k: ui.QMessageBox.Ok))
    w._chrome_login()
    w.record_modes[RecordMode.BROWSER].setChecked(True)
    w._chrome_login()
    assert opened == ["chrome", "dedicated"] and len(calls) == 1
    assert w._browser() is w.dedicated


# ---- 무음 확인 -----------------------------------------------------------
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="FFmpeg 필요")
def test_silent_recording_is_detected(tmp_path):
    for name, source, expected in (("quiet.wav", "anullsrc=duration=1", True), ("tone.wav", "sine=duration=1", False)):
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", source, "-t", "1", str(tmp_path / name)],
                       check=True, timeout=30)
        assert is_silent(tmp_path / name) is expected
    (tmp_path / "broken.mp4").write_bytes(b"x")
    assert is_silent(tmp_path / "broken.mp4") is None
