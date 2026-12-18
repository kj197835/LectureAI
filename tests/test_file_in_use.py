"""녹화 파일이 아직 OBS 에 열려 있을 때 (WinError 32) 옮기기."""

import subprocess
import sys
import time

import pytest

from lecture_manager.platform_utils import IS_WINDOWS
from lecture_manager.storage import paths as P

pytestmark = pytest.mark.skipif(not IS_WINDOWS, reason="Windows 파일 잠금 동작")

HOLD = "import sys,time; f=open(sys.argv[1],'ab'); print('open',flush=True); time.sleep(float(sys.argv[2])); f.write(b'END'); f.close()"


def hold_open(path, seconds):
    """다른 프로세스가 파일을 열고 있다가 끝에 내용을 더 쓰고 닫는다 (OBS 의 MP4 마무리 흉내)."""
    p = subprocess.Popen([sys.executable, "-c", HOLD, str(path), str(seconds)], stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "open"
    return p


def test_file_in_use_detects_open_file(tmp_path):
    f = tmp_path / "rec.mp4"
    f.write_bytes(b"x" * 100)
    p = hold_open(f, 2)
    assert P.file_in_use(f)
    p.wait(10)
    assert not P.file_in_use(f) and f.exists() and not list(tmp_path.glob("*.inuse-check"))


def test_move_waits_until_released_across_drives(tmp_path, monkeypatch):
    src = tmp_path / "obs" / "rec.mp4"
    src.parent.mkdir()
    src.write_bytes(b"x" * 1000)
    dest = tmp_path / "lib" / "original_video.mp4"
    p = hold_open(src, 3)
    real_move = P.shutil.move

    def cross_drive_move(a, b):  # 다른 드라이브처럼: rename 불가 → 복사 후 원본 삭제
        P.shutil.copy2(a, b)
        P.os.unlink(a)
        return b

    monkeypatch.setattr(P.shutil, "move", cross_drive_move)
    t = time.monotonic()
    final = P.move_into_place(src, dest, wait_seconds=30, sleep=lambda s: time.sleep(0.2))
    p.wait(10)
    assert time.monotonic() - t >= 2.5  # 놓을 때까지 기다림
    assert final == dest and dest.read_bytes().endswith(b"END")  # 마무리된 완전한 파일
    assert not src.exists() and not list(dest.parent.glob("*.part"))
    monkeypatch.setattr(P.shutil, "move", real_move)


def test_move_gives_up_and_leaves_no_partial(tmp_path):
    src = tmp_path / "rec.mp4"
    src.write_bytes(b"x" * 10)
    dest = tmp_path / "lib" / "v.mp4"
    p = hold_open(src, 5)
    with pytest.raises(PermissionError):
        P.move_into_place(src, dest, wait_seconds=0.5, sleep=lambda s: time.sleep(0.1))
    p.kill(); p.wait(10)
    assert src.exists() and not list(dest.parent.glob("*"))
