"""F14 녹화 방식: 현재 방식(모니터 전체)과 C안(Chrome 창만)."""

import os
import sys
from dataclasses import replace
from types import SimpleNamespace as NS

import pytest

from lecture_manager.acquisition import obs_capture as M
from lecture_manager.acquisition.obs_capture import (
    RECORDING_SCENE, WINDOW_SCENE, WINDOW_SOURCE, ObsCaptureLost, ObsUnavailableError, ObsWebsocketRecorder, window_crop,
)
from lecture_manager.domain.models import AcquireMethod, BatchOptions, JobStatus, RecordMode
from lecture_manager.queue.batch_recording import BatchCallbacks

from test_batch_recording import FAST, FakeBrowser, FakeRecorder, env, run  # noqa: F401
from test_project_storage_ui import win  # noqa: F401

U1, U2 = "https://example.com/1", "https://example.com/2"
WINDOW = replace(FAST, record_mode=RecordMode.WINDOW, method=AcquireMethod.RECORD)
VIEW = {"width": 1920.0, "height": 1080.0, "box": (0.0, 0.0, 1920.0, 1080.0)}


# ---- 옵션 ----------------------------------------------------------------
def test_old_lists_keep_current_mode():
    assert BatchOptions.from_dict({"fullscreen": True}).record_mode == RecordMode.SCREEN
    assert BatchOptions.from_dict(WINDOW.to_dict()).record_mode == RecordMode.WINDOW


# ---- 자르기 --------------------------------------------------------------
def test_crop_removes_tabs_and_address_bar():
    assert window_crop(1920, 1210, VIEW) == {"cropLeft": 4, "cropTop": 132, "cropRight": 4, "cropBottom": 2}


def test_crop_keeps_only_the_video_when_it_cannot_fill_the_page():
    view = {**VIEW, "box": (100.0, 50.0, 640.0, 360.0)}
    assert window_crop(1920, 1210, view) == {"cropLeft": 104, "cropTop": 182, "cropRight": 1184, "cropBottom": 672}


def test_crop_uses_page_when_video_is_outside():
    assert window_crop(1920, 1210, {**VIEW, "box": (0.0, 5000.0, 640.0, 360.0)})["cropBottom"] == 2


# ---- OBS -----------------------------------------------------------------
class FakeObs:
    def __init__(self, scenes=("내 장면",), titles=("LectureAI-abc - Chrome", "다른 창 - Chrome")):
        self.scenes, self.current, self.titles = list(scenes), scenes[0], titles
        self.inputs, self.items, self.settings = {}, {}, {}
        self.transform, self.recording, self.minimized = {}, False, False
        self.kinds, self.muted, self.slot, self.per_input = None, {"데스크탑 오디오": False, "보조": True, "마이크": False}, None, {}

    def get_input_kind_list(self, _): return NS(input_kinds=["window_capture", "monitor_capture", "wasapi_output_capture",
                                                                  "wasapi_process_output_capture"][:self.kinds])
    def get_scene_list(self): return NS(scenes=[{"sceneName": s} for s in self.scenes])
    def create_scene(self, name): self.scenes.append(name)
    def get_input_list(self): return NS(inputs=[{"inputName": n, "inputKind": k} for n, k in
                          {**self.inputs, **dict.fromkeys(self.muted, "wasapi_output_capture")}.items()])
    def get_special_inputs(self): return NS(desktop1="데스크탑 오디오", desktop2="보조", mic1="마이크")
    def get_input_mute(self, name): return NS(input_muted=self.muted[name])
    def set_input_mute(self, name, muted): self.muted[name] = muted
    def get_persistent_data(self, realm, slot): return NS(slot_value=self.slot)
    def set_persistent_data(self, realm, slot, value): self.slot = value
    def get_current_program_scene(self): return NS(current_program_scene_name=self.current)
    def set_current_program_scene(self, name): self.current = name
    def get_video_settings(self): return NS(base_width=1920, base_height=1080)
    def get_current_scene_transition(self): return NS(transition_duration=0)
    def get_record_status(self): return NS(output_active=self.recording, output_paused=False)

    def get_scene_item_list(self, scene):
        return NS(scene_items=[{"sourceName": n, "sceneItemId": i} for i, n in enumerate(self.items.get(scene, []), 1)])

    def create_input(self, scene, name, kind, settings, enabled):
        assert name not in self.inputs
        self.inputs[name] = kind
        self.per_input[name] = settings
        self.items.setdefault(scene, []).append(name)

    def remove_input(self, name):
        del self.inputs[name]
        for names in self.items.values():
            if name in names:
                names.remove(name)

    def set_input_settings(self, name, settings, overlay):
        self.per_input[name] = settings
        if name == WINDOW_SOURCE:
            self.settings.update(settings)

    def get_input_properties_list_property_items(self, name, prop):
        return NS(property_items=[{"itemName": f"[chrome.exe]: {t}", "itemValue": t} for t in self.titles])

    def get_scene_item_transform(self, scene, item):
        shown = self.current == scene and self.settings.get("window") and not self.minimized
        return NS(scene_item_transform={"sourceWidth": 1920.0 if shown else 0.0, "sourceHeight": 1210.0 if shown else 0.0})

    def set_scene_item_transform(self, scene, item, t): self.transform = t
    def start_record(self): self.recording = True

    def stop_record(self):
        self.recording = False
        return NS(output_path="C:/x/a.mkv")


