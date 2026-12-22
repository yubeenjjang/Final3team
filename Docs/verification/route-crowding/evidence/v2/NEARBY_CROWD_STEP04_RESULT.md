# NEARBY CROWD STEP 04 — 5유형 경로 추천 연결

작업 기준은 `yubeen-nearby-crowd`의 `5ace75d`와 작업 트리의 STEP 02·03 구현이다.

## 변경 파일

| 파일 | 작업 |
|---|---|
| `backend/api/services/real_routes.py` | 기존 공급자 후보로 주변 혼잡 판정 실행, 요청별 메모리 보관 및 만료 처리 |
| `backend/api/services/route_comparison.py` | 5유형 중 less_crowded 선택 및 보류 |
| `backend/api/services/route_nearby_crowd.py` | STEP 03 모듈에 시간 예산 검사, 공개 좌표 매핑 분리, 재조회 신선도 검사 추가 |
| `backend/tests/routes/test_route_nearby_integration.py` | 통합 및 보호 조건 시험 9건 추가 |
| `output/NEARBY_CROWD_STEP04_RESULT.md` | 결과 기록 |

## 연결 방식

- 실제 경로 처리에서 CityData가 활성화된 일반 요청에 대해 기존 후보를 compare_nearby_crowd에 넘긴다. 방문은 마지막 하차, 귀가는 첫 승차 시설을 사용한다. 추가 경로 검색을 하지 않는다. Agent 내부 요청은 주변 조회를 생략한다.
- STEP 03의 1km, 고유 구역 최대 8개, 관측 45분, 추가 15분과 30% 동시 제한을 유지한다. 지도 매핑 작업에는 공개 시설 좌표만 넘긴다. 기존 BIS 로더, CityData 서비스의 캐시·쿼터, 혼잡 작업 세마포어를 사용한다.
- 결과는 nearby_crowd_decision에 분리한다. recommended이면서 혼잡 우위가 참이고 후보 ID가 현재 목록에 있을 때만 less_crowded와 최상위 추천 ID를 지정한다. tied의 시간순 후보, insufficient, 판정이 없는 실제 경로는 혼잡 추천을 보류한다. 다른 네 유형의 계산과 후보 순서, v2 관측·점수 필드 및 75:25 계산은 유지한다.
- 기존 R2 경로 게이트를 유지하고 귀가 v2 처리 후 남은 시간만 이용한다. 주변 작업은 최대 3초로 제한하며 동기 응답 여유를 카카오 0.80초, TMAP 0.45초 확보한다. 조회 실패나 시간 초과는 주변 추천만 보류한다. 접수된 카카오 요청과 사전 로드 실패 시 주변 계산을 시작하지 않는다. 카카오 주변 결과는 동기 응답 이후 재사용하지 않는다.
- TMAP 판정은 요청별로 기존 경로 캐시 유효기간 안에서 사용한다. 재조회 시 45분이 지난 관측은 제외하고 다시 판정한다. DB·Redis에 새 판정을 저장하지 않으므로 다른 프로세스의 A05 요청이나 캐시 만료 후에는 주변 추천을 보류할 수 있다.

## 검증 결과와 한계

- 샌드박스에서 socketpair 송신이 PermissionError(EPERM)로 차단되는 것을 재현했다. asyncio의 스레드 완료 알림이 Selector 대기를 깨우지 못하는 현상과 일치한다. 외부 네트워크를 차단한 별도 사용자·네트워크 네임스페이스에서 Selector 수정 없이 AnyIO 자동 모드로 시험했다.
- 변경 전 202건 통과, 1건 건너뜀. 확대 시험 초회에는 모의 v2 응답 버전 누락과 동기 방문 토큰 가정으로 신규 6건이 실패했다. 모의 응답에 기존 버전을 명시하고 방문은 동일 요청 재전송, 귀가는 토큰 인증 조회로 검증했다.
- 최종 **227건 통과, 실패 0건, 건너뜀 1건, 경고 26건**. 신규 9건, 기존 218건 통과. 방문·귀가, 요청 재사용과 경로 호출 횟수, 동률·미관측·조회 실패·시간 초과, 나머지 네 유형 및 v2 보존, 신선도 만료, 카카오 접수 보호를 확인했다.
- 회귀 범위는 STEP 02·03, metro_map, metro_station_access, bus_route_identity, seoul_crowd, route_crowding_v2 및 followup, observation_service, step59_2_decision_budget, step59_6_collection_budget, route_comparison, p9_real_routes다.
- BIS 원본이 없어 기존 3412번 공개 자료 시험을 건너뛰었다. 신규 통합 시험은 공식 역 위치와 모의 경로·구역·관측을 사용했다. 외부 API 실호출, 운영 DB·Redis, 분산 R2 부하 검증은 수행하지 않았다. UI·Agent·Auto-Healing 파일 변경, 커밋·푸시 및 STEP 05는 수행하지 않았다.
