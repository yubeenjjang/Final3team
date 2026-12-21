# MA-01 Supervisor 인계 오프라인 검증 (2026-12-09)

## 범위

`roles/supervisor.py`에 구조화된 요청을 Festival 또는 Route로 넘기는 경계를 구현했다. 자연어 의도 분석, A06/Redis 저장, 실제 챗봇 화면, A04/A05 실제 HTTP 호출은 아직 이 경로에 연결하지 않았다. 도구 응답은 시험용 고정값이다.

## 확인 결과

- 검색 결과가 여러 건이어도 첫 축제를 자동 선택하지 않는다. 명시적 ID가 없으면 축제 선택을 요청한다.
- 새 축제 ID는 Festival 상세 결과의 ID·출처·갱신 시각 검증을 통과한 뒤 대화 상태에 저장한다. 기존 축제와 다른 ID를 선택하면 기존 ID를 교체한다.
- 상세 결과 ID가 요청 ID와 다르거나 형식이 잘못되면 기존 대화 상태를 유지하며 Route 호출을 막는다.
- 귀가 요청은 검증된 축제 ID로 Route에 전달한다. A04의 `queued`는 `pending`으로, `ready`라도 유효 완료 표시가 없으면 `unavailable`로 처리한다.

로컬 Python 3.14에서 관련 단위 시험 **33개 통과**. MA-01의 Agent 간 인계만 확인한 결과이며 서비스 화면의 연속 동작 증빙은 아니다.

```text
cd backend
uv run --python 3.14 python -m unittest tests.agents.test_supervisor_handoff tests.agents.test_festival_flow tests.agents.test_route_agent tests.agents.test_conversation_memory -q
Ran 33 tests
OK
```

## 다음 연결

권한 확인을 거친 A06 대화 상태 저장·불러오기, 사용자 문장의 의도/축제 선택 추출, 챗봇 화면의 축제 선택 UI, 실제 A04/A05 응답을 같은 대화에서 잇는 통합 시험이 필요하다.

## 12/10 A06 연결 점검

`dayoung 0794a27`에서 정확한 이름 검색으로 확인한 축제 ID를 Agent 결과에 담아 A06의 기존 대화 선택 저장 경계에 전달하고, Supervisor의 `route_status` 인계로 대기 중 경로를 새 A04 요청 없이 재조회할 수 있게 했다. Festival·Supervisor 관련 시험 32개와 A06 선택 저장 관련 시험 7개가 통과했다. 두 번째 시험의 첫 실행은 시험 임시 디렉터리 접근 오류로 실행 전에 중단됐고, 저장소 내 임시 디렉터리를 지정해 다시 실행하여 7개가 통과했다. 이 결과는 실제 HTTP 연결 완료의 증거가 아니다.

| 연결 지점 | 현재 코드에서 확인한 상태 | A06 실사용 연결 전에 필요한 계약 |
| --- | --- | --- |
| 실행 진입점 | `api/jobs/assistant_runner.py`의 기본 실행은 `agents.festival_agent:run`이다. Supervisor 역할 모듈은 호출되지 않는다. | A06 진입점이 사용자 의도와 구조화된 입력을 Supervisor에 전달하고, 기존 Festival 실행의 모델·도구 예산과 실패 처리를 유지한다. |
| 목적지 | A06 `AssistantRequest`에는 질문 문자열, `festival_id`, `route_request_id`만 있고 구조화된 목적지·이동 방식 필드는 없다. | 목적지 입력을 검증된 구조로 전달한다. 없거나 모호하면 A04를 부르지 않고 되묻는다. |
| A04/A05 조회 권한 | Route `ToolExecutor`는 요청 토큰을 해당 실행 객체 안에만 보관한다. A06의 다음 실행에서 이 객체는 복원되지 않는다. | A05에 쓸 권한을 API가 해당 사용자·대화·경로 ID에 묶어 관리한다. 토큰은 Agent 공용 상태나 출력·로그에 남기지 않는다. |
| 결과 연결 | A06 `finish()`는 경로 행의 `run_id`가 현재 A06 실행과 같거나, 사전 승인된 `execution_context.route_request_id`와 같을 때만 `route_request_id`를 결과에 저장한다. | A04가 새로 만든 경로를 A06 실행에 안전하게 연결하는 서버 계약을 정한다. 검증되지 않은 ID를 Agent 결과만으로 노출하지 않는다. |

API 담당과 계약을 맞춘 뒤 MA-01 통합 시험에서 **축제 선택 → 같은 ID의 A04 요청 → 202 처리 중 → 동일 ID의 A05 유효 완료/실패**를 한 대화로 확인한다. 잘못된 축제 ID·목적지 누락·A05 권한 없음·유효 경로 없는 `ready`에서는 완료 경로를 표시하지 않는다.

## 12/10 사용자 질문 인계 준비

`agents/user_handoff.py`에서 명확한 축제 검색·상세·혼잡·공지, 귀가 요청, 경로 상태 확인 질문을 구조화된 Supervisor 요청으로 준비한다. 목적지와 경로 요청 ID는 질문에서 추측하지 않고 권한 확인을 마친 호출자가 별도 전달해야 한다. 목적지가 없거나 형식이 틀리면 A04를 호출하지 않고 되묻는다. 서로 섞인 질문이나 현재 분류 범위 밖의 질문도 도구를 임의 호출하지 않고 되묻는다. Route의 A05 결과 ID가 요청 ID와 다르면 완료로 처리하지 않는다.

```text
PYTHONPATH=backend uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents/test_user_handoff.py backend/tests/agents/test_supervisor_handoff.py backend/tests/agents/test_route_agent.py -q
24 passed, 5 subtests passed
```

이 코드는 **오프라인 Agent 준비 단계**다. 현재 A06 기본 진입점으로 설정하지 않았으며, 기존 챗봇의 날씨·시설 등 질문 처리를 대체하지 않는다. A06 API의 목적지·경로 권한·실행 연결 계약을 맞춘 뒤 기존 Festival 실행 경로와 함께 통합 시험해야 한다.

## 12/11 MA-01 실패 사례 보강

A05 상태 재조회에서 권한 오류(`FORBIDDEN`), 도구 시간 초과(`TOOL_TIMEOUT`), 경로 없음(`ROUTE_NO_RESULT`), `ready`지만 유효 경로 없음의 네 경우를 확인했다. 모두 `unavailable`로 끝나고 A04 요청을 다시 시작하지 않는다. 조회 권한이 없을 때는 기존 경로를 새로 조회하라는 안내를 반환한다. 목적지가 빈 문자열이거나 좌표 범위를 벗어나거나 검색어와 좌표를 섞은 경우는 A04 호출 전에 되묻는다. 이전 시험의 축제 ID·경로 ID 불일치 사례도 함께 실행했다.

```text
PYTHONPATH=backend uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents/test_user_handoff.py backend/tests/agents/test_supervisor_handoff.py backend/tests/agents/test_route_agent.py -q
31 passed, 5 subtests passed
```

고정 도구 응답을 사용한 Agent 단위 시험이며 실제 A06/A04/A05 연속 HTTP 시험은 아니다.
