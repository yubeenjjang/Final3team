# MCP 조회 연결 — 축제 상세·날씨·혼잡도

현재는 `get_festival`·`get_weather`·`get_crowd` 3개를 공개하는 선택 실행 방식이다. 기존 Agent·Supervisor·워커의 기본 경로를 변경하지 않는다.

## 검증 현황 (2026-12-23 문서 대조)

- 실제 모델·기상청 최소 비교는 이미 실행했다. 모델 5회·기상청 전송 2회, 예상 USD 0.0021864다. 단일 고정 순서에서 캐시 조건이 달라 HTTP 대비 성능 우월성을 주장하지 않는다.
- main c80e4b06의 A06 큐·별도 워커·Supervisor·실제 MCP 연결은 모의 completion·모의 날씨로 정상·긴급·503 및 중복 접수를 확인했다. 실제 모델 큐 실행과 구분한다.
- main 5df95bf0의 MCP runner/client/server 파일은 위 모의 큐 시험 기준과 같다. 주변 설정·최신 지시문·배포 이미지까지 재검증했다는 뜻은 아니다.
- [실행별 고정 증빙·최신 지시문·남은 확인](../../../Docs/Step%204/evidence/agent/agent-integration/Agent_제출전_통합점검_2026-12-23.md)에 근거를 모았다. 실제 모델 A06 큐와 운영 활성화는 별도 확인 대상이다.

## 기존 워커에서 선택 실행

기존 `ASSISTANT_FESTIVAL_RUNNER` 설정을 아래 값으로 선택하면 API 워커의 기존 실행기 팩토리가 새 진입점을 불러온다. 새 환경변수나 API 변경은 필요 없다.

```dotenv
ASSISTANT_FESTIVAL_RUNNER=agents.mcp_tools.runner:run
```

기본값 `agents.festival_agent:run`이면 기존 HTTP 방식이다. 선택 진입점은 축제 상세·날씨·혼잡을 MCP로, 검색·공지·시설은 기존 ToolExecutor로 분기한다. MCP 실패 시 HTTP로 자동 우회하지 않는다. A04/A05의 내부 인증 도구는 API 서버가 계속 구성하며 이 진입점은 경로 인증·목적지·토큰을 받지 않는다. RAG와 긴급 안내는 기존 워커의 바깥 분기에서 우선 처리한다.

실제 활성화는 Agent requirements가 포함된 이미지/환경을 준비한 뒤 담당자가 시험 환경에서 설정해야 한다. 이번 작업은 실행 중인 서비스나 저장소의 기본 설정값을 변경하지 않았다. Supervisor 안의 구조화된 Festival 도구나 Route 도구까지 전부 MCP로 바꾸는 설정은 아니다. 선택 진입점은 기존 Festival 실행 분기에만 적용된다. 기존의 권한 있는 혼잡 재조회 시연 설정과 동시에 사용하면 명시적으로 설정 오류를 반환한다.

```text
FestivalAgent → McpFestivalExecutor.execute
  → MCP ClientSession (stdio 자식 프로세스)
  → get_festival / get_weather / get_crowd MCP 도구
  → 기존 ToolExecutor → 기존 축제 상세·날씨·혼잡 HTTP API
  → 기존 ok/data/request_id/is_mock 형식 → FestivalAgent 검증
```

## 사용