@pytest.fixture
def obs(monkeypatch):
    monkeypatch.setattr(M, "WINDOW_RECORDING_SUPPORTED", True)
    monkeypatch.setattr(M, "WINDOW_WAIT_SECONDS", 1.0)

    def make(scene=None, **kw):
        rec = ObsWebsocketRecorder(scene=scene)
        rec._client = FakeObs(**kw)
        return rec, rec._client
    return make


def test_selects_exact_window_and_restores_scene(obs):
    rec, c = obs()
    rec.select_window("LectureAI-abc", VIEW)
    assert c.current == WINDOW_SCENE and c.settings["window"] == "LectureAI-abc - Chrome"
    assert c.settings["priority"] == 1 and c.transform["cropTop"] == 132
    rec.start_recording()
    assert c.current == WINDOW_SCENE and rec.capture_problems() == []
    c.minimized = True
    assert rec.capture_problems() == [WINDOW_SOURCE]
    rec.stop_recording()
    assert c.current == "내 장면"


def test_only_the_lecture_sound_is_recorded(obs):
    rec, c = obs()
    rec.select_window("LectureAI-abc", VIEW)
    assert rec.window_audio_isolated and all(c.muted.values())
    assert c.per_input[M.WINDOW_AUDIO_SOURCE]["window"] == "LectureAI-abc - Chrome"
    assert c.slot == ["데스크탑 오디오", "마이크"]
    rec.release_window()
    assert c.muted == {"데스크탑 오디오": False, "보조": True, "마이크": False} and c.slot == []  # 사용자가 음소거한 것은 그대로


def test_sound_source_is_new_for_each_window(obs):
    """있던 소스의 창만 바꾸면 실제 OBS 에서는 소리가 녹음되지 않는다. 창을 지정해 새로 만들어야 한다."""
    rec, c = obs()
    rec.select_window("LectureAI-abc", VIEW)
    created = []
    c.set_input_settings = lambda name, settings, overlay, old=c.set_input_settings: (
        created.append(name), old(name, settings, overlay))
    rec.select_window("LectureAI-abc", VIEW)
    assert c.per_input[M.WINDOW_AUDIO_SOURCE] == {"window": "LectureAI-abc - Chrome", "priority": 1}
    assert M.WINDOW_AUDIO_SOURCE not in created
    assert c.items[M.WINDOW_SCENE].count(M.WINDOW_AUDIO_SOURCE) == 1


def test_mute_is_undone_after_a_crash(obs):
    rec, c = obs()
    rec.select_window("LectureAI-abc", VIEW)
    after = ObsWebsocketRecorder()  # 앱이 갑자기 꺼졌다가 다시 연결
    after._client = c
    after.restore_sound()
    assert not c.muted["데스크탑 오디오"]


def test_other_connection_does_not_undo_the_mute(obs):
    """수집 중에 'OBS 연결 도우미'가 연결했다 끊어도 다른 앱의 소리가 섞이지 않는다."""
    rec, c = obs()
    rec.select_window("LectureAI-abc", VIEW)
    helper = ObsWebsocketRecorder()
    helper._client = c
    helper.release_window()
    assert all(c.muted.values())
    c.muted["데스크탑 오디오"] = False  # 준비한 뒤 풀렸어도
    rec._wait_active = lambda active: True
    rec.start_recording()
    assert all(c.muted.values())


