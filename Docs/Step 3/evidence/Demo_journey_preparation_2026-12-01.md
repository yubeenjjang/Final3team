# 12/8 대표 축제 연속 시연 준비 (2026-12-01)

- 대표: 서울한국춤페스티벌 (`fst_01M8CTH3WSE4YSK36D81HYHP22`), 12/7~12/8.
- 확인 범위: Festival Agent 검색에서 대표 ID를 확인 → 같은 ID 상세 조회 → Route Agent의 A04/A05 귀가 경로 조회. 세 단계가 한 번의 명령으로 실행된다.
- 통과 조건: 검색·상세의 ID 일치, 두 축제 응답 모두 실제 DB, 귀가 경로 `answered`, 공급원 `tmap`, 경로 응답 `is_mock:false`. 보고서에는 경로 본문·접근 토큰·목적지를 기록하지 않는다.
- 현재 결과: Windows, Python 3.14.8에서 `python -m unittest tests.agents.test_demo_journey tests.agents.test_route_live -q` → 5개 통과. 고정 응답을 사용한 시험이다. 실제 세 단계 연속 호출 결과는 아직 없다.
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
