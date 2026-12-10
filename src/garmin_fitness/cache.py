"""SQLite 캐시 접근 (DESIGN.md 4장).

- observations: 지표별 하루 값. (metric, obs_date)가 기본 키라 다시 받아도 덮어씁니다.
- sync_state: 지표별로 커밋에 성공한 마지막 날짜.
- race_predictions: Garmin 레이스 예측(비교용). 동기화한 날마다 1건.
- sync_errors: 스키마 검사 실패 요약. 응답 원문은 저장하지 않습니다.

이 모듈의 쓰기 함수는 커밋하지 않습니다. 트랜잭션 경계는 sync.py가 정합니다.
"""

import json
import sqlite3
from datetime import date
from pathlib import Path

from garmin_fitness.config import CACHE_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS observations (
  metric      TEXT NOT NULL,
  obs_date    TEXT NOT NULL,
  value       REAL NOT NULL,
  source_tool TEXT NOT NULL,
  PRIMARY KEY (metric, obs_date)
);

CREATE TABLE IF NOT EXISTS sync_state (
  metric           TEXT PRIMARY KEY,
  last_synced_date TEXT NOT NULL,
  synced_at        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS race_predictions (
  captured_date TEXT PRIMARY KEY,
  payload_json  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sync_errors (
  occurred_at TEXT NOT NULL,
  tool        TEXT NOT NULL,
  reason      TEXT NOT NULL
);
"""


def connect(path: Path | str = CACHE_PATH) -> sqlite3.Connection:
    """캐시를 열고 테이블이 없으면 만듭니다."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.executescript(SCHEMA)
    return conn


def upsert_observations(
    conn: sqlite3.Connection, metric: str, rows: list[tuple[date, float]], source_tool: str
) -> None:
    """(날짜, 값) 목록을 덮어쓰기로 저장합니다. 같은 날을 다시 받아도 중복되지 않습니다."""
    conn.executemany(
        "INSERT INTO observations (metric, obs_date, value, source_tool) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (metric, obs_date) DO UPDATE SET "
        "value = excluded.value, source_tool = excluded.source_tool",
        [(metric, d.isoformat(), float(v), source_tool) for d, v in rows],
    )


def get_last_synced_date(conn: sqlite3.Connection, metric: str) -> date | None:
    row = conn.execute(
        "SELECT last_synced_date FROM sync_state WHERE metric = ?", (metric,)
    ).fetchone()
    return date.fromisoformat(row[0]) if row else None


def set_sync_state(
    conn: sqlite3.Connection, metric: str, last_synced_date: date, synced_at: str
) -> None:
    conn.execute(
        "INSERT INTO sync_state (metric, last_synced_date, synced_at) VALUES (?, ?, ?) "
        "ON CONFLICT (metric) DO UPDATE SET "
        "last_synced_date = excluded.last_synced_date, synced_at = excluded.synced_at",
        (metric, last_synced_date.isoformat(), synced_at),
    )


def get_last_sync_date(conn: sqlite3.Connection) -> date | None:
    """마지막으로 성공한 동기화 날짜: 지표들의 synced_at 날짜 중 가장 늦은 것.

    오래된 데이터 표시 기준입니다(사용자 확정, 2026-12-10). 기록이 없으면 None.
    """
    row = conn.execute("SELECT MAX(synced_at) FROM sync_state").fetchone()
    return date.fromisoformat(row[0][:10]) if row and row[0] else None


def get_observations(conn: sqlite3.Connection, metric: str) -> list[tuple[date, float]]:
    """한 지표의 관측값을 날짜 순으로 돌려줍니다."""
    rows = conn.execute(
        "SELECT obs_date, value FROM observations WHERE metric = ? ORDER BY obs_date",
        (metric,),
    ).fetchall()
    return [(date.fromisoformat(d), v) for d, v in rows]


def delete_before(conn: sqlite3.Connection, metric: str, start: date) -> int:
    """창 시작일보다 오래된 행을 지웁니다. 지운 행 수를 돌려줍니다."""
    cur = conn.execute(
        "DELETE FROM observations WHERE metric = ? AND obs_date < ?", (metric, start.isoformat())
    )
    return cur.rowcount


def save_race_prediction(conn: sqlite3.Connection, captured_date: date, payload: dict) -> None:
    """그날의 레이스 예측 1건을 덮어쓰기로 저장합니다."""
    conn.execute(
        "INSERT INTO race_predictions (captured_date, payload_json) VALUES (?, ?) "
        "ON CONFLICT (captured_date) DO UPDATE SET payload_json = excluded.payload_json",
        (captured_date.isoformat(), json.dumps(payload, ensure_ascii=False, sort_keys=True)),
    )


def get_latest_race_prediction(conn: sqlite3.Connection) -> tuple[date, dict] | None:
    """가장 최근에 저장한 레이스 예측. 없으면 None."""
    row = conn.execute(
        "SELECT captured_date, payload_json FROM race_predictions "
        "ORDER BY captured_date DESC LIMIT 1"
    ).fetchone()
    return (date.fromisoformat(row[0]), json.loads(row[1])) if row else None


def add_sync_error(conn: sqlite3.Connection, occurred_at: str, tool: str, reason: str) -> None:
    conn.execute(
        "INSERT INTO sync_errors (occurred_at, tool, reason) VALUES (?, ?, ?)",
        (occurred_at, tool, reason),
    )
