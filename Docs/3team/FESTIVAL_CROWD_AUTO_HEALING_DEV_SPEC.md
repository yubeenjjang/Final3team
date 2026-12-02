# Festival Agent 혼잡 정보 Auto-Healing 개발 명세

작성 기준: 2026-12-01, `12월8일_중간발표_혼잡재확인_시나리오.md` 수정안과 로컬 원격 브랜치 참조. 이 문서는 구현 명세이며 원본 시나리오의 팀 결정 사항은 아래 결정으로 구체화한다.

## 1. 범위와 완료 조건

구조화된 `FestivalRequest(intent="crowd", festival_id=...)`에서 주변 서울시 혼잡 관측값이 오래됐으면 현재 값처럼 안내하지 않는다. LLM이 `recheck` 또는 `abstain`을 판단하고, 코드가 같은 축제·같은 구역의 관측값만 제한적으로 재조회한다. 더 새롭고 45분 이내인 값이 확인될 때만 `answered`; 그 외에는 혼잡값 없이 종료한다.

이번 작업은 자연어 의도 판별, 귀가 경로, TMAP, UI 버튼을 포함하지 않는다. 시연 실행기는 별도 산출물로 만든다.

## 2. 확정할 구현 결정

| 항목 | 이 명세의 결정 |
|---|---|
| 재조회 | 운영 경로에서는 서버 캐시를 건너뛰는 원본 조회. 시연 경로에서는 첫 stale 응답과 두 번째 응답을 주입하여 결정적으로 재현 |
| 혼잡 연결 | 현재 자동 판정은 유지. 대표 축제의 두 장소가 POI091 안에 있는지 발표 전 사람이 확인한 기록을 별도 보관. 승인 전에는 `승인된 구역`이라고 표현하지 않음 |
| 결과 상태 | 단일 `crowd` 요청 보류는 `unavailable`; 선행 상세 답변이 있는 복합 요청은 `partial` |
| 재확인 | 최초 조회 뒤 최대 2회. 같은 관측 시각이 반복되면 즉시 중단 |
| 실행 | 우선 구조화된 요청을 받는 시연 스크립트. 화면 버튼은 별도 통합 작업 |

## 3. 판정 규칙

1. 첫 응답의 `festival_id`, `status`, `coverage.supported`, `source=seoul_citydata`, 기본 구역의 `area_code`, `area_name`, `congest_level`, timezone 있는 `observed_at`을 검증한다. 누락·불일치·미지원 구역이면 보류한다.
2. `now - observed_at > 45분` 또는 서버의 `status=stale`이면 stale이다. 미래 시각은 무효로 취급한다. `status=ok`라도 실제 관측 시각이 오래됐으면 stale로 본다.
3. 신선한 첫 응답은 기존 안내 경로로 간다. stale 응답은 LLM에 관측 출처·구역·시각과 남은 한도를 전달해 `recheck|abstain`, `reason`, `explanation`을 받는다. LLM은 도구 인자와 한도를 정하지 못한다.
4. `abstain`, 판단 실패·시간 초과는 보류한다. `recheck`면 최초 축제 ID와 `area_code`를 고정해 원본 재조회한다.
5. 새 응답에 1번 검증을 반복한다. 구역 코드가 다르거나 관측 시각이 이전 값 이하이면 즉시 보류한다. 더 새롭지만 여전히 stale이면 한도가 남을 때 한 번 더 판단·재조회할 수 있다. 최대 2회 재조회 후에도 신선하지 않으면 보류한다.
6. 성공 답변에는 구역명, 혼잡 등급, 서울시 출처, 관측 시각, `축제장 내부나 귀갓길 혼잡이 아님`을 포함한다. 보류 답변은 `현재 축제 주변 혼잡은 확인할 수 없습니다.`로 하고 stale 등급을 노출하지 않는다.

## 4. 호출·시간 예산

- 그래프 시작 시 `monotonic()` 기준 30초 deadline을 만든다. 최초 조회, 일시 오류 재시도, 재확인은 모두 `MAX_TOOL_CALLS=4`를 공유한다.
- 호출 전후 deadline을 확인한다. 30초 뒤 도착한 응답은 사용하거나 캐시에 성공값으로 기록하지 않는다. HTTP 타임아웃은 남은 시간 이하로 설정한다.
- 1회 최초 조회 + 최대 2회 재확인 = 최대 3회. 일시 오류 재시도는 남은 호출 수를 소모한다. 재확인 중 실패는 stale 값을 답변하는 이유가 될 수 없다.
- 같은 관측 시각 반복은 즉시 종료하며 남은 재확인 횟수를 쓰지 않는다.

## 5. 코드 변경 계약

### Agent

- `backend/agents/festival_graph.py`: `crowd` 전용 검증 → 판단 → 재조회 → 재검증 분기와 상태(`first_reading`, `last_reading`, `recheck_count`, `judgment`, deadline)를 추가한다. 기존 W28 상세 재확인 분기와 독립적으로 유지한다.
- `backend/agents/crowd_recheck.py`: 응답 검증과 45분 판정을 순수 함수로 둔다. 각 조회에서 같은 축제 ID·구역 코드·관측 시각 순서를 비교한다. `dayoung`/`yejin` 브랜치의 초안은 참고하되 현재 1회 재확인 제한을 2회로 확장한다.
- `backend/agents/crowd_reflection_model.py`: 구조화된 LLM 출력 스키마를 사용한다. 판단 이유를 trace에 남기고, 호출 예외나 잘못된 출력은 보류한다.
- `backend/agents/roles/festival.py`: stale 혼잡을 `answered`로 반환하는 경로를 제거한다. 모든 진입점에서 stale 값을 혼잡 안내에 사용하지 않도록 한다.

