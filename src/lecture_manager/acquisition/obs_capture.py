"""OBS Studio 녹화 어댑터 (F06). obs-websocket v5 (OBS 28+ 내장) 사용.

OBS 미설치/연결 실패는 ObsUnavailableError 로만 알리고, 다른 기능에는 영향을 주지 않는다.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Protocol

from lecture_manager.platform_utils import WINDOW_RECORDING_SUPPORTED, active_display_uuids, main_display_uuid, window_state

log = logging.getLogger(__name__)

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}  # 주 모니터 UUID 는 이 PC 의 OBS 에만 맞다


RECORDING_SCENE = "LectureAI 녹화"
SCREEN_SOURCE = "LectureAI 화면"
AUDIO_SOURCE = "LectureAI 소리"
# Chrome 창만 녹화 (F14 C안). 사용자의 장면과 모니터 녹화 장면은 건드리지 않도록 장면을 따로 쓴다.
WINDOW_SCENE = "LectureAI 창 녹화"
WINDOW_SOURCE = "LectureAI 창"
WINDOW_CAPTURE_KIND = "window_capture"
# 그 창의 프로그램이 내는 소리만 녹음한다. 이때 OBS 전역 입력(데스크톱 오디오·마이크)은 녹화 동안만 음소거한다.
WINDOW_AUDIO_SOURCE = "LectureAI 창 소리"
WINDOW_AUDIO_KIND = "wasapi_process_output_capture"
# macOS: 화면 캡처 소스가 창 캡처도 한다(type 1). 소리는 창별로 나눌 수 없어 전체 소리를 녹음한다 (WINDOW_SOUND_ISOLATED).
# 캡처가 멈춘 소스를 다시 쓰지 않도록 두 소스를 강의마다 새로 만들고, 끝나면 지워 창 캡처를 멈춘다.
# 주의: 소리 소스의 앱 목록("application")을 요청하면 OBS 가 강제 종료된다 (빈 값이 있는 목록).
MAC_WINDOW_KIND, MAC_AUDIO_KIND = "screen_capture", "sck_audio_capture"
_MAC_WINDOW_SETTINGS = {"type": 1, "window": 0, "show_cursor": False}
WINDOW_STREAM = "LectureAI 창 캡처"  # 창은 그대로인데 캡처만 끊긴 경우 (원격 연결 변경 등) → 다시 녹화하면 된다
# 음소거한 입력 이름을 OBS 에 적어 둔다. 앱이 갑자기 꺼져도 다음 수집을 시작할 때 되돌리기 위함.
_MUTED_REALM, _MUTED_SLOT = "OBS_WEBSOCKET_DATA_REALM_GLOBAL", "lectureai_muted_inputs"
# method 2 = Windows Graphics Capture: 다른 창에 가려져도 그 창의 화면만 받는다.
# priority 1 = 제목이 같은 창만: 창이 닫혀도 OBS 가 다른 Chrome 창으로 바꿔 잡지 않는다.
_WINDOW_SETTINGS = {"method": 2, "priority": 1, "cursor": False, "client_area": True}
WINDOW_WAIT_SECONDS = 6.0
_EDGE_X, _EDGE_Y = 4, 2  # 창 테두리 선(1픽셀)이 영상 가장자리에 비치지 않게 더 잘라낼 픽셀 (16:9 유지)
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
# macOS 화면·소리 캡처(ScreenCaptureKit). 모니터 구성이 바뀌면(예: 모니터 없는 Mac 에서 원격 화면 공유를 끊음) 멈추고,
# OBS 는 다시 붙지 않아 녹화 시간만 흐르고 검은 화면·무음이 저장된다. OBS 의 '캡처 다시 시작' 버튼으로도 살아나지 않고
# 소스를 새로 만들어야 살아난다 (OBS 33.0.3 실측).
SCK_KINDS = ("screen_capture", "sck_audio_capture")
REACTIVATE_BUTTON = "reactivate_capture"  # 캡처가 멈췄을 때만 눌리는 버튼 → 멈췄는지 확인하는 데 쓴다
RESTORABLE_SOURCES = (SCREEN_SOURCE, AUDIO_SOURCE)  # 이 앱이 만든 소스만 지우고 새로 만든다
CAPTURE_SETTLE_SECONDS = 2.0  # 방금 만든 소스가 첫 화면을 받을 때까지 기다리는 시간
CAPTURE_WAIT_SECONDS = 5.0    # 새로 만든 소스가 살아나기를 기다리는 시간
_TRANSFORM_KEYS = ("positionX", "positionY", "rotation", "scaleX", "scaleY", "alignment", "boundsType",
                   "boundsAlignment", "boundsWidth", "boundsHeight", "cropLeft", "cropRight", "cropTop", "cropBottom")


class _HideExpectedObsErrors(logging.Filter):
    """캡처를 확인·복구할 때 예상되는 obs-websocket 거절(버튼 비활성 = 정상, 지운 소스가 아직 남아 있음)을
    obsws-python 이 ERROR 로 남기지 않게 한다."""

    _EXPECTED = ("PressInputPropertiesButton", "A source already exists by that input name")

    def filter(self, record: logging.LogRecord) -> bool:
        message = record.getMessage()
        return not any(text in message for text in self._EXPECTED)


logging.getLogger("obsws_python.reqs.ReqClient").addFilter(_HideExpectedObsErrors())


class ObsUnavailableError(Exception):
    pass


class ObsStateUnknown(ObsUnavailableError):
    """녹화가 끝났는지 확인할 수 없어 다음 강의를 열면 안 된다."""


class ObsCaptureLost(ObsUnavailableError):
    """화면·소리 캡처가 멈췄고 다시 살리지 못함 → 녹화하면 검은 화면·무음이 된다. 사용자 조치가 필요."""


class ObsNotInstalledError(ObsUnavailableError):
    """이 PC 에 OBS 가 설치되어 있지 않음 → 설치 안내가 필요."""


class Recorder(Protocol):
    def connect(self) -> str: ...
    def restore_sound(self) -> None: ...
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
        # '캡처 다시 시작' 버튼으로 멈춘 것을 확인한 소스. 버튼을 누르면 OBS 가 다시 시작을 시도하며 '멈춤' 표시를 지우는데,
        # 시도가 실패해도 지워져 다음 확인에서는 멀쩡해 보인다. 그래서 새로 만들 때까지 기억한다.
        self._known_dead: set[str] = set()
        self._window_mode = False           # select_window 로 고른 창을 녹화하는 중
        self._scene_before: str | None = None  # 창 녹화가 끝나면 돌아갈 장면
        self.window_audio_isolated = False  # 창 녹화에서 다른 앱의 소리를 뺐는지
        self._mac_window: int | None = None  # macOS 에서 녹화하는 창 번호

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
        self._known_dead.clear()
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

    # ---- 창만 녹화 (F14 C안) ---------------------------------------------
    def canvas_size(self) -> tuple[int, int]:
        v = self._require().get_video_settings()
        return int(v.base_width), int(v.base_height)

    def select_window(self, title: str, view: dict) -> None:
        """제목에 title 이 들어 있는 창을 창 녹화 장면에 잡고 영상 영역만 남긴다.

        view: 페이지 영역 크기와 그 안의 영상 위치 (실제 픽셀) {"width", "height", "box": (x, y, w, h)}.
        창을 잡지 못하면 ObsCaptureLost. 모니터 전체나 다른 창으로 대신하지 않는다.
        """
        c = self._require()
        if not WINDOW_RECORDING_SUPPORTED or self.host.strip().lower() not in _LOCAL_HOSTS:
            raise ObsUnavailableError("창 녹화는 Windows 와 macOS 에서 이 컴퓨터의 OBS 를 쓸 때만 지원합니다. "
                                      "설정에서 녹화 방식을 '모니터 전체 녹화'로 바꾸세요.")
        if self.is_recording():
            raise ObsUnavailableError("OBS가 이미 녹화 중입니다. 다른 녹화를 먼저 종료하세요.")
        kinds = set(c.get_input_kind_list(True).input_kinds)
        mac = MAC_WINDOW_KIND in kinds
        if not mac and WINDOW_CAPTURE_KIND not in kinds:
            raise ObsUnavailableError("이 OBS에서 창 캡처 소스를 찾지 못했습니다.")
        if WINDOW_SCENE not in [s["sceneName"] for s in c.get_scene_list().scenes]:
            c.create_scene(WINDOW_SCENE)
        inputs = {i["inputName"]: i["inputKind"] for i in c.get_input_list().inputs}
        present = {i["sourceName"] for i in c.get_scene_item_list(WINDOW_SCENE).scene_items}
        isolate = not mac and WINDOW_AUDIO_KIND in kinds
        if mac:
            self._new_input(WINDOW_SOURCE, MAC_WINDOW_KIND, _MAC_WINDOW_SETTINGS, WINDOW_SOURCE in inputs)
            c.set_input_mute(WINDOW_SOURCE, True)  # 창 소리가 들어오는 환경이면 전체 소리와 겹쳐 두 번 녹음된다
            if MAC_AUDIO_KIND in kinds and not c.get_special_inputs().desktop1:
                self._new_input(WINDOW_AUDIO_SOURCE, MAC_AUDIO_KIND, {"type": 0}, WINDOW_AUDIO_SOURCE in inputs)
        elif WINDOW_SOURCE not in present:
            self._add_source(c, WINDOW_SCENE, WINDOW_SOURCE, WINDOW_CAPTURE_KIND, inputs)
        if not mac and not isolate and not c.get_special_inputs().desktop1 and AUDIO_SOURCE not in present:
            audio_kind = next((k for k in DESKTOP_AUDIO_KINDS if k in kinds), None)
            if audio_kind:
                self._add_source(c, WINDOW_SCENE, AUDIO_SOURCE, audio_kind, inputs)
        # 창 캡처는 그 장면이 현재 장면일 때만 화면을 받는다
        current = c.get_current_program_scene().current_program_scene_name
        if current != WINDOW_SCENE:
            self._scene_before = current
            c.set_current_program_scene(WINDOW_SCENE)
        self._window_mode = True
        self._mac_window = 0 if mac else None  # 창을 잡으면 창 번호로 바뀐다

        deadline = time.monotonic() + WINDOW_WAIT_SECONDS
        settings = _MAC_WINDOW_SETTINGS if mac else _WINDOW_SETTINGS
        if not mac:  # 이전에 잡은 창을 먼저 놓아야 아래에서 읽는 크기가 새로 잡은 창의 것임을 알 수 있다
            c.set_input_settings(WINDOW_SOURCE, {**_WINDOW_SETTINGS, "window": ""}, True)
            while self._window_size()[0] and time.monotonic() < deadline:
                time.sleep(0.1)
        chosen = None
        last = (0, 0)
        while time.monotonic() < deadline:
            if chosen is None:
                items = c.get_input_properties_list_property_items(WINDOW_SOURCE, "window").property_items
                chosen = next((i["itemValue"] for i in items if title in i["itemName"]), None)
                if chosen:
                    c.set_input_settings(WINDOW_SOURCE, {**settings, "window": chosen}, True)
            else:
                size = self._window_size()
                if size == last and size[0] >= view["width"] - 2 and size[1] >= view["height"] - 2:
                    break
                last = size
            time.sleep(0.15)
        else:
            raise ObsCaptureLost("OBS가 강의 창을 잡지 못해 녹화하지 않았습니다. "
                                 "강의 창을 최소화하거나 숨기지 않았는지 확인한 뒤 '재개'를 누르세요.")
        self._mac_window = int(chosen) if mac else None
        cw, ch = self.canvas_size()
        c.set_scene_item_transform(WINDOW_SCENE, self._window_item(), {
            "positionX": 0.0, "positionY": 0.0, "alignment": 5, "rotation": 0.0, "scaleX": 1.0, "scaleY": 1.0,
            "boundsType": "OBS_BOUNDS_SCALE_INNER", "boundsAlignment": 0,
            "boundsWidth": float(cw), "boundsHeight": float(ch), **window_crop(*last, view)})
        settle = 1.0 if mac else 0.0  # 방금 만든 소리 캡처가 시작될 시간
        if isolate:
            self._capture_window_audio(chosen, WINDOW_AUDIO_SOURCE in inputs)
            self._mute_globals()
            settle = 1.0  # OBS 가 제목으로 프로그램을 찾아 소리를 잡을 시간 (그 뒤에 제목을 되돌린다)
        self.window_audio_isolated = isolate
        # 장면 전환 효과(페이드) 동안 이전 장면이 비치지 않게 끝날 때까지 기다린다
        try:
            fade = (c.get_current_scene_transition().transition_duration or 0) / 1000
        except Exception:
            fade = 0.3
        time.sleep(max(min(fade, 3.0) + 0.2, settle))
        log.info("OBS 창 녹화 준비: 창 %dx%d, 영상 영역 %s", *last, view["box"])

    def _window_item(self) -> int:
        items = self._require().get_scene_item_list(WINDOW_SCENE).scene_items
        return next(i["sceneItemId"] for i in items if i["sourceName"] == WINDOW_SOURCE)

    def _window_size(self) -> tuple[int, int]:
        """잡은 창의 크기. 창이 닫히거나 최소화되면 (0, 0)."""
        t = self._require().get_scene_item_transform(WINDOW_SCENE, self._window_item()).scene_item_transform
        return int(t.get("sourceWidth") or 0), int(t.get("sourceHeight") or 0)

    def _capture_window_audio(self, window: str, exists: bool) -> None:
        """창 소리 소스를 창마다 새로 만든다. 있던 소스의 창만 바꾸면 OBS 가 몇 초 뒤에야 다시 찾는데,
        그때는 제목이 이미 되돌아가 있어 소리가 전혀 녹음되지 않는다."""
        self._new_input(WINDOW_AUDIO_SOURCE, WINDOW_AUDIO_KIND, {"window": window, "priority": 1}, exists)

    def _new_input(self, name: str, kind: str, settings: dict, exists: bool) -> None:
        c = self._require()
        if exists:
            c.remove_input(name)
        deadline = time.monotonic() + 3
        while True:
            try:
                c.create_input(WINDOW_SCENE, name, kind, settings, True)
                return
            except Exception:  # 지운 소스가 OBS 에서 사라지기까지 잠깐 걸린다
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.1)

    def _mute_globals(self) -> None:
        c = self._require()
        special = c.get_special_inputs()
        slots = ("desktop1", "desktop2", "mic1", "mic2", "mic3", "mic4")
        names = [n for n in (getattr(special, s, None) for s in slots) if n and not c.get_input_mute(n).input_muted]
        if names:
            noted = getattr(c.get_persistent_data(_MUTED_REALM, _MUTED_SLOT), "slot_value", None) or []
            c.set_persistent_data(_MUTED_REALM, _MUTED_SLOT, [*noted, *names])  # 음소거하기 전에 적어 둔다
            for name in names:
                c.set_input_mute(name, True)

    def restore_sound(self) -> None:
        """지난번에 앱이 갑자기 꺼져 남은 음소거를 되돌린다. 수집을 시작할 때 한 번만 부른다.
        (연결할 때마다 부르면 수집 중에 연 'OBS 연결 도우미'가 녹화용 음소거를 풀어 버린다)"""
        try:
            if not self.is_recording():
                self._unmute_globals()
        except Exception as e:
            log.warning("OBS 음소거 상태 확인 실패: %s", type(e).__name__)

    def _unmute_globals(self) -> None:
        """이 앱이 음소거한 입력만 되돌린다. 사용자가 직접 음소거한 것은 그대로 둔다."""
        c = self._require()
        names = getattr(c.get_persistent_data(_MUTED_REALM, _MUTED_SLOT), "slot_value", None) or []
        if not names:
            return
        existing = {i["inputName"] for i in c.get_input_list().inputs}
        for name in names:
            if name in existing:
                c.set_input_mute(name, False)
        c.set_persistent_data(_MUTED_REALM, _MUTED_SLOT, [])

    def release_window(self) -> None:
        """창 녹화를 끝내고 원래 장면과 소리 설정으로 되돌린다. 여러 번 불러도 된다."""
        if not self._window_mode:
            return
        self._window_mode = False
        try:
            self._unmute_globals()
        except Exception as e:
            log.warning("OBS 데스크톱 오디오 음소거 해제 실패: %s", type(e).__name__)
        scene, self._scene_before = self._scene_before, None
        try:
            self._leave_window_scene(scene)
        except Exception as e:
            log.warning("OBS 원래 장면 복원 실패: %s", type(e).__name__)
        if self._mac_window is not None:
            self._mac_window = None
            for name in (WINDOW_SOURCE, WINDOW_AUDIO_SOURCE):
                try:
                    self._require().remove_input(name)
                except Exception:  # 소리 소스는 없을 수 있다
                    pass

    def _leave_window_scene(self, scene: str | None = None) -> bool:
        """현재 장면이 창 녹화 장면이면 scene(없으면 모니터 녹화 장면)으로 바꾼다. 갈 곳이 없으면 False."""
        c = self._require()
        if c.get_current_program_scene().current_program_scene_name != WINDOW_SCENE:
            return True
        names = [s["sceneName"] for s in c.get_scene_list().scenes]
        target = next((n for n in (scene, self.scene, RECORDING_SCENE) if n in names), None)
        if target is None:
            return False
        c.set_current_program_scene(target)
        return True

    # ---- 멈춘 캡처 살리기 -------------------------------------------------
    def capture_problems(self, scene: str | None = None) -> list[str]:
        """녹화 장면에서 멈춘 macOS 화면·소리 캡처 소스 이름 목록 (멈춘 것이 없으면 빈 목록).

        화면: OBS 가 받은 화면 크기가 0 이면 화면을 받지 못하고 있는 것. 소리·화면: OBS 의 '캡처 다시 시작' 버튼이
        눌리면 캡처가 멈춰 있던 것 (정상일 때는 버튼이 비활성이라 눌리지 않는다).
        """
        c = self._require()
        if self._mac_window is not None:
            return self._mac_window_problems(c)
        if self._window_mode:
            return [] if self._window_size()[0] else [WINDOW_SOURCE]
        scene = scene or self.scene or c.get_current_program_scene().current_program_scene_name
        inputs = {i["inputName"]: i["inputKind"] for i in c.get_input_list().inputs}
        dead = []
        for item in c.get_scene_item_list(scene).scene_items:
            name = item["sourceName"]
            kind = inputs.get(name, "")
            if kind not in SCK_KINDS or item.get("sceneItemEnabled") is False:
                continue
            if name in self._known_dead:
                dead.append(name)
                continue
            if kind == "screen_capture":
                t = c.get_scene_item_transform(scene, item["sceneItemId"]).scene_item_transform
                if not t.get("sourceWidth"):
                    dead.append(name)
                    continue
            if self._capture_failed(c, name):
                self._known_dead.add(name)
                dead.append(name)
        return dead

    def _mac_window_problems(self, c) -> list[str]:
        state = window_state(self._mac_window)
        if state in ("hidden", "closed"):
            return [WINDOW_SOURCE]
        dead = [WINDOW_STREAM] if self._capture_failed(c, WINDOW_SOURCE) else []
        if self._capture_failed(c, WINDOW_AUDIO_SOURCE):
            dead.append(WINDOW_AUDIO_SOURCE)
        return dead

    @staticmethod
    def _capture_failed(c, name: str) -> bool:
        try:
            c.press_input_properties_button(name, REACTIVATE_BUTTON)
        except Exception:  # 버튼 비활성(=정상) 이거나 이 OBS 에 버튼이 없음
            return False
        return True

    def ensure_capture(self) -> list[str]:
        """녹화 직전에 화면·소리 캡처가 살아 있는지 확인하고, 멈췄으면 소스를 새로 만들어 살린다.

        한 일을 문장 목록으로 돌려준다. 살리지 못하면 ObsCaptureLost (그대로 녹화하면 검은 화면·무음이 된다).
        """
        c = self._require()
        scene = self.scene or c.get_current_program_scene().current_program_scene_name
        dead = self.capture_problems(scene)
        if dead:  # 방금 만든 소스는 첫 화면을 받기까지 잠깐 크기가 0 이다
            dead = self._wait_capture(scene, dead, CAPTURE_SETTLE_SECONDS)
        if not dead:
            return []
        log.warning("OBS 캡처가 멈춰 있습니다: %s", ", ".join(dead))
        still = self.restore_capture(dead, scene)
        if still:
            self._known_dead.clear()  # 사용자가 OBS 를 다시 켠 뒤 '재개'하면 처음부터 다시 확인한다
            raise ObsCaptureLost(
                f"OBS의 '{', '.join(still)}' 캡처가 멈춰 있어 녹화하지 않았습니다 (검은 화면·무음 방지). "
                "OBS를 껐다 켠 뒤 '재개'를 누르세요.")
        return [f"OBS '{name}' 캡처가 멈춰 있어 다시 연결했습니다" for name in dead]

    def restore_capture(self, names: list[str], scene: str | None = None) -> list[str]:
        """멈춘 캡처 소스를 같은 설정·위치로 새로 만든다. 그래도 살아나지 않은 소스 이름 목록을 돌려준다.

        이 앱이 만든 소스(RESTORABLE_SOURCES)만 새로 만든다. 사용자가 직접 만든 소스는 필터 등이 사라지지 않게 그대로 둔다.
        """
        c = self._require()
        scene = scene or self.scene or c.get_current_program_scene().current_program_scene_name
        items = {i["sourceName"]: i for i in c.get_scene_item_list(scene).scene_items}
        inputs = {i["inputName"]: i["inputKind"] for i in c.get_input_list().inputs}
        for name in names:
            if name not in RESTORABLE_SOURCES or name not in items or name not in inputs:
                continue
            kind, item = inputs[name], items[name]
            settings = dict(c.get_input_settings(name).input_settings)
            if kind == "screen_capture":
                self._point_at_live_display(name, settings)
            transform = c.get_scene_item_transform(scene, item["sceneItemId"]).scene_item_transform
            c.remove_input(name)
            self._known_dead.discard(name)
            new_id = self._create_again(c, scene, name, kind, settings, item.get("sceneItemEnabled", True))
            try:
                c.set_scene_item_transform(scene, new_id, _settable_transform(transform))
                if item.get("sceneItemIndex") is not None:
                    c.set_scene_item_index(scene, new_id, item["sceneItemIndex"])
            except Exception as e:  # 위치를 되돌리지 못해도 캡처는 살아 있다. 캔버스 맞춤은 녹화 시작 때 다시 한다.
                log.warning("OBS '%s' 위치 복원 실패: %s", name, type(e).__name__)
            log.info("OBS '%s' 소스를 새로 만들었습니다", name)
        return self._wait_capture(scene, list(names), CAPTURE_WAIT_SECONDS)

    def _point_at_live_display(self, name: str, settings: dict) -> None:
        """지정된 모니터가 사라졌으면(예: 원격 화면 공유의 가상 모니터) 지금의 주 모니터로 바꾼다."""
        if self.host.strip().lower() not in _LOCAL_HOSTS:
            return
        live = active_display_uuids()
        if not live or settings.get("display_uuid") in live:
            return
        main = main_display_uuid() or live[0]
        log.info("OBS '%s' 의 모니터가 사라져 주 모니터(%s)로 바꿉니다", name, main)
        settings["display_uuid"] = main

    @staticmethod
    def _create_again(c, scene: str, name: str, kind: str, settings: dict, enabled: bool) -> int:
        deadline = time.monotonic() + 3
        while True:  # 지운 소스가 OBS 안에서 완전히 사라지기 전에는 같은 이름으로 만들 수 없다
            try:
                return c.create_input(scene, name, kind, settings, enabled).scene_item_id
            except Exception:
                if time.monotonic() >= deadline:
                    raise ObsCaptureLost(f"OBS '{name}' 소스를 다시 만들지 못했습니다. OBS를 껐다 켠 뒤 '재개'를 누르세요.") from None
                time.sleep(0.2)

    def _wait_capture(self, scene: str, names: list[str], seconds: float) -> list[str]:
        deadline = time.monotonic() + seconds
        while True:
            still = [n for n in self.capture_problems(scene) if n in names]
            if not still or time.monotonic() >= deadline:
                return still
            time.sleep(0.25)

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
        if not self._window_mode:
            self._prepare_screen(c)
        elif self.window_audio_isolated:
            self._mute_globals()  # 준비한 뒤 음소거가 풀렸을 수 있다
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

    def _prepare_screen(self, c) -> None:
        if self.scene:
            c.set_current_program_scene(self.scene)
        elif not self._leave_window_scene():  # 창 녹화 중 앱이 갑자기 꺼져 그 장면이 남은 경우
            raise ObsUnavailableError(f"OBS의 현재 장면이 '{WINDOW_SCENE}'입니다. OBS에서 녹화할 장면을 고르거나 "
                                      "설정 → 'OBS 연결 도우미'에서 장면을 구성하세요.")
        try:  # 모니터가 비어 있는 화면 캡처 → 빈 화면 녹화 방지, 캔버스보다 큰 화면 → 일부만 녹화 방지
            changed = self.ensure_monitor_selected()
            changed += self.fit_to_canvas()
            if changed:
                time.sleep(1.0)  # 캡처가 실제 화면을 받기 시작할 시간
        except Exception as e:
            log.warning("화면 캡처 확인 실패: %s", type(e).__name__)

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
        self.release_window()
        path = getattr(resp, "output_path", None)
        if not path or not str(path).strip():
            raise ObsUnavailableError("녹화는 종료됐지만 OBS에서 파일 경로를 받지 못했습니다.")
        return _match_container_extension(Path(path))

    def is_recording(self) -> bool:
        return bool(self._require().get_record_status().output_active)

    def disconnect(self) -> None:
        if self._client is not None:
            self.release_window()
            try:
                self._client.disconnect()
            except Exception:
                pass
            self._client = None


def window_crop(source_width: int, source_height: int, view: dict) -> dict:
    """창 전체 화면에서 영상 영역만 남기는 자르기 값. 페이지 영역은 창의 아래쪽에 있고 탭·주소창은 그 위에 있다."""
    side = max(0.0, (source_width - view["width"]) / 2)
    top = max(0.0, source_height - view["height"] - side)
    x, y, w, h = view["box"]
    left, right = max(0.0, x), min(float(view["width"]), x + w)
    upper, lower = max(0.0, y), min(float(view["height"]), y + h)
    if right - left < 16 or lower - upper < 16:  # 영상이 화면 밖 → 페이지 영역 전체
        left, right, upper, lower = 0.0, float(view["width"]), 0.0, float(view["height"])
    return {"cropLeft": round(side + left) + _EDGE_X, "cropTop": round(top + upper) + _EDGE_Y,
            "cropRight": max(0, round(source_width - side - right)) + _EDGE_X,
            "cropBottom": max(0, round(source_height - top - lower)) + _EDGE_Y}


def _settable_transform(t: dict) -> dict:
    """GetSceneItemTransform 결과에서 SetSceneItemTransform 이 받는 값만 (크기 0 인 경계·배율은 OBS 가 거부)."""
    out = {k: t[k] for k in _TRANSFORM_KEYS if k in t}
    for k in ("boundsWidth", "boundsHeight"):
        if out.get(k, 1) < 1:
            out.pop(k)
    for k in ("scaleX", "scaleY"):
        if not out.get(k, 1):
            out.pop(k)
    return out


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
