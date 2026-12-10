"""Streamlit 대시보드 (Task 4 최소 버전): 현재값 표시와 채팅창 1개.

실행: .venv/Scripts/streamlit run app.py
화면은 SQLite 캐시만으로 그립니다. 채팅은 실제 Bedrock을 부르고, 에이전트가 도구를
고르면 vendor MCP 서버를 띄웁니다.
Task 8에서 더할 것: 해석 리포트, 12주 차트, 상태 표시, 오래된 데이터 표시, [동기화] 버튼.
"""

import asyncio
import json

import streamlit as st

from garmin_fitness import cache, config
from garmin_fitness.logging_setup import setup_logging
from garmin_fitness.agent import graph
from garmin_fitness.analytics import analyze

METRIC_LABELS = {
    "vo2max": "VO2max",
    "hrv": "HRV",
    "sleep": "수면 점수",
    "resting_hr": "안정시 심박",
    "body_battery": "Body Battery",
}


def load_analytics() -> dict:
    """캐시에서 analytics_json을 만듭니다. 네트워크는 쓰지 않습니다."""
    conn = cache.connect()
    try:
        obs = {m: cache.get_observations(conn, m) for m in analyze.METRICS}
        race = cache.get_latest_race_prediction(conn)
    finally:
        conn.close()
    return analyze.build_analytics(obs, config.snapshot_date(), race)


@st.cache_resource(show_spinner="Garmin 도구 목록을 불러오는 중...")
def get_tools():
    return asyncio.run(graph.load_tools())


@st.cache_resource(show_spinner=False)
def get_agent(analytics_key: str):
    return graph.build_agent(json.loads(analytics_key), get_tools())


def show_current(analytics: dict) -> None:
    st.subheader(f"현재값 (기준일 {analytics['snapshot_date']})")
    cols = st.columns(len(analyze.METRICS))
    for col, m in zip(cols, analyze.METRICS):
        item = analytics["metrics"][m]
        value = item.get("current")
        col.metric(METRIC_LABELS[m], "—" if value is None else value)
        if item["status"] != analyze.STATUS_OK:
            col.caption(item["status"])
    vdot = analytics["metrics"]["vo2max"].get("vdot_estimates")
    if vdot:
        cur = vdot["current"]
        st.caption(
            f"VDOT {vdot['label']} 기록 — 5K {cur['5k']} · 10K {cur['10k']} · "
            f"하프 {cur['half']} · 풀 {cur['full']}"
        )


def main() -> None:
    setup_logging()
    st.set_page_config(page_title="Garmin 러닝 능력 분석", layout="wide")
    st.title("Garmin 러닝 능력 분석")

    analytics = load_analytics()
    show_current(analytics)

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
            agent = get_agent(json.dumps(analytics, ensure_ascii=False, sort_keys=True))
            turn = asyncio.run(graph.chat_turn(agent, question))
        turns.append(turn)
        st.rerun()


main()
