"""대시보드 테스트 (AC3). `streamlit.testing.v1.AppTest`로 app.py를 실제로 돌립니다.

AC3: 대시보드를 캐시만으로 그린다. 화면에 보이는 현재값·변화·기울기·예측이 analytics_json 값과
같다. 레이스 기록마다 '추정' 표시가 있다. 데이터 부족과 지원 안 됨이 서로 다른 표시로 나온다.
마지막 동기화 날짜가 snapshot_date보다 이르면 오래된 데이터 표시가 나온다. 리포트와 채팅창이 있다.

- 네트워크 없음: 임시 SQLite 캐시, 고정 snapshot_date, 가짜 sync, 가짜 모델 에이전트를 씁니다.
  실제 sync.run, Bedrock 모델, vendor 도구 불러오기, 소켓 연결은 부르면 실패하도록 막아 둡니다.
- 화면 값 비교 (DESIGN 10장 #5, 사용자 확정 2026-12-10): analytics_json 값을 화면 자릿수로
  반올림한 값과 비교합니다. 현재값·변화·예측은 소수 1자리, 기울기는 소수 2자리입니다.
"""

import socket
from datetime import date, timedelta
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from streamlit.testing.v1 import AppTest

from garmin_fitness import cache, sync
from garmin_fitness.agent import graph
from garmin_fitness.agent.prompts import REPORT_REQUEST
from garmin_fitness.analytics import analyze
from tests.fakes import ScriptedModel

APP = str(Path(__file__).resolve().parents[1] / "app.py")
SNAP = date(2026, 12, 9)
LABELS = {
    "vo2max": "VO2max",
    "hrv": "HRV (ms)",
    "sleep": "수면 점수",
    "resting_hr": "안정시 심박 (bpm)",
    "body_battery": "Body Battery",
}
CHAT_ANSWER = "5K 추정 기록은 analytics_json의 값입니다."


def _day(k: int, i: int = 0) -> date:
    return SNAP - timedelta(days=7 * (11 - k) + i)


OBS = {
    # ok (러닝): 빈 주가 있는 12주
    "vo2max": [(_day(0), 48.3), (_day(0, 1), 49.0), (_day(2), 49.4), (_day(5), 50.2),
               (_day(8), 51.1), (_day(11, 1), 51.7), (_day(11), 52.0)],
    # ok (회복)
    "hrv": [(_day(k, i), 40.0 + k * 0.73 + i / 3) for k in range(12) for i in range(2)],
    # 데이터 부족: 데이터가 있는 주 2개
    "sleep": [(_day(10), 70.0), (_day(11), 82.0), (_day(11, 2), 75.0)],
    # ok (회복)
    "resting_hr": [(_day(k), 52.0 - k / 7) for k in range(0, 12, 2)],
    # 지원 안 됨: 관측 없음
    "body_battery": [],
}
RACE = {"5k": 1210.0, "10k": 2520.0, "half": 5600.0, "full": 11800.0}


def write_cache(path: Path, last_sync: str | None) -> None:
    conn = cache.connect(path)
    with conn:
        for m, rows in OBS.items():
            cache.upsert_observations(conn, m, rows, "fixture")
            if last_sync and rows:
                cache.set_sync_state(conn, m, max(d for d, _ in rows), last_sync)
        cache.save_race_prediction(conn, SNAP, RACE)
    conn.close()


def expected_analytics(path: Path) -> dict:
    conn = cache.connect(path)
    try:
        obs = {m: cache.get_observations(conn, m) for m in analyze.METRICS}
        race = cache.get_latest_race_prediction(conn)
    finally:
        conn.close()
    return analyze.build_analytics(obs, SNAP, race)


def report_for(analytics: dict) -> str:
    vo2 = analytics["metrics"]["vo2max"]
    return f"리포트: VO2max {vo2['current']:.1f}, 5K 추정 {vo2['vdot_estimates']['current']['5k']}"


class FakeDeps:
    """app.Deps와 같은 모양. 가짜 sync와 가짜 모델 에이전트를 씁니다."""

    def __init__(self, cache_path: Path, sync_fn=None):
        self.cache_path = cache_path
        self.snapshot = SNAP
        self.sync_calls = 0
        self.progress_events: list[tuple[str, int, int]] = []
        self.agent_analytics: list[dict] = []
        self._sync_fn = sync_fn

    def run_sync(self, progress) -> sync.SyncResult:
        self.sync_calls += 1

        def recording(name: str, done: int, total: int) -> None:
            self.progress_events.append((name, done, total))
            progress(name, done, total)  # 실제 진행 막대도 갱신합니다

        return self._sync_fn(self, recording)

    def agent(self, analytics: dict):
        """부를 때마다 새 가짜 모델 에이전트. 리포트 요청이면 리포트를, 아니면 채팅 답을 냅니다."""
        self.agent_analytics.append(analytics)
        model = RequestAwareModel(responses=[], seen=[], bound_tool_names=[])
        model.report = report_for(analytics)
        return graph.build_agent(analytics, [], model=model)