### API와 캐시

- `backend/api/services/seoul_crowd.py`: `get_crowd(..., force_refresh=False)`에서 `get_area`, `_area_result`, `_reading`까지 동일 옵션을 전달한다. `force_refresh=True`면 60초 캐시 항목을 읽지 않고 원본을 조회한다. 동시 갱신은 기존 `_inflight` 병합을 활용하되, 이미 실행 중인 캐시 사용 요청과 원본 강제 요청이 섞일 때 강제 요청이 실제 원본 결과를 받는지 시험한다.
- `backend/agents/tools/festival_api.py`와 `backend/api/routers/festivals/info.py`: 재조회 전용 옵션을 연결한다. 공개 `GET /crowd`의 임의 쿼리로 캐시 우회를 열지 않는다. Agent 전용 인증 경로 또는 기존 내부 인증 체계가 있으면 그 경로에서만 `force_refresh`를 허용한다. 인증 방식은 코드의 기존 내부 호출 체계를 확인한 뒤 그 계약에 맞춰 구현한다.
- API 응답 또는 도구 메타데이터에 `cache|origin|mock`을 기록한다. `source=seoul_citydata`는 데이터 원천을 뜻하므로 캐시 여부와 혼동하지 않는다.

### 모의 시연

- `backend/api/services/mock_festival_info.py`의 stale 관측 시각을 시연 기준 시각보다 50분 전으로 바꾼다. 테스트가 고정 시각을 쓰도록 하여 날짜가 바뀌어도 결과가 동일하게 한다.
- 시연 스크립트에는 첫 stale 응답과 후속 `fresh`, `same_timestamp`, `still_stale`, `error` 응답을 주입한다. 출력에서 첫 응답과 재조회 응답 각각 `mock` 여부를 명시한다. 실제 서울시 조회와 모의 응답을 섞었다면 호출별로 표시한다.

## 6. Trace 및 결과 계약

Trace에는 `festival_id`, 구역 코드, 각 시도의 관측 시각, 데이터 원천(`seoul_citydata`), 전달 경로(`cache|origin|mock`), stale 나이(분), LLM 판단·이유, 호출 수, 남은 시간, 종료 사유를 남긴다. 토큰·키·원본 개인정보는 기록하지 않는다. 종료 사유는 최소 `fresh_first`, `recheck_verified`, `judge_abstain`, `same_timestamp`, `still_stale`, `source_error`, `invalid_mapping`, `budget_exceeded`를 구분한다.

## 7. 필수 시험

| 사례 | 기대값 |
|---|---|
| 첫 값 신선함 | 재확인 없이 `answered`, 도구 1회 |
| stale → 같은 구역의 새 신선한 값 | `answered`, 두 시각과 원본/모의 표시 |
| stale → 더 새롭지만 stale → 새 신선한 값 | 재확인 2회 이내 `answered` |
| 같은 관측 시각 반복 | 즉시 `unavailable`, 혼잡 등급 미노출 |
| 두 번째 값도 오래됨 | 최대 2회 후 `unavailable` |
| 조회 실패·LLM 보류·LLM 실패 | `unavailable`, 기존 stale 값 미노출 |
| 구역 없음·미승인·구역 변경·출처 불일치 | `unavailable` |
| 일반 조회 직후 강제 재조회 | 첫 호출은 캐시 가능, 강제 재조회는 원본 호출 확인 |
| 호출 4회 또는 30초 초과 | 추가 호출 없이 보류; 늦게 온 값으로 답하지 않음 |
| 복합 요청의 상세 성공 뒤 혼잡 보류 | 상세 근거는 유지하고 `partial` |
| 기존 stale Agent 시험 | `answered` 기대값을 보류 결과로 변경 |

테스트는 고정 시계와 주입된 도구 응답으로 실행한다. 운영 서울시·TMAP·LLM 호출은 자동 시험에서 하지 않는다. 시연 리허설에서는 실제 호출 수를 별도 기록한다.

## 8. 작업 순서와 완료 정의

1. `dayoung`/`yejin`의 혼잡 재확인 변경을 비교해 기준 구현을 선택하고, 현재 브랜치의 사용자 변경 파일은 보존한다.
2. 순수 검증 함수와 Agent 상태 전이를 완성한다.
3. 원본 재조회 계약과 캐시 우회를 연결한다.
4. 모의 응답·시연 스크립트·trace를 완성한다.
5. 위 시험을 통과시키고, 실제 모드에서 강제 재조회가 원본을 호출하는지 한 번 검증한다.

완료는 **stale 혼잡값이 어떤 Agent 경로에서도 현재 혼잡으로 안내되지 않고**, 새 관측값 성공 및 모든 보류 사례가 재현 가능하며, 실제 재조회에서 캐시 우회가 확인된 상태를 뜻한다.
