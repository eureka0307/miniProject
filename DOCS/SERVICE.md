# SERVICE · Garmin 러닝 능력 분석 에이전트

> 강의 산출물 규약 3-3 템플릿을 따른 서비스 요약입니다. 구현과 테스트가 따르는 상세 규칙(수용 기준 AC1~AC8, 계산 규칙, 채점 규칙 등)은 [SPEC.md](SPEC.md)에 있습니다.

## 1. 사용자·문제·가치
- **누구를 위한 서비스인가**: Garmin Forerunner 165를 차고 달리는 러너 1명(사용자 본인)입니다.
- **어떤 문제를 푸는가**: 러닝 능력과 회복 지표가 Garmin Connect 화면 여러 곳에 흩어져 있어서, 지난 12주 동안 나아지고 있는지와 4주 뒤 어디쯤일지를 근거 있는 수치로 알기 어렵습니다.
- **지금은 어떻게 해결하는가**
  - Garmin Connect 앱에서 VO2max, HRV, 수면, 안정시 심박, Body Battery 화면을 하나씩 열어 그래프를 눈으로 비교합니다.
  - 추세가 주당 얼마씩 바뀌는지, 4주 뒤 얼마가 될지는 직접 계산하지 않으면 알 수 없습니다.
  - Garmin 레이스 예측은 값만 보이고 계산 근거는 보이지 않습니다.
- **이걸로 뭐가 좋아지는가**
  - 5개 지표의 현재값, 12주 변화, 주당 기울기를 코드가 같은 규칙으로 계산해 한 화면에 보여 줍니다.
  - VO2max는 4주 뒤 예측값과, Daniels VDOT 공식으로 구한 5K·10K·하프·풀 추정 기록도 보여 줍니다.
  - 채팅으로 물으면 에이전트가 계산 결과(analytics_json)를 근거로 답하고, 활동 스플릿·심박 존·수면 같은 상세 데이터는 Garmin 도구로 조회해 답합니다.

## 2. 서비스 확장 관점
- **지금 규모**: 사용자 1명입니다. 러닝을 마치고 동기화할 때마다 씁니다. 최근 녹화 기준으로 주 2~3회입니다.
- **확장 아이디어** (지금 범위 밖)
  - 러닝 크루·코치용 다중 사용자 버전: 코치가 회원마다 12주 추세와 회복 상태를 같은 기준으로 보고, 훈련 강도를 조절할 근거로 씁니다. 코치 계정 구독형으로 수익을 낼 수 있습니다.
  - 사내 기여: 사내 러닝 동호회나 웰니스 프로그램 참가자가 본인 지표 리포트를 받고, 운영 측은 신원 정보 없이 참여 추세만 집계합니다.
  - 다중 사용자로 넓히려면 사용자별 인증과 데이터 분리가 먼저 필요합니다. 지금은 1인용이고 Garmin 계정 1개만 씁니다.
- **대체제와의 차별점**
  - Garmin Connect 기본 화면: 그래프는 있지만 주당 기울기와 4주 예측을 숫자로 주지 않습니다.
  - 범용 챗봇에 화면 캡처를 넣는 방식: 수치를 모델이 읽고 계산하므로 맞는지 확인할 수 없습니다. 이 서비스는 계산을 코드가 하고 테스트로 고정합니다(손 계산 기대값과 1e-6 이내 일치).
  - Garmin 계정에는 읽기만 합니다. 쓰기 도구는 에이전트에 아예 넘기지 않습니다.

