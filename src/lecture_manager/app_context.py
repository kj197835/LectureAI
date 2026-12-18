"""UI/CLI 공용 조립 코드: 설정·DB·로깅·어댑터 팩토리."""

from __future__ import annotations

import logging
import re
from logging.handlers import RotatingFileHandler

from lecture_manager.acquisition.obs_capture import ObsWebsocketRecorder
from lecture_manager.acquisition.obs_setup import resolve_connection
from lecture_manager.browser.chrome_session import PlaywrightChromeController
from lecture_manager.config import AppSettings, get_obs_password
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

    def make_browser(self) -> PlaywrightChromeController:
        return PlaywrightChromeController(self.settings.chrome_profile, self.settings.login_url_patterns,
                                          channel=self.settings.browser_channel)
