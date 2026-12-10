"""에이전트 테스트 (AC5). 가짜 모델만 쓰고 Bedrock·vendor를 부르지 않습니다.

AC5: 가짜 모델을 쓴 상태에서, 에이전트가 만든 해석 리포트와 채팅 답변의 수치가
시스템 프롬프트의 analytics_json에서 나온다.

감수한 약점 (DESIGN 10장 #8, 사용자 확정 2026-12-10)
- 가짜 모델의 답변은 테스트가 정합니다. 그래서 이 테스트는 "실제 모델이 수치를 옮겨 적는 능력"이
  아니라 구조를 확인합니다.
  1. analytics_json 원문(반올림 없음)이 시스템 프롬프트에 그대로 들어간다.
  2. 리포트와 채팅이 그 시스템 프롬프트를 쓰고, 답변이 그대로 돌아온다.
  3. 답변 속 수치가 analytics_json 값으로 거슬러 올라가는지 판정하는 검사기가 동작한다
     (지어낸 수치는 걸러낸다).
- 실제 모델의 수치 충실도는 라이브 평가의 Judge(참고용)가 봅니다.
"""

import asyncio
import json
import re
from datetime import date, timedelta

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from garmin_fitness import config
from garmin_fitness.agent import graph
from garmin_fitness.agent.prompts import REPORT_REQUEST, system_prompt
from garmin_fitness.analytics import analyze
from tests.fakes import scripted, vendor_tools

SNAP = date(2026, 12, 9)


def _obs(values_by_week: dict[int, list[float]]) -> list[tuple[date, float]]:
    out = []
    for k, values in values_by_week.items():
        for i, v in enumerate(values):
            out.append((SNAP - timedelta(days=7 * (11 - k) + i), v))
    return out


def make_analytics() -> dict:
    """나눗셈이 떨어지지 않는 값이 나오도록 만든 analytics_json."""
    obs = {
        "vo2max": _obs({0: [48.0, 49.0], 2: [49.0], 5: [50.0, 50.0, 51.0], 8: [51.0], 11: [52.0, 51.0]}),
        "hrv": _obs({k: [40.0 + k * 0.7, 41.0 + k / 3] for k in range(12)}),
        "sleep": _obs({10: [70.0], 11: [82.0, 75.0]}),
        "resting_hr": _obs({k: [52.0 - k / 7] for k in range(0, 12, 2)}),
        "body_battery": [],
    }
    race = (SNAP, {"5k": 1210.0, "10k": 2520.0, "half": 5600.0, "full": 11800.0})
    return analyze.build_analytics(obs, SNAP, race)


ANALYTICS = make_analytics()


# ---------- 수치 출처 검사기 ----------

TIME_RE = re.compile(r"\d+:\d{2}(?::\d{2})?\.\d")
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
# 수치가 아닌 이름표: '12주', '4주', '5K', '10K', 'VO2max', 'VDOT'
LABEL_RE = re.compile(r"\d+\s*주|\d+K|VO2max|VO2 Max", re.IGNORECASE)
NUMBER_RE = re.compile(r"[+-]?\d+(?:\.\d+)?")


def _walk(obj):
    if isinstance(obj, dict):
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)
    else:
        yield obj


def untraceable(answer: str, analytics: dict) -> list[str]:
    """답변 속 수치 중 analytics_json에서 나오지 않은 것을 돌려줍니다.

    - 시간 문자열(19:56.0, 1:31:31.2)과 날짜는 analytics_json의 문자열과 정확히 같아야 합니다.
    - 숫자는 적힌 소수 자릿수로 반올림한 analytics_json 값 중 하나와 같아야 합니다(부호 포함).
    """
    values = list(_walk(analytics))
    strings = {v for v in values if isinstance(v, str)}
    numbers = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]

    bad = [t for t in TIME_RE.findall(answer) + DATE_RE.findall(answer) if t not in strings]
    rest = LABEL_RE.sub(" ", DATE_RE.sub(" ", TIME_RE.sub(" ", answer)))
    for token in NUMBER_RE.findall(rest):
        digits = len(token.split(".")[1]) if "." in token else 0
        stated = float(token)
        if not any(abs(round(v, digits) - stated) < 1e-9 for v in numbers):
            bad.append(token)
    return bad


def _fmt(v: float, digits: int = 1, sign: bool = False) -> str:
    return f"{v:+.{digits}f}" if sign else f"{v:.{digits}f}"


