"""발행 규칙: 릴리즈 설명에 OS 별 파일·커밋을 남기고 다시 읽을 수 있어야 한다 (다른 OS 파일 정보 유지)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import bump_version as B  # noqa: E402
import publish_common as P  # noqa: E402
import pytest  # noqa: E402


def test_platform_detection():
    assert P.platform_of("LectureAI-1.0-Windows-Setup.exe") == "Windows"
    assert P.platform_of("LectureAI-1.0-macOS-arm64.pkg") == "macOS"
    assert P.platform_of("notes.txt") is None


def test_notes_keep_each_platform_commit():
    files = {"Windows": ("LectureAI-1.1-Windows-Setup.exe", "abc1234def56"),
             "macOS": ("LectureAI-1.1-macOS-arm64.pkg", "0302497aaaaa")}
    body = P._notes("LectureAI", "1.1", files)
    parsed = {m.group(1): (m.group(3), m.group(2)) for m in P._MARK.finditer(body)}
    assert parsed == files
    assert "`LectureAI-1.1-Windows-Setup.exe`" in body and "Apple Silicon" in body


@pytest.mark.parametrize("old,new", [("1.0", "1.01"), ("1.01", "1.02"), ("1.09", "1.10"), ("1.10", "1.11"), ("1.99", "2.00")])
def test_each_publish_adds_a_hundredth(tmp_path, old, new):
    f = tmp_path / "__init__.py"
    f.write_bytes(f'"""설명 1.0"""\n# 주석\n__version__ = "{old}"\n'.encode())
    assert B.bump(f) == (old, new)
    assert f.read_bytes().decode() == f'"""설명 1.0"""\n# 주석\n__version__ = "{new}"\n'


def test_bump_matches_real_version_file():
    from lecture_manager import __version__
    assert B._LINE.search(B.VERSION_FILE.read_text(encoding="utf-8"))[1] == __version__
