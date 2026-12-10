"""증분 동기화 (DESIGN.md 5장) — Task 2 최소 버전: vo2max만.

가져올 범위: max(창 시작일, last_synced_date) ~ snapshot_date.
마지막 동기화 날짜는 다시 포함합니다(덮어쓰기라 중복 없음).

Task 5에서 더할 것: 나머지 지표, schemas.py 검사, 12주 밖 행 삭제,
race_predictions, sync_errors.
"""

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from garmin_fitness import cache, mcp_client
from garmin_fitness.config import CACHE_PATH, snapshot_date, window_start


def extract_vo2max(data: Any, requested: date) -> float | None:
    """get_vo2max_and_fitness 응답에서 그날의 VO2max를 꺼냅니다.

    - 값: max_metrics[0].generic.vo2MaxPreciseValue (없으면 vo2MaxValue)
    - 응답의 calendarDate가 요청 날짜와 같을 때만 그날 값으로 인정합니다.
      (VO2max는 매일 갱신되지 않으므로, 다른 날 값이 오면 건너뜁니다.)
    """
    if not isinstance(data, dict):
        return None
    metrics = data.get("max_metrics")
    if not isinstance(metrics, list) or not metrics:
        return None
    first = metrics[0]
    generic = first.get("generic") if isinstance(first, dict) else None
    if not isinstance(generic, dict):
        return None
    if generic.get("calendarDate") != requested.isoformat():
        return None
    value = generic.get("vo2MaxPreciseValue")
    if value is None:
        value = generic.get("vo2MaxValue")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


# 지표 → (도구, 하루 값 추출 함수)
METRICS: dict[str, tuple[str, Callable[[Any, date], float | None]]] = {
    "vo2max": ("get_vo2max_and_fitness", extract_vo2max),
}


@dataclass
class MetricResult:
    metric: str
    start: date
    end: date
    days_requested: int
    rows_written: int


def fetch_range(snapshot: date, last_synced: date | None) -> tuple[date, date]:
    start = window_start(snapshot)
    if last_synced is not None and last_synced > start:
        start = last_synced
    return start, snapshot


async def sync_metric(client, conn, metric: str, snapshot: date) -> MetricResult:
    tool, extract = METRICS[metric]
    start, end = fetch_range(snapshot, cache.get_last_synced_date(conn, metric))

    rows: list[tuple[date, float]] = []
    day = start
    days = 0
    while day <= end:
        data = await client.call_tool(tool, {"date": day.isoformat()})
        value = extract(data, day)
        if value is not None:
            rows.append((day, value))
        days += 1
        day += timedelta(days=1)

    # 한 지표는 트랜잭션 하나로 씁니다. 커밋 전에 멈추면 sync_state도 그대로입니다.
    with conn:
        cache.upsert_observations(conn, metric, rows, tool)
        cache.set_sync_state(conn, metric, end, datetime.now().isoformat(timespec="seconds"))

    return MetricResult(metric, start, end, days, len(rows))


async def run_async(
    snapshot: date | None = None,
    cache_path: Path | str = CACHE_PATH,
    metrics: tuple[str, ...] = tuple(METRICS),
) -> list[MetricResult]:
    snapshot = snapshot or snapshot_date()
    conn = cache.connect(cache_path)
    try:
        async with mcp_client.connect() as client:
            return [await sync_metric(client, conn, m, snapshot) for m in metrics]
    finally:
        conn.close()


def run(**kwargs) -> list[MetricResult]:
    """동기화를 1회 실행합니다. 대시보드 [동기화] 버튼이 이 함수를 부릅니다."""
    return asyncio.run(run_async(**kwargs))
