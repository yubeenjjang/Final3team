# Festival Agent 혼잡도 Auto-Healing 최종 검증 보고서

작성일: 2026-12-03 · 작업 브랜치: `yubeen` · 발표 대상: 12월 8일 중간 발표

> **검증 범위:** 실제 OpenAI Judge가 시연용 모의 혼잡 관측을 판단하고 재조회하는 흐름을 검증했다. 실제 서울시 API 장애나 서울시 원본 데이터 복구를 검증한 결과는 아니다.

## 1. 왜 필요한가

축제 주변 혼잡도는 시간이 지나면 의미가 바뀐다. 예를 들어 50분 전의 `보통`을 현재 혼잡으로 답하면 방문자는 이미 붐비는 구역을 안전하다고 오해할 수 있다. 이 기능은 관측 시각을 확인하고, **45분을 넘긴 자료를 현재 혼잡으로 안내하지 않도록** 한다. 한 번 재조회해 최신 자료를 얻으면 안내하고, 자료가 없거나 여전히 오래됐으면 확인 불가를 알린다.

이때 혼잡도는 축제장 **주변 관측 구역**의 정보다. 행사장 내부나 귀갓길 전체의 혼잡을 보증하지 않는다.

## 2. 구성과 처리 흐름

| 구성요소 | 역할 |
| --- | --- |
| A06 챗봇 API | 질문 접수, `queued → running → succeeded/failed` 상태와 최종 답변 반환. 로컬 OpenAI 모드는 두 번째 상태 조회에서 Agent 실행. |
| Festival Agent | 축제 맥락과 질문을 받아 `get_crowd` 호출, 오래된 결과를 Auto-Healing 그래프로 전달, 검증된 답변 또는 확인 불가 안내 생성. |
| 혼잡도 API | 축제별 주변 혼잡 조회. 재조회는 `recheck=true`와 내부 인증 토큰을 검사. |
| OpenAI Judge | 관측 시각·기준 시각·축제 ID·구역 코드만 보고 `recheck` 또는 `abstain`과 이유를 구조화해 반환. |
| 검증 그래프 | 재조회 횟수·도구 호출 한도를 지키고 동일 축제·관측 구역, 출처, 시각, 신선도를 검사. |

```mermaid
flowchart TD
  U[사용자: 축제 주변 혼잡 질문] --> A[A06: 요청 접수와 실행 상태]
  A --> F[Festival Agent]
  F --> T[get_crowd: 최초 조회]
  T --> V{관측이 45분 이내인가?}
  V -- 예 --> R[검증된 주변 혼잡 안내]
  V -- 아니오 --> J[실제 OpenAI Judge: 재조회 판단]
  J -- 보류 또는 판단 실패 --> N[혼잡 확인 불가 안내]
  J -- 재조회 --> Q[get_crowd: recheck=true, 내부 인증]
  Q --> C{같은 축제·구역이고 새 관측이 신선한가?}
  C -- 예 --> R
  C -- 아니오 --> N
  R --> A
  N --> A
  A --> U
```

### 판단·재조회 정책

- `backend/agents/crowd_recheck.py`의 `_reading()`은 관측 시각과 현재 시각의 차이가 **45분 초과**이면 오래된 자료로 판정한다. 시간대가 없거나 미래 시각이면 무효로 본다. 이 파일의 `run_crowd_recheck()`는 독립 리허설이며, A06 실제 경로는 `festival_graph.py`를 사용한다.
- `backend/agents/festival_graph.py`의 `reflect_crowd()`가 실제 Judge 결과를 검사한다. `decision=recheck`, `reason=stale`일 때만 `recheck_crowd()`로 이동한다.
- 재조회는 한 번이다. `verify_crowd()`는 축제 ID, 서울시 혼잡 출처, 관측 구역 코드, 새 관측 시각, 45분 신선도 및 도구 호출 한도를 확인한다. 같은 시간 또는 다른 구역의 결과는 복구로 인정하지 않는다.
- 재조회가 `source_error`로 실패하거나 다시 `stale`이면 오래된 등급을 안내하지 않고 “현재 축제 주변 혼잡은 확인할 수 없습니다”라고 답한다.

## 3. 구현 위치

