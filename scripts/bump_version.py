"""발행 전에 버전을 0.01 올린다: 1.0 → 1.01 → … → 1.09 → 1.10 → … → 1.99 → 2.00

    python scripts/bump_version.py

src/lecture_manager/__init__.py 의 __version__ 만 바꾼다. 커밋·푸쉬한 뒤 발행 스크립트를 실행한다.
"""

from __future__ import annotations

import re
from decimal import Decimal
from pathlib import Path

VERSION_FILE = Path(__file__).resolve().parent.parent / "src" / "lecture_manager" / "__init__.py"
_LINE = re.compile(r'^__version__ = "(\d+\.\d{1,2})"', re.M)


def next_version(version: str) -> str:
    return f"{Decimal(version) + Decimal('0.01'):.2f}"


def bump(path: Path = VERSION_FILE) -> tuple[str, str]:
    text = path.read_text(encoding="utf-8")
    match = _LINE.search(text)
    if not match:
        raise SystemExit(f'{path} 에서 __version__ = "1.0" 형식의 버전을 찾지 못했습니다.')
    old, new = match[1], next_version(match[1])
    path.write_bytes((text[:match.start(1)] + new + text[match.end(1):]).encode("utf-8"))  # 줄바꿈은 LF 유지
    return old, new


if __name__ == "__main__":
    print("버전 {} → {}".format(*bump()))