def test_old_windows_keeps_system_sound(obs):
    rec, c = obs()
    c.kinds = 3
    rec.select_window("LectureAI-abc", VIEW)
    assert not rec.window_audio_isolated and not c.muted["데스크탑 오디오"]


def test_missing_window_is_not_replaced_by_another(obs):
    rec, c = obs(titles=("다른 창 - Chrome",))
    with pytest.raises(ObsCaptureLost):
        rec.select_window("LectureAI-abc", VIEW)
    assert not c.settings["window"] and not c.recording
    rec.release_window()
    assert c.current == "내 장면"


def test_does_not_touch_scene_while_user_is_recording(obs):
    rec, c = obs()
    c.recording = True
    with pytest.raises(ObsUnavailableError):
        rec.select_window("LectureAI-abc", VIEW)
    assert c.current == "내 장면" and WINDOW_SCENE not in c.scenes


def test_screen_mode_never_records_a_leftover_window_scene(obs):
    """창 녹화 중 앱이 갑자기 꺼져 OBS 에 그 장면이 남아 있어도 현재 방식은 모니터 장면으로 녹화한다."""
    rec, c = obs(scenes=(WINDOW_SCENE, RECORDING_SCENE))
    rec.start_recording()
    assert c.current == RECORDING_SCENE
    rec, c = obs(scenes=(WINDOW_SCENE,))
    with pytest.raises(ObsUnavailableError, match="장면"):
        rec.start_recording()
    assert not c.recording


