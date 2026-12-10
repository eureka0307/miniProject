"""동기화 테스트 (AC1). 녹화 응답(tests/fixtures/mcp_responses)과 임시 SQLite만 씁니다.

AC1: 녹화된 MCP 응답으로 동기화하면, 지원되는 모든 지표가 캐시에 정확히 12주 범위로
채워진다. 다시 실행하거나 중단 후 다시 실행해도 중복되거나 빠진 날이 없다.
스키마 검사에 실패한 응답은 캐시를 전혀 바꾸지 않는다.

녹화 범위: 2026-09-10 ~ 2026-12-09 (91일). 기준일 2026-12-09의 창은 09-17 ~ 12-09,
한 주 전 기준일 2026-12-02의 창은 09-10 ~ 12-02입니다.
"""

import asyncio
import copy
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from garmin_fitness import cache, mcp_client, sync

FIXTURES = Path(__file__).parent / "fixtures" / "mcp_responses"
SNAP = date(2026, 12, 9)
PREV_SNAP = date(2026, 12, 2)
WINDOW_START = date(2026, 9, 17)


def load_fixtures() -> dict:
    return {
        f.stem: json.loads(f.read_text(encoding="utf-8")) for f in FIXTURES.glob("get_*.json")
    }


RECORDED = load_fixtures()


class Interrupted(BaseException):
    """사용자 중단(Ctrl+C)이나 프로세스 종료를 흉내 냅니다. 동기화 코드가 잡지 않습니다."""


class RecordedClient:
    """녹화 응답을 돌려주는 가짜 MCP 클라이언트.

    - overrides: {(도구, 날짜): 응답} — 특정 날 응답을 바꿔 넣습니다.
    - interrupt_at: n번째 호출(1부터)에서 Interrupted를 냅니다.
    - tool_error: {(도구, 날짜)} — 그 호출에서 도구 오류를 냅니다.
    """

    def __init__(self, overrides=None, interrupt_at=None, tool_error=()):
        self.responses = copy.deepcopy(RECORDED)
        self.overrides = overrides or {}
        self.interrupt_at = interrupt_at
        self.tool_error = set(tool_error)
        self.calls: list[tuple[str, str | None]] = []

    async def call_tool(self, name, args=None):
        day = (args or {}).get("date")
        self.calls.append((name, day))
        if self.interrupt_at is not None and len(self.calls) >= self.interrupt_at:
            raise Interrupted()
        if (name, day) in self.tool_error:
            raise mcp_client.ToolCallError("도구가 오류를 돌려줌")
        if (name, day) in self.overrides:
            return self.overrides[(name, day)]
        if name == sync.RACE_TOOL:
            return self.responses[name]
        return self.responses[name][day]  # 녹화 범위 밖이면 KeyError (요청 범위 오류)


@pytest.fixture
def conn(tmp_path):
    c = cache.connect(tmp_path / "cache.sqlite")
    yield c
    c.close()


def run(client, conn, snapshot):
    return asyncio.run(sync.sync_all(client, conn, snapshot))


def dump(conn) -> dict:
    """비교용 캐시 내용 (observations, sync_state의 날짜, race_predictions)."""
    return {
        "observations": conn.execute(
            "SELECT metric, obs_date, value, source_tool FROM observations ORDER BY 1, 2"
        ).fetchall(),
        "sync_state": conn.execute(
            "SELECT metric, last_synced_date FROM sync_state ORDER BY 1"
        ).fetchall(),
        "race_predictions": conn.execute("SELECT * FROM race_predictions ORDER BY 1").fetchall(),
    }


def errors(conn) -> list[tuple[str, str]]:
    return conn.execute("SELECT tool, reason FROM sync_errors").fetchall()


# ---- 녹화 응답에서 기대값을 직접 계산 (sync/schemas 코드와 별개로) ----

def expected_value(metric: str, day: str, d: dict):
    def same(x):
        return isinstance(x, dict) and x.get("calendarDate") == day

    if metric == "vo2max":
        m = d.get("max_metrics") or []
        g = m[0].get("generic") if m else None
        if not same(g):
            return None
        v = g.get("vo2MaxPreciseValue")
        return g.get("vo2MaxValue") if v is None else v
    if metric == "hrv":
        s = d.get("hrvSummary")
        return s.get("lastNightAvg") if same(s) else None
    if metric == "sleep":
        s = d.get("dailySleepDTO")
        return ((s.get("sleepScores") or {}).get("overall") or {}).get("value") if same(s) else None
    if metric == "resting_hr":
        s = d.get("heart_rates")
        return s.get("restingHeartRate") if same(s) else None
    if metric == "body_battery":
        s = d.get("stress")
        if not same(s):
            return None
        levels = [row[2] for row in s.get("bodyBatteryValuesArray") or [] if row[2] is not None]
        return max(levels) if levels else None
    raise ValueError(metric)


