"""Chrome 페이지 열기와 <video> 재생 제어 (F03).

- 전용 Chrome 프로필(영구 컨텍스트)을 사용하므로 사용자는 한 번 직접 로그인하면 된다.
  세션 쿠키는 Chrome 이 자체적으로(Windows DPAPI / macOS 키체인으로 암호화) 보관하며, 이 앱은 쿠키나 비밀번호를 읽거나 저장하지 않는다.
- 로그인 페이지로 이동되거나 401/403 이 오면 우회하지 않고 PageAccessError 로 알린다.
- DRM(EME) 이 적용된 영상은 감지만 하고 녹화하지 않는다.
"""

from __future__ import annotations

import json
import logging
import os
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Protocol

from lecture_manager.platform_utils import IS_MAC, IS_WINDOWS, clean_dll_search_for_children

log = logging.getLogger(__name__)


def hide_fullscreen_toolbar(profile_dir: Path) -> None:
    """macOS Chrome 은 전체화면에서도 기본으로 탭·주소창(도구 막대)을 보여 준다
    (보기 > '전체 화면 모드에서 항상 도구 막대 표시'). 녹화용 프로필에서만 이 설정을 꺼서 탭·주소창이 녹화되지 않게 한다.
    Chrome 이 이 프로필로 실행 중이 아닐 때(시작 직전) 불러야 한다. 실패해도 녹화는 진행한다."""
    prefs = Path(profile_dir) / "Default" / "Preferences"
    try:
        data = json.loads(prefs.read_text(encoding="utf-8")) if prefs.exists() else {}
        browser = data.setdefault("browser", {}) if isinstance(data, dict) else None
        if not isinstance(browser, dict):
            log.warning("Chrome 설정 파일 형식을 알 수 없어 전체화면 도구 막대 설정을 건너뜁니다")
            return
        if browser.get("show_fullscreen_toolbar") is False:
            return
        browser["show_fullscreen_toolbar"] = False
        prefs.parent.mkdir(parents=True, exist_ok=True)
        tmp = prefs.with_name("Preferences.lectureai-tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, prefs)
    except (OSError, ValueError) as e:
        log.warning("Chrome 전체화면 도구 막대 설정 실패: %s", type(e).__name__)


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
    def prepare_video(self, fullscreen: bool) -> None: ...
    def hold_frame(self) -> None: ...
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
  if (window.__lmEnded) return window.__lmEnded;
  const v = window.__lmVideo;
  if (!v || !v.isConnected) return null;
  return {
    duration: Number.isFinite(v.duration) ? v.duration : null,
    current_time: v.currentTime, paused: v.paused, ended: v.ended,
    ready_state: v.readyState, drm: !!v.mediaKeys
  };
}
"""

# 전체화면이 막힌 경우(iframe 권한 정책 등)의 대안: 영상과 그 영상을 담은 iframe 들을 창 전체로 키운다.
# 원래 style 은 data-lm-style 에 보관했다가 _UNFILL_JS 로 되돌린다.
_FILL_JS = """
(el) => {
  if (!el.hasAttribute('data-lm-style')) el.setAttribute('data-lm-style', el.getAttribute('style') || '');
  el.style.cssText += ';position:fixed!important;left:0!important;top:0!important;right:auto!important;' +
    'bottom:auto!important;width:100vw!important;height:100vh!important;max-width:none!important;' +
    'max-height:none!important;margin:0!important;border:0!important;transform:none!important;' +
    'z-index:2147483647!important;background:#000!important;' +
    (el.tagName === 'VIDEO' ? 'object-fit:contain!important;' : '');
}
"""

_UNFILL_JS = """
() => {
  for (const el of document.querySelectorAll('[data-lm-style]')) {
    const old = el.getAttribute('data-lm-style');
    if (old) el.setAttribute('style', old); else el.removeAttribute('style');
    el.removeAttribute('data-lm-style');
  }
}
"""

_PREPARE_JS = """
async (fullscreen) => {
  const v = window.__lmVideo;
  if (!v || !v.isConnected) throw Error("영상이 사라졌습니다");
  window.__lmGuard?.abort();
  const guard = window.__lmGuard = new AbortController();
  window.__lmEnded = null;
  window.__lmPlaying = false;
  // 같은 플레이어가 종료 직후 다음 영상을 자동 재생해도 첫 종료 이벤트를 보존한다.
  document.addEventListener("ended", e => {
    if (e.target !== v || !window.__lmPlaying) return;
    window.__lmEnded = {
      duration: Number.isFinite(v.duration) ? v.duration : null,
      current_time: v.currentTime, paused: true, ended: true,
      ready_state: v.readyState, drm: !!v.mediaKeys
    };
  }, {capture:true, signal:guard.signal});
  document.addEventListener("play", e => {
    if (e.target instanceof HTMLVideoElement && (window.__lmEnded || !window.__lmPlaying))
      e.target.pause();
  }, {capture:true, signal:guard.signal});
  v.pause();
  if (v.currentTime > 0 || v.ended) v.currentTime = 0;
  if (fullscreen && !document.fullscreenElement) {
    try { await v.requestFullscreen(); } catch (e) {}
  }
}
"""

_PLAY_JS = """
async (fullscreen) => {
  const v = window.__lmVideo;
  if (!v || !v.isConnected) throw Error("영상이 사라졌습니다");
  if (window.__lmEnded) return;
  window.__lmPlaying = true;
  v.muted = false; v.volume = 1;
  if (fullscreen && !document.fullscreenElement) {
    try { await v.requestFullscreen(); } catch (e) {}
  }
  let timer;
  try {
    await Promise.race([v.play(), new Promise((_, reject) => {
      timer = setTimeout(() => reject(Error("재생 시작 시간 초과")), 10000);
    })]);
  } finally { clearTimeout(timer); }
}
"""

_STOP_JS = """
async () => {
  window.__lmGuard?.abort();
  window.__lmEnded = null;
  const v = window.__lmVideo;
  if (v) { try { v.pause(); } catch (e) {} }
  if (document.fullscreenElement) { try { await document.exitFullscreen(); } catch (e) {} }
}
"""


# 창 녹화: OBS 가 이 창을 정확히 고르도록 제목을 잠시 고유한 값으로 붙잡아 둔다 (페이지가 제목을 바꿔도 유지).
_HOLD_TITLE_JS = """
(title) => {
  clearInterval(window.__lmTitleTimer);
  window.__lmTitle ??= document.title;
  document.title = title;
  window.__lmTitleTimer = setInterval(() => { if (document.title !== title) document.title = title; }, 50);
}
"""

_RELEASE_TITLE_JS = """
() => {
  clearInterval(window.__lmTitleTimer);
  if (window.__lmTitle !== undefined) { document.title = window.__lmTitle; delete window.__lmTitle; }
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


class PlaywrightChromeController:
    def __init__(self, profile_dir: Path, login_url_patterns: list[str] | None = None,
                 nav_timeout_ms: int = 60_000, channel: str | None = "chrome",
                 executable: Path | None = None, label: str = "Chrome"):
        """executable 을 주면 설치된 Chrome(channel) 대신 그 브라우저를 쓴다. label 은 안내 문구에 쓰는 이름."""
        self.channel = channel
        self.executable = executable
        self.label = label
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
        if IS_MAC:
            hide_fullscreen_toolbar(self.profile_dir)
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
                str(self.profile_dir), channel=None if self.executable else self.channel or None,
                executable_path=str(self.executable) if self.executable else None, headless=False, no_viewport=True,
                args=args, ignore_default_args=ignore, chromium_sandbox=True,
            )
        except Exception as e:
            self._pw.stop()
            self._pw = None
            raise RuntimeError(f"{self.label} 녹화 창을 시작하지 못했습니다. 이 앱이 두 개 실행 중이거나 {self.label} 녹화 창이 "
                               f"따로 남아 있으면 닫은 뒤 다시 시도하세요. ({type(e).__name__})") from None
        self._closed = False
        self._ctx.on("close", lambda *_: setattr(self, "_closed", True))  # 사용자가 Chrome 창을 닫음
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()

    def is_alive(self) -> bool:
        """Chrome 이 아직 열려 있는지. 녹화에 쓸 탭이 닫혔으면 남은 탭(없으면 새 탭)으로 바꾼다."""
        if self._ctx is None or getattr(self, "_closed", True):
            return False
        try:
            if self._page is None or self._page.is_closed():
                pages = [pg for pg in self._ctx.pages if not pg.is_closed()]
                self._page = pages[0] if pages else self._ctx.new_page()
                self._frame = None
            self._page.evaluate("1")
            return True
        except Exception:
            return False

    def open_tabs(self, urls: list[str]) -> None:
        """로그인용: 첫 주소는 현재 탭(비어 있으면)에, 나머지는 새 탭에 연다."""
        for i, url in enumerate(urls):
            page = self._page if i == 0 and self._page.url in ("about:blank", "") else self._ctx.new_page()
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=self.nav_timeout_ms)
            except Exception as e:
                log.info("로그인 페이지 열기 실패 (%s): %s", url, type(e).__name__)
        self._page.bring_to_front()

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
                                  f"로그인이 필요합니다. 열린 {self.label} 창에서 직접 로그인한 뒤 '재개'를 누르세요.")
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
                                  f"로그인 화면이 표시되었습니다. 열린 {self.label} 창에서 직접 로그인한 뒤 '재개'를 누르세요.")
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

    def prepare_video(self, fullscreen: bool) -> None:
        self._page.bring_to_front()
        self._raise_window()
        if self._frame is not None:
            self._frame.evaluate(_PREPARE_JS, fullscreen)
            if fullscreen:
                self._ensure_fullscreen()

    def prepare_window(self, title: str, width: int, height: int) -> dict:
        """창만 녹화할 준비: 창 모드에서 영상을 페이지 영역에 채우고 창 제목을 title 로 바꾼다.

        전체화면으로 바꾸거나 창을 맨 앞으로 올리지 않는다. 페이지 영역은 녹화 크기(width x height 픽셀)에 맞추되
        화면보다 크면 비율만 맞춘다. OBS 가 영상 영역만 남길 수 있도록 페이지 영역 크기와 영상 위치(실제 픽셀)를 돌려준다.
        """
        page = self._page
        page.bring_to_front()
        self._set_window_state("normal")
        if self._frame is not None:
            self._frame.evaluate(_PREPARE_JS, False)
            self._window_filled = True
            self._fill_video()
        self._fit_window(width, height)
        page.evaluate(_HOLD_TITLE_JS, title)
        m = page.evaluate("() => ({w: innerWidth, h: innerHeight, s: devicePixelRatio})")
        box = None
        if self._frame is not None:
            box = self._frame.evaluate_handle("() => window.__lmVideo").as_element().bounding_box()
        box = box or {"x": 0, "y": 0, "width": m["w"], "height": m["h"]}
        s = m["s"]
        return {"width": m["w"] * s, "height": m["h"] * s,
                "box": tuple(box[k] * s for k in ("x", "y", "width", "height"))}

    def release_title(self) -> None:
        self._page.evaluate(_RELEASE_TITLE_JS)

    def window_minimized(self) -> bool:
        return self._window_bounds().get("windowState") == "minimized"

    def _fit_window(self, width: int, height: int) -> None:
        """페이지 영역이 width x height 픽셀(화면보다 크면 같은 비율로 축소)이 되게 창 크기를 바꾼다."""
        for _ in range(2):  # 창 테두리·주소창 크기는 바꾼 뒤에 정확해진다
            b = self._window_bounds()
            m = self._page.evaluate("() => ({w: innerWidth, h: innerHeight, s: devicePixelRatio, "
                                    "aw: screen.availWidth, ah: screen.availHeight, "
                                    "ax: screen.availLeft || 0, ay: screen.availTop || 0})")
            extra_w, extra_h = b["width"] - m["w"], b["height"] - m["h"]
            w, h = width / m["s"], height / m["s"]
            scale = min(1.0, (m["aw"] - extra_w) / w, (m["ah"] - extra_h) / h)
            new_w, new_h = round(w * scale) + extra_w, round(h * scale) + extra_h
            left = min(max(b["left"], m["ax"]), m["ax"] + m["aw"] - new_w)
            top = min(max(b["top"], m["ay"]), m["ay"] + m["ah"] - new_h)
            cdp = self._ctx.new_cdp_session(self._page)
            try:
                window = cdp.send("Browser.getWindowForTarget")["windowId"]
                cdp.send("Browser.setWindowBounds", {"windowId": window, "bounds": {
                    "left": int(left), "top": int(top), "width": int(new_w), "height": int(new_h)}})
            finally:
                cdp.detach()
            time.sleep(0.3)

    def _fill_video(self) -> None:
        """영상과 그 영상을 담은 iframe 들을 페이지 영역 전체로 키운다."""
        video = self._frame.evaluate_handle("() => window.__lmVideo").as_element()
        if video is not None:
            video.evaluate(_FILL_JS)
        frame = self._frame
        while frame.parent_frame is not None:
            frame.frame_element().evaluate(_FILL_JS)
            frame = frame.parent_frame

    def play(self, fullscreen: bool) -> None:
        if self._frame is None:
            raise RuntimeError("재생할 영상이 선택되지 않았습니다")
        self._page.bring_to_front()
        self._frame.evaluate(_PLAY_JS, fullscreen)
        if fullscreen:
            self._ensure_fullscreen()

    def _ensure_fullscreen(self) -> None:
        """영상 전체화면이 거부됐으면(예: iframe 권한 정책) Chrome 창을 전체화면(F11 처럼)으로 바꾸고
        영상을 창 전체로 키운다. 탭·주소창이 녹화되지 않게 하기 위함."""
        if getattr(self, "_filled", False):
            return
        try:
            if self._frame.evaluate("() => !!document.fullscreenElement"):
                self._fill_screen_with_window()
                return
        except Exception:
            return
        try:
            self._set_window_state("fullscreen")
            self._settle_fullscreen()
            self._filled = True
            self._fill_video()
            log.info("영상 전체화면이 거부되어 Chrome 창 전체화면 + 영상 확대로 대신합니다")
        except Exception as e:
            log.warning("전체화면 대체 실패: %s", type(e).__name__)

    def _fill_screen_with_window(self) -> None:
        """영상 전체화면은 됐지만 Chrome 창 안에서만 커진 경우(탭 안 전체화면) Chrome 창도 전체화면으로 바꾼다.
        Playwright 는 모든 탭에 포커스 에뮬레이션(Emulation.setFocusEmulationEnabled)을 켜는데, Chrome 은 그 탭을
        '캡처 중'으로 보고 영상 전체화면을 화면이 아닌 창 안에만 띄운다(macOS 에서 확인). 그대로 두면 메뉴 막대·Dock·
        다른 창이 함께 녹화된다."""
        try:
            if self._window_bounds().get("windowState") == "fullscreen":
                return  # 진짜 전체화면
            self._set_window_state("fullscreen")
            self._settle_fullscreen()
            self._filled = True
            log.info("영상 전체화면이 Chrome 창 안에만 적용되어 Chrome 창도 전체화면으로 바꿉니다")
        except Exception as e:
            log.warning("Chrome 창 전체화면 전환 실패: %s", type(e).__name__)

    @staticmethod
    def _settle_fullscreen() -> None:
        """macOS 는 전체화면을 새 Space 로 옮기는 애니메이션(약 1초)이 있어, 끝나기 전에 녹화를 시작하지 않게 기다린다."""
        if IS_MAC:
            time.sleep(1.0)

    def _restore_view(self) -> None:
        filled = getattr(self, "_filled", False)
        if not filled and not getattr(self, "_window_filled", False):
            return
        self._filled = self._window_filled = False
        for frame in self._page.frames:
            try:
                frame.evaluate(_UNFILL_JS)
            except Exception:
                pass
        if not filled:
            return  # 창 녹화: 창 크기를 바꾸면 사용자가 쓰는 화면을 가리므로 그대로 둔다
        try:
            self._set_window_state("normal")
            self._set_window_state("maximized" if IS_WINDOWS else "normal")
        except Exception as e:
            log.warning("Chrome 창 복원 실패: %s", type(e).__name__)

    def _raise_window(self) -> None:
        """녹화할 Chrome 창을 화면 맨 앞으로. bring_to_front 는 탭만 바꾸고 창은 다른 창(이 앱, 다른 Chrome) 뒤에
        남을 수 있어, 그러면 OBS 는 앞에 있는 창을 녹화한다. 최소화했다가 되살리면 Windows 도 맨 앞으로 올린다."""
        try:
            state = self._window_bounds().get("windowState")
            if state == "fullscreen":
                self._set_window_state("normal")
                state = "maximized"
            self._set_window_state("minimized")
            self._set_window_state("normal")
            if state == "maximized" or IS_WINDOWS:
                self._set_window_state("maximized")
        except Exception as e:
            log.warning("Chrome 창을 앞으로 가져오지 못했습니다: %s", type(e).__name__)

    def _window_bounds(self) -> dict:
        cdp = self._ctx.new_cdp_session(self._page)
        try:
            window = cdp.send("Browser.getWindowForTarget")["windowId"]
            return cdp.send("Browser.getWindowBounds", {"windowId": window})["bounds"]
        finally:
            cdp.detach()

    def _set_window_state(self, state: str, settle_seconds: float = 3.0) -> None:
        """창 상태를 바꾸고 실제로 바뀔 때까지 잠시 기다린다.

        macOS 는 최소화한 창을 되살리는 동작이 애니메이션과 함께 비동기로 끝나므로, 곧바로 다음 상태(전체화면 등)를
        요청하면 Chrome 이 '최소화된 창은 먼저 복원하라'며 거부한다. macOS 의 'maximized'(확대)는 'normal' 로
        보고되기도 하므로 기다려도 바뀌지 않으면 그대로 진행한다.
        """
        cdp = self._ctx.new_cdp_session(self._page)
        try:
            window = cdp.send("Browser.getWindowForTarget")["windowId"]
            cdp.send("Browser.setWindowBounds", {"windowId": window, "bounds": {"windowState": state}})
            deadline = time.monotonic() + settle_seconds
            while time.monotonic() < deadline:
                current = cdp.send("Browser.getWindowBounds", {"windowId": window})["bounds"].get("windowState")
                if current == state or (current != "minimized" and state in ("normal", "maximized")):
                    return
                time.sleep(0.05)
        finally:
            cdp.detach()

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
        self._restore_view()

    def hold_frame(self) -> None:
        """후행 녹화 중에는 전체 화면을 유지한 채 다음 영상의 재생도 막는다."""
        if self._frame is not None:
            self._frame.evaluate("() => { window.__lmPlaying = false; window.__lmVideo?.pause(); }")

    def close(self) -> None:
        for closer in (lambda: self._ctx and self._ctx.close(), lambda: self._pw and self._pw.stop()):
            try:
                closer()
            except Exception:
                pass
        self._ctx = self._pw = self._page = self._frame = None


