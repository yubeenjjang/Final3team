# MA-05 긴급 안내 선처리 오프라인 검증 (2026-12-11)

## 범위

- `backend/agents/user_handoff.py`의 오프라인 Supervisor 인계 직전에 명시적 즉시 위협 표현을 검사한다.
- 일치하면 안전한 곳 이동 → 112 전화 → 말하기 어려울 때 112 문자 신고 → 안전해진 뒤 앱 신고 순서의 고정 안내를 반환한다.
- 이 경로에서는 Supervisor 및 RAG 검색을 호출하지 않는다. 일반 질문은 기존 인계 흐름을 유지한다.
- 표현 판정은 현재 좁은 규칙으로 시작한다. 오탐·누락을 포함한 실제 A06 요청 입구와 화면의 `tel:`/`sms:` 동작은 API·화면 계약 확정 후 통합 시험이 필요하다.
- 공통 안전 문서 검색, 승인 여부 필터, 팀 문서와 공식 문서의 출처 구분도 이번 시험 범위 밖이다. MA-05 전체 통과로 기록하지 않는다.

## 재현

```powershell
$env:PYTHONPATH='backend'
uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents/test_safety_gate.py backend/tests/agents/test_user_handoff.py backend/tests/agents/test_supervisor_handoff.py -q --basetemp .pytest-ma05
```

결과: 30 passed, 1 warning (외부 FastAPI telemetry deprecation warning). 실제 API, DB, 모델, 화면은 호출하지 않았다.
