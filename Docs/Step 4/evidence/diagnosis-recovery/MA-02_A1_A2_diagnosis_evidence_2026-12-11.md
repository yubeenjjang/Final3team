# MA-02 A-1/A-2 진단 근거 검사 (2026-12-11)

## 목적과 범위

모델이 동일 요청 중복 실행(`duplicate_work`)을 원인으로 반환해도, 신뢰된 사건 지표의 `duplicate_ratio`가 기존 W48 R1 전제인 0.5 이상인지 코드가 다시 확인한다. A-2처럼 고유 요청이 많은 입력에서 중복 원인을 근거로 조치를 제안하지 않게 한다. 비율이 누락되거나 0~1 범위 밖이면 보류한다.

이 검사는 **원인 주장에 대한 근거 확인**이다. R1 독립 토글·복구 효과를 검증하거나 장애 영향 규모의 정량 등급을 새로 정하지 않는다. 실제 A15/A16 지표 형식과 규모 판단 기준은 유빈님·오현님 계약 확정 후 연결한다.

## 재현

```powershell
$env:PYTHONPATH='backend'
uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents/test_diagnosis_a1_a2_evidence.py backend/tests/agents/test_healing_flow.py backend/tests/agents/test_healing_model.py backend/tests/agents/test_healing_contract.py backend/tests/agents/test_a19_plan.py -q --basetemp .pytest-a1a2-evidence
```

결과: 37 passed, 9 subtests passed, 1 warning (외부 FastAPI telemetry deprecation warning). 고정 사건·모의 모델 응답으로 실행했다. 실제 API, DB, 조치 실행·재검증은 호출하지 않았다.
