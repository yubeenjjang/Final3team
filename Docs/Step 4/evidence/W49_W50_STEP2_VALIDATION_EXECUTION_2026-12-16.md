# Auto-Healing STEP 2 구현 및 격리 통합 검증 기록 (W48 5분 재검증 · R2 실행/원복 코디네이터 · `origin/main` + `d9f5cc84` 동기화)

- **작성일:** 2026-12-16
- **격리 Worktree:** `C:/Users/82109/.codex/worktrees/yubeen-auto-healing/final_project_3team`
- **브랜치:** `yubeen-healing`
- **기준 커밋:**
  - STEP 1~2 로컬 보존 커밋: `035aa911` (`feat(healing): preserve STEP 1-2 R2 policy, runtime, validation, and execution`)
  - 최신 `origin/main` 병합: `87b1760e` (`origin/main` `edcda31a` 반영, 충돌 0건)
  - 다영님 신규 경계 테스트 병합: `d7544ba3` (`origin/dayoung` `d9f5cc84` 반영, 충돌 0건)
- **보존 확인:** `git push`, `main` 병합, 공용 DB 접속, 외부 API/실제 LLM 호출 미수행. 일회용 PostgreSQL 17(pgvector, `--tmpfs`) 및 일회용 Redis 7 컨테이너는 시험 종료 후 즉시 정지·삭제.

---

## 1. STEP 2 구현 및 보완 요약

1. **W48 5분 지속 재검증 판정기 (`backend/api/healing/validation.py`)**
   - `evaluate_r2_validation()` 구현: 연속 10초 창 3개(30초 코호트, 유효 완료 표본 `>= 30`) 기준으로 `p95 <= 3,000ms`가 **5분(300초, 10초 창 30개) 연속 유지**되고, 장애 전 `baseline`(없으면 장애 구간 `before`) 대비 유효 완료율·거절률·시간 초과율이 악화되지 않을 때만 `improved` 확정.
   - `worse`(유효 완료율 하락 또는 거절률/시간 초과율 악화) 및 `no_effect`/`time_limit`(시간 내 5분 연속 정상 복귀 미달) 시 즉시 원복 대상(`rollback_required=True`)으로 판정.
2. **R2 복구 실행·재검증·선원복·종료 코디네이터 (`backend/api/healing/r2_execution.py`)**
   - `R2RecoveryCoordinator.execute_reservation()`: `reserved` 예약의 원자적 선점(`claim_reservation`) → Redis R2 토글 활성화(`enable_r2_toggle`) → DB 적용 기록(`record_application`) 연결. `claimed`/`applied` 중단 상태에 대한 크래시 복구 및 `reconcile_r2_with_db_state()` 정합성 복구 포함.
   - `R2RecoveryCoordinator.validate_and_finalize()`: `worse`/`no_effect`/`time_limit` 판정 시 **반드시 `disable_r2_toggle` → `record_rollback` → `record_validation` → `close_incident(final_mode="unresolved")`** 순서로 실행하고, `improved` 판정 시 `record_validation` → 정상 해제·`close_incident(final_mode="normal_recovered")` 수행.
3. **최신 마이그레이션 001~037 반영 보정 (`backend/tests/healing/test_w49_w50_step2_execution.py`)**
   - `origin/main` 병합으로 `036_incident_agent_claims.sql`, `037_five_types_v17.sql`이 추가됨에 따라 일회용 PostgreSQL 픽스처의 마이그레이션 개수 검증을 `35` → `37`(`001~037`)로 갱신.

---

## 2. 격리 PostgreSQL(001~037) · Redis 통합 및 회귀 테스트 결과

### 2-1. STEP 1~2 Auto-Healing 단위 및 격리 PG+Redis 통합 시험 (**26 passed, 0 failed, 0 skipped**)

