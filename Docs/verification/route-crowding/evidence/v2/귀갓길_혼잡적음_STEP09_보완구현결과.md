# 귀갓길 혼잡 적음 v2 — STEP 09 보완 구현 결과

## 작업 기준과 HEAD 변경

- 작업 브랜치: `backup/yubeen-crowd-map`; 시작·종료 HEAD `4abdd6aac45d27ba716449bf2563c499062a6a06`.
- `ca20ae5`는 이전 STEP 05~09 작업 시작 시점의 HEAD다. 이후 같은 브랜치에 `2b7e2e6`(Docker 구성), `91ab351`(백업 복원), `cd1f139`(.env 구조), `2bc87e7`(로컬 실행), `4abdd6a`(실행 문구)의 **기존 커밋 5개**가 순서대로 들어왔다. `ca20ae5`는 `4abdd6a`의 조상이다. 이번 작업은 해당 이력을 reset·복구·merge하지 않았다.
- 시작 시 worktree와 `git status`를 확인하고 기존 미커밋·미추적 파일을 보존했다. DB·프론트엔드·환경변수, v1 추천, 통합 혼잡 지도, A04/A05 응답은 변경하지 않았다.
- 실제 외부 API 호출 **0회**. commit, push, merge, rebase, cherry-pick, 신규 브랜치 생성 없음.

## 변경 파일과 주요 함수

| 파일 | 변경 내용 |
| --- | --- |
| `backend/api/services/route_station_population.py` | `_target_area_codes`, `evaluate_walk_and_station_population`: P/S 공통 구역 목표를 먼저 모아 예산 검사, 제한 시간·진단값, 요청 소유 작업 취소 |
| `backend/api/services/seoul_crowd.py` | `get_area`/`_reading`의 선택적 `cancel_orphaned_on_cancel`: v2 타임아웃 때 다른 대기자가 없는 공급원 작업만 취소. 기본값 `False`로 v1의 공유 조회 동작 유지 |
| `backend/api/services/route_crowding.py` | `collect_v2_comparison`: 예산·시간 인자와 실패 사유, 기본 도로 조회 비활성화. 기존 A04/A05 경로에서는 호출하지 않음 |
| `backend/api/services/route_crowding_v2.py` | `evaluate_crowd_v2`: 입력 범위 검사, 원점수 순위 결정, 추천 ID와 기본 후보 순서 분리 |
| `backend/tests/routes/test_route_crowding_v2.py` | 변경된 내부 순위 계약 및 동점 검증 |
| `backend/tests/routes/test_route_crowding_v2_followup.py` (신규) | 예산·공유·타임아웃·카카오·3후보·입력 방어·도로 미조회·기본 경로 검증 |
| `backend/tests/crowd/test_seoul_crowd_v2_cancel.py` (신규) | 단독 공급원 작업 취소 및 다른 대기자 보호 검증 |

## 발견 문제별 수정 전·후

| 문제 | 이전 | 보완 후 |
| --- | --- | --- |
| 카카오 접근 보행 누락 | 첫·끝 walk leg 부재 시 v2 후보 제외 | **보호 기준 유지**. 누락이 없고 독립적인 S 관측 등 나머지 조건을 만족할 때만 비교 가능. 제공되지 않은 보행을 생성하거나 0점 처리하지 않음 |
| P/S 조회 예산 | 동일 요청 공유는 있었으나 고유 구역 수 상한 없음 | P/S 합집합 목표를 조회 전에 계산해 기본 8곳을 넘으면 **조회 0회**로 보류. `max_area_lookups`는 설정 가능. 기본값은 STEP 10 전까지 잠정 |
| 제한 시간·잔여 작업 | 전체 수집 제한 없음. 기존 서비스의 보호된 공급원 작업이 취소 후에도 지속 가능 | 기본 2초 잠정 제한(`timeout_s` 설정 가능), 계획 시간도 잔여 예산에 포함. 소유 작업을 취소·수거하고, 다른 대기자가 없는 공급원 작업만 선택적으로 취소. v1 기본 취소 동작은 유지 |
| 도로 진단 비용 | 내부 v2 수집이 기본적으로 도로 진단도 요청 | 기본 추천 경로에서는 도로 진단 호출 없음. 명시적 `include_road_diagnostics=True`일 때만 별도 실행. R은 계속 `null`, 점수 미반영 |
| 추천 ID와 순서 | 유효 후보 위치만 재정렬해 추천 ID가 첫 후보와 다를 수 있음 | `candidate_order`와 `candidates`는 **기본 입력 순서**. `recommended_candidate_id`와 `ranked_comparable_candidate_ids`를 별도 반환. 3후보 중 2개 유효 사례 검증 |
| 계산 방어 | P 거리 관측률 1 초과 가능, S 반영 수 형식 불충분, 반올림 표시값으로 정렬 | P/S 점수와 관측률의 0~100·0~1 범위, NaN/무한대, 소요 시간·환승 수를 검사. S 반영 수는 양의 정수여야 함. 정렬은 `score_unrounded`, 표시는 소수 둘째 자리 |

