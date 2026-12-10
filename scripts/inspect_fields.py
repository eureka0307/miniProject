"""지표 도구 응답의 필드 구조를 출력합니다 (Task 1 확인용).

실행: .venv/Scripts/python scripts/inspect_fields.py [YYYY-MM-DD]

- 날짜를 주지 않으면 어제 날짜로 지표 도구 6개를 1회씩 부릅니다.
- **키 경로와 타입만** 출력하고 값은 출력하지 않습니다.
  이름·이메일·ID 같은 신원 정보가 화면이나 로그에 남지 않게 하기 위해서입니다.
- 리스트는 길이와 첫 원소의 구조만 보여 줍니다.
"""

import asyncio
import json
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from garmin_fitness.config import vendor_server_params  # noqa: E402

MAX_DEPTH = 5

# (지표, 도구, 날짜 인자를 넘기는지)
TARGETS = [
    ("vo2max", "get_vo2max_and_fitness", True),
    ("hrv", "get_hrv_data", True),
    ("sleep", "get_sleep_data", True),
    ("resting_hr", "get_heart_rate_data", True),
    ("body_battery", "get_daily_wellness", True),
    ("race_predictions(비교용)", "get_race_predictions", False),
]


def describe(data, path="", depth=0, out=None):
    """값 없이 '키 경로: 타입'만 모읍니다."""
    if out is None:
        out = []
    if depth > MAX_DEPTH:
        out.append(f"{path or '$'}: ... (깊이 제한)")
        return out
    if isinstance(data, dict):
        out.append(f"{path or '$'}: dict({len(data)})")
        for k, v in data.items():
            describe(v, f"{path}.{k}" if path else k, depth + 1, out)
    elif isinstance(data, list):
        out.append(f"{path or '$'}: list({len(data)})")
        if data:
            describe(data[0], f"{path}[0]", depth + 1, out)
    else:
        out.append(f"{path or '$'}: {type(data).__name__}")
    return out


def parse_result(result):
    """MCP 도구 결과에서 JSON 본문을 꺼냅니다."""
    if result.isError:
        return {"__error__": "도구가 오류를 돌려줌"}
    texts = [c.text for c in result.content if getattr(c, "type", "") == "text"]
    if not texts:
        return None
    try:
        return json.loads(texts[0])
    except json.JSONDecodeError:
        return {"__text__": "JSON 아님"}


async def main() -> int:
    day = sys.argv[1] if len(sys.argv) > 1 else (date.today() - timedelta(days=1)).isoformat()
    print(f"조회 날짜: {day}\n")

    params = StdioServerParameters(**vendor_server_params())
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            for metric, tool, with_date in TARGETS:
                args = {"date": day} if with_date else {}
                result = await session.call_tool(tool, args)
                data = parse_result(result)
                print(f"===== {metric} ← {tool}({', '.join(args)}) =====")
                for line in describe(data):
                    print("  " + line)
                print()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
