# Auto-Healing STEP 3 구현 및 통합 검증 기록 (전용 Healing Worker · W48 정책 주입 · Docker Compose · Linux PostgreSQL 재검증)

- **작성일:** 2026-12-16
- **격리 Worktree:** `C:/Users/82109/.codex/worktrees/yubeen-auto-healing/final_project_3team`
- **브랜치:** `yubeen-healing`
- **기준 커밋:** `81cfb78d` (STEP 2 검증 기록 커밋, `origin/main` `edcda31a` + `d9f5cc84` 반영 완료 상태)
- **보존 확인:** `git push`, `main` 병합, 공용 DB 접속, 외부 API/실제 LLM 호출 미수행. 일회용 PostgreSQL 17(pgvector, `--tmpfs`) 및 일회용 Redis 7 컨테이너는 시험 종료 후 즉시 정지·삭제.

---

## 1. STEP 3 구현 요약

1. **전용 Auto-Healing Worker (`backend/api/jobs/healing_worker.py`)**
   - **전 구간 자동 파이프라인 (`AutoHealingWorker`):**
     - `reconcile_startup()`: 부팅·재시작 시 Redis 활성 토글과 DB 예약 상태(`reconcile_r2_with_db_state`) 정합성 복구.
     - `process_one_incident()`: `claim_incident_for_agent` → 백그라운드 선점 갱신 루프(`_ClaimGuard`) → `prepare_healing_job` → `record_diagnosis(..., claim_token=...)` → `submit_agent_plan(..., agent_run_id=..., submitted_by=..., idempotency_key=..., request_id=..., claim_token=...)`.
     - `process_pending_reservations()`: `list_pending_reservations(statuses=("reserved", "claimed"))` → `R2RecoveryCoordinator.execute_reservation()` 실행.
     - `validate_active_attempts()`: `R2RecoveryCoordinator.validate_and_finalize()`로 5분 지속 재검증 → `worse`/`no_effect`/`time_limit` 시 선원복 후 기록, `improved` 시 정상 종료.
   - **다영님 최종 인계 계약(`Healing_Worker_어댑터_최종인계.md`) 준수:**
     - `claim_token`, 서비스 신원(`submitted_by`), 멱등 키(`idempotency_key`)는 워커만 보유하며 Agent 입력·모델·반환값에 전달하지 않음.
     - `persist_run` 래퍼에서 원래 `ApiError(status=409)`를 직접 캡처해 어댑터가 `agent_run_save_failed`로 일반화하더라도 즉시 `claim_lost_409`로 중단(타 워커 선점은 `release_incident_claim` 호출 금지).
     - `_ClaimGuard` 갱신 루프가 `lease_expires_at >= hold_until` 도달 시 추가 갱신을 종료하고, 실제 만료 시점 이후 저장·제출을 차단.
     - `WorkerCheckpointStore`(Redis 기반) + `deterministic_idempotency_key(incident_id, recovery_agent_run_id)`로 워커 재시작·일시 오류 시에도 기존 판단·`agent_run_id`·`diagnosis_record`·`idempotency_key`를 재사용(모델 재호출 0회).
2. **W48 정책 주입 (`W48HealingServiceFacade`)**
   - `backend/api/services/healing.py`의 전역 `healing_service = HealingService(MockA2Policy())`는 수정하지 않고, 전용 워커 내부에서 `W48HealingServiceFacade(policy=W48RecoveryPolicy(...))`를 통해 A18/A19/예약 선점 전 구간에 `W48RecoveryPolicy`를 주입해 기존 `MockA2Policy` 회귀 시험과 충돌 없이 공존.
3. **Docker Compose 전용 워커 연결 (`docker/compose/compose.yaml`)**
   - `healing-worker` (`container_name: nol-healing-worker`, `image: nol-agents:${AGENTS_VERSION:-latest}`, `command: ["python", "-m", "api.jobs.healing_worker"]`) 서비스 추가.
   - `*db-app`(`noldaga_app`·`noldaga_service`, `POSTGRES_PASSWORD` 미주입) + `REDIS_URL: redis://redis:6379/0` + `depends_on: [api, redis]` 연결.

---

## 2. 격리 환경 통합 · 회귀 · Linux PostgreSQL 재검증 결과

| 스위트 | 실행 환경 | 결과 | 비고 |
|---|---|---|---|
| `backend/tests/healing/test_w49_w50_step3_worker.py` (전용 Worker E2E · 409 감지 · 재시작 체크포인트/멱등 키 · 중복 방지 · Compose 검증) | Windows + 일회용 PG 17(`001~037`) + 일회용 Redis 7 | **4 passed** (18.34s) | 실패 0, 스킵 0 |
| `backend/tests/api/test_healing_postgres.py` (Windows 21건 실패 재검증) | **WSL Linux** (`uv`, Python 3.14) + 일회용 PG 17(`001~037`, `TEST_DB_MIGRATION_URL` 포함) | **95 passed** (46.20s) | 실패 0, 스킵 0 — Windows `ProactorEventLoop` 제약으로 실패하던 21건 전원 통과 확인 |
| *(STEP 2 기준 누적)* `backend/tests/healing/test_w49_w50_step1.py` + `test_w49_w50_step2_execution.py` | 일회용 PG 17(`001~037`) + Redis 7 | **26 passed** | 실패 0, 스킵 0 |
| *(STEP 2 기준 누적)* `test_healing_agent_claim.py` + `test_healing_agent_backend.py` + `test_healing_worker_adapter.py` | 일회용 PG 17(`001~037`) | **31 passed** | 다영님 `d9f5cc84` 신규 경계 3건 포함 |
| *(STEP 2 기준 누적)* 귀갓길 · Healing · Agent 전체 회귀 | 로컬 `.venv` | **798 passed, 9 skipped**, 34 subtests passed | 9건 스킵은 비-DB 셸 `TEST_DB_URL` 미설정 조건부 스킵 |

---

## 3. 변경·추가 파일 목록 (STEP 3)

- 신규: `backend/api/jobs/healing_worker.py`
- 수정: `docker/compose/compose.yaml` (`healing-worker` 서비스 추가)
- 신규: `backend/tests/healing/test_w49_w50_step3_worker.py`
- 신규: `Docs/Step 4/evidence/W49_W50_STEP3_HEALING_WORKER_2026-12-16.md`
