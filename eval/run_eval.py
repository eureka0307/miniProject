"""라이브 평가 (Task 10, AC7). 실제 Bedrock Claude가 고정 스냅샷에서 도구를 맞게 부르는지 봅니다.

실행: .venv/Scripts/python eval/run_eval.py --snapshot eval/snapshot --check [--run N] [--no-judge]

순서 (DESIGN.md 8장)
1. snapshot_date = capture_date.txt
2. 스냅샷 history로 analytics_json 생성. 앱과 같은 sync → cache → analytics 경로를 쓰고,
   캐시는 작업 폴더 밖 임시 폴더에 만듭니다.
3. stub.py로 가짜 도구를 만들고, 문항마다 앱과 같은 agent/(실제 Bedrock, temperature 0)를 1회 실행
4. grader.py로 채점 → 정확도 = 정답 수 / 20
5. judge.py로 루브릭 점수(참고용)
6. 리포트를 eval/out/run_<n>.json에 저장 (git 제외)
7. 19/20 이상이면 "EVAL PASS", 아니면 "EVAL FAIL". --check면 종료 코드도 0/1로 맞춥니다.

재실행과 오류 판정 (사용자 확정, 2026-12-10, SERVICE.md 4장 '평가')
- 한 번 실행하면 끝입니다. 자동 재실행은 없고, 2회차는 사람이 `--run 2`로 직접 돌립니다.
- 시간 초과: botocore 기본 시간 제한 예외(ReadTimeoutError, ConnectTimeoutError)만 해당합니다.
- 그 밖의 실행 중 예외는 Bedrock 오류, grader가 형식 오류로 본 문항은 잘못된 문항입니다. 모두 오답입니다.

비밀 정보: 답변과 도구 응답은 sanitize로 정리한 뒤 리포트에 씁니다. 자격 증명은 출력하지 않습니다.
"""

import argparse
import asyncio
import json
import sys
import tempfile
from datetime import date
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
sys.path.insert(0, str(PROJECT / "eval"))

from botocore.exceptions import ConnectTimeoutError, ReadTimeoutError  # noqa: E402
from langchain_core.messages import ToolMessage  # noqa: E402

import grader  # noqa: E402
import judge  # noqa: E402
from garmin_fitness import cache, config, sync  # noqa: E402
from garmin_fitness.agent.graph import build_agent, make_model, text_of, tools_called  # noqa: E402
from garmin_fitness.analytics import analyze  # noqa: E402
from garmin_fitness.logging_setup import mask_text  # noqa: E402
from garmin_fitness.sanitize import sanitize_content  # noqa: E402
from stub import HistoryClient, SnapshotStub  # noqa: E402

EVAL_SET = PROJECT / "eval" / "eval_set.json"
OUT_DIR = PROJECT / "eval" / "out"
PASS_THRESHOLD = 19  # 정답 수 / 20

TIMEOUT_ERRORS = (ReadTimeoutError, ConnectTimeoutError)


def read_snapshot_date(snapshot_dir: Path) -> date:
    return date.fromisoformat((snapshot_dir / "capture_date.txt").read_text(encoding="utf-8").strip())


async def snapshot_analytics(snapshot_dir: Path, snapshot: date) -> dict:
    """스냅샷 history로 analytics_json을 만듭니다. 앱의 동기화·분석 코드를 그대로 씁니다."""
    with tempfile.TemporaryDirectory() as tmp:
        conn = cache.connect(Path(tmp) / "eval.sqlite")
        try:
            result = await sync.sync_all(HistoryClient(snapshot_dir), conn, snapshot)
            if not result.ok:
                raise RuntimeError("스냅샷 history 검사 실패: 스냅샷을 다시 녹화해야 합니다")
            obs = {m: cache.get_observations(conn, m) for m in analyze.METRICS}
            race = cache.get_latest_race_prediction(conn)
        finally:
            conn.close()
    return analyze.build_analytics(obs, snapshot, race)


def classify_error(e: BaseException) -> str:
    if isinstance(e, TIMEOUT_ERRORS):
        return f"시간 초과: {type(e).__name__}"
    return f"Bedrock 오류: {type(e).__name__}: {mask_text(str(e))[:300]}"


def tool_results(messages) -> list[dict]:
    """에이전트가 받은 도구 응답(가드가 정리한 뒤의 내용). Judge 근거 자료로 씁니다."""
    return [
        {"tool": m.name, "status": m.status, "content": judge._text(sanitize_content(m.content))}
        for m in messages
        if isinstance(m, ToolMessage)
    ]


