"""Windows / macOS 차이를 한곳에 모은 모듈.

- 기본 데이터 경로
- 외부 실행 파일(ffprobe 등) 찾기: macOS 에서 Finder/IDE 로 실행하면 Homebrew 경로가 PATH 에 없는 경우가 많다
- 녹화 중 절전 방지: Windows SetThreadExecutionState / macOS caffeinate
- 자격 증명 저장소 이름 (Windows 자격 증명 관리자 / macOS 키체인)
"""

from __future__ import annotations

import contextlib
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Iterator

log = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

_EXTRA_BIN_DIRS = {
    "darwin": ["/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin"],
    "win32": [r"C:\ffmpeg\bin", r"C:\Program Files\ffmpeg\bin"],
}


def default_root(home: Path | None = None) -> Path:
    """앱 데이터(설정·DB·로그)와 기본 영상 저장 폴더가 들어가는 위치.

    Windows: D: 드라이브가 있으면 D:\\AI_Lecture_Manager (요구사항서 5장), 없으면 홈 폴더.
    macOS: ~/Desktop/AI_Lecture_Manager (Finder 에서 바로 찾을 수 있게).
           이전 버전의 기본 위치(~/AI_Lecture_Manager)에 데이터가 있으면 그곳을 계속 쓴다.
    Linux: ~/AI_Lecture_Manager.
    """
    home = Path(home) if home else Path.home()
    if IS_WINDOWS and Path("D:/").exists():
        return Path(r"D:\AI_Lecture_Manager")
    legacy = home / "AI_Lecture_Manager"
    if IS_MAC:
        if (legacy / "settings").is_dir():
            return legacy
        return home / "Desktop" / "AI_Lecture_Manager"
    return legacy


# '창만 녹화'(F14)를 OBS 창 캡처로 확인한 OS.
WINDOW_RECORDING_SUPPORTED = IS_WINDOWS or IS_MAC
# 창 녹화에서 강의 창의 소리만 녹음할 수 있는 OS. macOS 는 소리를 '실행을 시작한 앱' 단위로 나누는데, 이 앱이 연 브라우저의
# 소리는 OBS 의 창·앱 캡처에 전혀 들어오지 않는다(무음으로 확인). 그래서 macOS 에서는 전체 소리를 녹음하고 그렇게 안내한다.
WINDOW_SOUND_ISOLATED = IS_WINDOWS


