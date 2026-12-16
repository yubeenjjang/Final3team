# A06 Supervisor 도구 주입 검증 기록

2026-12-14 · `ohyun-supervisor` · 기준 `7931099` · 구현 `e1de7dc`

## 실행 명령

```bash
uv run --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt \
  python -m pytest backend/tests -q

uv run --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt \
  python -m pytest backend/tests/api/test_assistant_supervisor_tools.py \
    backend/tests/api/test_assistant_internal_route.py backend/tests/agents/test_supervisor*.py -q
```

## 시험 결과

| 범위 | 통과 | 건너뜀 | 실패 |
| --- | ---: | ---: | ---: |
| 기준 커밋 `7931099` 백엔드 전체 | 1,363 | 159 | 0 |
| 구현 커밋 `e1de7dc` 백엔드 전체 | 1,372 | 159 | 0 |
| 내부 경로 인증·Supervisor 집중 | 61 | 0 | 0 |

신규 시험 9개와 기존 집중 시험 52개가 통과했다. 기준 실패 목록은 비어 있고 새 실패·오류는 0건이다. 전체 시험의 서브테스트 21개와 경고 27건은 두 실행에서 동일했다. 시험은 저장소 `conftest.py`의 환경 격리와 외부 연결 차단을 사용했다.

## 확인한 동작

- 실행마다 새 Festival·Route 도구를 만들고 A04·A05 전송 시 현재 실행과 대화의 인증 헤더 3개를 붙였다. 연속 실행에서 실행 ID·대화 ID·설정 토큰을 바꿔 각각의 요청에 해당 값만 들어가는지 확인했다.
- 공용 `ToolExecutor`의 A05는 전송 전에 경로 접근 토큰을 요구한다. 워커는 A05 요청을 같은 내부 인증 transport에 직접 보내 서버의 실행·대화 검사로 조회한다. 도구 결과에는 경로 상태와 ID 등 응답에 필요한 필드만 전달한다.
- 토큰 또는 대화 ID가 없으면 도구 생성 없이 기존 RAG·Festival 처리로 이어진다. 귀가 의도가 명확하면 귀가 화면에서 확인하도록 안내한다. 로그·실행기 및 작업 `repr`·결과·`used_tools`에 토큰·목적지·오류 원문이 담기지 않는지 확인했다.
- FastAPI `TestClient`, 모의 경로 공급자, 메모리 실행·경로 저장소, 가짜 Redis를 연결했다. A04 최초 접수와 같은 실행 재전송은 202와 같은 `route_request_id`를 반환했다. 경로 ID를 복구한 실행과 같은 대화의 다음 실행은 A05 200을 받았다. 다른 대화는 403, 최초 경로 접수 후 10분이 지난 조회는 401을 받았다. 경로 분기는 고정 규칙과 모의 의존성으로 실행했다.

## 활성화 및 인계

- **유빈** — 워커 진입점에서 `api.jobs.assistant_runner.get_supervisor_runner().run(job, step)`을 호출한다. `get_supervisor_runner`는 모듈에서 가져와 사용한다. API와 워커에 같은 `ASSISTANT_INTERNAL_API_TOKEN`을 넣고, 워커의 `ASSISTANT_INTERNAL_API_BASE`에는 워커에서 접근할 API의 `/api/v1` 기본 주소를 지정한다. 현재 기본 `get_runner()`는 기존 `AssistantRunner`를 반환한다.
- **다영** — 활성화 뒤 기존 Festival·RAG·긴급 안내 우선순위를 재확인한다. 목적지가 Redis에서 삭제된 뒤 PostgreSQL 워커가 같은 실행의 경로 ID로 A05를 호출하는지, 같은 대화의 후속 조회와 다른 대화 거부가 화면·이벤트까지 이어지는지 확인한다. 통합 환경의 로그·체크포인트·답변에 목적지와 인증값이 남는지도 확인한다.
- **이번 검증 범위** — 프로세스 내 API와 가짜 Redis까지 확인했다. Compose 워커 활성화·별도 프로세스 실기동, PostgreSQL·Redis 실물 연동은 후속 검증 범위다. 실제 LLM·TMAP·카카오 호출 없이 시험했다.
