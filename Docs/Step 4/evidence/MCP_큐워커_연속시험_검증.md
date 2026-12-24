# MCP 실제 큐·별도 워커 연속 시험

## 기준·환경

- 제품 소스: `dayoung fc0b65c`, MCP 선택 진입점은 `f5d2da3` 포함.
- 별도 Docker API·Worker·PostgreSQL 17(pgvector)·Redis 7. Python 3.14.10, MCP SDK 1.30.0, 마이그레이션 실행기로 001~039 적용.
- 네트워크는 internal=true이고 외부 공개 포트가 없다. 기존 nol-* 및 이전 review 컨테이너는 수정하지 않았다. 임시 DB 이름은 noldaga_mcp_review다.
- 선택 설정: ASSISTANT_PROVIDER=db, ASSISTANT_SUPERVISOR_ENABLED=true, ASSISTANT_FESTIVAL_RUNNER=agents.mcp_tools.runner:run. RAG는 이번 큐 시험에서 비활성화했고 이전 함수 시험의 우선순위 검증과 구분한다.
- API·기존 큐·spawn 방식 Worker는 제품 코드를 사용한다. 모델 completion만 고정 함수로 바꾸고, 공급원은 mock API 및 실패 주입용 로컬 middleware다. 추가 bootstrap은 시험용 별도 소스 폴더에만 두었다.

## 실제 흐름

HTTP A06 접수 → PostgreSQL 큐 저장 → 별도 Worker 프로세스가 선점 → spawn 자식 실행 → 기존 Supervisor 실행기 → MCP 선택 Festival 진입점 → 실제 stdio MCP 서버 → 시험 API → Worker 결과 저장 → HTTP A06 결과 조회.

[실행 결과 JSON](MCP_큐워커_연속시험_결과.json)에 3개 run_id와 접수·시작·종료 시각, 도구 결과, 관측 상태 및 DB 대조를 보존했다. [MCP 경계 이벤트](mcp_queue_review/mcp_events_final.json)는 기존 `_call`의 앞뒤만 기록한 계측이며 내부에서 원래 MCP 메서드를 그대로 호출했다. SDK를 모의 객체로 대체하지 않았다.

| 사례 | run_id | 결과 |
|---|---|---|
| 정상 날씨 | run_01MA3CK09K437J7S5TSSD0K7CX | queued→running→succeeded, get_weather 성공 1회 |
| 긴급 안내 | run_01MA3CK3B4M91YW5TGQCWN2EVQ | queued→running→succeeded, 112 안내, 도구 0회 |
| 공급원 HTTP 503 | run_01MA3CK5ANW6YYSYV74BBPQRNH | queued→running→succeeded, get_weather 실패 1회·UPSTREAM_UNAVAILABLE 보존, 확인 불가 안내 |

오류 사례의 succeeded는 실패한 도구를 성공으로 바꾼 뜻이 아니다. 작업이 확인 불가 안내를 정상 저장했고 used_tools.ok=false·오류 코드가 유지됐다는 뜻이다. 이 사례의 is_mock=false만 보고 실제 외부 API를 호출했다고 해석하지 않는다. 오류 주입 경로도 시험 API다.

세 run_id는 DB에 각 1행, attempt=1이고 시작·종료 시각이 저장됐다. 정상 요청 본문과 요청 ID를 같은 세션에서 다시 보내도 같은 run_id를 돌려줬고 추가 HTTP 도구 호출은 0건이었다. 최종 실행의 HTTP 도구 호출은 총 2회이며 MCP 완료 이벤트도 정상 1회·도구 실패 1회다.

## 재현 자료

- [API fixture](mcp_queue_review/api_fixture.py): 기존 FastAPI에 호출 계측과 fst_000002 날씨 오류만 추가한다. 시험 전용 endpoint이며 제품에 등록하지 않는다.
- [Worker fixture](mcp_queue_review/worker_fixture.py): completion을 고정 함수로 교체하고 실제 MCP 호출 전후를 기록한다. 기존 assistant_worker.main과 spawn 실행을 사용한다.
- [HTTP 접수·결과·DB 대조 probe](mcp_queue_review/probe.py): 세션/토큰은 메모리 안에서만 사용하고 결과 파일에는 내보내지 않는다.

제품 fc0b65c를 별도 폴더에 풀고 위 fixture를 각각 backend/mcp_review_api.py, backend/mcp_review_worker.py, backend/mcp_queue_probe.py로 복사한다. API·Agent 의존성이 설치된 이미지에서 실행하며 PostgreSQL/Redis 서비스 별칭은 mcp-db/mcp-redis, API는 mcp-api다. 자격증명은 임시 파일에 무작위로 생성하고 공개하지 않았다. 이미지에 비밀값을 넣지 않는다. 마이그레이션은 관리자 전용 프로세스로 적용하고 API/Worker는 서비스·앱 계정을 쓴다.

API 실행: `python -m uvicorn mcp_review_api:app --host 0.0.0.0 --port 8000` (internal 네트워크 안에서만). Worker 실행: `python mcp_review_worker.py`. Worker의 /review-output에 임시 쓰기 폴더를 연결한다. API 컨테이너에서 `python mcp_queue_probe.py`를 실행하면 /tmp/queue-proof.json을 만든다. 공개 증빙은 이 최종 실행의 파일이다. 준비 중 결과 내보내기 경로 문제로 끝난 예비 실행은 최종 3개 작업에 합산하지 않았다.

## 검증 범위와 한계

실제 DB·HTTP·별도 Worker/spawn 프로세스·MCP 프로토콜·저장·조회·중복 요청을 확인했다. Redis는 별도로 기동했지만 이번 시나리오로 Redis 장애 복원까지 검증한 것은 아니다. 모델은 고정 도구 선택/답변 함수이며 실제 LLM·외부 날씨 API 호출은 0회다. 요청은 시험용 축제 ID와 고정 질문이며 사용자 실데이터를 사용하지 않았다.

관측된 클라이언트 경과는 정상 3.078초·긴급 2.031초·오류 3.038초로 각 한 번의 값이다. 이 수치를 p95·서비스 목표 충족·실제 모델 응답 성능으로 쓰지 않는다. 기존 A04/A05 내부 인증은 앞선 [선택 연결 시험](MCP_워커_선택연결_검증.md)의 함수/프로세스 내 API 범위이며 이번 큐 시나리오에서 다시 실행하지 않았다.

기존 서비스 설정·운영 배포·main 병합은 이 시험으로 완료되지 않았다. 실제 워커 활성화는 팀 담당자가 병합 후 결정한다. SYSTEM_PROMPT·safety_gate는 변경하지 않았다.
