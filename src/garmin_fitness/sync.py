"""증분 동기화 (DESIGN.md 5장) — AC1.

지표마다 다음 순서로 진행합니다.
1. 가져올 범위: max(창 시작일, last_synced_date) ~ snapshot_date.
   마지막 동기화 날짜는 다시 포함합니다(덮어쓰기라 중복 없음).
2. 그 범위의 응답을 모두 받은 뒤 schemas로 검사합니다.
3. 하나라도 검사에 실패하면(또는 도구가 오류를 돌려주면) 그 지표는 아무것도 쓰지 않습니다.
   sync_errors에 요약만 남기고 다음 지표로 넘어갑니다. sync_state도 그대로입니다.
4. 통과하면 트랜잭션 하나에서 observations upsert, 창 시작일보다 오래된 행 삭제,
   sync_state 갱신을 하고 커밋합니다. 커밋 전에 멈추면 모두 롤백됩니다.

레이스 예측(get_race_predictions)은 지표가 끝난 뒤 1번 불러 snapshot_date로 저장합니다.
시간 제한과 재시도는 없습니다(DESIGN.md 5장, 감수하는 위험).
"""

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from garmin_fitness import cache, mcp_client, schemas
from garmin_fitness.config import CACHE_PATH, snapshot_date, window_start

# 지표 → 하루 값을 주는 도구 (SERVICE.md 4장 표)
METRIC_TOOLS: dict[str, str] = {
    "vo2max": "get_vo2max_and_fitness",
    "hrv": "get_hrv_data",
    "sleep": "get_sleep_data",
    "resting_hr": "get_heart_rate_data",
    "body_battery": "get_daily_wellness",
}
RACE_TOOL = "get_race_predictions"


class ToolClient(Protocol):
    async def call_tool(self, name: str, args: dict | None = None) -> Any: ...


@dataclass
class MetricResult:
    metric: str
    start: date
    end: date
    days_requested: int
    rows_written: int
    rows_deleted: int = 0
    error: str | None = None  # 실패 이유 요약. None이면 성공

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass
class SyncResult:
    metrics: list[MetricResult]
    race_prediction_error: str | None = None

    @property
    def ok(self) -> bool:
        return self.race_prediction_error is None and all(m.ok for m in self.metrics)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def fetch_range(snapshot: date, last_synced: date | None) -> tuple[date, date]:
    start = window_start(snapshot)
    if last_synced is not None and last_synced > start:
        start = last_synced
    return start, snapshot


def _record_error(conn, tool: str, reason: str) -> None:
    with conn:
        cache.add_sync_error(conn, _now(), tool, reason)


async def sync_metric(client: ToolClient, conn, metric: str, snapshot: date) -> MetricResult:
    tool = METRIC_TOOLS[metric]
    extract = schemas.EXTRACTORS[metric]
    start, end = fetch_range(snapshot, cache.get_last_synced_date(conn, metric))
    days = (end - start).days + 1

    rows: list[tuple[date, float]] = []
    try:
        responses = []
        for i in range(days):
            day = start + timedelta(days=i)
            responses.append((day, await client.call_tool(tool, {"date": day.isoformat()})))
        # 모두 받은 뒤 검사합니다. 하나라도 실패하면 아무것도 쓰지 않습니다.
        for day, data in responses:
            try:
                value = extract(data, day)
            except schemas.SchemaError as e:
                raise schemas.SchemaError(f"{day.isoformat()} {e}") from None
            if value is not None:
                rows.append((day, value))
    except (schemas.SchemaError, mcp_client.ToolCallError) as e:
        reason = f"{type(e).__name__}: {e}"
        _record_error(conn, tool, reason)
        return MetricResult(metric, start, end, days, 0, error=reason)

    # 한 지표는 트랜잭션 하나로 씁니다. 커밋 전에 멈추면 sync_state도 그대로입니다.
    with conn:
        cache.upsert_observations(conn, metric, rows, tool)
        deleted = cache.delete_before(conn, metric, window_start(snapshot))
        cache.set_sync_state(conn, metric, end, _now())
    return MetricResult(metric, start, end, days, len(rows), deleted)


async def sync_race_predictions(client: ToolClient, conn, snapshot: date) -> str | None:
    """레이스 예측 1건을 저장합니다. 실패하면 이유를 돌려줍니다(캐시는 그대로)."""
    try:
        payload = schemas.parse_race_predictions(await client.call_tool(RACE_TOOL, {}))
    except (schemas.SchemaError, mcp_client.ToolCallError) as e:
        reason = f"{type(e).__name__}: {e}"
        _record_error(conn, RACE_TOOL, reason)
        return reason
    with conn:
        cache.save_race_prediction(conn, snapshot, payload)
    return None


async def sync_all(
    client: ToolClient,
    conn,
    snapshot: date,
    metrics: tuple[str, ...] = tuple(METRIC_TOOLS),
) -> SyncResult:
    """열린 클라이언트와 캐시로 동기화합니다. 테스트는 녹화 응답 클라이언트를 넘깁니다."""
    results = [await sync_metric(client, conn, m, snapshot) for m in metrics]
    race_error = await sync_race_predictions(client, conn, snapshot)
    return SyncResult(results, race_error)


async def run_async(
    snapshot: date | None = None,
    cache_path: Path | str = CACHE_PATH,
    metrics: tuple[str, ...] = tuple(METRIC_TOOLS),
) -> SyncResult:
    snapshot = snapshot or snapshot_date()
    conn = cache.connect(cache_path)
    try:
        async with mcp_client.connect() as client:
            return await sync_all(client, conn, snapshot, metrics)
    finally:
        conn.close()


def run(**kwargs) -> SyncResult:
    """동기화를 1회 실행합니다. 대시보드 [동기화] 버튼이 이 함수를 부릅니다."""
    return asyncio.run(run_async(**kwargs))