| 파일·함수 | 역할 |
| --- | --- |
| `backend/agents/festival_agent.py` · `run()`, `heal_stale_crowd()` | 최초 결과 감지, Judge·그래프 연결, 답변 차단 및 모의 데이터 표시. |
| `backend/agents/crowd_reflection_model.py` · `generate_crowd_reflection()` | 실제 OpenAI 구조화 판단 요청. 입력을 축제·구역·관측 시각으로 제한. |
| `backend/agents/festival_graph.py` · `reflect_crowd()`, `recheck_crowd()`, `verify_crowd()` | 한 번 재조회와 복구 검증. |
| `backend/agents/tools/__init__.py` · `ToolExecutor.execute()` | 내부 API 도구 호출, 재조회 인증 토큰 및 시연 시나리오 헤더 전달. |
| `backend/api/routers/festivals/info.py` · `get_crowd()` | 혼잡도 API 및 내부 재조회 인증. 시연 요청은 로컬·mock·요청 ID·대상 축제 조건도 검사. |
| `backend/api/services/mock_festival_info.py` · `get_crowd()` | 시연에서만 현재 기준 50분 전 또는 3분 전 모의 관측 생성. |
| `backend/api/services/mock_assistant.py` · `get_run()` | A06 로컬 실행 상태 관리. 첫 조회는 `running`, 다음 조회가 실제 Agent를 실행. |
| `frontend/src/components/AssistantLauncher.tsx` | 축제 상세에서 챗봇으로 이동할 때 `festival_id`를 URL에 전달. 일반 서비스에도 필요한 연결. |
| `frontend/src/features/assistant/chatbot/AssistantHub.tsx` | URL의 축제 ID를 질문 요청 맥락에 전달. |
| `frontend/src/features/assistant/chatbot/api.ts` | A06 요청과 폴링. 시연용 고정 요청 ID와 긴 개별 조회 타임아웃은 개발 환경·명시적 플래그·대상 축제·정확한 첫 질문에만 적용. |

## 4. API 시연 검증: 실제 LLM + 모의 관측

기존 `FESTIVAL_AUTOHEALING_A06_DEMO_RESULT_2026-12-03.md`의 검증 기록에 따르면 서울빛초롱축제(`fst_01M835B57450M888RBNEFVRWWA`)를 대상으로 세 시나리오를 A06 API에서 실행했다. 최초 `get_crowd`는 약 50분 전 모의 관측이었다. 실제 OpenAI Judge는 세 경우 모두 45분 기준 초과를 이유로 `recheck`를 반환했다. `recheck=true`는 같은 축제·구역에 대해 한 번만 호출됐다.

| 시나리오 | 재조회 | 최종 처리 | `get_crowd` | 성찰 LLM 토큰* | A06 인프로세스 실행 | 8001 HTTP 실행 |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| 복구 성공 | 같은 `POI009`, 약 3분 전, `ok` | 주변 혼잡 `보통`과 관측 시각·출처·모의 표시 | 2회 | 424 | 6.48초 | 12.56초 |
| 복구 실패 | `source_error`, `unavailable` | 혼잡 확인 불가, 오래된 등급 차단 | 2회 | 411 | 6.62초** | 6.47초 |
| 반복 장애 | 다시 약 50분 전, `stale` | 혼잡 확인 불가, 추가 재조회 없음 | 2회 | 395 | 4.33초 | 5.60초 |

\* 성찰 Responses 호출만의 토큰이다. 첫 Chat Completions 호출의 토큰은 당시 Agent 결과에 노출되지 않아 전체 LLM 사용량은 미확인이다.
\** 실패 시나리오의 토큰·시간은 잘린 출력 때문에 같은 시나리오를 한 번 더 실행해 수집한 값이다.
세 경우 모두 `is_mock=true`와 시연용 모의 데이터 안내가 유지됐다. 8001 검증 후 원래 8001 서버를 복원했다. 이전 API 검증은 모의 공급자와 사용량 제한으로 서울시·TMAP·카카오 데이터 API 호출 0회를 유지했다. 이번 최종 정리에서는 외부 데이터 API나 OpenAI를 추가 호출하지 않았다.

## 5. 브라우저 최종 검증: 확인된 범위와 미확인 증거

