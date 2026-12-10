"""도구 응답 보강 (enrich.py, SPEC.md 4장 '도구 응답 보강'). 네트워크 없이 돕니다."""

import json

import pytest

from garmin_fitness.enrich import (
    enrich_content,
    enrich_data,
    format_duration,
    format_pace,
    km_splits,
)


# ── 표기 ─────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "seconds, expected",
    [
        (77.618, "1:17.6"),
        (1275.563, "21:15.6"),
        (7123.04, "1:58:43.0"),
        (14851.1728515625, "4:07:31.2"),  # RAGAS 1회차에서 모델이 4:14:51.2로 잘못 옮긴 값
        (3600.0, "1:00:00.0"),
        (59.96, "1:00.0"),
    ],
)
def test_format_duration(seconds, expected):
    assert format_duration(seconds) == expected


def test_format_pace_rounds_to_seconds():
    assert format_pace(312.75) == "5:13/km"
    assert format_pace(299.6) == "5:00/km"


# ── 개인 기록 ────────────────────────────────────────────────────────────────


def pr(type_id, value):
    return {"typeId": type_id, "value": value, "activityName": "x"}


def test_personal_records_get_names_and_display_values():
    out = enrich_data("get_personal_records", [pr(6, 14851.1728515625), pr(7, 42326.8203125), pr(8, 9112.17)])
    assert [r["record_type"] for r in out] == ["풀 마라톤", "최장 거리 러닝", "최장 거리 라이딩"]
    assert [r["value_display"] for r in out] == ["4:07:31.2", "42.33 km", "9.11 km"]
    assert [r["sport"] for r in out] == ["running", "running", "cycling"]
    assert out[0]["value"] == 14851.1728515625  # 원래 필드는 그대로


def test_unknown_personal_record_type_is_marked_not_guessed():
    (r,) = enrich_data("get_personal_records", [pr(13, 123456.0)])
    assert r["record_type"] == "알 수 없음 (typeId 13)"
    assert "value_display" not in r


def test_one_text_block_per_record_is_enriched():
    """FastMCP는 목록 항목마다 텍스트 블록을 하나씩 만듭니다."""
    content = [{"type": "text", "text": json.dumps(pr(5, 7123.04))}, {"type": "text", "text": json.dumps(pr(3, 1275.563))}]
    out = enrich_content("get_personal_records", content)
    assert [json.loads(b["text"])["record_type"] for b in out] == ["하프 마라톤", "5km"]


# ── 랩과 km 스플릿 ───────────────────────────────────────────────────────────


def test_km_splits_interpolate_laps():
    laps = [{"distance": 400.0, "duration": 120.0}] * 5  # 2000m, 400m당 120초 = 5:00/km
    assert km_splits(laps) == [
        {"km": 1, "distance_m": 1000, "pace_per_km": "5:00/km"},
        {"km": 2, "distance_m": 1000, "pace_per_km": "5:00/km"},
    ]


def test_km_splits_keep_the_last_partial_segment():
    laps = [{"distance": 1000.0, "duration": 300.0}, {"distance": 500.0, "duration": 200.0}]
    assert km_splits(laps) == [
        {"km": 1, "distance_m": 1000, "pace_per_km": "5:00/km"},
        {"km": 2, "distance_m": 500, "pace_per_km": "6:40/km"},
    ]


def test_splits_response_says_laps_are_not_km_splits():
    data = {"activityId": 1, "lapDTOs": [{"distance": 400.0, "duration": 120.0}] * 3 + [{"distance": 280.0, "duration": 85.5}]}
    out = enrich_data("get_activity_splits", data)
    assert [l["lap_distance_m"] for l in out["lapDTOs"]] == [400, 400, 400, 280]
    assert out["lapDTOs"][0]["lap_pace_per_km"] == "5:00/km"
    assert out["lap_note"].startswith("이 활동은 주로 400m 랩 4개로 기록되어 있습니다.")
    assert "km 스플릿이 아닙니다" in out["lap_note"]
    assert out["km_splits_estimated"][0]["km"] == 1


def test_other_tools_and_non_json_are_untouched():
    content = [{"type": "text", "text": json.dumps({"typeId": 6, "value": 1.0})}]
    assert enrich_content("get_activity_detail", content) is content
    assert enrich_content("get_personal_records", "not json") == "not json"