## 카카오 추천 가능 조건과 남은 제한

현재 코드에서 카카오 첫·끝 leg가 walk가 아니면 `route_walk_population.py:evaluate_walk_population`이 누락 가능성을 표시하고 v2는 해당 후보를 제외한다. 따라서 카카오 정규화가 첫·끝 도보를 자주 생략하면 실제 추천 가능률이 낮을 수 있다. **모든 카카오 후보가 코드상 무조건 제외되는 것은 아니다.** 첫·끝 보행 leg가 제공되고, P 시간·거리 및 S 관측률이 각각 60% 이상이며, 중복 제거 후 독립적인 S 점수가 남고, 동일 수단 구성·후보 간 20%p·우회 15분/30% 조건을 충족하면 제한적 비교가 가능하다. 합성 테스트에서 두 경우를 확인했다.

제공된 보행 구간만으로 누락 접근 보행까지 포함한 **전체 경로 혼잡도**를 확정할 수는 없다. 누락 패턴이 같은 후보끼리 제공 구간만 비교하도록 완화하는 방안은 구간 노출의 공정성과 실제 후보 분포 근거가 부족해 **제안으로만 남긴다**. 이 작업에서 보호 조건은 완화하지 않았다. S 전체 중복 처리와 후보 전체 관측률 격차 정책도 유지했다.

## 호출 예산·타임아웃 계약

`target_area_count`는 P/S 목표 구역 합집합 크기, `area_lookup_count`는 요청에서 실제 실행한 `get_area` 수다. 동일 구역 조회는 요청 단위로 공유한다. 기존 60초 캐시와 공급원 쿼터가 적용되므로 `get_area` 수와 **실제 외부 API 호출 수는 다르다**. 캐시 적중 여부를 이 내부 진단만으로 확정할 수 없어 `external_api_call_count=None`으로 표시한다. 이번 합성/mock 테스트에서 실제 외부 API 호출은 0회였다. STEP 10에서 운영 계측과 3초 동기 응답을 기준으로 기본 8곳·2초 값을 확정해야 한다.

예산 초과는 조회 전 `PopulationCollectionBudgetExceeded`, 시간 초과는 `TimeoutError`다. 내부 수집 진입점은 이를 `population_area_budget_exceeded`/`population_collection_timeout`의 `insufficient`로 바꾸고 기본 후보 순서를 유지한다. `SeoulCrowdService`는 v2 취소 시 **공유 대기자가 없는** 공급원 작업만 중단한다. 다른 요청이 같은 작업을 기다리면 그 조회는 계속된다. 계획 단계의 동기 기하 계산은 제한 시간 경과를 계산 후 확인하므로 극단적으로 긴 입력에서 계산 도중 선제 중단까지 보장하지는 않는다.

## 테스트와 기존 기능 영향

- 새 보완 테스트 9개 및 기존 v2·STEP 05~07·v1·서울시 인구/도로 서비스 관련 회귀 포함 **120 passed**(최종 전체 실행).
- 첫 전체 실행에서 기존 `test_seoul_crowd.py::test_P3_partial_failure_preserves_order_and_uses_nearest_success[replacement]` 1건이 실패했다. 단독 재실행과 전체 재실행에서는 통과했다. 일시적 테스트 변동 가능성을 기록하며 결함이 해소되었다고 단정하지 않는다.
- Windows 가상환경에는 POSIX `fcntl`이 없어 회귀 실행 시 테스트 프로세스 메모리에서만 임시 대체했다. WSL 상태 확인이 실패하여 Linux에서의 `fcntl` 실제 잠금 검증은 수행하지 못했다.
- 기존 `route_comparison.py`/`enrich_route_response`는 계속 v1을 사용한다. v2 선택적 수집은 A04/A05 응답·프론트엔드·추천 순위에 연결하지 않았다. 공급원 서비스의 취소 옵션 기본값은 `False`로 기존 사용자는 영향을 받지 않는다.

## STEP 10 가능 여부

내부 v2 계산·보호 로직은 API 연동 설계를 검토할 수 있는 상태다. STEP 10에서 기본 후보와 추천 ID의 응답 계약, 카카오 접근 보행 누락에 따른 실제 추천 가능률, 3초 지연/호출 예산, 실제 외부 호출 계측, Linux 취소·잠금 회귀를 확인해야 한다. 도로 점수화와 교통 돌발 신규 반영은 계속 보류한다. STEP 10 구현은 이번 작업에 포함하지 않았다.
