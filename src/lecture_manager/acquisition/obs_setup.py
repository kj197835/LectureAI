"""OBS 찾기·연결 도우미 (Windows / macOS).

사용자가 포트·비밀번호를 몰라도 연결할 수 있게 한다.
  1) 설치 확인: 기본 설치 경로, Windows 레지스트리, PATH, 사용자가 지정한 경로
  2) 실행 확인: 프로세스 목록
  3) WebSocket 설정 읽기: OBS 자신의 설정 파일(plugin_config/obs-websocket/config.json)에서 켜짐 여부·포트·비밀번호
  4) 실제 연결 시험

비밀번호는 OBS 설정 파일에서 연결할 때만 읽고, 이 앱의 설정 파일·로그에는 남기지 않는다.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from lecture_manager.platform_utils import IS_MAC, IS_WINDOWS, clean_dll_search_for_children, no_window_flags

log = logging.getLogger(__name__)

DOWNLOAD_URL = "https://obsproject.com/download"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def install_command() -> str | None:
    if IS_WINDOWS:
        return "winget install OBSProject.OBSStudio"
    if IS_MAC:
        return "brew install --cask obs"
    return None


# ---- 1) 설치 위치 ------------------------------------------------------
def _registry_install_dirs() -> list[Path]:
    if not IS_WINDOWS:
        return []
    import winreg

    dirs = []
    for key_path in (r"SOFTWARE\OBS Studio", r"SOFTWARE\WOW6432Node\OBS Studio"):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key_path) as key:
                value = winreg.QueryValue(key, None)
                if value:
                    dirs.append(Path(value))
        except OSError:
            continue
    return dirs


def candidate_paths() -> list[Path]:
    if IS_WINDOWS:
        roots = [Path(os.environ.get(v, "")) for v in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")
                 if os.environ.get(v)]
        dirs = _registry_install_dirs() + [r / "obs-studio" for r in roots]
        return [d / "bin" / "64bit" / "obs64.exe" for d in dirs]
    if IS_MAC:
        return [Path("/Applications/OBS.app"), Path.home() / "Applications" / "OBS.app"]
    return [Path("/usr/bin/obs"), Path("/usr/local/bin/obs")]


def find_obs(custom_path: str | Path | None = None) -> Path | None:
    """OBS 실행 파일(Windows: obs64.exe, macOS: OBS.app) 위치. 없으면 None."""
    if custom_path and Path(custom_path).exists():
        return Path(custom_path)
    for p in candidate_paths():
        if p.exists():
            return p
    import shutil

    found = shutil.which("obs64" if IS_WINDOWS else "obs")
    return Path(found) if found else None


# ---- 2) 실행 여부 ------------------------------------------------------
def is_obs_running() -> bool:
    try:
        if IS_WINDOWS:
            out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq obs64.exe", "/NH"], capture_output=True,
                                 text=True, timeout=10, creationflags=no_window_flags()).stdout
            return "obs64.exe" in out.lower()
        name = "OBS" if IS_MAC else "obs"
        return subprocess.run(["pgrep", "-x", name], capture_output=True, timeout=10).returncode == 0
    except Exception as e:  # 확인 실패는 '실행 안 함'으로 보고 연결 시험에 맡긴다
        log.debug("OBS 프로세스 확인 실패: %s", type(e).__name__)
        return False


def launch_obs(path: Path) -> None:
    """OBS 실행. Windows 의 OBS 는 작업 폴더가 bin\\64bit 이어야 언어 파일을 찾는다."""
    with clean_dll_search_for_children():
        if IS_MAC:
            subprocess.Popen(["open", "-a", str(path)])
        else:
            subprocess.Popen([str(path)], cwd=str(path.parent))


# ---- 3) OBS WebSocket 설정 ----------------------------------------------
def obs_config_dir() -> Path:
    if IS_WINDOWS:
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "obs-studio"
    if IS_MAC:
        return Path.home() / "Library" / "Application Support" / "obs-studio"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "obs-studio"


def websocket_config_path(config_dir: Path | None = None) -> Path:
    return (config_dir or obs_config_dir()) / "plugin_config" / "obs-websocket" / "config.json"


@dataclass
class WebSocketConfig:
    enabled: bool
    port: int
    auth_required: bool
    password: str = field(default="", repr=False)  # repr/로그에 노출하지 않음


def read_websocket_config(config_dir: Path | None = None) -> WebSocketConfig | None:
    path = websocket_config_path(config_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return WebSocketConfig(
        enabled=bool(data.get("server_enabled", False)),
        port=int(data.get("server_port", 4455) or 4455),
        auth_required=bool(data.get("auth_required", False)),
        password=str(data.get("server_password") or ""),
    )


def enable_websocket(config_dir: Path | None = None) -> None:
    """OBS 가 꺼져 있을 때 WebSocket 서버를 켜 둔다 (다음 OBS 실행부터 적용).

    OBS 가 실행 중이면 종료할 때 자기 설정으로 덮어쓰므로 거부한다.
    다른 설정(포트·비밀번호·인증)은 그대로 둔다.
    """
    if is_obs_running():
        raise RuntimeError("OBS가 실행 중입니다. OBS 메뉴 도구 → WebSocket 서버 설정에서 직접 켜거나, OBS를 종료한 뒤 다시 시도하세요.")
    path = websocket_config_path(config_dir)
    if not path.exists():
        raise RuntimeError("OBS 설정 파일이 아직 없습니다. OBS를 한 번 실행했다가 종료한 뒤 다시 시도하세요.")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["server_enabled"] = True
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=4), encoding="utf-8")
    tmp.replace(path)


# ---- 연결 정보 결정 ---------------------------------------------------------
@dataclass
class ConnectionParams:
    host: str
    port: int
    password: str | None = field(default=None, repr=False)
    source: str = "settings"  # "obs_config" | "settings"


def resolve_connection(host: str, port: int, stored_password: str | None, auto_detect: bool,
                       config_dir: Path | None = None) -> ConnectionParams:
    """자동 감지가 켜져 있고 같은 PC의 OBS 라면 OBS 설정 파일의 포트·비밀번호를 쓴다."""
    if auto_detect and host.strip().lower() in LOCAL_HOSTS:
        cfg = read_websocket_config(config_dir)
        if cfg is not None:
            password = cfg.password if cfg.auth_required else None
            return ConnectionParams(host, cfg.port, password, "obs_config")
    return ConnectionParams(host, port, stored_password, "settings")


# ---- 4) 종합 진단 -------------------------------------------------------
STEP_INSTALL, STEP_LAUNCH, STEP_ENABLE, STEP_CONNECT, STEP_SCENE, STEP_OK = (
    "install", "launch", "enable_websocket", "connect", "scene", "ok")


@dataclass
class ObsDiagnosis:
    local: bool
    exe_path: Path | None = None
    running: bool = False
    ws: WebSocketConfig | None = None
    connected: bool = False
    version: str = ""
    error: str = ""
    scene: str = ""
    scene_sources: int | None = None

    @property
    def installed(self) -> bool:
        return self.exe_path is not None or self.running or self.connected

    @property
    def next_step(self) -> str:
        if self.connected:
            return STEP_SCENE if self.scene_sources == 0 else STEP_OK
        if not self.local:
            return STEP_CONNECT
        if not self.installed:
            return STEP_INSTALL
        if self.ws is not None and not self.ws.enabled:
            return STEP_ENABLE
        if not self.running:
            return STEP_LAUNCH
        return STEP_CONNECT


def diagnose(host: str, make_recorder: Callable[[], object], custom_path: str | None = None,
             config_dir: Path | None = None) -> ObsDiagnosis:
    """make_recorder: connect()/scene_info()/disconnect() 를 가진 녹화기를 만드는 함수."""
    local = host.strip().lower() in LOCAL_HOSTS
    d = ObsDiagnosis(local=local)
    if local:
        d.exe_path = find_obs(custom_path)
        d.running = is_obs_running()
        d.ws = read_websocket_config(config_dir)
        if not d.running or (d.ws is not None and not d.ws.enabled):
            return d  # 연결해 봐야 실패하므로 바로 안내
    rec = make_recorder()
    try:
        d.version = rec.connect()
        d.connected = True
        try:
            d.scene, d.scene_sources = rec.scene_info()
        except Exception:
            pass
    except Exception as e:
        d.error = str(e)
    finally:
        try:
            rec.disconnect()
        except Exception:
            pass
    return d


def describe(d: ObsDiagnosis) -> str:
    """현재 상태에서 사용자가 할 일을 한국어로 안내."""
    step = d.next_step
    if step == STEP_INSTALL:
        cmd = install_command()
        lines = ["OBS Studio가 설치되어 있지 않습니다.",
                 "1. 'OBS 다운로드' 버튼으로 공식 사이트에서 설치하세요."]
        if cmd:
            lines.append(f"   (또는 터미널에서: {cmd})")
        lines += ["2. 설치 후 OBS를 한 번 실행하면 '자동 구성 마법사'가 뜹니다. '녹화에 최적화'를 고르면 됩니다.",
                  "3. 이 창에서 '다시 확인'을 누르세요.",
                  "다른 위치에 설치했다면 'OBS 위치 지정'으로 실행 파일을 골라 주세요."]
        return "\n".join(lines)
    if step == STEP_ENABLE:
        return ("OBS 원격 제어(WebSocket)가 꺼져 있습니다.\n"
                "· OBS가 꺼져 있으면 'WebSocket 자동 켜기'를 누르세요.\n"
                "· OBS가 켜져 있으면 OBS 메뉴 도구 → WebSocket 서버 설정에서 '서버 활성화'를 체크하세요.\n"
                "포트·비밀번호는 이 앱이 OBS 설정에서 자동으로 읽습니다.")
    if step == STEP_LAUNCH:
        return "OBS가 설치되어 있지만 실행 중이 아닙니다. 'OBS 실행'을 누르세요. 실행되면 자동으로 연결을 확인합니다."
    if step == STEP_CONNECT:
        hint = ("OBS 메뉴 도구 → WebSocket 서버 설정에서 '서버 활성화'가 체크되어 있는지 확인하세요."
                if d.local else "OBS가 있는 PC의 주소·포트·비밀번호를 아래 '직접 입력'에 넣어 주세요.")
        return f"OBS에 연결하지 못했습니다.\n{hint}\n\n{d.error}".strip()
    if step == STEP_SCENE:
        return (f"연결되었습니다 ({d.version}).\n"
                f"하지만 현재 장면 '{d.scene}'에 소스가 없어 녹화하면 검은 화면이 됩니다.\n"
                "'장면 자동 구성'을 누르면 녹화 전용 장면(화면 캡처 + 소리)을 만들어 줍니다.\n"
                "직접 하려면 OBS 소스 목록에서 + → '디스플레이 캡처'(macOS: '화면 캡처')를 추가하세요."
                + ("\nmacOS: 시스템 설정 → 개인정보 보호 및 보안 → 화면 기록에서 OBS를 허용해야 합니다." if IS_MAC else ""))
    scene = f" · 장면 '{d.scene}' (소스 {d.scene_sources}개)" if d.scene else ""
    return f"연결되었습니다. 녹화 준비 완료.\n{d.version}{scene}"


# ---- 녹화 시작 시: 연결 → (안 되면) OBS 자동 실행 후 연결 ---------------------
def connect_or_launch(make_recorder: Callable[[], object], host: str, custom_path: str | None = None,
                      log_fn: Callable[[str], None] = lambda m: None, wait_seconds: float = 180,
                      poll_seconds: float = 2, cancelled: Callable[[], bool] = lambda: False,
                      sleep: Callable[[float], None] = time.sleep, config_dir: Path | None = None):
    """연결된 녹화기를 돌려준다.

    - 바로 연결되면 그대로 사용
    - 이 PC 의 OBS 가 설치돼 있지만 꺼져 있으면: (WebSocket 이 꺼져 있으면 켜 두고) OBS 를 실행한 뒤
      연결될 때까지 기다린다
    - 설치돼 있지 않으면 ObsNotInstalledError, 그 밖에는 ObsUnavailableError
    """
    from lecture_manager.acquisition.obs_capture import ObsNotInstalledError, ObsUnavailableError

    rec = make_recorder()
    try:
        log_fn(rec.connect())
        return rec
    except ObsUnavailableError as first:
        if host.strip().lower() not in LOCAL_HOSTS:
            raise  # 다른 PC 의 OBS 는 이 앱이 실행할 수 없다
        error = first
    running = is_obs_running()
    exe = find_obs(custom_path)
    if exe is None and not running:
        raise ObsNotInstalledError("OBS가 설치되어 있지 않아 녹화할 수 없습니다. "
                                   "OBS를 설치한 뒤 '미완료 다시 시작'을 누르세요. (공개 영상 다운로드는 OBS 없이 됩니다)")
    ws = read_websocket_config(config_dir)
    if running:
        if ws is not None and not ws.enabled:
            raise ObsUnavailableError("OBS의 WebSocket 서버가 꺼져 있습니다. OBS를 종료하면 자동으로 켜고 다시 실행합니다. "
                                      "또는 OBS 메뉴 도구 → WebSocket 서버 설정에서 켜세요.")
        log_fn("OBS가 실행 중이지만 아직 연결되지 않았습니다. 잠시 기다립니다…")
    else:
        if ws is not None and not ws.enabled:
            enable_websocket(config_dir)
            log_fn("OBS WebSocket 서버를 켰습니다 (녹화 제어에 필요)")
        launch_obs(exe)
        log_fn(f"OBS가 실행되어 있지 않아 직접 실행했습니다: {exe}")
    start = time.monotonic()
    deadline = start + wait_seconds
    next_note = start + 20
    while time.monotonic() < deadline and not cancelled():
        sleep(poll_seconds)
        if time.monotonic() >= next_note:  # OBS 는 PC 에 따라 시작에 1분 이상 걸리기도 한다 (인코더 확인)
            log_fn(f"OBS가 아직 시작 중입니다… ({time.monotonic() - start:.0f}초)")
            next_note += 20
        rec = make_recorder()  # OBS 가 막 만든 WebSocket 설정(포트·비밀번호)을 다시 읽는다
        try:
            log_fn(rec.connect())
            return rec
        except ObsUnavailableError as e:
            error = e
    if ws is None and not running and read_websocket_config(config_dir) is not None:
        raise ObsUnavailableError("OBS를 처음 실행했습니다. OBS 첫 실행 마법사를 마치고, "
                                  "설정 → 'OBS 연결 도우미'에서 WebSocket을 켠 뒤 '미완료 다시 시작'을 누르세요.")
    raise ObsUnavailableError(f"OBS를 실행했지만 {wait_seconds:.0f}초 안에 연결되지 않았습니다. "
                              f"OBS 창에 열린 안내창이 있으면 닫고 '미완료 다시 시작'을 누르세요. ({error})")
