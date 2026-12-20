"""OBS 화면·소리 캡처가 멈췄을 때 (예: 모니터 없는 Mac 에서 원격 화면 공유를 끊음) 알아채고 살리는지."""

import logging
from types import SimpleNamespace as NS

import pytest

from lecture_manager.acquisition import obs_capture as M
from lecture_manager.acquisition.obs_capture import (
    AUDIO_SOURCE, RECORDING_SCENE, SCREEN_SOURCE, ObsCaptureLost, ObsWebsocketRecorder,
)


class ButtonDisabled(Exception):
    """obs-websocket 604: 버튼이 비활성 (= 캡처가 멈추지 않음)."""


class FakeObs:
    """녹화 장면에 화면·소리 캡처가 있는 OBS. 소스마다 '화면 크기'와 '멈춤' 상태를 기억한다."""

    def __init__(self):
        self.sources = {}   # name -> dict(kind, settings, width, failed)
        self.items = []     # [{"sourceName", "sceneItemId", "sceneItemEnabled", "sceneItemIndex"}]
        self.transforms = {}
        self.next_id = 1
        self.removed, self.created, self.indexes = [], [], {}
        self.new_sources_work = True     # 새로 만든 소스가 화면을 받는지
        self.add(SCREEN_SOURCE, "screen_capture", {"display_uuid": "OLD"}, width=1920)
        self.add(AUDIO_SOURCE, "sck_audio_capture", {})

    def add(self, name, kind, settings, width=0, failed=False, enabled=True):
        self.sources[name] = dict(kind=kind, settings=dict(settings), width=width, failed=failed)
        item = {"sourceName": name, "sceneItemId": self.next_id, "sceneItemEnabled": enabled,
                "sceneItemIndex": len(self.items)}
        self.items.append(item)
        self.transforms[self.next_id] = {"sourceWidth": float(width), "positionX": 0.0, "positionY": 0.0,
                                         "scaleX": 1.0, "scaleY": 1.0, "boundsType": "OBS_BOUNDS_SCALE_INNER",
                                         "boundsWidth": 1920.0, "boundsHeight": 1080.0, "width": 1920.0}
        self.next_id += 1
        return item["sceneItemId"]

    def get_current_program_scene(self):
        return NS(current_program_scene_name=RECORDING_SCENE)

    def get_input_list(self, kind=None):
        return NS(inputs=[{"inputName": n, "inputKind": s["kind"]} for n, s in self.sources.items()])

    def get_scene_item_list(self, scene):
        return NS(scene_items=[dict(i) for i in self.items])

    def get_scene_item_transform(self, scene, item_id):
        t = dict(self.transforms[item_id])
        name = next(i["sourceName"] for i in self.items if i["sceneItemId"] == item_id)
        t["sourceWidth"] = float(self.sources[name]["width"])
        return NS(scene_item_transform=t)

    def set_scene_item_transform(self, scene, item_id, transform):
        assert transform.get("boundsWidth", 1) >= 1 and transform.get("scaleX", 1)  # OBS 가 거부하는 값 금지
        self.transforms[item_id].update(transform)

    def set_scene_item_index(self, scene, item_id, index):
        self.indexes[item_id] = index

    def press_input_properties_button(self, name, prop):
        assert prop == "reactivate_capture"
        if not self.sources[name]["failed"]:
            raise ButtonDisabled("The property item found is not enabled.")
        # 실제 OBS 33: 다시 시작을 시도하며 '멈춤' 표시를 지우지만 캡처는 살아나지 않는다
        self.sources[name]["failed"] = False

    def get_input_settings(self, name):
        return NS(input_settings=dict(self.sources[name]["settings"]))

    def remove_input(self, name):
        self.removed.append(name)
        del self.sources[name]
        self.items = [i for i in self.items if i["sourceName"] != name]

    def create_input(self, scene, name, kind, settings, enabled):
        assert name not in self.sources
        self.created.append((name, kind, dict(settings), enabled))
        width = 1920 if self.new_sources_work and kind == "screen_capture" else 0
        item_id = self.add(name, kind, settings, width=width, failed=not self.new_sources_work, enabled=enabled)
        return NS(scene_item_id=item_id, input_uuid="x")


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr(M, "CAPTURE_SETTLE_SECONDS", 0.0)
    monkeypatch.setattr(M, "CAPTURE_WAIT_SECONDS", 0.0)
    monkeypatch.setattr(M.time, "sleep", lambda s: None)
    monkeypatch.setattr(M, "active_display_uuids", lambda: ["OLD"])
    monkeypatch.setattr(M, "main_display_uuid", lambda: "OLD")


def recorder(obs):
    rec = ObsWebsocketRecorder()
    rec._client = obs
    return rec


def test_healthy_capture_is_left_alone(fast):
    obs = FakeObs()
    rec = recorder(obs)
    assert rec.capture_problems() == []
    assert rec.ensure_capture() == []
    assert obs.removed == [] and obs.created == []


