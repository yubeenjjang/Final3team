# MA-02 A-1/A-2 Agent 인계 흐름 시험 (2026-12-11)

## 시험 범위

고정 사건과 모의 Diagnosis·Recovery 판단을 사용해 사건 지표 → 원인 판단 → A18 허용·금지 조치 확인 → Recovery 제안 → 최신 A18 재검사 → A19 `select` **요청 본문 후보**까지 확인했다. 실제 A15/A16/A18/A19 HTTP, 조치 적용, 동일 부하 재측정, 5분 정상 복귀는 시험하지 않았다.

| 사례 | 확인한 Agent 경계 |
| --- | --- |
| A-1 동일 키 반복 | 관측 중복률 0.8과 독립 R1 토글이 모두 있을 때만 `singleflight_enable` 본문 후보를 만든다. 토글이 없으면 보류한다. |
| A-2 고유 키 위주 | 관측 중복률 0.1에서 R1 제안을 거부한다. 정책이 허용한 R2(`bounded_queue_adjust`)는 선택·기각 이유와 같은 근거 ID로 본문 후보를 만든다. |
| A-2 유효 완료 저하 | 유효 완료 수 4/60·거절·시간 초과를 구분해 기록하고, 정책이 허용한 R6(`safe_degrade`) 본문 후보를 만든다. 규모의 높음/낮음 경계는 정하지 않았다. |
| 정책 변경 | Recovery 판단 뒤 최신 A18에서 조치가 금지되면 본문을 만들지 않는다. |
| A-2 잘못된 중복 원인 | 모델이 `duplicate_work`라고 해도 비율 0.1이면 Diagnosis가 보류하고 Recovery를 호출하지 않는다. |

이 시험의 R1 토글은 **고정 입력으로 가정한 능력**이다. 실제 장애 뒤 켜고 끄는 토글이 구현됐다는 증거가 아니다. R2와 R6의 선택은 모의 판단으로 지정했으며 자동 순서 전환이나 실제 복구 효과를 보여 주지 않는다.

## 재현

```powershell
$env:PYTHONPATH='backend'
uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents/test_a1_a2_recovery_flow.py backend/tests/agents/test_healing_flow.py backend/tests/agents/test_healing_contract.py backend/tests/agents/test_a19_plan.py backend/tests/agents/test_diagnosis_a1_a2_evidence.py backend/tests/agents/test_diagnosis_impact_scope.py -q --basetemp .pytest-a1a2-flow
```

결과: 48 passed, 9 subtests passed, 1 warning (외부 FastAPI telemetry deprecation warning).
