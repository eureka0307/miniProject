"""Streamlit 대시보드 (DESIGN.md 5장·7장, AC3).

실행: .venv/Scripts/streamlit run app.py

- 화면은 SQLite 캐시만으로 그립니다. 동기화를 하지 않아도 기존 캐시로 열립니다.
- [동기화] 버튼만 Garmin(vendor MCP)을 부릅니다. 끝나면 결과를 요약하고 화면을 새로 그립니다.
- 해석 리포트는 세션마다 analytics_json 하나당 한 번 만들고 세션 상태에 캐시합니다.
- 채팅은 질문마다 독립 실행합니다.

의존성 주입: 테스트는 실행 전에 `st.session_state["deps"]`에 `Deps`와 같은 모양의 객체
(cache_path, snapshot, run_sync(progress), agent(analytics))를 넣어 임시 캐시, 고정 snapshot_date,
가짜 sync, 가짜 에이전트를 씁니다(네트워크 없음).
"""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any, Callable

import altair as alt
import pandas as pd
import streamlit as st

from garmin_fitness import cache, config, display, sync
from garmin_fitness.agent import graph
from garmin_fitness.analytics import analyze, regression, weekly
from garmin_fitness.logging_setup import setup_logging

log = logging.getLogger(__name__)


@dataclass
class Deps:
    """대시보드가 바깥에서 받는 것들. 기본값은 실제 캐시, 오늘 날짜, 실제 sync·Bedrock."""

    cache_path: Path | str = config.CACHE_PATH
    snapshot: date = field(default_factory=config.snapshot_date)
    sync: Callable[["Deps", sync.Progress], sync.SyncResult] | None = None
    make_agent: Callable[[dict], Any] | None = None

    def run_sync(self, progress: sync.Progress) -> sync.SyncResult:
        if self.sync is not None:
            return self.sync(self, progress)
        return sync.run(snapshot=self.snapshot, cache_path=self.cache_path, progress=progress)

    def agent(self, analytics: dict) -> Any:
        if self.make_agent is not None:
            return self.make_agent(analytics)
        return get_agent(analytics_key(analytics))


@st.cache_resource(show_spinner="Garmin 도구 목록을 불러오는 중...")
def get_tools():
    return asyncio.run(graph.load_tools())


@st.cache_resource(show_spinner=False)
def get_agent(key: str):
    return graph.build_agent(json.loads(key), get_tools())


def analytics_key(analytics: dict) -> str:
    return json.dumps(analytics, ensure_ascii=False, sort_keys=True)


@dataclass
class CacheView:
    analytics: dict
    blocks: dict[str, dict[int, float | None]]
    last_sync: date | None


def load_view(deps: Deps) -> CacheView:
    """캐시에서 analytics_json, 차트용 주 평균, 마지막 동기화 날짜를 읽습니다. 네트워크 없음."""
    conn = cache.connect(deps.cache_path)
    try:
        obs = {m: cache.get_observations(conn, m) for m in analyze.METRICS}
        race = cache.get_latest_race_prediction(conn)
        last_sync = cache.get_last_sync_date(conn)
    finally:
        conn.close()
    return CacheView(
        analytics=analyze.build_analytics(obs, deps.snapshot, race),
        blocks={m: weekly.blocks(obs[m], deps.snapshot) for m in analyze.METRICS},
        last_sync=last_sync,
    )


# ---------- 화면 구성 ----------


def show_staleness(view: CacheView, snapshot: date) -> None:
    """마지막 성공 동기화 날짜가 snapshot_date보다 이르면 '오래된 데이터'를 표시합니다."""
    if view.last_sync is None:
        st.warning("오래된 데이터: 동기화 기록이 없습니다. [동기화]를 눌러 주세요.")
    elif view.last_sync < snapshot:
        st.warning(f"오래된 데이터: 마지막 동기화 {view.last_sync.isoformat()}")


RELOGIN_HINT = (
    "Garmin 로그인이 만료됐을 수 있습니다. SETUP.md 3장대로 다시 로그인한 뒤 [동기화]를 눌러 주세요."
)
KEEP_HINT = "화면은 이전에 저장한 데이터를 그대로 보여 줍니다."


