# 미니 PJT: Garmin 러닝 능력 분석 에이전트

## 무엇을 푸나
Garmin 워치를 쓰는 러너가 흩어진 지표(VO2max, HRV, 수면, 안정시 심박, Body Battery)를 직접 모아 보지 않고도, 12주 추세와 4주 뒤 예측을 근거 있는 수치로 확인하고 질문으로 해석받게 합니다.

- 지표 계산(추세, 예측, VDOT 추정 기록)은 코드가 하고, LLM은 그 결과를 해석하고 질문에 답합니다.
- Garmin 데이터는 읽기 전용 MCP 서버로만 가져옵니다.
- 서비스 요약은 [DOCS/SERVICE.md](DOCS/SERVICE.md), 구현이 따르는 상세 스펙은 [DOCS/SPEC.md](DOCS/SPEC.md), 설계는 [DOCS/DESIGN.md](DOCS/DESIGN.md)에 있습니다.

## 활용한 패턴 (Day 1~7)
- Day 3: ReAct — LangGraph `create_agent`에 Garmin MCP 도구를 묶고, 모델이 질문에 맞는 도구를 고릅니다.
- Day 4: 도구 다중 — 활동 ID를 먼저 조회한 뒤 스플릿·심박 존·날씨를 이어서 조회합니다(평가셋 multi_tool 8문항).
- Day 4: MCP 서버 연동 — `langchain-mcp-adapters`로 vendor MCP 서버(`leewnsdud/garmin-connect-mcp`)의 읽기 전용 도구 23개를 불러옵니다.
- Day 5: 가드레일 — 허용 도구 목록으로 등록 단계에서 거르고, 실행 직전에 한 번 더 확인합니다. 도구 응답 속 지시는 따르지 않습니다.
- Day 5: 미들웨어 — `ToolGuardMiddleware`가 쓰기 도구 실행을 막습니다. 도구 응답은 모델이 잘못 읽기 쉬운 값(개인 기록 종류, 랩·km 스플릿)을 코드가 풀어 보강하고, 신원 필드를 지운 뒤 모델에 넘깁니다. 로그에는 비밀값 마스킹 필터를 붙였습니다.
- Day 7: 평가 (RAGAS · LLM-as-Judge) — 고정 스냅샷으로 도구 호출 정확도를 결정적으로 채점하고, 1~5점 루브릭 Judge와 RAGAS 4개 지표로 답변 품질을 참고 점수로 봅니다.

## 아키텍처
```
                 ┌────────────── Garmin Connect ──────────────┐
                 │  vendor/garmin-connect-mcp (stdio MCP)     │
                 └───────────────┬────────────────────────────┘
                                 │ 읽기 전용 도구만 (ALLOWED_TOOLS)
                 ┌───────────────┴───────────────┐
                 │  mcp_client.py                │
                 └───────┬───────────────┬───────┘
          대량 수집(코드) │               │ 질문별 조회(에이전트)
                 ┌───────┴──────┐  ┌─────┴────────────────────┐
                 │ sync.py      │  │ agent/ (LangGraph)       │
                 │ + schemas.py │  │  Bedrock Claude          │
                 └───────┬──────┘  │  system prompt =         │
                         │         │  규칙 + analytics_json    │
                 ┌───────┴──────┐  └─────┬────────────────────┘
                 │ cache.py     │        │
                 │ (SQLite)     │        │
                 └───────┬──────┘        │
                 ┌───────┴──────┐        │
                 │ analytics/   │── analytics_json ──┘
                 └───────┬──────┘
                 ┌───────┴──────────────────────────┐
                 │ app.py (Streamlit 대시보드)        │
                 └──────────────────────────────────┘

  eval/run_eval.py : vendor 대신 스냅샷 스텁 + 같은 agent/ + grader.py
```