def expected_rows(snapshot: date) -> list[tuple]:
    start = snapshot - timedelta(days=83)
    rows = []
    for metric, tool in sync.METRIC_TOOLS.items():
        for i in range(84):
            day = (start + timedelta(days=i)).isoformat()
            v = expected_value(metric, day, RECORDED[tool][day])
            if v is not None:
                rows.append((metric, day, float(v), tool))
    return sorted(rows)


# ---- 픽스처 자체 확인 ----

def test_fixtures_cover_recorded_range():
    days = {(date(2026, 9, 10) + timedelta(days=i)).isoformat() for i in range(91)}
    for tool in sync.METRIC_TOOLS.values():
        assert set(RECORDED[tool]) == days, tool
    assert sync.RACE_TOOL in RECORDED


def test_fixtures_include_days_without_data():
    """기록이 없는 날의 실제 응답 모양이 녹화에 들어 있어야 빈 날 처리를 검사할 수 있습니다."""
    # 녹화 기간(2026-09-10 ~ 12-09)에 빈 날이 있던 지표만. resting_hr, body_battery는 빈 날이 없었음
    for metric in ("vo2max", "hrv", "sleep"):
        tool = sync.METRIC_TOOLS[metric]
        empty = [d for d, r in RECORDED[tool].items() if expected_value(metric, d, r) is None]
        assert empty, f"{metric}: 값이 없는 날이 녹화에 없음"


# ---- 12주 범위 ----

def test_first_sync_fills_exactly_12_weeks(conn):
    client = RecordedClient()
    result = run(client, conn, SNAP)

    assert result.ok, result
    assert all(m.start == WINDOW_START and m.end == SNAP and m.days_requested == 84 for m in result.metrics)
    assert dump(conn)["observations"] == expected_rows(SNAP)
    dates = [r[1] for r in dump(conn)["observations"]]
    assert min(dates) >= WINDOW_START.isoformat() and max(dates) <= SNAP.isoformat()
    for metric in sync.METRIC_TOOLS:
        assert cache.get_last_synced_date(conn, metric) == SNAP
    # 요청한 날짜는 지표마다 창 84일 전부, 한 번씩
    for tool in sync.METRIC_TOOLS.values():
        asked = [d for t, d in client.calls if t == tool]
        assert sorted(asked) == [(WINDOW_START + timedelta(days=i)).isoformat() for i in range(84)]


def test_all_supported_metrics_have_rows(conn):
    run(RecordedClient(), conn, SNAP)
    for metric in sync.METRIC_TOOLS:
        assert cache.get_observations(conn, metric), metric


def test_race_prediction_saved_once_per_snapshot(conn):
    run(RecordedClient(), conn, SNAP)
    run(RecordedClient(), conn, SNAP)
    captured, payload = cache.get_latest_race_prediction(conn)
    assert captured == SNAP
    assert set(payload) == {"calendarDate", "5k", "10k", "half", "full"}
    assert conn.execute("SELECT COUNT(*) FROM race_predictions").fetchone()[0] == 1


# ---- 재실행 ----

def test_rerun_same_day_changes_nothing(conn):
    run(RecordedClient(), conn, SNAP)
    before = dump(conn)
    client = RecordedClient()
    result = run(client, conn, SNAP)

    assert dump(conn) == before
    # 마지막 동기화 날짜를 다시 포함해 하루만 다시 받음
    assert all(m.start == SNAP and m.days_requested == 1 for m in result.metrics)


def test_incremental_sync_a_week_later_matches_fresh_sync(conn, tmp_path):
    run(RecordedClient(), conn, PREV_SNAP)
    assert min(r[1] for r in dump(conn)["observations"]) < WINDOW_START.isoformat()

    result = run(RecordedClient(), conn, SNAP)
    assert all(m.start == PREV_SNAP and m.days_requested == 8 for m in result.metrics)
    assert sum(m.rows_deleted for m in result.metrics) > 0

    fresh = cache.connect(tmp_path / "fresh.sqlite")
    run(RecordedClient(), fresh, SNAP)
    assert dump(conn)["observations"] == dump(fresh)["observations"] == expected_rows(SNAP)
    fresh.close()


# ---- 중단 후 재실행 ----

