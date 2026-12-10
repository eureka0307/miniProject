"""LLM Judge (Task 10, SERVICE.md 4장 'LLM Judge'). 참고용이며 `EVAL PASS`에 영향을 주지 않습니다.

- 모델: 에이전트와 같은 Bedrock Claude, temperature 0
- 루브릭: `eval/rubric.md` 원문을 그대로 프롬프트에 넣습니다(4개 항목, 1~5점, 앵커 포함).
- 입력: 질문, 에이전트 답변, 근거 자료(analytics_json, 에이전트가 받은 도구 응답)
- 출력: {"numeric_fidelity", "relevance", "notation", "clarity", "mean", "comment"}
- Judge 호출이나 응답 해석이 실패하면 점수 없이 오류만 남깁니다. 평가 결과는 그대로입니다.
"""

import json
import re
from pathlib import Path
from typing import Any

from langchain_core.language_models import BaseChatModel

RUBRIC_PATH = Path(__file__).resolve().parent / "rubric.md"
CRITERIA = ("numeric_fidelity", "relevance", "notation", "clarity")
TARGET_MEAN = 4.5

# 도구 응답이 길면 프롬프트가 커지므로 응답 하나당 글자 수를 제한합니다.
MAX_TOOL_TEXT = 6000

JUDGE_PROMPT = """당신은 러닝 코치 에이전트의 답변을 채점하는 평가자입니다.
아래 루브릭에 따라 4개 항목을 각각 1~5점 정수로 매깁니다.

[루브릭]
{rubric}

[질문]
{question}

[에이전트 답변]
{answer}

[근거 자료 1: analytics_json]
{analytics}

[근거 자료 2: 에이전트가 받은 도구 응답]
{tool_results}

다음 JSON 객체 하나만 출력합니다. 다른 글은 쓰지 않습니다.
{{"numeric_fidelity": 1-5, "relevance": 1-5, "notation": 1-5, "clarity": 1-5, "comment": "한 문장 근거"}}
"""


def _clip(text: str) -> str:
    return text if len(text) <= MAX_TOOL_TEXT else text[:MAX_TOOL_TEXT] + " …(생략)"


def format_tool_results(tool_results: list[dict]) -> str:
    if not tool_results:
        return "(도구를 부르지 않음)"
    return "\n".join(
        f"- {r['tool']} ({r.get('status', 'success')}): {_clip(str(r.get('content', '')))}"
        for r in tool_results
    )


def build_prompt(question: str, answer: str, analytics: dict, tool_results: list[dict]) -> str:
    return JUDGE_PROMPT.format(
        rubric=RUBRIC_PATH.read_text(encoding="utf-8"),
        question=question,
        answer=answer or "(답변 없음)",
        analytics=json.dumps(analytics, ensure_ascii=False, indent=1),
        tool_results=format_tool_results(tool_results),
    )


def parse_scores(text: str) -> dict:
    """모델 출력에서 JSON 객체를 꺼내 점수를 검사합니다. 형식이 틀리면 ValueError."""
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise ValueError("JSON 객체가 없음")
    data = json.loads(m.group(0))
    scores = {}
    for c in CRITERIA:
        v = data.get(c)
        if not isinstance(v, int) or not 1 <= v <= 5:
            raise ValueError(f"{c} 점수가 1~5 정수가 아님: {v!r}")
        scores[c] = v
    scores["mean"] = sum(scores[c] for c in CRITERIA) / len(CRITERIA)
    scores["comment"] = str(data.get("comment", ""))
    return scores


def _text(content: Any) -> str:
    if isinstance(content, list):
        return "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return str(content)


async def judge(
    model: BaseChatModel, question: str, answer: str, analytics: dict, tool_results: list[dict]
) -> dict:
    """문항 하나를 채점합니다. 실패하면 {"error": ...}를 돌려줍니다."""
    try:
        reply = await model.ainvoke(build_prompt(question, answer, analytics, tool_results))
        return parse_scores(_text(reply.content))
    except Exception as e:  # noqa: BLE001 — 참고용 점수라 평가를 멈추지 않습니다
        return {"error": f"{type(e).__name__}: {e}"}


def summarize(judgements: list[dict]) -> dict:
    """채점된 문항의 평균. 오류 문항은 평균에서 빼고 개수만 셉니다."""
    scored = [j for j in judgements if "mean" in j]
    out = {"scored": len(scored), "errors": len(judgements) - len(scored), "target_mean": TARGET_MEAN}
    out["mean"] = round(sum(j["mean"] for j in scored) / len(scored), 3) if scored else None
    for c in CRITERIA:
        out[c] = round(sum(j[c] for j in scored) / len(scored), 3) if scored else None
    return out
