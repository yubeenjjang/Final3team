# 귀갓길 혼잡 적음 v2 — STEP 10 API 연동 결과

## 작업 기준과 범위

- 작업 브랜치: `backup/yubeen-crowd-map`; 기준 및 작업 후 HEAD: `4abdd6aac45d27ba716449bf2563c499062a6a06`.
- 기존 미커밋 변경과 미추적 파일을 보존했다. `origin/main`은 읽기 전용 참고 대상으로 두었고 병합·커밋·푸시하지 않았다.
- A04/A05의 실제 귀갓길 요청에 v2를 연결했다. DB 스키마, 프론트엔드, 환경변수, 통합 혼잡 지도, 방문 경로 API는 수정하지 않았다.
- 실제 외부 API 호출: **0회**. 모든 API 테스트는 가짜 길찾기 공급자, 합성 혼잡 결과 및 `MockTransport`를 사용했다. 아래 응답 예시는 합성 데이터다.

## 변경 파일 및 주요 함수

| 파일 | 변경 내용 |
| --- | --- |
| `backend/api/services/real_routes.py` | `_process`에서 길찾기 결과를 재사용해 v2를 한 번 수집한다. `_collect_crowd_v2`에서 경로 조회 후 남은 시간과 150ms 반환 여유를 반영한다. TMAP 결과의 기존 `evidence` JSON에 경로 좌표 없는 v2 요약을 기록하고, 메모리·DB A05 및 카카오 동기 A04 응답에 연결한다. |
| `backend/api/routers/routes/routes.py` | 실제 귀갓길 A04/A05에서 v1 혼잡 재수집을 제거하고 v2 결과를 추천 응답에 전달한다. 과거 저장 결과에 v2 요약이 없으면 `insufficient`를 부여한다. |
| `backend/api/services/route_comparison.py` | v2 추천 ID를 기본 후보 순서와 분리해 `less_crowded`에 연결한다. 기존 v1 계산 분기는 보존했다. |
| `backend/api/services/route_crowding.py` | `v2_response_summary`, `attach_v2_response`로 후보별 점수·관측 근거·결측 사유를 경로 좌표 없이 투영한다. P/S 수집 진단과 도로 제외 상태를 함께 전달한다. |
| `backend/api/services/seoul_crowd.py`, `backend/api/providers/seoul_citydata.py`, `backend/api/services/route_station_population.py` | 구역 조회, 캐시 적중, 실제 HTTP 요청 시도를 구분해 계측한다. 공유 중인 조회는 현재 요청의 실제 호출 수로 임의 귀속하지 않는다. |
| `backend/tests/routes/test_p9_real_routes.py`, 신규 `backend/tests/routes/test_route_v2_api.py`, 신규 `backend/tests/crowd/test_seoul_crowd_v2_metrics.py` | 응답 계약, 동기·비동기 A04/A05, 카카오 보관 제한, 시간 예산, 보류 조건, 저장 요약 및 계측 검증. |

STEP 05~09의 미추적 소스와 테스트는 그대로 사용했다. `route_crowding.py`와 `seoul_crowd.py`에 있던 이전 단계의 미커밋 변경은 보존한 상태에서 STEP 10 코드를 추가했다.

## A04/A05 처리 흐름

1. A04가 기존 TMAP 또는 카카오맵 길찾기를 한 번 수행한다. 이미 정규화된 후보를 v2 수집 함수에 전달하며 길찾기를 다시 호출하지 않는다.
2. 길찾기에 사용한 시간이 길면 혼잡 수집 시간을 줄인다. 3초 동기 응답 마감에서 반환 여유 150ms를 제외하고, STEP 09의 2초 제한을 상한으로 적용한다. 시간이 남지 않으면 수집을 생략하고 `insufficient`로 응답한다. 구역 상한은 기존 8개다.
3. TMAP 동기 완료는 A04에 결과를 반환한다. 비동기 접수는 202로 반환하고 백그라운드 처리 완료 후 A05가 저장된 요약을 읽는다. 반복 A05 조회는 혼잡을 재수집하지 않는다.
4. 카카오맵은 기존 동기 응답 방식과 저장 제한을 유지한다. 응답 직후 원문 요청과 상세 경로 후보를 A05용으로 보관하지 않는다.
5. A04/A05는 기본 후보 순서를 유지한다. `recommended_candidate_id`와 `route_recommendations.less_crowded.candidate_id`만 혼잡 추천을 가리킨다.

도로 조회는 기본 추천 흐름에서 실행하지 않는다. `R.score=null`, `R.included_in_score=false`다. 기존 P/S 가중치, 관측률 60%, 후보 간 격차 20%p, 우회 15분·30% 및 카카오 첫·끝 보행 누락 보호 기준은 변경하지 않았다. 교통 돌발의 신규 점수 반영도 없다.