class RequestAwareModel(ScriptedModel):
    report: str = ""

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append(list(messages))
        text = self.report if messages[-1].content == REPORT_REQUEST else CHAT_ANSWER
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])


def fake_sync(deps: FakeDeps, progress) -> sync.SyncResult:
    """기준일 값 1건을 더 쓰고 sync_state를 기준일로 갱신하는 가짜 동기화."""
    for name in (*sync.METRIC_TOOLS, sync.RACE_TOOL):
        progress(name, 0, 2)
        progress(name, 2, 2)
    conn = cache.connect(deps.cache_path)
    with conn:
        cache.upsert_observations(conn, "vo2max", [(SNAP, 53.0)], "fake")
        cache.set_sync_state(conn, "vo2max", SNAP, f"{SNAP.isoformat()}T07:00:00")
    conn.close()
    results = [sync.MetricResult(m, SNAP, SNAP, 1, 1 if m == "vo2max" else 0) for m in sync.METRIC_TOOLS]
    return sync.SyncResult(results)


SCHEMA_ERR = "SchemaError: 2026-12-09 stress.calendarDate 날짜 형식 오류"
TOOL_ERR = "ToolCallError: 도구가 오류를 돌려줌"


def partial_fail_sync(deps: FakeDeps, progress) -> sync.SyncResult:
    """Body Battery는 스키마 검사 실패, 레이스 예측은 도구 오류. 나머지는 성공."""
    result = fake_sync(deps, progress)
    result.metrics[-1] = sync.MetricResult("body_battery", SNAP, SNAP, 1, 0, error=SCHEMA_ERR)
    result.race_prediction_error = TOOL_ERR
    return result


def all_fail_sync(deps: FakeDeps, progress) -> sync.SyncResult:
    """로그인 만료처럼 모든 호출이 도구 오류로 끝난 경우. 캐시는 그대로입니다."""
    return sync.SyncResult(
        [sync.MetricResult(m, SNAP, SNAP, 1, 0, error=TOOL_ERR) for m in sync.METRIC_TOOLS],
        race_prediction_error=TOOL_ERR,
    )


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("대시보드 테스트에서 네트워크·실제 서비스를 부르면 안 됩니다")

    monkeypatch.setattr(sync, "run", boom)
    monkeypatch.setattr(graph, "make_model", boom)
    monkeypatch.setattr(graph, "load_tools", boom)

    # Windows asyncio 이벤트 루프는 내부용으로 127.0.0.1 소켓 쌍을 씁니다. 그 밖의 연결만 막습니다.
    real_connect = socket.socket.connect

    def local_only(self, address):
        if isinstance(address, tuple) and address[0] not in ("127.0.0.1", "::1", "localhost"):
            boom()
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", local_only)


def start(tmp_path: Path, last_sync: str | None = "2026-12-08T21:00:00", sync_fn=fake_sync):
    path = tmp_path / "fitness.sqlite"
    write_cache(path, last_sync)
    deps = FakeDeps(path, sync_fn)
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["deps"] = deps
    at.run()
    assert not at.exception, at.exception
    return at, deps, expected_analytics(path)


def texts(elements) -> list[str]:
    return [e.value for e in elements]


# ---------- 화면 값 = analytics_json ----------


def test_metric_cards_show_rounded_current(tmp_path):
    at, _, a = start(tmp_path)
    cards = {m.label: m.value for m in at.metric}
    for m, label in LABELS.items():
        cur = a["metrics"][m].get("current")
        assert cards[label] == ("—" if cur is None else f"{cur:.1f}")


def test_summary_table_matches_analytics(tmp_path):
    at, _, a = start(tmp_path)
    table = at.dataframe[0].value.set_index("지표")
    for m, label in LABELS.items():
        item = a["metrics"][m]
        row = table.loc[label]
        cur, chg, slope, proj = (item.get(k) for k in ("current", "change_12w", "slope_per_week", "projection_4w"))
        assert row["현재값"] == ("—" if cur is None else f"{cur:.1f}")
        assert row["12주 변화"] == ("—" if chg is None else f"{chg:+.1f}")
        assert row["주당 기울기"] == ("—" if slope is None else f"{slope:+.2f}/주")
        assert row["4주 예측"] == ("—" if proj is None else f"{proj:.1f}")
    # 러닝 지표는 4주 예측이 있고, 회복 지표는 없습니다.
    assert table.loc["VO2max", "4주 예측"] != "—"
    assert (table.loc[["HRV (ms)", "안정시 심박 (bpm)"], "4주 예측"] == "—").all()