def find_executable(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    exe = f"{name}.exe" if IS_WINDOWS else name
    for d in _EXTRA_BIN_DIRS.get(sys.platform, []):
        candidate = Path(d) / exe
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return None


def no_window_flags() -> int:
    """Windows 에서 콘솔 창이 깜박이지 않도록 하는 subprocess 플래그 (다른 OS 는 0)."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WINDOWS else 0


@contextlib.contextmanager
def clean_dll_search_for_children() -> Iterator[None]:
    """PyInstaller exe 에서 다른 프로그램(OBS, Chrome)을 실행할 때 사용.

    exe 는 자기 _internal 폴더를 DLL 검색 경로(SetDllDirectory)로 지정하는데, 자식 프로세스가 이를 물려받으면
    OBS 가 우리 폴더의 VCRUNTIME 등을 불러와 충돌하거나 exe 폴더가 잠긴다. 실행하는 순간만 기본값으로 되돌린다.
    """
    if not (IS_WINDOWS and getattr(sys, "frozen", False)):
        yield
        return
    import ctypes

    k32 = ctypes.windll.kernel32
    buf = ctypes.create_unicode_buffer(32768)
    previous = buf.value if k32.GetDllDirectoryW(len(buf), buf) else None
    k32.SetDllDirectoryW(None)
    try:
        yield
    finally:
        k32.SetDllDirectoryW(previous)


def main_display_uuid() -> str | None:
    """macOS 주 모니터의 UUID (OBS '화면 캡처' 소스의 display_uuid 와 같은 형식). 다른 OS 나 실패 시 None.

    OBS 의 macOS 화면 캡처도 CGDisplayCreateUUIDFromDisplayID → CFUUIDCreateString 으로 같은 값을 만든다.
    """
    uuids = _display_uuids(main_only=True)
    return uuids[0] if uuids else None


def active_display_uuids() -> list[str] | None:
    """macOS 에서 지금 켜져 있는 모니터들의 UUID. 다른 OS 나 실패 시 None.

    모니터 없는 Mac 은 원격 화면 공유를 연결하거나 끊을 때 가상 모니터를 새로 만들 수 있다.
    """
    return _display_uuids(main_only=False)


def _display_uuids(main_only: bool) -> list[str] | None:
    if not IS_MAC:
        return None
    try:
        import ctypes

        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        create_uuid = None
        for lib in (cg, "/System/Library/Frameworks/ColorSync.framework/ColorSync"):
            lib = ctypes.CDLL(lib) if isinstance(lib, str) else lib
            create_uuid = getattr(lib, "CGDisplayCreateUUIDFromDisplayID", None)
            if create_uuid is not None:
                break
        if create_uuid is None:
            return None
        cg.CGMainDisplayID.restype = ctypes.c_uint32
        cg.CGGetActiveDisplayList.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.c_void_p]
        cg.CGGetActiveDisplayList.restype = ctypes.c_int32
        create_uuid.argtypes, create_uuid.restype = [ctypes.c_uint32], ctypes.c_void_p
        cf.CFUUIDCreateString.argtypes, cf.CFUUIDCreateString.restype = [ctypes.c_void_p, ctypes.c_void_p], ctypes.c_void_p
        cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
        cf.CFStringGetCString.restype = ctypes.c_bool
        cf.CFRelease.argtypes = [ctypes.c_void_p]

        if main_only:
            ids = [cg.CGMainDisplayID()]
        else:
            buf_ids, count = (ctypes.c_uint32 * 32)(), ctypes.c_uint32(0)
            if cg.CGGetActiveDisplayList(32, buf_ids, ctypes.byref(count)) != 0:
                return None
            ids = list(buf_ids[:count.value])

        out = []
        for display_id in ids:
            uuid = create_uuid(display_id)
            if not uuid:
                continue
            text = cf.CFUUIDCreateString(None, uuid)
            try:
                buf = ctypes.create_string_buffer(64)
                ok = cf.CFStringGetCString(text, buf, len(buf), 0x08000100)  # kCFStringEncodingUTF8
                if ok and buf.value:
                    out.append(buf.value.decode())
            finally:
                if text:
                    cf.CFRelease(text)
                cf.CFRelease(uuid)
        return out
    except Exception as e:
        log.warning("모니터 UUID 를 읽지 못했습니다: %s", type(e).__name__)
        return None


def window_state(window_id: int) -> str | None:
    """macOS: 창의 상태 "open"(가려졌거나 다른 Space 에 있어도 open) / "hidden"(⌘H 로 숨긴 앱) / "closed". 모르면 None.

    macOS 의 OBS 창 캡처는 앱을 숨기거나 창을 최소화하면 마지막 화면에 멈춘 채 아무 표시도 하지 않아 직접 확인해야 한다.
    (최소화는 다른 Space 에 있는 창과 구분되지 않으므로 여기서는 알 수 없다 → 브라우저에 물어본다)
    """
    if not IS_MAC:
        return None
    try:
        import ctypes

        ptr = ctypes.c_void_p
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        objc = ctypes.CDLL("/usr/lib/libobjc.dylib")
        ctypes.CDLL("/System/Library/Frameworks/AppKit.framework/AppKit")
        cg.CGWindowListCopyWindowInfo.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
        cg.CGWindowListCopyWindowInfo.restype = ptr
        cf.CFArrayGetCount.argtypes, cf.CFArrayGetCount.restype = [ptr], ctypes.c_long
        cf.CFArrayGetValueAtIndex.argtypes, cf.CFArrayGetValueAtIndex.restype = [ptr, ctypes.c_long], ptr
        cf.CFDictionaryGetValue.argtypes, cf.CFDictionaryGetValue.restype = [ptr, ptr], ptr
        cf.CFNumberGetValue.argtypes, cf.CFNumberGetValue.restype = [ptr, ctypes.c_long, ptr], ctypes.c_bool
        cf.CFRelease.argtypes = [ptr]
        objc.objc_getClass.argtypes, objc.objc_getClass.restype = [ctypes.c_char_p], ptr
        objc.sel_registerName.argtypes, objc.sel_registerName.restype = [ctypes.c_char_p], ptr
        objc.objc_autoreleasePoolPush.restype = ptr
        objc.objc_autoreleasePoolPop.argtypes = [ptr]
        send_pid = ctypes.CFUNCTYPE(ptr, ptr, ptr, ctypes.c_int)(("objc_msgSend", objc))
        send_bool = ctypes.CFUNCTYPE(ctypes.c_bool, ptr, ptr)(("objc_msgSend", objc))

        info = cg.CGWindowListCopyWindowInfo(1 << 3, int(window_id))  # kCGWindowListOptionIncludingWindow
        if not info:
            return None
        try:
            if not cf.CFArrayGetCount(info):
                return "closed"
            number = cf.CFDictionaryGetValue(cf.CFArrayGetValueAtIndex(info, 0), ptr.in_dll(cg, "kCGWindowOwnerPID"))
            pid = ctypes.c_int32(0)
            if not number or not cf.CFNumberGetValue(number, 3, ctypes.byref(pid)):  # kCFNumberSInt32Type
                return None
        finally:
            cf.CFRelease(info)
        pool = objc.objc_autoreleasePoolPush()
        try:
            app = send_pid(objc.objc_getClass(b"NSRunningApplication"),
                           objc.sel_registerName(b"runningApplicationWithProcessIdentifier:"), pid.value)
            if not app:
                return None
            return "hidden" if send_bool(app, objc.sel_registerName(b"isHidden")) else "open"
        finally:
            objc.objc_autoreleasePoolPop(pool)
    except Exception as e:
        log.warning("창 상태를 읽지 못했습니다: %s", type(e).__name__)
        return None


def credential_store_name() -> str:
    if IS_WINDOWS:
        return "Windows 자격 증명 관리자"
    if IS_MAC:
        return "macOS 키체인"
    return "시스템 키링"


@contextlib.contextmanager
def keep_awake(reason: str = "강의 녹화 중") -> Iterator[None]:
    """녹화 중 시스템 절전·화면 꺼짐을 막는다. 실패해도 녹화는 계속한다."""
    proc = None
    try:
        if IS_WINDOWS:
            import ctypes

            ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
        elif IS_MAC and shutil.which("caffeinate"):
            # -d 디스플레이, -i 유휴 절전, -s AC 전원 절전 방지. -w: 이 프로세스가 끝나면 자동 해제
            proc = subprocess.Popen(["caffeinate", "-dis", "-w", str(os.getpid())])
    except Exception as e:
        log.warning("절전 방지를 설정하지 못했습니다: %s", e)
    try:
        yield
    finally:
        try:
            if IS_WINDOWS:
                import ctypes

                ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
            elif proc is not None:
                proc.terminate()
        except Exception:
            pass
