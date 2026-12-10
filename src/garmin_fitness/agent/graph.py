"""LangGraph 에이전트 (DESIGN.md 7장).

- 모델: ChatBedrockConverse, temperature 0
- 도구: langchain-mcp-adapters로 vendor MCP 도구를 불러온 뒤 `ALLOWED_TOOLS`로 거른 것만 등록
  (등록 단계 가드). 실행 직전 이름 재확인 가드와 응답 정리(sanitize)는 Task 7에서 더합니다.
- MCP 도구는 세션 없이 불러오므로, 도구를 부를 때마다 vendor 서버를 새로 띄웁니다.
"""

from dataclasses import dataclass, field
from typing import Any, Sequence

from langchain.agents import create_agent
from langchain_aws import ChatBedrockConverse
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.tools import BaseTool
from langchain_mcp_adapters.client import MultiServerMCPClient

from garmin_fitness import config
from garmin_fitness.agent.prompts import system_prompt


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


def build_agent(analytics: dict, tools: Sequence[BaseTool], model: BaseChatModel | None = None):
    """analytics_json을 시스템 프롬프트에 넣은 ReAct 에이전트."""
    return create_agent(
        model or make_model(),
        tools=filter_tools(tools),
        system_prompt=system_prompt(analytics),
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
