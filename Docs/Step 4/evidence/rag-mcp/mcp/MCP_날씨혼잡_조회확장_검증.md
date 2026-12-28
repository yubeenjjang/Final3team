# MCP 날씨·혼잡 조회 확장 검증

## 기준

- 코드: `dayoung 70e4e5a` (기존 MCP 최소 연결 4891aff 이후 확장).
- 환경: WSL Linux·Python 3.14·공식 MCP Python SDK 1.30.0. API/개발/Agent requirements를 함께 해석한 별도 uv 환경.
- 변경: `backend/agents/mcp_tools/`의 클라이언트·서버·허용 목록·사용 안내, `backend/tests/agents/test_mcp_festival.py`.
- API·기존 ToolExecutor·Agent 역할 코드·기존 워커 진입점·SYSTEM_PROMPT·safety_gate·Compose·DB 스키마는 변경하지 않았다.

## 연결 범위

| MCP 도구 | 기존 API | 확인 |
|---|---|---|
| get_festival | GET /festivals/{festival_id} | 기존 결과와 동등, ID·출처·갱신 시각·추적 ID 보존 |
| get_weather | GET /festivals/{festival_id}/weather | 기존 결과와 동등, 관측 시각·출처·상태 보존 |
| get_crowd | GET /festivals/{festival_id}/crowd | 기존 결과와 동등, 관측 시각·출처·상태 보존 및 FestivalAgent 혼잡 답변 검증 |

사용자·모델 인자는 festival_id와 선택 trace_id뿐이다. 클라이언트에서 recheck=true/false·좌표 등 추가 인자를 거부한다. MCP 서버는 기존 실행기에 festival_id만 전달하므로 강제 재조회·토큰·임의 URL 요청으로 변환하지 않는다. 서버 도구 목록은 읽기 전용 3개이며 A04/A05/A19·DB 쓰기 도구는 없다.

## 실행 결과

```sh
uv run --python 3.14 \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  --with-requirements backend/agents/requirements.txt \
  python -m pytest backend/tests/agents/test_mcp_festival.py -q --tb=short
# 27 passed, 1 warning in 19.50s

uv run --python 3.14 \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  --with-requirements backend/agents/requirements.txt \
  python -m pytest backend/tests/agents -q --tb=short
# 491 passed, 1 warning, 39 subtests passed in 23.20s
```

27건은 전체 491건에 포함되므로 합산하지 않는다. OpenTelemetry 폐기 예정 경고 1건과 별도 pytest-asyncio 기본 루프 범위 설정 경고가 있으며 실패는 0건이다.

추가 확인:

- 세 조회 도구의 MCP 결과와 직접 HTTP 도구 결과가 동일하며 X-Request-ID도 같은 값으로 전달된다.
- unsupported/unavailable/stale 상태와 관측 시각 null을 그대로 반환한다. HTTP 성공을 관측 가능 상태로 바꾸지 않는다.
- FestivalAgent는 유효한 혼잡 관측의 출처·관측 시각을 답변 근거에 유지하고, 주변 구역 혼잡이 전체 이동 경로 혼잡을 뜻하지 않는다고 안내한다.
- FestivalAgent는 stale 혼잡 답변을 보류한다. 기존 ID 불일치 검사·미허용 도구 차단·연결 오류·시간 초과 시험도 유지된다.

## 실제·모의 및 한계

실제 MCP initialize·tools/list·tools/call과 stdio 자식 프로세스, HTTP 통신을 실행했다. HTTP 데이터는 시험이 만든 로컬 고정 공급원이다. 실제 날씨·혼잡 API, 실제 LLM, DB·Redis·공용 서버 호출은 없다.

기존 챗봇·Supervisor의 기본 도구를 MCP로 교체하지 않았다. 날씨는 전송 경계의 동등성을 확인했으며 실제 모델의 도구 선택·복합 질문·화면 표시는 별도 통합 검증 범위다. 호출별 세션 생성의 성능·연결 풀, 원격 MCP 인증도 미검증이다. 전체 대기 예산은 구현되어 있으나 프로세스 정리까지 포함한 엄격한 벽시계 상한을 실증한 수치가 아니다.

기존 [최소 연결 증빙](MCP_축제상세_최소연결_검증.md)은 당시 도구 1개 기준 이력이다. 현재 사용 계약은 [MCP 모듈 안내](../../../../../backend/agents/mcp_tools/README.md)를 따른다. 이번 변경은 지시문·긴급 안내 코드를 수정하지 않아 최종 JBB 지시문 기준을 변경하지 않는다.
