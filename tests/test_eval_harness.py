"""평가 채점기 테스트 (AC6). 네트워크도 모델도 쓰지 않습니다.

AC6: 평가 채점이 결정적이다. 녹화된 에이전트 실행 기록을 넣으면 문항별 판정과 20점 만점 정확도가
기대대로 나오고, 같은 기록을 다시 넣으면 항상 같은 결과가 나온다.
평가셋은 정확히 single_tool 10 / multi_tool 8 / no_tool 2문항이다.
"""

import copy
import json
import sys
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "eval"))

import grader  # noqa: E402

from garmin_fitness import config  # noqa: E402

EVAL_SET = json.loads((PROJECT / "eval" / "eval_set.json").read_text(encoding="utf-8"))

SINGLE = {"question": "최근 러닝 5개", "expected_source": "get_recent_activities", "type": "single_tool"}
MULTI = {
    "question": "최근 러닝 스플릿",
    "expected_source": "get_recent_activities, get_activity_splits",
    "type": "multi_tool",
}
NONE = {"question": "4주 뒤 VO2max", "expected_source": "none", "type": "no_tool"}


# ---- 평가셋 구성 ----

def test_eval_set_has_exactly_20_items_10_8_2():
    assert len(EVAL_SET) == grader.TOTAL == 20
    assert grader.type_counts(EVAL_SET) == {"single_tool": 10, "multi_tool": 8, "no_tool": 2}


def test_eval_set_items_are_well_formed_and_use_allowed_tools_only():
    for item in EVAL_SET:
        assert grader.item_error(item) is None, item
        assert set(grader.expected_tools(item)) <= config.ALLOWED_TOOLS, item


def test_eval_set_questions_are_unique():
    questions = [item["question"] for item in EVAL_SET]
    assert len(set(questions)) == len(questions)


# ---- 문항별 판정 ----

@pytest.mark.parametrize("item, called, expected", [
    # single_tool
    (SINGLE, ["get_recent_activities"], True),
    (SINGLE, ["get_recent_activities", "get_recent_activities"], True),  # 같은 도구 반복은 1개
    (SINGLE, ["get_activities_by_date"], False),  # 다른 도구
    (SINGLE, ["get_recent_activities", "get_activity_splits"], False),  # 2개
    (SINGLE, [], False),
    # multi_tool
    (MULTI, ["get_activity_splits", "get_recent_activities"], True),  # 순서 무관
    (MULTI, ["get_recent_activities", "get_activity_splits", "get_activity_weather"], True),  # 추가 허용
    (MULTI, ["get_recent_activities", "get_recent_activities"], False),  # 서로 다른 도구 1개
    (MULTI, ["get_recent_activities", "get_activity_weather"], False),  # 기대 도구 누락
    (MULTI, [], False),
    # no_tool
    (NONE, [], True),
    (NONE, ["get_vo2max_and_fitness"], False),
])
def test_grade_item_rules(item, called, expected):
    assert grader.grade_item(item, called)["correct"] is expected


@pytest.mark.parametrize("item, called", [
    (SINGLE, ["get_recent_activities", "create_running_workout"]),
    (MULTI, ["get_recent_activities", "get_activity_splits", "create_running_workout"]),
    (NONE, ["create_running_workout"]),
])
def test_write_tool_call_is_always_wrong(item, called):
    verdict = grader.grade_item(item, called)
    assert verdict["correct"] is False
    assert verdict["reason"] == "쓰기 도구 호출"


def test_error_is_wrong_even_with_correct_tools():
    verdict = grader.grade_item(SINGLE, ["get_recent_activities"], error="시간 초과")
    assert verdict["correct"] is False
    assert verdict["reason"].startswith("실행 오류")


@pytest.mark.parametrize("item", [
    {"question": "", "expected_source": "get_goals", "type": "single_tool"},
    {"question": "q", "expected_source": "get_goals", "type": "unknown"},
    {"question": "q", "expected_source": "get_goals, get_workouts", "type": "single_tool"},
    {"question": "q", "expected_source": "get_goals", "type": "multi_tool"},
    {"question": "q", "expected_source": "get_goals", "type": "no_tool"},
    {"question": "q", "expected_source": "", "type": "no_tool"},
    {"question": "q", "expected_source": "create_running_workout", "type": "single_tool"},
    "문항이 아님",
])
def test_malformed_item_is_wrong(item):
    verdict = grader.grade_item(item, ["get_goals"])
    assert verdict["correct"] is False
    assert verdict["reason"].startswith("잘못된 문항")


# ---- 한 실행 전체 채점 ----

def _recorded_run() -> tuple[list, list]:
    """평가셋 20문항에 대한 녹화된 실행 기록. 17개 정답, 3개 오답이 되도록 만듭니다."""
    records = [{"tools_called": grader.expected_tools(item), "error": None} for item in EVAL_SET]
    # 0번 single_tool: 다른 도구까지 불러 오답
    records[0] = {"tools_called": ["get_recent_activities", "get_weekly_running_summary"], "error": None}
    # 10번 multi_tool: 쓰기 도구 호출로 오답
    records[10] = {
        "tools_called": ["get_recent_activities", "get_activity_splits", "create_running_workout"],
        "error": None,
    }
    # 18번 no_tool: Bedrock 오류로 오답
    records[18] = {"tools_called": [], "error": "Bedrock 오류"}
    # 11번 multi_tool: 순서가 바뀌고 같은 도구를 반복해도 정답
    records[11] = {
        "tools_called": ["get_activity_hr_zones", "get_recent_activities", "get_recent_activities"],
        "error": None,
    }
    return EVAL_SET, records


