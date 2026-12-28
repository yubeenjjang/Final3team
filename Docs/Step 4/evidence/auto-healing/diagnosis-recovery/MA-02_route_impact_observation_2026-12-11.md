# MA-02 귀가 장애 영향 관측값 정리 (2026-12-11)

Diagnosis가 같은 사건에서 전달받은 요청 수(`offered_requests`), 10초 내 유효 경로 완료 수(`valid_completed_count`), 거절 수(`rejections`), 시간 초과 수(`timeouts`)를 검사하고, 유효 완료율과 유효 완료에 이르지 못한 요청 수를 계산한다. 값이 빠지거나 전체 요청이 0건이면 `unconfirmed`로 남긴다. 음수·불가능한 건수는 판단 전에 보류한다.

영향 규모의 낮음/높음 경계는 팀 정책으로 아직 확정되지 않아 `severity: unclassified`로 둔다. 이 수치를 임의로 정해 R2/R6 순서를 자동 결정하지 않는다. A16 계약에서 `valid_completed_count`가 10초 내 유효 경로 완료를 의미하는지 실제 응답과 함께 확인해야 한다.

```powershell
$env:PYTHONPATH='backend'
uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents/test_diagnosis_impact_scope.py backend/tests/agents/test_diagnosis_a1_a2_evidence.py backend/tests/agents/test_healing_flow.py backend/tests/agents/test_healing_model.py backend/tests/agents/test_healing_contract.py backend/tests/agents/test_a19_plan.py -q --basetemp .pytest-impact
```

결과: 46 passed, 9 subtests passed, 1 warning (외부 FastAPI telemetry deprecation warning). 고정 사건과 모의 모델 판단으로 실행했으며 실제 A15/A16/A18/A19 호출이나 조치·재검증 시험은 포함하지 않는다.
