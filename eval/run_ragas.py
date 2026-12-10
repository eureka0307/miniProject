"""RAGAS 평가 (SPEC.md 4장 'RAGAS 평가'). 참고 지표이며 `EVAL PASS`에 영향을 주지 않습니다.

실행: .venv/Scripts/python eval/run_ragas.py [--run 1]

- 대상: 라이브 평가 리포트 `eval/out/run_<n>.json`의 20문항 답변을 그대로 씁니다. 에이전트를 다시 돌리지 않습니다.
- 근거(contexts): 에이전트에게 주어진 근거와 같게 만듭니다.
  1. analytics_json (스냅샷으로 만든 값, 시스템 프롬프트에 들어간 원문)
  2. 문항마다 에이전트가 부른 도구의 스냅샷 응답 (리포트의 stub_calls 키로 찾음, sanitize 적용).
     녹화에 없던 호출은 에이전트가 받은 것과 같은 'not recorded' 문구를 넣습니다.
  - 응답 하나가 MAX_CONTEXT_CHARS보다 길면 자릅니다(수면 응답의 시계열 등). 앞부분에 요약 필드가 있습니다.
- 정답(reference): `eval/ragas_references.json`. 스냅샷 원본 응답에서 문항별로 직접 작성했습니다.
- 지표: faithfulness, answer_relevancy, context_precision(정답 기준), context_recall
- 채점 모델: 에이전트와 같은 Bedrock Claude(temperature 0), 임베딩: Bedrock Titan Text Embeddings v2
- 결과: `eval/out/ragas_run_<n>.json`(git 제외)과 `evaluation/ragas_report.md`
"""

import argparse
import asyncio
import json
import math
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
sys.path.insert(0, str(PROJECT / "eval"))

from langchain_aws import BedrockEmbeddings  # noqa: E402
from ragas import EvaluationDataset, evaluate  # noqa: E402
from ragas.embeddings import LangchainEmbeddingsWrapper  # noqa: E402
from ragas.llms import LangchainLLMWrapper  # noqa: E402
from ragas.metrics import (  # noqa: E402
    Faithfulness,
    LLMContextPrecisionWithReference,
    LLMContextRecall,
    ResponseRelevancy,
)
from ragas.run_config import RunConfig  # noqa: E402

import judge  # noqa: E402
import run_eval  # noqa: E402
from garmin_fitness import config  # noqa: E402
from garmin_fitness.agent.graph import make_model  # noqa: E402
from garmin_fitness.enrich import enrich_content  # noqa: E402
from garmin_fitness.sanitize import sanitize_content  # noqa: E402
from stub import NOT_RECORDED  # noqa: E402

SNAPSHOT = PROJECT / "eval" / "snapshot"
REFERENCES = PROJECT / "eval" / "ragas_references.json"
OUT_DIR = PROJECT / "eval" / "out"
REPORT_MD = PROJECT / "evaluation" / "ragas_report.md"
EMBEDDING_MODEL_ID = "amazon.titan-embed-text-v2:0"
MAX_CONTEXT_CHARS = 30000
METRICS = ("faithfulness", "answer_relevancy", "context_precision", "context_recall")
# SERVICE.md 5장 '쓸만하다' 지표 (사용자 확정, 2026-12-10). 참고 지표라 종료 코드에는 반영하지 않습니다.
FAITHFULNESS_TARGET = 0.7


def bedrock_finished(response) -> bool:
    """RAGAS의 기본 판정은 Bedrock Converse의 finish_reason 'end_turn'을 '끝나지 않음'으로 봅니다.

    그래서 모든 채점이 LLMDidNotFinishException으로 실패했습니다(2026-12-10 첫 실행).
    langchain-aws가 넣어 주는 정규화 값(normalized_finish_reason='stop')이나 stopReason으로 판정합니다.
    """
    for gens in response.generations:
        for g in gens:
            meta = getattr(getattr(g, "message", None), "response_metadata", {}) or {}
            reason = meta.get("normalized_finish_reason") or meta.get("stopReason") or meta.get("finish_reason")
            if reason not in ("stop", "end_turn", "stop_sequence"):
                return False
    return True


def clip(text: str) -> str:
    return text if len(text) <= MAX_CONTEXT_CHARS else text[:MAX_CONTEXT_CHARS] + " …(생략)"


def contexts_for(result: dict, analytics: dict, calls: dict) -> list[str]:
    """문항 하나의 근거 목록: analytics_json + 에이전트가 받은 도구 응답."""
    contexts = ["analytics_json: " + json.dumps(analytics, ensure_ascii=False, separators=(",", ":"))]
    for call in result.get("stub_calls", []):
        recorded = calls.get(call["key"])
        if call.get("matched") and recorded is not None:
            response = recorded["response"] if isinstance(recorded, dict) and "response" in recorded else recorded
            body = json.dumps(response, ensure_ascii=False, separators=(",", ":"))
            # 에이전트가 받은 것과 같게: 보강(enrich) → 신원 정리(sanitize)
            text = judge._text(sanitize_content(enrich_content(call["tool"], body)))
        else:
            text = NOT_RECORDED.format(key=call["key"])
        contexts.append(f"{call['tool']} 응답: {clip(text)}")
    return contexts


