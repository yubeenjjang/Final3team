# 혼잡 구역 승인 기준 대표 사례 검증 기록 (2026-11-30)

> 당시 운영·검증 기록입니다. 환경과 정책은 기록일 기준입니다.

## 1. 목적

강사 11/27 피드백 4·5번 요청에 따라 혼잡 구역 승인 기준을 통합본 코드에서 대표 사례 2건으로 확인하고 결과를 남긴다.

> "혼잡 구역의 승인 기준을 대표 사례로 확인해 주세요. 자동 승인할 사례와 사람이 검토해야 할 경계 사례를 하나씩 잡고, 통합본에서 각각 기대한 결과가 나오는지 남겨 주세요."

- 기준 통합본 커밋: `7042ff6` (`origin/ohyun`, 브랜치 `ohyun-crowd-cases`)
- 사용 자료: 공식 구역 `backend/api/data/seoul_areas.json` (121곳), 매핑 `backend/api/data/seoul_crowd_mapping.json` (188건)
- 시험 파일: `backend/tests/crowd/test_crowd_approval_cases.py`

## 2. 승인 기준 요약 (`seoul_crowd.get_crowd`)

서울시 공개 축제(유효 좌표 존재)에 대해 아래 3단계 순서로 구역을 결정한다.

1. **수동 승인 매핑 우선** (`seoul_crowd_mapping.approved_area_codes`): 매핑 파일에 사람이 승인한 구역이 있으면 그 구역을 사용한다(좌표 편차 `MAX_COORDINATE_DRIFT_M = 100.0m` 이내 유지).
2. **사람 검토 대상 차단** (`seoul_crowd_mapping.needs_human_review`): 여러 장소·경로(`multiple_sites_or_route`), 장소 확인 필요(`venue_to_confirm`·`missing_venue_name`), 승인 취소 이력이 있으면 자동 승인하지 않고 `unsupported` / `no_approved_mapping`을 반환한다.
3. **공식 구역 자동 분류** (`seoul_areas.classify_areas`, 경계 기준 `BOUNDARY_REVIEW_DISTANCE_M = 25.0m`):
   - 공식 구역 **안쪽 깊이 > 25m**: 자동 승인(깊이순 최대 3구역) 후 혼잡 조회
   - 경계에서 **안·밖 25m 이내**(`near_boundary`): `unsupported` / `no_approved_mapping`(사람 검토, 공급원·할당량 미사용)
   - 모든 구역 바깥 **25m 초과**: `unsupported` / `no_nearby_areas`(공급원·할당량 미사용)

## 3. 실행 명령

저장소 루트에서 아래 명령으로 전체 시험과 대표 사례 시험을 실행한다.

```bash
env -u TEST_DB_URL -u TEST_DB_APP_URL -u TEST_DB_MIGRATION_URL \
  uv run --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  --with-requirements backend/agents/requirements.txt \
  python -m pytest backend/tests/crowd/test_crowd_approval_cases.py -v
```

```bash
env -u TEST_DB_URL -u TEST_DB_APP_URL -u TEST_DB_MIGRATION_URL \
  uv run --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  --with-requirements backend/agents/requirements.txt \
  python -m pytest backend/tests -q
```

## 4. 대표 사례 검증 결과

| 구분 | 축제 · ID · 좌표 · 출처 | 기대 결과 | 실제 결과 (통합본 시험 확인값) | 판정 |
|---|---|---|---|---|
| **자동 승인** | **서울한국춤페스티벌**<br>`fst_01M8CTH3WSE4YSK36D81HYHP22`<br>`37.5595422700, 126.9947387353`<br>서울특별시 중구 퇴계로34길 28 (필동2가) · 서울남산국악당, 남산골한옥마을 천우각 일대<br>출처: TourAPI `detailCommon2` (`축제_실제데이터_한국춤_빛초롱.json`), 매핑 미등록(신규) | `classify_areas`: `auto_areas=[POI091]`, `near_boundary=False`<br>`get_crowd`: `status="ok"`, 구역 `POI091`, 공급원 1회 호출 | 구역: `POI091` 남산공원 (단독)<br>안쪽 깊이: **61.8m** (`61.79m > 25.0m`, `distance_m=0.0`)<br>`classify_areas`: `auto=[POI091]`, `near_boundary=False`<br>응답: `status="ok"`, `unsupported_reason=None`, `relation_type="contains"`<br>공급원 호출: **1회** (`POI091`) | **통과** |
| **경계 검토** | **쿼드, 연극의 질문들：〈화염〉**<br>`fst_01M835BNYT86BT58734QGGXYWV`<br>`37.583699, 127.003717`<br>서울특별시 종로구 동숭길 122 (동숭동) · 대학로극장 쿼드 (11/14~12/6 진행 중)<br>출처: `seoul_crowd_mapping.json` (`decision="review_required"`, `reasons=["near_boundary"]`, `approved=False`) | `classify_areas`: `auto_areas=()`, `near_boundary=True`<br>`get_crowd`: `status="unsupported"`, `unsupported_reason="no_approved_mapping"`, 공급원 0회 · 할당량 파일 미생성 | 매핑 후보: `POI054` 혜화역 (`boundary_distance_m=19.8m <= 25.0m`, `approved=False`)<br>실측 안쪽 깊이: **19.8m** (`19.84m <= 25.0m`)<br>`classify_areas`: `auto=()`, `near_boundary=True`<br>응답: `status="unsupported"`, `unsupported_reason="no_approved_mapping"`, `areas=[]`<br>공급원 호출: **0회**, 할당량 파일 미생성 | **통과** |

