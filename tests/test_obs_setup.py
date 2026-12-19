import json

import pytest

from lecture_manager.acquisition import obs_setup as S


def write_cfg(tmp_path, **kw):
    data = {"server_enabled": True, "server_port": 4455, "auth_required": True, "server_password": "s3cret",
            "alerts_enabled": False, "first_load": False}
    data.update(kw)
    p = S.websocket_config_path(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


class FakeRec:
    def __init__(self, ok=True, sources=2):
        self.ok, self.sources = ok, sources

    def connect(self):
        if not self.ok:
            raise RuntimeError("refused")
        return "OBS 31.0 / obs-websocket 5.5"

    def scene_info(self):
        return "장면", self.sources

    def disconnect(self):
        pass


def test_read_config_and_password_not_in_repr(tmp_path):
    write_cfg(tmp_path, server_port=4466)
    cfg = S.read_websocket_config(tmp_path)
    assert (cfg.enabled, cfg.port, cfg.auth_required, cfg.password) == (True, 4466, True, "s3cret")
    assert "s3cret" not in repr(cfg)
    assert S.read_websocket_config(tmp_path / "none") is None


def test_resolve_connection_uses_obs_config_for_local(tmp_path):
    write_cfg(tmp_path, server_port=4470)
    p = S.resolve_connection("localhost", 4455, "old", True, tmp_path)
    assert (p.port, p.password, p.source) == (4470, "s3cret", "obs_config")
    assert "s3cret" not in repr(p)
    # 인증 끔 → 비밀번호 없음
    write_cfg(tmp_path / "b", auth_required=False)
    assert S.resolve_connection("127.0.0.1", 4455, None, True, tmp_path / "b").password is None
    # 직접 입력 모드 / 다른 PC → 설정값
    assert S.resolve_connection("localhost", 4455, "old", False, tmp_path).source == "settings"
    p = S.resolve_connection("192.168.0.5", 4500, "pw", True, tmp_path)
    assert (p.host, p.port, p.password) == ("192.168.0.5", 4500, "pw")


def test_enable_websocket_keeps_other_keys(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "is_obs_running", lambda: False)
    path = write_cfg(tmp_path, server_enabled=False)
    S.enable_websocket(tmp_path)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["server_enabled"] is True and data["server_password"] == "s3cret"


def test_enable_websocket_refuses_when_running_or_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(S, "is_obs_running", lambda: True)
    write_cfg(tmp_path, server_enabled=False)
    with pytest.raises(RuntimeError):
        S.enable_websocket(tmp_path)
    monkeypatch.setattr(S, "is_obs_running", lambda: False)
    with pytest.raises(RuntimeError):
        S.enable_websocket(tmp_path / "never_run")


@pytest.fixture
def env(monkeypatch, tmp_path):
    state = {"exe": tmp_path / "obs64.exe", "running": True}
    monkeypatch.setattr(S, "find_obs", lambda custom=None: state["exe"])
    monkeypatch.setattr(S, "is_obs_running", lambda: state["running"])
    return state


def test_diagnose_steps(tmp_path, env):
    # 미설치
    env.update(exe=None, running=False)
    d = S.diagnose("localhost", FakeRec, config_dir=tmp_path)
    assert d.next_step == S.STEP_INSTALL and "설치" in S.describe(d)
    # 설치됨, 미실행
    env.update(exe=tmp_path / "obs64.exe")
    write_cfg(tmp_path)
    assert S.diagnose("localhost", FakeRec, config_dir=tmp_path).next_step == S.STEP_LAUNCH
    # WebSocket 꺼짐
    write_cfg(tmp_path / "off", server_enabled=False)
    env.update(running=True)
    assert S.diagnose("localhost", FakeRec, config_dir=tmp_path / "off").next_step == S.STEP_ENABLE
    # 실행 중인데 연결 실패
    d = S.diagnose("localhost", lambda: FakeRec(ok=False), config_dir=tmp_path)
    assert d.next_step == S.STEP_CONNECT and "refused" in S.describe(d)
    # 연결됐지만 장면이 비어 있음
    assert S.diagnose("localhost", lambda: FakeRec(sources=0), config_dir=tmp_path).next_step == S.STEP_SCENE
    # 정상
    d = S.diagnose("localhost", FakeRec, config_dir=tmp_path)
    assert d.next_step == S.STEP_OK and d.connected


def test_diagnose_remote_skips_local_checks(tmp_path, env):
    env.update(exe=None, running=False)
    d = S.diagnose("192.168.0.5", lambda: FakeRec(ok=False), config_dir=tmp_path)
    assert d.next_step == S.STEP_CONNECT and not d.local


def test_dialog_smoke(tmp_path, monkeypatch, env):
    pytest.importorskip("PySide6")
    import logging
    import os

    monkeypatch.setenv("QT_QPA_PLATFORM", os.environ.get("QT_QPA_PLATFORM", "offscreen"))
    from PySide6.QtWidgets import QApplication

    from lecture_manager.app_context import AppContext
    from lecture_manager.config import AppSettings
    from lecture_manager.ui.obs_setup_dialog import ObsSetupDialog

    QApplication.instance() or QApplication([])
    env.update(exe=None, running=False)
    ctx = AppContext(AppSettings(root_path=tmp_path / "root"))
    try:
        dlg = ObsSetupDialog(ctx)
        dlg._show(S.diagnose("localhost", FakeRec, config_dir=tmp_path))  # 미설치
        assert not dlg.b_download.isHidden() and dlg.b_launch.isHidden()
        env.update(exe=tmp_path / "obs64.exe")
        write_cfg(tmp_path)
        dlg._show(S.diagnose("localhost", FakeRec, config_dir=tmp_path))  # 미실행
        assert dlg.b_download.isHidden() and not dlg.b_launch.isHidden()
        dlg.close()
    finally:
        ctx.db.close()
        root_logger = logging.getLogger()
        for h in list(root_logger.handlers):
            if getattr(h, "baseFilename", "").startswith(str(tmp_path)):
                h.close()
                root_logger.removeHandler(h)


class FakeObsClient:
    """obsws-python ReqClient 흉내: 장면·입력만 기억한다."""

    def __init__(self, desktop_audio="데스크탑 오디오", kinds=("monitor_capture", "wasapi_output_capture")):
        from types import SimpleNamespace as NS

        self.NS = NS
        self.scenes = {"장면": []}
        self.inputs = {"데스크탑 오디오": "wasapi_output_capture"} if desktop_audio else {}
        self.desktop_audio, self.kinds, self.current = desktop_audio, list(kinds), "장면"
        self.version = "33.0.3"
        self.profile = {("Output", "Mode"): "Simple", ("SimpleOutput", "RecFormat2"): "hybrid_mov",
                        ("AdvOut", "RecFormat2"): "hybrid_mov", ("AdvOut", "RecType"): "Standard"}

    def get_version(self):
        return self.NS(obs_version=self.version, obs_web_socket_version="5.7.6")

    def get_profile_parameter(self, category, name):
        return self.NS(parameter_value=self.profile.get((category, name)), default_parameter_value=None)

    def set_profile_parameter(self, category, name, value):
        self.profile[(category, name)] = value

    def get_scene_list(self):
        return self.NS(scenes=[{"sceneName": n} for n in self.scenes])

    def create_scene(self, name):
        self.scenes[name] = []

    def get_scene_item_list(self, name):
        return self.NS(scene_items=[{"sourceName": s, "sceneItemId": i} for i, s in enumerate(self.scenes[name])])

    # 캔버스 1920x1080, 4K 모니터 소스가 원래 크기로 놓임 (화면의 1/4 만 녹화되는 상태)
    def get_video_settings(self):
        return self.NS(base_width=1920, base_height=1080, output_width=1920, output_height=1080)

    def get_scene_item_transform(self, scene, item_id):
        default = {"sourceWidth": 3840.0, "sourceHeight": 2160.0, "width": 3840.0, "height": 2160.0,
                   "positionX": 0.0, "positionY": 0.0, "boundsType": "OBS_BOUNDS_NONE"}
        return self.NS(scene_item_transform=self.__dict__.setdefault("transforms", {}).get((scene, item_id), default))

    def set_scene_item_transform(self, scene, item_id, transform):
        self.__dict__.setdefault("transforms", {})[(scene, item_id)] = dict(transform)

    def get_input_list(self, kind=None):
        return self.NS(inputs=[{"inputName": n, "inputKind": k} for n, k in self.inputs.items()])

    def get_input_kind_list(self, unversioned):
        return self.NS(input_kinds=self.kinds)

    def get_special_inputs(self):
        return self.NS(desktop1=self.desktop_audio)

    def create_input(self, scene, name, kind, settings, enabled):
        assert name not in self.inputs
        self.inputs[name] = kind
        self.scenes[scene].append(name)

    def create_scene_item(self, scene, name, enabled=None):
        self.scenes[scene].append(name)

    def set_current_program_scene(self, name):
        self.current = name

    def get_current_program_scene(self):
        return self.NS(current_program_scene_name=self.current)

    # 화면 캡처 소스의 모니터 선택 (OBS 33: 새 소스는 모니터가 비어 있음)
    monitors = [{"itemName": "[캡쳐할 화면을 선택하십시오]", "itemValue": "DUMMY", "itemEnabled": True},
                {"itemName": "DELL: 1920x1080 @ 1920,0", "itemValue": "MON2", "itemEnabled": True},
                {"itemName": "LS28: 3840x2160 @ 0,0 (주 모니터)", "itemValue": "MON1", "itemEnabled": True}]

    def get_input_settings(self, name):
        return self.NS(input_settings=dict(getattr(self, "settings", {}).get(name, {})))

    def get_input_properties_list_property_items(self, name, prop):
        return self.NS(property_items=self.monitors)

    def set_input_settings(self, name, settings, overlay):
        self.__dict__.setdefault("settings", {}).setdefault(name, {}).update(settings)


def make_rec(client):
    from lecture_manager.acquisition.obs_capture import ObsWebsocketRecorder

    rec = ObsWebsocketRecorder()
    rec._client = client
    return rec


def test_setup_recording_scene_creates_dedicated_scene():
    from lecture_manager.acquisition.obs_capture import RECORDING_SCENE, SCREEN_SOURCE

    c = FakeObsClient()
    done = make_rec(c).setup_recording_scene()
    assert c.scenes["장면"] == []  # 기존 장면은 그대로
    assert c.scenes[RECORDING_SCENE] == [SCREEN_SOURCE]  # 전역 데스크톱 오디오가 있으니 소리는 추가 안 함
    assert c.inputs[SCREEN_SOURCE] == "monitor_capture" and c.current == RECORDING_SCENE
    assert len(done) == 6  # 장면 + 화면 캡처 + 모니터 선택 + 캔버스 맞춤 + 녹화 형식 + 장면 전환
    # 두 번 눌러도 중복으로 만들지 않는다
    make_rec(c).setup_recording_scene()
    assert c.scenes[RECORDING_SCENE] == [SCREEN_SOURCE]
    assert make_rec(c).scene_info() == (RECORDING_SCENE, 1)


def test_setup_recording_scene_adds_audio_and_reuses_source():
    from lecture_manager.acquisition.obs_capture import AUDIO_SOURCE, RECORDING_SCENE, SCREEN_SOURCE

    c = FakeObsClient(desktop_audio=None)
    c.inputs[SCREEN_SOURCE] = "monitor_capture"  # 예전에 만든 소스가 남아 있음
    make_rec(c).setup_recording_scene()
    assert c.scenes[RECORDING_SCENE] == [SCREEN_SOURCE, AUDIO_SOURCE]


def test_setup_recording_scene_without_capture_kind():
    from lecture_manager.acquisition.obs_capture import ObsUnavailableError

    with pytest.raises(ObsUnavailableError):
        make_rec(FakeObsClient(kinds=("wasapi_output_capture",))).setup_recording_scene()


def test_new_screen_source_gets_primary_monitor():
    from lecture_manager.acquisition.obs_capture import RECORDING_SCENE, SCREEN_SOURCE

    c = FakeObsClient()
    done = make_rec(c).setup_recording_scene()
    assert c.settings[SCREEN_SOURCE] == {"monitor_id": "MON1"}  # 빈 화면 녹화 방지
    assert any("주 모니터" in d for d in done)


def test_existing_blank_source_is_fixed_before_recording_but_user_choice_kept():
    from lecture_manager.acquisition.obs_capture import RECORDING_SCENE, SCREEN_SOURCE

    c = FakeObsClient()
    c.scenes[RECORDING_SCENE] = [SCREEN_SOURCE]
    c.inputs[SCREEN_SOURCE] = "monitor_capture"
    c.current = RECORDING_SCENE
    rec = make_rec(c)
    assert rec.ensure_monitor_selected() == [(SCREEN_SOURCE, "LS28: 3840x2160 @ 0,0 (주 모니터)")]
    c.settings[SCREEN_SOURCE]["monitor_id"] = "MON2"  # 사용자가 다른 모니터를 고름
    assert rec.ensure_monitor_selected() == [] and c.settings[SCREEN_SOURCE]["monitor_id"] == "MON2"


def test_screen_larger_than_canvas_is_fitted():
    from lecture_manager.acquisition.obs_capture import RECORDING_SCENE, SCREEN_SOURCE

    c = FakeObsClient()
    make_rec(c).setup_recording_scene()
    t = c.transforms[(RECORDING_SCENE, 0)]
    assert t["boundsType"] == "OBS_BOUNDS_SCALE_INNER" and (t["boundsWidth"], t["boundsHeight"]) == (1920, 1080)
    assert (t["positionX"], t["positionY"]) == (0.0, 0.0)
    assert make_rec(c).fit_to_canvas(RECORDING_SCENE) == []  # 이미 맞춤 → 다시 바꾸지 않음


def test_user_sized_or_fitting_source_is_kept():
    from lecture_manager.acquisition.obs_capture import RECORDING_SCENE, SCREEN_SOURCE

    c = FakeObsClient()
    c.scenes[RECORDING_SCENE] = [SCREEN_SOURCE]
    c.inputs[SCREEN_SOURCE] = "monitor_capture"
    c.transforms = {(RECORDING_SCENE, 0): {"sourceWidth": 1920.0, "sourceHeight": 1080.0, "width": 1920.0,
                                           "height": 1080.0, "positionX": 0.0, "positionY": 0.0,
                                           "boundsType": "OBS_BOUNDS_NONE"}}  # 이미 캔버스와 같음
    assert make_rec(c).fit_to_canvas(RECORDING_SCENE) == []
    c.transforms[(RECORDING_SCENE, 0)] = {"boundsType": "OBS_BOUNDS_STRETCH", "width": 500.0}  # 사용자가 직접 지정
    assert make_rec(c).fit_to_canvas(RECORDING_SCENE) == []
    assert c.transforms[(RECORDING_SCENE, 0)]["boundsType"] == "OBS_BOUNDS_STRETCH"


def test_macos_screen_capture_gets_main_display_without_listing_monitors(monkeypatch):
    """macOS 화면 캡처(screen_capture)의 모니터 목록 요청은 OBS 33 을 강제 종료시킨다 → 목록을 묻지 않는다."""
    from lecture_manager.acquisition import obs_capture
    from lecture_manager.acquisition.obs_capture import RECORDING_SCENE, SCREEN_SOURCE

    monkeypatch.setattr(obs_capture, "main_display_uuid", lambda: "D0790158-DC9D-45E8-A7B4-E426923A1ACB")
    c = FakeObsClient(kinds=("screen_capture", "sck_audio_capture"))

    def crash(*a):
        raise AssertionError("macOS 화면 캡처의 모니터 목록을 요청하면 OBS 가 종료된다")

    c.get_input_properties_list_property_items = crash
    done = make_rec(c).setup_recording_scene()
    assert c.inputs[SCREEN_SOURCE] == "screen_capture"
    assert c.settings[SCREEN_SOURCE] == {"display_uuid": "D0790158-DC9D-45E8-A7B4-E426923A1ACB"}
    assert any("주 모니터" in d for d in done)
    c.settings[SCREEN_SOURCE]["display_uuid"] = "OTHER"  # 사용자가 고른 모니터는 유지
    assert make_rec(c).ensure_monitor_selected(RECORDING_SCENE) == []


def test_macos_screen_capture_on_remote_obs_is_left_alone(monkeypatch):
    from lecture_manager.acquisition import obs_capture
    from lecture_manager.acquisition.obs_capture import RECORDING_SCENE, SCREEN_SOURCE, ObsWebsocketRecorder

    monkeypatch.setattr(obs_capture, "main_display_uuid", lambda: "LOCAL-UUID")
    c = FakeObsClient(kinds=("screen_capture",))
    c.scenes[RECORDING_SCENE] = [SCREEN_SOURCE]
    c.inputs[SCREEN_SOURCE] = "screen_capture"
    c.current = RECORDING_SCENE
    rec = ObsWebsocketRecorder(host="192.168.0.20")  # 다른 Mac 의 OBS: 이 Mac 의 모니터 UUID 는 맞지 않음
    rec._client = c
    assert rec.ensure_monitor_selected() == []
    assert "display_uuid" not in getattr(c, "settings", {}).get(SCREEN_SOURCE, {})


# --- 녹화 파일 형식: MP4 ---

def test_setup_switches_recording_format_to_hybrid_mp4():
    c = FakeObsClient()
    done = make_rec(c).setup_recording_scene()
    assert c.profile[("SimpleOutput", "RecFormat2")] == "hybrid_mp4"
    assert any("MP4" in line and "껐다 켜면" in line for line in done)  # OBS 재시작 안내
    assert c.profile[("AdvOut", "RecFormat2")] == "hybrid_mov"  # 쓰지 않는 출력 모드는 그대로
    again = make_rec(c).setup_recording_scene()
    assert not any("MP4" in line for line in again)  # 이미 MP4 면 다시 안내하지 않음


def test_advanced_output_mode_changes_its_own_format():
    c = FakeObsClient()
    c.profile[("Output", "Mode")] = "Advanced"
    make_rec(c).setup_recording_scene()
    assert c.profile[("AdvOut", "RecFormat2")] == "hybrid_mp4"
    assert c.profile[("SimpleOutput", "RecFormat2")] == "hybrid_mov"


def test_recording_format_left_alone_when_not_ours_to_change():
    from lecture_manager.acquisition.obs_capture import ObsWebsocketRecorder

    for setup in (
        lambda c: c.profile.update({("SimpleOutput", "RecFormat2"): "mp4"}),            # 이미 MP4
        lambda c: c.profile.update({("SimpleOutput", "RecFormat2"): "fragmented_mp4"}),
        lambda c: setattr(c, "version", "30.1.2"),                                     # 하이브리드 MP4 미지원
        lambda c: c.profile.update({("Output", "Mode"): "Advanced", ("AdvOut", "RecType"): "FFmpeg",
                                    ("AdvOut", "RecFormat2"): "mkv"}),                 # 사용자 지정 FFmpeg 출력
    ):
        c = FakeObsClient()
        setup(c)
        before = dict(c.profile)
        rec = ObsWebsocketRecorder()
        rec._client = c
        assert rec.ensure_mp4_recording() is None
        assert c.profile == before


def test_scene_setup_survives_format_request_failure():
    from lecture_manager.acquisition.obs_capture import RECORDING_SCENE

    c = FakeObsClient()

    def refuse(*a):
        raise RuntimeError("request failed")

    c.get_profile_parameter = refuse
    done = make_rec(c).setup_recording_scene()
    assert c.current == RECORDING_SCENE and not any("MP4" in line for line in done)


def write_media(path, brand):
    path.write_bytes(b"\x00\x00\x00\x14ftyp" + brand + b"\x00" * 20)
    return path


def test_mov_content_saved_as_mp4_is_renamed_to_mov(tmp_path):
    from lecture_manager.acquisition.obs_capture import _match_container_extension

    src = write_media(tmp_path / "rec.mp4", b"qt  ")
    fixed = _match_container_extension(src)
    assert fixed == tmp_path / "rec.mov" and fixed.exists() and not src.exists()


def test_real_mp4_and_other_files_keep_their_names(tmp_path):
    from lecture_manager.acquisition.obs_capture import _match_container_extension

    mp4 = write_media(tmp_path / "a.mp4", b"iso4")
    assert _match_container_extension(mp4) == mp4
    mov = write_media(tmp_path / "b.mov", b"qt  ")
    assert _match_container_extension(mov) == mov
    missing = tmp_path / "remote.mp4"  # 다른 PC 의 OBS 가 만든 파일
    assert _match_container_extension(missing) == missing
    clash = write_media(tmp_path / "c.mp4", b"qt  ")
    (tmp_path / "c.mov").write_bytes(b"other")  # 같은 이름의 .mov 는 덮어쓰지 않음
    assert _match_container_extension(clash) == clash and (tmp_path / "c.mov").read_bytes() == b"other"


def test_stop_recording_returns_corrected_path(tmp_path):
    c = FakeObsClient()
    out = write_media(tmp_path / "2026-12-19 14-57-33.mp4", b"qt  ")
    c.stop_record = lambda: c.NS(output_path=str(out))
    c.get_record_status = lambda: c.NS(output_active=False, output_paused=False)
    assert make_rec(c).stop_recording() == tmp_path / "2026-12-19 14-57-33.mov"

