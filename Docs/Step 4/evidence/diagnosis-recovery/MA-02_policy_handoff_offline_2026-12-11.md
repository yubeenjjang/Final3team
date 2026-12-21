# MA-02 정책 인계 실패 처리 오프라인 검증 (2026-12-11)

## 범위

Diagnosis → 첫 A18 정책 검사 → Recovery 제안 → 갱신된 A18 정책 재검사 → A19 `select` 요청 본문 준비의 순수 코드 흐름을 고정 입력으로 시험했다. 실제 A15/A16/A18/A19 HTTP, A19 제출, 조치 실행은 포함하지 않는다.

## 결과

| 사례 | 기대 결과 | 확인 결과 |
| --- | --- | --- |
| Recovery 제안 뒤 같은 정책 버전에서 해당 조치가 금지됨 | A19 본문 없음 | `defer`, `a18_recheck_rejected`, 본문 `None` |
| Recovery 제안 뒤 다른 조치가 활성화되어 동시 실행 한도에 도달 | A19 본문 없음 | `defer`, `a18_recheck_rejected`, 본문 `None` |
| Recovery가 진단과 다른 근거 ID를 제안 | A19 본문 없음 | `defer`, `invalid_or_forbidden_action`, 본문 `None` |
| 첫 A18 조회에서 시도 한도 소진 | Recovery 모델 판단 없이 A19 본문 없음 | `defer`, `budget_exhausted`, 본문 `None` |

기존 사건 ID 불일치, 표본 부족, 금지 조치, 정책 버전 변경, 판단 실패 사례와 함께 실행했다.

```text
PYTHONPATH=backend uv run --python 3.14 --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/agents/test_healing_flow.py backend/tests/agents/test_healing_handoff.py backend/tests/agents/test_healing_contract.py backend/tests/agents/test_a19_plan.py -q
30 passed, 9 subtests passed
```

이 결과의 `A19 본문 없음`은 **Agent가 조치 제출을 준비하지 않았다는 뜻**이다. 실제 서버에서 A19 실행 기록이 0건인지 확인하는 MA-02 통합 시험은 A15/A16/A18/A19 연결 후 별도로 수행해야 한다.

## A18 허용 조치 전제조건 추가 점검

오현님 A18 초안의 `allowed[].preconditions`를 Agent에서 확인했다. `upstream_p95_normal=true`인 조치는 기존 허용 목록에 남고, `false`·문자열 `"true"`·`null`은 정책 입력 오류로 거부됐다. 잘못된 전제조건을 Recovery가 허용된 조치로 해석하지 않는다. 이 검사는 고정 입력의 순수 코드 시험이며 실제 A18 응답을 호출한 결과는 아니다.

관련 회귀 시험(`test_healing_contract.py`, `test_a19_plan.py`, `test_healing_flow.py`, `test_a1_a2_recovery_flow.py`)은 Python 3.14에서 29개, 하위 시험 9개 통과했다. A19 서버 정책 게이트의 재검사는 별도 필수 단계다.

## 오현님 API 초안 스키마와의 형식 대조

`ohyun 5cb3f0c`의 `backend/api/schemas/healing.py`를 UTF-8로 읽어 Python 3.14에서 로드했다. 그 스키마의 `AllowedActions`로 A-2 모의 정책 응답을 만들고, Agent가 용량 원인을 판단해 R2(`bounded_queue_adjust`)를 제안한 뒤 만든 본문을 같은 스키마의 `RecoveryPlanInput`으로 검증했다. 두 형식 모두 통과했고 선택 조치와 `rqm_3` 근거 ID가 유지됐다. `stop_condition` 생략도 현재 스키마에서 허용됐다.

이는 **브랜치의 스키마와 순수 Agent 코드 간 형식 대조 1건**이다. 서버의 실제 A18 응답, A19 HTTP·DB 정책 검사·예약·적용을 실행한 결과가 아니며, API가 `main`에 병합되면 해당 기준 커밋으로 다시 검증해야 한다.