추가 확인: `BOUNDARY_REVIEW_DISTANCE_M == 25.0` 일치.

## 5. 한계

- **공급원 모의 응답**: 이번 1단계 검증은 서울시 외부 API를 호출하지 않고 `httpx2.MockTransport`와 저장된 관측 픽스처(`citydata_ppltn_observed.json`)로 확인했다. 실제 서울시 `citydata_ppltn` 응답 확인은 2단계 노트북 실운영 확인에서 수행한다.
- **좌표 기준 차이**: 서울한국춤페스티벌 좌표는 TourAPI `detailCommon2` 원문 기준이다. 노트북 운영 DB에 저장된 좌표가 다를 수 있으며, 매핑 편차 허용 기준(`MAX_COORDINATE_DRIFT_M = 100.0m`) 및 자동 분류 결과에 영향이 없는지는 2단계에서 함께 확인한다.

## 6. 2단계 노트북 실운영 확인 (2026-11-30 13:38 KST)

- 대상: 학원 노트북 prod(`CROWD_PROVIDER=real`, `FESTIVAL_DATA=db`), 백엔드 = `ohyun-web` 병합본 `80f6228`(ohyun `79b10e7` 이전 승인 로직 `cb3da74` 포함) + 예진 작업 합본, 화면 `25f652e`
- 방법: 노트북 안에서 `curl localhost:8000/api/v1/festivals/{id}/crowd` 1번씩. 노트북 DB는 `BEGIN READ ONLY`로 축제 좌표·공개 여부만 읽음
- 서울시 API 사용량(`crowd_quota.json` `seoul_citydata`): 호출 전 **8** → 호출 후 **9** (한국춤 1회만 외부 호출)

| 사례 | 노트북 DB(좌표·공개) | 기대 | 실제 응답 | 판정 |
|---|---|---|---|---|
| 자동 승인: 서울한국춤페스티벌 `fst_01M8CTH3WSE4YSK36D81HYHP22` | 37.559542, 126.994739 (TourAPI와 같음, 소수 6자리) · approved·공개 · upcoming 12/7~12/8 | `ok`, POI091 남산공원, 서울시 1회 | HTTP 200 `status="ok"`, 구역 `POI091` 남산공원 `contains`, 혼잡 **보통**(기준 2026-11-30 13:10 KST), 안내 "행사장 안 혼잡과 다를 수 있어요"·출처 표시 | **통과** |
| 경계 검토: 쿼드 〈화염〉 `fst_01M835BNYT86BT58734QGGXYWV` | 37.583699, 127.003717 (매핑과 같음) · **pending·비공개** | (공개 전이라 사용자 API에서는 축제 자체가 안 보여야 함) | HTTP 404 `FESTIVAL_NOT_FOUND`, 서울시 호출 0 | 비공개 축제 차단은 정상. **경계 판정은 공개 API로 확인 불가** → 아래 대체 사례로 확인 |
| 경계 검토(대체): 창경궁 야연 `fst_01M835BKV4KN9QKRM1P2H58ZY2` | 37.578881, 126.996449 (매핑과 같음) · approved·공개 · ended | 매핑 `review_required`/`near_boundary`, POI012 창덕궁·종묘 경계 **14.5m**(≤25m) → `unsupported`/`no_approved_mapping`, 서울시 0회 | HTTP 200 `status="unsupported"`, `unsupported_reason="no_approved_mapping"`, 구역 없음, 안내 "관측 구역 경계 근처 축제라 확인 후 주변 지역 혼잡을 연결할 예정이에요." | **통과** |

- 결론: 통합본(시험)과 노트북 실운영 모두 **자동 승인 = 서울한국춤페스티벌 → 남산공원**, **경계 25m 안 = 사람 검토(자동 연결 안 함·외부 호출 없음)** 로 기대한 결과가 나왔다.
- 참고: 〈화염〉은 관리자 검토(`pending`) 뒤 공개되면 같은 경계 판정을 받는다(1단계 시험으로 코드 동작은 확인).
