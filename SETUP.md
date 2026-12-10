# 개발 환경 준비

`project/` 폴더에서 실행합니다(PowerShell 기준).

## 1. 앱 가상환경 (Python 3.14)
```powershell
uv sync
```
`.venv`가 생깁니다. 실행은 `.venv\Scripts\python ...` 또는 `uv run ...`으로 합니다.

## 2. vendor MCP 서버
clone만 하고 코드는 수정하지 않습니다. `vendor/` 폴더는 git에서 제외되어 있습니다.

```powershell
git clone https://github.com/leewnsdud/garmin-connect-mcp.git vendor/garmin-connect-mcp
git -C vendor/garmin-connect-mcp checkout bead78a46e78b52ab4e19f7e4990748b21741376
```

의존성을 설치할 때 **버전 고정이 꼭 필요합니다.**
- vendor는 `garminconnect` 0.2.x(garth)와 `mcp` 1.x 기준으로 작성되어 있습니다.
- vendor에는 lock 파일이 없습니다. 그래서 그대로 설치하면 `garminconnect` 0.3.x(garth 없음, 토큰 형식 변경)와 `mcp` 2.x(FastMCP 경로 변경)가 깔리고, 로그인과 서버 시작이 모두 실패합니다.
- 아래 명령은 vendor가 git에서 제외하는 `uv.lock`만 만듭니다.

```powershell
cd vendor/garmin-connect-mcp
uv lock -P "mcp<2" -P "garminconnect<0.3"
uv sync
cd ../..
```

## 3. Garmin 로그인 (최초 1회, 사용자가 직접)
```powershell
cd vendor/garmin-connect-mcp
uv run python scripts/auth.py
cd ../..
```
- 이메일, 비밀번호, MFA 코드를 입력하면 `~/.garminconnect`에 토큰이 저장됩니다.
- Garmin 자격 증명: `sds-ax-practice/.env`가 있으면 `uv run --env-file`로 vendor 프로세스에 경로만 넘깁니다(`src/garmin_fitness/config.py`).
- AWS 자격 증명: 에이전트를 만들 때 `config.load_env()`가 같은 `.env`를 프로세스 환경 변수에 올리고 boto3가 읽습니다. 앱 코드는 값을 출력하지 않습니다.

## 4. 확인
```powershell
.venv\Scripts\python scripts\list_tools.py
```
읽기 전용 도구 23개가 나오고, `create_running_workout`이 없어야 합니다.

```powershell
.venv\Scripts\python scripts\inspect_fields.py
```
지표 도구 6개 응답의 키 경로와 타입이 나옵니다. 값은 출력하지 않습니다.

## 5. 대시보드 실행
```powershell
.venv\Scripts\streamlit run app.py
```
- http://localhost:8501 에서 열립니다. 채팅은 실제 Bedrock(Claude Sonnet 4.5, us-east-1)을 부릅니다.
