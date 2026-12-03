# Festival Agent Auto-Healing A06 시연 검증 (2026-12-03)

## 범위와 작업 상태

- 작업 브랜치: `yubeen`; 작업 경로: `/home/yubeen/work/Final3team-yubeen`.
- Windows 작업본과 WSL 작업본은 시작 시 같은 커밋 `cb34afa`였고, WSL의 기존 추적 파일 변경은 없었다. WSL의 사용자 소유 미추적 `.tmp/`, `결과:`, `대상:`은 보존했다.
- `main`, 다른 브랜치, DB 구조·데이터, Redis, Docker, 마이그레이션, 프론트엔드, 기존 8000 서버는 변경하지 않았다. 커밋·push·merge는 하지 않았다.

## 기존 구현 분석

- Festival Agent는 첫 `get_crowd`가 45분 기준으로 오래되면 `heal_stale_crowd()`에서 실제 LLM 자기 성찰을 호출한 뒤 기존 `recheck=true` 및 내부 토큰으로 한 번 재조회한다. 복구 검증은 축제 ID, 출처, 관측 구역, 관측 시각 및 신선도를 확인하며 실패하면 답변을 차단한다.
- A06 `ASSISTANT_PROVIDER=openai` 모드는 상태 조회 두 번째 호출에서 Agent를 인프로세스로 실행한다. 첫 상태 조회는 `running`만 반환한다. 따라서 이전의 긴 대기 시간은 상태 조회 간 대기와 Agent 실행을 구분해야 한다.
- 기존 `X-Mock-Scenario`의 `stale`·`ok`는 `MOCK_NOW=2026-11-22` 기준이라 2026-12-03 현재 신선도 검증에 맞지 않는다. 시연 데이터는 요청 시각 기준 약 50분 전과 3분 전으로 생성한다.
- 대상 축제 ID에는 기존 고정 혼잡 구역 매핑이 없다. 시연 모드에서만 서울 모의 구역 `POI009`를 사용한다. 이는 실제 서울시 원본 관측이 아니다.

## 구현과 안전장치

| 파일 | 변경 이유 |
| --- | --- |
| `backend/agents/festival_agent.py` | 로컬·mock·OpenAI·8001·요청 ID·축제 ID·혼잡 질문 조건에서만 시연 모드를 선택하고, 복구 결과 또는 안전한 실패 안내에 모의 데이터 표시를 유지한다. |
| `backend/agents/tools/__init__.py` | `get_crowd`에만 기존 시나리오 헤더를 붙이고, 첫 조회와 `recheck=true`에 따라 장애를 분리한다. 기존 내부 토큰 절차를 유지한다. |
| `backend/api/routers/festivals/info.py` | `demo_*` 요청에 명시적인 로컬 환경, mock 공급자, 내부 토큰, 요청 ID, 축제 ID 및 재조회 단계 검사를 적용한다. |
| `backend/api/services/mock_festival_info.py` | 현재 시각 상대 관측값과 시연용 안내문을 반환한다. |
| `backend/tests/crowd/test_crowd_demo.py` | 시나리오와 API 가드를 자동 검증한다. |
| `backend/tests/crowd/test_crowd_demo_live.py` | 명시적 opt-in에서만 실제 OpenAI와 A06 API를 검증하고 자기 성찰 증거를 출력한다. |
| `backend/tools/verify_crowd_demo_network.py` | 기존 8001 검증 서버를 보존·복원하며 실제 HTTP로 세 시나리오를 확인한다. |

시연 환경변수 기본값은 비활성화다. 로컬에서만 다음 값을 명시한다. `ASSISTANT_CROWD_DEMO_REQUEST_ID`는 A06 요청 본문의 `request_id`와 같아야 하며, 각 시나리오마다 새 ID를 사용한다. 토큰과 API 키는 보고서 및 로그에 기록하지 않는다.

```dotenv
APP_ENV=local
FESTIVAL_DATA=db
CROWD_PROVIDER=mock
CROWD_SEOUL_DAILY_LIMIT=0
ROUTE_PROVIDER=mock
ASSISTANT_PROVIDER=openai
ASSISTANT_FESTIVAL_RUNNER=agents.festival_agent:run
ASSISTANT_INTERNAL_API_BASE=http://127.0.0.1:8001/api/v1
UTIC_ENABLED=false
ASSISTANT_ALLOW_MOCK_DATA=0
ASSISTANT_CROWD_DEMO_ENABLED=true
ASSISTANT_CROWD_DEMO_SCENARIO=recovered
ASSISTANT_CROWD_DEMO_REQUEST_ID=<해당 A06 요청의 고유 ID>
ASSISTANT_CROWD_DEMO_FESTIVAL_ID=fst_01M835B57450M888RBNEFVRWWA
```

`CROWD_RECHECK_TOKEN`과 `OPENAI_API_KEY`는 기존 비공개 `.env`에서 읽는다. 실패는 `ASSISTANT_CROWD_DEMO_SCENARIO=failed`, 반복 장애는 `repeated`로 바꾼다. 종료 시 `ASSISTANT_CROWD_DEMO_ENABLED=false`로 바꾸거나 변수를 제거한다. 운영 환경은 `APP_ENV=local` 조건을 만족하지 않아 주입이 차단된다. 일반 요청 문구나 외부 `X-Mock-Scenario` 헤더만으로는 내부 토큰·요청 ID 검사를 통과할 수 없다.

## 자동화 테스트

