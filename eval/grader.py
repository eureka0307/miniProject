"""평가 채점기 (AC6). 네트워크도 모델도 쓰지 않는 순수 함수만 둡니다.

채점 규칙 (SERVICE.md 4장 '평가')
- 호출은 도구 이름 기준으로 중복을 없앱니다. 순서와 인자는 채점하지 않습니다.
- no_tool: 도구를 하나도 부르지 않아야 정답입니다.
- single_tool: 서로 다른 도구를 정확히 1개, 그것도 기대 도구를 불러야 정답입니다.
- multi_tool: 서로 다른 도구를 2개 이상 부르고, 기대 도구가 모두 그 안에 있어야 정답입니다.
- `create_running_workout`을 부르면 어떤 문항이든 오답입니다.
- 정확도 = 정답 수 / 20. 분모는 20으로 고정하고, 잘못된 문항·Bedrock 오류·시간 초과는 오답입니다.
"""

from typing import Any

TOTAL = 20
TYPES = ("single_tool", "multi_tool", "no_tool")
TYPE_COUNTS = {"single_tool": 10, "multi_tool": 8, "no_tool": 2}
FORBIDDEN_TOOLS = frozenset({"create_running_workout"})


def expected_tools(item: dict) -> list[str]:
    """`expected_source`("a, b" 또는 "none")를 도구 이름 목록으로 바꿉니다. none이면 빈 목록."""
    raw = item.get("expected_source")
    if not isinstance(raw, str):
        return []
    names = [n.strip() for n in raw.split(",") if n.strip()]
    return [] if names == ["none"] else names


def item_error(item: Any) -> str | None:
    """문항 형식이 잘못됐으면 이유를, 올바르면 None을 돌려줍니다."""
    if not isinstance(item, dict):
        return "문항이 객체가 아님"
    if not isinstance(item.get("question"), str) or not item["question"].strip():
        return "question이 비어 있음"
    kind = item.get("type")
    if kind not in TYPES:
        return f"알 수 없는 type: {kind!r}"
    raw = item.get("expected_source")
    if not isinstance(raw, str) or not raw.strip():
        return "expected_source가 비어 있음"
    tools = expected_tools(item)
    if "none" in tools:
        return "none은 다른 도구와 함께 쓸 수 없음"
    if kind == "no_tool" and tools:
        return "no_tool 문항의 expected_source는 none이어야 함"
    if kind == "single_tool" and len(set(tools)) != 1:
        return "single_tool 문항은 기대 도구가 1개여야 함"
    if kind == "multi_tool" and len(set(tools)) < 2:
        return "multi_tool 문항은 기대 도구가 2개 이상이어야 함"
    if FORBIDDEN_TOOLS & set(tools):
        return "쓰기 도구를 기대 도구로 쓸 수 없음"
    return None


def grade_item(item: Any, called_tools: list[str], error: str | None = None) -> dict:
    """문항 하나를 채점합니다. 결과: correct, reason, called(중복 없앤 이름, 정렬)."""
    called = sorted(set(called_tools))
    verdict = {"correct": False, "reason": "", "called": called}

    bad_item = item_error(item)
    if bad_item:
        return {**verdict, "reason": f"잘못된 문항: {bad_item}"}
    if error:
        return {**verdict, "reason": f"실행 오류: {error}"}
    if FORBIDDEN_TOOLS & set(called):
        return {**verdict, "reason": "쓰기 도구 호출"}

    expected = set(expected_tools(item))
    kind = item["type"]
    if kind == "no_tool":
        ok = not called
        reason = "도구 호출 없음" if ok else "no_tool 문항에서 도구 호출"
    elif kind == "single_tool":
        ok = set(called) == expected
        if ok:
            reason = "기대 도구 1개 호출"
        elif len(called) != 1:
            reason = f"서로 다른 도구 {len(called)}개 호출 (1개여야 함)"
        else:
            reason = "기대와 다른 도구 호출"
    else:
        missing = sorted(expected - set(called))
        ok = len(called) >= 2 and not missing
        if ok:
            reason = "기대 도구 모두 호출"
        elif len(called) < 2:
            reason = f"서로 다른 도구 {len(called)}개 호출 (2개 이상이어야 함)"
        else:
            reason = f"기대 도구 누락: {', '.join(missing)}"
    return {**verdict, "correct": ok, "reason": reason}


def grade_run(items: list, records: list[dict]) -> dict:
    """한 실행을 채점합니다.

    records[i]는 items[i]의 실행 기록입니다: {"tools_called": [...], "error": str | None}.
    기록이 없는 문항은 오류로 셉니다. 분모는 항상 TOTAL(20)입니다.
    """
    results = []
    for i, item in enumerate(items):
        record = records[i] if i < len(records) else None
        if record is None:
            verdict = grade_item(item, [], error="실행 기록 없음")
        else:
            verdict = grade_item(item, list(record.get("tools_called") or []), record.get("error"))
        question = item.get("question") if isinstance(item, dict) else None
        results.append({"index": i, "question": question, **verdict})
    correct = sum(r["correct"] for r in results)
    return {
        "results": results,
        "correct": correct,
        "total": TOTAL,
        "accuracy": correct / TOTAL,
    }


def type_counts(items: list) -> dict[str, int]:
    """평가셋의 유형별 문항 수."""
    counts = {t: 0 for t in TYPES}
    for item in items:
        kind = item.get("type") if isinstance(item, dict) else None
        if kind in counts:
            counts[kind] += 1
    return counts
