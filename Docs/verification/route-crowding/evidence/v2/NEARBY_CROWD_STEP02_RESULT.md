# NEARBY CROWD STEP 02 — 교통시설 탐색 및 식별

작업 기준은 `yubeen-nearby-crowd`의 `5ace75d`이며 작업 경로와 함께 확인했다.

## 신규 파일

- `backend/api/services/route_nearby_facility.py` — 오프라인 탐색과 경로별 시설 식별
- `backend/tests/routes/test_route_nearby_facility.py` — 단위 테스트 22건
- `output/NEARBY_CROWD_STEP02_RESULT.md` — 이 기록

## 판단 기준

- `nearby_facilities`는 축제 직선거리 1,000m 이내를 탐색한다. 지하철은 metro_map의 가까운 역·호선 12개를 사용한다. 버스는 양방향 승강장이 별도 ID인 경우를 고려해 12개 지점에 두 방향씩 담을 수 있도록 24개 ID로 제한했다. 실제 밀도 통계가 없는 임시 상한이며 방향별 짝을 보장하지 않는다. 거리와 ID 순으로 정렬하고 정류장별 노선 목록을 제공한다. 카탈로그 부재는 bus_catalog_available로 구분한다.
- `identify_facility`는 visit에서 마지막 대중교통 하차, return에서 첫 대중교통 승차를 선택한다. 도보만 건너뛰며 실패 시 다른 환승 구간으로 대체하지 않는다. 목록 상한과 독립적으로 공식 좌표의 거리를 반올림 전에 확인한다.
- 지하철은 metro_station_access로 양 끝 역명·호선·좌표(500m 이내)의 유일성을 확인한다. 제공 ID도 있으면 일치해야 한다. 경로 양 끝은 대응 역에서 500m 이내이며 반대편 역보다 가까워야 한다.
- 버스는 주입받은 BusRouteLinkCatalog와 identify_bus_leg로 노선·정류장 순서의 유일성, 공식 위치와 경로의 일치 및 진행 방향을 확인한다. 제공 좌표가 있으면 30m 이내여야 한다. 정류장 좌표가 없는 후보도 공식 좌표와 경로가 모두 검증되면 허용한다.
- 식별 결과에 시설 ID·이름·좌표·노선·승하차 역할·축제 직선거리(m)를 담는다. 방향은 해당 구간의 승차 ID와 하차 ID 순서로 표시한다. 동명 중복, 방향 불일치, 필수 근거 누락, 반경 초과 등은 facility_unverified와 사유를 반환한다.

## 검증 및 한계

기존 가상환경에서 pytest-asyncio를 사용할 수 없어 AnyIO 자동 모드로 비동기 테스트를 실행했다.

```bash
python -B -m pytest -p no:cacheprovider -q backend/tests/routes/test_{route_nearby_facility,route_crowding_v2*,metro_station_access,bus_route_identity}.py backend/tests/crowd/test_metro_map.py -o anyio_mode=auto -rs
```

- 신규 22건과 기존 57건 통과, 실패 0건, 건너뜀 1건, 경고 22건(asyncio 마커 미인식 등). 방문·귀가, 환승, 양 수단의 역방향과 ID 충돌, 동명, 좌표 누락, 반경 경계, 목록 제한과 v2 회귀를 확인했다.
- BIS 원본 CSV 부재로 test_bus_route_identity.py의 3412번 공개 자료 시험을 건너뛰었다. 버스 검증은 기존 합성 BUS fixture와 경계 조건 모의 시험에 한정된다. 실제 BIS 정류장·노선 매핑, 실제 방향별 식별률과 24개 상한의 지역별 포함률은 미검증이다.
- 지하철은 저장소 역 위치 마스터를 사용했다. 공식 상하행·종착역 및 실서비스 제공자 ID 체계의 호환성은 검증하지 않았다.
- 기존 v2·API·UI·Agent·Auto-Healing에 연결하거나 변경하지 않았다. 외부 API 호출, DB·Redis 변경, Docker 재빌드, 커밋·푸시 및 STEP 03은 수행하지 않았다.
