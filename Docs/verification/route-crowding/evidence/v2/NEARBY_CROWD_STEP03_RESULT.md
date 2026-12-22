# NEARBY CROWD STEP 03 — CityData 연결 및 혼잡 비교

기준은 `yubeen-nearby-crowd`의 `5ace75d`와 작업 트리의 STEP 02 파일이다.

## 신규 파일

- `backend/api/services/route_nearby_crowd.py` — 비동기 compare_nearby_crowd
- `backend/tests/routes/test_route_nearby_crowd.py` — 오프라인 시험 18건
- `output/NEARBY_CROWD_STEP03_RESULT.md` — 이 기록

## 판정 기준

1. 후보 ID는 고유한 비어 있지 않은 문자열이어야 한다. 전체 후보의 유한한 양수 소요 시간 중 최단값을 기준으로 삼는다. 시설 미확인과 미관측 경로도 기준에 포함한다. 추가 15분 이하이면서 최단 시간의 130% 이하인 후보만 남긴다.
2. STEP 02 identify_facility로 방문 마지막 하차 또는 귀가 첫 승차를 확인한다. metro_map의 공식 폴리곤 매핑에서 250m 이내 단일 구역만 사용한다. 최단 거리 차 25m 이내의 경쟁 구역은 제외한다.
3. 적격 경로의 소요 시간 순으로 고유 구역을 최대 8개 선택한다. 같은 구역은 한 번만 조회한다. 구역이 두 개 미만이거나 실공급원 설정이 꺼져 있으면 조회하지 않는다.
4. seoul_crowd.get_service().get_area의 캐시·쿼터·최근 성공값 정책과 metro_map._resolved_area를 사용한다. 관측 후 45분까지 허용하며 기존 정책상 미래 시각은 5분까지만 허용한다. 조회 실패 시 신선한 대체값이 있으면 사용 여부를 표시한다. 유효한 값이 없으면 등급을 비운다.
5. 서로 다른 시설 두 곳 이상과 서로 다른 관측 구역 두 곳 이상이 필요하다. 여유, 보통, 약간 붐빔, 붐빔 순이며 같은 등급 안에서는 시간순이다. 전체 동급이면 tied로 시간 기준 후보만 반환하고 crowd_advantage는 false다. 같은 구역뿐이면 insufficient로 추천을 보류한다. 등급 차가 있을 때만 recommended로 판정한다.
6. 결과에 출처·최단 시간·추천 후보 ID·사유와 후보별 시설·구역·유효 관측 시각·등급·사유를 담는다. 차내 혼잡과 가중 점수는 사용하지 않는다.

## 검증과 한계

- 신규 18건 및 기존 126건 통과, 실패 0건, 건너뜀 1건, 경고 22건. 방문·귀가, 모의 폴리곤과 실제 매핑 로직, 동급·동일 구역, 신선도 경계, 조회 실패, 구역 상한, 우회 양쪽 경계와 후보 부족을 검증했다.
- 기존 시험 범위는 route_nearby_facility, route_crowding_v2 및 followup, bus_route_identity, metro_station_access, metro_map, seoul_crowd다. 기존 비동기 시험은 AnyIO 자동 모드로 실행했다. 기본 실행에서 CityData 시험이 멈춰 최종 통합 실행은 시험 프로세스의 DefaultSelector.select 대기 상한을 20ms로 설정했다. 서비스 코드와 시험 파일에는 이 설정을 넣지 않았다.
- BIS 원본 미보유로 기존 3412번 공개 자료 시험을 건너뛰었다. CityData 실호출 및 실제 버스 관측 구역 정확도는 검증하지 않았다. 8구역 밖 후보는 관측하지 않아 더 낮은 등급이 있어도 선택할 수 없다.
- STEP 02와 기존 v2·API·UI·Agent·Auto-Healing은 그대로 두었다. 5유형 연결, DB·Redis 변경, 커밋·푸시 및 STEP 04는 수행하지 않았다.