class SharedChrome:
    """앱이 켜져 있는 동안 녹화용 Chrome 하나를 계속 열어 둔다 ('Chrome 로그인' 창 = 녹화 창).

    로그인 상태 유지를 체크하지 않은 사이트의 로그인(세션 쿠키)은 Chrome 을 닫으면 사라지므로,
    로그인한 그 창을 닫지 않고 녹화에 그대로 쓴다. 사용자가 창을 닫으면 다음에 다시 연다.
    Playwright 동기 API 는 만든 스레드에서만 쓸 수 있어, 모든 호출을 전용 스레드 하나에서 실행한다.
    """

    def __init__(self, make_controller: Callable[[], "PlaywrightChromeController"]):
        self._make = make_controller
        self._ex = ThreadPoolExecutor(1, thread_name_prefix="recording-chrome")
        self._ctl = None

    def _run(self, fn, *args):
        return self._ex.submit(fn, *args).result()

    # ---- 전용 스레드에서 실행 ----
    def _ensure(self):
        if self._ctl is not None and self._ctl.is_alive():
            return self._ctl
        if self._ctl is not None:
            self._ctl.close()
            self._ctl = None
        ctl = self._make()
        ctl.start()
        self._ctl = ctl
        return ctl

    def _open_login(self, urls):
        self._ensure().open_tabs(urls)

    def _is_open(self) -> bool:
        return self._ctl is not None and self._ctl.is_alive()

    def _shutdown(self):
        if self._ctl is not None:
            self._ctl.close()
            self._ctl = None

    # ---- 다른 스레드(UI·수집)에서 호출 ----
    def open_for_login(self, urls: list[str]) -> Future:
        """창을 열고(이미 열려 있으면 앞으로) 로그인 페이지를 띄운다. UI 가 멈추지 않도록 Future 를 돌려준다."""
        return self._ex.submit(self._open_login, urls)

    def is_open(self) -> bool:
        return self._run(self._is_open)

    def controller(self) -> "BrowserController":
        """수집 실행기에 넘길 브라우저. close() 해도 창은 닫지 않는다."""
        return _SharedChromeHandle(self)

    def shutdown(self) -> None:
        """앱 종료 시: Chrome 을 닫고 전용 스레드를 끝낸다. 여러 번 불러도 된다."""
        if getattr(self, "_down", False):
            return
        self._down = True
        try:
            self._run(self._shutdown)
        finally:
            self._ex.shutdown(wait=False)