# ---- macOS -----------------------------------------------------------------
class FakeMacObs(FakeObs):
    """macOS OBS: 화면 캡처 소스가 창도 잡는다. 최소화해도 크기가 그대로이고, 멈추면 '다시 시작' 버튼만 눌린다."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.muted, self.stopped, self.special = {}, set(), None

    def get_input_kind_list(self, _): return NS(input_kinds=["screen_capture", "sck_audio_capture", "window_capture"])
    def get_special_inputs(self): return NS(desktop1=self.special)

    def create_input(self, scene, name, kind, settings, enabled):
        super().create_input(scene, name, kind, settings, enabled)
        self.stopped.discard(name)

    def get_input_properties_list_property_items(self, name, prop):
        assert (name, prop) == (WINDOW_SOURCE, "window")  # 다른 목록을 요청하면 OBS 가 강제 종료된다
        return NS(property_items=[{"itemName": " ", "itemValue": 0}] + [
            {"itemName": f"[Google Chrome] {t}", "itemValue": i} for i, t in enumerate(self.titles, 101)])

    def press_input_properties_button(self, name, button):
        if name not in self.stopped:
            raise RuntimeError("disabled")


@pytest.fixture
def mac(obs, monkeypatch):
    def make(state="open", **kw):
        rec, _ = obs()
        rec._client = FakeMacObs(**kw)
        shown = NS(state=state)
        monkeypatch.setattr(M, "window_state", lambda window: shown.state if window == 101 else None)
        return rec, rec._client, shown
    return make


def test_mac_records_the_window_with_all_sound(mac):
    rec, c, _ = mac()
    rec.select_window("LectureAI-abc", VIEW)
    assert c.current == WINDOW_SCENE and c.settings == {"type": 1, "window": 101, "show_cursor": False}
    assert c.inputs == {WINDOW_SOURCE: "screen_capture", M.WINDOW_AUDIO_SOURCE: "sck_audio_capture"}
    assert c.per_input[M.WINDOW_AUDIO_SOURCE] == {"type": 0}
    assert not rec.window_audio_isolated and c.muted == {WINDOW_SOURCE: True}  # 소리가 두 번 녹음되지 않는다
    assert c.transform["cropTop"] == 132 and rec.capture_problems() == []
    rec.select_window("LectureAI-abc", VIEW)  # 다음 강의
    rec.release_window()
    assert c.current == "내 장면" and not c.inputs  # 끝나면 창 캡처를 남기지 않는다


def test_mac_keeps_the_users_own_desktop_sound(mac):
    rec, c, _ = mac()
    c.special = "BlackHole"
    rec.select_window("LectureAI-abc", VIEW)
    assert list(c.inputs) == [WINDOW_SOURCE]


def test_mac_tells_a_lost_window_from_a_broken_capture(mac):
    rec, c, window = mac()
    rec.select_window("LectureAI-abc", VIEW)
    for window.state in ("hidden", "closed"):
        assert rec.capture_problems() == [WINDOW_SOURCE]
    window.state = "open"
    c.stopped = {WINDOW_SOURCE}
    assert rec.capture_problems() == [M.WINDOW_STREAM]
    c.stopped = {M.WINDOW_AUDIO_SOURCE}
    assert rec.capture_problems() == [M.WINDOW_AUDIO_SOURCE]


def test_mac_missing_window_leaves_nothing_behind(mac):
    rec, c, _ = mac(titles=("다른 창",))
    with pytest.raises(ObsCaptureLost):
        rec.select_window("LectureAI-abc", VIEW)
    rec.release_window()
    assert c.current == "내 장면" and not c.inputs


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS 전용")
def test_window_state_reads_real_windows():
    from lecture_manager.platform_utils import window_state
    assert window_state(0x7FFFFFFF) == "closed"


# ---- 실행기 --------------------------------------------------------------
class WindowRecorder(FakeRecorder):
    def __init__(self, out_dir):
        super().__init__(out_dir)
        self.titles, self.released, self.lost, self.fail = [], 0, False, None
        self.window_audio_isolated = True

    def canvas_size(self): return 1920, 1080
    def capture_problems(self): return [WINDOW_SOURCE] if self.lost else []
    def release_window(self): self.released += 1

    def select_window(self, title, view):
        assert view == VIEW
        self.titles.append(title)
        if self.fail:
            raise self.fail


class WindowBrowser(FakeBrowser):
    def __init__(self, **kw):
        super().__init__(**kw)
        self.calls, self.minimized = [], False

    def prepare_video(self, fullscreen): self.calls.append(("prepare_video", fullscreen))
    def release_title(self): self.calls.append("release_title")
    def window_minimized(self): return self.minimized
    def play(self, fullscreen): self.calls.append(("play", fullscreen))

    def prepare_window(self, title, w, h):
        self.calls.append(("prepare_window", w, h))
        return VIEW


@pytest.mark.parametrize("mode", [RecordMode.WINDOW, RecordMode.BROWSER])
def test_window_mode_records_each_item_without_fullscreen(env, mode):
    browser, rec = WindowBrowser(), WindowRecorder(env[3])
    runner, batch_id, _ = run(env, [U1, U2], browser, replace(WINDOW, record_mode=mode), recorder=rec)
    runner.run()
    assert [j.status for j in env[1].batch_jobs(batch_id)] == [JobStatus.COMPLETED] * 2
    assert browser.calls == [("prepare_window", 1920, 1080), "release_title", ("play", False)] * 2
    assert len(set(rec.titles)) == 2 and rec.starts == 2


def test_screen_mode_flow_is_unchanged(env):
    browser, rec = WindowBrowser(), WindowRecorder(env[3])
    runner, *_ = run(env, [U1], browser, replace(FAST, method=AcquireMethod.RECORD), recorder=rec)
    runner.run()
    assert browser.calls == [("prepare_video", True), ("play", True)] and rec.titles == []


@pytest.mark.parametrize("when", ["before", "during"])
def test_lost_window_pauses_then_resumes(env, when):
    browser, rec, messages = WindowBrowser(), WindowRecorder(env[3]), []
    if when == "before":
        rec.fail = ObsCaptureLost("창을 잡지 못함")
    else:
        browser.on_state = lambda b: setattr(rec, "lost", not messages)

    def attention(msg):
        messages.append(msg)
        assert not rec.active  # 잘못된 화면이 계속 녹화되지 않는다
        rec.fail, rec.lost = None, False
        runner.resume()
    runner, batch_id, _ = run(env, [U1], browser, WINDOW, BatchCallbacks(on_attention=attention), recorder=rec)
    runner.run()
    [job] = env[1].batch_jobs(batch_id)
    assert len(messages) == 1 and job.status == JobStatus.COMPLETED
    assert len(env[1].assets_for_lecture(job.lecture_id)) == 1


def test_minimized_window_pauses_on_mac(env, monkeypatch):
    """macOS 의 OBS 는 최소화된 창을 알려 주지 않으므로 브라우저에 물어본다."""
    from lecture_manager.queue import batch_recording as R
    monkeypatch.setattr(R, "IS_MAC", True)
    browser, rec, messages = WindowBrowser(), WindowRecorder(env[3]), []
    browser.on_state = lambda b: setattr(b, "minimized", not messages)

    def attention(msg):
        messages.append(msg)
        browser.minimized = False
        runner.resume()
    runner, batch_id, _ = run(env, [U1], browser, WINDOW, BatchCallbacks(on_attention=attention), recorder=rec)
    runner.run()
    assert len(messages) == 1 and "숨김" in messages[0]
    assert env[1].batch_jobs(batch_id)[0].status == JobStatus.COMPLETED


def test_broken_capture_is_recorded_again_without_asking(env):
    """창은 그대로인데 캡처만 끊기면 (원격 연결 변경 등) 사용자를 기다리지 않고 다시 녹화한다."""
    from lecture_manager.acquisition.obs_capture import WINDOW_STREAM
    browser, rec, messages = WindowBrowser(), WindowRecorder(env[3]), []
    rec.capture_problems = lambda: [WINDOW_STREAM] if rec.starts == 1 else []
    runner, batch_id, _ = run(env, [U1], browser, WINDOW, BatchCallbacks(on_attention=messages.append), recorder=rec)
    runner.run()
    assert rec.starts == 2 and not messages
    assert env[1].batch_jobs(batch_id)[0].status == JobStatus.COMPLETED


# ---- 설정 화면 -----------------------------------------------------------
@pytest.fixture
def supported(monkeypatch):
    from lecture_manager.ui import batch_recording_window as ui
    monkeypatch.setattr(ui, "WINDOW_RECORDING_SUPPORTED", True)


def test_settings_save_cancel_and_restore(supported, win):
    app, ctx, w, ui, mp = win
    assert list(w.record_modes) == [RecordMode.SCREEN, RecordMode.WINDOW, RecordMode.BROWSER]
    assert w._record_mode() == RecordMode.SCREEN and w.fullscreen.isEnabled()
    w._add_urls(U1)
    pick = lambda mode, result: lambda: w.record_modes[mode].setChecked(True) or result
    mp.setattr(w.settings_dialog, "exec", pick(RecordMode.WINDOW, 0))
    w._settings()
    assert w._record_mode() == RecordMode.SCREEN  # 취소
    mp.setattr(w.settings_dialog, "exec", pick(RecordMode.WINDOW, 1))
    w._settings()
    assert ctx.db.batch_options(w.batch_id).record_mode == RecordMode.WINDOW
    assert not w.fullscreen.isEnabled() and w.fullscreen.isChecked()  # 전체화면 값은 유지
    w.record_modes[RecordMode.SCREEN].setChecked(True)
    w._restore()
    assert w._record_mode() == RecordMode.WINDOW


def test_modes_are_disabled_when_nothing_is_recorded(supported, win):
    app, ctx, w, ui, mp = win
    w.record_modes[RecordMode.WINDOW].setChecked(True)
    for method, enabled in (("download", False), ("audio", False), ("record", True), ("auto", True)):
        w.method.setCurrentIndex(w.method.findData(method))
        assert {r.isEnabled() for r in w.record_modes.values()} == {enabled}
        assert w._record_mode() == RecordMode.WINDOW


# ---- 실제 Chrome ---------------------------------------------------------
@pytest.mark.skipif(not os.environ.get("RUN_BROWSER_TESTS"), reason="실제 Chrome 필요 (RUN_BROWSER_TESTS=1)")
def test_real_chrome_fills_window_without_fullscreen(tmp_path):
    from test_chrome_fullscreen import VIDEO, open_page, window_state

    ctl = open_page(tmp_path, f"<iframe name=player srcdoc=\"{VIDEO}\"></iframe>", "player")
    try:
        page = ctl._page
        page.evaluate("document.title = '원래 제목'")
        view = ctl.prepare_window("LectureAI-test", 1280, 720)
        assert window_state(ctl) == "normal" and page.title() == "LectureAI-test"
        assert abs(view["width"] / view["height"] - 16 / 9) < 0.02
        x, y, w, h = view["box"]
        assert (abs(x), abs(y)) == (0, 0) and abs(w - view["width"]) <= 2 and abs(h - view["height"]) <= 2
        page.evaluate("document.title = '페이지가 바꾼 제목'")
        page.wait_for_function("document.title === 'LectureAI-test'")
        ctl.release_title()
        assert page.title() == "원래 제목"
        ctl.stop_video()
        assert page.evaluate("() => document.querySelectorAll('[data-lm-style]').length") == 0
    finally:
        ctl.close()
