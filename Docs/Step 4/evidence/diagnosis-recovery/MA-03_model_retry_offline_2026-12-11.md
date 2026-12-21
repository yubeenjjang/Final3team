# MA-03 모델 판단 재시도 경계 오프라인 검증 (2026-12-11)

- Diagnosis·Recovery 모델 요청은 호출당 최대 8초, 일시적 연결 실패 시 1초 대기 후 한 번만 재호출하며 단계 마감은 17초다.
- HTTP 400처럼 재호출해도 해결되지 않는 오류, 응답 형식·근거 검증 실패에는 재호출하지 않는다. 두 번째 호출도 실패하면 상위 판단 경계에서 보류한다.
- `backend/tests/agents/test_healing_model.py`에서 일시적 실패 뒤 성공, 두 번 연속 실패, HTTP 400 즉시 실패, 17초를 넘긴 응답의 거부를 고정 응답과 모의 시계로 검증했다. 실제 모델이나 A15/A19 서버를 호출한 시험은 아니다.
- 실행: `PYTHONPATH=backend uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents -q -k 'not composite_flow_uses_current_api_routes'`
- 결과: **277 passed, 1 deselected, 34 subtests passed**. 제외한 1개는 로컬 PostgreSQL 연결이 필요한 기존 `test_festival_shared_executor.py::test_composite_flow_uses_current_api_routes`이며, 현재 환경의 DB에 연결되지 않아 별도 검증이 필요하다.

이 결과는 MA-03의 모델 호출 재시도 경계만 확인한다. Agent 간 인계 유실·A19 멱등 실행 1건은 API/DB 계약 확정 뒤 통합 시험으로 확인해야 한다.
