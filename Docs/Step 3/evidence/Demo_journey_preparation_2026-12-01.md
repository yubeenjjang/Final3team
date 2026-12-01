# 12/8 대표 축제 연속 시연 점검 (2026-12-01)

- 대표: 서울한국춤페스티벌 (`fst_01M8CTH3WSE4YSK36D81HYHP22`), 12/7~12/8.
- 확인 범위: Festival Agent 검색에서 대표 ID를 확인 → 같은 ID 상세 조회 → Route Agent의 A04/A05 귀가 경로 조회. 세 단계가 한 번의 명령으로 실행된다.
- 통과 조건: 검색·상세의 ID 일치, 두 축제 응답 모두 실제 DB, 귀가 경로 `answered`, 공급원 `tmap`, 경로 응답 `is_mock:false`. 보고서에는 경로 본문·접근 토큰·목적지를 기록하지 않는다.
- 고정 응답 시험: Windows, Python 3.14.8에서 `python -m unittest tests.agents.test_demo_journey tests.agents.test_route_live -q` → 5개 통과. 코드 기준은 `dayoung fee7f31`이다.
- 실제 연속 실행: 다영님이 12/1 09:04 KST 맥북에서 공유한 [안전한 결과 JSON](Demo_journey_live_2026-12-01.json)은 `passed:true`였다. 검색·상세의 `matched_id`가 모두 대표 ID와 같고, 두 Festival 도구가 실제 응답이었다. A04 `request_return_route` 1회가 `ready`로 끝나 Route Agent가 `answered`를 반환했다. `provider:tmap`, `is_mock:false`, `real_verified:true`, `queried_at:2026-12-01T09:04:42.859895+09:00`, 경과 807.91ms였다.
- 이 실행에서 A05는 호출되지 않았다. A05의 처리 중→완료는 별도 모의 HTTP 시험 범위다. 지도 화면 표시 여부도 이 결과에 포함되지 않는다.
- 실행 기준: 다영님이 같은 맥북 터미널에서 `git rev-parse --short HEAD` → `fee7f31`, `"$test_dir/venv/bin/python" --version` → `Python 3.14.7`을 확인했다. 실제 호출은 이 가상환경 Python으로 실행했다.
- 앞선 개별 실호출: 11/30 귀가 경로에서 같은 대표 ID로 TMAP `answered`, `is_mock:false`를 확인했다. 상세 결과는 [Route_live_2026-11-30.md](Route_live_2026-11-30.md)에 있다.

시연 환경에서 `backend/`로 이동한 뒤 다음 명령을 실행한다. 축제 공개 상태와 실제 경로 공급원이 바뀔 수 있으므로 결과를 다시 확인한다.

```bash
python -m agents.check_demo_journey \
  --base-url '<API 주소>/api/v1' \
  --festival-id fst_01M8CTH3WSE4YSK36D81HYHP22 \
  --festival-name '서울한국춤페스티벌' \
  --destination-query '서울역'
```

실행할 때 `git rev-parse --short HEAD`, Python 버전, 명령, 전체 보고서의 안전한 메타데이터와 종료 코드를 같은 증빙에 남긴다. 12/8 검색 조건에 맞는 대표 축제가 공개되지 않거나 경로가 실패하면 `passed:false` 또는 오류로 처리하고 원인을 기록한다.