@dataclass
class SyncNotice:
    """동기화 결과 알림. level은 success / warning / error입니다.

    - 성공: 한 줄만 보여 줍니다. 지표별 요약은 보여 주지 않습니다(사용자 확정, 2026-12-10).
    - 실패: 무엇이 안 됐는지, 화면 데이터가 어떤 상태인지, 사용자가 할 일을 알려 줍니다.
      기술적 원인(오류 종류, 날짜, 필드 경로)은 '자세히' 안에만 둡니다. 응답 값은 들어가지 않습니다.
    """

    level: str
    message: str
    details: list[str] = field(default_factory=list)


def _cause(error: str) -> str:
    """sync가 남긴 오류 요약을 사용자가 알아볼 수 있는 원인으로 바꿉니다."""
    if error.startswith("SchemaError"):
        return "Garmin 응답 형식이 예상과 달랐습니다"
    if error.startswith("ToolCallError"):
        return "Garmin이 오류를 돌려줬습니다"
    return "알 수 없는 오류가 났습니다"


def sync_notice(result: sync.SyncResult, snapshot: date) -> SyncNotice:
    failed = [(display.METRIC_LABELS.get(m.metric, m.metric), m.error) for m in result.metrics if not m.ok]
    if result.race_prediction_error:
        failed.append(("Garmin 레이스 예측", result.race_prediction_error))
    if not failed:
        return SyncNotice("success", f"동기화 완료: {snapshot.isoformat()}까지 반영했습니다.")

    details = [f"{name}: {_cause(err)} ({err})" for name, err in failed]
    if all(not m.ok for m in result.metrics):
        return SyncNotice(
            "error",
            f"Garmin에서 데이터를 하나도 가져오지 못했습니다. {KEEP_HINT}\n\n{RELOGIN_HINT}",
            details,
        )
    names = ", ".join(name for name, _ in failed)
    return SyncNotice(
        "warning",
        f"일부 데이터를 가져오지 못했습니다: {names}. "
        f"이 항목은 이전에 저장한 데이터를 그대로 보여 주고, 나머지는 {snapshot.isoformat()}까지 반영했습니다."
        "\n\n잠시 뒤 [동기화]를 다시 눌러 주세요. 같은 항목이 계속 실패하면 '자세히'의 내용을 개발자에게 알려 주세요.",
        details,
    )


def crash_notice(error: Exception) -> SyncNotice:
    """sync가 끝나지 못하고 예외로 멈춘 경우(vendor 실행 실패, 연결 끊김 등)."""
    return SyncNotice(
        "error",
        f"동기화를 마치지 못했습니다. Garmin 연결(MCP 서버 실행이나 로그인)에 실패했을 수 있습니다. "
        f"{KEEP_HINT}\n\n{RELOGIN_HINT} 그래도 안 되면 앱을 다시 실행해 주세요.",
        [f"오류 종류: {type(error).__name__}"],
    )


def show_notice(notice: SyncNotice) -> None:
    box = {"success": st.success, "warning": st.warning, "error": st.error}[notice.level]
    box(notice.message)
    if notice.details:
        with st.expander("자세히"):
            for line in notice.details:
                st.text(line)


class SyncProgress:
    """sync의 진행 알림을 진행 막대와 문구로 보여 줍니다.

    전체 진행률 = (끝난 단계 수 + 현재 단계의 받은 날/받을 날) / 단계 수.
    단계는 지표 5개와 Garmin 레이스 예측 1개입니다.
    """

    STEPS = (*sync.METRIC_TOOLS, sync.RACE_TOOL)

    def __init__(self) -> None:
        self.bar = st.progress(0.0, text="동기화를 준비하는 중...")

    def __call__(self, name: str, done: int, total: int) -> None:
        step = self.STEPS.index(name) if name in self.STEPS else 0
        frac = (step + (done / total if total else 1)) / len(self.STEPS)
        if name == sync.RACE_TOOL:
            label = "Garmin 레이스 예측"
            unit = ""
        else:
            label = display.METRIC_LABELS.get(name, name)
            unit = f" {done}/{total}일"
        self.bar.progress(
            min(frac, 1.0),
            text=f"{label}{unit} · 단계 {step + 1}/{len(self.STEPS)} (멈추면 앱을 다시 실행하세요)",
        )


