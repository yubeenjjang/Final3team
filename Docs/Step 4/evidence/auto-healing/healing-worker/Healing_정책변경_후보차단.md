# 모델 판단 중 정책 변경 시 제출 후보 차단

## 범위

기준: dayoung 4b23527 이후 작업본, main 22b0d36 반영. WSL Python 3.14에서 고정 Diagnosis·Recovery와 모의 내부 서비스를 사용했다. 실제 모델·외부 API·공용 DB·HTTP 호출은 없다. 제품 코드 변경 없이 기존 어댑터의 차단 경계를 시험했다.

추가 시험: backend/tests/agents/test_healing_worker_adapter.py의 test_policy_changes_during_judgment_block_worker_candidate.

| 변경 조건 | 기대 결과 | 확인 결과 |
|---|---|---|
| 최초 v1 이후 최신 정책 v2 | 오래된 제안 본문 생성 차단 | 통과 |
| 판단 도중 사용 시도 3/3 도달 | 제출 후보 없음 | 통과 |
| 재조회가 다른 사건 정책 반환 | 사건 불일치로 차단 | 통과 |
| 동시 조치 한도 1개에 이미 도달 | 추가 조치 후보 차단 | 통과 |

네 경우 모두 정책을 두 번 조회하고 a18_recheck_rejected로 보류했다. 정상 종료된 Agent 실행 기록 2개가 있어도 제출 후보와 A19 본문은 없었다. 이 어댑터는 본래 제출을 수행하지 않으며 submit_plan 호출도 없음을 확인했다. 실제 서버 실행 건수 0건을 검증한 것으로 집계하지 않는다.

## 실행

```bash
python -m pytest backend/tests/agents/test_healing_input.py backend/tests/agents/test_healing_model.py backend/tests/agents/test_healing_worker_adapter.py backend/tests/agents/test_healing_service_adapter.py backend/tests/agents/test_healing_usage.py -q
```

결과: **56 passed, 1 warning in 1.21s**. pytest-asyncio의 기본 루프 범위 미설정 안내가 별도로 출력됐으며, 시험 경고 1건은 기존 OpenTelemetry 사용 중단 안내다. 추가 4건은 위 56건에 포함된다.

## 남은 통합 범위

HTTP·전용 워커 정책 통일, 실제 서버의 제출 시점 정책 재검사, 제출 직전 경쟁 상황에서 예약·적용 차단은 별도 검증해야 한다. 이번 결과는 Agent 후보 준비 단계의 보완 증빙이다.