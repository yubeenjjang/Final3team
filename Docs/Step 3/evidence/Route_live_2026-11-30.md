# Route Agent 실제 A04 실행 — 2026-11-30

사용자가 맥북에서 `dayoung 48d34cd`·Python 3.14.7로 `check_route_live.py`를 실행해 공유한 출력이다. 경로 실행 후 같은 터미널에서 `git rev-parse --short HEAD`가 `48d34cd`, `python3 --version`이 `Python 3.14.7`임을 확인했다.

```bash
cd backend
python3 -m agents.check_route_live \
  --base-url '<API 주소>/api/v1' \
  --festival-id 'fst_01M8CTH3WSE4YSK36D81HYHP22' \
  --destination-query '서울역' \
  --require-real
```

| 항목 | 관측값 |
|---|---|
| 축제 | 서울한국춤페스티벌 `fst_01M8CTH3WSE4YSK36D81HYHP22` |
| 경로 요청 ID | `rr_01M8NQNTETKSNBDJP8WMH8PK4J` |
| API·Agent 상태 | `ready` → `answered` |
| 공급원 | `tmap` |
| 조회 시각 | `2026-11-30T17:03:25.478682+09:00` |
| 실제 응답 확인 | `is_mock:false`, `real_verified:true` |
| 호출 | A04 `request_return_route` 1회, 성공. A05 호출 없음 |
| 경과 시간 | 실행기 관측 `834.49ms` |
| 오류 | `null` |
| 실행 코드·Python | `dayoung 48d34cd`·Python 3.14.7 |

에이전트 안내는 경로 조회 완료·공급원·조회 시각을 표시했다. 출력에는 경로 후보 본문과 접근 토큰이 없었다. 이 실행은 **A04가 바로 완료된 실제 TMAP 귀가 경로**의 메타데이터 확인이다. A05 대기→완료 전이, 지도 화면 표시, 경로 없음·시간 초과의 실제 서버 실패는 이 실행에서 확인하지 않았다. `--destination-query`는 실행 명령에만 있으며 저장된 실행 결과 JSON에는 목적지를 넣지 않는다.
