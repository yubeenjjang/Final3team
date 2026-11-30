# Route Agent 최소 흐름 (11/27)

## 범위

12/8 시연을 위해 A04 귀가 경로 요청과 A05 상태 조회의 결과를 해석한다. 입력은 검증된 축제 ID와 목적지이며, 출발 좌표 확인과 실제 경로 계산은 API가 담당한다. Route Agent는 경로를 새로 만들거나 후보의 점수·구간을 해석하지 않는다.

| API 상태 | 에이전트 결과 | 사용자 안내 |
|---|---|---|
| `queued`·`processing` | `pending` | 처리 중이며 나중에 상태 조회 필요. 성공으로 기록하지 않음 |
| `ready` + `completed_valid_route=true` | `answered` | 경로 조회 완료, 귀가 화면에서 확인. 공급원과 조회 시각 표시 |
| `unavailable`·`timed_out`·`rejected` | `unavailable` | 경로 없음·시간 초과·과부하 등 오류 코드에 맞는 안내 |
| `ready` + 유효 경로 확인 실패 | `unavailable` | 완료 표시를 성공으로 오인하지 않음 |

사용자 응답과 에이전트 근거에는 `route_request_id`, 상태, 공급원, 조회 시각, 오류 코드 같은 메타데이터만 둔다. 경로 후보·구간·조회 토큰은 공통 도구 실행기가 제거하며, 경로 본문은 귀가 화면이 A05에서 직접 받는다. `is_mock=true`이면 모의 데이터라고 표시한다.

호출자는 대화마다 같은 `ToolExecutor`를 유지하고 A04의 `operation_id`를 전달해야 한다. 202가 오면 `retry_after_s` 이후 A05를 호출한다. 이 단독 구현은 자동 대기·반복 조회·Supervisor 연결·경로 점수 판정을 포함하지 않는다. 공급원 대체와 10초 처리 제한은 A04의 책임이다.

## 확인 결과

`backend/`에서 `python -B -m unittest tests.agents.test_route_agent -q`: 6개 통과. 전체 에이전트 시험은 Python 3.12와 `agents/requirements.txt` 환경에서 `python -B -m unittest discover -s tests/agents -q`: 74개 통과. 실제 TMAP 연속 호출과 화면 연결은 아직 확인하지 않았다.

### 11/30 공통 실행기 계약 재확인

공통 `ToolExecutor`를 통과하는 모의 HTTP 응답으로 A04 즉시 완료(`ready`), 경로 없음(`ROUTE_NO_RESULT`), 시간 초과(`ROUTE_TIMEOUT`)를 추가 확인했다. 즉시 완료에서는 공급원 `tmap`과 조회 시각이 사용자 안내·근거에 남고 경로 본문·접근 토큰은 남지 않았다. 경로 없음과 시간 초과는 각각 `unavailable`로 끝나며 오류 코드를 근거에 남기고 공급원 오류 상세와 경로 본문은 답변에 넣지 않았다. 기존 `queued`→A05 `ready` 시험도 유지한다.

`dayoung 987d354` 기반 변경에서 Windows·Python 3.14.8로 `backend/`에서 `python -m unittest tests.agents.test_route_agent -q` **8개**, `python -m unittest discover -s tests/agents -q` **82개**가 통과했다. [명령과 출력](evidence/Route_contract_2026-11-30.txt)을 보관했다. 추가 사례는 모의 HTTP transport 시험이며 실제 API 서버·TMAP·카카오·화면 연속 시험 결과가 아니다.
