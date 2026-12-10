"""녹화 원문에서 동기화 테스트 픽스처를 만듭니다 (Task 5, 2단계).

실행: .venv/Scripts/python scripts/build_fixtures.py YYYY-MM-DD

- 입력: `data/recordings/<기준 날짜>/` (record_responses.py가 받은 원문, git 제외)
- 출력: `tests/fixtures/mcp_responses/<도구>.json` = {"YYYY-MM-DD": 응답, ...}
  레이스 예측은 `get_race_predictions.json` 하나(날짜 키 없음)입니다.
- 원문에서 **동기화가 읽는 필드만** 남깁니다(KEEP). 그 밖의 필드(신원 정보 포함)는
  픽스처에 들어가지 않습니다. 키가 없으면 없는 대로, null이면 null 그대로 둡니다.
  그래야 기록이 없는 날의 실제 응답 모양이 픽스처에 남습니다.
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from garmin_fitness.config import PROJECT_ROOT  # noqa: E402
from garmin_fitness.sync import RACE_TOOL  # noqa: E402

ALL = True  # 이 필드는 통째로 남김

# 도구별로 남길 필드. dict = 하위 키, [spec] = 리스트의 각 원소에 spec 적용.
KEEP: dict[str, dict] = {
    "get_vo2max_and_fitness": {
        "max_metrics": [{"generic": {"calendarDate": ALL, "vo2MaxPreciseValue": ALL, "vo2MaxValue": ALL}}],
    },
    "get_hrv_data": {"hrvSummary": {"calendarDate": ALL, "lastNightAvg": ALL}},
    "get_sleep_data": {
        "dailySleepDTO": {"calendarDate": ALL, "sleepScores": {"overall": {"value": ALL}}},
    },
    "get_heart_rate_data": {"heart_rates": {"calendarDate": ALL, "restingHeartRate": ALL}},
    "get_daily_wellness": {
        "stress": {
            "calendarDate": ALL,
            "bodyBatteryValuesArray": ALL,
            "bodyBatteryValueDescriptorsDTOList": ALL,
        },
    },
    RACE_TOOL: {
        "calendarDate": ALL, "time5K": ALL, "time10K": ALL,
        "timeHalfMarathon": ALL, "timeMarathon": ALL,
    },
}


def project(value, spec):
    """spec에 적힌 필드만 남깁니다. 모양이 spec과 다르면 스칼라만 그대로 두고, 아니면 비웁니다."""
    if spec is ALL or value is None:
        return value
    if isinstance(spec, dict):
        if not isinstance(value, dict):
            return value if not isinstance(value, list) else []
        return {k: project(value[k], sub) for k, sub in spec.items() if k in value}
    if isinstance(spec, list):
        if not isinstance(value, list):
            return value if not isinstance(value, dict) else {}
        return [project(v, spec[0]) for v in value]
    raise TypeError(spec)


def dumps(obj: dict, by_date: bool) -> str:
    """한 줄에 날짜 하나. Body Battery 배열이 커서 들여쓰기를 하면 파일이 몇 MB가 됩니다."""
    compact = dict(ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if not by_date:
        return json.dumps(obj, indent=1, ensure_ascii=False, sort_keys=True) + "\n"
    lines = [f"{json.dumps(k)}:{json.dumps(v, **compact)}" for k, v in sorted(obj.items())]
    return "{\n" + ",\n".join(lines) + "\n}\n"


def main() -> int:
    end = sys.argv[1]
    src = PROJECT_ROOT / "data" / "recordings" / end
    dst = PROJECT_ROOT / "tests" / "fixtures" / "mcp_responses"
    dst.mkdir(parents=True, exist_ok=True)
    for tool, spec in KEEP.items():
        if tool == RACE_TOOL:
            raw = json.loads((src / tool / "current.json").read_text(encoding="utf-8"))
            out = project(raw, spec)
        else:
            out = {
                f.stem: project(json.loads(f.read_text(encoding="utf-8")), spec)
                for f in sorted((src / tool).glob("*.json"))
            }
        path = dst / f"{tool}.json"
        path.write_text(dumps(out, by_date=tool != RACE_TOOL), encoding="utf-8")
        size = path.stat().st_size
        print(f"{path.relative_to(PROJECT_ROOT).as_posix()}: {len(out)}건, {size // 1024} KB")
    (dst / "capture.txt").write_text(f"recorded_end_date={end}\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
