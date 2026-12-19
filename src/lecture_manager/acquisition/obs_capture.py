"""OBS Studio 녹화 어댑터 (F06). obs-websocket v5 (OBS 28+ 내장) 사용.

OBS 미설치/연결 실패는 ObsUnavailableError 로만 알리고, 다른 기능에는 영향을 주지 않는다.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Protocol

from lecture_manager.platform_utils import main_display_uuid

log = logging.getLogger(__name__)

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}  # 주 모니터 UUID 는 이 PC 의 OBS 에만 맞다


RECORDING_SCENE = "LectureAI 녹화"
SCREEN_SOURCE = "LectureAI 화면"
AUDIO_SOURCE = "LectureAI 소리"
# Windows: monitor_capture / macOS 13+: screen_capture (ScreenCaptureKit), 이전: display_capture / Linux
SCREEN_CAPTURE_KINDS = ("monitor_capture", "screen_capture", "display_capture",
                        "pipewire-screen-capture-source", "xshm_input")
# 화면 캡처 소스에서 '어느 모니터'를 고르는 설정 이름 (비어 있으면 아무것도 캡처되지 않음 → 빈 화면 녹화)
MONITOR_PROPERTY = {"monitor_capture": "monitor_id", "screen_capture": "display_uuid", "display_capture": "display"}
_UNSET_MONITOR = {None, "", "DUMMY"}
# 녹화 파일 형식(OBS 프로필 RecFormat2). 하이브리드 MP4(OBS 30.2+)는 OBS 가 갑자기 꺼져도 그때까지의 파일을 살릴 수 있다.
RECORDING_FORMAT = "hybrid_mp4"
MP4_FORMATS = {"mp4", "hybrid_mp4", "fragmented_mp4"}
_HYBRID_MP4_SINCE = (30, 2)
DESKTOP_AUDIO_KINDS = ("wasapi_output_capture", "sck_audio_capture", "coreaudio_output_capture",
                       "pulse_output_capture")


class ObsUnavailableError(Exception):
    pass


class ObsStateUnknown(ObsUnavailableError):
    """녹화가 끝났는지 확인할 수 없어 다음 강의를 열면 안 된다."""


class ObsNotInstalledError(ObsUnavailableError):
    """이 PC 에 OBS 가 설치되어 있지 않음 → 설치 안내가 필요."""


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
                f"OBS({self.host}:{self.port})에 연결할 수 없습니다. "
                f"설정 → 'OBS 연결 도우미'에서 확인하세요. ({type(e).__name__})"
            ) from None
        info = f"OBS {v.obs_version} / obs-websocket {v.obs_web_socket_version}"
        log.info("OBS 연결: %s", info)
        return info

    def _require(self):
        if self._client is None:
            raise ObsUnavailableError("OBS에 연결되어 있지 않습니다")
        return self._client

    def scene_info(self) -> tuple[str, int]:
        """(녹화될 장면 이름, 그 장면의 소스 개수). 소스가 0개면 검은 화면이 녹화된다."""
        c = self._require()
        name = self.scene or c.get_current_program_scene().current_program_scene_name
        items = c.get_scene_item_list(name).scene_items
        return name, len(items)

    def setup_recording_scene(self, scene: str = RECORDING_SCENE) -> list[str]:
        """녹화 전용 장면을 만들고(있으면 재사용) 화면 캡처·소리를 넣은 뒤 현재 장면으로 바꾼다.

        사용자의 기존 장면은 건드리지 않는다. 한 일을 문장 목록으로 돌려준다.
        """
        c = self._require()
        done: list[str] = []
        if scene not in [s["sceneName"] for s in c.get_scene_list().scenes]:
            c.create_scene(scene)
            done.append(f"장면 '{scene}' 만들기")
        items = c.get_scene_item_list(scene).scene_items
        inputs = {i["inputName"]: i["inputKind"] for i in c.get_input_list().inputs}
        kinds = set(c.get_input_kind_list(True).input_kinds)

        video_kind = next((k for k in SCREEN_CAPTURE_KINDS if k in kinds), None)
        has_video = any(inputs.get(i["sourceName"]) in SCREEN_CAPTURE_KINDS for i in items)
        if not has_video:
            if video_kind is None:
                raise ObsUnavailableError("이 OBS에서 사용할 수 있는 화면 캡처 소스를 찾지 못했습니다. OBS에서 직접 추가하세요.")
            self._add_source(c, scene, SCREEN_SOURCE, video_kind, inputs)
            done.append("화면 캡처(주 모니터) 추가")
        for name, monitor in self.ensure_monitor_selected(scene):
            done.append(f"'{name}' 캡처 모니터 선택: {monitor}")
        for name in self.fit_to_canvas(scene):
            done.append(f"'{name}' 크기를 녹화 화면에 맞춤")

        # 소리: OBS 전역 '데스크톱 오디오'가 있으면 모든 장면에 녹음되므로 추가하지 않는다.
        if not c.get_special_inputs().desktop1:
            audio_kind = next((k for k in DESKTOP_AUDIO_KINDS if k in kinds), None)
            has_audio = any(inputs.get(i["sourceName"]) in DESKTOP_AUDIO_KINDS for i in items)
            if audio_kind and not has_audio:
                self._add_source(c, scene, AUDIO_SOURCE, audio_kind, inputs)
                done.append("데스크톱 소리 추가")
        try:
            note = self.ensure_mp4_recording()
            if note:
                done.append(note)
        except Exception as e:  # 형식은 녹화에 꼭 필요하지 않으므로 장면 구성은 계속한다
            log.warning("OBS 녹화 형식 확인 실패: %s", type(e).__name__)
        c.set_current_program_scene(scene)
        done.append(f"현재 장면을 '{scene}'(으)로 전환")
        return done

    def ensure_mp4_recording(self) -> str | None:
        """OBS 녹화 형식을 하이브리드 MP4 로 바꾼다. 바꿨으면 안내 문장, 이미 MP4 이거나 바꾸지 않았으면 None.

        obs-websocket 으로 바꾼 형식은 OBS 를 다시 시작해야 실제 파일에 반영된다. 그 전에는 OBS 가 이전 형식(MOV)으로
        쓰면서 확장자만 .mp4 를 붙이는데, 그런 파일은 stop_recording 에서 .mov 로 바로잡는다.
        """
        c = self._require()
        if _version_tuple(c.get_version().obs_version) < _HYBRID_MP4_SINCE:
            log.info("OBS 30.2 미만은 하이브리드 MP4 를 지원하지 않아 녹화 형식을 그대로 둡니다")
            return None

        def param(category: str, name: str):
            r = c.get_profile_parameter(category, name)
            return r.parameter_value or r.default_parameter_value

        section = "AdvOut" if param("Output", "Mode") == "Advanced" else "SimpleOutput"
        if section == "AdvOut" and param("AdvOut", "RecType") == "FFmpeg":
            return None  # 사용자 지정 출력(FFmpeg) 은 사용자가 고른 형식을 존중
        current = param(section, "RecFormat2")
        if current in MP4_FORMATS:
            return None
        c.set_profile_parameter(section, "RecFormat2", RECORDING_FORMAT)
        log.info("OBS 녹화 형식 변경: %s → %s", current, RECORDING_FORMAT)
        return "녹화 형식을 하이브리드 MP4로 변경 (OBS를 한 번 껐다 켜면 적용)"

    def ensure_monitor_selected(self, scene: str | None = None) -> list[tuple[str, str]]:
        """장면의 화면 캡처 소스에 모니터가 지정되지 않았으면 주 모니터를 지정한다. [(소스, 모니터)] 반환.

        OBS 33 은 소스를 만들 때 모니터를 자동으로 고르지 않아, 그대로 두면 빈 화면이 녹화된다.
        사용자가 이미 고른 모니터는 바꾸지 않는다.
        """
        c = self._require()
        scene = scene or self.scene or c.get_current_program_scene().current_program_scene_name
        inputs = {i["inputName"]: i["inputKind"] for i in c.get_input_list().inputs}
        fixed = []
        for item in c.get_scene_item_list(scene).scene_items:
            name = item["sourceName"]
            kind = inputs.get(name, "")
            prop = MONITOR_PROPERTY.get(kind)
            if not prop:
                continue
            current = c.get_input_settings(name).input_settings.get(prop)
            if current not in _UNSET_MONITOR:
                continue
            if kind == "screen_capture":
                # macOS: 이 소스의 모니터 목록을 요청(GetInputPropertiesListPropertyItems)하면 OBS 33 / obs-websocket 5.7
                # 이 강제 종료된다. 목록 대신 이 Mac 의 주 모니터 UUID(OBS 와 같은 형식)를 직접 넣는다.
                uuid = main_display_uuid() if self.host.strip().lower() in _LOCAL_HOSTS else None
                if not uuid:
                    log.warning("OBS '%s' 의 캡처 모니터를 자동으로 고르지 못했습니다. OBS에서 직접 선택하세요.", name)
                    continue
                c.set_input_settings(name, {prop: uuid}, True)
                log.info("OBS '%s' 캡처 모니터 지정: 주 모니터 (%s)", name, uuid)
                fixed.append((name, "주 모니터"))
                continue
            choices = [i for i in c.get_input_properties_list_property_items(name, prop).property_items
                       if i.get("itemValue") not in _UNSET_MONITOR and i.get("itemEnabled", True)]
            if not choices:
                continue
            primary = next((i for i in choices if any(k in i["itemName"] for k in ("주 모니터", "Primary", "primary"))),
                           choices[0])
            c.set_input_settings(name, {prop: primary["itemValue"]}, True)
            log.info("OBS '%s' 캡처 모니터 지정: %s", name, primary["itemName"])
            fixed.append((name, primary["itemName"]))
        return fixed

    def fit_to_canvas(self, scene: str | None = None) -> list[str]:
        """화면 캡처가 녹화 캔버스보다 크거나 작게 놓여 있으면 캔버스에 꼭 맞춘다. 맞춘 소스 이름 목록.

        예: 4K 모니터(3840x2160)를 1920x1080 캔버스에 원래 크기로 두면 화면의 왼쪽 위 1/4 만 녹화된다.
        사용자가 OBS 에서 '경계 상자'를 직접 지정한 소스는 건드리지 않는다.
        """
        c = self._require()
        scene = scene or self.scene or c.get_current_program_scene().current_program_scene_name
        video = c.get_video_settings()
        cw, ch = float(video.base_width), float(video.base_height)
        inputs = {i["inputName"]: i["inputKind"] for i in c.get_input_list().inputs}
        fitted = []
        for item in c.get_scene_item_list(scene).scene_items:
            name = item["sourceName"]
            if inputs.get(name) not in SCREEN_CAPTURE_KINDS:
                continue
            t = c.get_scene_item_transform(scene, item["sceneItemId"]).scene_item_transform
            if t.get("boundsType", "OBS_BOUNDS_NONE") != "OBS_BOUNDS_NONE":
                continue  # 사용자가 직접 맞춘 소스
            fits = (t.get("sourceWidth") and abs(t.get("width", 0) - cw) < 1 and abs(t.get("height", 0) - ch) < 1
                    and abs(t.get("positionX", 0)) < 1 and abs(t.get("positionY", 0)) < 1)
            if fits:
                continue
            c.set_scene_item_transform(scene, item["sceneItemId"], {
                "positionX": 0.0, "positionY": 0.0, "alignment": 5,  # 왼쪽 위 기준
                "boundsType": "OBS_BOUNDS_SCALE_INNER", "boundsAlignment": 0,
                "boundsWidth": cw, "boundsHeight": ch, "scaleX": 1.0, "scaleY": 1.0, "rotation": 0.0,
            })
            log.info("OBS '%s' 를 캔버스(%dx%d)에 맞춤 (원본 %sx%s)", name, cw, ch,
                     t.get("sourceWidth"), t.get("sourceHeight"))
            fitted.append(name)
        return fitted

    @staticmethod
    def _add_source(c, scene: str, name: str, kind: str, inputs: dict[str, str]) -> None:
        if name in inputs:  # 이전에 만든 소스가 있으면 이 장면에 다시 붙인다
            c.create_scene_item(scene, name, True)
        else:
            c.create_input(scene, name, kind, {}, True)

    def start_recording(self) -> None:
        c = self._require()
        if self.is_recording():
            raise ObsUnavailableError("OBS가 이미 녹화 중입니다. 다른 녹화를 먼저 종료하세요.")
        if self.scene:
            c.set_current_program_scene(self.scene)
        try:  # 모니터가 비어 있는 화면 캡처 → 빈 화면 녹화 방지, 캔버스보다 큰 화면 → 일부만 녹화 방지
            changed = self.ensure_monitor_selected()
            changed += self.fit_to_canvas()
            if changed:
                time.sleep(1.0)  # 캡처가 실제 화면을 받기 시작할 시간
        except Exception as e:
            log.warning("화면 캡처 확인 실패: %s", type(e).__name__)
        try:
            c.start_record()
        except Exception as e:
            # 성공 응답이 없으면 다른 사람이 시작한 녹화를 종료하지 않는다.
            raise ObsStateUnknown("OBS 녹화 시작 응답을 받지 못했습니다. OBS 상태를 확인하세요.") from e
        try:
            self._wait_active(True)
        except Exception as e:
            # 시작을 승인한 뒤 상태 확인만 실패한 경우에 한해 정리를 시도한다.
            try:
                c.stop_record()
                self._wait_active(False)
            except Exception as cleanup:
                raise ObsStateUnknown("OBS 녹화 시작 및 종료 확인 실패. OBS에서 녹화 상태를 확인하세요.") from cleanup
            raise ObsUnavailableError("녹화 시작을 확인하지 못해 OBS 녹화를 중지했습니다.") from e

    def _wait_active(self, expected: bool) -> None:
        deadline = time.monotonic() + 5
        while True:
            status = self._require().get_record_status()
            if bool(status.output_active) == expected and not (expected and getattr(status, "output_paused", False)):
                return
            if time.monotonic() >= deadline:
                raise TimeoutError("OBS 상태 전환 시간 초과")
            time.sleep(0.15)

    def check_recording(self) -> bool:
        status = self._require().get_record_status()
        if getattr(status, "output_paused", False):
            raise ObsUnavailableError("OBS에서 녹화가 일시정지되어 현재 강의를 중단했습니다.")
        return bool(status.output_active)

    def stop_recording(self) -> Path:
        try:
            resp = self._require().stop_record()
            self._wait_active(False)
        except Exception as e:
            raise ObsStateUnknown("OBS 녹화 종료를 확인하지 못했습니다. OBS에서 녹화 상태를 확인하세요.") from e
        path = getattr(resp, "output_path", None)
        if not path or not str(path).strip():
            raise ObsUnavailableError("녹화는 종료됐지만 OBS에서 파일 경로를 받지 못했습니다.")
        return _match_container_extension(Path(path))

    def is_recording(self) -> bool:
        return bool(self._require().get_record_status().output_active)

    def disconnect(self) -> None:
        if self._client is not None:
            try:
                self._client.disconnect()
            except Exception:
                pass
            self._client = None


def _version_tuple(version: str) -> tuple[int, ...]:
    parts = []
    for piece in str(version).split("."):
        digits = "".join(ch for ch in piece if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts)


def _match_container_extension(path: Path) -> Path:
    """확장자는 .mp4 인데 내용은 QuickTime(MOV) 인 파일을 .mov 로 바꾼다.
    OBS 는 녹화 형식을 바꾼 뒤 다시 시작하기 전까지 이전 형식(MOV)으로 쓰면서 확장자만 .mp4 를 붙인다."""
    if path.suffix.lower() != ".mp4":
        return path
    try:
        with path.open("rb") as f:
            head = f.read(12)
    except OSError:  # 다른 PC 의 OBS 라 이 PC 에 파일이 없음 등
        return path
    if head[4:8] != b"ftyp" or not head[8:12].startswith(b"qt"):
        return path
    target = path.with_suffix(".mov")
    if target.exists():
        return path
    try:
        path.rename(target)
    except OSError:
        return path
    log.warning("OBS가 MOV 내용을 .mp4 이름으로 저장해 .mov 로 바로잡았습니다. OBS를 다시 시작하면 MP4로 저장됩니다.")
    return target