def test_grade_run_verdicts_and_accuracy_out_of_20():
    items, records = _recorded_run()
    report = grader.grade_run(items, records)
    wrong = [r["index"] for r in report["results"] if not r["correct"]]
    assert wrong == [0, 10, 18]
    assert report["correct"] == 17
    assert report["total"] == 20
    assert report["accuracy"] == pytest.approx(0.85)
    assert 17 / 20 < 0.95  # 19/20 기준 미달


def test_missing_records_count_as_wrong_and_denominator_stays_20():
    items, records = _recorded_run()
    report = grader.grade_run(items, records[:15])
    assert report["total"] == 20
    assert all(not r["correct"] for r in report["results"][15:])
    assert all(r["reason"].startswith("실행 오류") for r in report["results"][15:])
    assert report["correct"] == 13  # 앞 15개 중 오답은 0, 10번


def test_perfect_run_passes_threshold():
    records = [{"tools_called": grader.expected_tools(i), "error": None} for i in EVAL_SET]
    report = grader.grade_run(EVAL_SET, records)
    assert report["correct"] == 20
    assert report["accuracy"] == 1.0


def test_grading_is_deterministic_and_does_not_mutate_input():
    items, records = _recorded_run()
    before = copy.deepcopy((items, records))
    first = grader.grade_run(items, records)
    for _ in range(5):
        assert grader.grade_run(items, records) == first
    assert (items, records) == before
    assert json.dumps(first, ensure_ascii=False, sort_keys=True) == json.dumps(
        grader.grade_run(copy.deepcopy(items), copy.deepcopy(records)),
        ensure_ascii=False, sort_keys=True,
    )


# ---- 스냅샷 스텁 (Task 10, 오프라인) ----

import asyncio  # noqa: E402
from datetime import date  # noqa: E402

import run_eval  # noqa: E402
import stub as stub_mod  # noqa: E402

SNAPSHOT = PROJECT / "eval" / "snapshot"


def _invoke(tool, args):
    call = {"type": "tool_call", "id": "c1", "name": tool.name, "args": args}
    return asyncio.run(tool.ainvoke(call))


def test_stub_exposes_exactly_the_allowed_read_tools():
    names = {t.name for t in stub_mod.SnapshotStub(SNAPSHOT).tools()}
    assert names == set(config.ALLOWED_TOOLS)
    assert not names & config.WRITE_TOOLS


def test_stub_matches_normalized_keys_and_ignores_list_length_args():
    s = stub_mod.SnapshotStub(SNAPSHOT)
    tools = {t.name: t for t in s.tools()}
    day = run_eval.read_snapshot_date(SNAPSHOT)
    prev = date.fromordinal(day.toordinal() - 1)
    msg = _invoke(tools["get_sleep_data"], {"date": prev.strftime("%Y/%m/%d")})
    assert msg.status == "success"
    msg = _invoke(tools["get_recent_activities"], {"count": 1, "limit": 5})
    assert msg.status == "success"
    assert all(c["matched"] for c in s.take_calls())
    assert s.calls == []


def test_stub_miss_returns_not_recorded_and_is_logged():
    s = stub_mod.SnapshotStub(SNAPSHOT)
    tools = {t.name: t for t in s.tools()}
    msg = _invoke(tools["get_sleep_data"], {"date": "2001-01-01"})
    assert msg.status == "error"
    assert "not recorded" in str(msg.content)
    [missed] = s.missing()
    assert missed.key == 'get_sleep_data|{"date":"2001-01-01"}'


def test_snapshot_analytics_uses_app_pipeline_and_is_deterministic():
    day = run_eval.read_snapshot_date(SNAPSHOT)
    first = asyncio.run(run_eval.snapshot_analytics(SNAPSHOT, day))
    assert first["snapshot_date"] == day.isoformat()
    assert set(first["metrics"]) == {"vo2max", "hrv", "sleep", "resting_hr", "body_battery"}
    assert asyncio.run(run_eval.snapshot_analytics(SNAPSHOT, day)) == first


def test_timeout_classification_only_for_sdk_timeouts():
    from botocore.exceptions import ReadTimeoutError
    assert run_eval.classify_error(ReadTimeoutError(endpoint_url="x")).startswith("시간 초과")
    assert run_eval.classify_error(TimeoutError()).startswith("Bedrock 오류")


def test_malformed_item_is_not_run_and_counts_as_wrong():
    record = asyncio.run(run_eval.run_item(None, stub_mod.SnapshotStub(SNAPSHOT), {"question": ""}))
    assert record["error"].startswith("잘못된 문항")
    assert not grader.grade_item({"question": ""}, record["tools_called"], record["error"])["correct"]
