# 작업 분할 계획: Garmin 러닝 능력 분석 앱 (10개 Task, 12시간)

> 기준 문서: [SERVICE.md](SERVICE.md), [DESIGN.md](DESIGN.md), [HANDOFF.md](HANDOFF.md), [garmin-fitness.seed.yaml](garmin-fitness.seed.yaml) (Seed v1.3.1)

## 배경
- SERVICE.md(Seed v1.3.1)의 AC1~AC8을 14시간 안에 끝내야 합니다. 2시간은 여유로 두고 12시간 기준으로 잡았습니다.
- 작업 크기와 확인 방법
  - 작업은 10개이고, 각 30~60분 크기입니다.
  - 작업마다 "다 됐는지 확인하는 방법"을 한 줄씩 붙였습니다.
- 첫 묶음은 입력(Garmin)부터 최종 답변(채팅)까지 한 경로만 도는 최소 버전입니다.
- 진행 순서
  - DESIGN.md 11장은 analytics부터 시작하는 순서입니다. 이 계획은 "세로로 한 줄 먼저 관통"하는 순서로 바꿨습니다.
  - 모듈 구조와 AC 매핑은 DESIGN.md를 그대로 따릅니다.
- 최소 경로는 지표 **vo2max 하나**, 질문 **하나**("내 5K 추정 기록은?")로 잡습니다. 이 지표가 VDOT 계산까지 거치므로 앱의 핵심 경로를 모두 지납니다.

## 묶음 A: 최소 관통 경로 (Task 1~4, 약 3.5시간)
경로: Garmin MCP → SQLite → analytics_json → Bedrock 에이전트 → Streamlit 답변