사용자가 제공한 브라우저 실행 결과는 다음과 같다. 기존 저장 파일과 실행 로그에서 이 특정 요청의 원시 Judge·도구 응답은 찾지 못했다. 따라서 아래 수치는 **브라우저 검증 전달값**이며, 4절의 별도 API 실험 증거와 혼동하지 않는다.

| 항목 | 전달된 브라우저 결과 | 독립 확인 상태 |
| --- | --- | --- |
| 축제·질문 | 서울빛초롱축제, “서울빛초롱축제 주변 혼잡도를 알려줘” | 요청 ID·run ID를 포함한 저장 로그 없음 |
| 요청 ID / 실행 ID | `req_20261203browserdemo0000001` / `run_01M8XB1TAWWRJBY1RDSRJVTAH1` | 식별자만 전달받음 |
| A06 상태 | `queued → running → succeeded` | 브라우저 결과로 전달받음 |
| `get_crowd` | 2회 모두 성공 | 호출 횟수만 전달받음; 각 원시 응답은 미확인 |
| Agent 실행 시간 | 약 9.89초 | 브라우저 결과로 전달받음 |
| 최종 관측 | `2026-12-03T15:53:53.328966+09:00`, `보통` | 최종 표시값으로 전달받음; 당시 기준 시각은 미확인 |
| `is_mock`·안내 | `true`, 모의 데이터 안내 출력 | 브라우저 결과로 전달받음 |
| 첫 관측 시각·경과 시간·45분 초과 | 해당 요청의 원시 기록 없음 | **미확인**. 코드상 시연 최초 자료는 약 50분 전으로 생성됨 |
| 해당 요청의 Judge 결정·이유 | 원시 판단 기록 없음 | **미확인**. 별도 API 검증에서 실제 Judge의 `recheck/stale` 확인 |
| 재조회 인증·같은 구역·최종 신선도 | 해당 요청의 원시 도구 응답 없음 | **미확인**. 코드와 별도 API 검증에서는 확인 |

브라우저의 최종 답변 생성은 코드상 재조회 검증을 통과한 결과를 `festival_agent.py`가 모의 데이터 문구와 함께 반환하는 흐름이다. 다만 이 특정 `run_id`의 내부 전이 기록이 없으므로 그 과정을 직접 관측했다고 주장하지 않는다. A06 로컬 모드는 실행 상태를 메모리에 보관하고, 현재 서버 로그는 파일이 아닌 터미널에 연결되어 있다. 접근 토큰 없이 과거 실행의 상세 상태를 다시 읽을 수 없다.

### 프론트 연결 문제와 해결

처음에는 축제 상세에서 챗봇으로 진입할 때 축제 ID가 A06 요청에 전달되지 않아 Agent가 대상 축제를 확정할 수 없었다. `AssistantLauncher`가 상세 URL의 축제 ID를 `/assistant?festival_id=...`로 전달하고, `AssistantHub`가 이를 `askAssistant()`의 `context.festival_id`로 넘기도록 수정했다. 이 연결은 시연 전용이 아니라 일반 축제 상세 질문에도 필요하다.

고정 `request_id`는 시연 서버의 단일 요청 설정을 맞추기 위한 개발 전용 값이다. 이번 최종 수정에서는 **정확한 시연 질문의 첫 요청**에만 적용하고 다른 질문·이어지는 대화에는 새 ID를 사용한다. 그래도 플래그가 켜진 상태에서 동일한 시연 질문을 여러 번 새로 시작하면 같은 ID가 재사용될 수 있으므로, 새 시연마다 서버·프론트 설정의 ID를 함께 바꿔야 한다.

## 6. 테스트와 변경 상태

