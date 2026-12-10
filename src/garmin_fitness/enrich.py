"""도구 응답 보강: 모델이 잘못 읽기 쉬운 값을 코드가 풀어서 덧붙입니다 (SPEC.md 4장 '도구 응답 보강').

수치 해석은 LLM이 아니라 코드가 한다는 원칙을 도구 응답에도 적용합니다. 원래 필드는 그대로 두고 필드만 더합니다.

- `get_personal_records`: 기록마다 `record_type`(거리 이름), `sport`, `value_display`(시간 또는 거리 문자열)를 붙입니다.
  RAGAS 2회차에서 모델이 typeId를 잘못 읽어 풀 마라톤 기록을 '30km'로, 최장 거리(m)를 시간으로 말했습니다.
- `get_activity_splits`: 랩마다 `lap_distance_m`, `lap_pace_per_km`를 붙이고, 응답에 `lap_note`와
  랩을 보간해 구한 `km_splits_estimated`를 더합니다. 모델이 400m 랩을 km 스플릿이라고 불렀습니다.

FastMCP는 목록 항목마다 텍스트 블록을 따로 만들므로(SPEC.md 4장), 블록 하나하나를 JSON으로 읽어 보강합니다.
"""

import json
from collections import Counter
from typing import Any

# Garmin 개인 기록 typeId → (이름, 종목, 값 단위)
# 1~4는 garminconnect 커뮤니티에 알려진 값이고, 5~8은 녹화 데이터로 맞는지 확인했습니다(2026-12-10).
# 예: 2026 JTBC 마라톤 한 활동에서 5=7123초, 6=14851초, 7=42326m. 42.33km를 5:50/km로 달리면 약 4:07이므로 6=풀 마라톤입니다.
PR_TYPES: dict[int, tuple[str, str, str]] = {
    1: ("1km", "running", "seconds"),
    2: ("1마일", "running", "seconds"),
    3: ("5km", "running", "seconds"),
    4: ("10km", "running", "seconds"),
    5: ("하프 마라톤", "running", "seconds"),
    6: ("풀 마라톤", "running", "seconds"),
    7: ("최장 거리 러닝", "running", "meters"),
    8: ("최장 거리 라이딩", "cycling", "meters"),
}

LAP_NOTE = (
    "lapDTOs는 랩 단위 기록이며 km 스플릿이 아닙니다. 랩 거리는 lap_distance_m을 봅니다. "
    "km 단위 페이스는 랩을 보간해 계산한 km_splits_estimated(추정)를 봅니다."
)


def format_duration(seconds: float) -> str:
    """초 → 1시간 미만이면 M:SS.s, 이상이면 H:MM:SS.s (VDOT 기록 표기와 같음)."""
    tenths = round(seconds * 10)
    h, rem = divmod(tenths, 36000)
    m, rem = divmod(rem, 600)
    s = rem / 10
    return f"{h}:{m:02d}:{s:04.1f}" if h else f"{m}:{s:04.1f}"


def format_pace(sec_per_km: float) -> str:
    """초/km → M:SS/km (초는 반올림)."""
    total = round(sec_per_km)
    return f"{total // 60}:{total % 60:02d}/km"


def enrich_personal_record(record: dict) -> dict:
    type_id = record.get("typeId")
    value = record.get("value")
    if type_id not in PR_TYPES or not isinstance(value, (int, float)):
        return {**record, "record_type": f"알 수 없음 (typeId {type_id})"}
    name, sport, unit = PR_TYPES[type_id]
    display = format_duration(value) if unit == "seconds" else f"{value / 1000:.2f} km"
    return {**record, "record_type": name, "sport": sport, "value_unit": unit, "value_display": display}


def km_splits(laps: list[dict]) -> list[dict]:
    """랩 누적 거리·시간을 선형 보간해 1km마다 걸린 시간을 구합니다. 마지막 자투리 구간도 넣습니다."""
    points = [(0.0, 0.0)]
    for lap in laps:
        d, t = lap.get("distance"), lap.get("duration")
        if not isinstance(d, (int, float)) or not isinstance(t, (int, float)) or d <= 0:
            continue
        points.append((points[-1][0] + d, points[-1][1] + t))
    total = points[-1][0]
    if total <= 0:
        return []

    def time_at(dist: float) -> float:
        for (d0, t0), (d1, t1) in zip(points, points[1:]):
            if d0 <= dist <= d1:
                return t0 + (t1 - t0) * (dist - d0) / (d1 - d0)
        return points[-1][1]

    splits, prev_d, prev_t, k = [], 0.0, 0.0, 1
    while k * 1000 <= total:
        t = time_at(k * 1000)
        splits.append({"km": k, "distance_m": 1000, "pace_per_km": format_pace(t - prev_t)})
        prev_d, prev_t, k = k * 1000.0, t, k + 1
    rest = total - prev_d
    if rest >= 1:
        splits.append({
            "km": k,
            "distance_m": round(rest),
            "pace_per_km": format_pace((points[-1][1] - prev_t) / rest * 1000),
        })
    return splits


def enrich_splits(data: dict) -> dict:
    laps = data.get("lapDTOs")
    if not isinstance(laps, list):
        return data
    new_laps = []
    for lap in laps:
        d, t = lap.get("distance"), lap.get("duration")
        if isinstance(d, (int, float)) and isinstance(t, (int, float)) and d > 0:
            lap = {**lap, "lap_distance_m": round(d), "lap_pace_per_km": format_pace(t / d * 1000)}
        new_laps.append(lap)
    distances = Counter(l["lap_distance_m"] for l in new_laps if "lap_distance_m" in l)
    note = LAP_NOTE
    if distances:
        common, _ = distances.most_common(1)[0]
        note = f"이 활동은 주로 {common}m 랩 {len(new_laps)}개로 기록되어 있습니다. " + LAP_NOTE
    # 요약 필드를 앞에 둡니다. 원 응답은 eventDTOs·lapDTOs가 길어서(약 3만 자) 뒤에 두면 잘린 근거에서 빠집니다.
    return {"lap_note": note, "km_splits_estimated": km_splits(laps), **data, "lapDTOs": new_laps}


def enrich_data(tool: str, data: Any) -> Any:
    if tool == "get_personal_records":
        if isinstance(data, list):
            return [enrich_personal_record(r) if isinstance(r, dict) else r for r in data]
        if isinstance(data, dict) and "typeId" in data:
            return enrich_personal_record(data)
    if tool == "get_activity_splits" and isinstance(data, dict):
        return enrich_splits(data)
    return data


def _enrich_text(tool: str, text: str) -> str:
    try:
        data = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text
    enriched = enrich_data(tool, data)
    return text if enriched is data else json.dumps(enriched, ensure_ascii=False)


def enrich_content(tool: str, content: Any) -> Any:
    """ToolMessage.content(문자열 또는 텍스트 블록 리스트)를 보강합니다. 대상 도구가 아니면 그대로 돌려줍니다."""
    if tool not in ("get_personal_records", "get_activity_splits"):
        return content
    if isinstance(content, str):
        return _enrich_text(tool, content)
    if isinstance(content, list):
        out = []
        for block in content:
            if isinstance(block, str):
                out.append(_enrich_text(tool, block))
            elif isinstance(block, dict) and block.get("type") == "text":
                out.append({**block, "text": _enrich_text(tool, block.get("text", ""))})
            else:
                out.append(block)
        return out
    return content