| # | 작업 | 시간 | 다 됐는지 확인하는 방법 |
|---|---|---|---|
| 1 | **환경 준비와 vendor 확인**: Python 3.14 호환을 확인하고, 안 되면 uv로 3.12를 씁니다. `pyproject.toml`, `.gitignore`, vendor clone도 합니다. 도구 목록을 뽑아 `ALLOWED_TOOLS`, vo2max 필드명, 날짜 필드를 확정합니다(DESIGN 10장 #10). **사용자 확인 필요** | 45분 | 도구 목록 출력 스크립트가 읽기 전용 도구 목록을 출력하고, 그 안에 `create_running_workout`이 없으며, `git check-ignore .env data/x.sqlite`가 둘 다 무시됨을 보여 줌 |
| 2 | **최소 동기화(vo2max만)**: `config.py`, `mcp_client.py`(allowed 필터), `cache.py`(observations, sync_state), `sync.py`를 만듭니다. 실제 계정으로 12주치를 가져옵니다(스키마 검사·트랜잭션 세부는 Task 5) | 60분 | 동기화를 1회 실행한 뒤, SQLite 조회에서 vo2max 행이 1건 이상이고 날짜가 snapshot_date−83일 ~ snapshot_date 안에 있음 |
| 3 | **최소 분석(vo2max)**: `weekly`, `regression`, `vdot`, `analyze`로 current, change_12w, slope, x=15 예측, VDOT 기록을 냅니다. 날짜·시간대 기준(DESIGN 10장 #4)을 **사용자에게 확인**합니다 | 50분 | `pytest tests/test_analytics.py -q -k vdot50` 통과(VDOT 50 → 5K 19:56.0 ±0.5초). 캐시로 만든 analytics_json이 출력됨 |
| 4 | **최소 에이전트와 대시보드**: `agent/graph.py`, `prompts.py`(analytics_json을 시스템 프롬프트에 넣음, Bedrock temperature 0)와 `app.py`(현재값 표시 + 채팅창 1개)를 만듭니다 | 60분 | `streamlit run app.py`에서 "내 5K 추정 기록은?"을 물으면 analytics_json의 `vdot_estimates.current.5k` 값이 '추정'과 함께 답변에 나옴 → **묶음 A 완료** |

## 묶음 B: 기능 완성과 AC 통과 (Task 5~8, 약 4시간)

| # | 작업 | 시간 | 다 됐는지 확인하는 방법 |
|---|---|---|---|
| 5 | **동기화 완성**: 5개 지표 전부, `schemas.py` 검사, 지표별 트랜잭션, 12주 밖 행 삭제, `race_predictions`, `sync_errors`를 만듭니다. 녹화 응답을 `tests/fixtures/mcp_responses`에 저장하고 중단 주입 테스트를 씁니다 | 60분 | `python -m pytest tests/test_sync.py -q` 통과 (AC1) |
| 6 | **분석 완성**: 회복 지표(예측 없음), 빈 주 처리, 상태 규칙(ok / 데이터 부족 / 지원 안 됨), 예측 VDOT, 손으로 계산한 1e-6 픽스처를 만듭니다 | 60분 | `python -m pytest tests/test_analytics.py -q` 통과 (AC2) |
| 7 | **에이전트 안전성과 비밀 정보 보호**: 도구 등록·실행 이중 가드, 주입 시나리오, `sanitize.py`(지울 신원 필드 목록 확정), `logging_setup.py` 마스킹, 표식 값 스캔을 만듭니다 | 60분 | `python -m pytest tests/test_agent_safety.py tests/test_secrets.py -q` 통과 (AC4, AC8) |
| 8 | **리포트와 대시보드 완성**: 해석 리포트(세션 캐시), 12주 차트, 상태 표시, 오래된 데이터 표시, [동기화] 버튼(sync 주입)을 만듭니다. 반올림 비교 방식(10장 #5)과 AC5 약점 감수 여부(#8)를 **사용자에게 확인**합니다 | 60분 | `python -m pytest tests/test_agent.py tests/test_dashboard.py -q` 통과 (AC5, AC3) |

## 묶음 C: 평가 (Task 9~10, 약 2시간)

| # | 작업 | 시간 | 다 됐는지 확인하는 방법 |
|---|---|---|---|
| 9 | **채점기와 평가셋, 스냅샷 녹화**: `grader.py`(순수 함수), `eval_set.json` 20문항(10/8/2), `rubric.md`, `capture_snapshot.py`를 만들고 실제 계정으로 1회 녹화합니다 | 60분 | `python -m pytest tests/test_eval_harness.py -q` 통과 (AC6). `eval/snapshot/capture_date.txt`와 응답 파일이 있음 |
| 10 | **라이브 평가**: `stub.py`(정규화 키, not recorded 경고), `judge.py`, `run_eval.py`(`eval/out/run_<n>.json`)를 만듭니다. AC7 재실행 주체(#6)와 시간 초과 정의(#7)를 **사용자에게 확인**합니다 | 60분 | `python eval/run_eval.py --snapshot eval/snapshot --check` 출력에 `EVAL PASS` (AC7) |

**합계 약 9시간 35분. 여유 약 2시간 25분**(12시간 기준)은 Task 8과 10, 그리고 AC7 2회차 실행에 우선 씁니다.

## 진행 규칙 (HANDOFF.md 준수)
- 각 Task가 끝나면 확인 명령의 실제 출력을 보여 줍니다.
- `.env`를 읽거나 출력하지 않습니다. 자격 증명은 vendor 프로세스 환경으로만 넘깁니다. `vendor/`는 수정하지 않습니다.
- 실제 네트워크를 쓰는 곳은 Task 1, 2, 4, 9, 10의 수동 확인과 Task 5의 응답 녹화(1회)뿐입니다.
  - Task 5 녹화는 `scripts/record_responses.py`로 실제 계정에서 받습니다(사용자 확정, 2026-12-10). 원문은 git 제외 폴더 `data/recordings/`에 두고, `scripts/build_fixtures.py`가 동기화에 쓰는 필드만 골라 `tests/fixtures/mcp_responses/`에 저장합니다. pytest 테스트는 AC7을 빼면 모두 오프라인입니다.
- 위험 요소
  - Garmin 로그인 실패나 vendor 실행 불가(Task 1, 2)는 Seed 종료 조건상 멈추고 보고합니다.
  - Bedrock 접속 불가(Task 4)도 같습니다.

## 전체 완료 기준
- 8개 pytest 명령과 `run_eval --check`가 모두 통과하면 완료입니다(SERVICE.md 3-1 종료 조건).