- 이전 Auto-Healing 구현 검증: Agent·A06 회귀 **190 passed, 3 skipped**, 혼잡도 회귀 **59 passed**. 건너뛴 3개는 실제 OpenAI opt-in 테스트이며 별도 실실행에서 세 시나리오를 확인했다.
- 이번 최종 정리: 프론트 TypeScript `tsc --noEmit` **통과**. Vitest 전체 **176 passed, 1 failed**. 실패는 `src/lib/tokens.test.ts`가 관리자 화면 4개 파일의 기존 원시 색상값을 찾은 것으로, 이번 챗봇 변경 파일과 무관하다. 챗봇 `AssistantHub.test.tsx`는 통과했다.
- 이번 변경: 프론트 `api.ts`의 시연 질문 범위 축소, 이 보고서 추가. 축제 ID 전달을 위한 `AssistantLauncher.tsx`, `AssistantHub.tsx` 미커밋 변경은 유지한다. 기존 사용자 소유 `.tmp/`, `결과:`, `대상:`은 변경하지 않았다.
- API 8001·프론트 3001 서버와 DB는 중단하거나 설정을 변경하지 않았다. 현재 실행 프로세스에는 시연 플래그가 켜져 있다. 저장소 `.env`의 기본 설정과 실행 중 프로세스 환경은 별개다.

## 7. 12월 8일 발표 시연 절차

1. 실행 중인 8001 API와 3001 프론트가 사용할 축제 ID, 시나리오 `recovered`, 동일한 고유 요청 ID를 확인한다. **현재 서버가 실행 중이면 다시 띄우지 않는다.** 비밀 토큰과 API 키는 화면·문서·발표 자료에 표시하지 않는다.
2. 브라우저에서 서울빛초롱축제 상세 페이지를 연다. `AI에게 물어보기`를 누른 후 주소의 `festival_id`가 대상 ID인지 확인한다.
3. 새 대화에서 “서울빛초롱축제 주변 혼잡도를 알려줘”를 한 번 질문한다. 상태 `queued → running → succeeded`, 최종 관측 시각, `보통`, “시연용 모의 데이터” 표시를 보여 준다.
4. 설명할 때는 처음 약 50분 전 관측을 그대로 답하지 않고, 실제 LLM이 재조회를 판단해 약 3분 전 모의 관측으로 답했다는 **별도 API 검증 증거**를 함께 제시한다. 브라우저 요청 자체의 Judge 로그는 미확인이라고 밝힌다.
5. 실패·반복 장애는 사용자 답변에 “확인할 수 없습니다”가 표시되고, 오래된 `보통`을 현재 정보로 안내하지 않는 API 검증 결과를 제시한다. 실제 운영 데이터로 시연하지 않는다.

### 재현용 실행 예시 — 서버가 꺼져 있을 때만

아래는 발표용 로컬 환경 예시다. 현재 실행 중인 8001·3001을 중단하거나 중복 실행하지 않는다. 비밀값은 기존 비공개 루트 `.env`에서 읽는다.

```bash
cd ~/work/Final3team-yubeen/backend
set -a; source ../.env; set +a
export APP_ENV=local FESTIVAL_DATA=db CROWD_PROVIDER=mock CROWD_SEOUL_DAILY_LIMIT=0
export ROUTE_PROVIDER=mock ASSISTANT_PROVIDER=openai UTIC_ENABLED=false
export ASSISTANT_ALLOW_MOCK_DATA=0 ASSISTANT_FESTIVAL_RUNNER=agents.festival_agent:run
export ASSISTANT_INTERNAL_API_BASE=http://127.0.0.1:8001/api/v1
export ASSISTANT_CROWD_DEMO_ENABLED=true ASSISTANT_CROWD_DEMO_SCENARIO=recovered
export ASSISTANT_CROWD_DEMO_FESTIVAL_ID=fst_01M835B57450M888RBNEFVRWWA
export ASSISTANT_CROWD_DEMO_REQUEST_ID="replace-with-unique-request-id"
uv run --with-requirements api/requirements.txt --with-requirements requirements-dev.txt \
  python -m uvicorn api.main:app --host 127.0.0.1 --port 8001
```

```bash
cd ~/work/Final3team-yubeen/frontend
NEXT_PUBLIC_CROWD_DEMO_ENABLED=true \
NEXT_PUBLIC_CROWD_DEMO_REQUEST_ID="replace-with-unique-request-id" \
./node_modules/.bin/next dev -p 3001
```

기본 시연 모드는 **비활성화**이며 명시적 로컬·mock 조건이 필요하다. 원상복구 시 서버를 계획적으로 재시작할 때 API의 `ASSISTANT_CROWD_DEMO_ENABLED=false`, 프론트의 `NEXT_PUBLIC_CROWD_DEMO_ENABLED=false`를 적용하고 시연 요청 ID 변수를 제거한다. 프론트의 `NEXT_PUBLIC_*` 값은 시작·빌드 시 반영되므로 재시작 없이 환경변수만 바꿔서는 기존 3001 프로세스가 바뀌지 않는다. 운영 환경의 `ASSISTANT_ALLOW_MOCK_DATA=0` 정책은 유지한다.

