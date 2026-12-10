"""평가 스냅샷을 실제 계정에서 1회 녹화합니다 (Task 9, SERVICE.md 4장 '평가').

실행: .venv/Scripts/python eval/capture_snapshot.py [YYYY-MM-DD] [--dry-run]
  - 날짜를 안 주면 오늘이 녹화일(= 평가 중 snapshot_date)입니다.
  - --dry-run은 vendor를 띄우지 않고, 녹화할 고정 호출 키만 출력합니다.

만드는 파일 (`eval/snapshot/`, git에 커밋)
- capture_date.txt       녹화일
- tools.json             읽기 전용 도구 정의(이름, 설명, 인자 스키마)
- responses/calls.json   평가 문항의 기대 호출 경로 응답. 키 = keys.snapshot_key(도구, 인자)
- responses/history/     analytics_json을 만들 12주치 지표 응답과 레이스 예측.
                         동기화가 읽는 필드만 남깁니다(scripts/build_fixtures.py의 KEEP).

개인 데이터 (사용자 확정, 2026-12-10)
- 모든 응답에 sanitize.strip_identity를 적용한 뒤 저장합니다. 신원 키를 지우고,
  문자열 속 이메일과 비밀값을 가립니다. 운동·회복 데이터는 평가에 필요해서 남깁니다.
- 응답 값은 화면에 출력하지 않습니다(진행 상황과 건수만 출력).
- 지표 기록은 도구마다 파일로 저장하고, 이미 있는 파일은 건너뜁니다. 중간에 멈추면 같은 명령으로 이어서 받습니다.
"""

import asyncio
import json
import sys
from datetime import date, timedelta
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src"))
sys.path.insert(0, str(PROJECT / "scripts"))
sys.path.insert(0, str(PROJECT / "eval"))

from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

from build_fixtures import KEEP, dumps, project  # noqa: E402
from garmin_fitness import config  # noqa: E402
from garmin_fitness.mcp_client import GarminMCP, ToolCallError  # noqa: E402
from garmin_fitness.sanitize import strip_identity  # noqa: E402
from garmin_fitness.sync import METRIC_TOOLS, RACE_TOOL  # noqa: E402
from keys import snapshot_key  # noqa: E402

SNAPSHOT_DIR = PROJECT / "eval" / "snapshot"

# ID를 이어서 부를 활동 도구 (인자: activity_id)
ACTIVITY_DETAIL_TOOLS = (
    "get_activity_splits",
    "get_activity_hr_zones",
    "get_activity_weather",
    "get_activity_detail",
)
# 2026-12-01 ~ 12-07 문항에서 이어서 부를 도구와, 그 기간 활동 중 녹화할 최대 개수
RANGE_START, RANGE_END = "2026-12-01", "2026-12-07"
RANGE_DETAIL_TOOLS = ("get_activity_hr_zones",)
RANGE_MAX_ACTIVITIES = 10


def fixed_calls(d: date) -> list[tuple[str, dict]]:
    """평가셋 문항의 기대 호출 중 앞 결과가 필요 없는 것. 모델이 쓸 법한 인자 변형도 함께 녹화합니다.

    날짜를 안 넘기는 호출({})은 vendor 기본값(오늘)이므로, 녹화일이 오늘일 때만 그대로 맞습니다.
    """
    today, yesterday = d.isoformat(), (d - timedelta(days=1)).isoformat()
    prev_month = (d.replace(day=1) - timedelta(days=1))
    return [
        ("get_recent_activities", {}),
        ("get_monthly_running_summary", {"year": 2026, "month": 11}),
        ("get_monthly_running_summary", {"year": 2026, "month": 10}),
        ("get_monthly_running_summary", {"year": prev_month.year, "month": prev_month.month}),
        ("get_monthly_running_summary", {"year": d.year, "month": d.month}),
        ("get_monthly_running_summary", {}),
        ("get_weekly_running_summary", {"end_date": today, "weeks": 4}),
        ("get_weekly_running_summary", {"weeks": 4}),
        ("get_weekly_running_summary", {"end_date": today, "weeks": 1}),
        ("get_weekly_running_summary", {"end_date": today}),
        ("get_weekly_running_summary", {"weeks": 1}),
        ("get_weekly_running_summary", {}),
        ("get_training_status", {"date": today}),
        ("get_training_status", {}),
        ("get_training_readiness", {"date": today}),
        ("get_training_readiness", {}),
        ("get_lactate_threshold", {}),
        ("get_personal_records", {}),
        ("get_running_gear", {}),
        ("get_sleep_data", {"date": today}),
        ("get_sleep_data", {"date": yesterday}),
        ("get_sleep_data", {}),
        ("get_workouts", {}),
        ("get_activities_by_date", {"start_date": RANGE_START, "end_date": RANGE_END}),
        ("get_weekly_wellness_summary", {"end_date": today, "weeks": 1}),
        ("get_weekly_wellness_summary", {"end_date": today}),
        ("get_weekly_wellness_summary", {"weeks": 1}),
        ("get_weekly_wellness_summary", {}),
    ]


