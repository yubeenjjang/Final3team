# 12/8 대표 축제 연속 시연 점검 (2026-12-01)

- 대표: 서울한국춤페스티벌 (`fst_01M8CTH3WSE4YSK36D81HYHP22`), 12/7~12/8.
- 확인 범위: Festival Agent 검색에서 대표 ID를 확인 → 같은 ID 상세 조회 → Route Agent의 A04/A05 귀가 경로 조회. 세 단계가 한 번의 명령으로 실행된다.
- 통과 조건: 검색·상세의 ID 일치, 두 축제 응답 모두 실제 DB, 귀가 경로 `answered`, 공급원 `tmap`, 경로 응답 `is_mock:false`. 보고서에는 경로 본문·접근 토큰·목적지를 기록하지 않는다.
- 고정 응답 시험: Windows, Python 3.14.8에서 `python -m unittest tests.agents.test_demo_journey tests.agents.test_route_live -q` → 5개 통과. 코드 기준은 `dayoung fee7f31`이다.
- 실제 연속 실행: 다영님이 12/1 09:04 KST 맥북에서 공유한 [안전한 결과 JSON](Demo_journey_live_2026-12-01.json)은 `passed:true`였다. 검색·상세의 `matched_id`가 모두 대표 ID와 같고, 두 Festival 도구가 실제 응답이었다. A04 `request_return_route` 1회가 `ready`로 끝나 Route Agent가 `answered`를 반환했다. `provider:tmap`, `is_mock:false`, `real_verified:true`, `queried_at:2026-12-01T09:04:42.859895+09:00`, 경과 807.91ms였다.
- 이 실행에서 A05는 호출되지 않았다. A05의 처리 중→완료는 별도 모의 HTTP 시험 범위다. 지도 화면 표시 여부도 이 결과에 포함되지 않는다.
- 실행 기준: 다영님이 같은 맥북 터미널에서 `git rev-parse --short HEAD` → `fee7f31`, `"$test_dir/venv/bin/python" --version` → `Python 3.14.7`을 확인했다. 실제 호출은 이 가상환경 Python으로 실행했다.
- 12/1 점검기 보완: 이후 실행부터 검색·상세 응답의 `event_status`·`start_date`·`end_date`도 보고서에 기록한다. 앞선 `fee7f31` 출력에는 이 필드가 없으므로 12/1 실호출의 당시 상태를 새 코드로 소급해 확인한 것으로 보지 않는다.
- 12/1 공개 상태 별도 조회: 다영님이 `q=서울한국춤페스티벌`, `region=SEOUL`로 목록 API를 직접 조회한 공유 출력에서 `is_mock:false`, `total:1`, ID `fst_01M8CTH3WSE4YSK36D81HYHP22`, `event_status:upcoming`, 기간 `2026-12-07`~`2026-12-08`, 출처 `tourapi`, `last_synced_at:2026-12-01T06:00:05.433196+09:00`을 확인했다. [공유 응답의 필요한 필드](Demo_festival_status_2026-12-01.json)에 남겼다. 이 별도 조회에는 귀가 경로 호출이 없고, 12/8 당일 `ongoing` 상태를 확인한 결과도 아니다.
- 앞선 개별 실호출: 11/30 귀가 경로에서 같은 대표 ID로 TMAP `answered`, `is_mock:false`를 확인했다. 상세 결과는 [Route_live_2026-11-30.md](../route-agent/Route_live_2026-11-30.md)에 있다.

시연 환경에서 `backend/`로 이동한 뒤 다음 명령을 실행한다. 축제 공개 상태와 실제 경로 공급원이 바뀔 수 있으므로 결과를 다시 확인한다.

```bash
python -m agents.check_demo_journey \
  --base-url '<API 주소>/api/v1' \
  --festival-id fst_01M8CTH3WSE4YSK36D81HYHP22 \
  --festival-name '서울한국춤페스티벌' \
  --destination-query '서울역'
```

실행할 때 `git rev-parse --short HEAD`, Python 버전, 명령, 전체 보고서의 안전한 메타데이터와 종료 코드를 같은 증빙에 남긴다. 12/8 검색 조건에 맞는 대표 축제가 공개되지 않거나 경로가 실패하면 `passed:false` 또는 오류로 처리하고 원인을 기록한다.

## 대표 축제 변경 검토

팀에서 청계천 축제로 교체를 논의 중이다. 아래 두 후보는 **서로 다른 축제**이므로 이름과 공개 DB ID를 묶어서 선택한다. 12/8에는 두 축제 모두 개막 전 `upcoming`일 것으로 예상되며, 발표 당일 실제 API 상태를 다시 확인한다.

| 후보 | 공개 DB ID | 공식 일정 | 12/8 시연에서 가능한 설명 |
|---|---|---|---|
| 청계천의 빛 | `fst_01M835BMB1QD1DFYQEN3GR8FVK` | [문화체육관광부 안내](https://www.mcst.go.kr/site/s_culture/festival/festivalView.jsp?pRo=8&pSeq=13572): 12/11~12/31 | 예정 축제 탐색·상세·동선/귀가 계획 |
| 서울빛초롱축제 | `fst_01M835B57450M888RBNEFVRWWA` | [서울시 공식 안내](https://festival.seoul.go.kr/festival/main/festivalView.do?festacode=983): 12/11~1/31 | 예정 축제 탐색·상세·동선/귀가 계획. 11/26의 실제 주변 지역 혼잡 조회 증빙은 있으나 12/8 행사장 인파 증빙은 아님 |

어느 축제를 택하든 같은 ID로 검색→상세→귀가를 재실행한다. 주변 혼잡은 관측 구역·시각·출처가 확인된 **현재 지역 혼잡**으로 설명하고, 아직 열리지 않은 축제의 현장 혼잡으로 소개하지 않는다. 지도 탭 포함 여부는 발표 화면에서 경로가 실제로 표시되는지 확인한 뒤 팀이 결정한다.
