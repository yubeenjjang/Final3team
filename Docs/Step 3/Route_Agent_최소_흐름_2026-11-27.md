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

### A04→A05 실제 연결 시험 준비

`backend/agents/check_route_live.py`는 축제 ID와 목적지 검색어를 받아 A04를 한 번 요청하고, `pending`이면 같은 `ToolExecutor`가 보관한 접근 토큰으로 A05를 최대 4번 조회한다. 각 조회 전 API의 `retry_after_s`를 최대 3초로 제한해 기다린다. 출력은 경로 요청 ID·상태·공급원·조회 시각·오류 코드·도구 호출 수와 사용자 안내만 담고, 경로 후보·접근 토큰·목적지·원시 응답은 담지 않는다. `--require-real --require-provider tmap`을 주면 모든 호출에서 `is_mock:false`가 확인되고 최종 공급원이 TMAP인 완료 결과만 합격으로 센다. 제한 횟수 동안 계속 처리 중이면 `pending`으로 종료하고 종료 코드를 실패로 돌려준다. A04/A05 자체의 처리 시간이나 호출 제한을 바꾸지는 않는다.

실제 API 접근 환경에서 아래처럼 실행한다. 축제 ID는 공개 DB의 유효한 ID로 바꾼다. 이 명령은 실제 경로 공급원을 호출할 수 있다.

```bash
cd <저장소>/backend
python -m agents.check_route_live \
  --base-url '<접근 가능한 API 주소>/api/v1' \
  --festival-id '<공개 축제 ID>' \
  --destination-query '서울역' \
  --require-real --require-provider tmap
```

11/30 사전 시험은 Windows·Python 3.14.8에서 Route 관련 **11개**, 에이전트 전체 **85개**가 통과했다. [명령과 출력](evidence/Route_live_checker_preflight_2026-11-30.txt)에 기록했다. 이는 **모의 HTTP transport** 기준이며 실제 TMAP·API 서버·화면 연속 실행 증빙은 아직 없다.

### 11/30 실제 A04 귀가 경로 확인

서울한국춤페스티벌(`fst_01M8CTH3WSE4YSK36D81HYHP22`)에서 서울역으로 `--require-real` 실행 시 A04가 **1회 호출로 `ready`**, Route Agent가 **`answered`**로 끝났다. 응답은 `is_mock:false`, `real_verified:true`, 공급원 `tmap`, 조회 시각 `2026-11-30T17:03:25.478682+09:00`, 경과 `834.49ms`였다. 실행 코드는 `dayoung 48d34cd`, Python은 3.14.7이었다. [실행 명령과 결과](evidence/Route_live_2026-11-30.md)에 메타데이터를 남겼다. 이 사례는 A04 즉시 완료라 A05는 호출하지 않았으며, 실제 경로 없음·시간 초과·지도 표시까지 통과한 것으로 해석하지 않는다.

### 시간 초과 장애 시 Route 인계와 복구 판정 경계 (12/1)

Route Agent가 맡는 범위는 A04/A05의 `route_request_id`, `route_status`, `provider`, `queried_at`, `error_code`를 해석하고 사용자에게 안내하는 것이다. `timed_out` + `ROUTE_TIMEOUT` 또는 도구의 `TOOL_TIMEOUT`이면 `unavailable`로 끝내고 “경로 조회 시간이 초과됐습니다. 잠시 뒤 다시 확인해 주세요.”라고 안내한다. 이 상태를 경로 제공이나 자동 복구 성공으로 세지 않는다. 경로 본문·조회 토큰은 인계 기록에 남기지 않는다.

Diagnosis·Recovery에는 위 오류 코드와 요청 ID, A15 사건 및 A16 시간창 지표를 연결한다. **단일 시간 초과만으로 원인을 단정하지 않는다.** 내부 처리 지연인지 공급원 지연인지, 동일 `route_key`의 중복 실행이 많은지 지표로 구분해야 한다. 허용 조치의 선택·기각과 정책 실행은 팀의 Diagnosis·Recovery 및 A18/A19 정책 코드 범위다. 내부 중복 실행이 원인인 경우의 `singleflight_enable`은 팀 검토 후보이며, 외부 지연을 이 조치로 복구했다고 판정하지 않는다.

복구 합격은 조치 전후 **같은 부하·입력 분포·자원·시간 제한**에서 A04/A05 결과를 다시 확인해 정한다. [API 설계문서 5-8](../Step%202/API_설계문서.md#5-8-조치-뒤-재검증종료-기준)의 현재 기준은 귀가 조회 p95 3초 이하를 5분 유지하는 것이다. 이와 함께 제한 시간 안에 `ready`·`completed_valid_route=true`인 유효 경로 제공률이 개선되고, 시간 초과·거절률이 악화되지 않아야 한다. `queued`·`processing` 접수, 오류 안내, 공급원 2차 응답만으로는 합격 처리하지 않는다. 효과가 없거나 악화되면 원복·안전 안내로 끝내며, 복구 성공과 구분해 기록한다. 세부 사건 감지 임계값과 재검증 부하 수치는 W48/W96 계측 후 팀이 확정한다.

**현재 증빙:** `dayoung 26eed05`, Windows·Python 3.14.8에서 `backend/`의 `python -m unittest tests.agents.test_route_agent tests.agents.test_route_live -q` → 11개 통과. 고정 응답·모의 HTTP로 시간 초과 및 경로 없음의 안내와 A05 `queued`→`ready`를 확인한 범위다. 실제 TMAP A04 즉시 완료는 [11/30 실호출](evidence/Route_live_2026-11-30.md), 같은 ID의 검색→상세→A04 실호출은 [12/1 연속 점검](evidence/Demo_journey_preparation_2026-12-01.md)에 기록했다. 자동 감지→진단→조치→동일 부하 재검증은 아직 실행 결과가 없으므로 12/8 발표에서는 구현·시험 계획으로 표시한다.
