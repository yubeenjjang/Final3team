# Festival 혼잡 재확인 운영 경로 검증 (2026-12-03)

대상: `yubeen` 브랜치의 챗봇 워커 진입점 `get_runner()` → Festival Agent → 공통 `ToolExecutor` → FastAPI `/festivals/{festival_id}/crowd` → 서울시 혼잡 서비스.

## 모의 통합 검증

`backend/tests/crowd/test_seoul_crowd.py::test_assistant_worker_rechecks_through_authenticated_api`에서 실제 LLM과 서울시 호출을 각각 고정 판단과 `httpx2.MockTransport`로 대체했다. 최초 관측값은 50분 전, 재조회 관측값은 5분 전 또는 최초와 같은 시각으로 주입했다.

| 사례 | 확인 결과 |
|---|---|
| 50분 전 → 5분 전 | 같은 구역의 원본 조회 2회. 두 번째 값만 Agent 답변 모델에 전달. |
| 50분 전 → 같은 시각 | 원본 조회 2회. 답변 모델을 다시 호출하지 않고 혼잡 확인 불가로 종료. |

API의 재조회 토큰 거부·허용 및 60초 캐시 우회 시험도 함께 실행했다. 관련 혼잡 API·Agent 시험: **61 passed** (`pytest backend/tests/crowd/test_seoul_crowd.py backend/tests/agents/test_festival_agent_entrypoint.py backend/tests/agents/test_festival_graph_crowd_recheck.py -q`).

## 실제 환경 확인 범위

이 작업 폴더에는 루트 `.env`가 없고 로컬 Docker 엔진이 실행 중이지 않아 실제 API·워커 컨테이너 및 서울시 원본을 호출하지 않았다. 실제 LLM과 서울시 호출은 팀에 사전 공유한 뒤 별도 실행해야 한다. 따라서 이번 결과는 **모의 공급원을 통과하는 운영 코드 경로의 검증**이며, 실제 원본의 갱신 성공을 뜻하지 않는다.
