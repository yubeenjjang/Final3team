# Auto-Healing STEP 5: W48 상태와 B1 실행 주체 분리

## 변경 범위

- `backend/api/jobs/healing_worker.py`: 미제출 결과에서 표본 부족, 진단 시간 초과, 정책 거절을 구분한다. `HEALING_DECISION_MODE=b1`은 전용 Worker에서 규칙 경로를 선택한다. Agent 판단 실패 때만 한 번 B1을 시도하며, A18 재조회와 A19 정책 검사를 거친다.
- `backend/api/healing/b1.py`: 저장된 30초 관측 근거와 현재 A18을 검사해 R2 후보를 만든다. 규칙 후보는 Agent 실행 ID를 생성하지 않는다.
- `backend/api/services/healing.py`: 사건 진행 중에도 비교군 이름보다 최신 계획의 실제 결정 주체를 우선 표시한다.
- `backend/tests/healing/test_w49_w50_step5_b1.py`: 단위 시험과 일회용 PostgreSQL/Redis/전용 Worker 통합 시험.

## 격리 실행

`test_w49_w50_step5_b1.py::test_b1_disposable_worker_records_rule_without_agent_run`은 기존 STEP 2 시험 fixture를 재사용한다. fixture가 루프백 포트의 일회용 `pgvector/pgvector:pg17`과 `redis:7-alpine` 컨테이너를 만들고 마이그레이션 001~037을 적용한다. 시험 종료 시 컨테이너를 제거한다. 공용 DB와 API 주소는 설정하거나 호출하지 않는다.

```powershell
$env:PYTHONPATH='backend'
$env:PYTHONDONTWRITEBYTECODE='1'
uv run --no-project --with-requirements backend/api/requirements.txt --with-requirements backend/requirements-dev.txt python -m pytest backend/tests/healing/test_w49_w50_step5_b1.py -q
```

## 이번 환경의 확인 결과

- B1 단위 시험 및 폴백 시간 예산 시험 통과. 기존 A19 API 시험 30건 통과.
- Docker 연결 후 B1 일회용 DB·Redis 통합 시험 통과. 자세한 STEP 5-3 결과와 실행 설정은 `W49_W50_STEP5_3_RESULT_AND_B1_HANDOFF_2026-12-17.md`에 기록했다.
- 실제 LLM, 외부 공급원, 공용 DB/API 호출은 하지 않았다.