def _request_sync() -> None:
    st.session_state["sync_running"] = True


def show_sync(deps: Deps) -> None:
    """[동기화] 버튼. 누르면 진행 중에는 버튼을 잠그고 진행 막대를 보여 줍니다.

    동기화 도중 다른 조작으로 Streamlit이 스크립트를 다시 시작하면, sync_running이 남아 있어
    다음 실행에서 동기화를 이어 갑니다(끝난 지표는 마지막 날짜부터라 금방 지나갑니다).
    """
    running = st.session_state.get("sync_running", False)
    st.button("동기화 중..." if running else "동기화", key="sync", disabled=running, on_click=_request_sync)
    if running:
        try:
            notice = sync_notice(deps.run_sync(SyncProgress()), deps.snapshot)
        except Exception as e:  # 예상 밖 실패: 잠금을 풀고 안내만 보여 줍니다
            log.exception("동기화 실패")  # 마스킹 로그(logging_setup)로만 남깁니다
            notice = crash_notice(e)
        st.session_state["sync_running"] = False
        st.session_state["sync_notice"] = notice
        st.rerun()
    notice = st.session_state.get("sync_notice")
    if notice:
        show_notice(notice)


def show_current(analytics: dict) -> None:
    st.subheader(f"현재 상태 (기준일 {analytics['snapshot_date']})")
    cols = st.columns(len(analyze.METRICS))
    for col, m in zip(cols, analyze.METRICS):
        item = analytics["metrics"][m]
        col.metric(display.METRIC_LABELS[m], display.value(item.get("current")))
        note = display.STATUS_NOTES.get(item["status"])
        if note:
            col.caption(note)


def summary_table(analytics: dict) -> pd.DataFrame:
    rows = []
    for m in analyze.METRICS:
        item = analytics["metrics"][m]
        rows.append({
            "지표": display.METRIC_LABELS[m],
            "상태": display.status_text(item["status"]),
            "현재값": display.value(item.get("current")),
            "12주 변화": display.delta(item.get("change_12w")),
            "주당 기울기": display.slope(item.get("slope_per_week")),
            "4주 예측": display.value(item.get("projection_4w")),
        })
    return pd.DataFrame(rows)


def race_table(analytics: dict) -> pd.DataFrame | None:
    est = analytics["metrics"]["vo2max"].get("vdot_estimates")
    if not est:
        return None
    ref = analytics.get("garmin_race_predictions_reference") or {}
    rows = []
    for key, label in display.RACE_LABELS.items():
        row = {
            "거리": label,
            "현재 (VDOT 추정)": display.estimate(est["current"].get(key)),
            "4주 예측 (VDOT 추정)": display.estimate((est.get("projected") or {}).get(key)),
        }
        if ref:
            row[f"Garmin 예측 (비교용, {ref['captured_date']})"] = ref.get(key) or display.MISSING
        rows.append(row)
    return pd.DataFrame(rows)


def show_tables(analytics: dict) -> None:
    st.subheader("12주 추세와 4주 예측")
    st.dataframe(summary_table(analytics), hide_index=True, key="summary")
    st.caption("4주 예측은 러닝 지표(VO2max)만 계산합니다. 회복 지표는 예측하지 않습니다.")
    races = race_table(analytics)
    st.subheader("레이스 기록 (VDOT 추정)")
    if races is None:
        st.info("VO2max가 지원 안 됨이라 레이스 기록을 추정할 수 없습니다.")
    else:
        st.dataframe(races, hide_index=True, key="races")
        st.caption("VDOT = Garmin VO2max로 가정해 Daniels 공식으로 계산한 추정 기록입니다.")


def chart_data(item: dict, blocks: dict[int, float | None], running: bool) -> pd.DataFrame:
    rows = [{"주": k, "값": v, "구분": "주 평균"} for k, v in blocks.items() if v is not None]
    if item["status"] == analyze.STATUS_OK:
        # 추세선은 analytics_json의 기울기와 x=15 값으로 되짚습니다(절편 = 예측 − 기울기·15).
        slope = item["slope_per_week"]
        filled = [k for k, v in blocks.items() if v is not None]
        if running:
            intercept = item["projection_4w"] - slope * regression.PROJECTION_X
            end = regression.PROJECTION_X
        else:
            intercept = regression.fit(blocks)[1]
            end = max(filled)
        for x in (min(filled), end):
            rows.append({"주": x, "값": intercept + slope * x, "구분": "추세선"})
        if running:
            rows.append({"주": end, "값": item["projection_4w"], "구분": "4주 예측"})
    return pd.DataFrame(rows)


