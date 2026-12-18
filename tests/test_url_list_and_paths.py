import pytest

from lecture_manager.queue.url_list import parse_duration, parse_url_list
from lecture_manager.storage.paths import move_into_place, safe_filename


def test_parse_url_list_formats():
    text = """
    # 주석
    https://example.com/1
    https://example.com/2 | 2강 비트매칭 | 20:30
    https://example.com/3\t3강\t18
    https://example.com/1/
    ftp://bad
    https://example.com/4 | 4강 | abc
    """
    r = parse_url_list(text)
    assert [i.url for i in r.items] == ["https://example.com/1", "https://example.com/2",
                                        "https://example.com/3", "https://example.com/4"]
    assert r.items[1].title == "2강 비트매칭" and r.items[1].expected_duration == 1230
    assert r.items[2].expected_duration == 18 * 60
    assert r.duplicates == ["https://example.com/1/"]
    assert len(r.errors) == 2


def test_parse_url_list_skips_existing():
    r = parse_url_list("https://a.com/x\nhttps://a.com/y", existing_urls={"https://a.com/x"})
    assert [i.url for i in r.items] == ["https://a.com/y"]


@pytest.mark.parametrize("text,sec", [("20", 1200), ("20분", 1200), ("1:02:03", 3723), ("", None)])
def test_parse_duration(text, sec):
    assert parse_duration(text) == sec


def test_safe_filename():
    assert safe_filename('a<b>:c"/d\\e|f?g*') == "a_b__c__d_e_f_g_"
    assert safe_filename("CON") == "_CON"
    assert safe_filename("  ...  ") == "untitled"
    assert len(safe_filename("x" * 300)) == 80


def test_move_never_overwrites(tmp_path):
    dest = tmp_path / "out" / "original_video.mkv"
    dest.parent.mkdir()
    dest.write_text("old")
    src = tmp_path / "new.mkv"
    src.write_text("new")
    final = move_into_place(src, dest)
    assert final.name == "original_video_2.mkv"
    assert dest.read_text() == "old" and final.read_text() == "new"


def test_lecture_file_is_numbered_in_folder(tmp_path):
    from lecture_manager.storage.paths import lecture_file, metadata_path

    f = lecture_file(tmp_path, 7, 'Setting Up: "Home" Studio', ".mp4")
    assert f.parent == tmp_path and f.name == "007_Setting Up_ _Home_ Studio.mp4"
    assert metadata_path(f) == tmp_path / ".lectureai" / "007_Setting Up_ _Home_ Studio.json"


def test_metadata_path_finds_old_layout(tmp_path):
    from lecture_manager.storage.paths import metadata_path

    video = tmp_path / "5_강의" / "source" / "original_video.mp4"
    old = tmp_path / "5_강의" / "metadata" / "lecture.json"
    old.parent.mkdir(parents=True)
    old.write_text("{}")
    assert metadata_path(video) == old
