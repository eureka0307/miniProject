"""캐시(data/fitness.sqlite)로 analytics_json을 만들어 출력합니다.

사용: .venv/Scripts/python scripts/print_analytics.py [--snapshot YYYY-MM-DD]
캐시만 읽고 네트워크는 쓰지 않습니다.
"""

import argparse
import json
from datetime import date

from garmin_fitness import cache, config
from garmin_fitness.analytics import analyze, weekly


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--snapshot", type=date.fromisoformat, default=config.snapshot_date())
    args = p.parse_args()

    conn = cache.connect()
    obs = {m: cache.get_observations(conn, m) for m in analyze.METRICS}
    race = cache.get_latest_race_prediction(conn)
    conn.close()

    snap = args.snapshot
    print(f"window: {config.window_start(snap)} ~ {snap}")
    for m, rows in obs.items():
        c = weekly.counts(rows, snap)
        print(f"{m}: {sum(c.values())} obs, weekly counts {list(c.values())}")
    print(json.dumps(analyze.build_analytics(obs, snap, race), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
