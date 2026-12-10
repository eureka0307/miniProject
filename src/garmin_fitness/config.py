"""앱 설정값.

Task 1에서는 vendor MCP 서버를 띄우는 방법만 정합니다. 나머지 설정
(SNAPSHOT_DATE, CACHE_PATH, ALLOWED_TOOLS 등)은 Task 2부터 이 파일에 더합니다.

비밀 정보 규칙: 이 모듈은 `.env`의 **값을 읽지 않습니다.** 파일 경로만 vendor
프로세스(`uv run --env-file`)에 넘기고, 값은 vendor 프로세스 안에서만 쓰입니다.
"""

from pathlib import Path

# project/ 폴더 (src/garmin_fitness/config.py 기준 두 단계 위)
PROJECT_ROOT = Path(__file__).resolve().parents[2]

# vendor MCP 서버 (clone만 하고 수정하지 않음)
VENDOR_DIR = PROJECT_ROOT / "vendor" / "garmin-connect-mcp"

# Garmin 자격 증명 파일: sds-ax-practice/.env (경로만 씀, 값은 읽지 않음)
ENV_FILE = PROJECT_ROOT.parent / ".env"

# 어디에도 노출하면 안 되는 쓰기 도구
WRITE_TOOLS = frozenset({"create_running_workout"})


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