def test_every_race_record_is_marked_estimate(tmp_path):
    at, _, a = start(tmp_path)
    races = at.dataframe[1].value
    est = a["metrics"]["vo2max"]["vdot_estimates"]
    for col, which in (("현재 (VDOT 추정)", "current"), ("4주 예측 (VDOT 추정)", "projected")):
        assert list(races[col]) == [f"{est[which][k]} (추정)" for k in ("5k", "10k", "half", "full")]
    ref_col = [c for c in races.columns if c.startswith("Garmin 예측 (비교용")]
    assert len(ref_col) == 1
    ref = a["garmin_race_predictions_reference"]
    assert list(races[ref_col[0]]) == [ref[k] for k in ("5k", "10k", "half", "full")]


# ---------- 상태 표시 ----------


def test_insufficient_and_unsupported_are_shown_differently(tmp_path):
    at, _, a = start(tmp_path)
    assert a["metrics"]["sleep"]["status"] == "데이터 부족"
    assert a["metrics"]["body_battery"]["status"] == "지원 안 됨"

    table = at.dataframe[0].value.set_index("지표")
    assert table.loc["수면 점수", "상태"] == "데이터 부족"
    assert table.loc["Body Battery", "상태"] == "지원 안 됨"
    assert table.loc["VO2max", "상태"] == "정상"

    captions = texts(at.caption)
    insufficient = [c for c in captions if c.startswith("데이터 부족")]
    unsupported = [c for c in captions if c.startswith("지원 안 됨")]
    assert insufficient and unsupported
    assert set(insufficient).isdisjoint(unsupported)
    # 데이터 부족은 현재값을 보이고, 지원 안 됨은 값이 없습니다.
    cards = {m.label: m.value for m in at.metric}
    assert cards["수면 점수"] != "—" and cards["Body Battery"] == "—"


def test_charts_for_metrics_with_data(tmp_path):
    at, _, _ = start(tmp_path)
    assert [t.label for t in at.tabs] == list(LABELS.values())
    charts = at.get("vega_lite_chart")
    assert len(charts) == 4  # 지원 안 됨인 Body Battery만 차트가 없습니다
    assert any("지원 안 됨" in i.value for i in at.info)


# ---------- 오래된 데이터 ----------


def test_stale_label_when_last_sync_before_snapshot(tmp_path):
    at, _, _ = start(tmp_path, last_sync="2026-12-08T21:00:00")
    assert any(w.value == "오래된 데이터: 마지막 동기화 2026-12-08" for w in at.warning)


def test_no_stale_label_when_synced_on_snapshot(tmp_path):
    at, _, _ = start(tmp_path, last_sync="2026-12-09T06:30:00")
    assert not any("오래된 데이터" in w.value for w in at.warning)


def test_stale_label_when_never_synced(tmp_path):
    at, _, _ = start(tmp_path, last_sync=None)
    assert any("오래된 데이터" in w.value and "동기화 기록이 없습니다" in w.value for w in at.warning)


# ---------- 캐시만으로 그림, [동기화] 버튼 ----------


def test_renders_from_cache_without_sync(tmp_path):
    at, deps, a = start(tmp_path)
    assert deps.sync_calls == 0
    assert deps.agent_analytics == [a]  # 리포트용 1번 (가짜 모델)


def test_sync_button_runs_injected_sync_and_redraws(tmp_path):
    at, deps, before = start(tmp_path)
    assert any("오래된 데이터" in w.value for w in at.warning)

    at.button(key="sync").click().run()
    assert not at.exception, at.exception

    assert deps.sync_calls == 1
    after = expected_analytics(deps.cache_path)
    assert after["metrics"]["vo2max"]["current"] == 53.0 != before["metrics"]["vo2max"]["current"]
    cards = {m.label: m.value for m in at.metric}
    assert cards["VO2max"] == "53.0"
    # 성공은 한 줄만 보여 주고 지표별 요약은 없습니다.
    assert texts(at.success) == ["동기화 완료: 2026-12-09까지 반영했습니다."]
    assert not at.error and len(at.expander) == 0
    # 동기화가 기준일까지 끝났으므로 오래된 데이터 표시는 사라집니다.
    assert not any("오래된 데이터" in w.value for w in at.warning)
    # 진행 알림이 모든 단계에 대해 왔고, 끝난 뒤 버튼 잠금이 풀립니다.
    assert [n for n, done, _ in deps.progress_events if done == 2] == [*sync.METRIC_TOOLS, sync.RACE_TOOL]
    assert at.button(key="sync").disabled is False
    assert at.button(key="sync").label == "동기화"


