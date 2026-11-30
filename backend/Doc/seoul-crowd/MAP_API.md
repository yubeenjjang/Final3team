# 통합 혼잡지도 백엔드 응답 초안

`GET /api/v1/festivals/{festival_id}/crowd-map`는 서울 축제에 연결 가능한 지도 레이어를 돌려준다. 프론트 파일과 기존 `/crowd` 응답은 변경하지 않는다.

- `layers.population.features`: 공식 구역의 GeoJSON Polygon/MultiPolygon. 좌표 순서는 `[경도, 위도]`다. 기존 승인 매핑 및 오현님 `cb3da74`의 경계 안쪽 25m 초과 자동 판정을 사용한다. 사람 검토 대상은 자동 판정에서 제외한다.
- 각 구역 `properties`: `area_code`, `area_name`, `status`, `congest_level`, `population_min/max`, `observed_at`, `source`. 실패·결측에는 혼잡값과 관측시각을 `null`로 둔다. `stale` 값은 오래된 관측값임을 나타낸다.
- `layers.metro_access.features`: 시설 DB를 실모드로 사용할 때 축제 500m 안의 지하철역 위치 Point. `crowd_scope=outside_access_only`이며 혼잡 등급은 제공하지 않는다. `containing_area_codes`는 역 좌표가 공식 구역 안쪽에 있을 때의 구역 코드다. 역 내부·승강장·열차 혼잡을 뜻하지 않는다.
- `layers.road_traffic`: 실제 링크 선형과 방향이 아직 검증되지 않아 `unavailable`, `features=[]`로 돌려준다. 지도에서 임의 도로선을 그리거나 인파 등급을 도로 등급으로 대체하지 않는다.
- 서울 외 지역은 `unsupported`; 실혼잡 공급원이 비활성화되거나 연결된 구역이 없으면 해당 레이어를 `unavailable`로 돌려준다. 혼잡 조회 실패가 축제 상세·기본 귀가 API를 막지 않는다.

실행 조건: `FESTIVAL_DATA=db`, `CROWD_PROVIDER=real`, `FACILITIES_PROVIDER=real`, 서울시 API 키 및 기존 DB 시설 자료. 실모드가 아닌 경우 모의 혼잡값을 실제 지도 정보로 반환하지 않는다. 기존 공급원 캐시·호출 한도·45분 stale 판정을 재사용한다.
