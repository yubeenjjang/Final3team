# MCP 기존 챗봇 워커 선택 연결 검증

## 실행 기준과 변경

- 제품 코드: `dayoung f5d2da3`.
- WSL Linux·Python 3.14·MCP Python SDK 1.30.0, API/개발/Agent requirements를 함께 설치한 uv 환경.
- `agents.festival_agent.run()`에 선택 인자 tool_executor_factory를 추가했다. 미지정 시 기존 ToolExecutor를 그대로 사용한다.
- 신규 `agents.mcp_tools.runner:run`이 상세·날씨·혼잡 조회를 MCP로 보내고 검색·공지·시설은 기존 HTTP 도구로 처리한다. 실패 후 우회가 아닌 정적 도구 목록에 따른 분기다.
- API·워커 파일·Compose·기본 설정·DB·지시문·긴급 안내는 변경하지 않았다.

## 선택 방법

이미 존재하는 설정을 사용한다.

```dotenv
ASSISTANT_FESTIVAL_RUNNER=agents.mcp_tools.runner:run
```

기본 `agents.festival_agent:run`으로 두면 기존 방식이다. Agent requirements가 설치된 환경에서 사용해야 한다. 현재 배포된 워커 설정을 이 값으로 변경하거나 재기동하지 않았다. 자세한 실행 계약은 [모듈 안내](../../../../../backend/agents/mcp_tools/README.md)에 있다.

## 검증 결과

```sh
uv run --python 3.14 \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  --with-requirements backend/agents/requirements.txt \
  python -m pytest backend/tests/agents \
  backend/tests/api/test_assistant_supervisor_tools.py \
  backend/tests/api/test_assistant_internal_route.py -q --tb=short
# 542 passed, 1 warning, 39 subtests passed in 28.49s
```

MCP 파일의 35건이 위 실행에 포함된다. 별도 시험 수로 합산하지 않는다. OpenTelemetry 경고 1건과 pytest-asyncio 기본 루프 범위 설정 경고가 있으며 최종 실패는 0건이다.

| 조건 | 확인 결과 |
|---|---|
| 기존 get_runner()가 선택 진입점을 불러 날씨 도구 호출 | 실제 MCP stdio 서버 → 시험 HTTP /festivals/fst_000001/weather → 도구 결과 → 모의 답변 |
| 내부 실행 신원이 있는 get_supervisor_runner()의 일반 날씨 질문 | 같은 MCP 도구 경로로 연결. 출처·축제 ID가 모델에게 전달되는 도구 메시지에 유지 |
| 위협 질문 | MCP 실행기·모델 생성 전에 112 고정 안내 |
| 동행 안전 RAG 질문 | 승인 RAG 분기 우선. MCP 생성·HTTP 호출 없음 |
| 선택 설정 미사용 | 기존 ToolExecutor 사용 |
| 축제 검색 | 기존 직접 도구 경로 유지 |
| MCP 날씨 실패 | 직접 HTTP로 우회하지 않고 실패 결과 유지 |
| 귀가 요청 | 기존 API가 만드는 A04 내부 인증 헤더 3개 유지. MCP 미사용 |
| 권한 있는 혼잡 재조회 시연과 동시 설정 | 명시적 설정 오류. MCP에 재조회 권한을 부여하지 않음 |

SYSTEM_PROMPT는 1736자이며 SHA-256 `4e871c8ff73d01d7afd46851064cf5a6eca94f93e9262102c1fa755f6f2f40d8`로 변경 전과 같다. safety_gate도 수정하지 않았다. 최종 JBB 지시문 확정에 영향을 주는 변경은 없다.

## 실제와 모의의 구분·남은 범위

워커가 실제로 사용하는 실행기 팩토리·선택 진입점 함수를 프로세스 안에서 호출했다. 조회는 실제 MCP SDK·stdio 자식 프로세스·로컬 HTTP를 사용한다. 모델의 도구 선택·최종 답변과 외부 정보는 고정 응답이며 유료 모델·실제 외부 API는 호출하지 않았다. 귀가 인증 시험은 모의/프로세스 내 API 경로 기준이다. RAG 우선순위 확인은 승인 검색 함수의 모의 결과로 시험했다.

이번 실행은 PostgreSQL 큐에서 별도 워커 프로세스가 작업을 선점하는 시험이나 Docker 워커 활성화 시험이 아니다. 기존 역할형 Supervisor의 Festival 도구와 Route 도구를 모두 MCP로 전환한 것도 아니다. 선택 진입점은 일반 Festival 실행 분기에 적용한다. 실제 큐·컨테이너의 선택 설정, 원격 MCP 인증·연결 풀·동시 사용자 성능은 후속 검증 대상이다. 환경 활성화는 담당자에게 기존 설정값과 기준 커밋을 전달해 진행한다.