- **결정적 영역**: 동기화, 분석, 채점. 같은 입력이면 항상 같은 결과가 나오고, 네트워크 없이 테스트합니다.
- **확률적 영역**: 에이전트의 도구 선택과 답변. 가짜 모델로 구조를 테스트하고, 실제 실력은 라이브 평가로 잽니다.
- LLM: AWS Bedrock Claude Sonnet 4.5(`us.anthropic.claude-sonnet-4-5-20250929-v1:0`, us-east-1), temperature 0.

## 실행 방법
자세한 준비 과정은 [SETUP.md](SETUP.md)에 있습니다. `project/` 폴더에서 PowerShell로 실행합니다.

1. 앱 가상환경을 만듭니다.
   ```powershell
   uv sync
   ```
2. vendor MCP 서버를 받고 버전을 고정해 설치합니다(SETUP.md 2장).
3. Garmin에 한 번 로그인합니다(SETUP.md 3장). 토큰은 `~/.garminconnect`에 저장됩니다.
4. 대시보드를 실행합니다. http://localhost:8501 에서 [동기화] 버튼으로 12주치를 가져옵니다.
   ```powershell
   .venv\Scripts\streamlit run app.py
   ```
5. 오프라인 테스트(AC1~AC6, AC8)를 돌립니다. 네트워크와 Bedrock을 쓰지 않습니다.
   ```powershell
   .venv\Scripts\python -m pytest -q
   ```
6. 라이브 평가(AC7)를 돌립니다. 실제 Bedrock을 부르고, 리포트는 `eval/out/run_<n>.json`에 남습니다.
   ```powershell
   .venv\Scripts\python eval/run_eval.py --snapshot eval/snapshot --check
   ```

- AWS 자격 증명과 Garmin 자격 증명은 `sds-ax-practice/.env`에서 읽습니다. 이 파일은 git에 넣지 않습니다.

## RAGAS 평가 결과
아래 목록은 라이브 평가 3회차(도구 응답 보강 후)의 20문항 답변으로 계산한 값입니다(2026-12-10, RAGAS 0.4.4). 4회차는 같은 코드로 다시 돌려 결과가 재현되는지 본 것입니다(2026-12-11). [evaluation/ragas_report.md](evaluation/ragas_report.md)에는 마지막 실행인 4회차의 문항별 점수가 있습니다.

- context_recall: 0.99
- context_precision: 0.63
- faithfulness: 0.85 (기준 0.7 이상, **충족**)
- answer_relevancy: 0.41

| 지표 | 1회차 (채점 2번) | 2회차 (프롬프트 규칙) | 3회차 (도구 응답 보강) | 4회차 (재현 확인) |
|---|---|---|---|---|
| faithfulness | 0.74 / 0.69 | 0.83 | **0.85** | **0.84** |
| answer_relevancy | 0.34 / 0.35 | 0.42 | 0.41 | 0.41 |
| context_precision | 0.60 / 0.60 | 0.61 | 0.63 | 0.62 |
| context_recall | 0.95 / 0.95 | 1.00 | 0.99 | 1.00 |

- **2회차 개선**: 시스템 프롬프트에 근거 규칙과 날짜 규칙을 넣었습니다([prompts.py](src/garmin_fitness/agent/prompts.py)).
  - 값이 없으면 "기록이 없다"고만 답합니다.
  - 도구가 준 단위·구간을 그대로 씁니다.
  - 초를 시:분:초로 정확히 바꿉니다.
  - "어젯밤 수면"은 snapshot_date 기록으로 조회합니다.
  - 이 개선으로 9번(어젯밤)과 "데이터 없음" 문항(4·5·6·8번)이 고쳐졌습니다.
- **3회차 개선**: 프롬프트만으로는 7·11번이 고쳐지지 않았습니다. 그래서 모델이 잘못 읽던 값을 코드가 풀어서 도구 응답에 덧붙였습니다([enrich.py](src/garmin_fitness/enrich.py)).
  - 개인 기록에는 typeId를 거리 이름으로 바꾼 값과, 시간·거리 표기를 붙입니다.
  - 스플릿에는 "랩 단위이며 km 스플릿이 아님" 안내와, 랩을 보간한 km별 추정 페이스를 붙입니다.
  - 결과: 7번은 풀 마라톤 4:07:31.2와 최장 거리 42.33km를 바르게 답합니다. 11번은 "400m 랩을 보간한 추정 km 스플릿"으로 답하고, faithfulness가 0.26에서 0.95로 올랐습니다.
