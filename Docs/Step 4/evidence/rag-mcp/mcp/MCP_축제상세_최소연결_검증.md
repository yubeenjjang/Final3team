# MCP 축제 상세 최소 연결 검증

- 제품 코드: `dayoung 4891aff` (최신 main `5619b8a`를 반영한 개인 브랜치).
- 실행 환경: WSL Linux, Python 3.14, MCP Python SDK 1.30.0. API·개발·Agent requirements를 함께 해석한 별도 uv 환경.
- 구현: `backend/agents/mcp_tools/server.py`, `client.py`. 도구 1개 `get_festival`을 stdio로 제공한다. 기존 ToolExecutor·FestivalAgent를 사용하며 API·화면·Compose·기존 워커 진입점·SYSTEM_PROMPT는 변경하지 않았다.
- 시험: `backend/tests/agents/test_mcp_festival.py`.

## 실행·결과

```sh
uv run --python 3.14 \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  --with-requirements backend/agents/requirements.txt \
  python -m pytest backend/tests/agents/test_mcp_festival.py -q --tb=short
# 14 passed, 1 warning in 10.06s

# 위와 같은 의존성으로 전체 Agent 시험 실행
uv run --python 3.14 \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  --with-requirements backend/agents/requirements.txt \
  python -m pytest backend/tests/agents -q --tb=short
# 478 passed, 1 warning, 39 subtests passed in 15.41s
```

두 실행은 포함 관계다. 14건을 478건에 더하지 않는다. OpenTelemetry 폐기 예정 경고 1건과 별도 pytest-asyncio 기본 루프 범위 설정 경고가 있었으며 실패는 0건이다. 앞선 yubeen 5ace75d의 472건은 다른 코드 조합에서 실행한 이력이므로 이번 전체 수치에 합산하거나 동일 모집단으로 해석하지 않는다.

## 확인한 동작

| 조건 | 결과 |
|---|---|
| 기존 직접 HTTP 호출과 MCP 호출에 같은 축제 ID·추적 ID 전달 | `ok/data/request_id/is_mock` 전체 결과가 같음. 출처·갱신 시각도 보존 |
| 실제 MCP initialize → tools/list → tools/call | 별도 stdio 서버가 축제 상세 도구 1개만 노출. 읽기 전용 주석 확인 |
| 복구 제출·경로 생성·잘못된 ID·추가 URL 인자·잘못된 추적 ID | 클라이언트에서 거부, HTTP 호출 0건 |
| 클라이언트를 거치지 않고 MCP 세션에서 미등록 도구·숫자 ID·경로 문자열 ID 호출 | MCP 서버에서 오류 반환, HTTP 호출 0건 |
| 시험 API 지연·비객체 응답 | 고정 시간 초과·응답 형식 오류. URL·예외 원문 미노출 |
| Agent가 선택한 축제와 응답 ID 불일치 | 기존 FestivalAgent가 답변 보류 |
| 응답 데이터에 실행 도구 지시문 삽입 | 모델 없는 FestivalAgent에서 상세 조회 1건만 실행. 실행 도구로 전환되지 않음 |
| 프로토콜 예외·전체 시간 초과 주입 | 고정 실패 반환, 직접 HTTP 우회 호출 없음 |

## 실제와 모의의 구분

실제 실행한 것은 MCP SDK·프로토콜 초기화·도구 목록 조회·도구 호출·자식 프로세스·로컬 HTTP 통신이다. HTTP 응답은 시험이 띄운 로컬 고정 공급원이며 실제 축제 데이터나 외부 API가 아니다. 모델·DB·운영 배포 호출은 0건이다. 실제 LLM이 도구를 선택하거나 원격 MCP를 사용하는 운영 통합 검증은 아니다.

## 현재 한계·다음 단계

현재 기본 챗봇·Supervisor 워커의 실행 도구는 자동 교체하지 않았다. 호출자가 `McpFestivalExecutor.execute`를 주입하면 상세 조회만 MCP로 실행할 수 있다. 호출마다 세션을 만들므로 지연·연결 풀·동시 사용자 성능은 미측정이다. 엄격한 전체 벽시계 상한이나 원격 HTTP MCP 인증을 보장하지 않는다.

조회 도구 확대와 평가 기준을 확정한 뒤 날씨·혼잡 등 재사용성이 높은 도구를 추가하고, 기존 워커의 실행별 주입 계약에 맞춰 선택 활성화한다. A04/A05의 실행별 인증 및 A19 복구 제출을 이번 서버에 노출하지 않는다. 현재 범위·사용법은 [MCP 모듈 안내](../../../../../backend/agents/mcp_tools/README.md)를 따른다.
