"""OBS Studio 녹화 어댑터 (F06). obs-websocket v5 (OBS 28+ 내장) 사용.

OBS 미설치/연결 실패는 ObsUnavailableError 로만 알리고, 다른 기능에는 영향을 주지 않는다.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)


class ObsUnavailableError(Exception):
    pass


class Recorder(Protocol):
    def connect(self) -> str: ...
    def start_recording(self) -> None: ...
    def stop_recording(self) -> Path: ...
    def is_recording(self) -> bool: ...
    def disconnect(self) -> None: ...


class ObsWebsocketRecorder:
    def __init__(self, host: str = "localhost", port: int = 4455, password: str | None = None,
                 scene: str | None = None, timeout: float = 5.0):
        self.host, self.port, self.scene, self.timeout = host, port, scene, timeout
        self._password = password  # 로그/예외 메시지에 절대 포함하지 않음
        self._client = None

    def connect(self) -> str:
        try:
            import obsws_python as obs  # type: ignore
        except ImportError as e:
            raise ObsUnavailableError("obsws-python 패키지가 설치되어 있지 않습니다 (pip install obsws-python)") from e
        try:
            self._client = obs.ReqClient(host=self.host, port=self.port, password=self._password or "",
                                         timeout=self.timeout)
            v = self._client.get_version()
        except Exception as e:  # 연결 거부, 인증 실패 등
            self._client = None
            raise ObsUnavailableError(
                f"OBS({self.host}:{self.port})에 연결할 수 없습니다. OBS 실행 여부와 "
                f"도구 → WebSocket 서버 설정을 확인하세요. ({type(e).__name__})"
            ) from None
        info = f"OBS {v.obs_version} / obs-websocket {v.obs_web_socket_version}"
        log.info("OBS 연결: %s", info)
        return info

    def _require(self):
        if self._client is None:
            raise ObsUnavailableError("OBS에 연결되어 있지 않습니다")
        return self._client

    def start_recording(self) -> None:
        c = self._require()
        if self.scene:
            c.set_current_program_scene(self.scene)
        if self.is_recording():
            raise ObsUnavailableError("OBS가 이미 녹화 중입니다. 다른 녹화를 먼저 종료하세요.")
        c.start_record()
        # 녹화가 실제로 시작될 때까지 잠시 확인
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.is_recording():
                return
            time.sleep(0.2)
        raise ObsUnavailableError("OBS 녹화가 시작되지 않았습니다")

    def stop_recording(self) -> Path:
        resp = self._require().stop_record()
        return Path(resp.output_path)

    def is_recording(self) -> bool:
        return bool(self._require().get_record_status().output_active)

    def disconnect(self) -> None:
        if self._client is not None:
            try:
                self._client.disconnect()
            except Exception:
                pass
            self._client = None