def test_dead_screen_and_audio_are_recreated_in_place(fast):
    obs = FakeObs()
    obs.sources[SCREEN_SOURCE]["width"] = 0       # 화면을 받지 못함
    obs.sources[AUDIO_SOURCE]["failed"] = True    # 소리 캡처가 멈춤
    old_screen_t = obs.transforms[1]
    rec = recorder(obs)
    assert rec.capture_problems() == [SCREEN_SOURCE, AUDIO_SOURCE]

    notes = rec.ensure_capture()

    assert len(notes) == 2 and all("다시 연결" in n for n in notes)
    assert obs.removed == [SCREEN_SOURCE, AUDIO_SOURCE]
    assert [c[:3] for c in obs.created] == [(SCREEN_SOURCE, "screen_capture", {"display_uuid": "OLD"}),
                                            (AUDIO_SOURCE, "sck_audio_capture", {})]
    new_screen = next(i for i in obs.items if i["sourceName"] == SCREEN_SOURCE)
    assert obs.transforms[new_screen["sceneItemId"]]["boundsWidth"] == old_screen_t["boundsWidth"]
    assert obs.indexes[new_screen["sceneItemId"]] == 0  # 장면 안 순서도 그대로
    assert rec.capture_problems() == []


def test_vanished_display_is_replaced_by_current_main_display(fast, monkeypatch):
    # 원격 화면 공유의 가상 모니터가 사라지고 다른 모니터가 생김
    monkeypatch.setattr(M, "active_display_uuids", lambda: ["NEW"])
    monkeypatch.setattr(M, "main_display_uuid", lambda: "NEW")
    obs = FakeObs()
    obs.sources[SCREEN_SOURCE]["width"] = 0
    recorder(obs).ensure_capture()
    assert obs.created[0][2] == {"display_uuid": "NEW"}


def test_capture_that_stays_dead_stops_with_clear_message(fast):
    obs = FakeObs()
    obs.sources[SCREEN_SOURCE]["width"] = 0
    obs.new_sources_work = False
    with pytest.raises(ObsCaptureLost, match="OBS를 껐다 켠"):
        recorder(obs).ensure_capture()


def test_users_own_source_is_never_deleted(fast):
    obs = FakeObs()
    obs.add("내 화면", "screen_capture", {"display_uuid": "OLD"}, width=0)
    with pytest.raises(ObsCaptureLost, match="내 화면"):
        recorder(obs).ensure_capture()
    assert "내 화면" in obs.sources and obs.removed == []


def test_source_that_starts_up_by_itself_is_not_recreated(fast, monkeypatch):
    obs = FakeObs()
    obs.sources[SCREEN_SOURCE]["width"] = 0
    calls = {"n": 0}
    real = FakeObs.get_scene_item_transform

    def warming_up(self, scene, item_id):  # 두 번째 확인부터 화면이 들어옴
        calls["n"] += 1
        if calls["n"] > 1:
            self.sources[SCREEN_SOURCE]["width"] = 1920
        return real(self, scene, item_id)

    monkeypatch.setattr(FakeObs, "get_scene_item_transform", warming_up)
    monkeypatch.setattr(M, "CAPTURE_SETTLE_SECONDS", 5.0)
    assert recorder(obs).ensure_capture() == []
    assert obs.removed == []


def test_hidden_items_and_other_capture_kinds_are_not_checked(fast):
    obs = FakeObs()
    obs.add("Windows 모니터", "monitor_capture", {}, width=0)
    obs.add("꺼 둔 화면", "screen_capture", {}, width=0, enabled=False)
    assert recorder(obs).capture_problems() == []


def test_disabled_button_errors_are_kept_out_of_the_log(caplog):
    logger = logging.getLogger("obsws_python.reqs.ReqClient")
    with caplog.at_level(logging.ERROR):
        logger.error("OBSSDKRequestError: Request PressInputPropertiesButton returned code 604.")
        logger.error("OBSSDKRequestError: Request StartRecord returned code 500.")
    assert [r.getMessage() for r in caplog.records] == ["OBSSDKRequestError: Request StartRecord returned code 500."]


def test_audio_found_dead_by_button_stays_dead_until_recreated(fast):
    obs = FakeObs()
    obs.sources[AUDIO_SOURCE]["failed"] = True
    rec = recorder(obs)
    assert rec.capture_problems() == [AUDIO_SOURCE]
    assert rec.capture_problems() == [AUDIO_SOURCE]  # 버튼을 눌러 '멈춤' 표시가 지워져도 기억한다
    rec.ensure_capture()
    assert obs.removed == [AUDIO_SOURCE]
    assert rec.capture_problems() == []


def test_mid_recording_loss_is_recreated_on_retry(fast):
    obs = FakeObs()
    rec = recorder(obs)
    assert rec.capture_problems() == []
    obs.sources[AUDIO_SOURCE]["failed"] = True     # 녹화 중 소리 캡처가 멈춤
    assert rec.capture_problems() == [AUDIO_SOURCE]  # 녹화 중 확인 (여기서 버튼이 눌려 표시가 지워짐)
    assert rec.ensure_capture()                       # 다시 녹화하기 전에 새로 만든다
    assert obs.removed == [AUDIO_SOURCE]


def test_after_giving_up_the_next_check_starts_fresh(fast):
    obs = FakeObs()
    obs.sources[AUDIO_SOURCE]["failed"] = True
    obs.new_sources_work = False
    rec = recorder(obs)
    with pytest.raises(ObsCaptureLost):
        rec.ensure_capture()
    obs.sources[AUDIO_SOURCE]["failed"] = False    # 사용자가 OBS 를 다시 켬
    obs.new_sources_work = True
    assert rec.ensure_capture() == []