def activity_ids(response) -> list[int]:
    """활동 목록 응답에서 activity_id를 순서대로 꺼냅니다."""
    if not isinstance(response, list):
        return []
    return [a["activity_id"] for a in response if isinstance(a, dict) and a.get("activity_id") is not None]


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


async def record_call(client: GarminMCP, calls: dict, tool: str, args: dict):
    """호출 1건을 calls에 넣고 (정리한) 응답을 돌려줍니다. 키가 같으면 다시 부르지 않습니다."""
    key = snapshot_key(tool, args)
    if key in calls:
        return calls[key].get("response")
    try:
        response = strip_identity(await client.call_tool(tool, args))
        calls[key] = {"tool": tool, "args": args, "response": response}
    except ToolCallError as e:
        response = None
        calls[key] = {"tool": tool, "args": args, "error": str(e)}
    return response


async def capture_calls(client: GarminMCP, d: date) -> dict:
    calls: dict = {}
    for tool, args in fixed_calls(d):
        await record_call(client, calls, tool, args)

    # 가장 최근 러닝 → 활동 상세 도구들
    recent = calls[snapshot_key("get_recent_activities", {})].get("response")
    latest = activity_ids(recent)[:1]
    for aid in latest:
        for tool in ACTIVITY_DETAIL_TOOLS:
            await record_call(client, calls, tool, {"activity_id": aid})

    # 기간 조회 → 그 기간 활동들의 심박 존
    ranged = calls[snapshot_key("get_activities_by_date", {"start_date": RANGE_START, "end_date": RANGE_END})]
    for aid in activity_ids(ranged.get("response"))[:RANGE_MAX_ACTIVITIES]:
        for tool in RANGE_DETAIL_TOOLS:
            await record_call(client, calls, tool, {"activity_id": aid})

    print(f"평가 문항 호출: {len(calls)}건 (오류 {sum('error' in c for c in calls.values())}건), "
          f"최근 활동 ID {'있음' if latest else '없음'}", flush=True)
    return calls


async def capture_history(client: GarminMCP, d: date, out_dir: Path) -> None:
    """analytics_json용 12주치(snapshot_date−83일 ~ snapshot_date) 지표 응답과 레이스 예측."""
    out_dir.mkdir(parents=True, exist_ok=True)
    days = [d - timedelta(days=i) for i in range(config.WINDOW_DAYS)][::-1]
    for tool in METRIC_TOOLS.values():
        path = out_dir / f"{tool}.json"
        if path.exists():
            print(f"{tool}: 이미 있음, 건너뜀", flush=True)
            continue
        by_date = {}
        for day in days:
            raw = await client.call_tool(tool, {"date": day.isoformat()})
            by_date[day.isoformat()] = strip_identity(project(raw, KEEP[tool]))
        path.write_text(dumps(by_date, by_date=True), encoding="utf-8")
        print(f"{tool}: {len(by_date)}일", flush=True)
    race_path = out_dir / f"{RACE_TOOL}.json"
    if not race_path.exists():
        raw = await client.call_tool(RACE_TOOL, {})
        race_path.write_text(dumps(strip_identity(project(raw, KEEP[RACE_TOOL])), by_date=False), encoding="utf-8")
        print(f"{RACE_TOOL}: 1건", flush=True)


async def main(d: date) -> int:
    config.load_env()  # mask_text가 가릴 비밀값을 알 수 있게 합니다(값은 출력하지 않음).
    params = StdioServerParameters(**config.vendor_server_params())
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = (await session.list_tools()).tools
            client = GarminMCP(session)

            tool_defs = sorted(
                ({"name": t.name, "description": t.description or "", "inputSchema": t.inputSchema}
                 for t in tools if t.name in config.ALLOWED_TOOLS),
                key=lambda t: t["name"],
            )
            assert len(tool_defs) == len(config.ALLOWED_TOOLS), "vendor 도구 목록이 ALLOWED_TOOLS와 다릅니다"
            write_json(SNAPSHOT_DIR / "tools.json", tool_defs)
            print(f"tools.json: 읽기 전용 도구 {len(tool_defs)}개", flush=True)

            await capture_history(client, d, SNAPSHOT_DIR / "responses" / "history")
            calls = await capture_calls(client, d)
            write_json(SNAPSHOT_DIR / "responses" / "calls.json", calls)

    (SNAPSHOT_DIR / "capture_date.txt").write_text(d.isoformat() + "\n", encoding="utf-8")
    print(f"녹화일: {d.isoformat()} → {SNAPSHOT_DIR.relative_to(PROJECT).as_posix()}")
    return 0


if __name__ == "__main__":
    argv = [a for a in sys.argv[1:] if a != "--dry-run"]
    capture_day = date.fromisoformat(argv[0]) if argv else date.today()
    if "--dry-run" in sys.argv:
        for tool, args in fixed_calls(capture_day):
            print(snapshot_key(tool, args))
        sys.exit(0)
    if capture_day != date.today():
        print("주의: 녹화일이 오늘이 아니면 날짜 없이 부르는 호출({})은 녹화일 기준 응답이 아닙니다.")
    sys.exit(asyncio.run(main(capture_day)))