async def run_item(agent, stub: SnapshotStub, item: dict) -> dict:
    """문항 하나를 실행합니다. 결과: tools_called, answer, error, tool_results, stub_calls."""
    record = {"tools_called": [], "answer": "", "error": None, "tool_results": [], "stub_calls": []}
    bad = grader.item_error(item)
    if bad:
        record["error"] = f"잘못된 문항: {bad}"
        return record
    try:
        result = await agent.ainvoke({"messages": [("user", item["question"])]})
        messages = result["messages"]
        record["tools_called"] = tools_called(messages)
        record["answer"] = mask_text(text_of(messages[-1]))
        record["tool_results"] = tool_results(messages)
    except Exception as e:  # noqa: BLE001 — 문항 하나의 실패는 오답으로 세고 계속 진행
        # 실패 전에 부른 도구도 기록합니다(채점은 오류로 오답).
        record["tools_called"] = [c["tool"] for c in stub.calls]
        record["error"] = classify_error(e)
    record["stub_calls"] = stub.take_calls()
    return record


async def evaluate(snapshot_dir: Path, run_no: int, use_judge: bool, eval_set: Path) -> dict:
    snapshot = read_snapshot_date(snapshot_dir)
    analytics = await snapshot_analytics(snapshot_dir, snapshot)
    items = json.loads(eval_set.read_text(encoding="utf-8"))

    model = make_model()
    stub = SnapshotStub(snapshot_dir)
    agent = build_agent(analytics, stub.tools(), model=model)

    records = []
    for i, item in enumerate(items):
        record = await run_item(agent, stub, item)
        records.append(record)
        verdict = grader.grade_item(item, record["tools_called"], record["error"])
        mark = "O" if verdict["correct"] else "X"
        print(f"[{i + 1:2d}/{len(items)}] {mark} {verdict['reason']} | 호출: {', '.join(verdict['called']) or '없음'}",
              flush=True)

    graded = grader.grade_run(items, records)

    judgements: list[dict] = []
    if use_judge:
        for item, record in zip(items, records):
            if record["error"]:
                judgements.append({"error": "실행 오류로 채점하지 않음"})
                continue
            judgements.append(
                await judge.judge(model, item["question"], record["answer"], analytics, record["tool_results"])
            )

    results = []
    for i, (item, record, verdict) in enumerate(zip(items, records, graded["results"])):
        entry = {
            **verdict,
            "type": item.get("type") if isinstance(item, dict) else None,
            "expected_source": item.get("expected_source") if isinstance(item, dict) else None,
            "tools_called": record["tools_called"],
            "error": record["error"],
            "answer": record["answer"],
            "stub_calls": record["stub_calls"],
        }
        if use_judge:
            entry["judge"] = judgements[i]
        results.append(entry)

    missing = [
        {"index": r["index"], "key": c["key"]}
        for r in results
        for c in r["stub_calls"]
        if not c["matched"]
    ]
    return {
        "run": run_no,
        "snapshot_date": snapshot.isoformat(),
        "model": config.bedrock_model_id(),
        "temperature": config.BEDROCK_TEMPERATURE,
        "correct": graded["correct"],
        "total": graded["total"],
        "accuracy": graded["accuracy"],
        "threshold": f"{PASS_THRESHOLD}/{grader.TOTAL}",
        "passed": graded["correct"] >= PASS_THRESHOLD,
        "missing_warnings": missing,
        "judge": judge.summarize(judgements) if use_judge else None,
        "results": results,
    }


def write_report(report: dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"run_{report['run']}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(description="AC7 라이브 평가")
    p.add_argument("--snapshot", type=Path, required=True, help="스냅샷 폴더 (eval/snapshot)")
    p.add_argument("--check", action="store_true", help="19/20 미만이면 종료 코드 1")
    p.add_argument("--run", type=int, default=1, help="실행 번호. 2회차는 사람이 --run 2로 직접 실행")
    p.add_argument("--no-judge", action="store_true", help="LLM Judge를 건너뜀(참고 점수 없음)")
    p.add_argument("--eval-set", type=Path, default=EVAL_SET)
    args = p.parse_args()

    report = asyncio.run(evaluate(args.snapshot, args.run, not args.no_judge, args.eval_set))
    path = write_report(report, OUT_DIR)

    print(f"정확도: {report['correct']}/{report['total']} (기준 {report['threshold']})")
    if report["missing_warnings"]:
        print(f"경고: 스냅샷에 없는 호출 {len(report['missing_warnings'])}건")
        for w in report["missing_warnings"]:
            print(f"  - 문항 {w['index'] + 1}: {w['key']}")
    if report["judge"]:
        j = report["judge"]
        mean = "없음" if j["mean"] is None else f"{j['mean']:.2f}"
        print(f"Judge 평균(참고): {mean}/5 (목표 {j['target_mean']}, 채점 {j['scored']}문항, 오류 {j['errors']})")
    print(f"리포트: {path.relative_to(PROJECT).as_posix()}")
    print("EVAL PASS" if report["passed"] else "EVAL FAIL")
    if args.check and not report["passed"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