### 시연 실패 시

- 질문 후 오래 `running`이면 **같은 요청을 반복 제출하지 말고** 8001 상태와 두 번째 상태 조회의 응답 시간을 확인한다. A06 로컬 모드는 두 번째 조회에서 실제 Agent를 실행한다.
- `festival_id`가 없으면 축제 상세에서 다시 진입해 URL과 A06 `context.festival_id`를 확인한다.
- `CROWD_DEMO_FORBIDDEN`이면 로컬·mock·축제 ID·요청 ID가 API와 프론트에서 같은지 확인한다. 내부 토큰 값은 공유 화면에 출력하지 않는다.
- Judge 또는 재조회가 실패하면 오래된 혼잡 등급을 대신 말하지 않는다. 안전한 “확인할 수 없습니다” 답변을 실패 대응 시연으로 사용한다.
- 시연이 끝나면 플래그를 끈 구성으로 계획적인 서버 재시작을 진행한다. 현재 정상 서버와 DB를 즉석에서 중단하지 않는다.

## 8. 발표자가 말할 핵심과 예상 질문

**핵심 설명:** “혼잡도는 값뿐 아니라 관측 시각이 중요합니다. 45분이 지난 값을 발견하면 실제 LLM Judge가 한 번 재조회를 결정합니다. 같은 축제와 같은 관측 구역에서 새 자료가 확인되면 답하고, 아니면 안전하게 확인 불가를 안내합니다. 오늘 보여 드리는 관측값은 시연용 모의 데이터입니다.”

| 예상 질문 | 답변 |
| --- | --- |
| 실제 서울시 장애를 복구했나요? | 아니요. 실제 LLM 판단과 모의 관측·장애 주입으로 흐름을 검증했습니다. 서울시 원본 장애 복구는 별도 검증이 필요합니다. |
| LLM이 잘못 재조회를 지시하면요? | 코드가 `recheck/stale` 형식, 인증, 동일 축제·구역, 45분 신선도, 호출 한도를 검사합니다. 근거가 없으면 혼잡을 안내하지 않습니다. |
| 두 번째 조회도 오래되면요? | 더 이상 재조회하지 않고 “현재 축제 주변 혼잡은 확인할 수 없습니다”라고 답합니다. |
| 모의 데이터를 실제 데이터로 오해하지 않나요? | API와 최종 A06 응답에 `is_mock=true`가 남고, 답변에도 “시연용 모의 데이터”라고 표시합니다. |
| 12월 8일까지 무엇을 개선하나요? | 브라우저 요청 단위의 Judge·도구 관측 기록, 전체 LLM 토큰·단계별 지연 계측, 고정 요청 ID 없이 시연 세션을 분리하는 방법을 보완합니다. 실제 서울시 복구는 사용량·팀 승인 절차 후 별도 검증합니다. |

## 9. 현재 한계와 후속 작업

1. 특정 브라우저 `run_id`의 첫 관측 시각, Judge 원문, 재조회 응답은 저장 기록이 없어 독립 확인하지 못했다. 다음 검증부터 민감정보 없이 요청 ID별 단계·관측 시각·결정·도구 호출 수·사용량을 기록해야 한다.
2. A06 로컬 모드는 상태 조회가 실행을 유발한다. 발표 시 두 번째 조회의 대기 시간을 예상해야 하며, 성능 구조 변경은 이번 작업 범위 밖이다.
3. OpenAI Chat Completions의 토큰 수가 결과에 노출되지 않는다. 보고서의 토큰은 Judge 호출만 포함한다.
4. 프론트 전체 Vitest의 관리자 색상 토큰 실패 1건은 담당 화면 범위에서 별도로 처리해야 한다.
5. 시연 요청 ID가 환경변수로 고정되어 있으므로 같은 시연을 다시 시작하려면 API·프론트 ID를 함께 교체해야 한다. 최종 발표 전 세션별 시연 제어 방식을 정리하는 것이 좋다.