def build_dataset(report: dict, references: list[dict], analytics: dict, calls: dict) -> EvaluationDataset:
    refs = {r["question"]: r["reference"] for r in references}
    rows = []
    for result in report["results"]:
        question = result["question"]
        if question not in refs:
            raise SystemExit(f"정답이 없는 문항: {question}")
        rows.append({
            "user_input": question,
            "response": result.get("answer") or "",
            "retrieved_contexts": contexts_for(result, analytics, calls),
            "reference": refs[question],
        })
    return EvaluationDataset.from_list(rows)


def mean(values: list[float]) -> float | None:
    ok = [v for v in values if isinstance(v, (int, float)) and not math.isnan(v)]
    return sum(ok) / len(ok) if ok else None


def summarize(report: dict, scores: list[dict]) -> dict:
    items = []
    for i, (result, s) in enumerate(zip(report["results"], scores), start=1):
        items.append({
            "id": i,
            "question": result["question"],
            "type": result.get("type"),
            **{m: (None if s.get(m) is None or (isinstance(s.get(m), float) and math.isnan(s[m])) else s[m]) for m in METRICS},
        })
    means = {m: mean([it[m] for it in items if it[m] is not None]) for m in METRICS}
    failed = {m: sum(1 for it in items if it[m] is None) for m in METRICS}
    return {"run": report.get("run"), "snapshot_date": report.get("snapshot_date"), "means": means,
            "failed": failed, "items": items}


def fmt(v: float | None) -> str:
    return "—" if v is None else f"{v:.2f}"


def write_markdown(summary: dict, path: Path) -> None:
    lines = [
        "# RAGAS 평가 결과",
        "",
        "> `eval/run_ragas.py`가 만든 파일입니다. 직접 고치지 않습니다.",
        f"> 대상: 라이브 평가 {summary['run']}회차 답변 20문항(스냅샷 {summary['snapshot_date']}). "
        "채점 모델: Bedrock Claude Sonnet 4.5(temperature 0), 임베딩: Titan Text Embeddings v2.",
        "",
        "## 평균",
        "",
        "| 지표 | 평균 | 채점 실패 |",
        "|---|---|---|",
    ]
    for m in METRICS:
        lines.append(f"| {m} | {fmt(summary['means'][m])} | {summary['failed'][m]} |")
    faith = summary["means"]["faithfulness"]
    verdict = "충족" if faith is not None and faith >= FAITHFULNESS_TARGET else "미충족"
    lines += ["", f"faithfulness 기준 {FAITHFULNESS_TARGET} 이상(SERVICE.md 5장): **{verdict}**"]
    lines += ["", "## 문항별", "", "| # | 유형 | 질문 | faithfulness | answer_relevancy | context_precision | context_recall |",
              "|---|---|---|---|---|---|---|"]
    for it in summary["items"]:
        q = it["question"].replace("|", "/")
        lines.append(f"| {it['id']} | {it['type']} | {q} | " + " | ".join(fmt(it[m]) for m in METRICS) + " |")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="라이브 평가 답변으로 RAGAS 지표를 계산합니다.")
    parser.add_argument("--run", type=int, default=1, help="읽을 라이브 평가 회차 (eval/out/run_<n>.json)")
    args = parser.parse_args()

    report_path = OUT_DIR / f"run_{args.run}.json"
    if not report_path.exists():
        raise SystemExit(f"{report_path}가 없습니다. 먼저 eval/run_eval.py --run {args.run}을 실행합니다.")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    references = json.loads(REFERENCES.read_text(encoding="utf-8"))
    calls = json.loads((SNAPSHOT / "responses" / "calls.json").read_text(encoding="utf-8"))
    snapshot = run_eval.read_snapshot_date(SNAPSHOT)
    analytics = asyncio.run(run_eval.snapshot_analytics(SNAPSHOT, snapshot))

    dataset = build_dataset(report, references, analytics, calls)

    config.load_env()
    llm = LangchainLLMWrapper(make_model(), is_finished_parser=bedrock_finished)
    embeddings = LangchainEmbeddingsWrapper(
        BedrockEmbeddings(model_id=EMBEDDING_MODEL_ID, region_name=config.bedrock_region())
    )
    metrics = [
        Faithfulness(),
        ResponseRelevancy(),
        LLMContextPrecisionWithReference(name="context_precision"),
        LLMContextRecall(),
    ]
    result = evaluate(
        dataset,
        metrics=metrics,
        llm=llm,
        embeddings=embeddings,
        run_config=RunConfig(max_workers=4, timeout=600),
        raise_exceptions=False,
        show_progress=True,
    )

    summary = summarize(report, result.scores)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"ragas_run_{args.run}.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    write_markdown(summary, REPORT_MD)

    for m in METRICS:
        print(f"{m}: {fmt(summary['means'][m])} (채점 실패 {summary['failed'][m]})")
    faith = summary["means"]["faithfulness"]
    verdict = "충족" if faith is not None and faith >= FAITHFULNESS_TARGET else "미충족"
    print(f"faithfulness 기준 {FAITHFULNESS_TARGET} 이상: {verdict}")
    print(f"리포트: {out.relative_to(PROJECT)}, {REPORT_MD.relative_to(PROJECT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