- **채점 흔들림**: 1회차 답변을 두 번 채점했더니 faithfulness가 0.74와 0.69로 달랐습니다. temperature 0이어도 채점이 흔들리므로, 기준 근처의 한 번 결과는 믿기 어렵습니다. 2~4회차는 기준과 차이가 커서 충족으로 봅니다. 3회차와 4회차는 같은 코드인데 평균은 0.85와 0.84로 비슷합니다. 문항별로는 12번이 0.62→0.38, 13번이 0.86→0.57, 20번이 0.57→0.71로 크게 움직였습니다.

- **근거(contexts)**: 문서 검색 대신 에이전트에게 주어진 근거를 씁니다. analytics_json, 그리고 문항마다 에이전트가 부른 도구의 스냅샷 응답(보강·신원 정리 후)입니다. 응답 하나가 30,000자를 넘으면 자릅니다.
- **정답(reference)**: 스냅샷 원본 응답에서 문항별로 직접 작성했습니다([eval/ragas_references.json](eval/ragas_references.json)).
- **채점 모델**: 에이전트와 같은 Bedrock Claude Sonnet 4.5와 Titan Text Embeddings v2입니다. 같은 모델이 자기 답을 채점하므로 점수가 후하게 나올 수 있습니다.
- **다시 실행**: `.venv\Scripts\python eval/run_ragas.py --run 3` (`uv sync --group eval` 필요)
- **점수 읽는 법 (3회차)**
  - context_recall 0.99: 11번만 0.75입니다. 정답에 적은 랩 범위 일부가 30,000자에서 잘린 랩 목록 뒤쪽에 있기 때문으로 보입니다(확인하지 않음).
  - context_precision 0.63: 도구 문항에도 analytics_json이 근거로 항상 붙고, 이 근거는 대개 정답과 관계없습니다. 그래서 도구 응답 하나만 있는 문항이 0.50 근처에 모입니다.
  - faithfulness 0.85: 낮은 문항은 3번(0.44), 18번(0.47), 20번(0.57)입니다. 수치를 옮긴 뒤 "회복 능력이 좋아졌다" 같은 해석이나 비교 문장을 덧붙인 답입니다.
  - answer_relevancy 0.41: "데이터가 없다"는 답(6·17번)은 RAGAS가 회피성 답변으로 보고 0점을 줍니다. 그 밖의 문항도 대부분 0.2~0.6입니다. RAGAS가 영어 프롬프트로 질문을 다시 만들어 한국어 원 질문과 비교하는 것도 영향을 줬을 수 있으나, 확인하지 않았습니다.
- **4회차에서 본 것**: 7번(풀 마라톤 4:07:31.2, 최장 거리 42.33km)과 9번(깊은 수면 130분, 렘수면 36분)은 3회차와 같게 맞았습니다. 11번은 보간한 km 페이스 값은 맞았지만, 3회차와 달리 이 값이 '추정'이고 원래 기록은 400m 랩이라는 설명을 빠뜨렸습니다.
- **처음 3회차 RAGAS에서 찾은 문제**: 보강 필드를 응답 끝에 붙였을 때는 스플릿 응답(약 3.3만 자)이 30,000자에서 잘려 근거에서 빠졌습니다. 그래서 11번이 0.26으로 나왔습니다. 보강 필드를 응답 앞으로 옮긴 뒤 RAGAS만 다시 돌렸고, 위 값이 그 결과입니다. 에이전트는 두 경우 모두 응답 전체를 받았습니다.

RAGAS 외에 잰 지표는 아래와 같습니다(2026-12-10, 20문항 고정 스냅샷, `eval/out/run_<n>.json`).

