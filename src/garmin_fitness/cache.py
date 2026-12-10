"""SQLite 캐시 접근 (DESIGN.md 4장).

Task 2에서는 observations, sync_state 두 테이블만 씁니다.
race_predictions, sync_errors는 Task 5에서 더합니다.
"""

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


def get_observations(conn: sqlite3.Connection, metric: str) -> list[tuple[date, float]]:
    """한 지표의 관측값을 날짜 순으로 돌려줍니다."""
    rows = conn.execute(
        "SELECT obs_date, value FROM observations WHERE metric = ? ORDER BY obs_date",
        (metric,),
    ).fetchall()
    return [(date.fromisoformat(d), v) for d, v in rows]
