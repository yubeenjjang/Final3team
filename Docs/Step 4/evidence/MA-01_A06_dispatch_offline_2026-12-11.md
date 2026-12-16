# MA-01 A06 질문 분기 오프라인 검증 (2026-12-11)

오현님이 공유한 A06 연결 기준 중 Agent 담당 경계를 고정 응답으로 시험했다.

- 즉시 위협은 Supervisor와 기존 축제 챗봇보다 먼저 고정 안내로 처리한다.
- 명확한 귀가 질문은 검증된 축제 ID와 A04 형식의 목적지(`query` 또는 `lat`·`lng`)가 있을 때만 Route에 인계한다. 첫 연결은 `transit`이다.
- 권한 확인을 마친 호출자가 경로 ID를 전달한 `상태 확인` 질문은 같은 ID의 A05로 인계한다. Agent는 대화·계정·익명 세션 권한을 직접 판단하지 않는다.
- 날씨·시설 질문은 호출자가 제공한 기존 축제 챗봇 함수로 넘긴다. 귀가와 날씨·시설이 섞인 질문은 도구를 호출하지 않고 한 번 되묻는다.

실행: `PYTHONPATH=backend uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents/test_user_handoff.py backend/tests/agents/test_safety_gate.py -q`

결과: 관련 시험 **31개 통과**. 로컬 DB 연결이 필요한 1개를 제외한 Agent 전체 시험은 **285개 통과**.

이 결과는 **Agent 분기 오프라인 시험**이다. 현재 A06 워커의 실제 진입점은 여전히 기존 축제 챗봇이고, API 요청 형식에는 아직 `context.destination`이 없다. A04의 `run_id` 저장·재사용, A05의 사용자/세션 권한 및 10분 만료, 내부 인증·Redis 임시 키 정책은 API/인프라 연결 후 통합 시험 대상이다.
