"""에이전트 테스트용 가짜 객체. Bedrock과 vendor MCP 서버를 부르지 않습니다.

- `ScriptedModel`: 미리 정한 AIMessage를 차례로 돌려주고, 모델에 들어간 메시지를 모두 기록합니다.
- `mcp_tool`: langchain-mcp-adapters가 만드는 도구와 같은 모양(content 블록 + artifact)의 가짜 도구.
  실행되면 `executed`에 이름을 남깁니다.
"""

import json
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import StructuredTool

from garmin_fitness import config

# vendor 도구 24개 (Task 1 확인, 커밋 bead78a): 읽기 전용 23개 + 쓰기 도구 1개
VENDOR_TOOL_NAMES = sorted(config.ALLOWED_TOOLS | config.WRITE_TOOLS)


class ScriptedModel(BaseChatModel):
    """정해진 응답을 순서대로 내는 가짜 채팅 모델."""

    responses: list[AIMessage]
    seen: list[list[BaseMessage]] = []
    bound_tool_names: list[list[str]] = []

    @property
    def _llm_type(self) -> str:
        return "scripted-fake"

    def bind_tools(self, tools: Any, **kwargs: Any) -> "ScriptedModel":
        self.bound_tool_names.append([getattr(t, "name", str(t)) for t in tools])
        return self

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        self.seen.append(list(messages))
        message = self.responses[len(self.seen) - 1]
        return ChatResult(generations=[ChatGeneration(message=message)])

    def seen_text(self) -> str:
        """모델에 들어간 모든 메시지를 한 문자열로 (프롬프트 캡처 검사용)."""
        return "\n".join(
            m.content if isinstance(m.content, str) else json.dumps(m.content, ensure_ascii=False)
            for batch in self.seen
            for m in batch
        )


def scripted(*steps: list[tuple[str, dict]] | str) -> ScriptedModel:
    """steps 원소: 도구 호출 목록 [(이름, 인자), ...] 또는 최종 답변 문자열."""
    responses = []
    for i, step in enumerate(steps):
        if isinstance(step, str):
            responses.append(AIMessage(content=step))
        else:
            calls = [
                {"name": name, "args": args, "id": f"call_{i}_{j}", "type": "tool_call"}
                for j, (name, args) in enumerate(step)
            ]
            responses.append(AIMessage(content="", tool_calls=calls))
    return ScriptedModel(responses=responses, seen=[], bound_tool_names=[])


def mcp_tool(name: str, response: Any, executed: list[str]) -> StructuredTool:
    """MCP 어댑터 도구와 같은 모양의 결과를 돌려주는 가짜 도구."""

    async def run(**kwargs: Any) -> tuple[list[dict], dict]:
        executed.append(name)
        text = json.dumps(response, ensure_ascii=False)
        return [{"type": "text", "text": text}], {"structured_content": response}

    return StructuredTool(
        name=name,
        description=f"가짜 {name}",
        args_schema={"type": "object", "properties": {}, "additionalProperties": True},
        coroutine=run,
        response_format="content_and_artifact",
    )


def vendor_tools(executed: list[str], responses: dict[str, Any] | None = None) -> list[StructuredTool]:
    """vendor 도구 24개 전부(쓰기 도구 포함)를 가짜로 만듭니다."""
    responses = responses or {}
    return [mcp_tool(n, responses.get(n, {"ok": True}), executed) for n in VENDOR_TOOL_NAMES]


ANALYTICS = {
    "snapshot_date": "2026-12-09",
    "metrics": {"vo2max": {"status": "ok", "current": 50.0}},
}
