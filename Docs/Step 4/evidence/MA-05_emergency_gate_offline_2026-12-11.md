# MA-05 긴급 안내 선처리 오프라인 검증 (2026-12-11)

## 범위

- `backend/agents/user_handoff.py`의 오프라인 Supervisor 인계 직전에 명시적 즉시 위협 표현을 검사한다.
- 일치하면 안전한 곳 이동 → 112 전화 → 말하기 어려울 때 112 문자 신고 → 안전해진 뒤 앱 신고 순서의 고정 안내를 반환한다.
- 이 경로에서는 Supervisor 및 RAG 검색을 호출하지 않는다. 일반 질문은 기존 인계 흐름을 유지한다.
- 표현 판정은 현재 좁은 규칙으로 시작한다. 오탐·누락을 포함한 실제 A06 요청 입구와 화면의 `tel:`/`sms:` 동작은 API·화면 계약 확정 후 통합 시험이 필요하다.
- 공통 안전 문서 검색과 출처 구분은 아래 추가 오프라인 시험으로 확인했다. 실제 DB 데이터, 모델 판단, A06 연결, 화면 표시까지 확인한 것은 아니므로 MA-05 전체 통과로 기록하지 않는다.

## 재현

```powershell
$env:PYTHONPATH='backend'
uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents/test_safety_gate.py backend/tests/agents/test_user_handoff.py backend/tests/agents/test_supervisor_handoff.py -q --basetemp .pytest-ma05
```

결과: 30 passed, 1 warning (외부 FastAPI telemetry deprecation warning). 실제 API, DB, 모델, 화면은 호출하지 않았다.

## 공통 안전 문서 RAG 경계 추가 검증

- `festival_id IS NULL`, `category = safety`, 승인 상태·효력 기간·임베딩 버전 조건으로 검색한다. `llm_draft` 작성 문서는 제외한다.
- 검색 결과의 문서 ID·HTTPS 주소·작성 주체를 검사한다. 팀 작성 수칙은 공식 근거 주소 목록이 있어야 답변에 사용할 수 있다.
- 답변의 인용 ID가 검색 결과에 없는 경우 거부한다. 팀 수칙은 `놀다가 운영 수칙`, 기관 자료는 `공식 안내(기관명)`과 근거 주소를 구분해 반환한다.
- 아직 실제 모델 생성기와 Festival 도구 허용 목록, A06·화면을 연결하지 않았다. 이 시험은 가짜 검색·답변 결과를 사용한 Agent 단위 검증이다.

```powershell
$env:PYTHONPATH='backend'
uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents/test_rag_safety_question.py backend/tests/agents/test_rag_retrieve_question.py backend/tests/agents/test_rag_app_guide_answer.py backend/tests/agents/test_safety_gate.py -q --basetemp .pytest-ma05-rag
```

결과: 25 passed, 5 subtests passed, 1 warning (외부 FastAPI telemetry deprecation warning).

## 안전 답변 생성 경계 추가 검증

- 일반 안전 질문은 공통 안전 문서를 검색한 뒤 승인 근거의 문서 ID로만 답변을 인용한다. 모델 요청에는 검색된 문서의 내용·출처·공식 근거 주소만 넣고 저장 옵션을 끈다.
- 즉시 위협 표현은 임베딩·검색·모델 호출 전에 고정 안내를 반환한다. 검색 서비스가 없거나 실패해도 이 경로는 독립적이다.
- 실제 모델과 DB를 호출한 결과가 아니다. 모의 응답으로 모델 요청 형식과 인용 검사를 확인했다. A06 요청 입구·Festival 인계·화면 링크는 아직 연결 전이다.

```powershell
$env:PYTHONPATH='backend'
uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents/test_rag_safety_question.py backend/tests/agents/test_safety_gate.py backend/tests/agents/test_rag_app_guide_answer.py backend/tests/agents/test_rag_retrieve_question.py -q --basetemp .pytest-ma05-answer
```

결과: 28 passed, 5 subtests passed, 1 warning (외부 FastAPI telemetry deprecation warning).
