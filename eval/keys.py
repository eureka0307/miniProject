"""스냅샷 응답의 매칭 키 (SERVICE.md 4장 '스냅샷 스텁 매칭').

녹화(`capture_snapshot.py`)와 평가 스텁(`stub.py`, Task 10)이 같은 함수로 키를 만듭니다.

- 키 = 도구 이름 + 정규화한 인자
- 날짜 인자(이름에 "date"가 들어간 인자)는 YYYY-MM-DD로 맞춥니다.
- 목록 길이만 바꾸는 인자(`IGNORED_ARGS`)는 무시합니다.
- 값이 빈 문자열이나 None인 인자는 넘기지 않은 것과 같게 봅니다(vendor 기본값을 씀).
- 나머지 인자(ID, year, month, weeks, status 등)는 정확히 일치해야 합니다.
"""

import json
import re
from datetime import date, datetime
from typing import Any

# vendor 인자 중 `count`(get_recent_activities, get_workouts)는 목록 길이만 정하므로
# limit과 같이 무시합니다(Task 9, vendor 스키마 확인).
IGNORED_ARGS = frozenset({"limit", "start", "offset", "page", "page_size", "count"})

_DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y%m%d")


def normalize_date(value: Any) -> Any:
    """흔한 날짜 표기를 YYYY-MM-DD로 바꿉니다. 날짜로 읽을 수 없으면 그대로 둡니다."""
    if isinstance(value, (date, datetime)):
        return value.strftime("%Y-%m-%d")
    if not isinstance(value, str):
        return value
    text = value.strip()
    m = re.match(r"^(\d{4}-\d{2}-\d{2})[T ]", text)  # ISO 날짜시간
    if m:
        text = m.group(1)
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return value


def normalize_args(args: dict | None) -> dict:
    out = {}
    for name, value in (args or {}).items():
        if name in IGNORED_ARGS or value is None or value == "":
            continue
        out[name] = normalize_date(value) if "date" in name.lower() else value
    return out


def snapshot_key(tool: str, args: dict | None) -> str:
    """예: get_sleep_data|{"date":"2026-12-09"}"""
    body = json.dumps(normalize_args(args), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return f"{tool}|{body}"
