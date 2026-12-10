"""vendor Garmin MCP 서버에 연결하고, 허용된 도구만 쓰게 합니다.

- 도구 목록은 `ALLOWED_TOOLS`로 거른 것만 돌려줍니다.
- `call_tool`도 목록에 없는 도구 이름이면 서버에 보내기 전에 막습니다.
  (에이전트 쪽 이중 가드는 `agent/graph.py`의 `filter_tools`와 `ToolGuardMiddleware`가 맡습니다.)
- 도구 응답 원문은 로그로 남기지 않습니다.
"""

import json
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from garmin_fitness.config import ALLOWED_TOOLS, vendor_server_params


class ToolNotAllowedError(RuntimeError):
    """ALLOWED_TOOLS에 없는 도구를 부르려 할 때 냅니다."""


class ToolCallError(RuntimeError):
    """도구가 오류를 돌려주었거나 JSON이 아닌 응답을 돌려줄 때 냅니다."""


def filter_allowed(names: list[str]) -> list[str]:
    """도구 이름 목록에서 허용된 것만 남깁니다."""
    return [n for n in names if n in ALLOWED_TOOLS]


def parse_result(result) -> Any:
    """MCP 도구 결과에서 JSON 본문을 꺼냅니다. 오류 내용은 원문 대신 요약만 씁니다.

    목록을 돌려주는 도구는 FastMCP가 항목마다 텍스트 블록을 하나씩 만들고(빈 목록이면 블록 없음),
    원래 목록은 structuredContent["result"]에 넣습니다. 그래서 그 값을 먼저 씁니다(Task 9에서 확인).
    """
    if result.isError:
        raise ToolCallError("도구가 오류를 돌려줌")
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, dict) and set(structured) == {"result"} and isinstance(structured["result"], list):
        return structured["result"]
    texts = [c.text for c in result.content if getattr(c, "type", "") == "text"]
    if not texts:
        return None
    try:
        return json.loads(texts[0])
    except json.JSONDecodeError as e:
        raise ToolCallError("JSON이 아닌 응답") from e


class GarminMCP:
    """열린 MCP 세션을 감싸 허용된 도구만 부를 수 있게 합니다."""

    def __init__(self, session: ClientSession):
        self._session = session

    async def list_tools(self) -> list[str]:
        tools = (await self._session.list_tools()).tools
        return sorted(filter_allowed([t.name for t in tools]))

    async def call_tool(self, name: str, args: dict | None = None) -> Any:
        if name not in ALLOWED_TOOLS:
            raise ToolNotAllowedError(f"허용되지 않은 도구: {name}")
        result = await self._session.call_tool(name, args or {})
        return parse_result(result)


@asynccontextmanager
async def connect() -> AsyncIterator[GarminMCP]:
    """vendor 서버를 stdio로 띄워 연결합니다. 블록을 나가면 서버도 끝납니다."""
    params = StdioServerParameters(**vendor_server_params())
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield GarminMCP(session)