def test_interrupt_while_fetching_then_rerun(conn):
    # 첫 지표(84번 호출)는 끝나고, 두 번째 지표 중간에서 중단
    with pytest.raises(Interrupted):
        run(RecordedClient(interrupt_at=84 + 30), conn, SNAP)

    first, second = list(sync.METRIC_TOOLS)[:2]
    assert cache.get_last_synced_date(conn, first) == SNAP
    assert cache.get_last_synced_date(conn, second) is None
    assert cache.get_observations(conn, second) == []

    result = run(RecordedClient(), conn, SNAP)
    assert result.ok
    assert dump(conn)["observations"] == expected_rows(SNAP)


def test_interrupt_before_commit_rolls_back_then_rerun(conn, monkeypatch):
    run(RecordedClient(), conn, PREV_SNAP)
    before = dump(conn)

    real = cache.set_sync_state

    def crash_on_hrv(c, metric, *args):
        if metric == "hrv":
            raise Interrupted()  # upsert와 삭제는 이미 실행된 뒤, 커밋 전
        return real(c, metric, *args)

    monkeypatch.setattr(cache, "set_sync_state", crash_on_hrv)
    with pytest.raises(Interrupted):
        run(RecordedClient(), conn, SNAP)
    monkeypatch.setattr(cache, "set_sync_state", real)

    hrv = lambda d: [r for r in d["observations"] if r[0] == "hrv"]  # noqa: E731
    assert hrv(dump(conn)) == hrv(before)
    assert cache.get_last_synced_date(conn, "hrv") == PREV_SNAP

    run(RecordedClient(), conn, SNAP)
    assert dump(conn)["observations"] == expected_rows(SNAP)


# ---- 스키마 검사 실패 ----

def _bad(tool: str, day: str, mutate) -> dict:
    data = copy.deepcopy(RECORDED[tool][day])
    mutate(data)
    return {(tool, day): data}


def _last_day_with_value(metric: str) -> str:
    tool = sync.METRIC_TOOLS[metric]
    days = sorted(d for d in RECORDED[tool] if PREV_SNAP.isoformat() <= d <= SNAP.isoformat())
    # 마지막 날을 틀리게 해야, 앞 날짜를 먼저 써 버리는 잘못이 드러남
    return [d for d in days if expected_value(metric, d, RECORDED[tool][d]) is not None][-1]


def _set(path, value):
    def mutate(data):
        node = data
        for p in path[:-1]:
            node = node[p]
        node[path[-1]] = value
    return mutate


BAD_CASES = {
    "response_not_object": ("hrv", lambda: {("get_hrv_data", _last_day_with_value("hrv")): ["x"]}),
    "number_as_string": ("hrv", lambda: _bad(
        "get_hrv_data", _last_day_with_value("hrv"), _set(["hrvSummary", "lastNightAvg"], "48"))),
    "number_as_bool": ("resting_hr", lambda: _bad(
        "get_heart_rate_data", _last_day_with_value("resting_hr"),
        _set(["heart_rates", "restingHeartRate"], True))),
    "bad_date_format": ("sleep", lambda: _bad(
        "get_sleep_data", _last_day_with_value("sleep"), _set(["dailySleepDTO", "calendarDate"], "12/05/2026"))),
    "container_wrong_type": ("vo2max", lambda: _bad(
        "get_vo2max_and_fitness", _last_day_with_value("vo2max"), _set(["max_metrics"], {"generic": {}}))),
    "body_battery_level_descriptor_missing": ("body_battery", lambda: _bad(
        "get_daily_wellness", _last_day_with_value("body_battery"),
        _set(["stress", "bodyBatteryValueDescriptorsDTOList"],
             [{"bodyBatteryValueDescriptorIndex": 0, "bodyBatteryValueDescriptorKey": "timestamp"}]))),
}


@pytest.mark.parametrize("case", list(BAD_CASES))
def test_schema_failure_leaves_cache_unchanged(conn, case):
    metric, make = BAD_CASES[case]
    tool = sync.METRIC_TOOLS[metric]
    run(RecordedClient(), conn, PREV_SNAP)
    before = dump(conn)

    result = run(RecordedClient(overrides=make()), conn, SNAP)

    failed = {m.metric: m for m in result.metrics if not m.ok}
    assert set(failed) == {metric}
    after = dump(conn)
    only = lambda d, m: [r for r in d["observations"] if r[0] == m]  # noqa: E731
    assert only(after, metric) == only(before, metric)
    assert cache.get_last_synced_date(conn, metric) == PREV_SNAP
    # 다른 지표는 정상 동기화
    for other in sync.METRIC_TOOLS:
        if other != metric:
            assert cache.get_last_synced_date(conn, other) == SNAP
    # 오류는 요약만 기록
    errs = errors(conn)
    assert [t for t, _ in errs] == [tool]
    assert "48" not in errs[0][1] and "12/05/2026" not in errs[0][1]