## 응답 예시: 추천 성공

다음은 테스트의 **합성 후보·합성 관측값**을 줄여 적은 예시다. 실제 응답에는 기존 경로·추천 필드와 후보별 근거가 함께 있다.

```json
{
  "route_status": "ready",
  "score_version": "crowd-v2",
  "crowd_comparison_status": "compared",
  "recommended_candidate_id": "c2",
  "ranked_comparable_candidate_ids": ["c2", "c1"],
  "crowd_evidence_kind": "synthetic",
  "route_candidates": [
    {"candidate_id": "c1", "crowd_evidence_v2": {"status": "comparable", "score": 62.08, "coverage": {"P_time": 0.8, "P_distance": 0.8, "S": 0.8}, "signals": {"R": {"status": "not_applicable", "score": null, "included_in_score": false}}}},
    {"candidate_id": "c2", "crowd_evidence_v2": {"status": "comparable", "score": 20.83, "coverage": {"P_time": 0.8, "P_distance": 0.8, "S": 0.8}, "signals": {"R": {"status": "not_applicable", "score": null, "included_in_score": false}}}}
  ],
  "route_recommendations": {
    "fastest": {"status": "available", "candidate_id": "c1"},
    "less_crowded": {"status": "available", "candidate_id": "c2"}
  }
}
```

위 점수 숫자는 합성 테스트 후보의 계산 결과이며 실제 관측 측정값이 아니다. 테스트는 `recommended_candidate_id=c2`, 후보 기본 순서 `c1,c2`, 빠른 경로 `c1`의 구분을 검증한다.

## 응답 예시: 추천 보류

```json
{
  "route_status": "ready",
  "score_version": "crowd-v2",
  "crowd_comparison_status": "insufficient",
  "crowd_comparison_reason": "insufficient_sync_time",
  "recommended_candidate_id": null,
  "ranked_comparable_candidate_ids": [],
  "route_candidates": [
    {"candidate_id": "c1", "crowd_evidence_v2": {"status": "insufficient", "score": null}},
    {"candidate_id": "c2", "crowd_evidence_v2": {"status": "insufficient", "score": null}}
  ],
  "route_recommendations": {
    "fastest": {"status": "available", "candidate_id": "c1"},
    "less_crowded": {"status": "insufficient", "candidate_id": null}
  }
}
```

프론트엔드는 `score_version`, `crowd_comparison_status`, `recommended_candidate_id`, `ranked_comparable_candidate_ids`, 후보별 `crowd_evidence_v2` 및 `route_recommendations.less_crowded`를 사용하면 된다. 혼잡 근거의 적용 범위는 보행 구간과 역 주변 관측 구역이며, 카카오의 누락된 첫·끝 보행 구간은 확인된 것으로 표시하지 않는다. `crowd_collection_diagnostics`에는 구역 조회 수, 캐시 적중 수, 실제 외부 요청 수(확인할 수 없으면 `null`), 경로 조회·혼잡 수집 소요 시간과 시간 예산이 들어간다.

## 테스트와 제한

- 프로젝트 가상환경에서 관련 A04/A05·카카오·TMAP·v2 회귀 테스트 **132개 통과**. 테스트 명령은 `backend`에서 Python UTF-8 모드와 Windows `fcntl` 메모리 대체를 사용했다. WSL 실행 환경은 사용 가능하지 않아 Linux 자체 검증은 수행하지 못했다.
- A04 동기 완료 및 202→A05, A05 반복 조회, 카카오 동기·비저장, 예산·타임아웃 보류, 기본 경로·다른 추천 옵션 유지, v1 중복 수집 방지, TMAP의 기존 `evidence` JSON 저장을 확인했다. `MockTransport`의 HTTP 시도 계측과 캐시 적중도 검증했다.
- 실제 API 호출 및 운영 환경 3초 지연 분포는 검증하지 않았다. 공유 조회에 합류한 요청의 외부 호출 수는 정확히 귀속할 수 없으므로 `null`로 둔다. TMAP DB 결과를 **별도 프로세스에서 재조회하는 종단 간 테스트**와 Linux 회귀 테스트는 STEP 11 전 확인이 필요하다.
- 기존 v1 함수는 남아 있으나 실제 귀갓길 A04/A05는 v2가 보류될 때 v1 성공으로 전환하지 않는다. 다른 추천 옵션과 기본 후보 순서는 유지된다.

## STEP 11 진행 가능 여부

API 계약과 mock 기반 통합 테스트가 준비되어 프론트엔드 연동 설계는 진행할 수 있다. 실제 공급자 호출을 통한 시간 예산 조정, Linux 테스트 및 DB A05 종단 간 검증은 남아 있다. STEP 11 구현과 실제 API 검증은 이번 작업에 포함하지 않았다.
