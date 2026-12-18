"""여러 URL 을 한 번에 붙여넣거나 텍스트 파일로 불러올 때의 해석기.

한 줄에 하나:
    https://example.com/lecture/1
    https://example.com/lecture/2 | 2강 비트매칭 | 20:30
    https://example.com/lecture/3<TAB>3강<TAB>18
- 구분자: '|' 또는 탭.  두 번째 칸 = 제목, 세 번째 칸 = 예상 길이(분, mm:ss, h:mm:ss)
- 빈 줄과 '#' 으로 시작하는 줄은 무시
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urlparse

from lecture_manager.domain.models import LectureInput


@dataclass
class ParseResult:
    items: list[LectureInput] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    duplicates: list[str] = field(default_factory=list)
    invalid_lines: list[int] = field(default_factory=list)


def parse_duration(text: str) -> int | None:
    """'20' → 1200초(분), '20:30' → 1230초, '1:02:03' → 3723초."""
    text = (text or "").strip().lower()
    if not text:
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(m|min|분)?", text)
    if len(text) > 32:
        raise ValueError("예상 길이가 너무 깁니다.")
    if m:
        seconds = int(float(m.group(1)) * 60)
    elif re.fullmatch(r"\d+:[0-5]?\d(?::[0-5]?\d)?", text):
        parts = text.split(":")
        nums = [int(p) for p in parts]
        seconds = sum(n * 60**i for i, n in enumerate(reversed(nums)))
    else:
        raise ValueError(f"분 또는 분:초, 시:분:초로 입력하세요. 입력값 {text!r}")
    if not 1 <= seconds <= 2**31 - 1:
        raise ValueError("예상 길이는 1초 이상으로 입력하고 값이 너무 크지 않은지 확인하세요.")
    return seconds


def _valid_url(url: str) -> bool:
    try:
        p = urlparse(url)
        return (p.scheme in ("http", "https") and bool(p.hostname) and p.port != 0
                and p.username is None and not any(c.isspace() for c in url))
    except ValueError:
        return False


def parse_url_list(text: str, existing_urls: set[str] | None = None, *, strict_duration=False) -> ParseResult:
    result = ParseResult()
    seen = {u.rstrip("/") for u in (existing_urls or set())}
    for no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cols = [c.strip() for c in re.split(r"[\t|]", line)]
        url = cols[0]
        if not _valid_url(url) or len(cols) > 3:
            result.invalid_lines.append(no)
            result.errors.append(f"{no}행: 주소와 구분자를 확인하세요. https://주소 | 제목 | 예상 길이")
            continue
        key = url.rstrip("/")
        if key in seen:
            result.duplicates.append(url)
            continue
        title = cols[1] if len(cols) > 1 else ""
        try:
            duration = parse_duration(cols[2]) if len(cols) > 2 else None
        except ValueError as e:
            result.invalid_lines.append(no)
            result.errors.append(f"{no}행: {e}")
            if strict_duration:
                continue
            duration = None
        seen.add(key)
        result.items.append(LectureInput(url=url, title=title, expected_duration=duration, line_no=no))
    return result