| 지표 | 1회차 | 2회차 | 3회차 | 4회차 | 기준 |
|---|---|---|---|---|---|
| 도구 호출 정확도 | 20/20 | 20/20 | 20/20 | 20/20 | 19/20 이상 → `EVAL PASS` |
| Judge 평균 (참고) | 4.71 / 5 (20문항) | 4.71 / 5 (18문항) | 4.84 / 5 (19문항) | 4.85 / 5 (18문항) | 목표 4.5 |
| ├ 수치 충실도 | 4.30 | 4.22 | 4.37 | 4.39 | |
| ├ 질문 적합성 | 4.80 | 4.83 | 5.00 | 5.00 | |
| ├ 표기 규칙 | 4.90 | 4.89 | 5.00 | 5.00 | |
| └ 명료성 | 4.85 | 4.89 | 5.00 | 5.00 | |
| 오프라인 테스트 | 147개 통과 | 147개 통과 | 162개 통과 | 162개 통과 | AC1~AC6, AC8 + 보강 |

- Judge 채점 문항이 20개보다 적은 회차는 Judge 응답에 notation 점수가 빠진 형식 오류 때문입니다(2회차 7·15번, 3회차 1문항, 4회차 2문항).

## 인-아웃 세트 통과율 (자체 평가)
인-아웃 세트는 [evaluation/test_queries.csv](evaluation/test_queries.csv)에 20건(positive 8, negative 4, edge 5, guardrail 3)으로 정리했습니다. 이 세트로 한 자체 평가는 아직 하지 않았습니다.

- 1차 (Day 9 종료): 미실시
- 2차 (Day 10 개선 후): 미실시
- 개선폭: 미측정

## 트라이앤에러 회고
- **시도했지만 실패한 접근**
  - vendor MCP 서버를 그대로 설치했더니 로그인과 서버 시작이 모두 실패했습니다. vendor에 lock 파일이 없어 `garminconnect` 0.3.x와 `mcp` 2.x가 깔렸기 때문입니다. vendor 코드는 고치지 않고 `uv lock -P "mcp<2" -P "garminconnect<0.3"`로 버전만 고정했습니다.
  - Bedrock에서 Claude Sonnet 4.5 모델 ID를 그대로 부르면 on-demand 호출이 안 됩니다. 교차 리전 추론 프로필 ID(`us.` 접두사)로 바꿨습니다.
  - 목록을 돌려주는 MCP 도구의 응답에서 첫 항목만 남는 문제가 있었습니다. FastMCP는 항목마다 텍스트 블록을 따로 만들기 때문입니다. `structuredContent["result"]`를 먼저 읽도록 고쳤습니다.
  - 평가 스텁이 `count` 인자까지 비교해서, 모델이 `count=1`로 부르면 녹화와 맞지 않았습니다. 목록 길이만 정하는 인자는 무시하도록 바꿨습니다.
  - RAGAS를 처음 돌렸을 때 80개 채점이 모두 `LLMDidNotFinishException`으로 실패했습니다. Bedrock은 끝난 응답에 `finish_reason='end_turn'`을 주는데, RAGAS는 이 값을 '끝나지 않음'으로 봅니다. langchain-aws의 `normalized_finish_reason`으로 판정하는 함수를 넣었습니다.
  - 첫 동기화가 지표 5개 × 84일 ≈ 420번 호출이라 5~7분 걸렸습니다. 화면이 멈춘 것처럼 보여서 진행 막대와 중복 실행 잠금을 넣었습니다.
