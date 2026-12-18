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


def parse_duration(text: str) -> int | None:
    """'20' → 1200초(분), '20:30' → 1230초, '1:02:03' → 3723초."""
    text = (text or "").strip().lower()
    if not text:
        return None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(m|min|분)?", text)
    if m:
        return int(float(m.group(1)) * 60)
    parts = text.split(":")
    if all(p.isdigit() for p in parts) and 2 <= len(parts) <= 3:
        nums = [int(p) for p in parts]
        if len(nums) == 2:
            return nums[0] * 60 + nums[1]
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    raise ValueError(f"길이 형식을 알 수 없습니다: {text!r}")


def _valid_url(url: str) -> bool:
    p = urlparse(url)
    return p.scheme in ("http", "https") and bool(p.netloc)


def parse_url_list(text: str, existing_urls: set[str] | None = None) -> ParseResult:
    result = ParseResult()
    seen = {u.rstrip("/") for u in (existing_urls or set())}
    for no, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        cols = [c.strip() for c in re.split(r"[\t|]", line)]
        url = cols[0]
        if not _valid_url(url):
            result.errors.append(f"{no}행: 올바른 http(s) URL이 아닙니다 → {url[:80]}")
            continue
        key = url.rstrip("/")
        if key in seen:
            result.duplicates.append(url)
            continue
        seen.add(key)
        title = cols[1] if len(cols) > 1 else ""
        try:
            duration = parse_duration(cols[2]) if len(cols) > 2 else None
        except ValueError as e:
            result.errors.append(f"{no}행: {e}")
            duration = None
        result.items.append(LectureInput(url=url, title=title, expected_duration=duration, line_no=no))
    return result