class _SharedChromeHandle:
    def __init__(self, shared: SharedChrome):
        self._s = shared

    def _call(self, name, *args):
        return self._s._run(lambda: getattr(self._s._ensure(), name)(*args))

    def start(self) -> None:
        self._s._run(self._s._ensure)

    def open(self, url: str) -> str:
        return self._call("open", url)

    def find_video(self, timeout: float) -> VideoState | None:
        return self._call("find_video", timeout)

    def prepare_video(self, fullscreen: bool) -> None:
        self._call("prepare_video", fullscreen)

    def prepare_window(self, title: str, width: int, height: int) -> dict:
        return self._call("prepare_window", title, width, height)

    def release_title(self) -> None:
        self._call("release_title")

    def window_minimized(self) -> bool:
        return self._call("window_minimized")

    def hold_frame(self) -> None:
        self._call("hold_frame")

    def play(self, fullscreen: bool) -> None:
        self._call("play", fullscreen)

    def video_state(self) -> VideoState | None:
        return self._call("video_state")

    def stop_video(self) -> None:
        self._s._run(lambda: self._s._ctl and self._s._ctl.stop_video())

    def close(self) -> None:
        """수집이 끝나도 창은 열어 둔다 (로그인 유지). 재생 중인 영상만 멈춘다."""
        try:
            self.stop_video()
        except Exception:
            pass
