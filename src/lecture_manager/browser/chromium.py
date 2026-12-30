"""전용 브라우저(F14 B안): Playwright 가 배포하는 Chromium 을 앱 설정 폴더에 내려받아 쓴다.

설치 파일을 크게 하지 않도록(약 320MB) 앱에 넣지 않고, 이 방식을 고른 사용자가 동의했을 때 한 번만 받는다.
다른 프로그램이 쓰는 Playwright 공용 폴더(ms-playwright)는 건드리지 않는다.
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Callable

from lecture_manager.platform_utils import IS_WINDOWS, clean_dll_search_for_children, no_window_flags

log = logging.getLogger(__name__)

DOWNLOAD_MB = 320


class InstallCancelled(Exception):
    pass


def _revision() -> str:
    """설치된 Playwright 가 요구하는 Chromium 빌드 번호. 앱을 업데이트해 번호가 바뀌면 다시 받아야 한다."""
    import playwright

    data = json.loads((Path(playwright.__file__).parent / "driver" / "package" / "browsers.json").read_text(encoding="utf-8"))
    return next(b["revision"] for b in data["browsers"] if b["name"] == "chromium")


def installed_exe(folder: Path) -> Path | None:
    """설치가 끝난 전용 브라우저의 실행 파일. 없거나 받다가 멈췄으면 None."""
    try:
        base = Path(folder) / f"chromium-{_revision()}"
    except (ImportError, OSError, ValueError, StopIteration, KeyError) as e:
        log.warning("전용 브라우저 버전을 확인하지 못했습니다: %s", type(e).__name__)
        return None
    if not (base / "INSTALLATION_COMPLETE").exists():
        return None
    pattern = "*/chrome.exe" if IS_WINDOWS else "*/*.app/Contents/MacOS/*"
    return next(base.glob(pattern), None)


def install(folder: Path, on_progress: Callable[[int], None] = lambda percent: None,
            cancelled: Callable[[], bool] = lambda: False) -> Path:
    """전용 브라우저를 내려받는다. 실패하면 RuntimeError, 취소하면 InstallCancelled."""
    try:
        from playwright._impl._driver import compute_driver_executable, get_driver_env

        node, cli = compute_driver_executable()
    except Exception as e:
        raise RuntimeError(f"전용 브라우저 설치 도구를 찾지 못했습니다. ({type(e).__name__})") from None
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    # 임시 파일도 이 폴더 안에 받는다. 취소하거나 실패했을 때 받던 파일(최대 320MB)이 PC 에 남지 않게 지운다.
    with tempfile.TemporaryDirectory(prefix="download-", dir=folder, ignore_cleanup_errors=True) as temp:
        env = {**get_driver_env(), "PLAYWRIGHT_BROWSERS_PATH": str(folder), "TEMP": temp, "TMP": temp, "TMPDIR": temp}
        code, tail = _run_installer([node, cli, "install", "chromium", "--no-shell"], env, on_progress, cancelled)
    exe = installed_exe(folder)
    if code or exe is None:
        log.warning("전용 브라우저 설치 실패 (%s): %s", code, " / ".join(tail))
        raise RuntimeError("전용 브라우저를 내려받지 못했습니다. 인터넷 연결과 저장 공간을 확인한 뒤 다시 시도하세요.")
    on_progress(100)
    return exe


def _run_installer(cmd: list[str], env: dict, on_progress: Callable[[int], None],
                   cancelled: Callable[[], bool]) -> tuple[int, list[str]]:
    with clean_dll_search_for_children():
        proc = subprocess.Popen(cmd, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", creationflags=no_window_flags())
    tail: list[str] = []
    best = 0
    done = threading.Event()

    def watch():  # 다운로드가 멈춰 출력이 없을 때도 취소가 바로 듣게 한다
        while not done.wait(0.2):
            if cancelled():
                stop(proc)
                return

    threading.Thread(target=watch, name="install-browser-cancel", daemon=True).start()
    try:
        for line in proc.stdout:  # 진행률이 몇 % 단위로 한 줄씩 나온다
            if cancelled():
                raise InstallCancelled()
            tail = (tail + [line.strip()])[-5:]
            match = re.search(r"(\d+)% of", line)
            if match and int(match[1]) > best:
                best = int(match[1])
                on_progress(min(best, 99))
        code = proc.wait()
        if cancelled():
            raise InstallCancelled()
    finally:
        done.set()
        stop(proc)
        proc.stdout.close()
    return code, tail


def stop(proc: subprocess.Popen) -> None:
    """설치 프로그램과 그것이 띄운 다운로드 프로세스를 함께 끝낸다."""
    if proc.poll() is not None:
        return
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, creationflags=no_window_flags())
    else:
        proc.terminate()
    try:
        proc.wait(10)
    except subprocess.TimeoutExpired:
        proc.kill()