- 새 시연 테스트: 4개 통과. 기본 비활성화, 내부 토큰 누락·불일치, 요청 ID 및 축제 ID 불일치, 운영 환경·실제 공급자 차단, 최초 조회와 재조회 분리, 세 결과 및 모의 표시를 확인했다.
- Agent 전체와 A06 관련 회귀: **190 passed, 3 skipped, 15 subtests passed**. 건너뛴 3개는 명시적 opt-in이 필요한 실제 OpenAI 검증이다.
- 테스트 실행 시 `ASSISTANT_PROVIDER=mock`, `FESTIVAL_DATA=mock`, `ROUTE_PROVIDER=mock`, `CROWD_PROVIDER=mock`, `UTIC_ENABLED=false`, `CROWD_SEOUL_DAILY_LIMIT=0`으로 외부 데이터 호출을 차단했다. 테스트 전 실제 `.env` 설정이 섞였을 때의 실패는 이 격리 설정으로 해결했다.
- 혼잡도 회귀 59개도 통과했다. 처음에는 WSL `.env`의 `WEATHER_PROVIDER=real`이 모의 헤더 전제 테스트 한 개에 적용됐으나, `WEATHER_PROVIDER=mock`으로 격리한 재실행에서 모두 통과했다.

## 실제 OpenAI + A06 인프로세스 API 검증

대상은 `fst_01M835B57450M888RBNEFVRWWA`, 질문은 “서울빛초롱축제 주변 혼잡도를 알려줘”였다. `TestClient(app)`로 실제 A06 제출·상태 조회를 수행하고, 내부 HTTP만 동일 API 앱으로 연결했다. `_completion`과 실제 `generate_crowd_reflection`을 호출했다. 외부 데이터 공급자는 mock으로 고정했고 서울시·TMAP·카카오 호출은 테스트 경로에서 **0회**였다. 아래 토큰은 자기 성찰 Responses 호출의 사용량이며, 최초 Chat Completions 호출의 토큰은 현재 코드가 반환하지 않아 합계에는 포함되지 않는다.

| 시나리오 | 첫 조회 | 실제 LLM 판단 | 재조회 | 도구 호출 | A06 최종 상태·답변 | `is_mock` | 실행 시간 | 성찰 토큰 |
| --- | --- | --- | --- | ---: | --- | --- | ---: | ---: |
| 복구 성공 | `stale`, 약 50분 전, `POI009` | `recheck`, `stale`; 45분 기준 초과 | `recheck=true`, `ok`, 약 3분 전, 동일 `POI009` | 2 | `succeeded`; 관측 시각·출처·모의 데이터 안내 | true | 6.48초 | 입력 291, 출력 133, 합계 424 |
| 복구 실패 | `stale`, 약 50분 전, `POI009` | `recheck`, `stale`; 약 50분 차이 | `recheck=true`, `unavailable` (`source_error`) | 2 | `succeeded`; “현재 축제 주변 혼잡은 확인할 수 없습니다. 시연용 모의 데이터입니다.” | true | 6.62초 | 입력 291, 출력 120, 합계 411 |
| 반복 장애 | `stale`, 약 50분 전, `POI009` | `recheck`, `stale`; 45분 기준 초과 | `recheck=true`, 다시 `stale`, 약 50분 전 | 2 | `succeeded`; 혼잡 확인 불가 안내, 추가 재조회 없음 | true | 4.33초 | 입력 291, 출력 104, 합계 395 |

세 경우 모두 첫 상태 조회는 `running`, 두 번째 상태 조회가 Agent를 실행해 최종 결과를 반환했다. 자기 성찰은 매 경우 한 번, 최초 Chat Completions도 매 경우 한 번 호출됐다. `succeeded`는 안전한 안내 응답을 만들었다는 A06 상태이며, 실패·반복 장애에서 복구가 성공했다는 뜻이 아니다. 복구 성공 판단은 실제 LLM `recheck` 결정, 인증된 `recheck=true`, 동일 축제·구역의 3분 전 관측, 검증된 답변을 함께 근거로 한다.

## 8001 실제 HTTP A06 검증

기존 8001 검증 서버의 실행 정보를 보존한 뒤 새 코드를 8001에서 시나리오별로 실행했다. A06 `POST /api/v1/assistant/query`와 두 번의 `GET /api/v1/assistant/runs/{run_id}`를 네트워크로 호출했다. 세 경우 모두 첫 상태 `running`, 최종 `succeeded`, `get_crowd` 2회, `is_mock=true`와 시연용 모의 데이터 안내가 확인됐다.

| 시나리오 | HTTP 최종 답변 | A06 요청부터 완료까지 |
| --- | --- | ---: |
| 복구 성공 | `POI009` 주변 혼잡 `보통`, 관측 시각·출처·모의 표시 | 12.56초 |
| 복구 실패 | 혼잡 확인 불가, 모의 표시 | 6.47초 |
| 반복 장애 | 혼잡 확인 불가, 모의 표시 | 5.60초 |

서버 시작 및 시나리오 간 재시작 시간은 위 값에 포함되지 않는다. 기존 8001 서버는 검증 후 원래 실행 명령으로 복원했고, 8000은 건드리지 않았다. 첫 상태 조회가 Agent를 실행하지 않고 두 번째 조회에서 실행하는 구조를 실제 HTTP에서도 확인했다.

## 남은 확인과 후속 작업

- Chat Completions 토큰 사용량 및 HTTP 응답 단계별 세부 시간은 현재 Agent 결과에 노출되지 않아 전체 LLM 토큰 합계와 이전 196초 대기 원인을 정량 확정할 수 없다.
- 외부 데이터 API 0회는 mock 공급자·할당량 0·내부 TestClient 전송으로 확인했으며, 패킷 수준 계측은 하지 않았다.
- 실제 서울시 원본 데이터에 대한 복구 검증은 이번 작업에 포함되지 않았다. 이 보고서의 성공은 **실제 LLM + 시연용 모의 관측 데이터** 검증 결과다.