- **실행 명령:**
  ```powershell
  C:\final_project_3team\.venv\Scripts\python.exe -X utf8 -m pytest -p no:cacheprovider `
    backend/tests/healing -v -rs
  ```
- **결과:** **26 passed** (45.89s)
  - `test_w49_w50_step1.py` 17건 전원 통과 (다중 OS 프로세스 Redis Lua 동시성 제한 실증 포함)
  - `test_w49_w50_step2_execution.py` 9건 전원 통과 (001~037 마이그레이션, 리스 하트비트, Redis 장애 로컬 폴백, 5분 지속 `improved` 정상 종료, `worse`/`time_limit` 선원복 후 검증 기록, 크래시/충돌/DB↔Redis 재조정, `HEALING_LAB` 보존)

### 2-2. 사건 선점 · Agent 어댑터 · 다영님 신규 경계 시험 (**31 passed, 0 failed, 0 skipped**)

- **환경:** 일회용 `pgvector/pgvector:pg17` (`--tmpfs`, 001~037 순차 적용, `noldaga_app`·`noldaga_service` 역할 분리)
- **실행 명령:**
  ```powershell
  C:\final_project_3team\.venv\Scripts\python.exe -X utf8 -m pytest -p no:cacheprovider `
    backend/tests/api/test_healing_agent_claim.py `
    backend/tests/api/test_healing_agent_backend.py `
    backend/tests/agents/test_healing_worker_adapter.py -q -rs --tb=short
  ```
- **결과:** **31 passed** (12.39s)
  - `d9f5cc84` 신규 경계 시험 3건(후보 생성 후 진단 저장 전 만료, 진단 저장 후 A19 제출 전 만료, `hold_until` 상한 도달·만료 후 차단) 포함 전원 통과.

### 2-3. 기존 귀갓길 · Auto-Healing · Agent 전체 회귀 시험 (**798 passed, 9 skipped, 34 subtests passed, 0 failed**)

- **실행 명령:**
  ```powershell
  C:\final_project_3team\.venv\Scripts\python.exe -X utf8 -m pytest -p no:cacheprovider `
    backend/tests/api/test_route_metrics.py `
    backend/tests/api/test_healing.py `
    backend/tests/api/test_step2_routes.py `
    backend/tests/routes `
    backend/tests/agents `
    backend/tests/load/test_w106_route_fault_probe.py `
    backend/tests/test_w96_internal_probe.py -q -rs --tb=short
  ```
- **결과:** **798 passed, 9 skipped, 34 subtests passed** (82.49s)
- **Skip 원인 확인 (9건 전체 의도된 조건부 스킵):**
  - `backend/tests/routes/test_bus_crowding_db.py` (1건), `test_p18_route_store_db.py` (7건), `test_w96_db_probe.py` (1건): 비-DB 회귀 셸에서 `TEST_DB_URL` 미설정으로 인한 DB 전용 시험 조건부 스킵.

### 2-4. 추가 확인: `test_healing_postgres.py` Windows 실행 참고

- 일회용 PG(001~037) 대상으로 `backend/tests/api/test_healing_postgres.py`를 병행 실행한 결과 73건 통과, 1건 스킵(`TEST_DB_MIGRATION_URL` 미설정), 21건은 Windows 기본 이벤트 루프 제약(`psycopg.InterfaceError: Psycopg cannot use the 'ProactorEventLoop' to run in async mode`)으로 FastAPI `TestClient` 경유 테스트에서만 환경 오류 발생. 코드 결함이 아닌 Windows `ProactorEventLoop` 제약이며, Linux/WSL 또는 `SelectorEventLoop` 환경에서 해소됩니다.

---

## 3. STEP 3 (전용 Auto-Healing Worker) 구현 준비 상태

- **준비 완료 항목:**
  1. 최신 `origin/main`(`edcda31a`)의 사건 선점·갱신·해제(`claim_incident_for_agent`, `renew_incident_claim`, `release_incident_claim`, `max_hold`/`hold_until`) 및 `list_pending_reservations()` 계약 확보 완료.
  2. 다영님 `d9f5cc84` 경계 시험 3건 및 `Healing_Worker_어댑터_최종인계.md` 요구사항(`claim_token` 워커 전용 보유, `persist_run` 원래 409 감지, `hold_until` 상한 도달 시 갱신 종료, 재시도/재기동 시 멱등 키 유지) 확인 완료.
  3. `R2RecoveryCoordinator`(`execute_reservation`, `validate_and_finalize`) + `reconcile_r2_with_db_state()`가 001~037 DB + Redis에서 26/26 통과 검증 완료.
- **STEP 3 구현 대상:**
  - 전용 Worker (`backend/api/jobs/healing_worker.py`) 구현 및 `claim_incident_for_agent` → `prepare_healing_job` → `record_diagnosis` → `submit_agent_plan` → `R2RecoveryCoordinator` 전 구간 E2E 통합 검증.
  - `backend/api/services/healing.py`의 전역 `healing_service` 정책(`MockA2Policy` → `W48RecoveryPolicy`) 전환 시점 조율.
