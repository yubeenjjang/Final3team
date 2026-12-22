# NEARBY CROWD STEP 05-H — 시설 식별 재검증 및 재실측 준비

## 변경 사항

- STEP 05-G 미커밋 구현은 유지했다. `RouteQuery.festival_side`로 방문 `last`, 귀가 `first`를 카카오 도보 보완기에 전달한다. 축제 측 도보만 우선 조회하며 여정당 추가 도보 API 호출 상한은 **2회**다. 다른 쪽 도보를 임의 보완하지 않는다.
- 수정 파일: `backend/api/providers/route_base.py`, `backend/api/providers/kakao.py`, `backend/api/providers/kakao_walk.py`, `backend/api/services/real_routes.py`, `backend/tests/routes/test_kakao_access_walk.py`, `backend/tests/routes/test_p9_real_routes.py`. 기존 v2·5유형·1km·45분·우회·공식 매칭 기준은 유지했다.

## 실제 API 재실측 여부와 전후 비교

- 2026-12-18 KST 기존 쿼터 기록은 카카오 기본 경로 **8회**, CityData **11회**다. 실측 전용 `.env.nearby-crowd-measure`의 `ROUTE_KAKAO_DAILY_LIMIT=0`, `CROWD_SEOUL_DAILY_LIMIT=0`이며, 설정 상향·기록 초기화가 금지되어 있다. 따라서 서울빛초롱축제↔서울역 방문·귀가 API 호출은 **0회**로 중단했다. TMAP도 0회다.

| 항목 | STEP 05-F 실제 측정 | STEP 05-H |
|---|---|---|
| 여정 | 방문·귀가 각 1회, 카카오 `ready` | 쿼터 차단으로 재실측 없음 |
| 주변 시설 | 지하철 6곳, 단일 구역 3곳 | 새로운 실제 수치 없음 |
| 허용 우회 후보 시설 식별 | 0/8 | 코드 보완 오프라인 통과, 실제 비율 미측정 |
| 축제 측 도보·전체 경로 연결 | 진입 0건·성공 0/8 | 방향별 도보 우선 보완 시험 통과, 실제 비율 미측정 |
| 실패 사유 | BIS 카탈로그 없음 6, 지하철 좌표 근거 없음 2 | 외부 BIS 경로 연결·공급자 경로선 역 식별 보완 완료, 실제 개선량 미측정 |
| CityData·혼잡 판정 | 단일 구역 3/6, 신선 3/3, 모두 `보통`; 연결 후보 부족으로 보류 | 신규 관측·판정 없음 |
| 선택 사유 | 최종 시설·경로 없음 | 미측정; 동급은 혼잡 우위 없음/시간 우선으로 구분하는 코드 유지 |
| 총 응답 시간 | 방문 10076ms, 귀가 2388ms | 미측정 |
| 공급자·v2·시설 탐색·매핑·연결 시간 | STEP 05-F에는 총 시간만 저장 | 새 `timing_ms`는 시설 단계별 오프라인 시험 통과; 실제 분해 시간 미측정 |
| 실제 호출 증분 | 카카오 2, CityData 5, TMAP 0 | 카카오 0, CityData 0, TMAP 0 |

## 외부 원본 재검증과 시험

- BIS 원본 `/home/yubeen/work/noldaga-data/road_source`를 직접 읽어 기존 skip 시험과 같은 3412번 노선·정류장 순서·경로선 검증이 **통과**했다. pytest의 1건 skip은 worktree 고정 `output/road_source` 경로가 없어서이며 코드 실패가 아니다.
- STEP 49의 이전 실패 4건은 외부 원본의 절대 경로(`open_data/step42`, `step45`, `road_source`, `sdot_source`)를 시험 모듈에 메모리에서 전달해 **4건 모두 통과**했다. worktree 고정 경로 누락이 원인이며 원본 복사·수정·링크 생성은 하지 않았다.
- 관련 오프라인 회귀 **242건 통과, 1건 경로 조건으로 skip, 실패 0건**. `git diff --check` 통과. 시험 중 외부 API·운영 DB·Redis·Docker 변경 없음.

## 남은 결함과 병합 판단

- 실제 시설 식별률, 축제 측 도보 연결률, 전체 경로 연결률, 응답 병목 개선은 쿼터가 허용하는 날의 단일 재실측 전까지 확인되지 않았다. STEP 05-F의 10.076초 병목 원인도 여전히 미확정이다.
- 기존 도보 보완기는 카카오 제공 경로선과 실제 도보 API 응답의 양 끝점·거리·연속성을 검증한다. 검증된 도보가 없으면 추천을 보류한다.
- **병합 보류**: 오프라인 회귀는 통과했으나 요청한 실제 재실측이 쿼터로 차단돼 목표 성능·식별 개선을 입증하지 못했다. 호출 한도를 상향하거나 기록을 초기화하지 않았다. 커밋·푸시도 하지 않았다.
