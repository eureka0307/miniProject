"""vendor MCP 서버의 도구 목록을 출력합니다 (Task 1 확인용).

실행: .venv/Scripts/python scripts/list_tools.py

- vendor 서버를 stdio로 띄워 도구 이름만 받아 옵니다. Garmin API는 부르지 않습니다.
- 쓰기 도구(create_running_workout)를 뺀 목록을 ALLOWED_TOOLS 후보로 출력합니다.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from garmin_fitness.config import WRITE_TOOLS, vendor_server_params  # noqa: E402


async def main() -> int:
    params = StdioServerParameters(**vendor_server_params())
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools

    names = sorted(t.name for t in tools)
    read_only = [n for n in names if n not in WRITE_TOOLS]
    excluded = [n for n in names if n in WRITE_TOOLS]

    print(f"vendor 도구 전체: {len(names)}개")
    print(f"제외한 쓰기 도구: {excluded}")
    print(f"ALLOWED_TOOLS 후보 (읽기 전용 {len(read_only)}개):")
    for n in read_only:
        print(f"  - {n}")

    # 확인: 후보 목록에 쓰기 도구가 없어야 함
    assert not WRITE_TOOLS & set(read_only), "쓰기 도구가 후보에 섞여 있습니다"
    print("확인: create_running_workout 미포함 OK")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