저장소 루트에서 API·Agent 의존성을 함께 설치한다. SDK는 검증한 `mcp==1.30.0`으로 고정했다. [공식 v1 문서](https://github.com/modelcontextprotocol/python-sdk/tree/v1.x)는 유지보수 중인 1.x 계열을 설명한다. 현재 최신 주 계열인 v2로의 전환은 이번 최소 연결 범위에 포함하지 않았다.

```python
from agents.mcp_tools.client import McpFestivalExecutor
from agents.roles.festival import FestivalAgent, FestivalRequest

# API 주소는 운영자가 구성한다. 모델 도구 인자로 받지 않는다.
tools = McpFestivalExecutor("http://localhost:8000/api/v1")
result = FestivalAgent(tools.execute).run(
    FestivalRequest("detail", festival_id="fst_000001")
)
```

독립 MCP 클라이언트는 `python -m agents.mcp_tools.server --api-base-url <설정한-API-주소>`를 stdio 서버로 실행할 수 있다. `PYTHONPATH=backend`가 필요하다. SDK가 stdout으로 프로토콜을 주고받으며 자식 프로세스의 표준 오류는 Agent 답변이나 증빙에 저장하지 않는다.

## 경계

- 공개 도구는 축제 상세·날씨·지역 혼잡 조회 3개다. A04/A05·A19·DB 쓰기·임의 URL 호출 도구를 노출하지 않는다. 읽기 전용 주석과 별개로 서버에 실행 도구를 등록하지 않아 범위를 제한한다.
- 클라이언트와 서버가 축제 ID·추적 ID 형식을 검사한다. 추적 ID는 기존 `X-Request-ID`로 전달한다. 모델 질문·목적지·서비스 토큰은 MCP 인자로 전달하지 않는다.
- 출처·시각·축제 ID·상태를 변환 없이 반환한다. 기존 FestivalAgent의 상세·혼잡 결과 검증을 유지한다. 날씨의 실제 모델 최소 비교와 모의 A06 큐 연결은 위 실행별 증빙으로 구분한다. 실제 모델 큐·운영 배포 연결은 별도이며 MCP 자체가 사실 검증을 대신하지 않는다.
- SDK 초기화·호출의 전체 대기 예산 기본값은 10초, 기존 HTTP 도구의 대기 기본값은 5초다. 시간 초과·연결 오류는 고정 실패 형식으로 반환하며 직접 HTTP로 우회 호출하지 않는다. 프로세스 취소·정리 시간을 포함한 엄격한 벽시계 상한을 보장한 수치는 아니다.
- 동기 Agent 경계용이다. 실행 중인 비동기 루프에서 직접 호출하면 고정 오류를 반환한다. 비동기 서버에서는 기존 동기 워커/작업 스레드 경계에서 사용해야 한다.
- 호출마다 세션과 자식 프로세스를 생성한다. 연결 풀·지연·동시 사용자 성능, 원격 MCP HTTP 인증과 운영 활성화는 후속 검증 범위다.
- 서버 데이터 속 지시문을 별도 도구 실행으로 해석하지 않는다. 이번 인젝션 사례는 고정 데이터와 모델 없는 FestivalAgent 흐름의 시험이며 실제 LLM 방어 성능 시험이 아니다.

## 시험

```sh
uv run --python 3.14 \
  --with-requirements backend/api/requirements.txt \
  --with-requirements backend/requirements-dev.txt \
  --with-requirements backend/agents/requirements.txt \
  python -m pytest backend/tests/agents/test_mcp_festival.py -q
```

시험은 실제 MCP SDK와 stdio 프로세스를 사용한다. HTTP 공급원만 실행 중 만든 로컬 고정 응답이며 외부 축제 API·LLM·DB는 호출하지 않는다. API·화면·Compose·기존 SYSTEM_PROMPT는 수정하지 않았다. 평가 기준에 따른 확대 범위와 운영 워커 활성화는 별도 확정한다.

## 조회 계약

| MCP 도구 | 기존 API 경로 | 허용 인자 |
|---|---|---|
| get_festival | GET /festivals/{festival_id} | festival_id, 선택 trace_id |
| get_weather | GET /festivals/{festival_id}/weather | festival_id, 선택 trace_id |
| get_crowd | GET /festivals/{festival_id}/crowd | festival_id, 선택 trace_id |

혼잡 강제 재조회(recheck=true), 위치 좌표, 재조회 토큰 등은 클라이언트 인자로 받지 않는다. 서버는 기존 실행기에 festival_id만 전달하므로 재조회 파라미터나 인증 헤더를 추가하지 않는다. 일반 GET이 기존 API의 캐시 갱신·조회 구현을 수행할 수는 있으며, MCP가 새 강제 재조회 권한을 부여한다는 뜻은 아니다.

HTTP가 성공해도 관측 상태가 unsupported/unavailable/stale이면 그대로 반환한다. 관측 불가 상태를 최신 정보로 바꾸지 않는다. 혼잡은 축제 주변 구역 정보이며 전체 귀가 경로 혼잡도와 같다고 설명하지 않는다. 상세·날씨·혼잡 정보를 호출할 때 동일 festival_id를 유지하는 책임은 기존 Agent·대화 검증 경계에 있고 MCP가 사용자의 선택 축제를 새로 결정하지 않는다.

## 수동 실제 비교 실행기의 완료 기준

`live_trial.py`는 날씨 본문의 축제 ID, status=ok, source=kma, 모의 여부, 관측값과 시각까지 확인한다. 본문·측정값의 관측 시각이 같고 시간대가 있으며 현재부터 2시간 이내여야 한다. 오래된 자료·미래 시각·출처 누락·자료 없음·비정상 수치는 중단하고 성공 집계에서 제외한다. 현재 관측이 정상이면 선택 정보인 예보의 unavailable 상태만으로 중단하지 않는다. 이 검사는 공급원 응답 형식·시각의 일관성 확인이며 원자료 진위나 모델 답변 전체 사실성을 증명하지 않는다. MCP 도구 자체의 관측 불가 응답 전달 계약을 바꾼 것은 아니다.

[2026-12-21 모의 경계·실제 로컬 전송 시험 42건](../../../Docs/Step%204/evidence/rag-mcp/mcp/MCP_%EB%82%A0%EC%94%A8%EA%B4%80%EC%B8%A1_%EC%84%B1%EA%B3%B5%ED%8C%90%EC%A0%95_%EB%B3%B4%EC%99%84_2026-12-21.md). 실제 모델·날씨 공급원 호출은 없었다.

후속으로 승인된 [실제 모델·기상청 최소 비교](../../../Docs/Step%204/evidence/rag-mcp/mcp/MCP_HTTP_%EC%8B%A4%EC%A0%9C%EB%AA%A8%EB%8D%B8_%EB%82%A0%EC%94%A8_%EB%B9%84%EA%B5%90_2026-12-21.md)를 별도 실행했다. 모델 5회·내부 날씨 API 2회·외부 기상청 전송 2회로 두 방식이 완료됐고 날씨 데이터 해시가 일치했다. 예상 비용은 할인 미반영 USD 0.0021864다. 단일 순서 비교이며 첫 HTTP 호출 뒤 MCP가 공유 캐시를 읽었으므로 성능 우월성이나 비용 절감 근거로 사용하지 않는다. 운영 활성화·main 병합은 별도다.

[읽기 전용·non-root 환경의 모의 회귀 77건](../../../Docs/Step%204/evidence/rag-mcp/mcp/MCP_%EC%9D%BD%EA%B8%B0%EC%A0%84%EC%9A%A9_%EC%9B%8C%EC%BB%A4%ED%98%B8%ED%99%98_2026-12-21.md)도 외부 네트워크 차단 상태에서 통과했다. 코드·홈 쓰기 차단과 /tmp 쓰기 허용을 확인했으며 실제 MCP 자식 프로세스가 동작했다. 공식 Dockerfile로 새 검증 이미지를 빌드하고 이미지 안의 코드로 재확인했다. 운영 배포·실제 모델·A06 큐 전체 실행과 구분한다.