def test_sync_resumes_when_rerun_interrupted_it(tmp_path):
    """동기화 중 다른 조작으로 스크립트가 다시 시작되면(sync_running이 남음) 다음 실행에서 이어 갑니다."""
    path = tmp_path / "fitness.sqlite"
    write_cache(path, "2026-12-08T21:00:00")
    deps = FakeDeps(path, fake_sync)
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["deps"] = deps
    at.session_state["sync_running"] = True
    at.run()
    assert not at.exception, at.exception
    assert deps.sync_calls == 1
    assert at.session_state["sync_running"] is False
    assert texts(at.success) == ["동기화 완료: 2026-12-09까지 반영했습니다."]


def details(at) -> list[str]:
    return [t.value for e in at.expander for t in e.text]


def test_partial_failure_names_items_and_keeps_previous_data(tmp_path):
    at, deps, _ = start(tmp_path, sync_fn=partial_fail_sync)
    at.button(key="sync").click().run()
    assert not at.exception, at.exception

    assert not at.success
    notice = [w.value for w in at.warning if w.value.startswith("일부 데이터를 가져오지 못했습니다")]
    assert len(notice) == 1
    assert "Body Battery, Garmin 레이스 예측" in notice[0]
    assert "이전에 저장한 데이터를 그대로" in notice[0]
    assert "다시 눌러 주세요" in notice[0]
    # 기술적 원인은 '자세히' 안에만 있습니다.
    assert "SchemaError" not in notice[0]
    assert details(at) == [
        f"Body Battery: Garmin 응답 형식이 예상과 달랐습니다 ({SCHEMA_ERR})",
        f"Garmin 레이스 예측: Garmin이 오류를 돌려줬습니다 ({TOOL_ERR})",
    ]
    assert at.button(key="sync").disabled is False


def test_all_metrics_failed_suggests_relogin(tmp_path):
    at, deps, before = start(tmp_path, sync_fn=all_fail_sync)
    at.button(key="sync").click().run()
    assert not at.exception, at.exception

    errors = texts(at.error)
    assert len(errors) == 1
    assert errors[0].startswith("Garmin에서 데이터를 하나도 가져오지 못했습니다.")
    assert "이전에 저장한 데이터" in errors[0] and "다시 로그인" in errors[0]
    assert len(details(at)) == 6
    # 캐시는 그대로라 화면 값도 그대로이고, 오래된 데이터 표시도 남습니다.
    assert expected_analytics(deps.cache_path) == before
    assert any("오래된 데이터" in w.value for w in at.warning)


def test_sync_failure_unlocks_button(tmp_path):
    def broken(deps, progress):
        progress("vo2max", 0, 84)
        raise RuntimeError("vendor 종료")

    at, deps, _ = start(tmp_path, sync_fn=broken)
    at.button(key="sync").click().run()
    assert not at.exception, at.exception
    assert deps.sync_calls == 1
    assert at.button(key="sync").disabled is False
    errors = texts(at.error)
    assert len(errors) == 1 and errors[0].startswith("동기화를 마치지 못했습니다.")
    assert "다시 로그인" in errors[0] and "앱을 다시 실행" in errors[0]
    assert details(at) == ["오류 종류: RuntimeError"]
    assert "vendor 종료" not in " ".join(errors + details(at))  # 예외 메시지는 화면에 내지 않습니다


# ---------- 리포트와 채팅 ----------


def test_report_is_shown_and_cached_per_session(tmp_path):
    at, deps, a = start(tmp_path)
    assert any(m.value == report_for(a) for m in at.markdown)

    at.run()  # 같은 세션에서 다시 그려도 리포트를 다시 만들지 않습니다
    assert deps.agent_analytics == [a]


def test_chat_box_answers_with_injected_agent(tmp_path):
    at, deps, a = start(tmp_path)
    assert len(at.chat_input) == 1

    at.chat_input[0].set_value("내 5K 추정 기록은?").run()
    assert not at.exception, at.exception

    msgs = [(c.name, " ".join(md.value for md in c.markdown)) for c in at.chat_message]
    assert ("user", "내 5K 추정 기록은?") in msgs
    assert ("assistant", CHAT_ANSWER) in msgs
    assert len(deps.agent_analytics) == 2  # 리포트 1번 + 채팅 1번


def test_chat_does_not_show_called_tools(tmp_path):
    at, deps, a = start(tmp_path)
    at.session_state["turns"] = [
        graph.ChatTurn("최근 러닝 5개", "최근 러닝입니다.", ["get_recent_activities"])
    ]
    at.run()
    assert not at.exception, at.exception
    assert any(c.name == "assistant" for c in at.chat_message)
    shown = " ".join(texts(at.caption) + [md.value for md in at.markdown])
    assert "get_recent_activities" not in shown
    assert "호출한 도구" not in shown