def report_text(a: dict) -> str:
    """analytics_json 값만으로 쓴 리포트 (가짜 모델이 낼 답변)."""
    vo2 = a["metrics"]["vo2max"]
    hrv = a["metrics"]["hrv"]
    est = vo2["vdot_estimates"]
    return (
        f"러닝 능력: VO2max 현재 {_fmt(vo2['current'])}, 12주 변화 {_fmt(vo2['change_12w'], sign=True)}, "
        f"주당 {_fmt(vo2['slope_per_week'], 2, sign=True)}, 4주 예측 {_fmt(vo2['projection_4w'])}. "
        f"5K 추정 {est['current']['5k']}, 하프 추정 {est['current']['half']}, "
        f"4주 뒤 5K 추정 {est['projected']['5k']}.\n"
        f"회복: HRV {_fmt(hrv['current'])} ms (주당 {_fmt(hrv['slope_per_week'], 2, sign=True)}), "
        f"수면은 데이터 부족, Body Battery는 지원 안 됨.\n"
        f"Garmin 5K 예측 {a['garmin_race_predictions_reference']['5k']}는 비교용입니다."
    )


# ---------- 검사기 자체 확인 ----------


def test_checker_accepts_values_from_analytics():
    assert untraceable(report_text(ANALYTICS), ANALYTICS) == []


@pytest.mark.parametrize(
    "invented",
    ["VO2max 현재 63.2", "5K 추정 17:01.3", "주당 +9.99", "2025-01-01 기준"],
)
def test_checker_rejects_invented_numbers(invented):
    assert untraceable(invented, ANALYTICS) != []


# ---------- 시스템 프롬프트 ----------


def test_system_prompt_contains_unrounded_analytics_json():
    prompt = system_prompt(ANALYTICS)
    assert json.dumps(ANALYTICS, ensure_ascii=False, indent=2) in prompt
    slope = ANALYTICS["metrics"]["vo2max"]["slope_per_week"]
    assert slope != round(slope, 6), "픽스처 기울기는 반올림되지 않는 값이어야 합니다"
    assert repr(slope) in prompt


# ---------- 리포트 ----------


def _run(agent_coro):
    return asyncio.run(agent_coro)


def test_report_uses_system_prompt_and_report_request():
    model = scripted(report_text(ANALYTICS))
    agent = graph.build_agent(ANALYTICS, vendor_tools([]), model=model)

    turn = _run(graph.make_report(agent))

    assert turn.answer == report_text(ANALYTICS)
    assert turn.tools_called == []
    sent = model.seen[0]
    assert isinstance(sent[0], SystemMessage) and sent[0].content == system_prompt(ANALYTICS)
    assert isinstance(sent[1], HumanMessage) and sent[1].content == REPORT_REQUEST
    assert untraceable(turn.answer, ANALYTICS) == []


def test_report_request_asks_for_no_tools_and_labels():
    assert "도구는 부르지 않습니다" in REPORT_REQUEST
    for label in ("추정", "데이터 부족", "지원 안 됨", "비교용"):
        assert label in REPORT_REQUEST


# ---------- 채팅 ----------


def test_chat_answer_numbers_come_from_analytics():
    five_k = ANALYTICS["metrics"]["vo2max"]["vdot_estimates"]["current"]["5k"]
    answer = f"VO2max {ANALYTICS['metrics']['vo2max']['current']:.1f} 기준 5K 추정 기록은 {five_k}입니다."
    model = scripted(answer)
    agent = graph.build_agent(ANALYTICS, vendor_tools([]), model=model)

    turn = _run(graph.chat_turn(agent, "내 5K 추정 기록은?"))

    assert turn.answer == answer
    assert model.seen[0][0].content == system_prompt(ANALYTICS)
    assert untraceable(turn.answer, ANALYTICS) == []


def test_chat_turns_are_independent():
    """질문마다 독립 실행: 두 번째 질문에 첫 질문과 답이 들어가지 않습니다."""
    model = scripted("첫 답", "둘째 답")
    agent = graph.build_agent(ANALYTICS, vendor_tools([]), model=model)

    _run(graph.chat_turn(agent, "첫 질문"))
    _run(graph.chat_turn(agent, "둘째 질문"))

    second = [m.content for m in model.seen[1]]
    assert second == [system_prompt(ANALYTICS), "둘째 질문"]


def test_chat_tool_lookup_then_answer_from_analytics():
    """analytics_json에 없는 데이터는 도구로 조회하고, 허용 도구만 묶입니다."""
    executed: list[str] = []
    model = scripted(
        [("get_recent_activities", {"limit": 1})],
        f"최근 활동을 확인했습니다. VO2max 현재값은 {ANALYTICS['metrics']['vo2max']['current']:.1f}입니다.",
    )
    agent = graph.build_agent(ANALYTICS, vendor_tools(executed), model=model)

    turn = _run(graph.chat_turn(agent, "최근 활동과 VO2max 알려 줘"))

    assert executed == ["get_recent_activities"]
    assert turn.tools_called == ["get_recent_activities"]
    assert set(model.bound_tool_names[0]) == config.ALLOWED_TOOLS
    assert untraceable(turn.answer, ANALYTICS) == []
