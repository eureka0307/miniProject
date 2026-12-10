"""스냅샷 기반 가짜 MCP 도구 (Task 10, SERVICE.md 4장 '스냅샷 스텁 매칭').

평가 중에는 vendor 대신 이 스텁이 도구가 됩니다. 네트워크를 쓰지 않습니다.

- 도구 정의: `eval/snapshot/tools.json`(이름, 설명, 인자 스키마). 모델은 실제와 같은 도구 목록을 봅니다.
- 응답: `responses/calls.json`에서 `keys.snapshot_key(도구, 인자)`로 찾습니다. 녹화와 같은 키 함수입니다.
- 녹화에 없는 호출: 'not recorded' 오류를 에이전트에 돌려주고 계속 진행합니다.
  호출마다 `StubCall`(stub_call)로 기록하고, 누락은 점수와 별도로 경고로 보고합니다.
- 녹화 때 오류였던 호출: 그 오류를 그대로 돌려줍니다.
- 결과 모양은 langchain-mcp-adapters 도구와 같습니다(텍스트 블록 + structured_content artifact).

`HistoryClient`는 `responses/history/`를 날짜로 찾아 주는 가짜 MCP 클라이언트입니다.
`sync.sync_all`에 넘겨 앱과 같은 경로(검사 → 캐시 → analytics)로 analytics_json을 만듭니다.
"""

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from langchain_core.tools import StructuredTool, ToolException

from keys import normalize_args, snapshot_key

NOT_RECORDED = "not recorded: 스냅샷에 녹화되지 않은 호출입니다 ({key})"


@dataclass
class StubCall:
    """평가 중 에이전트의 도구 호출 하나 (SERVICE.md 데이터 모델 `stub_call`)."""

    tool: str
    args: dict
    key: str
    matched: bool


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


class SnapshotStub:
    def __init__(self, snapshot_dir: Path | str):
        snapshot_dir = Path(snapshot_dir)
        self.tool_defs: list[dict] = _read_json(snapshot_dir / "tools.json")
        self.recorded: dict[str, dict] = _read_json(snapshot_dir / "responses" / "calls.json")
        self.calls: list[StubCall] = []

    # ---- 매칭 ----

    def call(self, tool: str, args: dict | None) -> Any:
        """녹화된 응답을 돌려줍니다. 없거나 녹화 때 오류였으면 ToolException을 냅니다."""
        args = dict(args or {})
        key = snapshot_key(tool, args)
        entry = self.recorded.get(key)
        self.calls.append(StubCall(tool, normalize_args(args), key, entry is not None))
        if entry is None:
            raise ToolException(NOT_RECORDED.format(key=key))
        if "error" in entry:
            raise ToolException(str(entry["error"]))
        return entry.get("response")

    def missing(self) -> list[StubCall]:
        """녹화에 없던 호출(누락 경고 대상)."""
        return [c for c in self.calls if not c.matched]

    def take_calls(self) -> list[dict]:
        """지금까지의 호출 기록을 돌려주고 비웁니다. 문항마다 부릅니다."""
        out = [asdict(c) for c in self.calls]
        self.calls = []
        return out

    # ---- langchain 도구 ----

    def _tool(self, spec: dict) -> StructuredTool:
        name = spec["name"]

        async def run(**kwargs: Any) -> tuple[list[dict], dict]:
            response = self.call(name, kwargs)
            text = json.dumps(response, ensure_ascii=False)
            return [{"type": "text", "text": text}], {"structured_content": response}

        return StructuredTool(
            name=name,
            description=spec.get("description") or name,
            args_schema=spec.get("inputSchema") or {"type": "object", "properties": {}},
            coroutine=run,
            response_format="content_and_artifact",
            handle_tool_error=True,  # 'not recorded' 등은 오류 메시지로 모델에 돌려주고 계속 진행
        )

    def tools(self) -> list[StructuredTool]:
        return [self._tool(spec) for spec in self.tool_defs]


class HistoryClient:
    """`responses/history/`로 동기화 도구 호출에 답하는 가짜 MCP 클라이언트(sync.ToolClient)."""

    def __init__(self, snapshot_dir: Path | str):
        self.dir = Path(snapshot_dir) / "responses" / "history"

    async def call_tool(self, name: str, args: dict | None = None) -> Any:
        data = _read_json(self.dir / f"{name}.json")
        day = (args or {}).get("date")
        if day is None:  # get_race_predictions: 날짜 없이 1건
            return data
        return data.get(day)
