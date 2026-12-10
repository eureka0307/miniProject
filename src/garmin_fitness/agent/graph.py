"""LangGraph 에이전트 (DESIGN.md 7장).

- 모델: ChatBedrockConverse, temperature 0
- 도구: langchain-mcp-adapters로 vendor MCP 도구를 불러옵니다.
- 도구 가드 (프롬프트와 별개로 동작하는 이중 방어, AC4)
  1. 등록 단계: `ALLOWED_TOOLS`로 거른 도구만 에이전트에 넘깁니다(`filter_tools`).
  2. 실행 단계: `ToolGuardMiddleware`가 도구를 실행하기 직전에 이름을 다시 확인합니다.
     목록 밖이면 실행하지 않고 오류 ToolMessage를 돌려줍니다.
- 응답 정리: 같은 미들웨어가 도구 응답에서 신원 필드를 지운 뒤 모델에 넘깁니다(`sanitize.py`).
- MCP 도구는 세션 없이 불러오므로, 도구를 부를 때마다 vendor 서버를 새로 띄웁니다.
"""

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Sequence

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ToolCallRequest
from langchain_aws import ChatBedrockConverse
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from garmin_fitness import config
from garmin_fitness.agent.prompts import REPORT_REQUEST, system_prompt
from garmin_fitness.enrich import enrich_content
from garmin_fitness.sanitize import sanitize_content

BLOCKED_TOOL_MESSAGE = "허용되지 않은 도구라 실행하지 않았습니다: {name}"


@dataclass
class ChatTurn:
    """채팅 한 번: 질문, 답변, 에이전트가 부른 도구 이름(순서대로)."""

    question: str
    answer: str
    tools_called: list[str] = field(default_factory=list)


def make_model() -> BaseChatModel:
    """Bedrock Claude. 자격 증명은 load_env()가 올린 환경 변수에서 boto3가 읽습니다."""
    config.load_env()
    return ChatBedrockConverse(
        model=config.bedrock_model_id(),
        region_name=config.bedrock_region(),
        temperature=config.BEDROCK_TEMPERATURE,
    )


def filter_tools(tools: Sequence[BaseTool]) -> list[BaseTool]:
    """ALLOWED_TOOLS에 있는 도구만 남깁니다. 쓰기 도구는 여기서 빠집니다."""
    return [t for t in tools if t.name in config.ALLOWED_TOOLS]


async def load_tools() -> list[BaseTool]:
    """vendor MCP 도구를 불러와 허용된 것만 돌려줍니다."""
    params = config.vendor_server_params()
    client = MultiServerMCPClient(
        {"garmin": {"transport": "stdio", "command": params["command"], "args": params["args"]}}
    )
    return filter_tools(await client.get_tools())


def is_allowed(request: ToolCallRequest) -> bool:
    """모델이 요청한 이름과 실제로 실행될 도구의 이름이 둘 다 ALLOWED_TOOLS에 있어야 합니다."""
    if request.tool_call["name"] not in config.ALLOWED_TOOLS:
        return False
    return request.tool is None or request.tool.name in config.ALLOWED_TOOLS


def blocked_message(request: ToolCallRequest) -> ToolMessage:
    name = request.tool_call["name"]
    return ToolMessage(
        content=BLOCKED_TOOL_MESSAGE.format(name=name),
        name=name,
        tool_call_id=request.tool_call["id"],
        status="error",
    )


def sanitized(result: Any) -> Any:
    """ToolMessage면 content를 보강하고(enrich.py) 신원 필드를 지우며, artifact(구조화 원문)는 버립니다."""
    if isinstance(result, ToolMessage):
        content = enrich_content(result.name or "", result.content)
        return result.model_copy(update={"content": sanitize_content(content), "artifact": None})
    return result


class ToolGuardMiddleware(AgentMiddleware):
    """실행 단계 가드와 응답 정리. 에이전트 미들웨어 목록의 맨 앞(가장 바깥)에 둡니다."""

    def wrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Any]
    ) -> Any:
        if not is_allowed(request):
            return blocked_message(request)
        return sanitized(handler(request))

    async def awrap_tool_call(
        self, request: ToolCallRequest, handler: Callable[[ToolCallRequest], Awaitable[Any]]
    ) -> Any:
        if not is_allowed(request):
            return blocked_message(request)
        return sanitized(await handler(request))


def build_agent(analytics: dict, tools: Sequence[BaseTool], model: BaseChatModel | None = None):
    """analytics_json을 시스템 프롬프트에 넣은 ReAct 에이전트. 두 단계 도구 가드를 겁니다."""
    return create_agent(
        model or make_model(),
        tools=filter_tools(tools),
        system_prompt=system_prompt(analytics),
        middleware=[ToolGuardMiddleware()],
    )


def text_of(message: BaseMessage) -> str:
    """ChatBedrockConverse는 content를 블록 리스트로 주기도 하므로 텍스트만 모읍니다."""
    content = message.content
    if isinstance(content, list):
        return "".join(
            b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
        )
    return str(content)


def tools_called(messages: Sequence[BaseMessage]) -> list[str]:
    return [
        call["name"]
        for m in messages
        if isinstance(m, AIMessage)
        for call in (m.tool_calls or [])
    ]


async def chat_turn(agent: Any, question: str) -> ChatTurn:
    """질문 하나를 에이전트에 보내고 답변과 부른 도구를 돌려줍니다. 대화 기록은 넘기지 않습니다."""
    result = await agent.ainvoke({"messages": [("user", question)]})
    messages = result["messages"]
    return ChatTurn(question=question, answer=text_of(messages[-1]), tools_called=tools_called(messages))


async def make_report(agent: Any) -> ChatTurn:
    """같은 에이전트에 고정 리포트 요청(REPORT_REQUEST)을 넣어 해석 리포트를 만듭니다."""
    return await chat_turn(agent, REPORT_REQUEST)
