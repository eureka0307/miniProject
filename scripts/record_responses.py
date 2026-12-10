"""동기화 테스트용 MCP 응답을 실제 계정으로 녹화합니다 (Task 5, 1단계).

실행: .venv/Scripts/python scripts/record_responses.py YYYY-MM-DD [일수]

- 기준 날짜(포함)부터 거꾸로 [일수]일(기본 91 = 12주 + 1주) 동안,
  지표 도구 5개를 날짜마다 1번씩 부르고 get_race_predictions를 1번 부릅니다.
- 원문은 git에서 제외된 `data/recordings/<기준 날짜>/`에만 저장합니다.
  커밋할 픽스처는 `scripts/build_fixtures.py`가 필요한 필드만 골라 만듭니다.
- 응답 값은 화면에 출력하지 않습니다(진행 상황만 출력).
- 이미 받은 파일은 건너뛰므로, 중간에 멈추면 같은 명령으로 이어서 받습니다.
"""

import asyncio
import json
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from garmin_fitness import mcp_client  # noqa: E402
from garmin_fitness.config import PROJECT_ROOT  # noqa: E402
from garmin_fitness.sync import METRIC_TOOLS, RACE_TOOL  # noqa: E402


async def main() -> int:
    end = date.fromisoformat(sys.argv[1])
    days = int(sys.argv[2]) if len(sys.argv) > 2 else 91
    out_dir = PROJECT_ROOT / "data" / "recordings" / end.isoformat()

    async with mcp_client.connect() as client:
        race_file = out_dir / RACE_TOOL / "current.json"
        if not race_file.exists():
            race_file.parent.mkdir(parents=True, exist_ok=True)
            data = await client.call_tool(RACE_TOOL, {})
            race_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        for tool in METRIC_TOOLS.values():
            (out_dir / tool).mkdir(parents=True, exist_ok=True)
            fetched = 0
            for i in range(days):
                day = end - timedelta(days=i)
                path = out_dir / tool / f"{day.isoformat()}.json"
                if path.exists():
                    continue
                data = await client.call_tool(tool, {"date": day.isoformat()})
                path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
                fetched += 1
            print(f"{tool}: 새로 받은 날 {fetched}일", flush=True)
    print(f"저장 위치: {out_dir.relative_to(PROJECT_ROOT).as_posix()}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
