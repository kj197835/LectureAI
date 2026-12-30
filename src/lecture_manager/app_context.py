"""UI/CLI 공용 조립 코드: 설정·DB·로깅·어댑터 팩토리."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler

from lecture_manager.acquisition.obs_capture import ObsWebsocketRecorder
from lecture_manager.acquisition.obs_setup import connect_or_launch, resolve_connection
from lecture_manager.browser import chromium
from lecture_manager.browser.chrome_session import PlaywrightChromeController
from lecture_manager.config import AppSettings, get_obs_password
from lecture_manager.domain.models import RecordMode
from lecture_manager.storage.db import Database


class RedactingFilter(logging.Filter):
    """로그에 비밀번호·토큰·쿠키 형태의 값이 섞이면 가린다 (요구사항서 10장)."""

    _pattern = re.compile(r"(?i)(password|passwd|pwd|token|cookie|session|authorization)(\s*[=:]\s*)([^\s&;,]+)")

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        redacted = self._pattern.sub(r"\1\2***", msg)
        if redacted != msg:
            record.msg, record.args = redacted, ()
        return True


def setup_logging(settings: AppSettings) -> None:
    log_dir = settings.settings_dir / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(log_dir / "lecture_manager.log", maxBytes=5_000_000, backupCount=5,
                                  encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    handler.addFilter(RedactingFilter())
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)


class AppContext:
    def __init__(self, settings: AppSettings | None = None):
        self.settings = settings or AppSettings.load()
        self.settings.projects_dir.mkdir(parents=True, exist_ok=True)
        setup_logging(self.settings)
        self.db = Database(self.settings.db_path)
        interrupted = self.db.mark_interrupted_jobs()
        if interrupted:
            logging.getLogger(__name__).warning("중단된 작업 %d건을 'interrupted'로 표시했습니다", interrupted)

    def make_recorder(self) -> ObsWebsocketRecorder:
        s = self.settings
        p = resolve_connection(s.obs_host, s.obs_port, get_obs_password(), s.obs_auto_detect)
        return ObsWebsocketRecorder(p.host, p.port, p.password, s.obs_scene, s.obs_timeout_seconds)

    def connect_obs(self, recorder_factory, log_fn, cancelled=lambda: False):
        """녹화 직전 OBS 연결. 이 PC 의 OBS 가 꺼져 있으면 직접 실행하고 연결될 때까지 기다린다."""
        s = self.settings
        return connect_or_launch(recorder_factory, s.obs_host, s.obs_path, log_fn, cancelled=cancelled)

    def make_browser(self) -> PlaywrightChromeController:
        return PlaywrightChromeController(self.settings.chrome_profile, self.settings.login_url_patterns,
                                          channel=self.settings.browser_channel)

    def make_dedicated_browser(self) -> PlaywrightChromeController:
        s = self.settings
        exe = chromium.installed_exe(s.dedicated_browser_dir)
        if exe is None:
            raise RuntimeError("전용 브라우저가 설치되어 있지 않습니다. 설정에서 '전용 브라우저로 녹화'를 적용해 설치한 뒤 다시 시도하세요.")
        return PlaywrightChromeController(s.dedicated_browser_profile, s.login_url_patterns, channel=None,
                                          executable=exe, label="전용 브라우저")

    def browser_factory(self, mode: RecordMode):
        return self.make_dedicated_browser if mode == RecordMode.BROWSER else self.make_browser