def test_schema_failure_then_fixed_response_syncs(conn):
    run(RecordedClient(), conn, PREV_SNAP)
    _, make = BAD_CASES["number_as_string"]
    run(RecordedClient(overrides=make()), conn, SNAP)
    run(RecordedClient(), conn, SNAP)
    assert dump(conn)["observations"] == expected_rows(SNAP)


def test_tool_error_leaves_cache_unchanged(conn):
    run(RecordedClient(), conn, PREV_SNAP)
    before = dump(conn)
    day = SNAP.isoformat()
    result = run(RecordedClient(tool_error={("get_sleep_data", day)}), conn, SNAP)

    assert [m.metric for m in result.metrics if not m.ok] == ["sleep"]
    only = lambda d: [r for r in d["observations"] if r[0] == "sleep"]  # noqa: E731
    assert only(dump(conn)) == only(before)
    assert cache.get_last_synced_date(conn, "sleep") == PREV_SNAP


def test_race_prediction_schema_failure_keeps_previous(conn):
    run(RecordedClient(), conn, PREV_SNAP)
    before = dump(conn)["race_predictions"]
    bad = copy.deepcopy(RECORDED[sync.RACE_TOOL])
    bad["time5K"] = "20:00"
    result = run(RecordedClient(overrides={(sync.RACE_TOOL, None): bad}), conn, SNAP)

    assert result.race_prediction_error is not None
    assert dump(conn)["race_predictions"] == before
    assert [t for t, _ in errors(conn)] == [sync.RACE_TOOL]


# ---- 진행 알림 (대시보드 진행 표시용, Task 8) ----


def test_progress_reports_every_day_then_race_prediction(conn):
    events: list[tuple[str, int, int]] = []
    result = asyncio.run(sync.sync_all(RecordedClient(), conn, SNAP, progress=lambda *e: events.append(e)))

    for m in result.metrics:
        mine = [(d, t) for n, d, t in events if n == m.metric]
        assert mine == [(i, m.days_requested) for i in range(m.days_requested + 1)]
    assert events[-2:] == [(sync.RACE_TOOL, 0, 1), (sync.RACE_TOOL, 1, 1)]
    assert [n for n, d, _ in events if d == 0] == [*sync.METRIC_TOOLS, sync.RACE_TOOL]


class StopRendering(BaseException):
    """Streamlit이 화면을 다시 그리려고 스크립트를 멈추는 것을 흉내 냅니다."""


def test_progress_interrupt_leaves_metric_uncommitted_then_rerun(conn):
    """진행 알림에서 멈추면 그 지표는 커밋 전이라 쓰지 않고, 다시 실행하면 같은 결과가 됩니다."""

    def stop_mid_hrv(name, done, total):
        if name == "hrv" and done == 10:
            raise StopRendering()

    with pytest.raises(StopRendering):
        asyncio.run(sync.sync_all(RecordedClient(), conn, SNAP, progress=stop_mid_hrv))
    assert cache.get_last_synced_date(conn, "hrv") is None
    assert cache.get_observations(conn, "hrv") == []
    assert cache.get_last_synced_date(conn, "vo2max") == SNAP

    run(RecordedClient(), conn, SNAP)
    assert sorted(dump(conn)["observations"]) == sorted(expected_rows(SNAP))


# ---- MCP 결과 파싱 (Task 9에서 발견: 목록 도구가 첫 항목만 남던 문제) ----

def _mcp_result(texts, structured=None):
    from types import SimpleNamespace
    blocks = [SimpleNamespace(type="text", text=t) for t in texts]
    return SimpleNamespace(isError=False, content=blocks, structuredContent=structured)


def test_parse_result_keeps_whole_list_for_list_tools():
    items = [{"activity_id": 1}, {"activity_id": 2}]
    result = _mcp_result([json.dumps(i) for i in items], {"result": items})
    assert mcp_client.parse_result(result) == items


def test_parse_result_empty_list_is_empty_list_not_none():
    assert mcp_client.parse_result(_mcp_result([], {"result": []})) == []


def test_parse_result_dict_tool_unchanged():
    body = {"hrvSummary": {"calendarDate": "2026-12-09", "lastNightAvg": 40}}
    assert mcp_client.parse_result(_mcp_result([json.dumps(body)], body)) == body
    assert mcp_client.parse_result(_mcp_result([json.dumps(body)])) == body
