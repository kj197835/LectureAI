"""앱 설정. 비밀번호·쿠키 같은 인증정보는 이 파일(JSON)에 저장하지 않는다."""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from lecture_manager.platform_utils import default_root
from lecture_manager.storage.paths import write_json

OBS_PASSWORD_ENV = "OBS_WEBSOCKET_PASSWORD"
KEYRING_SERVICE = "lecture_manager.obs"


@dataclass
class AppSettings:
    root_path: Path = field(default_factory=default_root)
    obs_host: str = "localhost"
    obs_port: int = 4455
    obs_scene: str | None = None  # 지정하면 녹화 시작 전에 이 장면으로 전환
    obs_timeout_seconds: float = 5.0
    # 같은 PC의 OBS 라면 OBS 설정 파일에서 포트·비밀번호를 자동으로 읽는다 (직접 입력하면 False)
    obs_auto_detect: bool = True
    obs_path: str | None = None  # 기본 위치가 아닌 곳에 설치한 OBS 실행 파일
    chrome_profile_dir: Path | None = None  # None이면 <root>/settings/chrome_profile
    media_dir: Path | None = None  # 영상 저장 폴더. None이면 <root>/projects (앱 데이터·DB 위치와는 별개)
    # Playwright 브라우저 채널: "chrome"(설치된 Chrome), "msedge", 또는 null(Playwright 내장 Chromium)
    browser_channel: str | None = "chrome"
    login_url_patterns: list[str] = field(
        default_factory=lambda: ["login", "signin", "sign_in", "sign-in", "wp-login", "/auth"]
    )
    # 녹화 용량 추정치 (1080p, 약 5 Mbps ≈ 37.5 MB/분)
    estimated_mb_per_minute: float = 40.0
    min_free_space_mb: int = 2048

    @property
    def projects_dir(self) -> Path:
        return Path(self.media_dir) if self.media_dir else self.default_projects_dir

    @property
    def default_projects_dir(self) -> Path:
        return Path(self.root_path) / "projects"

    @property
    def settings_dir(self) -> Path:
        return Path(self.root_path) / "settings"

    @property
    def db_path(self) -> Path:
        return self.settings_dir / "lecture_manager.sqlite3"

    @property
    def chrome_profile(self) -> Path:
        return Path(self.chrome_profile_dir) if self.chrome_profile_dir else self.settings_dir / "chrome_profile"

    @property
    def dedicated_browser_dir(self) -> Path:
        """전용 브라우저 프로그램 파일 (다시 내려받을 수 있음)."""
        return self.settings_dir / "browser"

    @property
    def dedicated_browser_profile(self) -> Path:
        """전용 브라우저의 로그인 상태. Chrome 프로필과 섞지 않는다."""
        return self.settings_dir / "browser_profile"

    # ---- persistence -------------------------------------------------
    @classmethod
    def load(cls, root: Path | None = None) -> "AppSettings":
        root = Path(root or os.environ.get("LECTURE_MANAGER_ROOT") or default_root()).expanduser()
        path = root / "settings" / "settings.json"
        settings = cls(root_path=root)
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            for key, value in data.items():
                if hasattr(settings, key):
                    if key in ("root_path", "chrome_profile_dir", "media_dir") and value:
                        value = Path(value)
                    setattr(settings, key, value)
        return settings

    def save(self) -> Path:
        self.settings_dir.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        for key in ("root_path", "chrome_profile_dir", "media_dir"):
            if data[key] is not None:
                data[key] = str(data[key])
        path = self.settings_dir / "settings.json"
        write_json(path, data)
        return path


def get_obs_password() -> str | None:
    """OBS WebSocket 비밀번호: 환경변수 → OS 자격 증명 저장소(Windows 자격 증명 관리자 / macOS 키체인, keyring) 순으로 찾는다."""
    value = os.environ.get(OBS_PASSWORD_ENV)
    if value:
        return value
    try:
        import keyring  # type: ignore

        return keyring.get_password(KEYRING_SERVICE, "password")
    except Exception:
        return None


def set_obs_password(password: str) -> None:
    import keyring  # type: ignore

    keyring.set_password(KEYRING_SERVICE, "password", password)
