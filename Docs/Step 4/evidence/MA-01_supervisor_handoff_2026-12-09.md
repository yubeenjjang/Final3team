# MA-01 Supervisor 인계 오프라인 검증 (2026-12-09)

## 범위

`roles/supervisor.py`에 구조화된 요청을 Festival 또는 Route로 넘기는 경계를 구현했다. 자연어 의도 분석, A06/Redis 저장, 실제 챗봇 화면, A04/A05 실제 HTTP 호출은 아직 이 경로에 연결하지 않았다. 도구 응답은 시험용 고정값이다.

## 확인 결과

- 검색 결과가 여러 건이어도 첫 축제를 자동 선택하지 않는다. 명시적 ID가 없으면 축제 선택을 요청한다.
- 새 축제 ID는 Festival 상세 결과의 ID·출처·갱신 시각 검증을 통과한 뒤 대화 상태에 저장한다. 기존 축제와 다른 ID를 선택하면 기존 ID를 교체한다.
- 상세 결과 ID가 요청 ID와 다르거나 형식이 잘못되면 기존 대화 상태를 유지하며 Route 호출을 막는다.
- 귀가 요청은 검증된 축제 ID로 Route에 전달한다. A04의 `queued`는 `pending`으로, `ready`라도 유효 완료 표시가 없으면 `unavailable`로 처리한다.

로컬 Python 3.14에서 관련 단위 시험 **33개 통과**. MA-01의 Agent 간 인계만 확인한 결과이며 서비스 화면의 연속 동작 증빙은 아니다.

```text
cd backend
uv run --python 3.14 python -m unittest tests.agents.test_supervisor_handoff tests.agents.test_festival_flow tests.agents.test_route_agent tests.agents.test_conversation_memory -q
Ran 33 tests
OK
```

## 다음 연결

권한 확인을 거친 A06 대화 상태 저장·불러오기, 사용자 문장의 의도/축제 선택 추출, 챗봇 화면의 축제 선택 UI, 실제 A04/A05 응답을 같은 대화에서 잇는 통합 시험이 필요하다.