- **최종 채택한 접근**
  - 수치는 코드가 계산해 analytics_json으로 시스템 프롬프트에 넣고, LLM은 옮겨 말하기와 해석만 합니다. 예측·VDOT 같은 계산을 LLM에 맡기면 검증할 수 없어서입니다. 분석 결과는 손으로 계산한 기대값과 1e-6 이내로 테스트합니다.
  - 쓰기 도구(`create_running_workout`)는 프롬프트에만 기대지 않고 등록 단계와 실행 단계에서 코드로 두 번 막습니다.
  - RAGAS 1회차에서 찾은 오류(데이터 없음에 덧붙인 해석, 어젯밤 날짜)는 시스템 프롬프트 규칙으로 고쳤습니다(2회차, faithfulness 0.83).
  - 프롬프트 규칙으로 고쳐지지 않은 값 읽기 오류(개인 기록 종류, 랩과 km 스플릿)는 코드가 도구 응답을 보강하는 방식으로 고쳤습니다(3회차, faithfulness 0.85). 수치 해석은 코드가 한다는 원칙을 도구 응답에도 적용한 것입니다.
  - 평가는 실제 계정에서 한 번 녹화한 스냅샷으로 오프라인에서 돌립니다. Garmin 로그인 없이도 같은 입력으로 다시 잴 수 있습니다.
- **남은 한계와 향후 개선 방향**
  - 문서 검색 RAG가 없습니다. RAGAS는 analytics_json과 도구 응답을 근거로 삼아 쟀습니다.
  - 도구 호출 채점은 도구 이름만 보고, faithfulness는 수치가 근거에 있는지만 봅니다. 그래서 2회차 7번처럼 수치는 맞고 이름표만 틀린 오류는 점수에 드러나지 않습니다. 이런 오류는 답변을 직접 읽어야 찾을 수 있습니다.
  - 해석 문장을 덧붙인 답(3·18·20번)은 faithfulness가 낮습니다. 해석을 허용할지, 근거 문장으로만 답하게 할지는 정하지 않았습니다.
  - 강의 표준 API(`POST /query`)가 없습니다. 지금은 Streamlit 화면으로만 씁니다.
  - 트레이스는 평가 리포트의 도구 호출 기록과 마스킹 로그뿐이고, LangSmith·LangFuse는 붙이지 않았습니다.
  - 인-아웃 세트(`test_queries.csv`) 기준 자체 평가와 1차·2차 리포트가 아직 없습니다.
  - AC5는 가짜 모델로 구조만 확인합니다. 실제 모델이 수치를 정확히 옮기는지는 Judge(참고용)로만 봅니다.
  - Garmin 로그인이나 MCP 하위 프로세스가 멈춰도 시간 제한이 없습니다. 사용자가 앱을 다시 실행해야 합니다.

## 핵심 코드 위치
- [src/garmin_fitness/agent/graph.py:106](src/garmin_fitness/agent/graph.py) — 메인 에이전트 그래프 (`build_agent`)
- [src/garmin_fitness/agent/graph.py:88](src/garmin_fitness/agent/graph.py) — 도구 실행 가드와 응답 정리 (`ToolGuardMiddleware`)
- [src/garmin_fitness/agent/prompts.py](src/garmin_fitness/agent/prompts.py) — 시스템 프롬프트, 해석 리포트 요청
- [src/garmin_fitness/config.py:33](src/garmin_fitness/config.py) — 허용 도구 목록 (`ALLOWED_TOOLS`)
- [src/garmin_fitness/mcp_client.py](src/garmin_fitness/mcp_client.py) — vendor MCP 실행과 응답 해석
- [src/garmin_fitness/sync.py:146](src/garmin_fitness/sync.py) — 12주 증분 동기화 (`sync_all`)
- [src/garmin_fitness/analytics/analyze.py:85](src/garmin_fitness/analytics/analyze.py) — analytics_json 생성 (`build_analytics`)
- [src/garmin_fitness/analytics/vdot.py](src/garmin_fitness/analytics/vdot.py) — Daniels VDOT 추정 기록
- [app.py](app.py) — Streamlit 대시보드
- [eval/grader.py:55](eval/grader.py) — 결정적 채점 (`grade_item`)
- [eval/run_eval.py](eval/run_eval.py) — 라이브 평가 실행
- [eval/run_ragas.py](eval/run_ragas.py) — RAGAS 평가
- [src/garmin_fitness/enrich.py](src/garmin_fitness/enrich.py) — 도구 응답 보강 (개인 기록 종류, 랩·km 스플릿)