def metric_chart(df: pd.DataFrame, running: bool) -> alt.LayerChart:
    x_max = regression.PROJECTION_X if running else 11
    x = alt.X("주:Q", scale=alt.Scale(domain=[0, x_max]),
              title="주 (0 = 가장 오래된 주, 11 = 기준일로 끝나는 주" + (", 15 = 4주 뒤)" if running else ")"))
    y = alt.Y("값:Q", scale=alt.Scale(zero=False), title=None)
    color = alt.Color("구분:N", title=None)
    base = alt.Chart(df).encode(x=x, y=y, color=color, tooltip=["구분", "주", alt.Tooltip("값:Q", format=".2f")])
    weekly_line = base.transform_filter("datum.구분 == '주 평균'").mark_line(point=True)
    trend = base.transform_filter("datum.구분 == '추세선'").mark_line(strokeDash=[6, 4])
    proj = base.transform_filter("datum.구분 == '4주 예측'").mark_point(size=120, filled=True, shape="diamond")
    return alt.layer(weekly_line, trend, proj)


def show_charts(view: CacheView) -> None:
    st.subheader("12주 차트")
    tabs = st.tabs([display.METRIC_LABELS[m] for m in analyze.METRICS])
    for tab, m in zip(tabs, analyze.METRICS):
        item = view.analytics["metrics"][m]
        with tab:
            if item["status"] == analyze.STATUS_UNSUPPORTED:
                st.info(display.STATUS_NOTES[item["status"]])
                continue
            if item["status"] == analyze.STATUS_INSUFFICIENT:
                st.caption(display.STATUS_NOTES[item["status"]] + " 추세선과 예측은 그리지 않습니다.")
            running = m in analyze.RUNNING_METRICS
            df = chart_data(item, view.blocks[m], running)
            st.altair_chart(metric_chart(df, running), width="stretch")


def show_report(deps: Deps, analytics: dict) -> None:
    st.subheader("해석 리포트")
    key = analytics_key(analytics)
    reports: dict[str, str] = st.session_state.setdefault("reports", {})
    if key not in reports:
        with st.spinner("해석 리포트를 만드는 중..."):
            try:
                turn = asyncio.run(graph.make_report(deps.agent(analytics)))
            except Exception as e:  # 리포트 실패가 대시보드 전체를 막지 않게 합니다
                st.error(f"리포트를 만들지 못했습니다 ({type(e).__name__}). 새로고침하면 다시 시도합니다.")
                return
        reports[key] = turn.answer
    with st.container(border=True):
        st.markdown(reports[key])


def show_chat(deps: Deps, analytics: dict) -> None:
    st.subheader("채팅")
    turns: list[graph.ChatTurn] = st.session_state.setdefault("turns", [])
    for t in turns:
        st.chat_message("user").write(t.question)
        with st.chat_message("assistant"):
            st.write(t.answer)
            if t.tools_called:
                st.caption("호출한 도구: " + ", ".join(t.tools_called))

    question = st.chat_input("예: 내 5K 추정 기록은?")
    if question:
        st.chat_message("user").write(question)
        with st.chat_message("assistant"), st.spinner("답변을 만드는 중..."):
            turn = asyncio.run(graph.chat_turn(deps.agent(analytics), question))
        turns.append(turn)
        st.rerun()


def main() -> None:
    setup_logging()
    st.set_page_config(page_title="Garmin 러닝 능력 분석", layout="wide")
    st.title("Garmin 러닝 능력 분석")

    deps: Deps = st.session_state.setdefault("deps", Deps())
    view = load_view(deps)

    show_staleness(view, deps.snapshot)
    show_sync(deps)
    show_current(view.analytics)
    show_tables(view.analytics)
    show_charts(view)
    show_report(deps, view.analytics)
    show_chat(deps, view.analytics)


main()