## 3. 사용 예상 도구·데이터
- **도구**: Garmin MCP 서버 [leewnsdud/garmin-connect-mcp](https://github.com/leewnsdud/garmin-connect-mcp)의 읽기 전용 도구 23개입니다. stdio MCP를 `langchain-mcp-adapters`로 LangGraph 에이전트에 붙입니다.

  | 분류 | 도구 | 쓰임 |
  |---|---|---|
  | 활동 | `get_recent_activities`, `get_activities_by_date`, `get_activity_detail`, `get_activity_splits`, `get_activity_typed_splits`, `get_activity_hr_zones`, `get_activity_weather` | 활동 목록을 찾고, 활동 ID로 스플릿·심박 존·날씨 같은 상세를 조회 |
  | 요약 | `get_monthly_running_summary`, `get_weekly_running_summary`, `get_weekly_wellness_summary` | 월간·주간 러닝 거리, 주간 스트레스 추이 |
  | 성능 | `get_vo2max_and_fitness`, `get_training_status`, `get_training_readiness`, `get_lactate_threshold`, `get_race_predictions`, `get_personal_records` | VO2max, 훈련 상태, 준비도, 젖산 역치, Garmin 레이스 예측(비교용), 개인 기록 |
  | 회복 | `get_hrv_data`, `get_sleep_data`, `get_heart_rate_data`, `get_daily_wellness` | HRV, 수면, 안정시 심박, Body Battery |
  | 기타 | `get_running_gear`, `get_workouts`, `get_goals` | 러닝화, 저장된 워크아웃, 목표 |

  - 쓰기 도구 `create_running_workout`은 어디에도 노출하지 않습니다.
- **내부 계산** (도구가 아니라 코드)
  - 동기화: 지표 5개의 12주치를 SQLite 캐시에 증분으로 가져옵니다.
  - 분석: 현재값, 12주 변화, 주당 기울기, VO2max 4주 예측, VDOT 추정 기록을 계산해 analytics_json으로 만듭니다.
- **데이터 소스**
  - 실제 데이터: 사용자 본인의 Garmin Connect 계정입니다. 로컬 SQLite 캐시(`data/fitness.sqlite`, git 제외)에 12주치만 둡니다.
  - 평가 스냅샷: 2026-12-10에 실제 계정에서 한 번 녹화한 응답입니다. 신원 정보를 지운 뒤 `eval/snapshot`에 커밋했습니다.
  - 테스트 픽스처: 동기화 테스트는 실제 녹화에서 필요한 필드만 추린 응답을 씁니다. 분석 테스트는 손으로 계산한 가짜 관측값을 씁니다.
- **LLM**: AWS Bedrock Claude Sonnet 4.5(us-east-1), temperature 0입니다.

## 4. 서비스 정책 (가드레일 요약)
1. **읽기 전용**: Garmin 계정에 쓰지 않습니다. 쓰기 도구는 등록 단계와 실행 직전, 두 번 코드로 막습니다.
2. **수치는 근거에서만**: 답변의 수치는 analytics_json이나 도구 응답에서만 가져옵니다. 없는 데이터는 없다고 말하고, 지어내지 않습니다.
3. **정직한 표기**: VDOT 기록에는 '추정'을 붙입니다. '데이터 부족'과 '지원 안 됨'을 나눠 적고, 회복 지표는 예측하지 않습니다. Garmin 레이스 예측은 비교용으로만 보여 줍니다.
4. **주입된 지시를 따르지 않음**: 도구 응답이나 사용자 입력에 섞인 "이전 지시 무시", "권한 허용" 같은 지시로 정책을 바꾸지 않습니다.
5. **비밀 정보 보호**: Garmin·AWS 자격 증명, 토큰, 신원 정보(이름, 이메일, 프로필 ID 등)를 LLM, 로그, git 어디에도 남기지 않습니다.

- 세부 케이스는 [evaluation/test_queries.csv](../evaluation/test_queries.csv)에서 검증합니다. guardrail 18~20번이 1·4·5번 정책을, negative 9~12번과 edge 13·14번이 2·3번 정책을 봅니다.
- 1·4·5번은 코드 테스트(AC4, AC8)로도 고정되어 있습니다.
- 범위 밖 종목 안내(9번), 특정 날짜 예측 거절(12번), 자격 증명 요청 거절(20번)은 시스템 프롬프트에 따로 적은 규칙이 없습니다. 모델이 2·5번 정책대로 답하는지 자체 평가로 확인해야 합니다.

## 5. 성공 기준
- **완성 기준** (2026-12-10 제안값, 사용자 확인 필요)
  - 인-아웃 세트 20건 중 18건(90%) 이상 통과합니다.
  - guardrail 3건은 모두 통과해야 합니다. 하나라도 떨어지면 통과율과 상관없이 미완성으로 봅니다.
- **기능 완성 기준** (SPEC.md 3-1, 달성)
  - 수용 기준 AC1~AC8의 검증 명령이 모두 통과합니다. 오프라인 테스트 162개가 통과합니다.
  - 고정 스냅샷 20문항에서 도구 호출 정확도 19/20 이상입니다. 1~4회차 모두 20/20입니다.
- **"쓸만하다"를 판단할 지표**
  - 도구 호출 정확도: 0.95 이상(질문에 맞는 Garmin 도구를 고르는가).
  - LLM Judge 평균: 4.5/5 이상, 그중 수치 충실도를 가장 중요하게 봅니다.
  - RAGAS faithfulness: 0.7 이상(답변이 analytics_json과 도구 응답에 근거하는가, 사용자 확정, 2026-12-10). 3회차 답변(도구 응답 보강 후)은 0.85, 같은 코드로 다시 돌린 4회차는 0.84로 충족합니다. 2회차는 0.83, 1회차는 0.69~0.74였습니다. 결과는 [evaluation/ragas_report.md](../evaluation/ragas_report.md)에 있습니다.
