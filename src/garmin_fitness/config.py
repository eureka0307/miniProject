"""앱 설정값.

- vendor MCP 서버 실행 방법 (Task 1)
- 기준 날짜, 캐시 경로, 창 길이, 허용 도구 목록 (Task 2)

비밀 정보 규칙: 이 모듈은 `.env`의 **값을 읽지 않습니다.** 파일 경로만 vendor
프로세스(`uv run --env-file`)에 넘기고, 값은 vendor 프로세스 안에서만 쓰입니다.
"""

from datetime import date, timedelta
from pathlib import Path

# project/ 폴더 (src/garmin_fitness/config.py 기준 두 단계 위)
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# vendor MCP 서버 (clone만 하고 수정하지 않음)
VENDOR_DIR = PROJECT_ROOT / "vendor" / "garmin-connect-mcp"

# Garmin 자격 증명 파일: sds-ax-practice/.env (경로만 씀, 값은 읽지 않음)
ENV_FILE = PROJECT_ROOT.parent / ".env"

# 어디에도 노출하면 안 되는 쓰기 도구
WRITE_TOOLS = frozenset({"create_running_workout"})

# 앱이 부를 수 있는 도구: vendor 읽기 전용 도구 23개 전부 (사용자 확정, 2026-12-10)
# 명시적 목록입니다. vendor에 새 도구가 생겨도 여기에 없으면 쓰지 않습니다.
ALLOWED_TOOLS = frozenset({
    "get_activities_by_date",
    "get_activity_detail",
    "get_activity_hr_zones",
    "get_activity_splits",
    "get_activity_typed_splits",
    "get_activity_weather",
    "get_daily_wellness",
    "get_goals",
    "get_heart_rate_data",
    "get_hrv_data",
    "get_lactate_threshold",
    "get_monthly_running_summary",
    "get_personal_records",
    "get_race_predictions",
    "get_recent_activities",
    "get_running_gear",
    "get_sleep_data",
    "get_training_readiness",
    "get_training_status",
    "get_vo2max_and_fitness",
    "get_weekly_running_summary",
    "get_weekly_wellness_summary",
    "get_workouts",
})
assert not ALLOWED_TOOLS & WRITE_TOOLS, "쓰기 도구는 ALLOWED_TOOLS에 넣을 수 없습니다"

# 분석 창: 12주(84일)를 보고 4주 뒤를 예측합니다.
WINDOW_WEEKS = 12
HORIZON_WEEKS = 4
WINDOW_DAYS = WINDOW_WEEKS * 7

# SQLite 캐시 (git 제외). 테스트는 임시 경로를 넘깁니다.
CACHE_PATH = PROJECT_ROOT / "data" / "fitness.sqlite"


def snapshot_date() -> date:
    """분석 기준 날짜. 기본은 오늘이고, 평가 때는 호출하는 쪽이 따로 넘깁니다."""
    return date.today()


def window_start(snapshot: date) -> date:
    """창 시작일 = snapshot_date - 83일 (블록 0의 첫날)."""
    return snapshot - timedelta(days=WINDOW_DAYS - 1)


def vendor_server_params() -> dict:
    """vendor MCP 서버를 stdio로 띄우는 명령과 인자를 돌려줍니다.

    `.env`가 있으면 `uv run --env-file`로 vendor 프로세스에만 넘깁니다.
    토큰(~/.garminconnect)이 있으면 vendor는 자격 증명 없이도 로그인합니다.
    """
    # Windows에서 백슬래시 경로를 넘기면 uv가 '\'를 지워 버리므로 슬래시 경로로 넘깁니다.
    args = ["run", "--directory", VENDOR_DIR.as_posix()]
    if ENV_FILE.exists():
        args += ["--env-file", ENV_FILE.as_posix()]
    args.append("garmin-mcp")
    return {"command": "uv", "args": args}
