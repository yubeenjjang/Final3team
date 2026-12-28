# W45 Agent 진단·복구 실패 시 보류 검증 (2026-12-09)

## 범위

`backend/agents/healing_flow.py`는 사건 지표 → Diagnosis → A18 정책을 이용한 Recovery 제안 → 별도로 전달받은 최신 A18로 A19 요청 본문을 재검사하는 순수 코드 경로다. A18 조회, A19 제출, 실제 조치 실행 및 재검증 API는 호출하지 않는다. 호출자는 제출 직전에 A18을 다시 받아야 하며, A19 서버의 정책 검증도 별도로 필요하다.

## 합격 기준과 결과

- 표본 부족 또는 진단 모델 실패·잘못된 판단: Recovery 모델 호출 없이 `defer`, A19 본문 없음.
- A18 사건 불일치, 복구 모델 실패, 금지된 조치: `defer`, A19 본문 없음.
- 제안 후 A18 정책 버전 변경 또는 남은 시도 소진: 재검사에서 `defer`, A19 본문 없음.
- 유효한 사건·정책·근거·허용 조치: 검증된 A19 `select` 요청 본문만 생성. 실행은 하지 않음.
- 모델이 해시 불가능한 원인 값을 내더라도 예외로 흐름이 끊기지 않고 보류.

로컬 Python 3.14에서 아래 관련 단위 시험 **29개 통과**. 모의 판단과 정책 스냅샷만 사용했다. 실제 장애, 실제 모델, 실제 API 연속 시험 결과로 해석하지 않는다.

```text
cd backend
uv run --python 3.14 python -m unittest tests.agents.test_healing_flow tests.agents.test_healing_handoff tests.agents.test_healing_model tests.agents.test_healing_contract tests.agents.test_a19_plan -q
Ran 29 tests in 0.001s
OK
```

## 남은 연결

A18의 최신 조회와 A19 제출, 실행 결과 및 관측 지표 재검증은 API 담당자와 계약을 맞춰 연결해야 한다. 현재 `candidate`는 **제출 가능한 본문 후보**라는 뜻이며 조치 승인이나 복구 성공을 뜻하지 않는다.
