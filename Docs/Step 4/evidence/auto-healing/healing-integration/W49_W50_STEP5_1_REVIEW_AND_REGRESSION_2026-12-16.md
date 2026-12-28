# Auto-Healing STEP 5-1 D3/R1 독립 검토 및 STEP 1~5-1 전체 회귀 검증 기록

- **작성일:** 2026-12-16
- **브랜치 / 기준 커밋:** `yubeen-healing` / `fa5e0a5f` (`feat(healing): complete STEP 5-1 D3 DB retry recovery, R1 tests, and handoff docs`)
- **보류 유지:** D1 정책 변경(`policy.py` 등) 및 D2 실제 모델 연결은 팀원 합의 전까지 미수정 유지.
- **보존 확인:** `push`, `main` 병합, 공용 DB 변경, 실제 외부 API/LLM 호출 미수행.

---

## 1. STEP 1~5-1 전체 회귀 테스트 결과

- **실행 명령:**
  ```powershell
  C:\final_project_3team\.venv\Scripts\python.exe -X utf8 -m pytest -p no:cacheprovider `
    backend/tests/healing -q -rs
  ```
- **결과:** **36 passed, 0 failed, 0 skipped** (82.57s)
  - STEP 1 (`test_w49_w50_step1.py`): **17 passed**
  - STEP 2 (`test_w49_w50_step2_execution.py`): **9 passed**
  - STEP 3 (`test_w49_w50_step3_worker.py`): **4 passed**
  - STEP 4 (`test_w49_w50_step4_continuous.py`): **4 passed**
  - STEP 5-1 (`test_w49_w50_step5_d3_and_gaps.py`): **2 passed**

---

## 2. D3 / R1 독립 검토 결과

| 점검 항목 | 판정 | 상세 검토 내용 |
|---|---|---|
| **A19 커밋 후 Redis 유실 + 워커 재시작** | **안전 (이중 방어)** | ① 1차 방어선: `claim_incident_for_agent`가 이미 `recovery_plans`가 커밋된 사건을 재선점 후보에서 제외(`idle`). ② 2차 방어선: `_find_db_existing_plan()`이 `public.recovery_plans` + `public.recovery_reservations`를 조회해 `already_submitted_in_db`로 반환. 모델 재호출 0회·중복 제출 0건·커밋된 예약은 R2 실행 루프가 정상 인계(`test_step5_d3_...` 통과). |
| **A19 커밋 전 Redis 유실 + 워커 재시작** | **안전 (정상 복구)** | A19가 아직 DB에 커밋되지 않은 상태에서 Redis가 유실되면 `_find_db_existing_plan()`이 `None`을 반환하므로, 재시작 워커가 사건을 유실하지 않고 정상 재실행해 단 1건의 계획·예약을 생성. |
| **DB 조회 실패 시 안전 보류 (Fail-closed)** | **안전 (Fail-closed)** | `_run_claimed_incident()`에서 `_find_db_existing_plan()` 호출은 예외를 삼키지 않음. DB 조회 중 `ApiError(503)` 등 장애 발생 시 `process_one_incident()`로 전파되어 선점을 안전 해제(`failed_released`)하고 `prepare_healing_job`·`submit_agent_plan`으로 절대 넘어가지 않음. |
| **중복 제출 방지** | **안전** | `claim_incident_for_agent` 선점 격리 + `deterministic_idempotency_key` + 서버 `idempotency_key`/`agent_run_id` 409 제약 + `_find_db_existing_plan` 4중 방어 확인. |
| **R1 다중 워커 Case C 정합성** | **안전** | Redis 반복 `FLUSHDB` 후 다중 워커가 `reconcile_startup()`을 동시 실행해도 단일 활성 토글로 멱등 복원(`test_step5_r1_...` 통과). |
| **운영 환경 `mock` 판단기 오작동 방지** | **D2 반영 시 필수 보완** | 현재 `run_worker_forever()`는 D2 보류 상태로 `_default_offline_judges()`를 기본 사용 중. D2 연결 시 `APP_ENV=prod`에서 `HEALING_JUDGE_MODE=mock`이면 기동을 거부(Fail-closed)하고, 명시적 운영 승인 플래그 또는 `HEALING_JUDGE_MODE=llm` + `OPENAI_API_KEY`가 있을 때만 기동하도록 가드를 필수 추가해야 함. |
