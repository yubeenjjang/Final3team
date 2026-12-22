# NEARBY CROWD STEP 05-D — 실제 API 실측

- 작업본: `yubeen-nearby-crowd`. STEP 02~05-C 구현과 미커밋 변경은 유지했다. 기존 운영 DB에 쓰지 않았으며 `ROUTE_STORE=memory`로 실행했다. Docker 재시작, 커밋, 푸시는 하지 않았다.
- 서울빛초롱축제: 로컬 DB의 TourAPI `source_item_id=1095732`로 조회한 `festival_id=fst_01M835B57450M888RBNEFVRWWA`, 위도 `37.569204`, 경도 `126.977633`, 지역 `SEOUL`. 공개 축제 조회도 `FESTIVAL_DATA=db`에서 성공했다.
- 역 좌표는 저장소의 지하철 역 위치 마스터에서 서울역 1호선 `(37.556228,126.972135)`, 강남 2호선 `(37.497990,127.027912)`, 잠실(송파구청) 2호선 `(37.513262,127.100159)`을 사용했다.
- 기존 쿼터 기록 위치: `/home/yubeen/.local/state/noldaga/{route,crowd,info}_quota.json`. 실측 전 기록 날짜는 각각 2026-12-09, 2026-12-04, 2026-12-04였고 2026-12-18 사용량은 각각 0이었다. 기록을 삭제하거나 수동 초기화하지 않았다.
- 프로세스에서만 `ROUTE_TMAP_DAILY_LIMIT=0`, `ROUTE_KAKAO_DAILY_LIMIT=6`, `CROWD_SEOUL_DAILY_LIMIT=96`, 기존 쿼터 파일 경로를 지정했다. 이는 6회 실측 상한이며 공급자 계정 전체의 잔여량은 확인할 수 없다. 역 좌표를 직접 전달해 카카오 Local 검색 호출을 피했다.

| 역 | 방향 | 응답 시간(ms) | 후보 평가 수 | 공급자 | 주변 혼잡 판정 |
|---|---|---:|---:|---|---|
| 서울역 | 방문 | 1312 | 12 | kakao | insufficient_candidates |
| 서울역 | 귀가 | 579 | 12 | kakao | insufficient_candidates |
| 강남역 | 방문 | 332 | 11 | kakao | insufficient_candidates |
| 강남역 | 귀가 | 476 | 12 | kakao | insufficient_candidates |
| 잠실역 | 방문 | 384 | 12 | kakao | insufficient_candidates |
| 잠실역 | 귀가 | 803 | 12 | kakao | insufficient_candidates |

- 6회 모두 경로 상태 `ready`. 응답 시간 최솟값 332ms, 중앙값 528ms, 최댓값 1312ms. 후보 평가 총 71건 중 허용 우회 범위를 넘은 28건을 제외한 43건 모두 `facility_unverified`였다. 따라서 이번 표본의 시설 식별률은 **0/43**이다.
- 확인된 시설이 2곳 미만이어서 신규 주변 혼잡 로직의 CityData 구역 매핑·신선도 판정 단계에 도달하지 못했다. 매핑률과 관측 신선도는 산출 불가다. `recommended` 0회, `tied` 0회, 보류 6회이며 보류 사유는 모두 `insufficient_candidates`다. 이 결과는 판단 기준을 완화하지 않고 얻었다.
- 쿼터 기록 증분: **TMAP 0회, 카카오 대중교통 6회, CityData 6회, 기타 info 0회**. 신규 주변 혼잡 조회는 적격 후보가 없어 0회였으며 CityData 6회는 기존 v2 처리에서 발생했다. 실측 후 2026-12-18 기록은 카카오 6, CityData 6이다. 실측 프로세스의 설정 한도 기준 잔여는 카카오 0/6, CityData 90/96이다.
- BIS 원본이 없어 버스 식별률은 검증하지 않았다. 카카오 후보의 지하철 시설 식별이 전부 실패해 추천 우위, 동률 및 45분 신선도는 실제 관측값으로 검증하지 못했다. 기존 v2 귀가 응답 3건은 `insufficient`; 방문 3건은 v2 상태가 기록되지 않았다.
- 실행: `/home/yubeen/work/Final3team-yubeen/.venv/bin/python -B output/nearby_crowd_step05_d_measure.py` (실측용 `.env.nearby-crowd-measure`를 읽고 기존 쿼터 파일 사용). 6회 요약 근거: `output/nearby_crowd_step05_d_measurements.json`. 같은 날 재실행은 카카오 실측 상한 6에 걸려 중단된다.
