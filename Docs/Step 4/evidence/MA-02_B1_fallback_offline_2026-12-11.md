# MA-02 모델 실패 뒤 B1 인계 경계 (2026-12-11)

## 확인한 범위

- Diagnosis 또는 Recovery 모델의 시간 초과·형식 오류·금지 조치 제안 등에서만, W48이 B1 전환을 허용하고 사건 기한이 남았을 때 규칙 판단을 **한 번** 호출한다.
- 첫 A18과 최신 A18의 정규화된 정책·예산이 일치하고, 허용 조치와 남은 시도가 있어야 한다. 표본 부족·정책 변경·예산 소진에서는 B1을 호출하지 않는다.
- B1 결과도 같은 Diagnosis·Recovery·A19 본문 검증 경계를 다시 지난다. 금지 조치는 본문이 없고, 유효한 본문 후보의 `decision_source`는 `rule`로 표시한다. 모델 성공은 `agent`로 표시한다.
- 규칙 자체는 정책 담당 코드가 제공할 함수로 받는다. 이 변경은 **B1 조치 선정 규칙을 새로 정하거나 실제 API·조치를 실행하지 않는다.** `seconds_remaining`과 W48 허용 여부도 신뢰된 호출자가 계산해 전달해야 한다.

## 재현

```powershell
$env:PYTHONPATH='backend'
uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents/test_healing_b1_fallback.py backend/tests/agents/test_healing_flow.py backend/tests/agents/test_healing_contract.py backend/tests/agents/test_a19_plan.py backend/tests/agents/test_a1_a2_recovery_flow.py -q --basetemp .pytest-b1-handoff
```

결과: 41 passed, 9 subtests passed, 1 warning (외부 FastAPI telemetry deprecation warning). 고정 사건·정책과 모의 모델·규칙 판단을 사용했다. 실제 A15/A16/A18/A19 요청, 조치 적용·재검증 및 서버의 결정 주체 기록은 포함하지 않는다.
