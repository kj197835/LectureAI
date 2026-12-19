"""녹화용 Chrome 프로필: macOS 전체화면에서 도구 막대(탭·주소창)를 숨기는 설정."""

import json

from lecture_manager.browser.chrome_session import hide_fullscreen_toolbar


def read_prefs(profile):
    return json.loads((profile / "Default" / "Preferences").read_text(encoding="utf-8"))


def test_new_profile_gets_toolbar_hidden(tmp_path):
    hide_fullscreen_toolbar(tmp_path)
    assert read_prefs(tmp_path) == {"browser": {"show_fullscreen_toolbar": False}}


def test_existing_preferences_are_kept(tmp_path):
    prefs = tmp_path / "Default" / "Preferences"
    prefs.parent.mkdir()
    prefs.write_text(json.dumps({"browser": {"window_placement": {"left": 1}}, "profile": {"name": "녹화"}}),
                     encoding="utf-8")
    hide_fullscreen_toolbar(tmp_path)
    assert read_prefs(tmp_path) == {
        "browser": {"window_placement": {"left": 1}, "show_fullscreen_toolbar": False},
        "profile": {"name": "녹화"},
    }
    assert [p.name for p in prefs.parent.iterdir()] == ["Preferences"]  # 임시 파일이 남지 않음


def test_already_hidden_is_not_rewritten(tmp_path):
    prefs = tmp_path / "Default" / "Preferences"
    prefs.parent.mkdir()
    prefs.write_text('{"browser": {"show_fullscreen_toolbar": false}}', encoding="utf-8")
    hide_fullscreen_toolbar(tmp_path)
    assert prefs.read_text(encoding="utf-8") == '{"browser": {"show_fullscreen_toolbar": false}}'


def test_unreadable_preferences_are_left_alone(tmp_path, caplog):
    prefs = tmp_path / "Default" / "Preferences"
    prefs.parent.mkdir()
    prefs.write_text("{broken", encoding="utf-8")
    hide_fullscreen_toolbar(tmp_path)  # 예외 없이 건너뜀
    assert prefs.read_text(encoding="utf-8") == "{broken"
    assert "도구 막대" in caplog.text
