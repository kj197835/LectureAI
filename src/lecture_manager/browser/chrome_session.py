"""Chrome 페이지 열기와 <video> 재생 제어 (F03).

- 전용 Chrome 프로필(영구 컨텍스트)을 사용하므로 사용자는 한 번 직접 로그인하면 된다.
  세션 쿠키는 Chrome 이 자체적으로(Windows DPAPI / macOS 키체인으로 암호화) 보관하며, 이 앱은 쿠키나 비밀번호를 읽거나 저장하지 않는다.
- 로그인 페이지로 이동되거나 401/403 이 오면 우회하지 않고 PageAccessError 로 알린다.
- DRM(EME) 이 적용된 영상은 감지만 하고 녹화하지 않는다.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from lecture_manager.platform_utils import IS_MAC, IS_WINDOWS, clean_dll_search_for_children

log = logging.getLogger(__name__)


class PageAccessError(Exception):
    LOGIN_REQUIRED = "login_required"
    ACCESS_DENIED = "access_denied"
    NOT_FOUND = "not_found"
    NETWORK = "network"

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


@dataclass
class VideoState:
    duration: float | None
    current_time: float
    paused: bool
    ended: bool
    ready_state: int = 0
    drm: bool = False


class BrowserController(Protocol):
    def start(self) -> None: ...
    def open(self, url: str) -> str: ...  # 페이지 제목 반환
    def find_video(self, timeout: float) -> VideoState | None: ...
    def play(self, fullscreen: bool) -> None: ...
    def video_state(self) -> VideoState | None: ...
    def stop_video(self) -> None: ...
    def close(self) -> None: ...


# 페이지/프레임 안에서 가장 큰 <video> 를 골라 window.__lmVideo 로 기억한다.
_FIND_JS = """
() => {
  const vids = Array.from(document.querySelectorAll('video'));
  if (!vids.length) return null;
  vids.sort((a, b) => (b.clientWidth * b.clientHeight) - (a.clientWidth * a.clientHeight));
  const v = vids[0];
  window.__lmVideo = v;
  return {
    duration: Number.isFinite(v.duration) ? v.duration : null,
    current_time: v.currentTime, paused: v.paused, ended: v.ended,
    ready_state: v.readyState, drm: !!v.mediaKeys,
    area: v.clientWidth * v.clientHeight
  };
}
"""

_STATE_JS = """
() => {
  const v = window.__lmVideo;
  if (!v || !v.isConnected) return null;
  return {
    duration: Number.isFinite(v.duration) ? v.duration : null,
    current_time: v.currentTime, paused: v.paused, ended: v.ended,
    ready_state: v.readyState, drm: !!v.mediaKeys
  };
}
"""

_PLAY_JS = """
async (fullscreen) => {
  const v = window.__lmVideo;
  if (!v) return 'no-video';
  v.muted = false; v.volume = 1;
  try { if (v.currentTime > 1) v.currentTime = 0; } catch (e) {}
  if (fullscreen && !document.fullscreenElement) {
    try { await v.requestFullscreen(); } catch (e) {}
  }
  await v.play();
  return 'ok';
}
"""

_STOP_JS = """
async () => {
  const v = window.__lmVideo;
  if (v) { try { v.pause(); } catch (e) {} }
  if (document.fullscreenElement) { try { await document.exitFullscreen(); } catch (e) {} }
}
"""


# 로그인 화면 판정: 보이는 비밀번호 입력칸이 있고 <video> 는 없음
_LOGIN_FORM_JS = """
() => {
  const pw = Array.from(document.querySelectorAll('input[type=password]'))
    .some(e => e.offsetWidth > 0 && e.offsetHeight > 0);
  return pw && !document.querySelector('video');
}
"""


def find_chrome(channel: str | None = "chrome") -> Path | None:
    """설치된 Chrome(또는 Edge) 실행 파일 위치."""
    import os

    if channel == "msedge":
        names = [r"Microsoft\Edge\Application\msedge.exe"]
        mac = ["/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]
    else:
        names = [r"Google\Chrome\Application\chrome.exe"]
        mac = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
               str(Path.home() / "Applications/Google Chrome.app/Contents/MacOS/Google Chrome")]
    if IS_WINDOWS:
        roots = [os.environ.get(v) for v in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")]
        candidates = [Path(r) / n for r in roots if r for n in names]
    elif IS_MAC:
        candidates = [Path(p) for p in mac]
    else:
        import shutil

        found = shutil.which("google-chrome") or shutil.which("chromium")
        candidates = [Path(found)] if found else []
    return next((p for p in candidates if p.exists()), None)


def open_login_window(profile_dir: Path, urls: list[str], channel: str | None = "chrome"):
    """앱 전용 Chrome 프로필을 일반 Chrome 창으로 연다. 사용자가 직접 로그인하면 그 로그인이 녹화 때도 유지된다.

    평소 쓰는 Chrome 프로필은 Chrome 136+ 보안 정책상 자동 제어할 수 없으므로, 녹화용 프로필에 한 번 로그인해 두는 방식이다.
    앱은 쿠키·비밀번호를 읽지 않는다. 반환값: subprocess.Popen
    """
    import subprocess

    exe = find_chrome(channel)
    if exe is None:
        raise RuntimeError("Chrome을 찾을 수 없습니다. Google Chrome을 설치하세요.")
    Path(profile_dir).mkdir(parents=True, exist_ok=True)
    with clean_dll_search_for_children():
        return subprocess.Popen([str(exe), f"--user-data-dir={profile_dir}", "--no-first-run",
                                 "--no-default-browser-check", "--new-window", *urls])


class PlaywrightChromeController:
    def __init__(self, profile_dir: Path, login_url_patterns: list[str] | None = None,
                 nav_timeout_ms: int = 60_000, channel: str | None = "chrome"):
        self.channel = channel
        self.profile_dir = Path(profile_dir)
        self.login_patterns = [p.lower() for p in (login_url_patterns or [])]
        self.nav_timeout_ms = nav_timeout_ms
        self._pw = None
        self._ctx = None
        self._page = None
        self._frame = None

    def start(self) -> None:
        try:
            from playwright.sync_api import sync_playwright  # type: ignore
        except ImportError as e:
            raise RuntimeError("playwright 패키지가 필요합니다 (pip install playwright)") from e
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        with clean_dll_search_for_children():  # Playwright 드라이버·Chrome 이 exe 의 DLL 폴더를 물려받지 않도록
            self._pw = sync_playwright().start()
        # 설치된 Chrome 사용 (Windows/macOS 공통, 별도 브라우저 다운로드 불필요).
        # --start-maximized 는 Windows 에서만 동작하므로 macOS 에서는 창 크기를 직접 지정한다.
        args = ["--autoplay-policy=no-user-gesture-required"]
        args.append("--start-maximized" if IS_WINDOWS else "--window-size=1600,1000")
        # macOS: Playwright 기본값(--use-mock-keychain)을 빼야 로그인 창에서 만든 로그인 쿠키를 그대로 쓸 수 있다
        ignore = ["--mute-audio"] + (["--use-mock-keychain"] if IS_MAC else [])
        try:
            # chromium_sandbox=True: Playwright 기본값은 --no-sandbox 를 붙여 Chrome 보안 격리를 끈다
            # (Chrome 경고 "지원되지 않는 명령줄 플래그(--no-sandbox)"). 로그인한 실제 사이트를 여는 창이므로 반드시 켠다.
            self._ctx = self._pw.chromium.launch_persistent_context(
                str(self.profile_dir), channel=self.channel or None, headless=False, no_viewport=True,
                args=args, ignore_default_args=ignore, chromium_sandbox=True,
            )
        except Exception as e:
            self._pw.stop()
            self._pw = None
            raise RuntimeError("녹화용 Chrome을 시작하지 못했습니다. 'Chrome 로그인'으로 연 창이 남아 있으면 "
                               f"닫은 뒤 다시 시도하세요. ({type(e).__name__})") from None
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()

    def open(self, url: str) -> str:
        page = self._page
        self._frame = None
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=self.nav_timeout_ms)
        except Exception as e:
            raise PageAccessError(PageAccessError.NETWORK, f"페이지를 열 수 없습니다: {type(e).__name__}") from None
        status = resp.status if resp else None
        if status in (401, 403):
            raise PageAccessError(PageAccessError.ACCESS_DENIED, f"접근 거부(HTTP {status}) – 권한을 확인하세요")
        if status == 404:
            raise PageAccessError(PageAccessError.NOT_FOUND, "페이지를 찾을 수 없습니다(HTTP 404)")
        final = page.url.lower()
        if final.rstrip("/") != url.lower().rstrip("/") and any(p in final for p in self.login_patterns):
            raise PageAccessError(PageAccessError.LOGIN_REQUIRED,
                                  "로그인이 필요합니다. 열린 Chrome 창에서 직접 로그인한 뒤 '재개'를 누르세요.")
        try:
            page.wait_for_load_state("networkidle", timeout=15_000)
        except Exception:
            pass
        try:
            login_form = page.evaluate(_LOGIN_FORM_JS)
        except Exception:
            login_form = False
        if login_form:  # 주소는 그대로인데 로그인 화면만 보이는 사이트 (로그인 화면을 녹화하지 않도록)
            raise PageAccessError(PageAccessError.LOGIN_REQUIRED,
                                  "로그인 화면이 표시되었습니다. 열린 Chrome 창에서 직접 로그인한 뒤 '재개'를 누르세요.")
        return page.title()

    def find_video(self, timeout: float) -> VideoState | None:
        deadline = time.monotonic() + timeout
        while True:
            best, best_frame = None, None
            for frame in self._page.frames:  # 교차 출처 iframe 플레이어 포함
                try:
                    info = frame.evaluate(_FIND_JS)
                except Exception:
                    continue
                if info and (best is None or info["area"] > best["area"]):
                    best, best_frame = info, frame
            if best is not None and (best["duration"] or best["ready_state"] > 0):
                self._frame = best_frame
                best.pop("area", None)
                return VideoState(**best)
            if time.monotonic() >= deadline:
                return None
            time.sleep(1.0)

    def play(self, fullscreen: bool) -> None:
        if self._frame is None:
            raise RuntimeError("재생할 영상이 선택되지 않았습니다")
        self._page.bring_to_front()
        self._frame.evaluate(_PLAY_JS, fullscreen)

    def video_state(self) -> VideoState | None:
        if self._frame is None:
            return None
        try:
            info = self._frame.evaluate(_STATE_JS)
        except Exception:
            return None
        return VideoState(**info) if info else None

    def stop_video(self) -> None:
        if self._frame is not None:
            try:
                self._frame.evaluate(_STOP_JS)
            except Exception:
                pass

    def close(self) -> None:
        for closer in (lambda: self._ctx and self._ctx.close(), lambda: self._pw and self._pw.stop()):
            try:
                closer()
            except Exception:
                pass
        self._ctx = self._pw = self._page = self._frame = None
